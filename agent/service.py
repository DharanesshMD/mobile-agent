"""FastAPI service: submit goals, stream steps, answer approvals / OTP requests, and take over the phone."""
import asyncio
import hmac
import io
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from PIL import Image
from pydantic import BaseModel, Field

from agent.nudge import Nudger
from agent.logs import AccessLog, audit, setup_logging
from agent.graph import Result, build_graph, run as run_graph
from agent.chat_api import register_chat
from agent.vault import Vault, load_key
from agent.db import Database
from agent.hub import Hub
from agent.device import is_blank
from agent.privacy import AccountMasker
from agent.gateway import PhoneGateway, phone_history
from agent.remote import PhoneHub
from agent.jobs import JobManager
from agent.a2a_rpc import Service as A2AService
from agent.a2a_server import Manager as A2AManager, register_management as register_a2a
from agent.connectors import Connectors
from agent.phoneinstall import PhoneInstaller, register_install
from agent.orchestrator import Orchestrator
from agent.otprelay import OtpRelay
from agent.master import DEFAULT_ASSISTANT_PERSONA, Watcher, ensure_adb_bot, ensure_games_bot, ensure_master, ensure_phone_bot, migrate_phone_names
from agent.routines import Scheduler
from agent.store import Store

MODELS = {"muse-wonder-1.0", "muse-spark-1.3", "muse-spark-1.2", "muse-spark-1.1"}
PAIR_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L
PAIR_TTL = 600
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}$")
TERMINAL = {"done", "failed", "denied", "cancelled", "max_steps", "error"}
WEB = Path(__file__).resolve().parent.parent / "web"


log = logging.getLogger("agent.service")


class Run:
    def __init__(self, goal: str, model: str, kind: str = "task"):
        self.id, self.goal, self.model, self.kind = uuid.uuid4().hex[:12], goal, model, kind
        self.status, self.answer, self.pending = "running", "", None
        self.events: list[dict] = []
        self.cancel = threading.Event()
        self._resume = threading.Event()
        self._resume_value: dict = {}
        self._lock = threading.Lock()
        self.emit({"type": "status", "status": "running"})

    def emit(self, event: dict) -> None:
        with self._lock:
            self.events.append({**event, "seq": len(self.events), "ts": round(time.time(), 2)})

    def wait_for_owner(self, payload: dict) -> dict:
        self.pending, self.status = payload, "waiting"
        self._resume.clear()
        self.emit({"type": "waiting", **payload})
        self._resume.wait()
        self.pending, self.status = None, "running"
        self.emit({"type": "status", "status": "running"})
        return self._resume_value

    def resume(self, value: dict) -> None:
        self._resume_value = value
        self._resume.set()

    def stop(self) -> None:
        self.cancel.set()
        self.resume({"cancelled": True})

    def finish(self, res: Result) -> None:
        self.status, self.answer = res.status, res.answer
        self.emit({"type": "final", "status": res.status, "answer": res.answer, "steps": res.steps})

    def summary(self) -> dict:
        return {"id": self.id, "goal": self.goal, "model": self.model, "kind": self.kind, "status": self.status,
                "answer": self.answer, "pending": self.pending, "events": len(self.events)}


class NewRun(BaseModel):
    goal: str = Field(min_length=1, max_length=2000)
    model: str = "muse-wonder-1.0"
    max_steps: int = Field(default=20, ge=1, le=60)


class Resume(BaseModel):
    approved: bool | None = None
    done: bool | None = None
    code: str | None = Field(default=None, max_length=12)


class Pair(BaseModel):
    code: str = Field(min_length=4, max_length=20)
    name: str = Field(default="phone", min_length=1, max_length=60)


class CloudAccountStart(BaseModel):
    consent: bool
    email: str | None = Field(default=None, max_length=320)


class Tap(BaseModel):
    fx: float = Field(ge=0, le=1)
    fy: float = Field(ge=0, le=1)


class Text(BaseModel):
    text: str = Field(min_length=1, max_length=500)


KEYCODES = {"back": "KEYCODE_BACK", "home": "KEYCODE_HOME", "enter": "KEYCODE_ENTER", "recents": "KEYCODE_APP_SWITCH",
            "delete": "KEYCODE_DEL", "forward_delete": "KEYCODE_FORWARD_DEL", "tab": "KEYCODE_TAB", "space": "KEYCODE_SPACE",
            "up": "KEYCODE_DPAD_UP", "down": "KEYCODE_DPAD_DOWN", "left": "KEYCODE_DPAD_LEFT", "right": "KEYCODE_DPAD_RIGHT",
            "page_up": "KEYCODE_PAGE_UP", "page_down": "KEYCODE_PAGE_DOWN"}


class Rotate(BaseModel):
    orientation: str = Field(pattern="^(portrait|landscape|auto)$")


class Key(BaseModel):
    key: str = Field(pattern="^(" + "|".join(KEYCODES) + ")$")


class Swipe(BaseModel):
    """Either a direction (the scroll buttons) or a drag from one point to another in screen fractions (mouse drag, wheel, long press)."""
    direction: str | None = Field(default=None, pattern="^(up|down|left|right)$")
    fx1: float | None = Field(default=None, ge=0, le=1)
    fy1: float | None = Field(default=None, ge=0, le=1)
    fx2: float | None = Field(default=None, ge=0, le=1)
    fy2: float | None = Field(default=None, ge=0, le=1)
    ms: int = Field(default=300, ge=50, le=2000)


def create_app(device, model_factory, token: str | None = None, settle: float = 0.4, store: Store | None = None,
               db: Database | None = None, data_dir: str = "data", vault_key: bytes | None = None,
               start_scheduler: bool = False, master: bool = False, lifecycle=None, virtuals: dict | None = None, adb_phones=None, default_assistant: bool = True) -> FastAPI:
    """`virtuals` maps a name ("games") to the (Device, Lifecycle) of a virtual phone, each with its own bot, lane and live view."""
    app = FastAPI(title="Mobile Agent")
    app.add_middleware(AccessLog, listener="main")
    store = store or Store(None)
    runs: dict[str, Run] = {}
    codes: dict[str, float] = {}
    pair_fails = {"n": 0, "until": 0.0}
    graph = build_graph()
    state = {"active": None}
    guard = threading.Lock()

    def auth(authorization: str | None = Header(default=None), token_q: str | None = Query(default=None, alias="token")) -> dict:
        if not token:
            return {"kind": "open", "name": "local"}
        given = (authorization or "").removeprefix("Bearer ").strip() or (token_q or "")
        if given and hmac.compare_digest(given.encode(), token.encode()):
            return {"kind": "admin", "name": "admin"}
        dev = store.find_device(given) if given else None
        if dev:
            return {"kind": "device", **dev}
        raise HTTPException(401, "invalid token")

    def active() -> Run | None:
        r = state["active"]
        return r if r and r.status not in TERMINAL else None

    def get_run(run_id: str) -> Run:
        if run_id not in runs:
            raise HTTPException(404, "unknown run")
        return runs[run_id]

    def phone_on(lc=None) -> None:
        """Owner actions and live frames need an awake phone; a sleeping one would hang adb."""
        lc = lc or lifecycle
        if lc:
            if lc.power != "on":
                raise HTTPException(409, f"The phone is {'asleep' if lc.power == 'sleeping' else 'off' if lc.power == 'off' else 'waking up'}. Wake it first.")
            lc.touch()

    def target(phone: str | None = None) -> tuple:
        """(device, lifecycle, lane) of the phone an owner action is for: the shared emulator, or `?phone=games` (an extra adb phone by its name)."""
        if not phone:
            return device, lifecycle, ""
        dev, lc = jobs.pair(f"virtual:{phone}")
        if dev is None:
            raise HTTPException(404, "unknown phone")
        return dev, lc, f"virtual:{phone}"

    def takeover_allowed(lane: str = "", lc=None) -> None:
        phone_on(lc if lane else None)
        if lane:
            adb = jobs.adb_phones
            if lc is None and adb is not None and lane.split(":", 1)[1] in adb.config and not adb.online(lane.split(":", 1)[1]):
                raise HTTPException(409, "adb cannot reach this phone")
        else:
            r = active()
            if r and r.status != "waiting":
                raise HTTPException(409, "the agent is acting on the phone; wait for it to pause or cancel the run")
        cur = jobs._running.get(lane)
        if cur and not jobs.is_held(lane) and (jobs.db.get_job(cur.job_id) or {}).get("status") != "waiting":
            raise HTTPException(409, "the agent is acting on the phone; take control first or wait for it to pause")
        jobs.owner_input(lane)

    def google_accounts() -> list[str]:
        fn = getattr(device, "accounts", None)
        return sorted({n for n, t in (fn() if fn else []) if t == "com.google"})

    def sync_account(r: Run | None = None) -> str | None:
        """The device is the source of truth: record whichever Google account is really on it."""
        found = google_accounts()
        store.set_cloud_account(found[0] if found else None)
        if r:
            r.emit({"type": "account", "email": found[0] if found else None, "action": r.kind})
        return found[0] if found else None

    def start_run(goal: str, model: str, max_steps: int, kind: str = "task") -> Run:
        with guard:
            if active() or jobs.busy(""):
                raise HTTPException(409, "a run is already active on this phone")
            r = Run(goal, model, kind)
            runs[r.id] = r
            state["active"] = r
            for old in list(runs)[:-20]:
                runs.pop(old, None)
        threading.Thread(target=worker, args=(r, max_steps), daemon=True).start()
        return r

    def worker(r: Run, max_steps: int) -> None:
        try:
            model = model_factory(r.model)
            res = run_graph(r.goal, device, model, max_steps, trace_dir=f"runs/{time.strftime('%Y%m%d-%H%M%S')}-{r.id}",
                            settle=settle, handler=r.wait_for_owner, emit=r.emit, cancel=r.cancel, graph=graph)
            if r.kind in ("provision", "deprovision"):
                try:
                    sync_account(r)  # verify against the device, not the model's claim
                except Exception:
                    pass
            r.finish(res)
        except Exception as e:
            r.finish(Result("error", f"{type(e).__name__}: {str(e)[:200]}"))

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})  # always pick up the newest page after an update

    FONT_FILES = ("Geist-Variable.woff2", "GeistMono-Variable.woff2")  # the interface fonts (SIL OFL), served from web/fonts: no outside request

    @app.get("/fonts/{name}", include_in_schema=False)
    def font(name: str):
        if name not in FONT_FILES:
            raise HTTPException(404, "no such font")
        return FileResponse(WEB / "fonts" / name, media_type="font/woff2", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/vendor/qrcode.js", include_in_schema=False)
    def vendor_qr():  # the QR generator for the "Connect a phone" dialog (MIT, web/vendor/QRCODE-LICENSE.txt): no outside request
        return FileResponse(WEB / "vendor" / "qrcode.js", media_type="text/javascript", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/setup.js", include_in_schema=False)
    def setup_js():  # the Setup checklist (API key, Wi-Fi address, connect a phone)
        return FileResponse(WEB / "setup.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/connect.js", include_in_schema=False)
    def connect_js():  # the "Connect a phone" dialog (QR, gateway switch, live status)
        return FileResponse(WEB / "connect.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health")
    def health():
        return {"ok": True, "auth": bool(token), "models": sorted(MODELS)}

    @app.post("/api/runs", dependencies=[Depends(auth)])
    def create_run(body: NewRun):
        if body.model not in MODELS:
            raise HTTPException(400, f"model must be one of {sorted(MODELS)}")
        return start_run(body.goal.strip(), body.model, body.max_steps).summary()

    @app.get("/api/runs", dependencies=[Depends(auth)])
    def list_runs():
        return [r.summary() for r in reversed(list(runs.values()))]

    @app.get("/api/runs/{run_id}", dependencies=[Depends(auth)])
    def read_run(run_id: str):
        r = get_run(run_id)
        return {**r.summary(), "log": r.events}

    @app.get("/api/runs/{run_id}/events", dependencies=[Depends(auth)])
    async def stream(run_id: str, after: int = -1):
        r = get_run(run_id)

        async def gen():
            sent, idle = after + 1, 0
            while True:
                while sent < len(r.events):
                    yield f"id: {sent}\ndata: {json.dumps(r.events[sent])}\n\n"
                    sent, idle = sent + 1, 0
                if r.status in TERMINAL and sent >= len(r.events):
                    return
                idle += 1
                if idle % 60 == 0:
                    yield ": keepalive\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.post("/api/runs/{run_id}/resume", dependencies=[Depends(auth)])
    def resume_run(run_id: str, body: Resume):
        r = get_run(run_id)
        p = r.pending
        if not p:
            raise HTTPException(409, "run is not waiting for the owner")
        kind = p["kind"]
        if kind == "ask":
            if body.approved is None:
                raise HTTPException(422, "approved is required")
            r.resume({"approved": body.approved})
        elif kind == "handoff":
            r.resume({"done": True})
        else:  # request_otp: the code goes straight to the device and is never logged or echoed
            if body.approved is False:
                r.resume({"code": ""})
            elif body.code and re.fullmatch(r"\d{4,8}", body.code):
                r.resume({"code": body.code})
            else:
                raise HTTPException(422, "code must be 4-8 digits")
        return {"ok": True}

    @app.post("/api/runs/{run_id}/cancel", dependencies=[Depends(auth)])
    def cancel_run(run_id: str):
        get_run(run_id).stop()
        return {"ok": True}

    def issue_code() -> str:
        now = time.time()
        for c in [c for c, exp in codes.items() if exp < now]:
            codes.pop(c)
        if len(codes) >= 5:
            codes.pop(next(iter(codes)))
        raw = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(8))
        codes[raw] = now + PAIR_TTL
        return f"{raw[:4]}-{raw[4:]}"

    app.state.issue_pair_code = issue_code

    @app.post("/api/pair/code")
    def pair_code(who: dict = Depends(auth)):
        return {"code": issue_code(), "expires_in": PAIR_TTL}

    def do_pair(code: str, name: str) -> tuple[str, str]:
        """Exchange a pairing code for a device id and token (the main app and the phone gateway share the codes and the throttle)."""
        now = time.time()
        if now < pair_fails["until"]:
            raise HTTPException(429, "too many wrong codes; wait a minute")
        given = re.sub(r"[^A-Z0-9]", "", code.upper())
        match = next((c for c, exp in codes.items() if exp > now and hmac.compare_digest(c.encode(), given.encode())), None)
        if not match:
            pair_fails["n"] += 1
            if pair_fails["n"] >= 5:
                pair_fails.update(n=0, until=now + 60)
            raise HTTPException(401, "invalid or expired pairing code")
        codes.pop(match)
        pair_fails["n"] = 0
        return store.add_device(name.strip())

    @app.post("/api/pair")
    def pair(body: Pair):
        did, tok = do_pair(body.code, body.name)
        return {"device_id": did, "token": tok}

    @app.get("/api/devices")
    def list_devices(who: dict = Depends(auth)):
        return store.devices()

    @app.delete("/api/devices/{device_id}")
    def revoke_device(device_id: str, who: dict = Depends(auth)):
        if not store.revoke(device_id):
            raise HTTPException(404, "unknown device")
        return {"ok": True}

    @app.get("/api/me")
    def me(who: dict = Depends(auth)):
        acct = store.cloud_account()
        return {"principal": who, "google": acct["email"] if acct else None,
                "linked_at": acct["linked_at"] if acct else None, "devices": len(store.devices())}

    @app.get("/api/cloud-account")
    def cloud_account(who: dict = Depends(auth)):
        email = sync_account()
        acct = store.cloud_account()
        return {"linked": email, "linked_at": acct["linked_at"] if acct else None, "consent": store.consent(),
                "busy": bool(active())}

    @app.post("/api/cloud-account/start")
    def cloud_account_start(body: CloudAccountStart, who: dict = Depends(auth)):
        if not body.consent:
            raise HTTPException(422, "consent is required to set up a Google account on Phone")
        email = (body.email or "").strip() or None
        if email and not EMAIL.match(email):
            raise HTTPException(422, "invalid email")
        if sync_account():
            raise HTTPException(409, "a Google account is already signed in on Phone")
        goal = ("Set up a Google account on this phone. Open the Play Store app and tap Sign in "
                "(or Settings > Passwords & accounts > Add account > Google). "
                + (f"When the email field appears, type the email {email} and continue. " if email else "")
                + "When a password, verification code or any security check appears, use handoff so the owner completes it; "
                  "never type a password or code yourself. Once the Google account is signed in and visible "
                  "(for example the Play Store home screen), finish with done.")
        store.record_consent(email)
        return start_run(goal, "muse-wonder-1.0", 25, "provision").summary()

    @app.delete("/api/cloud-account")
    def cloud_account_remove(confirm: bool = False, who: dict = Depends(auth)):
        if not confirm:
            raise HTTPException(422, "pass confirm=true to remove the Google account from Phone")
        email = sync_account()
        if not email:
            raise HTTPException(404, "no Google account on Phone")
        goal = (f"Remove the Google account {email} from this phone: open Settings > Passwords & accounts, select that account, "
                "tap Remove account and confirm. Finish with done once no Google account is listed.")
        r = start_run(goal, "muse-wonder-1.0", 20, "deprovision")
        return {**r.summary(), "reminder": "Also review https://myaccount.google.com/device-activity"}

    frames: dict[str, dict] = {"": {"at": 0.0, "jpeg": b""}}  # live-view cache per phone ("" is the shared emulator)
    frame_locks: dict[str, threading.Lock] = {"": threading.Lock()}
    frame, frame_lock = frames[""], frame_locks[""]

    def owner_frame(device=device, secure_fallback: bool = True):
        """The picture for the owner's live view. Password and purchase screens are secure windows that Android blanks for screenshots; the owner still
        needs to see them to type, so the view falls back to the emulator's own picture. The agent never gets this (its screenshots stay blank there)."""
        try:
            img = device.frame() if hasattr(device, "frame") else Image.open(io.BytesIO(device.screenshot()))
        except Exception:
            img = None
        if secure_fallback and (img is None or is_blank(img)) and hasattr(device, "host_frame"):  # only the emulator draws a window the owner can read
            try:
                img = device.host_frame()
            except Exception:
                pass  # not an emulator: keep what we have
        if img is None:
            raise HTTPException(503, "Could not read the screen")
        return img

    @app.get("/api/device/screenshot", dependencies=[Depends(auth)])
    def screenshot(phone: str | None = Query(default=None)):
        """The live view of a phone: the shared emulator, or `?phone=games` (watch only)."""
        lane = f"virtual:{phone}" if phone else ""
        dev, lc = jobs.pair(lane) if phone else (device, lifecycle)
        if phone and dev is None:
            raise HTTPException(404, "unknown phone")
        if lc and lc.power != "on":
            raise HTTPException(409, "The phone is not on")  # no touch(): watching never keeps it awake
        if phone and lc is None and jobs.adb_phones is not None and phone in jobs.adb_phones.config and not jobs.adb_phones.online(phone):
            raise HTTPException(409, "The phone is not on")  # an extra adb phone that adb cannot reach
        cache, lock = frames.setdefault(lane, {"at": 0.0, "jpeg": b""}), frame_locks.setdefault(lane, threading.Lock())
        # One capture at a time and a short cache, so live viewers never compete with the agent for ADB.
        with lock:
            # Fresh frames while the owner is driving the phone; slower when the agent is working, so viewers never starve it.
            ttl = (0.1 if jobs.held else 2.5 if active() and not state["active"].pending else 0.8) if not phone else 1.0
            if time.time() - cache["at"] > ttl:
                img = owner_frame(dev, secure_fallback=not phone).convert("RGB")
                img.thumbnail((1200, 540) if img.width > img.height else (540, 1200))  # landscape frames keep the same short side
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=70)
                cache.update(at=time.time(), jpeg=buf.getvalue())
            jpeg = cache["jpeg"]
        return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    def stale(lane: str = "") -> None:
        frames.setdefault(lane, {"at": 0.0, "jpeg": b""})["at"] = 0.0  # the next viewer request captures the result of the action

    @app.post("/api/device/rotate", dependencies=[Depends(auth)])
    def rotate(body: Rotate, phone: str | None = Query(default=None)):
        dev, lc, lane = target(phone)
        takeover_allowed(lane, lc)
        dev.rotate(body.orientation)
        stale(lane)
        return {"ok": True, "orientation": dev.orientation()}

    @app.websocket("/api/device/touch")
    async def touch_socket(ws: WebSocket):
        """Live touch stream for follow-the-finger dragging: {"t": "down|move|up", "fx", "fy"}. Consecutive moves are collapsed so the
        phone always gets the newest position instead of falling behind. `?phone=games` drives that phone instead of the shared emulator."""
        given = ws.query_params.get("token", "")
        if token and not ((given and hmac.compare_digest(given.encode(), token.encode())) or (given and store.find_device(given))):
            await ws.close(code=1008)
            return
        try:
            dev, lc, lane = target(ws.query_params.get("phone") or None)
        except HTTPException:
            await ws.close(code=1008)
            return
        await ws.accept()
        inbox: asyncio.Queue = asyncio.Queue()

        async def reader() -> None:
            try:
                while True:
                    inbox.put_nowait(await ws.receive_json())
            except (WebSocketDisconnect, RuntimeError, ValueError):
                inbox.put_nowait(None)

        task, down, dirty = asyncio.create_task(reader()), None, False
        loop = asyncio.get_running_loop()
        try:
            while True:
                ev = await inbox.get()
                while ev is not None and ev.get("t") == "move" and not inbox.empty() and inbox._queue[0] is not None and inbox._queue[0].get("t") == "move":
                    ev = inbox.get_nowait()  # a newer move supersedes this one
                if ev is None:
                    break
                try:
                    kind, fx, fy = ev["t"], float(ev["fx"]), float(ev["fy"])
                    if kind not in ("down", "move", "up") or not (0 <= fx <= 1 and 0 <= fy <= 1) or (kind != "down" and down is None):
                        continue
                    if kind == "down":
                        takeover_allowed(lane, lc)
                    jobs.owner_input(lane)
                    w, h = await loop.run_in_executor(None, dev.size) if down is None else down["size"]
                    x, y = round(fx * w), round(fy * h)
                    await loop.run_in_executor(None, dev.touch, kind, x, y)
                    down = {"size": (w, h), "at": (x, y)} if kind != "up" else None
                    if kind == "up":
                        stale(lane)
                except Exception:  # a bad event or a failed injection must not end the stream
                    dirty = True  # an injection that failed midway may have left a finger down: it is lifted when the stream ends
                    continue
        finally:
            task.cancel()
            if down is not None:  # the browser went away mid-drag: lift the finger
                dev.touch("up", *down["at"])  # synchronous on purpose: a cancelled task must still lift the finger
            if dirty and hasattr(dev, "release_touch"):
                dev.release_touch()

    @app.post("/api/device/tap", dependencies=[Depends(auth)])
    def tap(body: Tap, phone: str | None = Query(default=None)):
        dev, lc, lane = target(phone)
        takeover_allowed(lane, lc)
        w, h = dev.size()
        dev.tap(round(body.fx * w), round(body.fy * h))
        stale(lane)
        return {"ok": True}

    @app.post("/api/device/type", dependencies=[Depends(auth)])
    def type_text(body: Text, phone: str | None = Query(default=None)):
        dev, lc, lane = target(phone)
        takeover_allowed(lane, lc)
        dev.type_text(body.text)
        stale(lane)
        return {"ok": True}

    @app.post("/api/device/key", dependencies=[Depends(auth)])
    def key(body: Key, phone: str | None = Query(default=None)):
        dev, lc, lane = target(phone)
        takeover_allowed(lane, lc)
        dev.key(KEYCODES[body.key])
        stale(lane)
        return {"ok": True}

    @app.post("/api/device/swipe", dependencies=[Depends(auth)])
    def swipe(body: Swipe, phone: str | None = Query(default=None)):
        dev, lc, lane = target(phone)
        takeover_allowed(lane, lc)
        w, h = dev.size()
        if body.fx1 is not None and None not in (body.fy1, body.fx2, body.fy2):
            dev.swipe(round(body.fx1 * w), round(body.fy1 * h), round(body.fx2 * w), round(body.fy2 * h), body.ms)
        elif body.direction:
            cx, cy, dx, dy = w // 2, h // 2, w // 3, h // 3
            d = {"up": (cx, cy + dy, cx, cy - dy), "down": (cx, cy - dy, cx, cy + dy),
                 "left": (cx + dx, cy, cx - dx, cy), "right": (cx - dx, cy, cx + dx, cy)}[body.direction]
            dev.swipe(*d)
        else:
            raise HTTPException(422, "give a direction or fx1, fy1, fx2, fy2")
        stale(lane)
        return {"ok": True}

    phones = PhoneHub()

    @app.websocket("/api/phone/ws")
    async def phone_socket(ws: WebSocket):
        """The Mobile Agent app on the owner's real phone: it dials in with its device token and then answers requests (agent/remote.py)."""
        given = ws.query_params.get("token", "")
        dev = store.find_device(given) if given else None
        admin = bool(token and given and hmac.compare_digest(given.encode(), token.encode()))
        if token and not (dev or admin):
            from agent.gateway import UNPAIRED_CLOSE
            await ws.accept()
            await ws.close(code=UNPAIRED_CLOSE, reason="this phone is not paired")
            return
        await phones.serve(ws, dev["id"] if dev else "local")

    @app.get("/api/phones", dependencies=[Depends(auth)])
    def list_phones():
        return phones.listing()

    db = db or Database(":memory:")
    hub = Hub()

    def account_addresses() -> list[str]:  # the Google accounts that really are on the phones, never fetched from a phone that is asleep
        found = [(store.cloud_account() or {}).get("email") or ""]
        if lifecycle is None or lifecycle.info().get("power") == "on":
            try:
                found += [name for name, _kind in (device.accounts() if hasattr(device, "accounts") else []) if "@" in name]
            except Exception:
                pass
        return [a for a in found if a]
    masker = AccountMasker(account_addresses)
    masker.add((store.cloud_account() or {}).get("email") or "", *os.environ.get("MASK_EMAILS", "").split(","))  # known at once, before any phone is asked
    db.mask = masker.apply
    app.state.masker = masker

    def device_only(authorization: str | None = Header(default=None)) -> dict:
        given = (authorization or "").removeprefix("Bearer ").strip()
        dev = store.find_device(given) if given else None
        if not dev:
            raise HTTPException(401, "a device token is required")
        return dev

    def revoke_device_token(dev: dict) -> None:
        store.revoke(dev["id"])
        phones.kick(dev["id"])

    @app.get("/api/me/history")
    def me_history(dev: dict = Depends(device_only)):
        return phone_history(db, masker.apply, dev)

    @app.post("/api/me/revoke")
    def me_revoke(dev: dict = Depends(device_only)):
        revoke_device_token(dev)
        return {"ok": True}

    gateway = PhoneGateway(store, phones, do_pair, issue_code, lambda dev: phone_history(db, masker.apply, dev), revoke_device_token,
                           Path(data_dir) / "apk" / "mobile-agent.apk", int(os.environ.get("PHONE_GATEWAY_PORT", "8765")))
    app.state.gateway = gateway

    def pairing_link() -> str | None:
        """What the installer hands the app on the phone: the same link the QR page offers, only while the owner has the phone door open."""
        g = gateway.state()
        return f"mobileagent://pair?server=http://{g['address']}&code={g['code']}" if g["window"] and g["address"] and g["code"] else None

    def managed_serials() -> set:
        from agent.adbphones import load_adb_phones
        return set(load_adb_phones()[0].values())

    app.state.installer = PhoneInstaller(adb=os.environ.get("ADB", "adb"), apk_path=Path(data_dir) / "apk" / "mobile-agent.apk", managed=managed_serials, link=pairing_link)
    register_install(app, auth, app.state.installer)

    @app.get("/api/gateway/state", dependencies=[Depends(auth)])
    def gateway_state():
        return gateway.state()

    @app.post("/api/gateway/open", dependencies=[Depends(auth)])
    def gateway_open():
        audit("phone gateway opened")
        return gateway.open()

    @app.post("/api/gateway/close", dependencies=[Depends(auth)])
    def gateway_close():
        return gateway.close()

    from agent.setup import register_setup
    register_setup(app, auth, data_dir, gateway, phones)
    vault = Vault(db, vault_key or secrets.token_bytes(32))  # an in-memory db gets a throwaway key
    jobs = JobManager(db, hub, device, model_factory, data_dir=data_dir, settle=settle, external_busy=lambda: bool(active()), vault=vault)
    orch = Orchestrator(db, hub, model_factory, jobs, vault)
    orch.connectors = Connectors(db, vault)

    def unpair_device(device_id: str) -> bool:  # a phone paired through the app: its token stops working and its connection is dropped
        gone = store.revoke(device_id)
        phones.kick(device_id)
        return gone
    orch.unpair_device = unpair_device
    app.state.knowledge = orch.knowledge = db.knowledge  # the shared notes: bots and (through the A2A service) outside agents retrieve from it
    jobs.orch = orch
    jobs.phones = phones
    jobs.otp = OtpRelay(db, hub, jobs)
    for name, (vdev, vlc) in (virtuals or {}).items():
        jobs.virtuals[name] = (vdev, vlc)
        if vlc is not None:
            vlc.busy = lambda lane=f"virtual:{name}": jobs.busy(lane) or jobs.is_held(lane)  # a running game task or the owner at the controls keeps its phone awake
        if name == "games":
            ensure_games_bot(db, hub, name)
    jobs.adb_phones = adb_phones
    if adb_phones is not None and adb_phones.device_factory is None:
        from agent.device import Device
        adb_phones.device_factory = Device

    def sync_adb_phones() -> None:
        """Each extra adb phone that adb reaches gets its device, lane and bot (once); one that went offline stays known and shows as offline."""
        for name in (adb_phones.names() if adb_phones is not None else []):
            if adb_phones.online(name):
                if name not in jobs.virtuals:
                    jobs.virtuals[name] = (adb_phones.device(name), None)  # no power management: it is always on while adb reaches it
                ensure_adb_bot(db, hub, name, adb_phones.serial(name), adb_phones.has_play(name))
    app.state.sync_adb = sync_adb_phones
    sync_adb_phones()
    migrate_phone_names(db, {d["id"]: d.get("name", "") for d in store.devices()})  # bots still carrying an old phone name get the current one, once
    phones.on_change = lambda: [hub.publish(b["id"], {"type": "refresh", "what": "phone"}) for b in db.list_bots()]
    phones.on_connect = lambda pid, info: ensure_phone_bot(db, hub, pid, info)
    app.state.phones = phones
    if lifecycle:
        jobs.lifecycle = lifecycle
        lifecycle.busy = lambda: jobs.busy("") or jobs.held or bool(active())  # an active task or owner control keeps the phone awake
    scheduler = Scheduler(db, orch)
    orch.routines = scheduler
    scheduler.on_change = lambda bot_id: hub.publish(bot_id, {"type": "refresh", "what": "routines"})
    vault.on_change = lambda: [hub.publish(b["id"], {"type": "refresh", "what": "vault"}) for b in db.list_bots()]
    if default_assistant and not [b for b in db.list_bots() if b["kind"] == "bot"]:  # the real app starts with the master bot alone (default_assistant=False): the owner creates the others
        db.create_bot("Assistant", DEFAULT_ASSISTANT_PERSONA)
    watcher = Watcher(db, hub)
    nudger = Nudger(db, hub)
    app.state.nudger = nudger
    if master:
        ensure_master(db, hub)
    register_chat(app, auth, db, hub, jobs, orch, vault, scheduler)
    app.state.db, app.state.jobs, app.state.orch, app.state.vault, app.state.scheduler, app.state.hub, app.state.watcher = db, jobs, orch, vault, scheduler, hub, watcher
    a2a_service = A2AService(db, orch, hub, jobs, data_dir)  # other agents hire this one over A2A (its own door, switched on by the owner)
    a2a_service.on_change = lambda: [hub.publish(b["id"], {"type": "refresh", "what": "a2a"}) for b in db.list_bots()]
    a2a_manager = A2AManager(a2a_service)
    register_a2a(app, auth, a2a_service, a2a_manager)
    app.state.a2a, app.state.a2a_manager = a2a_service, a2a_manager
    jobs.start()
    if start_scheduler:
        a2a_manager.restore()
        scheduler.start()
        watcher.start()
        nudger.start()
        if lifecycle:
            lifecycle.start()
        for _, vlc in (virtuals or {}).values():
            if vlc is not None:
                vlc.start()
    return app


def prepare_with_retries(device, tries: int = 10) -> None:
    """The light screen profile needs the window service, which can take a few seconds after a boot or a long freeze."""
    for i in range(tries):
        try:
            device.prepare()
            return
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(3)


def phone_backend(setting: str | None, lineage_ok: bool, emulator_ok: bool) -> str:
    """Which Android runs "Phone": PHONE_BACKEND (lineage | emulator) from the Setup page, else LineageOS when it is installed (lighter), else the
    emulator. A choice that is not installed falls back to the other one, so a stale setting never leaves the owner without a phone."""
    choice = (setting or "").strip().lower()
    if choice == "lineage" and not lineage_ok and emulator_ok:
        return "emulator"
    if choice == "emulator" and not emulator_ok and lineage_ok:
        return "lineage"
    if choice in ("lineage", "emulator"):
        return choice
    return "lineage" if lineage_ok else "emulator"


def default_serial(env_serial: str | None, emulator_available: bool) -> str | None:
    """Every adb call names its phone: with Cloud phone 2 attached to the same adb server, an unnamed call fails with "more than one device".
    The shared phone is ANDROID_SERIAL, else the local emulator; a real USB phone with no emulator on this computer stays the only device."""
    return env_serial or ("emulator-5554" if emulator_available else None)


def create_default_app() -> FastAPI:
    setup_logging()  # data/logs: the files in agent/logs.py
    from agent.device import Device
    from agent.lifecycle import EmulatorBackend, Lifecycle
    from agent.lineagevm import LineageBackend, SERIAL as LINEAGE_SERIAL
    from agent.virtual import GAMES, LimaRedroidBackend, SERIAL as GAMES_SERIAL
    from agent.model import load_env
    from agent.openweights import make_model_factory
    load_env()
    os.environ.setdefault("MUSE_SPEND_LOG", "data/spend.jsonl")  # every paid Muse API call, with its estimated cost: python -m agent.spend
    from agent.setup import load_saved
    load_saved("data/settings.env")  # what the owner saved from the setup page
    which = phone_backend(os.environ.get("PHONE_BACKEND"), LineageBackend.available(), EmulatorBackend.available())
    Backend = LineageBackend if which == "lineage" else EmulatorBackend  # only the chosen one is ever started: the other costs nothing
    log.info("Phone backend: %s", which)
    device = Device(os.environ.get("ANDROID_SERIAL") or LINEAGE_SERIAL) if which == "lineage" else Device(default_serial(os.environ.get("ANDROID_SERIAL"), EmulatorBackend.available()))
    light = os.environ.get("PHONE_PROFILE", "light") == "light"
    lifecycle = None

    def detect_play() -> None:  # LineageOS has Google Play only when Google apps were added: look, never assume
        if which == "lineage":
            try:
                device.has_play = "com.android.vending" in device.packages()
            except Exception:
                pass
    if os.environ.get("PHONE_SLEEP", "on") != "off" and Backend.available():
        backend = Backend(device.base)

        def ready(cold: bool) -> None:  # after a boot or a long sleep the cached connection and settings are stale
            if which == "lineage":
                backend.connect()  # a TCP adb link is not re-made by itself
                if cold:
                    backend.after_boot()
            device.reconnect()
            if cold and light:
                prepare_with_retries(device)
            if cold:
                detect_play()
        lifecycle = Lifecycle(backend, on_ready=ready)
        if lifecycle.power == "off":
            lifecycle.wake()  # the phone is not running: boot it now, the page shows "Starting the phone"
    if (lifecycle is None or lifecycle.power == "on") and light:
        def apply_light_profile() -> None:  # in the background: a phone that is asleep or still booting (or a slow adb link) must not hold the server back
            try:
                if which == "lineage" or device.is_emulator(timeout=10):
                    prepare_with_retries(device)
                detect_play()
            except Exception as e:  # a phone that is still settling must not stop anything
                log.warning("could not apply the light profile yet (%s); continuing", type(e).__name__)
        threading.Thread(target=apply_light_profile, daemon=True, name="light-profile").start()
    from agent.adbphones import AdbPhones, load_adb_phones
    extra, problems = load_adb_phones()
    for p in problems:
        log.warning("ADB_PHONES: %s", p)
    adb_phones = AdbPhones(extra) if extra else None
    virtuals = {}
    if os.environ.get("GAMES_PHONE", "on") != "off" and LimaRedroidBackend.available():  # Cloud phone 2 exists on this computer; nothing is started yet
        games = Device(GAMES_SERIAL)
        games.has_play = False  # Redroid ships without Google Play: apps come as APK files
        def games_ready(cold: bool) -> None:  # a new boot or a long freeze: forget cached connections, and turn the screen to landscape (games are made for it; apps that ask for portrait still get it)
            games.reconnect()
            try:
                games.rotate("landscape")
            except Exception:
                pass
        glc = Lifecycle(LimaRedroidBackend(), on_ready=games_ready)
        glc.last_boot_s = 15  # a cold start (the VM, then the container) takes about 15 s: the progress bar should not promise a minute
        virtuals[GAMES] = (games, glc)
    app = create_app(device, make_model_factory(),
                     token=os.environ.get("APP_TOKEN") or None, store=Store(os.environ.get("STATE_FILE", "data/state.json")),
                     db=Database(os.environ.get("DB_FILE", "data/app.db")), vault_key=load_key(), start_scheduler=True, master=True, default_assistant=False,
                     lifecycle=lifecycle, virtuals=virtuals, adb_phones=adb_phones)
    app.state.phone_backend = which  # the Setup page shows and switches it
    app.state.gateway.restore()  # phones paired earlier can reconnect without the owner opening the pairing window again
    app.state.orch.web_in_chain = True  # when no phone can run an app, the last step is a web search for other ways (a card; nothing runs until the owner picks)
    log.info("ready: Phone %s, Phone 2 %s, extra phones %d", "yes" if lifecycle else "no sleep control", "yes" if virtuals else "no", len(extra))
    print(f"Pairing code (valid {PAIR_TTL // 60} min): {app.state.issue_pair_code()}", flush=True)  # the console only: a code never goes into a file
    return app


if __name__ == "__main__":
    import faulthandler
    import signal
    import uvicorn
    faulthandler.register(signal.SIGUSR1, all_threads=True)  # `kill -USR1 <pid>` prints every thread's Python stack to stderr: how to see where a stuck task waits
    host = os.environ.get("HOST", "127.0.0.1")
    load = create_default_app()
    if host not in ("127.0.0.1", "localhost") and not os.environ.get("APP_TOKEN"):
        raise SystemExit("Refusing to listen on a public address without APP_TOKEN set")
    uvicorn.run(load, host=host, port=int(os.environ.get("PORT", "8000")), log_config=None, access_log=False)  # the app's own log files and request lines replace uvicorn's
