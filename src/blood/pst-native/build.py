#!/usr/bin/env python3
"""Build an isolated, fixture-only experiment; Python is not part of its runtime."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request

URL = "https://files.pythonhosted.org/packages/e9/9a/9aec96da044c46c0c57ac48cd26468aa1b6af5936ff22522387057c168cd/libpff_python-20261030.tar.gz"
SHA = "4c8ac02a2df557feddb367a1e06086ea1e206520a69c95559aeefd6d02a6a059"
HERE = Path(__file__).resolve().parent


def call(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True)


def main():
    contacts_only = sys.argv[3:] == ["--contacts-only"]
    if len(sys.argv) != 3 and not contacts_only:
        raise SystemExit("usage: build.py NEW_OUTPUT_DIRECTORY SYNTHETIC_FIXTURE_DIRECTORY [--contacts-only]")
    os.environ["MACOSX_DEPLOYMENT_TARGET"] = "15.0"
    dest = Path(sys.argv[1]).absolute()
    fixtures = Path(sys.argv[2]).absolute()
    dest.mkdir(mode=0o700)
    try:
        with tempfile.TemporaryDirectory(prefix="pst-native-build-") as name:
            tmp = Path(name)
            archive = tmp / "libpff.tar.gz"
            with urllib.request.urlopen(URL, timeout=60) as response, archive.open("wb") as f:
                shutil.copyfileobj(response, f)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != SHA:
                raise ValueError("libpff source digest mismatch")
            call("tar", "-xzf", str(archive), "-C", str(tmp))
            source = tmp / "libpff_python-20261030"
            patch = dest / "stream.patch"
            shutil.copyfile(HERE / "stream.patch", patch)
            call("git", "apply", "--no-index", "--whitespace=error", str(patch), cwd=source)
            prefix = dest / "libpff"
            call("./configure", f"--prefix={prefix}", "--disable-nls", "--disable-static", cwd=source)
            call("make", "-j1", cwd=source)
            call("make", "install", cwd=source)
            work = tmp / "work"
            work.mkdir()
            for path in ("main.blood", "package.blood"):
                shutil.copy2(HERE / path, work / path)
            lib = work / "vendor" / "lib"
            lib.mkdir(parents=True)
            shutil.copyfile(prefix / "lib" / "libpff.dylib", lib / "libpff.dylib")
            db = tmp / "blood-store"
            call("blood", "--db", str(db), "check", cwd=work)
            call("blood", "--db", str(db), "lint", cwd=work)
            binary = dest / "pst-projection"
            call("blood", "--db", str(db), "build", "-o", str(binary), cwd=work)
            linked = subprocess.check_output(["otool", "-L", str(binary)], text=True)
            candidates = [line.strip().split(" ", 1)[0] for line in linked.splitlines()[1:]
                          if Path(line.strip().split(" ", 1)[0]).name.startswith("libpff")]
            if len(candidates) != 1:
                raise ValueError("expected exactly one libpff dependency")
            call("install_name_tool", "-change", candidates[0],
                 "@loader_path/libpff/lib/" + Path(candidates[0]).name, str(binary))
            call("codesign", "--force", "--sign", "-", str(binary))
            shutil.copy2(HERE / "fixture.sb", dest / "fixture.sb")
            call(str(HERE / "test.sh"), str(binary), str(fixtures), *sys.argv[3:])
            shutil.copy2(archive, dest / "libpff-source.tar.gz")
            shutil.copy2(source / "COPYING", dest / "COPYING.libpff")
            shutil.copy2(source / "COPYING.LESSER", dest / "COPYING.LESSER.libpff")
    except BaseException:
        shutil.rmtree(dest)
        raise
    print(f"Built and tested {dest / 'pst-projection'}")


if __name__ == "__main__":
    main()
