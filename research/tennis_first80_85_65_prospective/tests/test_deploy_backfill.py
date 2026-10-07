"""Deployment rendering (no launchctl, no secret read) and the optional historical backfill (offline fake transport)."""
from __future__ import annotations

import json
import plistlib
import stat
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

import tfx  # noqa: F401
from momento_archive.config import ArchiveConfig
from momento_archive.kalshi_public import KalshiPublic
from tfx import backfill, deploy
from tfx import ledger as LG


def layout(tmp_path, secret=None):
    home = tmp_path / "home"
    home.mkdir()
    return deploy.Layout(home, secret or home / ".kalshi" / "archiver.json", Path("/opt/homebrew/Cellar/python@3.14/bin/python3.14"))


def test_plists_render_with_keepalive_and_no_desktop_paths(tmp_path):
    lo = layout(tmp_path)
    c, a = deploy.collector_plist(lo), deploy.agent_plist(lo)
    for p in (c, a):
        parsed = plistlib.loads(deploy.render(p))
        assert parsed["KeepAlive"] is True and parsed["RunAtLoad"] is True and "Desktop" not in json.dumps(parsed)
    assert c["ProgramArguments"][:2] == [str(lo.collector_bin), "run"] and "--secret" in c["ProgramArguments"]
    assert c["ProgramArguments"][c["ProgramArguments"].index("--subscription-mode") + 1] == "shared"
    assert a["ProgramArguments"][1:3] == ["-m", "tfx.agent"] and a["EnvironmentVariables"]["PYTHONPATH"] == str(lo.src)
    assert deploy.desktop_violations(lo) == []
    bad = deploy.Layout(lo.home, lo.home / "Desktop" / "k.json", lo.python)
    assert deploy.desktop_violations(bad)


def test_secret_check_reports_shape_only_and_never_a_value(tmp_path):
    lo = layout(tmp_path)
    assert deploy.check_secret(lo.secret)["exists"] is False
    lo.secret.parent.mkdir()
    lo.secret.write_text(json.dumps({"environment": "production", "api_key_id": "SECRET-ID", "private_key_pem": "SECRET-PEM"}))
    lo.secret.chmod(0o600)
    r = deploy.check_secret(lo.secret)
    assert r["mode_0600"] and r["keys_present"] and r["environment"] == "production"
    assert "SECRET" not in json.dumps(r)
    lo.secret.chmod(0o644)
    assert not deploy.check_secret(lo.secret)["mode_0600"]


def test_install_runtime_copies_src_and_records_hashes(tmp_path):
    study = Path(__file__).resolve().parents[1]
    lo = layout(tmp_path)
    fake_bin = tmp_path / "momento-tape"
    fake_bin.write_bytes(b"\x7fELFfake")
    info = deploy.install_runtime(study, lo, fake_bin)
    assert (lo.src / "tfx" / "agent.py").exists() and (lo.src / "vendor" / "momento_archive" / "tape.py").exists()
    assert lo.collector_bin.exists() and info["collector_sha256"] == deploy.sha256_file(fake_bin)
    assert stat.S_IMODE(lo.collector_bin.stat().st_mode) == 0o755
    assert "src/tfx/lifecycle.py" in json.loads((lo.runtime / "INSTALL.json").read_text())["src_manifest"]


def test_launchctl_commands_cover_both_jobs(tmp_path):
    cmds = deploy.commands(layout(tmp_path), uid=501)
    assert [c[1] for c in cmds[:4]] == ["bootout", "bootstrap", "enable", "kickstart"] and len(cmds) == 8
    assert any("com.momento.tennis.agent" in " ".join(c) for c in cmds)


# ---------------------------------------------------------------------------------------- backfill


class FakeHist:
    def __call__(self, url, headers, timeout):
        u = urlparse(url)
        if u.path.endswith("/events"):
            ev = {"event_ticker": "KXATPMATCH-26SEP01AAABBB", "title": "A vs B", "product_metadata": {"competition": "ATP Test"},
                  "markets": [{"ticker": "KXATPMATCH-26SEP01AAABBB-AAA", "result": "yes", "open_time": "2026-09-01T00:00:00Z",
                               "settlement_ts": "2026-09-01T06:00:00Z"},
                              {"ticker": "KXATPMATCH-26SEP01AAABBB-BBB", "result": "no", "open_time": "2026-09-01T00:00:00Z",
                               "settlement_ts": "2026-09-01T06:00:00Z"}]}
            return 200, {}, json.dumps({"events": [ev], "cursor": ""}).encode()
        if u.path.endswith("/historical/cutoff"):
            return 200, {}, json.dumps({"market_settled_ts": "2030-01-01T00:00:00Z", "trades_created_ts": "2030-01-01T00:00:00Z"}).encode()
        if "candlesticks" in u.path:
            return 200, {}, json.dumps({"candlesticks": [{"end_period_ts": 1_788_000_060, "price": {"close_dollars": "0.7900"}}]}).encode()
        if u.path.endswith("/trades"):
            return 200, {}, json.dumps({"trades": [{"trade_id": "t1", "created_time": "2026-09-01T01:00:00Z"}], "cursor": ""}).encode()
        return 404, {}, b"{}"


def test_backfill_is_labelled_candle_only_and_separate(tmp_path):
    kp = KalshiPublic(ArchiveConfig(archive_root=tmp_path), transport=FakeHist(), rps=1000.0, sleep=lambda s: None)
    st = backfill.backfill(tmp_path, series=["KXATPMATCH"], max_events=5, client=kp)
    assert st["events"] == 1 and st["tickers"] == 2 and st["candle_rows"] == 2 and st["trade_rows"] == 2
    prov = json.loads((tmp_path / "backfill" / "PROVENANCE.json").read_text())
    assert prov["label"] == "HISTORICAL_BACKFILL" and prov["prospective"] is False and "SOURCE_UNAVAILABLE" in prov["l2"]
    rows = LG.read_rows(tmp_path / "backfill" / "candles" / "KXATPMATCH-26SEP01AAABBB-AAA.parquet")
    assert rows[0]["label"] == "HISTORICAL_BACKFILL"
    assert not (tmp_path / "signal_ledger.parquet").exists()                 # nothing leaks into a prospective ledger
