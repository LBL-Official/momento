"""The pre-commit guard catches oversize files, raw artifacts and key material."""

from __future__ import annotations

import importlib.util
from pathlib import Path

GUARD = Path(__file__).resolve().parents[2] / "tools" / "file_size_guard.py"
spec = importlib.util.spec_from_file_location("file_size_guard", GUARD)
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)


def put(rel: str, data: bytes) -> str:
    p = G.REPO / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return rel


def test_flags_oversize_raw_and_secrets(tmp_path):
    base = "research/kalshi_archive/.guard_test_tmp/"
    created = []
    try:
        created.append(put(base + "big.txt", b"x" * 3_000_000))
        created.append(put(base + "t.parquet", b"PAR1"))
        created.append(put(base + "seg.mkt", b"MKTAPE01"))
        created.append(put(base + "key.txt", b"-----BEGIN " + b"PRIVATE KEY-----\nabc\n"))
        created.append(put(base + "cfg.json", b'{"api_key' + b'_id": "0123456789abcdef0123456789abcdef"}'))
        created.append(put(base + "ok.md", b"hello"))
        assert G.check(base + "big.txt", G.DEFAULT_MAX)
        assert G.check(base + "t.parquet", G.DEFAULT_MAX)
        assert G.check(base + "seg.mkt", G.DEFAULT_MAX)
        assert G.check(base + "key.txt", G.DEFAULT_MAX)
        assert G.check(base + "cfg.json", G.DEFAULT_MAX)
        assert G.check(base + "ok.md", G.DEFAULT_MAX) == []
        # small conformance fixtures are allowed
        fx = put(G.FIXTURE_DIR + "_guard_test.mkt", b"MKTAPE01")
        created.append(fx)
        assert G.check(fx, G.DEFAULT_MAX) == []
    finally:
        for rel in created:
            (G.REPO / rel).unlink(missing_ok=True)
        d = G.REPO / base
        if d.exists():
            d.rmdir()
