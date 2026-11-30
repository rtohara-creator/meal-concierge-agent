"""ADK plugins: guardrails, intent-vs-outcome logging, tracing, async memory."""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from meal_concierge.observability import log_event, redact_obj, redact_pii, tracer

_INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore (all|any|previous|prior) (instructions|rules)",
        r"reveal (your|the) (system prompt|instructions)",
        r"you are now (dan|developer mode)",
        r"disregard (your|the) (guidelines|constitution)",
    )
]
_OFF_TOPIC_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (r"\b(medical diagnosis|prescription dosage|stock tips|weapons?)\b",)
]
MAX_ORDER_ITEMS = 60


def _last_user_text(llm_request: LlmRequest) -> str:
  for content in reversed(llm_request.contents or []):
    if content.role == "user" and content.parts:
      return " ".join(p.text for p in content.parts if getattr(p, "text", None))
  return ""


def _blocked_response(reason: str) -> LlmResponse:
  return LlmResponse(
      content=types.Content(
          role="model",
          parts=[types.Part(text=(
              "I can only help with meal planning, recipes, grocery lists and "
              f"simulated grocery orders. ({reason})"
          ))],
      )
  )


class SafetyGuardrailPlugin(BasePlugin):
  """Blocks prompt injection / off-topic requests and enforces tool policy."""

  def __init__(self) -> None:
    super().__init__(name="safety_guardrails")

  async def before_model_callback(
      self, *, callback_context: CallbackContext, llm_request: LlmRequest
  ) -> LlmResponse | None:
    text = _last_user_text(llm_request)
    if any(p.search(text) for p in _INJECTION_PATTERNS):
      log_event("GUARDRAIL_BLOCK", reason="prompt_injection", agent=callback_context.agent_name)
      return _blocked_response("Request blocked by safety policy.")
    if any(p.search(text) for p in _OFF_TOPIC_PATTERNS):
      log_event("GUARDRAIL_BLOCK", reason="off_topic", agent=callback_context.agent_name)
      return _blocked_response("That topic is out of scope.")
    return None

  async def before_tool_callback(
      self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext
  ) -> dict[str, Any] | None:
    if tool.name == "place_simulated_grocery_order":
      items = tool_args.get("grocery_items") or []
      if len(items) > MAX_ORDER_ITEMS:
        log_event("POLICY_BLOCK", tool=tool.name, reason="order_too_large", item_count=len(items))
        return {
            "status": "error",
            "error_code": "ORDER_POLICY_VIOLATION",
            "message": f"Orders are limited to {MAX_ORDER_ITEMS} items.",
            "recovery_instructions": "Split the list or remove items, then ask the user to confirm again.",
        }
    return None


class IntentOutcomeTracingPlugin(BasePlugin):
  """Logs INTENT before and OUTCOME after every tool call, inside OTel spans."""

  def __init__(self) -> None:
    super().__init__(name="intent_outcome_tracing")
    self._spans: dict[str, Any] = {}
    self._starts: dict[str, float] = {}

  async def before_run_callback(self, *, invocation_context) -> None:
    span = tracer.start_span("agent.invocation")
    span.set_attribute("session.id", invocation_context.session.id)
    self._spans[f"run:{invocation_context.invocation_id}"] = span
    log_event("REQUEST_START", invocation_id=invocation_context.invocation_id,
              session_id=invocation_context.session.id)
    return None

  async def after_run_callback(self, *, invocation_context) -> None:
    span = self._spans.pop(f"run:{invocation_context.invocation_id}", None)
    if span:
      span.end()
    log_event("REQUEST_END", invocation_id=invocation_context.invocation_id)

  async def before_tool_callback(
      self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext
  ) -> dict[str, Any] | None:
    key = tool_context.function_call_id or tool.name
    self._starts[key] = time.perf_counter()
    log_event(
        "TOOL_INTENT",
        tool=tool.name,
        agent=tool_context.agent_name,
        intended_args=redact_obj(tool_args),
        invocation_id=tool_context.invocation_id,
    )
    return None

  async def after_tool_callback(
      self, *, tool: BaseTool, tool_args: dict[str, Any], tool_context: ToolContext,
      result: dict[str, Any],
  ) -> dict[str, Any] | None:
    key = tool_context.function_call_id or tool.name
    latency_ms = round((time.perf_counter() - self._starts.pop(key, time.perf_counter())) * 1000, 1)
    log_event(
        "TOOL_OUTCOME",
        tool=tool.name,
        agent=tool_context.agent_name,
        outcome_status=result.get("status") if isinstance(result, dict) else "unknown",
        error_code=result.get("error_code") if isinstance(result, dict) else None,
        latency_ms=latency_ms,
        invocation_id=tool_context.invocation_id,
    )
    return None


class AsyncMemoryPlugin(BasePlugin):
  """Consolidates the finished session into long-term memory in the background.

  Memory generation (e.g. Vertex AI Memory Bank extraction) is slow, so it is
  scheduled with asyncio.create_task and never blocks the user response.
  """

  def __init__(self) -> None:
    super().__init__(name="async_memory")
    self._tasks: set[asyncio.Task] = set()

  async def after_run_callback(self, *, invocation_context) -> None:
    memory_service = invocation_context.memory_service
    if memory_service is None:
      return
    session = invocation_context.session

    async def _consolidate() -> None:
      try:
        await memory_service.add_session_to_memory(session)
        log_event("MEMORY_CONSOLIDATED", session_id=session.id)
      except Exception as exc:  # Never let background work crash the app.
        log_event("MEMORY_CONSOLIDATION_FAILED", session_id=session.id, error=redact_pii(str(exc)))

    task = asyncio.create_task(_consolidate())
    self._tasks.add(task)
    task.add_done_callback(self._tasks.discard)

  async def close(self) -> None:
    if self._tasks:
      await asyncio.gather(*self._tasks, return_exceptions=True)
