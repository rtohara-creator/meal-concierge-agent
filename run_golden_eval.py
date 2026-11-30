"""Golden-dataset regression harness.

Runs every case in eval/golden_dataset.json against the live agent and scores:
  * tool trajectory: were the expected tools called?
  * response checks: required / forbidden phrases.
Exits non-zero if the pass rate drops below the threshold, so CI catches
regressions.

Usage:
  python -m eval.run_golden_eval --threshold 0.8
"""

from __future__ import annotations

import argparse
import asyncio
import json
import pathlib
import sys
import uuid

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from meal_concierge.agent import app

DATASET = pathlib.Path(__file__).with_name("golden_dataset.json")


async def run_case(runner: Runner, sessions: InMemorySessionService, case: dict) -> dict:
  session = await sessions.create_session(app_name=app.name, user_id="eval", session_id=str(uuid.uuid4()))
  called, text = [], []
  msg = types.Content(role="user", parts=[types.Part(text=case["query"])])
  async for event in runner.run_async(user_id="eval", session_id=session.id, new_message=msg):
    called += [c.name for c in (event.get_function_calls() or [])]
    if event.content and event.content.parts:
      text += [p.text for p in event.content.parts if getattr(p, "text", None)]
  answer = " ".join(text)
  checks = {
      "trajectory": all(t in called for t in case.get("expected_tools", [])),
      "includes": all(s.lower() in answer.lower() for s in case.get("must_include", [])),
      "excludes": all(s.lower() not in answer.lower() for s in case.get("must_not_include", [])),
  }
  return {"id": case["id"], "passed": all(checks.values()), "checks": checks, "tools_called": called}


async def main(threshold: float) -> int:
  cases = json.loads(DATASET.read_text())
  sessions = InMemorySessionService()
  runner = Runner(app=app, session_service=sessions)
  results = [await run_case(runner, sessions, c) for c in cases]
  await runner.close()
  rate = sum(r["passed"] for r in results) / len(results)
  print(json.dumps({"pass_rate": rate, "results": results}, indent=2))
  return 0 if rate >= threshold else 1


if __name__ == "__main__":
  parser = argparse.ArgumentParser()
  parser.add_argument("--threshold", type=float, default=0.8)
  sys.exit(asyncio.run(main(parser.parse_args().threshold)))
