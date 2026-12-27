"""Synthetic end-to-end checks for the optional native process."""
import base64
import json
import math
import os
import select
import subprocess
import tempfile
import unittest
from pathlib import Path


class WorkerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        binary = os.environ.get("MAILCRAWL_SWIFT_MLX")
        model = os.environ.get("MAILCRAWL_SWIFT_MODEL")
        if not binary or not model:
            raise unittest.SkipTest("set MAILCRAWL_SWIFT_MLX and MAILCRAWL_SWIFT_MODEL")
        cls.process = subprocess.Popen([binary, model], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, bufsize=0,
                                       env={"PATH": "/nonexistent", "HF_HUB_OFFLINE": "1"})

    @classmethod
    def tearDownClass(cls):
        cls.process.stdin.close()
        cls.process.wait(timeout=10)
        cls.stderr = cls.process.stderr.read()
        cls.process.stdout.close()
        cls.process.stderr.close()

    def request(self, data):
        self.process.stdin.write(json.dumps(data).encode() + b"\n")
        self.process.stdin.flush()
        ready, _, _ = select.select([self.process.stdout], [], [], 45)
        self.assertTrue(ready, "worker must respond while stdin remains open")
        return json.loads(self.process.stdout.readline())

    def test_incomplete_or_corrupt_snapshot_fails_before_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "model.safetensors").write_bytes(b"synthetic")
            (root / "config.json").write_text("{}")
            result = subprocess.run([os.environ["MAILCRAWL_SWIFT_MLX"], str(root)],
                                    input=b'{"texts":["synthetic"],"max_tokens":5}\n',
                                    capture_output=True, timeout=10, env={"PATH": "/nonexistent"})
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, b"")
            self.assertNotIn(b"synthetic", result.stderr)

    def test_text_batch_and_recovery(self):
        items = ["task: search result | query: synthetic one", "title: example | text: synthetic two"]
        result = self.request(dict(texts=items, max_tokens=512, debug_tokens=True))
        self.assertEqual(result["profile"], "swift-mlx-eg2-v1")
        self.assertEqual(len(result["vectors"]), 2)
        self.assertEqual(len(result["tokens"]), 2)
        for vector in result["vectors"]:
            self.assertEqual(len(vector), 768)
            self.assertTrue(all(math.isfinite(x) for x in vector))
            self.assertAlmostEqual(math.hypot(*vector), 1.0, places=5)
        truncated = self.request(dict(texts=["palavra " * 700], max_tokens=32, debug_tokens=True))
        self.assertEqual(len(truncated["tokens"][0]), 32)
        for invalid in [dict(texts=["a" * 131073], max_tokens=512), dict(texts=[], max_tokens=512), dict(texts=["x"]*33, max_tokens=512),
                        dict(texts=["x"], max_tokens=2049), dict(texts=["x"], max_tokens=512, unknown=1)]:
            self.assertEqual(self.request(invalid)["error"], "invalid_request")
        self.assertEqual(len(self.request(dict(texts=["test"], max_tokens=10))["vectors"]), 1)

    def test_fragmented_and_pipelined_requests(self):
        valid = json.dumps(dict(texts=["chunked"], max_tokens=8)).encode()
        for fragment in (b" " * 4095 + valid[:1], valid[1:] + b"\n{}\n" + valid + b"\n"):
            self.assertEqual(self.process.stdin.write(fragment), len(fragment))
        for expected in [True, False, True]:
            ready, _, _ = select.select([self.process.stdout], [], [], 45)
            self.assertTrue(ready)
            response = json.loads(self.process.stdout.readline())
            if expected:
                self.assertEqual(len(response["vectors"][0]), 768)
            else:
                self.assertEqual(response["error"], "invalid_request")

    def test_image(self):
        png = base64.b64encode(bytes.fromhex(
            "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
            "0000000c49444154789c63606060000000040001f61738550000000049454e44ae426082"
        )).decode()
        result = self.request(dict(image=png, max_tokens=512))
        self.assertEqual(result["profile"], "swift-mlx-eg2-v1")
        self.assertEqual(len(result["vectors"][0]), 768)
        self.assertAlmostEqual(math.hypot(*result["vectors"][0]), 1.0, places=5)
        self.assertEqual(self.request(dict(image="invalid", max_tokens=512))["error"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
