"""Watches: a task blocked by something only the owner can do on the phone (sign in to Google, install an app) starts by itself once that is done.

The orchestrator adds one with its resume_when action. The scheduler's tick (agent/routines.py) calls Watches.tick: once a minute each open watch reads
its check from the bot's phone (agent/checks.py: adb only, no model, no cost). A phone that is asleep or off is never woken for it: the owner is on the
phone anyway while they sign in. When the check passes the task is queued and the chat says so; after 24 hours the watch gives up and says that too.
"""
import logging
import time

from agent.checks import run_check

log = logging.getLogger("agent.watches")
KINDS = ("account", "app_installed")  # facts the owner changes on the phone, and the phone can report
CHECK_EVERY_S = 60
MAX_AGE_S = 24 * 3600
MAX_OPEN_PER_BOT = 3


class Watches:
    def __init__(self, db, orch, clock=time.time):
        self.db, self.orch, self.clock = db, orch, clock

    def add(self, bot_id: str, check: dict, goal: str) -> dict:
        """Validated watch; raises ValueError with words the model can act on."""
        kind, query, goal = str(check.get("kind", "")), str(check.get("query", "")).strip()[:100], goal.strip()
        if kind not in KINDS:
            raise ValueError(f"check kind must be one of: {', '.join(KINDS)}")
        if kind == "app_installed" and not query:
            raise ValueError("app_installed needs the app's name in query")
        if not goal:
            raise ValueError("goal is required: the task to start once the check passes")
        mine = self.db.watches_open(bot_id)
        same = next((w for w in mine if w["check"] == {"kind": kind, "query": query} and w["goal"] == goal[:1000]), None)
        if same:
            return same
        if len(mine) >= MAX_OPEN_PER_BOT:
            raise ValueError(f"this bot already waits for {len(mine)} things; finish or drop one first")
        return self.db.watch_add(bot_id, {"kind": kind, "query": query}, goal[:1000], self.clock())

    def tick(self) -> int:
        """Check what is due; start the tasks whose check passes. Returns how many started."""
        now, started = self.clock(), 0
        for w in self.db.watches_open():
            if now - w["created"] > MAX_AGE_S:
                self.db.watch_update(w["id"], status="expired")
                self.orch.post(w["bot_id"], f"I stopped waiting to do this, after a day: {w['goal'][:120]}. Ask me again when it's ready.")
                continue
            if now - (w["last_check"] or 0) < CHECK_EVERY_S or not self.db.get_bot(w["bot_id"]):
                continue
            self.db.watch_update(w["id"], last_check=now)
            target = self.orch._resolve_phone(w["bot_id"], "")
            if isinstance(target, str):  # no phone for this bot right now: look again next time
                continue
            dev, lc, label = target
            if lc is not None and getattr(lc, "power", "on") != "on":  # never wake a phone just to look
                continue
            ok, detail = run_check(dev, w["check"])
            if not ok:
                continue
            self.db.watch_update(w["id"], status="done")
            log.info("watch %s passed (%s); starting its task", w["id"], detail)
            self.orch.post(w["bot_id"], f"{detail[:1].upper() + detail[1:]} now, so I'm carrying on: {w['goal'][:120]}")
            self.orch.jobs.submit(w["bot_id"], w["goal"])
            started += 1
        return started
