"""Artemis-inspired features: the tap safety check, step labels for the timeline, the checked result, the finished-task timeline and its replay API."""
import json
import unittest
from pathlib import Path

from agent import checker
from agent.device import Element
from agent.loop import tap_check, target_label


class Screen:
    """A phone whose element list can change between the model's look and the tap."""
    def __init__(self, elements):
        self.now = elements

    def elements(self):
        return self.now


SEARCH = Element(3, "Search", (300, 200), True)
OK = Element(4, "OK", (500, 900), True)


class TapCheck(unittest.TestCase):
    def test_a_target_still_in_place_is_tapped_as_planned(self):
        self.assertEqual(tap_check(Screen([SEARCH, OK]), {"type": "tap", "element": 3}, [SEARCH, OK], 1.0), ("ok", None, "Search"))

    def test_a_target_that_moved_is_re_aimed_at_its_new_place(self):
        moved = Element(9, "Search", (300, 460), True)  # a banner pushed it down while the model was thinking
        verdict, where, label = tap_check(Screen([moved]), {"type": "tap", "element": 3}, [SEARCH], 1.0)
        self.assertEqual((verdict, where, label), ("moved", (300, 460), "Search"))

    def test_a_coordinate_tap_keeps_its_offset_from_the_element(self):
        moved = Element(9, "Search", (300, 460), True)
        verdict, where, _ = tap_check(Screen([moved]), {"type": "tap", "x": 155, "y": 105}, [SEARCH], 2.0)  # screenshot is half size: (310, 210) on the phone
        self.assertEqual((verdict, where), ("moved", (310, 470)))

    def test_a_target_that_is_gone_is_not_tapped(self):
        dialog = Element(1, "Allow notifications?", (360, 800), False)
        self.assertEqual(tap_check(Screen([dialog]), {"type": "tap", "element": 3}, [SEARCH], 1.0)[0], "gone")

    def test_what_it_cannot_judge_is_never_blocked(self):
        self.assertEqual(tap_check(Screen([]), {"type": "tap", "element": 3}, [SEARCH], 1.0)[0], "ok")  # no element list (a game, a web canvas)
        self.assertEqual(tap_check(Screen([OK]), {"type": "tap", "x": 10, "y": 10}, [SEARCH], 1.0)[0], "ok")  # a tap on nothing labelled
        self.assertEqual(tap_check(object(), {"type": "tap", "element": 3}, [SEARCH], 1.0)[0], "ok")  # a phone without an element list


class Labels(unittest.TestCase):
    def test_steps_name_what_they_act_on_but_never_what_was_typed(self):
        self.assertEqual(target_label({"type": "tap", "element": 3}, [SEARCH], 1.0), "Search")
        self.assertEqual(target_label({"type": "open_settings", "page": "date_time"}, [], 1.0), "date time")
        self.assertEqual(target_label({"type": "type", "text": "my secret"}, [], 1.0), "")

    def test_an_unlabelled_container_is_not_shown_by_its_class_name(self):
        box = Element(7, "LinearLayout", (100, 100), True)
        self.assertEqual(target_label({"type": "tap", "element": 7}, [box], 1.0), "")


class Model:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def complete(self, system, prompt, image=None, max_tokens=0):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


class Checked(unittest.TestCase):
    def test_the_verdict_is_read_from_the_reply(self):
        got = checker.check(Model('Sure: {"verdict": "confirmed", "why": "Alarm 7:15 shown and switched on"}'), "set alarm", "Alarm set", b"png")
        self.assertEqual(got, {"verdict": "confirmed", "why": "Alarm 7:15 shown and switched on"})
        self.assertEqual(checker.note(got), "")

    def test_a_contradiction_is_added_to_the_result(self):
        got = checker.check(Model('{"verdict": "contradicted", "why": "Wi-Fi is still off"}'), "turn wifi on", "Wi-Fi on", b"png")
        self.assertIn("not confirmed. Wi-Fi is still off", checker.note(got))

    def test_anything_odd_gives_no_badge_and_never_breaks_the_task(self):
        self.assertIsNone(checker.check(Model("I think it worked"), "g", "a", b"png"))
        self.assertIsNone(checker.check(Model('{"verdict": "maybe"}'), "g", "a", b"png"))
        self.assertIsNone(checker.check(Model(RuntimeError("busy")), "g", "a", b"png"))
        m = Model('{"verdict": "confirmed"}')
        self.assertIsNone(checker.check(m, "g", "a", None))  # no screen recorded: no call at all
        self.assertEqual(m.calls, 0)


class Timeline(unittest.TestCase):
    def test_a_finished_task_keeps_its_steps_check_and_replay(self):
        from test_chat import Spark, Worker, act, msgs, say, setup, until
        worker = Worker(act(type="tap", x=10, y=10), act(type="done", answer="80%"))
        worker.replies.append('{"verdict": "confirmed", "why": "Battery 80% shown"}')  # the check after "done" reads the final screen
        spark = Spark(act(type="mobile_task", goal="read the battery level", say="ok"), act(type="reply", text="80%"))
        c, phone, bot, app = setup(spark, worker)
        say(c, bot, "battery")
        until(lambda: any(m["kind"] == "task" for m in msgs(c, bot)))
        task = next(m for m in msgs(c, bot) if m["kind"] == "task")
        meta = task["meta"]
        self.assertEqual(meta["status"], "done")
        self.assertEqual([s["type"] for s in meta["steps"]], ["tap", "done"])
        self.assertEqual(meta["check"], {"verdict": "confirmed", "why": "Battery 80% shown"})
        steps = c.get(f"/api/jobs/{meta['job_id']}/steps").json()
        self.assertEqual([s["n"] for s in steps["steps"]], [1, 2])
        self.assertNotIn("text", json.dumps(steps["steps"]))
        r = c.get(f"/api/jobs/{meta['job_id']}/steps/1.png")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))

    def test_the_replay_api_reads_only_a_real_tasks_own_folder(self):
        from test_chat import Spark, setup
        c, phone, bot, app = setup(Spark())
        self.assertEqual(c.get("/api/jobs/..%2F..%2Fetc/steps").status_code, 404)
        self.assertEqual(c.get("/api/jobs/deadbeef00/steps").status_code, 404)
        self.assertEqual(c.get("/api/jobs/deadbeef00/steps/1.png").status_code, 404)


if __name__ == "__main__":
    unittest.main()
