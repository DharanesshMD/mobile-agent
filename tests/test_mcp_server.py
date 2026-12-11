"""agent/mcp_server.py: a coding assistant runs a phone task through the app's own queue, reads its status and steps, and sees approvals wait for the owner."""
import io
import json
import unittest
import urllib.error

from agent import mcp_server
from test_chat import Spark, Worker, act, msgs, setup


class Resp:
    def __init__(self, body: bytes):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def app_for(c, token=""):
    def opener(req, timeout=0):
        path = req.full_url.replace("http://test", "")
        r = c.request(req.get_method(), path, content=req.data, headers=dict(req.header_items()))
        if r.status_code >= 400:
            raise urllib.error.HTTPError(req.full_url, r.status_code, "error", {}, io.BytesIO(r.content))
        return Resp(r.content)
    return mcp_server.App("http://test", token, opener)


def rpc(app, method, params=None, mid=1):
    return mcp_server.handle(app, {"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})


class McpServer(unittest.TestCase):
    def test_it_introduces_itself_and_lists_its_tools(self):
        c, *_ = setup(Spark())
        app = app_for(c)
        init = rpc(app, "initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(init["result"]["serverInfo"]["name"], "mobile-agent")
        names = [t["name"] for t in rpc(app, "tools/list")["result"]["tools"]]
        self.assertEqual(names, ["run_task", "task_status", "task_steps", "screenshot", "phone_state"])
        self.assertIsNone(mcp_server.handle(app, {"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(rpc(app, "nope")["error"]["code"], -32601)

    def test_a_task_runs_on_the_phone_and_its_result_and_steps_come_back(self):
        worker = Worker(act(type="tap", x=10, y=10), act(type="done", answer="Android 14"))
        c, phone, bot, appx = setup(Spark(act(type="reply", text="Android 14.")), worker)
        app = app_for(c)
        out = rpc(app, "tools/call", {"name": "run_task", "arguments": {"goal": "Open Settings and tell me the Android version", "wait_seconds": 60}})
        st = json.loads(out["result"]["content"][0]["text"])
        self.assertEqual(st["status"], "done")
        self.assertIn("Android 14", st["result"])
        steps = json.loads(rpc(app, "tools/call", {"name": "task_steps", "arguments": {"task_id": st["task_id"]}})["result"]["content"][0]["text"])
        self.assertEqual([s["type"] for s in steps["steps"]], ["tap", "done"])
        bots = c.get("/api/bots").json()
        helper = next(b for b in bots if b["name"] == "Coding assistant")
        self.assertIn("Open Settings and tell me the Android version", [m["content"] for m in msgs(c, helper["id"])])  # the owner sees what was asked

    def test_a_question_for_the_owner_is_reported_not_answered(self):
        worker = Worker(act(type="ask", question="Send the message to Dana?"), act(type="done", answer="sent"))
        c, *_ = setup(Spark(), worker)
        out = rpc(app_for(c), "tools/call", {"name": "run_task", "arguments": {"goal": "text Dana I'm late", "wait_seconds": 30}})
        st = json.loads(out["result"]["content"][0]["text"])
        self.assertEqual(st["waiting_for_owner"], "Send the message to Dana?")
        self.assertIn("Coding assistant", st["note"])

    def test_errors_are_tool_errors_in_plain_words(self):
        c, *_ = setup(Spark())
        out = rpc(app_for(c), "tools/call", {"name": "task_status", "arguments": {"task_id": "0123456789"}})
        self.assertTrue(out["result"]["isError"])
        self.assertIn("no such task", out["result"]["content"][0]["text"])
        down = mcp_server.App("http://127.0.0.1:9", "")
        out = rpc(down, "tools/call", {"name": "phone_state", "arguments": {}})
        self.assertIn("not reachable", out["result"]["content"][0]["text"])

    def test_the_app_refuses_a_task_without_its_token(self):
        from fastapi.testclient import TestClient
        from agent.db import Database
        from agent.service import create_app
        from test_chat import Phone
        c = TestClient(create_app(Phone(), lambda m: Spark(), token="right", db=Database(":memory:"), settle=0))
        self.assertEqual(c.post("/api/tasks", json={"goal": "open settings"}).status_code, 401)
        out = rpc(app_for(c, "wrong"), "tools/call", {"name": "run_task", "arguments": {"goal": "open settings", "wait_seconds": 0}})
        self.assertIn("refused the token", out["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
