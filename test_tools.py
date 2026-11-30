"""Deterministic unit tests for tools, schemas, guardrails and PII redaction."""

from __future__ import annotations

from types import SimpleNamespace

from meal_concierge import tools
from meal_concierge.observability import redact_pii


def test_search_recipes_filters_diet_and_dislikes():
  res = tools.search_recipes_by_dietary_need("vegan", 30, ["tofu"])
  assert res["status"] == "success"
  names = [r["name"] for r in res["recipes"]]
  assert "Tofu Stir Fry" not in names
  assert all("vegan" in r["diet_tags"] for r in res["recipes"])


def test_invalid_diet_returns_guided_error_not_exception():
  res = tools.search_recipes_by_dietary_need("keto", 30, [])
  assert res["status"] == "error"
  assert res["error_code"] == "INVALID_ARGUMENTS"
  assert "vegan" in res["allowed_values"]
  assert res["recovery_instructions"]


def test_no_matches_gives_recovery_instructions():
  res = tools.search_recipes_by_dietary_need("vegan", 5, [])
  assert res["error_code"] == "NO_MATCHING_RECIPES"


def test_meal_plan_and_grocery_list_round_trip():
  plan = tools.build_weekly_meal_plan("vegetarian", 3, 2)
  assert plan["status"] == "success" and len(plan["plan"]) == 3
  ids = [d["recipe_id"] for d in plan["plan"]]
  groceries = tools.generate_grocery_list_from_recipes(ids, 2)
  assert groceries["status"] == "success" and groceries["items"]


def test_unknown_recipe_id_lists_allowed_values():
  res = tools.generate_grocery_list_from_recipes(["r99"], 2)
  assert res["error_code"] == "UNKNOWN_RECIPE_ID"
  assert "r01" in res["allowed_values"]


def test_budget_check():
  res = tools.estimate_grocery_cost_against_budget(["rice", "tofu"], 10)
  assert res["within_budget"] is True
  assert res["estimated_total_usd"] == 6.3


def test_order_rejects_bad_day():
  res = tools.place_simulated_grocery_order(["rice"], "someday")
  assert res["error_code"] == "INVALID_ORDER"


def test_save_preferences_writes_user_scoped_state():
  ctx = SimpleNamespace(state={})
  res = tools.save_user_food_preferences("vegan", ["mushrooms"], 80, tool_context=ctx)
  assert res["status"] == "success"
  assert ctx.state["user:diet"] == "vegan"


def test_pii_redaction():
  text = "Email jane.doe@example.com or call 555-123-4567, card 4111 1111 1111 1111"
  out = redact_pii(text)
  assert "example.com" not in out and "555-123-4567" not in out and "4111" not in out
  assert "[REDACTED_EMAIL]" in out
