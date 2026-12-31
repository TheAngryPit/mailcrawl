# SPDX-License-Identifier: MIT
"""Synthetic, offline Apple Silicon acceptance check for the packaged MailCrawl binary."""
import fcntl
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile


def verify(binary, model, root, pressure_binary=None):
    env = dict(PATH="/usr/bin:/bin", HOME=str(root), TMPDIR=str(root),
               HF_HUB_OFFLINE="1", MAILCRAWL_MLX_MODEL=str(model), MAILCRAWL_MLX_MODE="mlx8")
    config = root / "settings.toml"

    def cli(*args, expected=None):
        p = subprocess.run([binary, "--json", "--home", root / "archive", "--config", config,
                            *args, "--account", "personal"], cwd=root, env=env, capture_output=True, timeout=30)
        doc = json.loads(p.stdout)
        assert doc.get("error") == expected and (p.returncode == 0) == (expected is None), doc
        return doc

    cli("init", "--email", "owner@example.com")
    mbox = root / "one.mbox"
    mbox.write_text("""From 1500@example.com Thu Jan 02 10:00:00 +0000 2020
X-GM-THRID: 1500
From: Sender <sender@example.com>
To: Owner <owner@example.com>
Subject: Orchid note
Message-ID: <orchid@example.com>
Date: Thu, 02 Jan 2020 10:00:00 +0000
Content-Type: text/plain; charset=UTF-8

Orchid.

""")
    raw = config.read_text()
    with subprocess.Popen([binary, "--blood-inference-child"], stdin=-1, stdout=-1,
                          cwd=root, env=env) as worker:
        try:
            worker.stdin.write(struct.pack(">BI", 0, 6) + b"orchid")
            worker.stdin.flush()
            header = worker.stdout.read(5)
            if header == struct.pack(">BI", 4, 0):
                print("MLX paused by the memory guard. Healthy worker control not verified.", file=sys.stderr)
                raise SystemExit(75)
            assert header == struct.pack(">BI", 0, 6144), header
            assert len(worker.stdout.read(6144)) == 6144
            assert cli("import", "mbox", mbox)["n_new"] == 1
            assert cli("embed")["embedded"] == 0
            assert cli("search", "Orchid")["hits"]
            config.write_text(raw + '\n[inference]\nembeddings=true\nsearch-embedding=true\nembedder="mlx"\nbatch_size=2\n')
            cli("embed", expected="inference_busy")
            assert worker.poll() is None
        finally:
            worker.stdin.close()
            assert worker.wait(timeout=10) == 0
    if pressure_binary:
        original, binary = binary, pressure_binary
        cli("embed", expected="inference_paused")
        binary = original
        print("PASS simulated pressure, worker released")
    assert cli("embed")["embedded"] == 1
    lock = os.open("/private/tmp/com.theangrypit.mailcrawl.mlx.lock",
                   os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert cli("embed")["embedded"] == 0
        assert cli("search", "Orchid")["hits"]
        assert cli("search", "Orchid", "--embedder", "mlx")["hits"]
        adapter = root / "executor"
        adapter.write_text("#!" + str(Path(sys.executable).resolve()) + " -I\n" +
                           Path(__file__).with_name("verify-mcr-gmail.py").read_text())
        adapter.chmod(0o700)
        (root / "phase").write_text("batch")
        sync = ("sync", "--executor", adapter, "--executor-account", "example-fixture",
                "--executor-namespace", "tools.example_mail")
        assert cli(*sync, "--since", "100", "--until", "300")["n_new"] == 4
        assert cli(*sync, "--until", "301")["n_new"] == 0
        assert cli("search", "lantern")["hits"]
        assert cli("knn")["ok"]
        cli("search", "Orchid", "--semantic", expected="inference_busy")
    finally:
        os.close(lock)
    assert cli("search", "Orchid", "--semantic")["hits"]
    print("PASS lexical search, sync, replay and knn under held lock, exclusive MLX, rollback, release, index reuse and semantic query")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    with tempfile.TemporaryDirectory(prefix="mailcrawl-p10.", dir="/private/tmp") as temp:
        home = Path(temp) / "home"
        home.mkdir(mode=0o700)
        verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), home,
               Path(sys.argv[3]).resolve(strict=True) if len(sys.argv) > 3 else None)
