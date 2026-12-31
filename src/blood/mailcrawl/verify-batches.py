# SPDX-License-Identifier: MIT
import json
import math
import os
from pathlib import Path
from statistics import median
import struct
import subprocess
import sys
import time

HEADER = struct.Struct(">BI")
VECTOR = struct.Struct("<768d")


def request(texts, grouped):
    data = [text.encode("utf-8") for text in texts]
    if not grouped:
        assert len(data) == 1
        return HEADER.pack(0, len(data[0])) + data[0]
    payload = struct.pack(">I", len(data)) + b"".join(struct.pack(">I", len(t)) + t for t in data)
    return HEADER.pack(3, len(payload)) + payload


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise RuntimeError(f"Short response: {len(data)} of {size} bytes")
    return data


def encode(child, texts, grouped=True):
    child.stdin.write(request(texts, grouped))
    child.stdin.flush()
    status, size = HEADER.unpack(read_exact(child.stdout, HEADER.size))
    if status or size != VECTOR.size * len(texts):
        raise RuntimeError(f"Rejected frame for {len(texts)} texts (status={status}, bytes={size})")
    got = list(VECTOR.iter_unpack(read_exact(child.stdout, size)))
    for row in got:
        assert abs(dot(row, row) - 1.0) < 1e-6
    return got


def dot(left, right):
    return math.fsum(x * y for x, y in zip(left, right, strict=True))


def verify(child):
    texts = [
        "Synthetic violet bicycle repair, tomorrow at noon.",
        "Laboratório do mar 🐝 — reuniões de terça e sexta. " * 3,
        "Synthetic parcel 175 is on the way.",
        "A new telescope mirror for the observatory",
        "東京駅",
    ]
    one = [encode(child, [text], False)[0] for text in texts]
    paired = encode(child, texts[:2]) + encode(child, texts[2:4]) + encode(child, texts[4:])
    reordered = encode(child, texts[::-1])[::-1]
    long = ["Quartz and copper " * 218, "Cedar grove north of the river."]
    long_single = [encode(child, [text], False)[0] for text in long]
    long_batch = encode(child, long)
    rows = list(zip(one, paired, strict=True)) + list(zip(one, reordered, strict=True))
    rows.extend(zip(long_single, long_batch, strict=True))
    assert paired[-1] == one[-1]
    scores = [dot(x, y) for x, y in rows]
    assert min(scores) >= 0.999, min(scores)
    for i, y in enumerate(reordered):
        assert max(range(len(texts)), key=lambda j: dot(one[j], y)) == i
    times = [[], []]
    for i in range(8):
        for grouped in [i % 2, 1 - (i % 2)]:
            start = time.perf_counter_ns()
            if grouped:
                encode(child, texts[:2])
            else:
                for text in texts[:2]:
                    encode(child, [text], False)
            times[grouped].append((time.perf_counter_ns() - start) / 1e6)
    return dict(rows=len(rows), cosine_min=min(scores), bitwise_equal=sum(x == y for x, y in rows),
                top1=len(texts), pair_median_ms=[round(median(xs), 3) for xs in times])


def main(binary, mode, model):
    if mode not in ("gemma", "mlx8"):
        raise SystemExit("expected gemma or mlx8")
    env = dict(PATH="/nonexistent", HF_HUB_OFFLINE="1", MAILCRAWL_MLX_MODE=mode,
               MAILCRAWL_MLX_MODEL=str(Path(model).resolve(strict=True)), MAILCRAWL_MLX_MAX_TOKENS="2048")
    with subprocess.Popen([str(Path(binary).resolve(strict=True)), "--blood-inference-child"],
                          cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env) as child:
        try:
            result = verify(child)
            child.stdin.close()
            assert child.wait(timeout=30) == 0 and not child.stdout.read()
        finally:
            if child.poll() is None:
                child.kill()
    print(json.dumps(dict(mode=mode, **result), sort_keys=True))


if __name__ == "__main__":
    main(*sys.argv[1:])
