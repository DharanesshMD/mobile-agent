"""What the owner sees when things go wrong: model errors in plain words, a crashed task that says so, and no "ready" phone that is not there."""
import unittest

from agent.jobs import JobManager as JobQueue
from agent.model import ModelError, friendly
from test_chat import Spark, Worker, act, msgs, say, setup, texts, until


class FriendlyModelErrors(unittest.TestCase):
    def test_each_cause_says_what_to_do_and_never_shows_a_class_name(self):
        cases = {
            "META_API_KEY is not set (put it in .env)": "Open Setup",
            "HTTP 401: {\"error\": \"bad key\"}": "refused",
            "HTTP 403: nope": "refused",
            "HTTP 429: slow down": "busy",
            "HTTP 503: down": "on its side",
            "[Errno 8] nodename nor servname provided": "internet connection",
        }
        for raw, hint in cases.items():
            text = friendly(ModelError(raw))
            self.assertIn(hint, text, raw)
            self.assertNotIn("ModelError", text)
            self.assertNotIn("{", text)  # no response body

    def test_an_unexpected_error_keeps_the_generic_sentence(self):
        self.assertIn("KeyError", friendly(KeyError("x")))


class BrokenWorker(Worker):
    def complete(self, system, prompt, image=None, max_tokens=0):
        raise ModelError("HTTP 401: invalid key")


class CrashedTask(unittest.TestCase):
    def test_a_task_that_crashes_is_reported_in_the_chat_and_its_working_line_goes(self):
        spark = Spark(act(type="mobile_task", goal="open settings", say="On it"), act(type="reply", text="It did not work: the key was refused."))
        c, _, bot, app = setup(spark, BrokenWorker())
        say(c, bot, "open settings")
        job = until(lambda: next((j for j in c.get(f"/api/bots/{bot}/jobs").json() if j["status"] == "failed"), None))
        self.assertIn("refused", job["result"])
        self.assertNotIn("ModelError", job["result"])
        until(lambda: not any(m["kind"] == "status" for m in msgs(c, bot)))  # no "Working… Stop" line left behind
        until(lambda: any("key was refused" in t for t in texts(c, bot)))  # the orchestrator was told, so the owner hears about it


    def test_an_unexpected_crash_outside_the_worker_is_also_reported(self):
        spark = Spark(act(type="mobile_task", goal="open settings", say="On it"), act(type="reply", text="That task broke, sorry."))
        c, _, bot, app = setup(spark)
        def boom(jr):
            raise RuntimeError("boom")
        app.state.jobs._execute = boom
        say(c, bot, "open settings")
        job = until(lambda: next((j for j in c.get(f"/api/bots/{bot}/jobs").json() if j["status"] == "failed"), None))
        self.assertIn("unexpected error (RuntimeError)", job["result"])
        until(lambda: not any(m["kind"] == "status" for m in msgs(c, bot)))
        until(lambda: any("broke" in t for t in texts(c, bot)))


class NoPhone(unittest.TestCase):
    def _queue(self, device):
        q = JobQueue.__new__(JobQueue)
        q._present_cache = None
        return q, device

    def test_a_fake_phone_without_adb_counts_as_present(self):
        q, dev = self._queue(object())
        self.assertTrue(q._shared_phone_present(dev))

    def test_no_device_is_not_present(self):
        q, _ = self._queue(None)
        self.assertFalse(q._shared_phone_present(None))

    def test_an_adb_phone_that_does_not_answer_is_not_present(self):
        class Adb:
            base = ["false-adb-that-does-not-exist-xyz"]
        q, dev = self._queue(Adb())
        self.assertFalse(q._shared_phone_present(dev))


if __name__ == "__main__":
    unittest.main()
