# Meal Concierge Agent (ADK multi-agent demo)

> Synthetic toy project for the "AI in 5 Days" assessment. All recipes, prices
> and orders are fake. No real APIs, customer data or credentials are used.

## Problem → Solution

**Problem:** Planning a week of dinners, turning them into a grocery list, and
staying on budget is tedious and error-prone.

**Solution:** A multi-agent concierge built with Google's Agent Development Kit
(ADK) that saves your food preferences, plans meals, builds a grocery list,
checks it against your budget, self-reviews the result, and places a
**simulated** order only after you explicitly confirm.

## Architecture

```
meal_concierge_coordinator  (Flash: routing)
 ├── preferences_agent       (Flash)  -> save_user_food_preferences, load_memory
 ├── meal_planning_pipeline  (SequentialAgent)
 │    ├── meal_planner_agent     (Pro)    -> build_weekly_meal_plan, search_recipes_by_dietary_need
 │    ├── grocery_budget_agent   (Flash)  -> generate_grocery_list_from_recipes, estimate_grocery_cost_against_budget
 │    └── plan_quality_reviewer  (Pro)    self-evaluation guardrail
 └── grocery_order_agent     (Flash)  -> place_simulated_grocery_order (human confirmation required)

Plugins: SafetyGuardrailPlugin · IntentOutcomeTracingPlugin · AsyncMemoryPlugin
```

## How each rubric criterion is implemented

| Category | Criterion | Where |
| --- | --- | --- |
| Tool & Interface | Comprehensive docstrings | `meal_concierge/tools.py` (every tool documents purpose, args, returns) |
| | Descriptive naming | e.g. `estimate_grocery_cost_against_budget`, `place_simulated_grocery_order` |
| | Explicit JSON schemas | `meal_concierge/schemas.py` strict Pydantic models (`extra="forbid"`, bounds, enums) |
| | Guided error handling | `ToolError` with `recovery_instructions` + `allowed_values`; tools never raise |
| Context & Memory | Robust system instructions | `CONSTITUTION` in `agent.py` (persona, domain knowledge, constraints) |
| | History compaction | `EventsCompactionConfig(compaction_interval=4, overlap_size=1)` on the ADK `App` |
| | Persistent session state | `DatabaseSessionService` (SQLite locally, Cloud SQL via Terraform); `user:` scoped state |
| | Async memory ops | `AsyncMemoryPlugin` consolidates sessions to memory (Vertex AI Memory Bank) via `asyncio.create_task` |
| Orchestration | Multi-agent patterns | Coordinator/dispatcher + `SequentialAgent` pipeline |
| | Strategic model routing | Flash for routing/lists, Pro for planning/review (`config.py`) |
| | Guardrails & policy | `SafetyGuardrailPlugin` (prompt-injection + off-topic blocks, order-size policy) + `plan_quality_reviewer` self-eval |
| | Human-in-the-loop | `FunctionTool(..., require_confirmation=True)` on the order tool; CLI confirmation prompt in `main.py` |
| Observability | Structured JSON logging | `JsonFormatter` in `observability.py` (Cloud Logging compatible, trace IDs) |
| | Intent vs. outcome | `TOOL_INTENT` / `TOOL_OUTCOME` events in `IntentOutcomeTracingPlugin` |
| | Distributed tracing | OpenTelemetry spans per request and per tool, Cloud Trace exporter |
| | PII redaction | `redact_pii` (regex, or Cloud DLP when `USE_CLOUD_DLP=true`) applied to all logs |
| Infra & CI/CD | Automated eval suite | `tests/` (pytest) + `eval/golden_dataset.json` + `eval/run_golden_eval.py` |
| | Infrastructure as Code | `terraform/main.tf` (APIs, service account, Secret Manager, Cloud SQL, Artifact Registry, Cloud Run) |
| | Secure secret management | No keys in code; Vertex AI via ADC; DB password from Secret Manager; keyless WIF in CI |

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # set GOOGLE_CLOUD_PROJECT
gcloud auth application-default login

pytest -q                       # deterministic unit tests
adk web                         # browser UI (pick "meal_concierge")
python main.py                  # CLI with persistent sessions + HITL prompt
python -m eval.run_golden_eval  # golden-dataset regression suite
```

Example prompts:
- "I'm vegetarian, I hate mushrooms, budget $75/week. Remember that."
- "Plan 3 dinners for 2 people."
- "Order those groceries for Saturday." (you will be asked to confirm)

## Deploy

```bash
cd terraform
terraform init
terraform apply -var="project_id=YOUR_PROJECT"
```
Alternatively: `adk deploy cloud_run --project YOUR_PROJECT --region us-central1 meal_concierge`.
