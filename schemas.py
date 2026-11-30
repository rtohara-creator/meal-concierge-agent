"""Strict Pydantic input/output schemas for every tool.

All tool arguments are validated against these models before any business
logic runs, and every tool returns a model serialized to a dict. This
constrains the LLM to well-formed calls and gives it predictable outputs.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DietType(str, Enum):
  """Supported dietary profiles in the synthetic recipe catalog."""

  OMNIVORE = "omnivore"
  VEGETARIAN = "vegetarian"
  VEGAN = "vegan"
  GLUTEN_FREE = "gluten_free"


class StrictModel(BaseModel):
  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------- Inputs ----------


class RecipeSearchInput(StrictModel):
  diet: DietType
  max_prep_minutes: int = Field(ge=5, le=180)
  exclude_ingredients: list[str] = Field(default_factory=list, max_length=20)


class MealPlanInput(StrictModel):
  diet: DietType
  days: int = Field(ge=1, le=7)
  servings_per_meal: int = Field(ge=1, le=8)


class GroceryListInput(StrictModel):
  recipe_ids: list[str] = Field(min_length=1, max_length=21)
  servings_per_meal: int = Field(ge=1, le=8)


class BudgetInput(StrictModel):
  grocery_items: list[str] = Field(min_length=1, max_length=100)
  weekly_budget_usd: float = Field(gt=0, le=2000)


class OrderInput(StrictModel):
  grocery_items: list[str] = Field(min_length=1, max_length=100)
  delivery_day: Literal[
      "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
      "sunday"
  ]


class PreferenceInput(StrictModel):
  diet: DietType
  disliked_ingredients: list[str] = Field(default_factory=list, max_length=20)
  weekly_budget_usd: float = Field(gt=0, le=2000)


# ---------- Outputs ----------


class ToolError(StrictModel):
  """Guided error returned to the LLM instead of raising."""

  status: Literal["error"] = "error"
  error_code: str
  message: str
  recovery_instructions: str
  allowed_values: list[str] = Field(default_factory=list)


class Recipe(StrictModel):
  recipe_id: str
  name: str
  diet_tags: list[DietType]
  prep_minutes: int
  ingredients: list[str]


class RecipeSearchResult(StrictModel):
  status: Literal["success"] = "success"
  recipes: list[Recipe]


class MealPlanDay(StrictModel):
  day: int
  recipe_id: str
  recipe_name: str


class MealPlanResult(StrictModel):
  status: Literal["success"] = "success"
  diet: DietType
  servings_per_meal: int
  plan: list[MealPlanDay]


class GroceryListResult(StrictModel):
  status: Literal["success"] = "success"
  items: list[str]


class BudgetResult(StrictModel):
  status: Literal["success"] = "success"
  estimated_total_usd: float
  weekly_budget_usd: float
  within_budget: bool


class OrderResult(StrictModel):
  status: Literal["success"] = "success"
  order_id: str
  item_count: int
  delivery_day: str


class PreferenceResult(StrictModel):
  status: Literal["success"] = "success"
  saved: PreferenceInput
