"""Checked result: after a phone task says it is done, one look at the final screen confirms the answer or questions it (like Artemis's Checker).

One model call with the goal, the worker's answer and the last recorded screen. Three verdicts: confirmed (the screen shows it), contradicted (the screen
shows something else), unclear (the screen cannot tell, for example the value was read on an earlier screen). Any failure returns None: the check never
blocks or changes a task, it only adds a badge and, when the screen disagrees, an honest note to the result. RESULT_CHECK=off turns it off.
"""
import json
import logging
import os
import re
from pathlib import Path

log = logging.getLogger("agent.checker")
ENABLED = os.environ.get("RESULT_CHECK", "on") != "off"
VERDICTS = ("confirmed", "contradicted", "unclear")
SYSTEM = ("You check the work of a phone agent. You see the phone's final screen. Judge only from what the screenshot shows, never from what the agent claims. "
          'Reply with only JSON: {"verdict": "confirmed" | "contradicted" | "unclear", "why": "<at most 14 words>"}. '
          "confirmed: the screen shows the goal was met and the answer matches it. contradicted: the screen shows the goal was not met or the answer is wrong. "
          "unclear: this screen cannot show it either way (the value was read on another screen, or the change is not visible here).")


def last_screen(trace_dir: str | Path) -> bytes | None:
    shots = sorted(Path(trace_dir).glob("step[0-9][0-9].png"))
    try:
        return shots[-1].read_bytes() if shots else None
    except OSError:
        return None


def parse(reply: str) -> dict | None:
    m = re.search(r"\{.*\}", reply or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    verdict = str(data.get("verdict", "")).strip().lower()
    if verdict not in VERDICTS:
        return None
    return {"verdict": verdict, "why": " ".join(str(data.get("why", "")).split())[:140]}


def check(model, goal: str, answer: str, screen: bytes | None) -> dict | None:
    if not ENABLED or model is None or not screen or not answer:
        return None
    prompt = f"Goal given to the agent:\n{goal[:600]}\n\nThe agent's final answer:\n{answer[:800]}\n\nDoes the final screen confirm it?"
    try:
        return parse(model.complete(SYSTEM, prompt, screen, max_tokens=200))
    except Exception as e:  # a busy or refused model: no badge, the task stands as it is
        log.warning("result check failed: %s", type(e).__name__)
        return None


def note(result: dict | None) -> str:
    """The line added to the task's result when the final screen disagrees, so the bot does not report more than the phone shows."""
    if result and result["verdict"] == "contradicted":
        return f"\n(Checked on the final screen: not confirmed. {result['why']})"
    return ""
