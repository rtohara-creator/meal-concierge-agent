"""CLI runner with persistent sessions and long-term memory.

Usage:
  python main.py
"""

from __future__ import annotations

import asyncio
import uuid

from google.adk.memory import InMemoryMemoryService, VertexAiMemoryBankService
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types

from meal_concierge import config
from meal_concierge.agent import app
from meal_concierge.observability import log_event

USER_ID = "demo-user"


def build_memory_service():
  """Vertex AI Memory Bank in the cloud, in-memory fallback locally."""
  if config.AGENT_ENGINE_ID:
    return VertexAiMemoryBankService(
        project=config.GOOGLE_CLOUD_PROJECT,
        location=config.GOOGLE_CLOUD_LOCATION,
        agent_engine_id=config.AGENT_ENGINE_ID,
    )
  return InMemoryMemoryService()


async def main() -> None:
  # Persistent session state (SQLite locally, Cloud SQL in production).
  session_service = DatabaseSessionService(db_url=config.resolve_session_db_url())
  runner = Runner(app=app, session_service=session_service, memory_service=build_memory_service())
  session = await session_service.create_session(
      app_name=app.name, user_id=USER_ID, session_id=str(uuid.uuid4())
  )
  print("Meal Concierge (type 'quit' to exit)")
  while True:
    text = input("you> ").strip()
    if text.lower() in {"quit", "exit"}:
      break
    message = types.Content(role="user", parts=[types.Part(text=text)])
    async for event in runner.run_async(user_id=USER_ID, session_id=session.id, new_message=message):
      for call in event.get_function_calls() or []:
        if call.name == "adk_request_confirmation":
          # Human-in-the-loop stop before a high-stakes action.
          answer = input("CONFIRM simulated order? [y/N] ").strip().lower() == "y"
          log_event("HUMAN_CONFIRMATION", approved=answer)
          confirm = types.Content(role="user", parts=[types.Part(
              function_response=types.FunctionResponse(
                  id=call.id, name="adk_request_confirmation", response={"confirmed": answer},
              )
          )])
          async for e2 in runner.run_async(user_id=USER_ID, session_id=session.id, new_message=confirm):
            if e2.is_final_response() and e2.content and e2.content.parts:
              print("agent>", e2.content.parts[0].text)
      if event.is_final_response() and event.content and event.content.parts:
        text_out = event.content.parts[0].text
        if text_out:
          print("agent>", text_out)
  await runner.close()


if __name__ == "__main__":
  asyncio.run(main())
