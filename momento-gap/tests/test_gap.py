"""momento-gap tests: PIT priors, MACHINE determinism + rules context, and the public/private data split."""
import json, subprocess, tempfile
from pathlib import Path
import numpy as np, pandas as pd, pytest
import build as B
import gap_lib as L

LEAGUES = ["ncaab", "nba"]
PRIVATE_PACKS = {lg: L.ARCHIVE / f"private/pack_private_{lg}.json" for lg in LEAGUES}
PRIVATE_PACK = PRIVATE_PACKS["ncaab"]
HAVE_NBA = (L.ARCHIVE / "nba_states.parquet").exists()


def _games(league="ncaab"):
    return L.load_games(league)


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


@pytest.mark.parametrize("league", LEAGUES)
def test_public_pack_has_no_market_fields(league):
    f = L.HERE / f"export/pack_public_{league}.json"
    if not f.exists():
        pytest.skip("pack not built")
    pack = json.loads(f.read_text())
    assert pack["meta"]["layer"] == "public" and pack["meta"]["league"] == league and len(pack["games"]) > 700
    allowed_game = {"id", "d", "sp", "S", "mg", "hs", "poss", "fga", "fta", "ftm", "tpa", "tpm", "fh", "fa", "ppa", "xpa", "lk", "F", "ot", "m", "pri", "sc"}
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
        assert {"pack_public.json"} == {p.name for p in (out / "data").rglob("*.json")}
        assert "market.js" not in names and "pack_private.json" not in names
        for p in files:
            if p.suffix in {".html", ".js", ".json", ".css"}:
                t = p.read_text().lower()
                for tok in B.FORBIDDEN:
                    assert tok not in t, (p.name, tok)
        assert "PRIVATE BUILD" not in (out / "index.html").read_text()
        # no private value leaks: every ticker / event id of the private pack is absent from the public output
        blob = "".join(p.read_text() for p in files if p.suffix in {".html", ".js", ".json"})
        for pk in PRIVATE_PACKS.values():
            if pk.exists():
                ev = [v["ev"] for v in json.loads(pk.read_text())["market"].values()][:300]
                assert not any(e in blob for e in ev)


@pytest.mark.skipif(not all(p.exists() for p in PRIVATE_PACKS.values()), reason="private packs not built on this machine")
def test_private_build_has_market_layer():
    with tempfile.TemporaryDirectory() as d:
        out = B.build("private", Path(d) / "private")
        assert (out / "market.js").exists() and all((out / "data" / lg / "pack_private.json").exists() for lg in LEAGUES)
        h = (out / "index.html").read_text()
        assert "PRIVATE BUILD" in h and "market.js" in h and "GAP_LAYER='private'" in h
        m = json.loads((out / "data/ncaab/pack_private.json").read_text())
        assert m["meta"]["layer"] == "private" and "market" in m and len(m["market"]) > 800
        n = json.loads((out / "data/nba/pack_private.json").read_text())
        assert n["meta"]["league"] == "nba" and len(n["market"]) > 20


def test_repo_tracks_no_private_or_built_files():
    out = subprocess.run(["git", "ls-files", str(L.HERE)], capture_output=True, text=True, cwd=L.REPO).stdout
    assert "pack_private" not in out and "nba_candles" not in out and "nba_events" not in out and "/dist/" not in out and "private/" not in out
    ign = (L.HERE / ".gitignore").read_text()
    assert "dist/" in ign and "private/" in ign


def test_build_refuses_without_private_pack(monkeypatch, tmp_path):
    monkeypatch.setattr(L, "ARCHIVE", tmp_path)
    with pytest.raises(SystemExit):
        B.build("private", tmp_path / "x")


# ------------------------------------------------------------------ NBA
@pytest.mark.skipif(not HAVE_NBA, reason="NBA states not built on this machine")
def test_nba_states_are_consistent():
    D = _games("nba")
    assert len(D) > 1000 and set(D.split) == {"DEV", "EVAL"}
    assert ((D.q1h + D.q2h + D.q1a + D.q2a) == D.H1).all() and (D.h1_home + D.h1_away == D.H1).all()
    assert (D.final_total >= D.H1).all() and D.poss.between(60, 140).all()
    assert D[D.split == "DEV"].date.max() < D[D.split == "EVAL"].date.min()          # chronological split


def test_nba_rules_config():
    R = L.nba_rules()
    assert R.n_regulation_periods == 4 and R.period_length_s(1) == 720.0 and R.max_possession_s() == 29.0
    assert [R.trip_kind(n) for n in (0, 4, 5, 9)] == ["shooting", "shooting", "two", "two"]       # penalty from the 5th team foul, no one-and-one
    assert R.team_fouls_reset(3) is True


@pytest.mark.skipif(not HAVE_NBA, reason="NBA states not built on this machine")
def test_nba_halftime_run_deterministic_and_starts_in_q3():
    G = _games("nba"); r = G[G.split == "EVAL"].iloc[40]; pr = L.league_prior(G, r.date, "nba"); cfg = dict(ratio=1.0, w=0.6, K=400.0, sigma=0.0)
    a = L.run_halftime(r, pr, cfg, 1000, league="nba"); b = L.run_halftime(r, pr, cfg, 1000, league="nba")
    pa, pb = L.pmf_2h(a[0], *a[4], 40, 260), L.pmf_2h(b[0], *b[4], 40, 260)
    assert np.array_equal(pa, pb) and abs(pa.sum() - 1) < 1e-9
    assert a[4] == (int(r.h1_home), int(r.h1_away))
    tot = a[0].home_final + a[0].away_final
    assert tot.min() >= r.H1 and 180 < tot.mean() < 280


def test_nba_prior_is_point_in_time():
    if not HAVE_NBA:
        pytest.skip("no NBA states")
    G = _games("nba"); d = sorted(G.date.unique())[120]
    pr = L.league_prior(G, d, "nba")
    G2 = G.copy(); G2.loc[G2.date >= d, ["tpm", "ftm"]] *= 3
    assert L.league_prior(G2, d, "nba")["p3"] == pr["p3"]


# ------------------------------------------------------------------ order-book granularity and the public score / model path
@pytest.mark.skipif(not all(p.exists() for p in PRIVATE_PACKS.values()), reason="private packs not built on this machine")
@pytest.mark.parametrize("league,n", [("ncaab", 41), ("nba", 49)])
def test_private_pack_has_orderbook_timeline(league, n):
    m = json.loads(PRIVATE_PACKS[league].read_text())["market"]
    tl = [v["tl"] for v in m.values() if v.get("tl")]
    assert len(tl) > (700 if league == "ncaab" else 100)
    t = tl[0]
    assert len(t["I"]) == n and len(t["nb"][0]) == n and len(t["nb"]) == len(t["K"]) == len(t["na"]) >= 5
    for v in list(m.values())[:100]:                                           # the half ladder is two-sided, NO ask above NO bid
        for K, nb, na, *_ in v["lad"]:
            assert 0 <= nb < na <= 100


@pytest.mark.parametrize("league", LEAGUES)
def test_public_pack_has_scores_and_full_model_path(league):
    f = L.HERE / f"export/pack_public_{league}.json"
    if not f.exists():
        pytest.skip("pack not built")
    pack = json.loads(f.read_text()); tm, hm = pack["meta"]["total_min"], pack["meta"]["half_min"]
    g = pack["games"][len(pack["games"]) // 2]
    assert len(g["sc"]) == tm + 1 and g["sc"][-1] == g["F"] - (0 if not g["ot"] else 0) or g["ot"]
    assert len(g["m"]["cg"]) >= (tm - hm) - 3                                    # MACHINE E[final | score] at (almost) every minute of the 2nd half


# ------------------------------------------------------------------ deployable site (hz-1 origin) and the strykemachine.com proxy
def test_full_build_has_orderbook_layer_without_private_banner():
    if not all(p.exists() for p in PRIVATE_PACKS.values()):
        pytest.skip("private packs not built on this machine")
    with tempfile.TemporaryDirectory() as d:
        out = B.build("full", Path(d) / "full")
        h = (out / "index.html").read_text()
        assert "GAP_LAYER='private'" in h and "GAP_FULL=true" in h and "market.js" in h and "PRIVATE BUILD" not in h
        assert all((out / "data" / lg / "pack_private.json").exists() for lg in LEAGUES)


def test_hz1_kit_and_vercel_proxy_are_consistent():
    conf = (L.HERE / "deploy/hz1/momento-pace-spread.conf").read_text()
    assert "listen 8082" in conf and "root /var/www/pace-spread" in conf and "limit_except GET HEAD OPTIONS" in conf
    assert "proxy_pass" not in conf and "fastcgi" not in conf                    # static files only
    sh = (L.HERE / "deploy/hz1/deploy.sh").read_text()
    assert "nginx -t" in sh and "systemctl reload nginx" in sh and "restart" not in sh.replace("never a restart", "")
    v = json.loads((L.REPO / "momento-nba/deploy/vercel/vercel.json").read_text())
    assert any(r["source"] == "/pace-spread/:path*" and r["destination"].endswith(":8082/:path*") for r in v["rewrites"])
    assert any(r["source"] == "/pace-spread" and r["destination"] == "/pace-spread/" for r in v["redirects"])
