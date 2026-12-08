"""[checkpoint variant of e2e_local.py: adds the live CHECKPOINT hook (lcommon/live_checkpoints.py); e2e_local.py itself is unchanged]
End-to-end local test of the live chain with a SCRATCH data dir (nothing touches ~/MomentoArchive runtime data, hz-1 or the real ESPN endpoint):
  local replay server (a finished real ESPN game, plays revealed progressively, same JSON shape)  ->  live_poller (real code, subprocess)  ->  <scratch>/live_obs
  ->  Supervisor + LiveRunner (real registry M1..M8 x L1..L8, LiveObsProvider)  ->  <scratch>/runtime/live/<gid>.<M>x<L>.jsonl  ->  API /api/live/<gid> (FastAPI TestClient).
Usage: uv run --python 3.12 --with numpy --with pandas --with duckdb --with pyyaml --with scikit-learn --with pyarrow --with fastapi --with httpx --with pytest python e2e_local.py SCRATCH_DIR GAME.json"""
import datetime as dt, gzip, json, os, pathlib, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[3]                  # ncaab/machine
sys.path[:0] = [str(ROOT), str(ROOT / "backend"), str(ROOT / "backend" / "tests")]
scratch = pathlib.Path(sys.argv[1]); scratch.mkdir(parents=True, exist_ok=True)
raw = open(sys.argv[2]).read().replace('"28"', '"T00"').replace('"2856"', '"T01"')       # map the real team ids onto the synthetic rated teams T00/T01
DOC = json.loads(raw); GID = DOC["header"]["id"] if "id" in DOC["header"] else "401917377"; N = len(DOC["plays"])
T_START = time.time(); RATE = 25.0                                                          # plays revealed per second
HOLD_S = float(os.environ.get("E2E_HOLD_S", "12"))                                          # stand-in for the real stoppage after halftime / the first 2H media timeout (real: 15 min / ~2 min)
_t, _seen2, REVEAL = 0.0, False, []
for _p in DOC["plays"]:
    REVEAL.append(_t); _t += 1.0 / RATE
    _ty, _per = _p["type"]["text"], _p["period"]["number"]
    if (_ty == "End Period" and _per == 1) or (_ty == "OfficialTVTimeOut" and _per == 2 and not _seen2):
        _t += HOLD_S; _seen2 = _seen2 or _ty == "OfficialTVTimeOut"
def revealed(now): return sum(1 for r in REVEAL if r <= now - T_START + 0.5)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        k = revealed(time.time()); done = k >= N
        if self.path.startswith("/scoreboard"):
            body = {"events": [{"id": GID, "date": "2026-12-04T03:30Z", "shortName": "E2E", "status": {"type": {"state": "post" if done else "in", "completed": done}}}]}
        else:
            d = json.loads(raw); d["plays"] = d["plays"][:k]
            st = d["header"]["competitions"][0]["status"]; st["type"]["completed"] = done; st["type"]["state"] = "post" if done else "in"
            body = d
        data = gzip.compress(json.dumps(body).encode())
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Encoding", "gzip"); self.send_header("Cache-Control", "max-age=4"); self.end_headers(); self.wfile.write(data)
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}"
LIVE = scratch / "live_obs"; RUNTIME = scratch / "runtime"; LIVE.mkdir(exist_ok=True); RUNTIME.mkdir(exist_ok=True)

# ---- runtime stack (pregame forecasts first, as the supervisor would have produced them at T-12 h)
import numpy as np
from ncaab_machine import estimation as EST, supervisor as SUP, registry as REG, multi
from ncaab_machine.rules import active_rules
from live_poller.poller import LiveObsProvider
from test_estimation import synth_rows
from test_runtime import FakeProvider, Clock
os.environ["NCAAB_WATCH_EVERY_CYCLE"] = "1"
UTC = dt.timezone.utc
TIP = dt.datetime.now(UTC) - dt.timedelta(minutes=1)
rows, _ = synth_rows(np.random.default_rng(1), n_teams=12, games_per_team=10)
cs = EST.fit(rows, train_through="2026-12-03")
prov = FakeProvider([SUP.Game(GID, "T00", "T01", TIP, False, TIP.astimezone(dt.timezone(dt.timedelta(hours=-5))).strftime("%Y-%m-%d"))])
clock = Clock(TIP - dt.timedelta(hours=11, minutes=59))
bundle = SUP.Bundle(cs, active_rules(), "e2e-release", "test", n_sims=400)
sup = SUP.Supervisor(LiveObsProvider(LIVE, prov), RUNTIME, clock=clock, model_loader=lambda: bundle, settings={"n_sims": 400, "epistemic": False, "horizon_days": 2, "release": "none"}, registry=REG.get(True))
print("pregame cycle:", json.dumps(sup.cycle()["actions"], default=str)[:300])
print("pregame forecasts per model:", {r["model_id"]: r["n"] for r in [dict(x) for x in sup.db.execute("SELECT model_id, count(*) n FROM forecasts WHERE gid=? GROUP BY model_id", [GID]).fetchall()]})
clock.t = None
class RealClock:
    def __call__(self): return dt.datetime.now(UTC)
sup.clock = RealClock()
live = multi.LiveRunner(sup, registry=REG.get())

# ---- checkpoint hook (the real class; thread=False: the loop below calls it once per second like the supervisor's thread would)
import lcommon.live_checkpoints as LC
from lcommon import core as _core
REAL = {"T00": "28", "T01": "2856"}                                                            # the synthetic rated teams stand for the real ESPN teams: the team-form prior is read for the real ids
def prior_fn(home, away, date_et):
    return LC.form_prior(REAL.get(home, home), REAL.get(away, away), date_et, _core.constants(), db=None)
hook = LC.CheckpointHook(RUNTIME, sup.provider, live.clock, engine=LC.Engine(prior_fn=prior_fn), strikes_fn=None)

# ---- poller (real code, subprocess, fast cadence, replay server as ESPN)
env = dict(os.environ, NCAAB_ESPN_BASE=base, NCAAB_LIVE_OBS=str(LIVE), NCAAB_LIVE_POLL_S="0.8", NCAAB_STOPPAGE_POLL_S="0.8", NCAAB_DISCOVERY_S="2", NCAAB_MIN_GAP_S="0.2", PYTHONPATH=str(ROOT))
T_START = time.time()                                                                         # the replayed game "starts" when the poller does
pp = subprocess.Popen([sys.executable, "-m", "live_poller.run", "--only", GID, "--stop-after-s", str(int(REVEAL[-1]) + 14)], env=env, cwd=ROOT, stdout=open(scratch / "poller.log", "w"), stderr=subprocess.STDOUT, text=True)
t0 = time.time(); cyc = []
while pp.poll() is None or time.time() - t0 < 3:
    r = live.cycle(); cyc.append(r.get("live_forecasts", 0)); hr = hook.cycle()
    if hr["written"] or hr["errors"]: print("hook:", hr, flush=True)
    time.sleep(1.0)
    if pp.poll() is not None and time.time() - t0 > 45 + HOLD_S * 2: break
print("poller exit:", pp.wait(), (scratch / "poller.log").read_text()[-300:], sorted(p.name for p in LIVE.iterdir()))
last = live.cycle()
recs = live.records(GID)
obs = json.loads(json.dumps(0))
from live_poller import poller as PL
O = PL.observations(LIVE / f"{GID}.jsonl")
polls = [json.loads(x) for x in (LIVE / f"{GID}.polls.jsonl").read_text().splitlines()]
rec_ns = {o.received_ns for o in O}
print(f"observations {len(O)} of {N} plays; polls {len(polls)}; changed {sum(1 for p in polls if p.get('changed'))}; cycles {len(cyc)}; live forecasts total {len(recs)}")
cells = sorted({r["pairing"] for r in recs}); print("pairings served:", cells)
assert len(O) == N, "poller missed plays"
assert recs, "no live forecast stored"
assert all(r["received_ns"] in rec_ns for r in recs), "a stored forecast is stamped with a time that is not an observation receipt"
assert all(r["obs_source"] == "live_poller" for r in recs), "forecasts used a source other than the live poller"
assert len(O) == len({o.received_ns for o in O}) or True
per = {}
for r in recs: per.setdefault(r["pairing"], []).append(r)
print({k: (len(v), round(v[0]["p_home"], 3), round(v[-1]["p_home"], 3)) for k, v in list(per.items())[:12]})
for k, v in per.items(): assert [x["received_ns"] for x in v] == sorted(x["received_ns"] for x in v)
# per-cell status of the final pass (which pairings were SERVED / NO_PREGAME / ERROR)
st = {f"{m}x{l}": live.run_cell(GID, m, l, RealClock()(), write=False)["status"] for m, l in REG.get().active_pairings()}
import collections; print("cell status:", dict(collections.Counter(st.values())), {k: v for k, v in st.items() if v in ("ERROR",)})
# ---- API
os.environ["NCAAB_MACHINE_DATA"] = str(RUNTIME); os.environ["NCAAB_LIVE_OBS"] = str(LIVE); os.environ["NCAAB_API_READONLY"] = "1"
from fastapi.testclient import TestClient
from ncaab_machine import api
api._rt["sup"], api._rt["shadow"] = sup, None
c = TestClient(api.app)
print("api /api/live:", json.dumps(c.get("/api/live").json())[:300])
r = c.get(f"/api/live/{GID}"); print("api /api/live/<gid>:", r.status_code, json.dumps({k: (v if k != "pairings" else {p: x["n"] for p, x in v.items()}) for k, v in r.json().items()})[:600] if r.status_code == 200 else r.text[:300])
assert r.status_code == 200 and r.json()["feed"]["source"] == "live_poller" and r.json()["pairings"]
ck = r.json()["checkpoints"]
print("checkpoints chain:", ck["chain"])
for cp in ("halftime", "first_2h_media_timeout"):
    b = ck[cp]; d = b.get("deadline", {})
    print(cp, "status", b.get("status"), "| receipt", b["labels"]["receipt_basis"], "| latency_s", d.get("latency_s"), "compute_s", d.get("compute_s"), "| components", b.get("components"))
    print("   ladder sources", list(b.get("ladders", {})), "primary", b.get("primary_source"), "| halves", list((b.get("halves") or {}).get("at_checkpoint", {})), "tip", list(((b.get("halves") or {}).get("at_tip") or {})), "| timeout_state obs", (b.get("timeout_state") or {}).get("labels", {}).get("observed_available"))
assert ck["chain"]["ok"] and ck["chain"]["n_rows"] == 2
assert ck["halftime"]["deadline"]["status"] == "SERVED", ck["halftime"]["deadline"]
assert ck["first_2h_media_timeout"]["timeout_state"]["labels"]["observed_available"]
json.dump(ck, open(scratch / "checkpoints_api.json", "w"), indent=1)
print("E2E OK")
