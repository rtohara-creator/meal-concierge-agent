"""Structured JSON logging, PII redaction, and OpenTelemetry tracing."""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import sys
from typing import Any, Callable

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

SERVICE_NAME = "meal-concierge-agent"

# ---------------------------------------------------------------------------
# PII redaction
# ---------------------------------------------------------------------------

_PII_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("PHONE", re.compile(r"\+?\d{1,2}[\s.-]?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}")),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]*?){13,16}\b")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("STREET_ADDRESS", re.compile(
        r"\b\d{1,5}\s+\w+(?:\s\w+)*\s(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Ln|Lane|Dr|Drive)\b",
        re.IGNORECASE,
    )),
]


def redact_pii(text: str) -> str:
  """Replaces PII in text with typed placeholders such as [REDACTED_EMAIL].

  Uses local regex detectors by default. When USE_CLOUD_DLP=true, the
  Google Cloud Sensitive Data Protection (DLP) API is used instead.
  """
  if not text:
    return text
  if os.getenv("USE_CLOUD_DLP", "false").lower() == "true":
    try:
      return _redact_with_cloud_dlp(text)
    except Exception:  # Fall back to local regex if DLP is unavailable.
      pass
  for label, pattern in _PII_PATTERNS:
    text = pattern.sub(f"[REDACTED_{label}]", text)
  return text


def _redact_with_cloud_dlp(text: str) -> str:
  from google.cloud import dlp_v2  # Imported lazily; optional dependency.

  client = dlp_v2.DlpServiceClient()
  project = os.environ["GOOGLE_CLOUD_PROJECT"]
  response = client.deidentify_content(
      request={
          "parent": f"projects/{project}/locations/global",
          "inspect_config": {
              "info_types": [
                  {"name": n} for n in (
                      "EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD_NUMBER",
                      "US_SOCIAL_SECURITY_NUMBER", "STREET_ADDRESS",
                  )
              ]
          },
          "deidentify_config": {
              "info_type_transformations": {
                  "transformations": [
                      {"primitive_transformation": {"replace_with_info_type_config": {}}}
                  ]
              }
          },
          "item": {"value": text},
      }
  )
  return response.item.value


def redact_obj(obj: Any) -> Any:
  """Recursively redacts PII from strings inside dicts/lists."""
  if isinstance(obj, str):
    return redact_pii(obj)
  if isinstance(obj, dict):
    return {k: redact_obj(v) for k, v in obj.items()}
  if isinstance(obj, (list, tuple)):
    return [redact_obj(v) for v in obj]
  return obj


# ---------------------------------------------------------------------------
# Structured JSON logging
# ---------------------------------------------------------------------------


class JsonFormatter(logging.Formatter):
  """Emits one JSON object per log line, compatible with Cloud Logging."""

  def format(self, record: logging.LogRecord) -> str:
    span_ctx = trace.get_current_span().get_span_context()
    payload: dict[str, Any] = {
        "severity": record.levelname,
        "message": redact_pii(record.getMessage()),
        "logger": record.name,
        "service": SERVICE_NAME,
        "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
    }
    if span_ctx.is_valid:
      payload["trace_id"] = format(span_ctx.trace_id, "032x")
      payload["span_id"] = format(span_ctx.span_id, "016x")
    extra = getattr(record, "fields", None)
    if extra:
      payload.update(redact_obj(extra))
    return json.dumps(payload, default=str)


def get_logger(name: str = SERVICE_NAME) -> logging.Logger:
  logger = logging.getLogger(name)
  if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))
    logger.propagate = False
  return logger


def log_event(event: str, **fields: Any) -> None:
  """Logs a structured event with arbitrary (PII-redacted) metadata."""
  get_logger().info(event, extra={"fields": {"event": event, **fields}})


# ---------------------------------------------------------------------------
# OpenTelemetry tracing
# ---------------------------------------------------------------------------

_tracer_initialized = False


def init_tracing() -> None:
  """Configures OpenTelemetry. Exports to Cloud Trace when enabled."""
  global _tracer_initialized
  if _tracer_initialized:
    return
  provider = TracerProvider(resource=Resource.create({"service.name": SERVICE_NAME}))
  if os.getenv("ENABLE_CLOUD_TRACE", "false").lower() == "true":
    from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

    provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
  elif os.getenv("OTEL_CONSOLE_EXPORT", "false").lower() == "true":
    provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
  trace.set_tracer_provider(provider)
  _tracer_initialized = True


tracer = trace.get_tracer(SERVICE_NAME)


def traced_tool(func: Callable[..., Any]) -> Callable[..., Any]:
  """Wraps a tool in an OpenTelemetry span linked to the parent request span."""

  @functools.wraps(func)
  def wrapper(*args: Any, **kwargs: Any) -> Any:
    with tracer.start_as_current_span(f"tool.{func.__name__}") as span:
      span.set_attribute("tool.name", func.__name__)
      result = func(*args, **kwargs)
      if isinstance(result, dict):
        span.set_attribute("tool.status", str(result.get("status")))
      return result

  return wrapper
