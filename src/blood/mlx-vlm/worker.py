"""Explicit local EG2 worker. No ML imports before admission and a valid packet."""
import ctypes
import fcntl
import hashlib
import math
import os
from pathlib import Path
import resource
import select
import struct
import subprocess
import sys
import time

LEASE = Path("/private/tmp/com.theangrypit.mailcrawl.mlx.lock")
LIMIT = 3 * 1024**3
IDLE = 2.0
EXIT_GRACE = 0.25
MAX_PACKET = 32 * 1024**2
PRESSURE, BUSY, METRICS, BUDGET, TIMEOUT = range(10, 15)
INVALID, MODEL, ENCODING, OWNER, INTERNAL, LOCK = range(15, 21)
METRICS_INITIAL, METRICS_MONITOR, METRICS_CHILD, METRICS_GATE = range(21, 25)


class Refusal(ValueError):
    def __init__(self, code):
        super().__init__("local embedding refused")
        self.code = code
PIN = {
    "config.json": "35e55812554bf172f9321f5c6a25d58810432db9eeeb38094723a04e8d3dd9af",
    "model.safetensors": "6b7e97f9687ad422ab3625a1cdf6002892187d7dd04d01b2a09253fa1e5d4cfd",
    "model.safetensors.index.json": "f7244e4a2294cec8281fd884ab93e0a1df53a24bd4de8ac9e5882743bd1c502c",
    "preprocessor_config.json": "ea2ae257e901064abdd98dceb19f2b0da06af600bed15e0f99f5c85c37ee9d78",
    "processor_config.json": "168f6a08522f3ce5dea596d94d003af2fd691742d4f41fe1f9d8cce76bfbf69c",
    "tokenizer.json": "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
    "tokenizer_config.json": "17bd5d6e9364ca49a534e1502076593317c298d4a663623091ed45388f004874",
}
lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")


def require(ok):
    if not ok:
        raise Refusal(INVALID)


def pressure():
    level = ctypes.c_int()
    size = ctypes.c_size_t(ctypes.sizeof(level))
    rc = lib.sysctlbyname(b"kern.memorystatus_vm_pressure_level",
                         ctypes.byref(level), ctypes.byref(size), None, 0)
    return level.value if rc == 0 and size.value == 4 else 0


def footprint(pid):
    info = (ctypes.c_uint64 * 32)()
    if pid <= 1 or lib.proc_pid_rusage(pid, 2, ctypes.byref(info)) != 0:
        return 0
    return info[9]


def admitted(level, sizes):
    return level == 1 and bool(sizes) and min(sizes) > 0 and sum(sizes) < LIMIT


def admission_failure(level, sizes):
    if level == 0 or not sizes or min(sizes) <= 0:
        return METRICS
    if level != 1:
        return PRESSURE
    if sum(sizes) >= LIMIT:
        return BUDGET
    return 0


def acquire(path):
    path.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        os.close(fd)
        raise
    return fd


def verify(root):
    require(root.is_absolute() and {p.name for p in root.iterdir()} == PIN.keys())
    for name, expected in PIN.items():
        p = root / name
        require(not p.is_symlink() and p.is_file())
        with p.open('rb') as f:
            require(hashlib.file_digest(f, 'sha256').hexdigest() == expected)


def parse(data):
    require(0 < len(data) <= MAX_PACKET)
    parts, at, frames, images, audio = [], 0, 0, 0, 0
    while at < len(data):
        require(at + 8 <= len(data) and len(parts) < 37)
        kind, n = struct.unpack_from(">II", data, at)
        at += 8
        require(0 < n <= len(data)-at)
        part = data[at:at+n]
        at += n
        if kind == 0:
            require(not parts and n <= 65536)
            part.decode("utf-8")
        elif kind in (1, 3):
            require(n == 442376 and struct.unpack_from(">II", part) == (384,384))
            frames += kind == 3
            images += kind == 1
            require(frames <= 32 and images <= 4)
            part = part[8:]
        elif kind == 2:
            audio += 1
            require(audio == 1 and 322 <= n <= 358400 and n % 2 == 0)
        else:
            raise Refusal(INVALID)
        parts.append((kind, part))
    return parts


def read_exact(fd, n, deadline, idle=False):
    buf = bytearray()
    while len(buf) < n:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            if idle and not buf:
                return None
            raise Refusal(TIMEOUT)
        chunk = os.read(fd, min(n-len(buf), 65536))
        if not chunk and idle and not buf:
            return None
        require(chunk)
        buf.extend(chunk)
    return bytes(buf)


def serve(fd, out, load, once):
    model = None
    for _ in range(1 if once else 32):
        head = read_exact(fd, 5, time.monotonic()+IDLE, True)
        if head is None:
            if once:
                raise Refusal(INVALID)
            return
        tag, size = struct.unpack(">BI", head)
        require(tag == 4 and 0 < size <= MAX_PACKET)
        parts = parse(read_exact(fd, size, time.monotonic()+5))
        if model is None:
            try:
                model = load()
            except Exception as exc:
                raise Refusal(MODEL) from exc
        try:
            vector = model.encode(parts)
            if len(vector) != 768 or not abs(math.hypot(*vector)-1) < 0.00001:
                raise ValueError("invalid vector")
        except Exception as exc:
            raise Refusal(ENCODING) from exc
        out.write(struct.pack(">BI", 0, 6144) + struct.pack("<768d", *vector))
        out.flush()
        del parts, vector


def load():
    root = Path(os.environ["MAILCRAWL_VLM_MODEL"])
    packages = os.getenv("MAILCRAWL_VLM_PACKAGES")
    if packages:
        require(Path(packages).is_absolute())
        sys.path.insert(0, packages)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from encoder import Encoder
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        verified = pool.submit(verify, root)
        # Only trusted dependencies are imported here. No checkpoint file
        # reaches the tokenizer or model loader until all pins match.
        import importlib
        importlib.import_module("mlx_vlm.embedding_loader")
        importlib.import_module("transformers.models.gemma4.feature_extraction_gemma4")
        verified.result()
    return Encoder(root)


def supervise(once):
    owner = os.getppid()
    me = os.getpid()
    failure = admission_failure(pressure(), [footprint(me), footprint(owner)])
    if failure:
        return METRICS_INITIAL if failure == METRICS else failure
    if not select.select([0], [], [], IDLE)[0]:
        return 0
    try:
        lease = acquire(LEASE)
    except BlockingIOError:
        return BUSY
    except OSError:
        return LOCK
    try:
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                   HF_HUB_DISABLE_TELEMETRY="1", TOKENIZERS_PARALLELISM="false")
        deadline = time.monotonic() + (60 if once else 150)
        gate_read, gate_write = os.pipe()
        try:
            done_read, done_write = os.pipe()
        except BaseException:
            os.close(gate_read)
            os.close(gate_write)
            raise
        try:
            os.set_blocking(done_read, False)
            cmd = [sys.executable, "-I", "-B", __file__, "_encode", str(lease),
                   str(int(once)), str(gate_read), str(done_write)]
            with subprocess.Popen(cmd, pass_fds=(lease, gate_read, done_write), env=env,
                                  stderr=subprocess.DEVNULL) as child:
                try:
                    os.close(gate_read)
                    gate_read = -1
                    os.close(done_write)
                    done_write = -1
                    ready = False
                    completed = False
                    exit_deadline = None
                    gate_deadline = time.monotonic() + 0.25
                    while child.poll() is None:
                        sizes = [footprint(pid) for pid in (owner, me, child.pid)]
                        if child.poll() is not None:
                            break
                        if os.getppid() != owner:
                            return OWNER
                        if time.monotonic() >= deadline:
                            return TIMEOUT
                        try:
                            signal = os.read(done_read, 1)
                        except BlockingIOError:
                            signal = b''
                        completed = completed or signal == b'1'
                        level = pressure()
                        failure = admission_failure(level, sizes)
                        if ready and completed and sizes[0] > 0 and sizes[1] > 0 and sizes[2] <= 0:
                            if level == 0:
                                return METRICS_MONITOR
                            if level != 1:
                                return PRESSURE
                            if sum(sizes[:2]) >= LIMIT:
                                return BUDGET
                            if exit_deadline is None:
                                exit_deadline = time.monotonic() + EXIT_GRACE
                            if time.monotonic() < exit_deadline:
                                time.sleep(.01)
                                continue
                            return METRICS_MONITOR
                        if failure == METRICS:
                            if not ready and time.monotonic() < gate_deadline:
                                time.sleep(.01)
                                continue
                            if ready:
                                time.sleep(.01)
                                if child.poll() is not None:
                                    break
                                failure = admission_failure(
                                    pressure(), [footprint(pid) for pid in (owner, me, child.pid)])
                                if failure == METRICS and child.poll() is not None:
                                    break
                        if failure:
                            return METRICS_MONITOR if failure == METRICS else failure
                        if not ready:
                            os.write(gate_write, b"1")
                            os.close(gate_write)
                            gate_write = -1
                            ready = True
                        time.sleep(.025)
                    return child.returncode if child.returncode in (0, *range(10, 25)) else INTERNAL
                finally:
                    if child.poll() is None:
                        child.kill()
                    child.wait()
        finally:
            if gate_read >= 0:
                os.close(gate_read)
            if gate_write >= 0:
                os.close(gate_write)
            os.close(done_read)
            if done_write >= 0:
                os.close(done_write)
    finally:
        os.close(lease)


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0,0))
    if len(sys.argv)==6 and sys.argv[1]=="_encode":
        fd = int(sys.argv[2])
        require(os.path.samestat(os.fstat(fd), LEASE.stat()))
        level = pressure()
        if level != 1:
            return METRICS_CHILD if level == 0 else PRESSURE
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        gate = int(sys.argv[4])
        try:
            if os.read(gate, 1) != b"1":
                return METRICS_GATE
        finally:
            os.close(gate)
        done = int(sys.argv[5])
        try:
            serve(0, sys.stdout.buffer, load, sys.argv[3]=="1")
            os.write(done, b"1")
        finally:
            os.close(done)
        return 0
    require(sys.argv[1:] in (["--once"],["--embeddinggemma-worker"]))
    return supervise(sys.argv[1]=="--once")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Refusal as exc:
        sys.exit(exc.code)
    except (UnicodeError, struct.error):
        sys.exit(INVALID)
    except Exception:
        sys.exit(INTERNAL)
