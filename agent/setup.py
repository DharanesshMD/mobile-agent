"""First-run setup from the page: save the model API key and (in Docker) the computer's Wi-Fi address, and say what is ready.

Values the owner types here are kept in data/settings.env (mode 600, inside the data volume), applied to this process at once and loaded again on every start.
A key is checked against the model API before it is saved, and is never logged or sent back."""
import ipaddress
import logging
import os
import urllib.error
import urllib.request
from pathlib import Path

import threading

from fastapi import Body, Depends, FastAPI, HTTPException, Response

from agent.logs import audit

log = logging.getLogger("agent.setup")
ALLOWED = {"META_API_KEY", "PHONE_GATEWAY_ADVERTISE_IP", "ANDROID_HOME", "ANDROID_AVD_HOME", "PHONE_BACKEND",
           "ANDROID_SERIAL", "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST"}
SOURCE: dict[str, str] = {}  # which names came from the page ("page") rather than the environment


def _read(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text().splitlines():
            k, _, v = line.partition("=")
            if k.strip() in ALLOWED and v.strip():
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def _write(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("".join(f"{k}={v}\n" for k, v in values.items()))
    os.replace(tmp, path)


def load_saved(path: str | Path = "data/settings.env") -> None:
    """Apply what the owner saved from the page (it wins over the environment: it is the newer choice)."""
    for k, v in _read(Path(path)).items():
        os.environ[k] = v
        SOURCE[k] = "page"


def _save(path: Path, name: str, value: str) -> None:
    vals = _read(path)
    vals[name] = value
    _write(path, vals)
    os.environ[name] = value
    SOURCE[name] = "page"


def check_key(key: str) -> str | None:
    """None when the model API accepts the key, else a sentence for the owner."""
    base = (os.environ.get("META_API_BASE") or "https://api.meta.ai/v1").rstrip("/")
    req = urllib.request.Request(f"{base}/models", headers={"Authorization": f"Bearer {key}"})
    try:
        urllib.request.urlopen(req, timeout=12).close()
        return None
    except urllib.error.HTTPError as e:
        return "The model API did not accept this key." if e.code in (401, 403) else f"The model API answered {e.code}; try again."
    except Exception:
        return "Could not reach the model API from here. Check the internet connection of this computer."


def in_docker() -> bool:
    return os.environ.get("MOBILE_AGENT_DOCKER") == "1"


def phones_in_image() -> bool:
    """The server image (Dockerfile target "server"): the emulator and LineageOS run inside the container, not on the host."""
    return os.environ.get("PHONES_IN_IMAGE") == "1"


def register_setup(app: FastAPI, auth, data_dir: str | Path, gateway, phones, installer=None, host_emulator=None, lineage=None) -> None:
    path = Path(data_dir) / "settings.env"
    from agent import emulatorsetup as es
    from agent import lineagesetup as ls, lineagevm
    if lineage is None:
        lineage = ls.LineageInstaller(lambda k, v: _save(path, k, v), es.restart_app)
    app.state.lineage_installer = lineage
    if installer is None:
        from agent.lifecycle import EmulatorBackend
        installer = es.EmulatorInstaller(lambda k, v: _save(path, k, v), es.restart_app, available=EmulatorBackend.available)
    app.state.emulator_installer = installer
    if host_emulator is None and in_docker() and not phones_in_image():
        from agent.hostemulator import HostEmulator
        host_emulator = HostEmulator(lambda k, v: _save(path, k, v), es.restart_app)
        host_emulator.start()
    app.state.host_emulator = host_emulator

    @app.get("/api/setup", dependencies=[Depends(auth)])
    def setup_state():
        key = bool(os.environ.get("META_API_KEY"))
        gw = gateway.state()
        ip = os.environ.get("PHONE_GATEWAY_ADVERTISE_IP", "")
        docker = in_docker()
        root = Path(__file__).resolve().parent.parent
        mcp_cmd = (f"claude mcp add mobile-agent -e MOBILE_AGENT_URL=http://127.0.0.1:{os.environ.get('PORT', '8000')} "
                   f"-- uv run --directory {root} python -m agent.mcp_server")
        return {"docker": docker, "server": phones_in_image(), "mcp": {"command": mcp_cmd},
                "key": {"set": key, "source": SOURCE.get("META_API_KEY", "environment" if key else "")},
                "phone": {"needs_address": docker and not ip, "address": ip, "apk": bool(gw["apk"]["present"]),
                          "connected": len(phones.listing()), "gateway_address": gw["address"]},
                "lineage": {"supported": ls.supported(), "installed": lineagevm.set_up(), "image": lineagevm.installed(), "google": ls.google_ok(),
                            "version": ls.VERSION, "gb": ls.gb(True), "gb_plain": ls.gb(False),
                            "active": getattr(app.state, "phone_backend", ""), "fingerprint": ls.adb_fingerprint(), "install": lineage.state()},
                "emulator": {"available": installer.available(), "supported": es.supported(), "docker": docker, "kvm": es.has_kvm(), "gb": es.APPROX_GB, "license_url": es.LICENSE_URL, "host": host_emulator.state() if host_emulator else None,
                             "install": installer.state()}}

    @app.post("/api/setup/key", dependencies=[Depends(auth)])
    def save_key(body: dict = Body(...)):
        key = str(body.get("key", "")).strip()
        if not key or len(key) > 400 or any(c.isspace() for c in key):
            raise HTTPException(400, "Paste the key as one line.")
        problem = check_key(key)
        if problem:
            raise HTTPException(400, problem)
        _save(path, "META_API_KEY", key)
        audit("model api key saved from the setup page")
        return {"ok": True}

    @app.post("/api/setup/emulator", dependencies=[Depends(auth)])
    def install_emulator(body: dict = Body(...)):
        try:
            audit("emulator install started from the setup page")
            return installer.start(body.get("accept") is True)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/setup/lineage", dependencies=[Depends(auth)])
    def install_lineage(body: dict = Body(...)):
        try:
            audit("lineage phone setup started from the setup page", google=bool(body.get("google")))
            return lineage.start(bool(body.get("google")))
        except ValueError as e:
            raise HTTPException(400, str(e))

    def guided_qmp():
        """The live view exists only while the owner does their part of the LineageOS setup; afterwards the phone is driven through adb."""
        if lineage.state()["state"] != "guided":
            raise HTTPException(409, "Nothing to do on the LineageOS screen right now.")
        return lineage.qmp()

    @app.get("/api/setup/lineage/screen", dependencies=[Depends(auth)])
    def lineage_screen():
        from agent.qmp import QmpError
        try:
            return Response(guided_qmp().screenshot(), media_type="image/png", headers={"Cache-Control": "no-store"})
        except QmpError as e:
            raise HTTPException(503, str(e))

    @app.post("/api/setup/lineage/input", dependencies=[Depends(auth)])
    def lineage_input(body: dict = Body(...)):
        from agent.qmp import KEYS, QmpError
        q, kind = guided_qmp(), str(body.get("kind", ""))
        try:
            num = lambda k: float(body[k])
            if kind == "tap":
                q.tap(num("x"), num("y"))
            elif kind == "swipe":
                q.swipe(num("x"), num("y"), num("x2"), num("y2"))
            elif kind == "key" and body.get("key") in KEYS:
                q.key(str(body["key"]))
            else:
                raise HTTPException(400, "kind must be tap, swipe or key (" + ", ".join(KEYS) + ")")
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "tap needs x and y; swipe needs x, y, x2 and y2 (screen pixels)")
        except QmpError as e:
            raise HTTPException(503, str(e))
        return {"ok": True}

    @app.post("/api/setup/phone", dependencies=[Depends(auth)])
    def choose_phone(body: dict = Body(...)):
        """Which Android runs "Phone": saved, then the app restarts so only the chosen one is started."""
        from agent.lifecycle import EmulatorBackend
        which = str(body.get("backend", ""))
        ok = {"lineage": lineagevm.LineageBackend.available(), "emulator": EmulatorBackend.available()}
        if which not in ok:
            raise HTTPException(400, "backend must be lineage or emulator")
        if not ok[which]:
            raise HTTPException(400, "That phone is not set up on this computer yet.")
        _save(path, "PHONE_BACKEND", which)
        audit("phone backend chosen from the setup page", backend=which)

        def switch() -> None:  # the phone that is no longer chosen is shut down, or it would keep its memory for nothing
            old = lineagevm.LineageBackend() if which == "emulator" else EmulatorBackend(["adb", "-s", "emulator-5554"])
            try:
                if old.pids():
                    old.stop()
            except Exception as e:
                log.warning("could not stop the previous phone (%s); restarting anyway", type(e).__name__)
            es.restart_app()
        threading.Thread(target=switch, daemon=True, name="restart").start()
        return {"ok": True, "restarting": True}

    @app.post("/api/setup/address", dependencies=[Depends(auth)])
    def save_address(body: dict = Body(...)):
        raw = str(body.get("ip", "")).strip()
        try:
            a = ipaddress.ip_address(raw)
        except ValueError:
            raise HTTPException(400, "That is not an IP address. It looks like 192.168.1.20.")
        if not a.is_private or a.is_loopback or a.is_link_local:
            raise HTTPException(400, "Use the address of this computer on your Wi-Fi (it starts with 192.168, 10. or 172.16 to 31).")
        _save(path, "PHONE_GATEWAY_ADVERTISE_IP", raw)
        audit("phone gateway address saved from the setup page")
        return {"ok": True}
