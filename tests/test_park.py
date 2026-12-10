"""A task that waits on a question gives the phone to the next task and carries on when the owner answers, however late; the owner's own requests go before routine runs."""
import time
import unittest

from agent.jobs import JobRun
from test_chat import Spark, Worker, act, msgs, open_card, say, setup, texts, until
from test_queue import statuses


def two_tasks(first_worker, before=(), park_after_s=0.3, owner_wait_s=None):
    """The owner asks for a task that stops on a question, then for a second task right after. `before`: orchestrator replies used while the first task asks."""
    spark = Spark(act(type="mobile_task", goal="draft the text to Sam", say="ok"), *before, act(type="mobile_task", goal="read the battery", say="ok"),
                  act(type="reply", text="battery is 80%"), act(type="reply", text="the text is sent"))
    c, phone, bot, app = setup(spark, first_worker, Worker(act(type="done", answer="80%")), Worker(act(type="done", answer="sent")))
    app.state.jobs.park_after_s = park_after_s
    if owner_wait_s is not None:
        app.state.jobs.owner_wait_s = owner_wait_s
    say(c, bot, "text Sam")
    until(lambda: open_card(c, bot))
    say(c, bot, "and the battery?")
    return c, bot, app, spark


def jobs_of(c, bot):
    return {j["goal"].split("\n")[0]: j for j in c.get(f"/api/bots/{bot}/jobs").json()}


class Park(unittest.TestCase):
    def test_a_question_gives_the_phone_to_the_next_task_and_the_answer_carries_it_on(self):
        c, bot, app, spark = two_tasks(Worker(act(type="ask", question="Send 'running late' to Sam?")))
        until(lambda: statuses(c, bot) == {"draft the text to Sam": "parked", "read the battery": "done"})
        card = open_card(c, bot)
        self.assertIsNotNone(card)  # still answerable
        self.assertTrue(any("I paused this task while you decide" in t for t in texts(c, bot, "assistant")))
        self.assertEqual(c.get("/api/bots").json()[0]["active"], "waiting")  # the bot still shows it needs the owner
        self.assertEqual(c.post(f"/api/items/{card['meta']['item_id']}/answer", json={"approved": True}).status_code, 200)
        until(lambda: any(j["status"] == "done" and "already approved exactly this" in j["goal"] for j in c.get(f"/api/bots/{bot}/jobs").json()))
        old = next(j for j in c.get(f"/api/bots/{bot}/jobs").json() if j["goal"] == "draft the text to Sam")
        self.assertEqual(old["status"], "continued")
        new = next(j for j in c.get(f"/api/bots/{bot}/jobs").json() if j["id"] != old["id"] and j["goal"].startswith("draft the text to Sam"))
        self.assertIn("Send 'running late' to Sam?", new["goal"])
        self.assertIn(new["id"], old["result"])

    def test_a_no_to_a_parked_approval_queues_nothing(self):
        c, bot, app, _ = two_tasks(Worker(act(type="ask", question="Send it?")))
        until(lambda: statuses(c, bot).get("draft the text to Sam") == "parked")
        card = open_card(c, bot)
        c.post(f"/api/items/{card['meta']['item_id']}/answer", json={"approved": False})
        until(lambda: statuses(c, bot).get("draft the text to Sam") == "declined")
        self.assertTrue(any("did not go ahead" in t for t in texts(c, bot, "assistant")))
        time.sleep(0.3)
        self.assertEqual(len(c.get(f"/api/bots/{bot}/jobs").json()), 2)

    def test_a_missing_detail_answered_later_goes_into_the_continuation(self):
        ask = act(type="ask_user", kind="choice", question="Which phone number should the booking use?", options=["+91 98450 00000", "skip it"])
        c, bot, app, _ = two_tasks(Worker(act(type="need_info", field="guest phone", why="the form needs it", options=["+91 98450 00000", "skip it"])), before=[ask])
        until(lambda: statuses(c, bot).get("draft the text to Sam") == "parked")
        card = open_card(c, bot)
        c.post(f"/api/items/{card['meta']['item_id']}/answer", json={"choice": "skip it"})
        until(lambda: any(j["status"] == "done" and ": skip it." in j["goal"] for j in c.get(f"/api/bots/{bot}/jobs").json()))

    def test_nothing_is_parked_while_no_other_task_waits(self):
        spark = Spark(act(type="mobile_task", goal="draft the text to Sam", say="ok"))
        c, _, bot, app = setup(spark, Worker(act(type="ask", question="Send it?"), act(type="done", answer="sent")))
        app.state.jobs.park_after_s = 0.2
        say(c, bot, "text Sam")
        until(lambda: open_card(c, bot))
        time.sleep(0.8)
        self.assertEqual(statuses(c, bot), {"draft the text to Sam": "waiting"})  # it keeps the phone: the answer goes straight on

    def test_a_handover_is_never_parked(self):
        c, bot, app, _ = two_tasks(Worker(act(type="handoff", reason="sign in please")))
        time.sleep(1.0)
        self.assertEqual(statuses(c, bot)["draft the text to Sam"], "waiting")
        self.assertEqual(statuses(c, bot)["read the battery"], "queued")

    def test_the_full_wait_parks_instead_of_dropping_the_task(self):
        c, bot, app, _ = two_tasks(Worker(act(type="ask", question="Send it?")), park_after_s=999, owner_wait_s=1.0)
        until(lambda: statuses(c, bot).get("draft the text to Sam") == "parked")
        self.assertTrue(any("I paused this task" in t and "next task" in t for t in texts(c, bot, "assistant")))  # the battery task was queued behind it

    def test_alone_the_message_does_not_mention_a_next_task(self):
        spark = Spark(act(type="mobile_task", goal="draft the text to Sam", say="ok"))
        c, _, bot, app = setup(spark, Worker(act(type="ask", question="Send it?")))
        app.state.jobs.owner_wait_s = 0.5
        say(c, bot, "text Sam")
        until(lambda: statuses(c, bot).get("draft the text to Sam") == "parked")
        self.assertTrue(any("the phone is free for anything else" in t for t in texts(c, bot, "assistant")))

    def test_a_parked_task_is_dropped_after_a_day_without_an_answer(self):
        c, bot, app, _ = two_tasks(Worker(act(type="ask", question="Send it?")))
        until(lambda: statuses(c, bot).get("draft the text to Sam") == "parked")
        jobs = app.state.jobs
        self.assertEqual(jobs.sweep_parked(), 0)
        self.assertEqual(jobs.sweep_parked(time.time() + jobs.park_max_s + 1), 1)
        self.assertEqual(statuses(c, bot)["draft the text to Sam"], "failed")
        card = next(m for m in msgs(c, bot) if m["kind"] == "action_item")
        self.assertEqual(card["meta"]["status"], "expired")
        self.assertTrue(any("dropped this task" in t for t in texts(c, bot, "assistant")))

    def test_stop_task_drops_a_parked_task_and_its_card(self):
        c, bot, app, _ = two_tasks(Worker(act(type="ask", question="Send it?")))
        until(lambda: statuses(c, bot).get("draft the text to Sam") == "parked")
        job = jobs_of(c, bot)["draft the text to Sam"]
        self.assertTrue(app.state.jobs.cancel(job["id"]))
        self.assertEqual(statuses(c, bot)["draft the text to Sam"], "cancelled")
        self.assertIsNone(open_card(c, bot))

    def test_the_bot_is_told_a_parked_task_carries_on_by_itself(self):
        c, bot, app, spark = two_tasks(Worker(act(type="ask", question="Send it?")))
        until(lambda: statuses(c, bot) == {"draft the text to Sam": "parked", "read the battery": "done"})
        spark.replies[:] = ['{"action": {"type": "reply", "text": "it waits for your answer on the card"}}']
        say(c, bot, "what's happening with the text?")
        until(lambda: "it waits for your answer on the card" in texts(c, bot, "assistant"))
        self.assertIn("[parked] draft the text to Sam", spark.calls[-1][0])
        self.assertIn("carries on by itself as soon as the owner answers", spark.calls[-1][0])


class Priority(unittest.TestCase):
    def test_continuations_then_the_owner_then_routines(self):
        c, _, bot, app = setup(Spark())
        jobs = app.state.jobs

        def run(job_id, priority):
            jr = JobRun({"id": job_id, "bot_id": bot, "goal": job_id}, 0)
            jr.priority = priority
            return jr

        with jobs._cv:
            saved, jobs._pending[:] = list(jobs._pending), [run("routine", 2), run("owner", 1), run("carry-on", 0), run("owner-2", 1)]
            order = [r.job_id for r in jobs._queue_order("")]
            jobs._pending[:] = saved
        self.assertEqual(order, ["carry-on", "owner", "owner-2", "routine"])

    def test_a_routine_task_is_queued_behind_the_owner(self):
        c, _, bot, app = setup(Spark())
        jobs = app.state.jobs
        r = jobs.submit(bot, "routine check", routine="r1")
        o = jobs.submit(bot, "owner task")
        self.assertEqual((jobs.runs[r["id"]].priority, jobs.runs[o["id"]].priority), (2, 1))


if __name__ == "__main__":
    unittest.main()
