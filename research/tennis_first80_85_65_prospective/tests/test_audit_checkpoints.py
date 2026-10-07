"""Checkpoint persistence and the stratified, seeded audit sample."""
from __future__ import annotations

import json

import pytest

import tfx  # noqa: F401
from tfx import audit as AU
from tfx import config as C
from tfx import study


def fake_signal(i, outcome="TARGET_ALL", tier="ATP_250", **kw):
    r = {"match_id": f"KXATPMATCH-26OCT06M{i:03d}", "ticker": f"KXATPMATCH-26OCT06M{i:03d}-AAA", "tier": tier, "player_yes": f"P{i}",
         "in_signal_primary": True, "strategy_trade": True, "barrier_outcome": outcome, "candidate_ts": f"2026-10-06T00:{i % 60:02d}:00.000000Z",
         "net_pnl_usd": 10.0, "entry_outcome": "FULL_FILL", "data_quality_flags": "[]", "sample": "PROSPECTIVE"}
    r.update(kw)
    return r


def test_audit_sample_is_deterministic_and_covers_losers_not_just_winners():
    rows = [fake_signal(i) for i in range(30)] + [fake_signal(100 + i, "STOP_ALL") for i in range(10)]
    rows += [fake_signal(200 + i, "NO_TRADE", strategy_trade=False, rip_through_flag=True, missed_win_no_fill=True) for i in range(5)]
    a = AU.sample(rows, "checkpoint_25")
    b = AU.sample(rows, "checkpoint_25")
    assert {k: [r["match_id"] for r in v] for k, v in a.items()} == {k: [r["match_id"] for r in v] for k, v in b.items()}
    assert len(a["normal winners (resting 85 filled)"]) == 3 and len(a["normal losses (65 stop, no target fill)"]) == 3
    assert len(a["rip-through 79 -> 85/90 (no fill)"]) == 3 and len(a["no-fill missed WINNERS"]) == 3
    c = AU.sample(rows, "checkpoint_50")
    assert [r["match_id"] for r in a["normal winners (resting 85 filled)"]] != [r["match_id"] for r in c["normal winners (resting 85 filled)"]]
    text = AU.render(rows, "checkpoint_25")
    assert "replay_tennis_first80 --market" in text and "## Findings" in text


def test_checkpoint_is_written_once_and_detects_later_alteration(tmp_path):
    ex = [fake_signal(i, "TARGET_ALL" if i % 4 else "STOP_ALL") for i in range(30)]
    agg = {"checkpoints": {"25": {"n_filled_trades": 25, "wins": 19, "losses": 6}}}
    (tmp_path / "signal_ledger.parquet").write_bytes(b"")                       # audit.write tolerates an unreadable ledger
    import tfx.ledger as LG
    LG.write_rows(ex, tmp_path / "signal_ledger.parquet")
    out = study.persist_checkpoints(tmp_path, ex, agg)
    assert out["25"]["ok"] and (tmp_path / "checkpoints" / "checkpoint_25.json").exists()
    assert (tmp_path / "audits" / "AUDIT_checkpoint_25.md").exists()
    again = study.persist_checkpoints(tmp_path, ex, agg)
    assert again["25"]["ok"] and "unchanged" in again["25"]["detail"]
    ex2 = [dict(r) for r in ex]
    ex2[3]["barrier_outcome"] = "STOP_ALL"                                         # history rewritten after the checkpoint
    assert not study.persist_checkpoints(tmp_path, ex2, agg)["25"]["ok"]
