import json
import os
import tempfile
import unittest
from unittest import mock

from agent import spend
from agent.model import MetaClient
from agent.museimage import MuseImage


class FakeResponse:
    def __init__(self, body: dict):
        self.body = json.dumps(body).encode()

    def read(self, *a):
        return self.body


class SpendTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "spend.jsonl")
        self.env = mock.patch.dict(os.environ, {"MUSE_SPEND_LOG": self.path, "META_API_KEY": "k"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def rows(self):
        with open(self.path) as f:
            return [json.loads(line) for line in f]

    def test_token_cost_prices_cached_input_apart(self):
        usage = {"prompt_tokens": 1_000_000, "completion_tokens": 100_000, "prompt_tokens_details": {"cached_tokens": 400_000}}
        inp, cached, out, usd = spend.token_cost("muse-wonder-1.0", usage)
        self.assertEqual((inp, cached, out), (1_000_000, 400_000, 100_000))
        self.assertAlmostEqual(usd, 0.4 * 0.20 + 0.6 * 4.00 + 0.1 * 20.00)
        self.assertAlmostEqual(spend.token_cost("muse-spark-1.3", {"input_tokens": 1_000_000})[3], 1.25)

    def test_chat_search_and_image_calls_are_logged_with_their_cost(self):
        chat = {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}
        found = {"output": [{"type": "web_search_call", "results": []}, {"type": "message", "content": [{"text": "x"}]}], "usage": {"input_tokens": 2000, "output_tokens": 50}}
        with mock.patch("urllib.request.urlopen", side_effect=[FakeResponse(chat), FakeResponse(found)]):
            m = MetaClient("muse-spark-1.3")
            m.chat("s", [{"role": "user", "content": "q"}])
            m.search("q")
        MuseImage(transport=lambda path, body: {"data": [{"b64_json": "iVBORw=="}]}).generate("a cat")
        chat_row, search_row, image_row = self.rows()
        self.assertEqual((chat_row["kind"], chat_row["in"], chat_row["out"]), ("chat", 1000, 100))
        self.assertAlmostEqual(chat_row["usd"], (1000 * 1.25 + 100 * 4.25) / 1e6, places=5)
        self.assertAlmostEqual(search_row["usd"], (2000 * 1.25 + 50 * 4.25) / 1e6 + 0.0025, places=5)
        self.assertEqual((image_row["model"], image_row["usd"]), ("muse-image-1.0", 0.01))
        self.assertIn("total", spend.summary(self.path))

    def test_transcription_is_priced_by_the_clip_length(self):
        import io, wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:  # 3 s of 16 kHz mono silence
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(b"\0\0" * 48000)

        class Resp:
            status_code, text = 200, ""
            def json(self): return {"transcript": "hi"}

        with mock.patch("httpx.post", lambda *a, **k: Resp()):
            MetaClient("muse-voice-transcribe-1.0").transcribe(buf.getvalue())
        row, = self.rows()
        self.assertEqual(row["seconds"], 3.0)
        self.assertAlmostEqual(row["usd"], 3 * 0.18 / 3600)

    def test_rows_carry_the_bot_and_job_they_were_spent_for(self):
        from agent import logs
        with logs.bind(bot="b1", job="j1", req="r1"):
            spend.record("muse-wonder-1.0", "chat", 0.5)
        row, = self.rows()
        self.assertEqual((row["bot"], row["job"]), ("b1", "j1"))
        self.assertNotIn("req", row)

    def test_nothing_is_written_when_the_ledger_is_off(self):
        with mock.patch.dict(os.environ, {"MUSE_SPEND_LOG": ""}):
            spend.record("muse-wonder-1.0", "chat", 1.0)
        self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main()
