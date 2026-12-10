"""Going in circles: a worker that only brings back screens it has already seen is told to stop, then stopped, and the task is not retried.
Also: an event cannot be added on a phone without a calendar account, so the worker is told why at once."""
import unittest
from unittest import mock

from agent.device import Device, Element
from agent.graph import STUCK_PREFIX, run as run_graph
from agent.loop import STALE_HINT_AT, STALE_LIMIT, execute, is_new_screen, label_key, stale_count
from test_chat import Spark, Worker, act, say, setup, texts, until
from test_intents import FakePhone
from test_service import Phone, png

TAP = {"type": "tap", "element": 0}


class TwoScreens(Phone):
    """Every tap flips between two very different screens with the same words: the calendar form that opens and closes again."""
    def screenshot(self):
        return png(0 if self.i % 2 else 255)


class Typing(Phone):
    """Filling a form: the picture changes only by a shade (not enough to count as a new screen), but each step puts new text in a field."""
    def screenshot(self):
        return png(10 + self.i % 2)

    def elements(self):
        return [Element(0, "Name: " + "x" * self.i, (540, 1800), True)]


class Rules(unittest.TestCase):
    def test_moves_count_waits_do_not_and_the_owner_resets(self):
        self.assertEqual(stale_count(3, "tap", False), 4)
        self.assertEqual(stale_count(3, "intent", False), 4)
        self.assertEqual(stale_count(3, "wait", False), 3)
        self.assertEqual(stale_count(3, "capture", False), 3)
        self.assertEqual(stale_count(3, "ask", False), 0)
        self.assertEqual(stale_count(3, "tap", True), 0)

    def test_a_screen_is_new_when_its_words_or_its_picture_are_new(self):
        sig, other = bytes([10] * 100), bytes([200] * 100)
        key = label_key([Element(0, "Nothing planned", (1, 1), True)])
        self.assertFalse(is_new_screen(sig, key, [other, sig], ["k", key]))
        self.assertTrue(is_new_screen(sig, label_key([Element(0, "Dentist cleaning", (1, 1), True)]), [sig], [key]))
        self.assertTrue(is_new_screen(sig, key, [other], [key]))
        self.assertTrue(is_new_screen(sig, key, [], []))


class Worker_(unittest.TestCase):
    def test_the_worker_is_warned_then_stopped_when_it_goes_round_the_same_screens(self):
        model = Worker(*([TAP] * 40))
        res = run_graph("add the event", TwoScreens(), model, max_steps=40, settle=0)
        self.assertEqual(res.status, "failed")
        self.assertTrue(res.answer.startswith(STUCK_PREFIX))
        self.assertIn(f"last {STALE_LIMIT} actions", res.answer)
        self.assertEqual(len(model.prompts), STALE_LIMIT + 1)  # two first sights, then the limit: far short of the 40-step budget
        warned = [i for i, p in enumerate(model.prompts) if "STOP GOING IN CIRCLES" in p]
        self.assertEqual(warned[0], STALE_HINT_AT + 1)

    def test_filling_a_form_is_progress_even_when_the_picture_hardly_changes(self):
        res = run_graph("fill the form", Typing(), Worker(*([TAP] * 20 + [{"type": "done", "answer": "filled"}])), max_steps=30, settle=0)
        self.assertEqual(res.status, "done")

    def test_a_budget_that_runs_out_while_circling_says_so_instead_of_max_steps(self):
        res = run_graph("add the event", TwoScreens(), Worker(*([TAP] * 20)), max_steps=STALE_HINT_AT + 3, settle=0)
        self.assertEqual(res.status, "failed")
        self.assertTrue(res.answer.startswith(STUCK_PREFIX))

    def test_a_budget_that_runs_out_while_making_progress_stays_max_steps(self):
        res = run_graph("fill the form", Typing(), Worker(*([TAP] * 20)), max_steps=8, settle=0)
        self.assertEqual(res.status, "max_steps")


class Calendar(unittest.TestCase):
    EVENT = {"type": "intent", "kind": "insert_event", "title": "Dentist", "start": "2026-12-15 10:00", "minutes": 60}

    def test_no_calendar_account_stops_before_the_form_opens(self):
        ph = FakePhone()
        ph.calendar_count = lambda: 0
        with self.assertRaises(ValueError) as cm:
            execute(ph, self.EVENT, [], 2.0, (720, 1600))
        self.assertIn("no calendar account", str(cm.exception))
        self.assertIn("sign in", str(cm.exception))
        self.assertEqual(ph.started, [])

    def test_a_phone_with_a_calendar_or_one_that_cannot_tell_opens_the_form(self):
        for count in (2, None):
            ph = FakePhone()
            ph.calendar_count = lambda c=count: c
            self.assertIn("calendar event form opened", execute(ph, self.EVENT, [], 2.0, (720, 1600)))
            self.assertEqual(len(ph.started), 1)

    def test_the_calendar_count_is_read_from_the_provider(self):
        dev = Device.__new__(Device)
        for out, want in ((b"No result found.\n", 0), (b"Row: 0 _id=1\nRow: 1 _id=3\n", 2), (b"Error while accessing provider\n", None)):
            with mock.patch.object(Device, "_run", return_value=out, create=True):
                self.assertEqual(dev.calendar_count(), want)
        with mock.patch.object(Device, "_run", side_effect=RuntimeError("offline"), create=True):
            self.assertIsNone(dev.calendar_count())


class NoRetry(unittest.TestCase):
    def test_a_task_that_went_in_circles_is_not_retried_and_the_owner_is_asked(self):
        spark = Spark(act(type="mobile_task", goal="add the dentist to the calendar", say="ok"),
                      act(type="reply", text="It kept going round the calendar screens; the phone needs a Google account. How do you want to go on?"))
        reason = STUCK_PREFIX + "the last 12 actions only brought back screens it had already seen."
        c, _, bot, app = setup(spark, Worker(act(type="fail", reason=reason)))
        say(c, bot, "add the dentist to my calendar")
        until(lambda: any("How do you want to go on?" in t for t in texts(c, bot, "assistant")))
        self.assertEqual(app.state.orch._retries[bot], 1)  # no automatic retry is left
        self.assertEqual(len(c.get(f"/api/bots/{bot}/jobs").json()), 1)
        note = str(spark.calls[-1][1])
        self.assertIn("do NOT start a retry", note)


if __name__ == "__main__":
    unittest.main()
