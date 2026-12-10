"""Android device driver over ADB: observe (screenshot, UI tree) and act (tap, swipe, type, keys, launch)."""
import io
import os
import re
import shlex
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from PIL import Image


def is_blank(img) -> bool:
    """Is the app area black, as `screencap` returns for a secure window? The status and navigation bars are not secure and stay visible, so only the middle counts."""
    w, h = img.size
    return img.convert("L").crop((0, int(h * 0.08), w, int(h * 0.92))).resize((16, 32)).getextrema()[1] <= 4


class InstallError(ValueError):
    """Android refused to install an app. `code` is its INSTALL_FAILED_... reason when adb printed one."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"install failed: {code or detail}")
        self.code, self.detail = code, detail


@dataclass
class Element:
    id: int
    label: str
    center: tuple[int, int]
    clickable: bool
    state: str = ""  # for example "off", "on", "scrollable", "text field": what a screenshot would otherwise show


from agent.apps import parse_launcher_packages

ACCOUNT_RE = re.compile(r"Account \{name=([^,}]+), type=([^}]+)\}")


def _node_state(node) -> str:
    bits = []
    if node.get("checkable") == "true":
        bits.append("on" if node.get("checked") == "true" else "off")
    if node.get("selected") == "true":
        bits.append("selected")
    if node.get("scrollable") == "true":
        bits.append("scrollable")
    if node.get("class", "").endswith("EditText"):
        bits.append("text field")
    if node.get("focused") == "true":
        bits.append("focused")
    if node.get("enabled") == "false":
        bits.append("disabled")
    return ", ".join(bits)


LAUNCH_RE = re.compile(r"^\s*([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)\s*$", re.M)


def parse_launcher_activity(resolve_output: str) -> str:
    """The component ("pkg/.Activity") from `cmd package resolve-activity --brief`, or "" when the package has no launcher activity."""
    m = LAUNCH_RE.search(resolve_output)
    return m.group(1) if m else ""


def parse_accounts(dumpsys_account: str) -> list[tuple[str, str]]:
    """(name, type) pairs from `dumpsys account`, e.g. ("me@gmail.com", "com.google")."""
    return sorted({(m.group(1).strip(), m.group(2).strip()) for m in ACCOUNT_RE.finditer(dumpsys_account)})


def local_timezone() -> str:
    """The IANA name of this computer's time zone (for example Asia/Kolkata), from /etc/localtime; "" when it cannot be told."""
    try:
        target = os.path.realpath("/etc/localtime")
        return target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else ""
    except OSError:
        return ""


class Device:
    """Reads the screen through uiautomator2's resident on-device service when available (about 0.05 s per UI tree and a
    fast screenshot), and falls back to plain ADB (`uiautomator dump`, `screencap`) otherwise. Taps, swipes and typing stay
    on `adb shell input`, which measured faster. Set PHONE_READER=adb to force the fallback."""

    has_play = True  # False on a phone without Google Play (Cloud phone 2): the worker then never offers or opens a Play Store install

    def __init__(self, serial: str | None = None, adb: str = "adb", use_u2: bool | None = None):
        self.serial = serial
        self.base = [adb, *(["-s", serial] if serial else [])]
        self.use_u2 = (os.environ.get("PHONE_READER", "u2") != "adb") if use_u2 is None else use_u2
        self._u2 = None
        self._u2_failed = False
        self._console = None  # whether touches go through the emulator console (see _emu_touch)
        self.ime_wait_s = 4.0  # how long to wait for the keyboard's digit keys before typing the old way
        self._tid = 100
        self._size_at: tuple[float, tuple[int, int]] | None = None  # (time, size): rotation can change mid-task, so the size is re-read often
        self.keyboard_open = False

    def _u2_device(self):
        if not self.use_u2 or self._u2_failed:
            return None
        if self._u2 is None:
            try:
                import uiautomator2 as u2
                self._u2 = u2.connect(self.serial)
            except Exception:
                self._u2_failed = True
                return None
        return self._u2

    def reconnect(self) -> None:
        """After a boot or a long sleep the on-device service and cached values are stale: start from scratch."""
        self._u2, self._u2_failed, self._size_at = None, False, None
        self.keyboard_open = False

    def _drop_u2(self) -> None:
        """Only one accessibility connection can exist, so the old `uiautomator dump` works only after the service is stopped."""
        self._u2_failed = True
        try:
            if self._u2 is not None:
                self._u2.stop_uiautomator()
        except Exception:
            pass
        self._stop_service_via_adb()

    def _stop_service_via_adb(self) -> None:
        for pkg in ("com.github.uiautomator.test", "com.github.uiautomator"):
            try:
                self._run("shell", "am", "force-stop", pkg)
            except subprocess.CalledProcessError:
                pass

    def _run(self, *args: str, timeout: float = 60) -> bytes:
        return subprocess.run([*self.base, *args], check=True, capture_output=True, timeout=timeout).stdout

    def size(self) -> tuple[int, int]:
        """Current screen size including rotation (a game in landscape is 1600x720 on a 720x1600 phone). `wm size` always reports the physical
        portrait size, so the rotated size comes from uiautomator2, or from the display rotation on the adb path."""
        now = time.time()
        if self._size_at and now - self._size_at[0] < 0.7:
            return self._size_at[1]
        size = None
        d = self._u2_device()
        if d is not None:
            try:
                w, h = d.window_size()
                size = (int(w), int(h))
            except Exception:
                size = None
        if size is None:
            found = re.findall(r"(\d+)x(\d+)", self._run("shell", "wm", "size").decode())
            w, h = int(found[-1][0]), int(found[-1][1])
            rot = re.search(r"SurfaceOrientation:\s*(\d)", self._run("shell", "dumpsys", "input").decode(errors="replace"))
            size = (h, w) if rot and rot.group(1) in ("1", "3") else (w, h)
        self._size_at = (now, size)
        return size

    def orientation(self) -> str:
        w, h = self.size()
        return "landscape" if w > h else "portrait"

    def rotate(self, orientation: str) -> None:
        """portrait or landscape locks the screen that way; auto hands rotation back to the sensor."""
        if orientation not in ("portrait", "landscape", "auto"):
            raise ValueError("orientation must be portrait, landscape or auto")
        if orientation == "auto":
            self._run("shell", "settings", "put", "system", "accelerometer_rotation", "1")
        else:
            self._run("shell", "settings", "put", "system", "accelerometer_rotation", "0")
            self._run("shell", "settings", "put", "system", "user_rotation", "1" if orientation == "landscape" else "0")
        self._size_at = None
        time.sleep(0.6)  # the display takes a moment to turn

    def screenshot(self) -> bytes:
        d = self._u2_device()
        if d is not None:
            try:
                buf = io.BytesIO()
                d.screenshot().save(buf, "PNG")
                return buf.getvalue()
            except Exception:
                pass  # fall through to adb for this call
        return self._run("exec-out", "screencap", "-p")

    def frame(self):
        """The screen as a PIL image, for live viewers: skips the PNG encode and decode of `screenshot` (about 30 ms less)."""
        d = self._u2_device()
        if d is not None:
            try:
                return d.screenshot()
            except Exception:
                pass
        return Image.open(io.BytesIO(self._run("exec-out", "screencap", "-p")))

    def host_frame(self):
        """The screen as the emulator itself draws it. Android blanks `screencap` for secure windows (password and purchase screens set FLAG_SECURE),
        but the emulator window still shows them. For the owner's live view ONLY: the agent's own screenshots stay blank there on purpose, so it never
        sees what the owner types. Raises on a device that is not an emulator."""
        with tempfile.TemporaryDirectory() as d:
            self._run("emu", "screenrecord", "screenshot", d)
            shots = sorted(Path(d).glob("*.png"))
            if not shots:
                raise RuntimeError("the phone did not save a screenshot")
            img = Image.open(shots[-1])
            img.load()
            return img

    def elements(self, limit: int = 70) -> list[Element]:
        root = None
        d = self._u2_device()
        if d is not None:
            try:
                root = ET.fromstring(d.dump_hierarchy())
            except Exception:
                self._drop_u2()
        if root is None:
            root = self._dump()
            if root is None and not self.use_u2:  # a resident service left over from an earlier session blocks `uiautomator dump`
                self._stop_service_via_adb()
                root = self._dump()
        out: list[Element] = []
        self.keyboard_open = False
        if root is None:
            return out
        seen: set[tuple] = set()
        height = max((int(b[3]) for b in (re.findall(r"\d+", n.get("bounds", "")) for n in root.iter("node")) if len(b) == 4), default=0)
        for node in root.iter("node"):
            pkg = (node.get("package") or "").lower()
            if "inputmethod" in pkg:  # keyboard keys would crowd the list and push real fields off it
                self.keyboard_open = True
                continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
            label = node.get("text") or node.get("content-desc") or ""
            clickable = node.get("clickable") == "true"
            if not m or not (label or clickable):
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            if x2 <= x1 or y2 <= y1:
                continue
            if pkg == "com.android.systemui" and height and y2 <= height * 0.06:  # clock, signal and battery icons
                continue
            center = ((x1 + x2) // 2, (y1 + y2) // 2)
            key = (label, center)
            if key in seen:
                continue
            seen.add(key)
            label = label or node.get("resource-id", "").split("/")[-1] or node.get("class", "").split(".")[-1]
            out.append(Element(len(out), label, center, clickable, _node_state(node)))
            if len(out) >= limit:
                break
        return out

    def _dump(self, tries: int = 2, device_timeout: int = 6):
        """uiautomator waits for the app to go idle, which can stall for tens of seconds while a page loads or animates.
        Cap it on the device, retry once, and give up (the model then works from the screenshot alone).
        It can also exit 0 without writing a file and leave a stale one, so delete first."""
        for _ in range(tries):
            try:
                self._run("shell", "rm", "-f", "/sdcard/ui.xml")
                self._run("shell", "timeout", "-s", "KILL", str(device_timeout), "uiautomator", "dump", "/sdcard/ui.xml")
                data = self._run("exec-out", "cat", "/sdcard/ui.xml")
            except subprocess.CalledProcessError:
                data = b""
            try:
                if data.strip():
                    return ET.fromstring(data)
            except ET.ParseError:
                pass
            time.sleep(0.3)
        return None

    def _console_touch(self) -> bool:
        """True on an emulator whose screen is in portrait. Some apps (WhatsApp's sign-up screens) ignore touches made by `input tap` and uiautomator2, which come from a
        virtual input device; a touch sent through the emulator console arrives as a real touchscreen touch and works. PHONE_TOUCH=adb turns it off."""
        if self._console is None:
            ser = self.serial
            if ser is None:
                try:
                    ser = self._run("get-serialno", timeout=8).decode().strip()
                except Exception:
                    ser = ""
            self._console = ser.startswith("emulator-") and os.environ.get("PHONE_TOUCH", "") != "adb"
        if not self._console:
            return False
        w, h = self.size()
        return w <= h  # the touch panel's axes do not follow the rotation: a rotated screen goes through adb

    def _emu_touch(self, kind: str, x: int, y: int) -> None:
        """One touch event (down, move, up) as a real touchscreen event through the emulator console."""
        w, h = self.size()
        tx, ty = round(min(max(x, 0), w - 1) * 32767 / w), round(min(max(y, 0), h - 1) * 32767 / h)
        if kind == "down":
            self._tid = self._tid % 60000 + 1
            ev = [f"EV_ABS:ABS_MT_TRACKING_ID:{self._tid}", f"EV_ABS:ABS_MT_POSITION_X:{tx}", f"EV_ABS:ABS_MT_POSITION_Y:{ty}", "EV_ABS:ABS_MT_PRESSURE:600", "EV_KEY:BTN_TOUCH:1"]
        elif kind == "move":
            ev = [f"EV_ABS:ABS_MT_POSITION_X:{tx}", f"EV_ABS:ABS_MT_POSITION_Y:{ty}"]
        else:
            ev = ["EV_ABS:ABS_MT_TRACKING_ID:-1", "EV_KEY:BTN_TOUCH:0"]
        out = self._run("emu", "event", "send", *ev, "EV_SYN:0:0", timeout=10)
        if b"OK" not in out:
            raise RuntimeError("console refused the touch: " + out.decode(errors="replace")[:80])

    def tap(self, x: int, y: int) -> None:
        if self._console_touch():
            try:
                self._emu_touch("down", x, y)
                time.sleep(0.04)
                self._emu_touch("up", x, y)
                return
            except Exception:
                try:
                    self._emu_touch("up", x, y)  # never leave a finger down
                except Exception:
                    pass
        self._run("shell", "input", "tap", str(x), str(y))

    def touch(self, kind: str, x: int, y: int) -> None:
        """One live touch event (down, move or up) for follow-the-finger dragging. uiautomator2 injects it in about 18 ms;
        `input motionevent` (Android 12+) is the fallback. A gesture uses ONE injector from its down to its up: a down sent one way and an up sent the
        other leaves the finger pressed, and every later touch on the phone (even the notification shade) is ignored."""
        if kind == "down":
            self._touch_via = "emu" if self._console_touch() else "u2" if self._u2_device() is not None else "adb"
        if getattr(self, "_touch_via", "adb") == "emu":
            try:
                self._emu_touch(kind, x, y)
                return
            except Exception:
                if kind == "down":
                    self._touch_via = "u2" if self._u2_device() is not None else "adb"
                else:
                    self.release_touch()
                    return
        d = self._u2_device() if getattr(self, "_touch_via", "adb") == "u2" else None
        if d is not None:
            try:
                getattr(d.touch, kind)(x, y)
                return
            except Exception:
                if kind == "down":
                    self._touch_via = "adb"  # u2 failed before the finger went down: the whole gesture goes through adb
                else:
                    self.release_touch()  # u2 lost the gesture midway: lift the finger both ways rather than leave it stuck
                    return
        self._run("shell", "input", "motionevent", kind.upper(), str(x), str(y))

    def release_touch(self) -> None:
        """Lift a finger that may be stuck down, through every injector. Harmless when nothing is pressed."""
        if self._console:
            try:
                self._emu_touch("up", 0, 0)
            except Exception:
                pass
        d = self._u2_device()
        if d is not None:
            try:
                d.touch.up(0, 0)
            except Exception:
                pass
        try:
            self._run("shell", "input", "motionevent", "UP", "0", "0")
        except Exception:
            pass

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        if self._console_touch():
            try:
                steps = max(3, min(10, ms // 40))
                self._emu_touch("down", x1, y1)
                for i in range(1, steps + 1):
                    time.sleep(ms / 1000 / steps)
                    self._emu_touch("move", round(x1 + (x2 - x1) * i / steps), round(y1 + (y2 - y1) * i / steps))
                self._emu_touch("up", x2, y2)
                return
            except Exception:
                try:
                    self._emu_touch("up", x2, y2)
                except Exception:
                    pass
        self._run("shell", "input", "swipe", *map(str, (x1, y1, x2, y2, ms)))

    def type_text(self, text: str) -> None:
        """Appends to the focused field. Plain ASCII goes through Android's own `input text`, key by key: it never touches the clipboard, so an app that blocks
        paste (WhatsApp's number screen does) or a clipboard preview on screen cannot get in the way. Anything else (Tamil, accents) needs uiautomator2, which
        handles non-ASCII text; it is also the fallback if `input text` fails."""
        if self._type_digits_on_keyboard(text):
            return
        if text.isascii():
            try:
                self._run("shell", "input", "text", shlex.quote(text.replace(" ", "%s")))
                return
            except subprocess.CalledProcessError:
                pass
        d = self._u2_device()
        if d is not None:
            try:
                d.send_keys(text)
                return
            except Exception:
                pass
        self._run("shell", "input", "text", shlex.quote(text.replace(" ", "%s")))

    def _ime_keys(self) -> dict[str, tuple[int, int]]:
        """The digit keys of the on-screen keyboard (label -> centre), read from the UI tree. Empty when no keyboard with digit keys is showing."""
        root = None
        d = self._u2_device()
        if d is not None:
            try:
                root = ET.fromstring(d.dump_hierarchy())
            except Exception:
                root = None
        if root is None:
            root = self._dump()
        keys: dict[str, tuple[int, int]] = {}
        for node in (root.iter("node") if root is not None else []):
            if "inputmethod" not in (node.get("package") or "").lower() or node.get("clickable") != "true":
                continue
            label = node.get("content-desc") or node.get("text") or ""
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
            if m and len(label) == 1 and label.isdigit() and label not in keys:
                x1, y1, x2, y2 = map(int, m.groups())
                keys[label] = ((x1 + x2) // 2, (y1 + y2) // 2)
        return keys

    def clear_field(self) -> None:
        """Empty the focused field: End, then Delete many times, as key events (apps that ignore injected keys get the keyboard's own Delete key on an emulator)."""
        if self._console_touch():
            try:
                root = self._u2_device().dump_hierarchy() if self._u2_device() is not None else None
                node = None
                for n in (ET.fromstring(root).iter("node") if root else []):
                    if "inputmethod" in (n.get("package") or "").lower() and n.get("content-desc") == "Delete" and n.get("clickable") == "true":
                        node = n
                        break
                m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", "")) if node is not None else None
                if m:
                    x1, y1, x2, y2 = map(int, m.groups())
                    for _ in range(12):
                        self.tap((x1 + x2) // 2, (y1 + y2) // 2)
                        time.sleep(0.08)
                    return
            except Exception:
                pass
        self._run("shell", "input", "keyevent", "KEYCODE_MOVE_END", *["KEYCODE_DEL"] * 12)

    def _type_digits_on_keyboard(self, text: str) -> bool:
        """Some apps (WhatsApp's sign-up screens) ignore text and keys injected from outside the keyboard (`input text`, key events, uiautomator2) and only take what the
        keyboard itself commits. On an emulator the digits are typed by touching the keyboard's own keys, as a person does. False when that is not possible."""
        digits = re.sub(r"[ \-]", "", text)
        if not digits or not digits.isdigit() or not self._console_touch():
            return False
        keys, end = self._ime_keys(), time.time() + self.ime_wait_s
        while any(ch not in keys for ch in set(digits)) and time.time() < end:  # the keyboard slides up a moment after the field is tapped (longer on a busy computer)
            time.sleep(0.5)
            keys = self._ime_keys()
        if any(ch not in keys for ch in set(digits)):
            return False
        for ch in digits:
            self.tap(*keys[ch])
            time.sleep(0.12)
        return True

    def type_private(self, text: str) -> None:
        """Types a secret (a password, a number, a code) key by key through Android's own input command, never through the clipboard: the clipboard shows a
        preview of the text on screen (where the model could read it), is readable by other apps, and keeps the text afterwards. Text that is not plain
        ASCII has no such path, so it falls back to `type_text` and the clipboard is emptied after."""
        if self._type_digits_on_keyboard(text):
            return
        if text.isascii():
            self._run("shell", "input", "text", shlex.quote(text.replace(" ", "%s")))
            return
        self.type_text(text)  # not ASCII: uiautomator2's clipboard path
        try:
            self._run("shell", "cmd", "clipboard", "set", "text", "")
        except Exception:
            pass

    def key(self, name: str) -> None:
        self._run("shell", "input", "keyevent", name)

    ANIMATION_SETTINGS = ("window_animation_scale", "transition_animation_scale", "animator_duration_scale")

    def is_emulator(self, timeout: float = 60) -> bool:
        kw = {} if timeout == 60 else {"timeout": timeout}
        return self._run("shell", "getprop", "ro.kernel.qemu", **kw).decode().strip() == "1" or \
            self._run("shell", "getprop", "ro.boot.qemu", **kw).decode().strip() == "1"

    def sync_timezone(self, zone: str | None = None) -> str:
        """Put the phone in the owner's time zone (default: this computer's), so a clock it reads or a time it reports is local, not UTC. Idempotent, needs no root."""
        zone = zone or local_timezone()
        if zone:
            self._run("shell", "service", "call", "alarm", "3", "s16", zone)
        return zone

    def prepare(self, width: int = 720, height: int = 1600, density: int = 300) -> None:
        """Light profile: a smaller screen (cheaper to render, capture and send to the model) and no animations (faster to settle)."""
        self._run("shell", "wm", "size", f"{width}x{height}")
        self._run("shell", "wm", "density", str(density))
        for key in self.ANIMATION_SETTINGS:
            self._run("shell", "settings", "put", "global", key, "0")
        try:
            self.sync_timezone()
        except Exception:  # a time zone is a nicety, never a reason to fail the start-up
            pass

    def restore(self) -> None:
        self._run("shell", "wm", "size", "reset")
        self._run("shell", "wm", "density", "reset")
        for key in self.ANIMATION_SETTINGS:
            self._run("shell", "settings", "put", "global", key, "1")

    # --- a cloud phone's look and feel (cloudtools.set_device): all of these are undone when the task ends ---------------------------------------------
    def night_mode(self) -> bool:
        return "yes" in self._run("shell", "cmd", "uimode", "night").decode(errors="replace").lower()

    def set_night(self, on: bool) -> None:
        self._run("shell", "cmd", "uimode", "night", "yes" if on else "no")

    def font_scale(self) -> float:
        raw = self._run("shell", "settings", "get", "system", "font_scale").decode().strip()
        try:
            return float(raw)
        except ValueError:  # "null": the default
            return 1.0

    def set_font_scale(self, scale: float) -> None:
        self._run("shell", "settings", "put", "system", "font_scale", str(scale))

    def screen_timeout(self) -> int:
        raw = self._run("shell", "settings", "get", "system", "screen_off_timeout").decode().strip()
        return int(raw) if raw.lstrip("-").isdigit() else 0

    def set_screen_timeout(self, ms: int) -> None:
        self._run("shell", "settings", "put", "system", "screen_off_timeout", str(ms))

    def _display_now(self) -> tuple[str, str]:
        size = self._run("shell", "wm", "size").decode(errors="replace")
        density = self._run("shell", "wm", "density").decode(errors="replace")
        pick = lambda text, key: (re.search(rf"{key}:\s*(\S+)", text) or [None, ""])[1]
        return (pick(size, "Override size") or pick(size, "Physical size"), pick(density, "Override density") or pick(density, "Physical density"))

    def set_display(self, width: int, height: int, density: int) -> None:
        """Another screen size and density for a look-and-feel check; reset_display() puts back what it was before the first change."""
        if getattr(self, "_display_before", None) is None:
            self._display_before = self._display_now()
        self._run("shell", "wm", "size", f"{width}x{height}")
        self._run("shell", "wm", "density", str(density))
        self._size_at = None

    def reset_display(self) -> None:
        before = getattr(self, "_display_before", None)
        if before:
            self._run("shell", "wm", "size", before[0])
            self._run("shell", "wm", "density", before[1])
            self._display_before = None
        self._size_at = None

    def set_app_language(self, package: str, tag: str) -> bool:
        """Per-app language (Android 13+). Empty tag puts the app back on the system language. False when the app does not offer it."""
        self._run("shell", "cmd", "locale", "set-app-locales", shlex.quote(package), "--locales", shlex.quote(tag) if tag else "''")
        got = self._run("shell", "cmd", "locale", "get-app-locales", shlex.quote(package)).decode(errors="replace").lower()
        return (not tag) or tag.lower().split("-")[0] in got

    def package_dump(self, package: str) -> str:
        return self._run("shell", "dumpsys", "package", shlex.quote(package)).decode(errors="replace")

    def clear_app(self, package: str) -> None:
        """Stop an app and wipe its data (a throwaway browser after a link check)."""
        self._run("shell", "am", "force-stop", shlex.quote(package))
        self._run("shell", "pm", "clear", shlex.quote(package))

    def uninstall(self, package: str) -> None:
        self._run("shell", "pm", "uninstall", shlex.quote(package))

    def launcher_apps(self) -> list[str]:
        out = self._run("shell", "cmd", "package", "query-activities", "--brief", "-a", "android.intent.action.MAIN",
                        "-c", "android.intent.category.LAUNCHER").decode(errors="replace")
        return parse_launcher_packages(out)

    def accounts(self) -> list[tuple[str, str]]:
        return parse_accounts(self._run("shell", "dumpsys", "account").decode(errors="replace"))

    def packages(self) -> list[str]:
        out = self._run("shell", "pm", "list", "packages").decode(errors="replace")
        return [line.split(":", 1)[1].strip() for line in out.splitlines() if line.startswith("package:")]

    def apk_paths(self, package: str) -> list[str]:
        """Where the APK files of an installed app are on the phone (a base APK and any splits), from `pm path`. Empty if it is not installed."""
        out = self._run("shell", "pm", "path", package).decode(errors="replace")
        return [line.split(":", 1)[1].strip() for line in out.splitlines() if line.startswith("package:")]

    def pull(self, remote: str, local: str) -> None:
        self._run("pull", remote, str(local), timeout=300)

    def push(self, local: str, remote: str) -> None:
        """Copy a file to the phone (a picture the owner shared). The folder is created first."""
        self._run("shell", "mkdir", "-p", shlex.quote(remote.rsplit("/", 1)[0]))
        self._run("push", str(local), remote, timeout=120)

    def media_scan(self, remote: str) -> None:
        """Tell Android a new picture exists so the gallery and the photo pickers of other apps list it."""
        self._run("shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE", "-d", shlex.quote("file://" + remote))

    def remove_file(self, remote: str) -> None:
        self._run("shell", "rm", "-f", shlex.quote(remote))
        self.media_scan(remote)  # the gallery drops it too

    def install_apks(self, paths: list[str]) -> None:
        """Install an app from its APK files (a base APK plus splits go in together), replacing an older copy. Only the app, never anyone's data."""
        try:
            out = self._run("install-multiple", "-r", *map(str, paths), timeout=300).decode(errors="replace")
        except subprocess.CalledProcessError as e:  # adb prints the reason ("INSTALL_FAILED_...") and exits non-zero
            text = ((e.stdout or b"") + (e.stderr or b"")).decode(errors="replace")
            code = re.search(r"INSTALL_[A-Z_]+", text)
            raise InstallError(code.group(0) if code else "", text.strip()[-200:]) from e
        if "Success" not in out:
            raise InstallError("", out.strip()[-200:])

    def foreground(self) -> str:
        """Package name of the app in front."""
        from agent.checks import parse_focus
        return parse_focus(self._run("shell", "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'").decode(errors="replace"))

    def third_party_packages(self) -> list[str]:
        """Packages the owner or the agent installed (not the system image): the apps worth knowing about when choosing a phone."""
        out = self._run("shell", "pm", "list", "packages", "-3").decode(errors="replace")
        return sorted(line.split(":", 1)[1].strip() for line in out.splitlines() if line.startswith("package:"))

    def battery(self) -> tuple[int | None, bool]:
        """(charge level in percent, is it charging) from `dumpsys battery`."""
        out = self._run("shell", "dumpsys", "battery").decode(errors="replace")
        level = re.search(r"^\s*level:\s*(\d+)", out, re.M)
        return (int(level.group(1)) if level else None, bool(re.search(r"^\s*(AC|USB|Wireless) powered:\s*true", out, re.M)))

    def crashes(self) -> list[tuple[str, str]]:
        """(package, pid) of the app crashes Android has logged since the phone booted."""
        from agent.checks import parse_crashes
        return parse_crashes(self._run("shell", "logcat", "-b", "crash", "-d").decode(errors="replace"))

    def open_app(self, package: str) -> None:
        if package == "com.android.settings":  # Settings has no launcher entry on AOSP-based images
            return self.open_intent("android.settings.SETTINGS")
        try:
            out = self._run("shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")
            if b"No activities found" not in out:
                return
        except subprocess.CalledProcessError:  # monkey exits 251 on some images (the Redroid phone (Cloud phone 2)) although the app is installed
            pass
        component = parse_launcher_activity(self._run("shell", "cmd", "package", "resolve-activity", "--brief", "-c", "android.intent.category.LAUNCHER", package).decode(errors="replace"))
        if not component:
            raise ValueError(f"{package} has no launcher activity (it is not installed, or it is not an app you can open)")
        self.start_intent(["-n", component])

    def open_url(self, url: str) -> None:
        self._run("shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", shlex.quote(url))

    def start_intent(self, args: list[str]) -> None:
        """`am start` with pre-quoted arguments. am reports failures in its output, not always in the exit code."""
        out = self._run("shell", "am", "start", *args).decode(errors="replace")
        if "Error" in out:
            raise ValueError(out.strip().splitlines()[-1][:160])

    def calendar_count(self) -> int | None:
        """How many calendars the phone has (none without an account, and then no event can be saved); None when it cannot be read."""
        try:
            out = self._run("shell", "content", "query", "--uri", "content://com.android.calendar/calendars", "--projection", "_id").decode(errors="replace")
        except Exception:
            return None
        if "No result found" in out:
            return 0
        rows = out.count("Row:")
        return rows if rows else None

    def timezone(self) -> str:
        tz = self._run("shell", "getprop", "persist.sys.timezone").decode().strip()
        return tz or "UTC"

    def next_alarm(self) -> str | None:
        """Time of the next alarm clock from `dumpsys alarm` (for example '2026-10-29 06:45:00'), or None."""
        m = re.search(r"Next alarm clock information:.*?time:\d+ = (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)",
                      self._run("shell", "dumpsys", "alarm").decode(errors="replace"), re.S)
        return m.group(1) if m else None

    def has_timer(self) -> bool:
        return "com.android.deskclock.action.TIMER_EXPIRED" in self._run("shell", "dumpsys", "alarm").decode(errors="replace")

    def open_intent(self, action: str) -> None:
        self._run("shell", "am", "start", "-a", action)
