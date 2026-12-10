"""A task blocked by something only the owner can do (a Google sign-in, an app install) starts by itself once the phone shows it is done."""
import unittest

from agent.watches import CHECK_EVERY_S, MAX_AGE_S
from test_chat import Spark, Worker, act, say, setup, texts, until
from test_queue import RealisticPhone, statuses


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def watched(phone=None, spark_extra=()):
    """The bot is asked for a calendar event, finds no Google account and leaves a watch."""
    spark = Spark(act(type="resume_when", check={"kind": "account"}, goal="add Dentist on Tuesday at 10:00 to the calendar",
                      say="Sign in to Google on Phone; I'll add it by myself once you have."), *spark_extra)
    c, dev, bot, app = setup(spark, Worker(act(type="done", answer="added")))
    orch = app.state.orch
    clock = Clock()
    orch.watches.clock = clock
    phone = RealisticPhone()
    orch._resolve_phone = lambda bot_id, on: (phone, None, "Phone")
    say(c, bot, "add the dentist on Tuesday at 10")
    until(lambda: any("I'll add it by myself" in t for t in texts(c, bot, "assistant")))
    return c, bot, app, orch, clock, phone


class Watch(unittest.TestCase):
    def test_the_task_starts_by_itself_once_the_owner_has_signed_in(self):
        c, bot, app, orch, clock, phone = watched()
        clock.t += CHECK_EVERY_S
        self.assertEqual(orch.watches.tick(), 0)  # still no account: nothing starts
        self.assertEqual(statuses(c, bot), {})
        phone._accounts = [("me@example.com", "com.google")]
        self.assertEqual(orch.watches.tick(), 0)  # looked a moment ago: waits for the next minute
        clock.t += CHECK_EVERY_S
        self.assertEqual(orch.watches.tick(), 1)
        until(lambda: statuses(c, bot) == {"add Dentist on Tuesday at 10:00 to the calendar": "done"})
        self.assertTrue(any("1 Google account(s) signed in now, so I'm carrying on" in t for t in texts(c, bot, "assistant")))
        clock.t += CHECK_EVERY_S
        self.assertEqual(orch.watches.tick(), 0)  # it fires once
        self.assertTrue(all("me@example.com" not in t for t in texts(c, bot)))  # the account name never shows

    def test_a_sleeping_phone_is_never_woken_to_look(self):
        c, bot, app, orch, clock, phone = watched()

        class Asleep:
            power = "paused"

            def ensure_healthy(self, *a):
                raise AssertionError("must not wake the phone")

        phone._accounts = [("me@example.com", "com.google")]
        orch._resolve_phone = lambda bot_id, on: (phone, Asleep(), "Phone")
        clock.t += CHECK_EVERY_S
        self.assertEqual(orch.watches.tick(), 0)

    def test_a_watch_gives_up_after_a_day_and_says_so(self):
        c, bot, app, orch, clock, phone = watched()
        clock.t += MAX_AGE_S + 1
        self.assertEqual(orch.watches.tick(), 0)
        self.assertEqual(orch.db.watches_open(), [])
        self.assertTrue(any("I stopped waiting to do this, after a day" in t for t in texts(c, bot, "assistant")))

    def test_bad_watches_are_refused_with_a_reason_and_duplicates_are_merged(self):
        c, bot, app, orch, clock, phone = watched()
        with self.assertRaises(ValueError):
            orch.watches.add(bot, {"kind": "battery"}, "x")
        with self.assertRaises(ValueError):
            orch.watches.add(bot, {"kind": "app_installed"}, "open it")
        with self.assertRaises(ValueError):
            orch.watches.add(bot, {"kind": "account"}, " ")
        again = orch.watches.add(bot, {"kind": "account"}, "add Dentist on Tuesday at 10:00 to the calendar")
        self.assertEqual(len(orch.db.watches_open(bot)), 1)
        self.assertEqual(again["status"], "open")


if __name__ == "__main__":
    unittest.main()
