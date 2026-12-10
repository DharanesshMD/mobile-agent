"""QEMU's control socket (QMP) for the LineageOS phone: a screenshot and touch and key input without adb.

adb on Android 17 stays locked until the first-time setup is finished and USB debugging is allowed, so the guided setup (agent/lineagesetup.py)
shows the screen through `screendump` and passes the owner's clicks on as touches on the VM's USB tablet. Nothing here is used once adb works.
"""
import json
import os
import socket
import struct
import tempfile
import time

KEYS = {"up": "up", "down": "down", "enter": "ret", "back": "esc", "home": "home"}  # what the page's buttons send; recovery menus use up/down/enter


class QmpError(RuntimeError):
    pass


class Qmp:
    def __init__(self, path: str, timeout: float = 10):
        self.path, self.timeout = str(path), timeout

    def _call(self, commands: list[tuple[str, dict]]) -> list:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(self.timeout)
        try:
            s.connect(self.path)
            f = s.makefile("rw")
            json.loads(f.readline())  # the greeting
            out = []
            for name, args in [("qmp_capabilities", {}), *commands]:
                f.write(json.dumps({"execute": name, **({"arguments": args} if args else {})}) + "\n")
                f.flush()
                while True:
                    r = json.loads(f.readline())
                    if "error" in r:
                        raise QmpError(r["error"].get("desc", "QEMU refused the command"))
                    if "return" in r:
                        out.append(r["return"])
                        break  # anything else is an event: skip it
            return out[1:]
        except (OSError, ValueError) as e:
            raise QmpError(f"QEMU's control socket did not answer ({type(e).__name__})") from None
        finally:
            s.close()

    def screenshot(self) -> bytes:
        """A PNG of the VM's screen, straight from the display device (works with no window and before adb)."""
        fd, path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            self._call([("screendump", {"filename": path, "format": "png"})])
            data = open(path, "rb").read()
        finally:
            os.unlink(path)
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            raise QmpError("QEMU returned no picture")
        return data

    def size(self) -> tuple[int, int]:
        return struct.unpack(">II", self.screenshot()[16:24])

    @staticmethod
    def _abs(x: float, y: float, w: int, h: int) -> list[dict]:
        clamp = lambda v, n: max(0, min(32767, int(v * 32767 / max(1, n - 1))))
        return [{"type": "abs", "data": {"axis": "x", "value": clamp(x, w)}}, {"type": "abs", "data": {"axis": "y", "value": clamp(y, h)}}]

    def tap(self, x: float, y: float, size: tuple[int, int] | None = None) -> None:
        w, h = size or self.size()
        btn = lambda down: {"type": "btn", "data": {"down": down, "button": "left"}}
        self._call([("input-send-event", {"events": self._abs(x, y, w, h) + [btn(True)]})])
        time.sleep(0.1)
        self._call([("input-send-event", {"events": self._abs(x, y, w, h) + [btn(False)]})])

    def swipe(self, x1: float, y1: float, x2: float, y2: float, steps: int = 16, size: tuple[int, int] | None = None) -> None:
        w, h = size or self.size()
        btn = lambda down: {"type": "btn", "data": {"down": down, "button": "left"}}
        cmds = [("input-send-event", {"events": self._abs(x1, y1, w, h) + [btn(True)]})]
        cmds += [("input-send-event", {"events": self._abs(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps, w, h)}) for i in range(1, steps + 1)]
        cmds.append(("input-send-event", {"events": self._abs(x2, y2, w, h) + [btn(False)]}))
        self._call(cmds)

    def key(self, name: str) -> None:
        code = KEYS.get(name)
        if not code:
            raise QmpError(f"unknown key {name!r}; use one of {', '.join(KEYS)}")
        self._call([("send-key", {"keys": [{"type": "qcode", "data": code}]})])
