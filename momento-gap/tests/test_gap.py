"""momento-gap tests: PIT priors, MACHINE determinism + rules context, and the public/private data split."""
import json, subprocess, tempfile
from pathlib import Path
import numpy as np, pandas as pd, pytest
import build as B
import gap_lib as L

PRIVATE_PACK = L.ARCHIVE / "private/pack_private.json"


def _games():
    return L.load_games()


# ------------------------------------------------------------------ point-in-time
def test_prior_uses_strictly_earlier_dates():
    G = _games()
    d = sorted(G.date.unique())[15]
    pr = L.league_prior(G, d)
    P = G[(G.date < d) & G.poss.notna() & (G.fga > 0)]
    assert pr["n_prior"] == len(P) and pr["source"].startswith("prior-date")
    # changing a same-day or later game must not move the prior
    G2 = G.copy(); G2.loc[G2.date >= d, ["tpm", "ftm", "poss"]] *= 3
    assert L.league_prior(G2, d)["p3"] == pr["p3"] and L.league_prior(G2, d)["poss"] == pr["poss"]


def test_first_days_fall_back_to_provisional():
    G = _games()
    pr = L.league_prior(G, sorted(G.date.unique())[0])
    assert pr["source"] == "PROVISIONAL" and pr["n_prior"] == 0


# ------------------------------------------------------------------ MACHINE from a halftime state
def _one():
    G = _games(); r = G[G.poss.notna() & G.fga.notna()].iloc[400]
    return G, r, L.league_prior(G, r.date)


def test_machine_halftime_deterministic_and_normalised():
    G, r, pr = _one(); cfg = dict(ratio=1.05, w=0.6, K=400.0, sigma=0.0)
    a = L.run_halftime(r, pr, cfg, 1000); b = L.run_halftime(r, pr, cfg, 1000)
    pa, pb = L.pmf_2h(a[0], *a[4], 20, 200), L.pmf_2h(b[0], *b[4], 20, 200)
    assert np.array_equal(pa, pb) and abs(pa.sum() - 1) < 1e-9
    assert a[4][0] + a[4][1] == int(round(r.H1))                          # the start state carries the observed halftime score
    tot = a[0].home_final + a[0].away_final
    assert tot.min() >= r.H1 and 100 < tot.mean() < 200


def test_rules_engine_is_canonical_and_bonus_thresholds():
    R = L.machine()["rules"]
    assert type(R).__name__ == "CanonicalRulesAdapter" and R.n_regulation_periods == 2 and R.period_length_s(1) == 1200.0
    assert [R.trip_kind(n) for n in (0, 6, 7, 9, 10)] == ["shooting", "shooting", "one_and_one", "one_and_one", "two"]
    assert R.team_fouls_reset(2) is True                                    # fouls reset at the half: 1H fouls never carry into the 2H bonus


def test_machine_never_sees_market_columns():
    import inspect
    src = inspect.getsource(L.game_inputs) + inspect.getsource(L.pace_target) + inspect.getsource(L.run_halftime) + inspect.getsource(L.league_prior)
    for c in L.MARKET_COLS + ["median0", "no_bid", "no_ask"]:
        assert f"r.{c}" not in src and f'"{c}"' not in src, c


# ------------------------------------------------------------------ public / private split
def _walk(o, path=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield path + "/" + str(k), k
            yield from _walk(v, path + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o[:3]):
            yield from _walk(v, path)


def test_public_pack_has_no_market_fields():
    pack = json.loads((L.HERE / "export/pack_public.json").read_text())
    assert pack["meta"]["layer"] == "public" and len(pack["games"]) > 700
    allowed_game = {"id", "d", "sp", "S", "mg", "hs", "poss", "fga", "fta", "ftm", "tpa", "tpm", "fh", "fa", "ppa", "xpa", "lk", "F", "ot", "m", "pri"}
    for g in pack["games"][:50]:
        assert set(g) <= allowed_game, set(g) - allowed_game
    text = json.dumps(pack).lower()
    for tok in B.FORBIDDEN:
        assert tok not in text, tok
    for p, k in _walk(pack):
        assert str(k).lower() not in {"i", "gap_mkt", "lad", "ev", "band", "spr", "pre"}, p


def test_public_build_output_greps_clean():
    with tempfile.TemporaryDirectory() as d:
        out = B.build("public", Path(d) / "public")
        files = [p for p in out.rglob("*") if p.is_file()]
        names = {p.name for p in files}
        assert "market.js" not in names and "pack_private.json" not in names
        for p in files:
            if p.suffix in {".html", ".js", ".json", ".css"}:
                t = p.read_text().lower()
                for tok in B.FORBIDDEN:
                    assert tok not in t, (p.name, tok)
        assert "PRIVATE BUILD" not in (out / "index.html").read_text()
        # no private value leaks: every ticker / event id of the private pack is absent from the public output
        if PRIVATE_PACK.exists():
            ev = [v["ev"] for v in json.loads(PRIVATE_PACK.read_text())["market"].values()][:300]
            blob = "".join(p.read_text() for p in files if p.suffix in {".html", ".js", ".json"})
            assert not any(e in blob for e in ev)


@pytest.mark.skipif(not PRIVATE_PACK.exists(), reason="private pack not built on this machine")
def test_private_build_has_market_layer():
    with tempfile.TemporaryDirectory() as d:
        out = B.build("private", Path(d) / "private")
        assert (out / "market.js").exists() and (out / "data/pack_private.json").exists()
        h = (out / "index.html").read_text()
        assert "PRIVATE BUILD" in h and "market.js" in h and "GAP_LAYER='private'" in h
        m = json.loads((out / "data/pack_private.json").read_text())
        assert m["meta"]["layer"] == "private" and "market" in m and len(m["market"]) > 800


def test_repo_tracks_no_private_or_built_files():
    out = subprocess.run(["git", "ls-files", str(L.HERE)], capture_output=True, text=True, cwd=L.REPO).stdout
    assert "pack_private" not in out and "/dist/" not in out and "private/" not in out
    ign = (L.HERE / ".gitignore").read_text()
    assert "dist/" in ign and "private/" in ign


def test_build_refuses_without_private_pack(monkeypatch, tmp_path):
    monkeypatch.setattr(L, "ARCHIVE", tmp_path)
    with pytest.raises(SystemExit):
        B.build("private", tmp_path / "x")
