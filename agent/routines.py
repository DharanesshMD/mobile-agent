"""Routines: recurring tasks a bot runs on a schedule, so the bot messages the owner first.

A schedule is {"every_minutes": N} (5 to 10080), {"daily_at": "HH:MM"} with optional "days" (["mon", ..., "sun"]), or {"once_at": "YYYY-MM-DD HH:MM"}
(a reminder: it fires once, then it is removed), all in the server's local time. When a routine is due the
scheduler gives the orchestrator a note ("routine X fired: ...") and the bot answers or starts a phone job on its own. After a long
downtime a routine runs once, not once per missed slot.
"""
import logging
import threading
import time
from datetime import datetime, timedelta

from agent.db import Database
from agent.orchestrator import Orchestrator

log = logging.getLogger("agent.routines")
MIN_MINUTES, MAX_MINUTES = 5, 10080
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DUP_WINDOW_S = 10 * 60  # two reminders with the same words this close together are one reminder said twice
NEVER = 4102444800.0  # 2100-01-01: a reminder that has fired has no next run (it is removed right after)
TICK_SECONDS = 15
MISSED_GRACE_S = 2 * 3600  # a daily routine more than this late (the server was off) waits for tomorrow instead of firing at a strange hour


def parse_schedule(raw: dict) -> dict:
    """Validated schedule dict; raises ValueError with a message the model or owner can act on."""
    if not isinstance(raw, dict):
        raise ValueError("schedule must be an object")
    if "every_minutes" in raw:
        try:
            n = int(raw["every_minutes"])
        except (TypeError, ValueError):
            raise ValueError("every_minutes must be a whole number") from None
        if not MIN_MINUTES <= n <= MAX_MINUTES:
            raise ValueError(f"every_minutes must be between {MIN_MINUTES} and {MAX_MINUTES}")
        return {"every_minutes": n}
    if "daily_at" in raw:
        try:
            t = datetime.strptime(str(raw["daily_at"]).strip(), "%H:%M")
        except ValueError:
            raise ValueError("daily_at must look like 07:30 (24-hour)") from None
        days = raw.get("days")
        if days in (None, [], ""):
            return {"daily_at": t.strftime("%H:%M")}
        picked = [str(d).strip().lower()[:3] for d in (days if isinstance(days, list) else [days])]
        if not picked or any(d not in DAYS for d in picked):
            raise ValueError('days must be a list like ["mon", "tue", "wed", "thu", "fri"]')
        return {"daily_at": t.strftime("%H:%M"), "days": [d for d in DAYS if d in picked]}
    if "once_at" in raw:
        try:
            at = datetime.strptime(str(raw["once_at"]).strip(), "%Y-%m-%d %H:%M")
        except ValueError:
            raise ValueError("once_at must look like 2026-12-10 09:00 (24-hour, local time)") from None
        return {"once_at": at.strftime("%Y-%m-%d %H:%M")}
    raise ValueError('schedule needs "every_minutes", "daily_at" (with optional "days") or "once_at"')


def once_ts(schedule: dict) -> float:
    return datetime.strptime(schedule["once_at"], "%Y-%m-%d %H:%M").astimezone().timestamp()


def next_run(schedule: dict, after: float) -> float:
    """The first fire time strictly after `after` (epoch seconds)."""
    if "every_minutes" in schedule:
        return after + schedule["every_minutes"] * 60
    if "once_at" in schedule:
        at = once_ts(schedule)
        return at if at > after else NEVER
    hh, mm = map(int, schedule["daily_at"].split(":"))
    now = datetime.fromtimestamp(after).astimezone()
    cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if cand <= now:
        cand += timedelta(days=1)
    days = schedule.get("days")
    while days and DAYS[cand.weekday()] not in days:
        cand += timedelta(days=1)
    return cand.timestamp()


def describe(schedule: dict) -> str:
    if "every_minutes" in schedule:
        n = schedule["every_minutes"]
        return "every day" if n == 1440 else f"every {n // 60} h" if n % 60 == 0 and n >= 60 else f"every {n} min"
    if "once_at" in schedule:
        return "once, " + datetime.strptime(schedule["once_at"], "%Y-%m-%d %H:%M").strftime("%a %d %b at %H:%M")
    days = schedule.get("days")
    if not days or len(days) == 7:
        return f"daily at {schedule['daily_at']}"
    named = "weekdays" if days == list(DAYS[:5]) else "weekends" if days == list(DAYS[5:]) else ", ".join(d.capitalize() for d in days)
    return f"{named} at {schedule['daily_at']}"


class Scheduler:
    def __init__(self, db: Database, orch: Orchestrator, clock=time.time):
        self.db, self.orch, self.clock = db, orch, clock
        self._stop = threading.Event()
        self.on_change = lambda bot_id: None  # the app hooks this to refresh open Details tabs

    def add(self, bot_id: str, name: str, prompt: str, schedule: dict) -> dict:
        sched = parse_schedule(schedule)
        if not name.strip() or not prompt.strip():
            raise ValueError("name and prompt are required")
        if "once_at" in sched and once_ts(sched) <= self.clock():
            raise ValueError(f"once_at {sched['once_at']} is in the past; give a future local time")
        same = self.duplicate(bot_id, prompt, sched)
        if same:  # the model re-sent a routine it already made (a later message mentioned it again): keep the one there is
            return {**same, "duplicate": True}
        r = self.db.routine_add(bot_id, name.strip()[:60], prompt.strip()[:1000], sched, next_run(sched, self.clock()))
        self.on_change(bot_id)
        return r

    def duplicate(self, bot_id: str, prompt: str, sched: dict) -> dict | None:
        """An existing routine of this bot with the same instructions and the same schedule (a reminder within DUP_WINDOW_S of the same time counts as the same)."""
        key = " ".join(prompt.lower().split())
        for r in self.db.routines(bot_id):
            if " ".join(r["prompt"].lower().split()) != key:
                continue
            if r["schedule"] == sched:
                return r
            if "once_at" in sched and "once_at" in r["schedule"] and abs(once_ts(sched) - once_ts(r["schedule"])) <= DUP_WINDOW_S:
                return r
        return None

    def busy(self, routine: dict) -> bool:
        return self.db.routine_busy(routine["id"])

    def fire(self, routine: dict, manual: bool = False) -> str:
        """Hand the routine to the bot as a system note; the bot decides to reply or start a phone job. Returns what happened.
        A routine whose last run is still queued or working is not started again: runs never pile up."""
        r = routine
        if not manual:  # reschedule first so a slow turn cannot cause a double fire
            self.db.routine_update(r["id"], next_run=next_run(r["schedule"], self.clock()))
        if self.busy(r):
            self.db.routine_update(r["id"], last_status="skipped: the last run is still working")
            self.on_change(r["bot_id"])
            return "busy"
        self.db.routine_update(r["id"], last_run=self.clock(), last_status="started")
        note = (f"The owner's routine '{r['name']}' ({describe(r['schedule'])}) has just fired. The owner did not message you: you are reaching out first. "
                f"Routine instructions: {r['prompt']}\nDo it now. If it needs the phone, start a mobile_task; otherwise reply with the result, briefly.")
        self.on_change(r["bot_id"])
        self.orch.turn(r["bot_id"], note, routine=r["id"])
        if "once_at" in r["schedule"] and not manual:  # a reminder fires once; its phone task, if any, keeps running without it
            self.db.routine_delete(r["id"])
            self.on_change(r["bot_id"])
            return "started"
        if not self.busy(r) and (self.db.get_routine(r["id"]) or {}).get("last_status") == "started":
            self.db.routine_update(r["id"], last_status="replied")  # it answered in chat without needing the phone
            self.on_change(r["bot_id"])
        return "started"

    def tick(self) -> int:
        """Fire everything due. Returns how many fired."""
        now, due, fired = self.clock(), self.db.routines_due(self.clock()), 0
        for r in due:
            self.db.routine_update(r["id"], next_run=next_run(r["schedule"], now))  # claim it before anything else runs
            if "daily_at" in r["schedule"] and now - r["next_run"] > MISSED_GRACE_S:
                self.db.routine_update(r["id"], last_status="missed: the server was off at that time")
                self.orch.post(r["bot_id"], f"I missed the routine '{r['name']}' ({describe(r['schedule'])}) because the server was off. It will run again at its next time.",
                               "bot_note", {"routine": r["id"]})
                self.on_change(r["bot_id"])
                continue
            threading.Thread(target=self.fire, args=(r,), daemon=True, name=f"routine-{r['id']}").start()
            fired += 1
        return fired

    def housekeeping(self) -> None:
        """Besides routines, every tick: drop tasks paused too long on an unanswered card (JobManager.sweep_parked), and check watches (agent/watches.py)."""
        jobs = getattr(self.orch, "jobs", None)
        if jobs is not None and hasattr(jobs, "sweep_parked"):
            jobs.sweep_parked()
        watches = getattr(self.orch, "watches", None)
        if watches is not None:
            watches.tick()  # blocked tasks whose blocker the owner has fixed start now

    def start(self) -> None:
        def loop() -> None:
            while not self._stop.wait(TICK_SECONDS):
                for step in (self.tick, self.housekeeping):
                    try:
                        step()
                    except Exception:  # the scheduler must outlive a bad row
                        log.exception("scheduler step failed")
        threading.Thread(target=loop, daemon=True, name="routines").start()

    def stop(self) -> None:
        self._stop.set()
