"""loop.settle with the pre-action screen: a slow phone that starts drawing the next screen late is not judged on the old one."""
import io
import time
import unittest
from unittest import mock

from PIL import Image

from agent import loop


def frame(shade: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (360, 800), (shade, shade, shade)).save(buf, "PNG")
    return buf.getvalue()


OLD, NEW = frame(40), frame(200)


class SlowPhone:
    """Shows the old screen for `lag` screenshots after the action, then the new one."""
    def __init__(self, lag: int, then: bytes = NEW):
        self.lag, self.then, self.shots = lag, then, 0

    def screenshot(self):
        self.shots += 1
        return OLD if self.shots <= self.lag else self.then


class Settle(unittest.TestCase):
    def setUp(self):
        self.clock = [0.0]
        patches = [mock.patch.object(loop.time, "sleep", lambda s: self.clock.__setitem__(0, self.clock[0] + s)),
                   mock.patch.object(loop.time, "time", lambda: self.clock[0])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def last(self, phone):
        return phone.screenshot()  # what the next observation would see

    def test_without_the_old_screen_two_old_frames_count_as_settled(self):
        phone = SlowPhone(lag=4)
        loop.settle(phone, 0.4)
        self.assertEqual(self.last(phone), OLD)  # the bug on the LineageOS VM: judged before the new screen was drawn

    def test_with_the_old_screen_it_waits_for_the_new_one_to_be_drawn(self):
        phone = SlowPhone(lag=4)
        loop.settle(phone, 0.4, before=OLD)
        self.assertEqual(self.last(phone), NEW)

    def test_an_action_that_changes_nothing_costs_only_the_quiet_wait(self):
        phone = SlowPhone(lag=10 ** 6)
        loop.settle(phone, 0.4, before=OLD, quiet=1.2)
        self.assertLess(self.clock[0], 0.4 + 1.2 + 0.5)
        self.assertEqual(phone.unsettled, 0)

    def test_a_fast_phone_is_not_slowed_down(self):
        phone = SlowPhone(lag=0)
        loop.settle(phone, 0.4, before=OLD, quiet=1.2)
        self.assertLess(self.clock[0], 0.4 + 0.5)

    def test_only_actions_that_bring_a_new_screen_wait_for_it(self):
        self.assertIn("tap", loop.NAVIGATES)
        self.assertIn("open_settings", loop.NAVIGATES)
        self.assertNotIn("type", loop.NAVIGATES)  # typing changes a few pixels at once: no quiet wait per character
        self.assertNotIn("scroll", loop.NAVIGATES)


if __name__ == "__main__":
    unittest.main()
