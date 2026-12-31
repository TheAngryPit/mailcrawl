# SPDX-License-Identifier: MIT
"""Reuse the installed-client upgrade and CrawlBar contracts on private copies."""
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile

scripts = Path(__file__).resolve().parents[3] / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, scripts / f"check-{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


if not __debug__:
    raise SystemExit("Keep assertions enabled")
os.umask(0o077)
source = Path(sys.argv[1]).resolve(strict=True)
with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="installed-native.") as work:
    root = Path(work) / ".mailcrawl-native"
    root.mkdir()
    dest = root / "bin"
    dest.mkdir()
    binary = dest / "mailcrawl"
    shutil.copy2(source, binary)
    shutil.copytree(source.parent / "mlx-swift_Cmlx.bundle", dest / "mlx-swift_Cmlx.bundle")
    os.environ["PATH"] = str(dest) + os.pathsep + os.environ["PATH"]
    upgrade = root / "upgrade"
    upgrade.mkdir()
    load("upgrade").check(str(binary), upgrade)
    print("Upgrade and recovery passed")
    bar = load("crawlbar")
    home = root / "home"
    home.mkdir()
    shutil.copy2(Path(shutil.which("crawlbar")).resolve(strict=True), home / "crawlbar")
    (home / "crawlbar").chmod(0o700)
    target = root / "fixture.mbox"
    shutil.copyfile(bar.FIXTURE, target)
    bar.FIXTURE = target
    bar.check(home)
    print("CrawlBar checks passed")
