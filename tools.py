"""Domain tools for the Meal Concierge agent.

All data is synthetic (an in-repo toy recipe catalog and price list). No real
grocery APIs, customer data, or credentials are used.

Every tool:
  * has a specific, action-oriented name,
  * documents its purpose and every parameter,
  * validates inputs with a strict Pydantic schema,
  * returns a structured dict, and
  * returns guided errors with recovery instructions instead of raising.
"""

from __future__ import annotations

import hashlib
from typing import Any

from google.adk.tools import ToolContext
from pydantic import ValidationError

from meal_concierge import schemas
from meal_concierge.observability import traced_tool

# ---------------------------------------------------------------------------
# Synthetic data
# ---------------------------------------------------------------------------

D = schemas.DietType
RECIPE_CATALOG: list[schemas.Recipe] = [
    schemas.Recipe(recipe_id="r01", name="Chickpea Spinach Curry", diet_tags=[D.VEGAN, D.VEGETARIAN, D.GLUTEN_FREE, D.OMNIVORE], prep_minutes=30, ingredients=["chickpeas", "spinach", "coconut milk", "onion", "curry powder", "rice"]),
    schemas.Recipe(recipe_id="r02", name="Black Bean Tacos", diet_tags=[D.VEGAN, D.VEGETARIAN, D.OMNIVORE], prep_minutes=20, ingredients=["black beans", "tortillas", "avocado", "salsa", "lime"]),
    schemas.Recipe(recipe_id="r03", name="Lemon Herb Chicken & Veg", diet_tags=[D.OMNIVORE, D.GLUTEN_FREE], prep_minutes=40, ingredients=["chicken breast", "lemon", "zucchini", "bell pepper", "olive oil"]),
    schemas.Recipe(recipe_id="r04", name="Veggie Omelette", diet_tags=[D.VEGETARIAN, D.GLUTEN_FREE, D.OMNIVORE], prep_minutes=15, ingredients=["eggs", "spinach", "mushrooms", "cheddar"]),
    schemas.Recipe(recipe_id="r05", name="Tofu Stir Fry", diet_tags=[D.VEGAN, D.VEGETARIAN, D.OMNIVORE], prep_minutes=25, ingredients=["tofu", "broccoli", "soy sauce", "garlic", "rice"]),
    schemas.Recipe(recipe_id="r06", name="Salmon Quinoa Bowl", diet_tags=[D.OMNIVORE, D.GLUTEN_FREE], prep_minutes=30, ingredients=["salmon", "quinoa", "cucumber", "avocado", "lemon"]),
    schemas.Recipe(recipe_id="r07", name="Lentil Soup", diet_tags=[D.VEGAN, D.VEGETARIAN, D.GLUTEN_FREE, D.OMNIVORE], prep_minutes=45, ingredients=["lentils", "carrot", "celery", "onion", "vegetable broth"]),
    schemas.Recipe(recipe_id="r08", name="Pasta Primavera", diet_tags=[D.VEGETARIAN, D.OMNIVORE], prep_minutes=25, ingredients=["pasta", "zucchini", "cherry tomatoes", "parmesan", "olive oil"]),
]

PRICE_LIST_USD: dict[str, float] = {
    "chickpeas": 1.5, "spinach": 3.0, "coconut milk": 2.5, "onion": 0.8,
    "curry powder": 4.0, "rice": 3.5, "black beans": 1.3, "tortillas": 3.0,
    "avocado": 1.8, "salsa": 3.5, "lime": 0.5, "chicken breast": 8.0,
    "lemon": 0.7, "zucchini": 1.2, "bell pepper": 1.5, "olive oil": 7.0,
    "eggs": 4.5, "mushrooms": 3.0, "cheddar": 4.0, "tofu": 2.8,
    "broccoli": 2.2, "soy sauce": 3.0, "garlic": 0.6, "salmon": 11.0,
    "quinoa": 5.0, "cucumber": 1.0, "lentils": 2.0, "carrot": 0.9,
    "celery": 1.8, "vegetable broth": 3.0, "pasta": 1.8,
    "cherry tomatoes": 3.5, "parmesan": 6.0,
}

_RECIPES_BY_ID = {r.recipe_id: r for r in RECIPE_CATALOG}


def _validation_error(exc: ValidationError, hint: str) -> dict[str, Any]:
  fields = ", ".join(".".join(str(p) for p in e["loc"]) for e in exc.errors())
  return schemas.ToolError(
      error_code="INVALID_ARGUMENTS",
      message=f"Invalid value for: {fields}.",
      recovery_instructions=hint,
      allowed_values=[d.value for d in schemas.DietType],
  ).model_dump()


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@traced_tool
def search_recipes_by_dietary_need(
    diet: str, max_prep_minutes: int, exclude_ingredients: list[str]
) -> dict[str, Any]:
  """Finds recipes in the catalog that match a diet and a prep-time limit.

  Args:
    diet: Dietary profile. One of "omnivore", "vegetarian", "vegan",
      "gluten_free".
    max_prep_minutes: Maximum preparation time in minutes (5-180).
    exclude_ingredients: Ingredient names the user dislikes or is allergic to.
      Pass an empty list if none.

  Returns:
    On success: {"status": "success", "recipes": [...]}.
    On failure: {"status": "error", "error_code", "message",
    "recovery_instructions", "allowed_values"}.
  """
  try:
    req = schemas.RecipeSearchInput(
        diet=diet, max_prep_minutes=max_prep_minutes,
        exclude_ingredients=exclude_ingredients,
    )
  except ValidationError as e:
    return _validation_error(
        e, "Use one of allowed_values for diet and a max_prep_minutes between 5 and 180, then retry."
    )
  excluded = {i.lower() for i in req.exclude_ingredients}
  matches = [
      r for r in RECIPE_CATALOG
      if req.diet in r.diet_tags
      and r.prep_minutes <= req.max_prep_minutes
      and not excluded.intersection(r.ingredients)
  ]
  if not matches:
    return schemas.ToolError(
        error_code="NO_MATCHING_RECIPES",
        message="No recipes matched these constraints.",
        recovery_instructions="Increase max_prep_minutes or remove some exclude_ingredients, then retry. Tell the user which constraint you relaxed.",
    ).model_dump()
  return schemas.RecipeSearchResult(recipes=matches).model_dump(mode="json")


@traced_tool
def build_weekly_meal_plan(diet: str, days: int, servings_per_meal: int) -> dict[str, Any]:
  """Builds a one-dinner-per-day meal plan for a diet, rotating recipes.

  Args:
    diet: Dietary profile. One of "omnivore", "vegetarian", "vegan",
      "gluten_free".
    days: Number of days to plan (1-7).
    servings_per_meal: Number of people per meal (1-8).

  Returns:
    On success: {"status": "success", "diet", "servings_per_meal", "plan":
    [{"day", "recipe_id", "recipe_name"}]}. On failure: a guided error.
  """
  try:
    req = schemas.MealPlanInput(diet=diet, days=days, servings_per_meal=servings_per_meal)
  except ValidationError as e:
    return _validation_error(e, "days must be 1-7, servings_per_meal 1-8, diet from allowed_values.")
  options = [r for r in RECIPE_CATALOG if req.diet in r.diet_tags]
  plan = [
      schemas.MealPlanDay(day=i + 1, recipe_id=options[i % len(options)].recipe_id,
                          recipe_name=options[i % len(options)].name)
      for i in range(req.days)
  ]
  return schemas.MealPlanResult(
      diet=req.diet, servings_per_meal=req.servings_per_meal, plan=plan
  ).model_dump(mode="json")


@traced_tool
def generate_grocery_list_from_recipes(recipe_ids: list[str], servings_per_meal: int) -> dict[str, Any]:
  """Consolidates ingredients from recipes into a de-duplicated grocery list.

  Args:
    recipe_ids: Recipe IDs from a meal plan, for example ["r01", "r05"].
    servings_per_meal: Number of people per meal (1-8). Used to label
      quantities.

  Returns:
    On success: {"status": "success", "items": [...]}. On failure: a guided
    error listing valid recipe IDs.
  """
  try:
    req = schemas.GroceryListInput(recipe_ids=recipe_ids, servings_per_meal=servings_per_meal)
  except ValidationError as e:
    return _validation_error(e, "Pass 1-21 recipe_ids and servings_per_meal between 1 and 8.")
  unknown = [rid for rid in req.recipe_ids if rid not in _RECIPES_BY_ID]
  if unknown:
    return schemas.ToolError(
        error_code="UNKNOWN_RECIPE_ID",
        message=f"Unknown recipe IDs: {unknown}.",
        recovery_instructions="Only use recipe_id values returned by build_weekly_meal_plan or search_recipes_by_dietary_need.",
        allowed_values=sorted(_RECIPES_BY_ID),
    ).model_dump()
  items = sorted({ing for rid in req.recipe_ids for ing in _RECIPES_BY_ID[rid].ingredients})
  return schemas.GroceryListResult(items=items).model_dump()


@traced_tool
def estimate_grocery_cost_against_budget(grocery_items: list[str], weekly_budget_usd: float) -> dict[str, Any]:
  """Estimates the cost of a grocery list and checks it against a budget.

  Args:
    grocery_items: Ingredient names from generate_grocery_list_from_recipes.
    weekly_budget_usd: The user's weekly grocery budget in US dollars.

  Returns:
    On success: {"status": "success", "estimated_total_usd",
    "weekly_budget_usd", "within_budget"}. On failure: a guided error.
  """
  try:
    req = schemas.BudgetInput(grocery_items=grocery_items, weekly_budget_usd=weekly_budget_usd)
  except ValidationError as e:
    return _validation_error(e, "Pass at least one grocery item and a budget between 0 and 2000 USD.")
  unpriced = [i for i in req.grocery_items if i.lower() not in PRICE_LIST_USD]
  if unpriced:
    return schemas.ToolError(
        error_code="UNPRICED_ITEMS",
        message=f"No price available for: {unpriced}.",
        recovery_instructions="Remove these items or replace them with items from allowed_values, then retry.",
        allowed_values=sorted(PRICE_LIST_USD),
    ).model_dump()
  total = round(sum(PRICE_LIST_USD[i.lower()] for i in req.grocery_items), 2)
  return schemas.BudgetResult(
      estimated_total_usd=total, weekly_budget_usd=req.weekly_budget_usd,
      within_budget=total <= req.weekly_budget_usd,
  ).model_dump()


@traced_tool
def place_simulated_grocery_order(grocery_items: list[str], delivery_day: str) -> dict[str, Any]:
  """Places a SIMULATED grocery delivery order. High-stakes: needs human OK.

  This tool is registered with require_confirmation=True, so ADK pauses and
  asks the human to approve before it runs. No real order is ever placed.

  Args:
    grocery_items: Final grocery list to order.
    delivery_day: Lowercase weekday name, for example "saturday".

  Returns:
    On success: {"status": "success", "order_id", "item_count",
    "delivery_day"}. On failure: a guided error.
  """
  try:
    req = schemas.OrderInput(grocery_items=grocery_items, delivery_day=delivery_day.lower())
  except ValidationError as e:
    return schemas.ToolError(
        error_code="INVALID_ORDER",
        message=str(e.errors()[0]["msg"]),
        recovery_instructions="Ask the user for a valid weekday (monday-sunday) and a non-empty list, then retry.",
        allowed_values=["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
    ).model_dump()
  order_id = "SIM-" + hashlib.sha256(",".join(req.grocery_items).encode()).hexdigest()[:8].upper()
  return schemas.OrderResult(
      order_id=order_id, item_count=len(req.grocery_items), delivery_day=req.delivery_day
  ).model_dump()


@traced_tool
def save_user_food_preferences(
    diet: str, disliked_ingredients: list[str], weekly_budget_usd: float,
    tool_context: ToolContext,
) -> dict[str, Any]:
  """Saves the user's diet, dislikes, and budget to persistent user state.

  Values are stored under the "user:" state prefix so they persist across
  sessions in the database-backed session service.

  Args:
    diet: Dietary profile. One of "omnivore", "vegetarian", "vegan",
      "gluten_free".
    disliked_ingredients: Ingredients to avoid. Empty list if none.
    weekly_budget_usd: Weekly grocery budget in US dollars.
    tool_context: Injected by ADK; gives access to session state.

  Returns:
    On success: {"status": "success", "saved": {...}}. On failure: a guided
    error.
  """
  try:
    prefs = schemas.PreferenceInput(
        diet=diet, disliked_ingredients=disliked_ingredients,
        weekly_budget_usd=weekly_budget_usd,
    )
  except ValidationError as e:
    return _validation_error(e, "Confirm the diet (see allowed_values) and a positive budget with the user, then retry.")
  tool_context.state["user:diet"] = prefs.diet.value
  tool_context.state["user:disliked_ingredients"] = prefs.disliked_ingredients
  tool_context.state["user:weekly_budget_usd"] = prefs.weekly_budget_usd
  return schemas.PreferenceResult(saved=prefs).model_dump(mode="json")
