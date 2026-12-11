"""Mobile Agent as an MCP server: coding assistants (Claude Code, Cursor, Codex, Windsurf...) run tasks on the owner's phones through the running app.

    claude mcp add mobile-agent -e MOBILE_AGENT_URL=http://127.0.0.1:8001 -- uv run --directory /path/to/mobile-agent python -m agent.mcp_server

It speaks MCP over stdio (JSON-RPC 2.0, one message per line: initialize, tools/list, tools/call, ping) and talks to the app's HTTP API, so every task goes
through the same queue, phones, approvals, vault and spend ledger as the web app. Questions and approvals are never answered here: they wait for the owner
in the web app's "Coding assistant" bot, and task_status says so. The app's URL is MOBILE_AGENT_URL (default http://127.0.0.1:$PORT, PORT 8000); its token
is APP_TOKEN, else the one the app generated in data/.app_token.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROTOCOL = "2025-06-18"
ACTIVE = ("queued", "running", "waiting", "parked")
ROOT = Path(__file__).resolve().parent.parent

TOOLS = [
    {"name": "run_task", "description": "Run a task on the owner's Android phone in plain language (open apps, read screens, fill forms, change settings). "
     "Waits for the result up to wait_seconds; a task that needs the owner's approval or an answer pauses until they answer in the Mobile Agent web app.",
     "inputSchema": {"type": "object", "properties": {"goal": {"type": "string", "description": "What to do on the phone, as you would tell a person."},
                                                       "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 600, "default": 240,
                                                                        "description": "How long to wait for the result; 0 returns at once with the task id."}},
                     "required": ["goal"]}},
    {"name": "task_status", "description": "Status and result of a phone task: queued, running, waiting (for the owner), done, failed, cancelled.",
     "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "task_steps", "description": "The steps a phone task took: each action and the agent's reason (typed text is never included).",
     "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]}},
    {"name": "screenshot", "description": "A screenshot of the phone right now (it is woken if it sleeps).",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "phone_state", "description": "Whether the phone is on, asleep or busy, and what is queued.",
     "inputSchema": {"type": "object", "properties": {}}},
]


class AppError(Exception):
    pass


class App:
    def __init__(self, url: str | None = None, token: str | None = None, opener=urllib.request.urlopen):
        self.url = (url or os.environ.get("MOBILE_AGENT_URL") or f"http://127.0.0.1:{os.environ.get('PORT', '8000')}").rstrip("/")
        self.token = token if token is not None else os.environ.get("APP_TOKEN") or self._saved_token()
        self.open = opener

    @staticmethod
    def _saved_token() -> str:
        try:
            return (ROOT / "data" / ".app_token").read_text().strip()
        except OSError:
            return ""

    def call(self, path: str, body: dict | None = None, raw: bool = False, timeout: float = 30):
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None, method="POST" if body is not None else "GET",
                                     headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + self.token} if self.token else {})})
        try:
            with self.open(req, timeout=timeout) as r:
                data = r.read()
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}").get("detail")
            except ValueError:
                detail = None
            if e.code == 401:
                raise AppError("The Mobile Agent app refused the token: set APP_TOKEN to the app's token.") from None
            raise AppError(f"The app answered {e.code}: {detail or e.reason}") from None
        except (urllib.error.URLError, OSError) as e:
            raise AppError(f"Mobile Agent is not reachable at {self.url} ({getattr(e, 'reason', e)}). Start it, or set MOBILE_AGENT_URL.") from None
        return data if raw else json.loads(data or b"{}")


def _text(obj) -> dict:
    return {"content": [{"type": "text", "text": obj if isinstance(obj, str) else json.dumps(obj, indent=2)}]}


def run_tool(app: App, name: str, args: dict, sleep=time.sleep, clock=time.time) -> dict:
    if name == "run_task":
        goal = str(args.get("goal", "")).strip()
        if len(goal) < 3:
            raise AppError("Say what to do on the phone.")
        task = app.call("/api/tasks", {"goal": goal})
        wait = max(0, min(int(args.get("wait_seconds", 240) or 0), 600))
        end, st = clock() + wait, app.call(f"/api/tasks/{task['task_id']}")
        while st["status"] in ACTIVE and not st.get("waiting_for_owner") and clock() < end:
            sleep(3)
            st = app.call(f"/api/tasks/{task['task_id']}")
        if st.get("waiting_for_owner"):
            st["note"] = "Paused for the owner: they answer in the Mobile Agent web app (bot 'Coding assistant'). Call task_status later."
        elif st["status"] in ACTIVE:
            st["note"] = "Still running. Call task_status with this task_id."
        return _text(st)
    if name == "task_status":
        return _text(app.call(f"/api/tasks/{args.get('task_id', '')}"))
    if name == "task_steps":
        return _text(app.call(f"/api/jobs/{args.get('task_id', '')}/steps"))
    if name == "screenshot":
        png = app.call("/api/device/screenshot", raw=True, timeout=90)
        return {"content": [{"type": "image", "data": base64.b64encode(png).decode(), "mimeType": "image/png"}]}
    if name == "phone_state":
        s = app.call("/api/mobile/state")
        return _text({"state": s.get("state"), "power": (s.get("phone") or {}).get("power"), "queued": s.get("queued"),
                      "queue": [q.get("goal") for q in s.get("queue", [])]})
    raise AppError(f"unknown tool {name}")


def handle(app: App, msg: dict) -> dict | None:
    """One JSON-RPC message in, its answer out (None for a notification)."""
    mid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
    if mid is None:
        return None  # notifications/initialized and the like
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "mobile-agent", "version": "1.0"},
                  "instructions": "Run tasks on the owner's Android phone. Approvals and questions are answered by the owner in the Mobile Agent web app."}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        try:
            result = run_tool(app, params.get("name", ""), params.get("arguments") or {})
        except AppError as e:
            result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main(stdin=sys.stdin, stdout=sys.stdout) -> None:
    app = App()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            out = handle(app, msg)
        if out is not None:
            stdout.write(json.dumps(out) + "\n")
            stdout.flush()


if __name__ == "__main__":
    main()
