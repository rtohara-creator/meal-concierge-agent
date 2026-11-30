"""Meal Concierge: a multi-agent ADK app (coordinator + sequential pipeline).

Architecture
  meal_concierge_coordinator  (FAST model, routes requests)
    ├── preferences_agent      (FAST)  saves diet/dislikes/budget to user state
    ├── meal_planning_pipeline (SequentialAgent)
    │     ├── meal_planner_agent     (REASONING)  builds the plan
    │     ├── grocery_budget_agent   (FAST)       list + cost check
    │     └── plan_quality_reviewer  (REASONING)  self-evaluation guardrail
    └── grocery_order_agent    (FAST)  simulated order, human confirmation
"""

from __future__ import annotations

from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.apps import App
from google.adk.apps.app import EventsCompactionConfig
from google.adk.tools import FunctionTool, load_memory

from meal_concierge import config, tools
from meal_concierge.observability import init_tracing
from meal_concierge.plugins import (
    AsyncMemoryPlugin,
    IntentOutcomeTracingPlugin,
    SafetyGuardrailPlugin,
)

init_tracing()

CONSTITUTION = """
<persona>
You are Meal Concierge, a friendly, concise assistant that helps individuals
plan healthy weekly dinners, build grocery lists, stay on budget, and (only
with explicit approval) place SIMULATED grocery orders.
</persona>

<domain_knowledge>
- Supported diets: omnivore, vegetarian, vegan, gluten_free.
- Recipes and prices come ONLY from your tools' synthetic catalog. Never
  invent recipes, prices, or recipe IDs.
- Known user preferences (may be empty):
  diet={user:diet?}, dislikes={user:disliked_ingredients?},
  weekly_budget_usd={user:weekly_budget_usd?}
</domain_knowledge>

<constraints>
- Stay on topic: meal planning, recipes, groceries, budgets, simulated orders.
- Do not give medical, allergy-diagnosis or nutrition-therapy advice; suggest
  a professional instead.
- Never ask for or repeat personal data (addresses, phone numbers, payment
  cards). Orders are simulated and need none.
- If a tool returns status "error", follow its recovery_instructions, fix
  the arguments, and retry at most twice before explaining the issue.
- Ordering is high-stakes: never place an order without the human
  confirmation step.
</constraints>
"""

preferences_agent = LlmAgent(
    name="preferences_agent",
    model=config.FAST_MODEL,
    description="Captures and saves the user's diet, disliked ingredients and weekly budget.",
    instruction=CONSTITUTION + """
<task>Ask only for missing preferences (diet, dislikes, weekly budget), then
call save_user_food_preferences. Confirm what was saved in one sentence.</task>
""",
    tools=[tools.save_user_food_preferences, load_memory],
)

meal_planner_agent = LlmAgent(
    name="meal_planner_agent",
    model=config.REASONING_MODEL,  # Planning -> stronger reasoning model.
    description="Builds a multi-day dinner plan that respects diet and dislikes.",
    instruction=CONSTITUTION + """
<task>Use build_weekly_meal_plan, and search_recipes_by_dietary_need to swap
out any recipe containing disliked ingredients. Output the final plan as a
numbered list with recipe IDs.</task>
""",
    tools=[tools.build_weekly_meal_plan, tools.search_recipes_by_dietary_need],
    output_key="meal_plan",
)

grocery_budget_agent = LlmAgent(
    name="grocery_budget_agent",
    model=config.FAST_MODEL,  # Mechanical list building -> fast model.
    description="Builds the grocery list for the plan and checks it against the budget.",
    instruction=CONSTITUTION + """
<task>Meal plan: {meal_plan}
Call generate_grocery_list_from_recipes with the plan's recipe IDs, then
estimate_grocery_cost_against_budget. Report the list and whether it fits the
budget.</task>
""",
    tools=[tools.generate_grocery_list_from_recipes, tools.estimate_grocery_cost_against_budget],
    output_key="grocery_summary",
)

plan_quality_reviewer = LlmAgent(
    name="plan_quality_reviewer",
    model=config.REASONING_MODEL,
    description="Self-evaluation guardrail that checks the plan before it reaches the user.",
    instruction=CONSTITUTION + """
<task>Review the work below. Check: (1) every recipe fits the diet,
(2) no disliked ingredients, (3) cost is within budget or the overage is
clearly flagged, (4) no invented recipes or prices.
Meal plan: {meal_plan}
Groceries and budget: {grocery_summary}
Return the final answer to the user. If a check fails, fix or clearly flag
it. End with: "Want me to place a simulated grocery order?"</task>
""",
    output_key="reviewed_plan",
)

meal_planning_pipeline = SequentialAgent(
    name="meal_planning_pipeline",
    description="Plans meals, builds the grocery list and budget, then self-reviews.",
    sub_agents=[meal_planner_agent, grocery_budget_agent, plan_quality_reviewer],
)

grocery_order_agent = LlmAgent(
    name="grocery_order_agent",
    model=config.FAST_MODEL,
    description="Places a simulated grocery order after explicit human confirmation.",
    instruction=CONSTITUTION + """
<task>Use the grocery list from {grocery_summary?}. Ask for the delivery day if
unknown, then call place_simulated_grocery_order. The system will pause for
human confirmation; if it is rejected, do not retry.</task>
""",
    tools=[
        # Human-in-the-loop: ADK pauses and requires explicit approval.
        FunctionTool(tools.place_simulated_grocery_order, require_confirmation=True),
    ],
)

root_agent = LlmAgent(
    name="meal_concierge_coordinator",
    model=config.FAST_MODEL,  # Routing is cheap -> fast model.
    description="Coordinator that routes requests to the right specialist agent.",
    instruction=CONSTITUTION + """
<task>Route each request:
- preferences or profile changes -> preferences_agent
- plan meals / grocery list / budget -> meal_planning_pipeline
- place or confirm an order -> grocery_order_agent
Answer simple greetings yourself in one sentence.</task>
""",
    sub_agents=[preferences_agent, meal_planning_pipeline, grocery_order_agent],
)

app = App(
    name="meal_concierge",
    root_agent=root_agent,
    plugins=[SafetyGuardrailPlugin(), IntentOutcomeTracingPlugin(), AsyncMemoryPlugin()],
    # History compaction: summarize older turns with a sliding window.
    events_compaction_config=EventsCompactionConfig(compaction_interval=4, overlap_size=1),
)
