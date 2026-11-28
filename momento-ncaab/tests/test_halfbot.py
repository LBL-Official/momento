import asyncio, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import halfbot as H, halfbot_rules as R, orders

def rung(k, yb, ya, tick=0.01, t="KXNCAAMBTOTAL-26NOV28AAABBB-%d"): return {"ticker": t % int(k + .5), "strike": k, "yes_bid": yb, "yes_ask": ya, "tick": tick}
LADDER = [rung(125.5, .70, .72), rung(129.5, .60, .62), rung(133.5, .52, .54), rung(135.5, .47, .49), rung(139.5, .35, .37), rung(143.5, .25, .27)]     # 50% near 134.5

def test_implied_gap_and_entry_choice_match_the_kansas_numbers():
    I = R.implied_total(LADDER); assert 133.5 < I < 135.5
    g = R.pace_gap(I, 52, 20.0); assert 0.5 < g < 0.7                                  # S=52 at the half, line about 134.5: about +59%
    ch = R.choose_entry(LADDER); assert ch["strike"] in (133.5, 135.5) and 40 <= ch["bid_c"] <= 60
    assert R.implied_total(LADDER[:2]) is None and R.pace_gap(None, 52, 20) is None and R.pace_gap(130, 0, 20) is None
    assert R.target_price_c(52) == 72 and R.target_price_c(80) is None
    assert R.choose_entry([rung(133.5, .30, .60)]) is None                              # spread too wide

def test_game_minute_and_pnl():
    assert R.game_minute(1, 0) == 20 and abs(R.game_minute(2, 480) - 32) < 1e-9 and R.game_minute(0, 0) is None
    assert abs(R.pnl_usd(.52, 100, .72, "tp", 1.0) - 19.0) < 1e-9 and abs(R.pnl_usd(.52, 100, None, "settle_lose", 1.0) + 53.0) < 1e-9

class FakeFeed:
    def __init__(self): self.events = {}; self.games = {}; self.k_ts = time.time(); self.e_ts = time.time(); self.bk = {"best_no_bid_c": 52, "best_no_ask_c": 54}; self.demo = "active"
    async def book(self, t): return {"ts": time.time(), **self.bk}
    async def demo_status(self, t): return self.demo
    async def poll_kalshi(self): self.k_ts = time.time()

class FakeEx:
    def __init__(self): self.sent = []; self.st = {}; self.cancelled = []; self.avail = True; self.n = 0
    def available(self): return self.avail
    def send(self, kind, ticker, price_c, qty, expiry_s=None):
        self.n += 1; oid = f"o{self.n}"; self.sent.append((kind, ticker, price_c, qty)); self.st[oid] = {"status": "resting", "filled": 0.0, "remaining": float(qty)}
        if kind == "ioc_sell_no": self.st[oid] = {"status": "executed", "filled": float(qty), "remaining": 0.0}
        return {"ok": True, "order_id": oid, "filled": self.st[oid]["filled"]}
    def status(self, oid): return self.st.get(oid)
    def cancel(self, t, oid): self.cancelled.append(oid); self.st[oid]["remaining"] = 0.0; return {"ok": True}

def mk(monkeypatch, tmp_path):
    monkeypatch.setattr(H, "DIR", tmp_path); monkeypatch.setattr(H, "STATE_F", tmp_path / "state.json"); monkeypatch.setattr(H, "PAUSE_F", tmp_path / "PAUSE")
    monkeypatch.setattr(orders, "DISARM_FILE", tmp_path / "NO_DISARM")
    monkeypatch.setattr(orders, "arming", lambda now=None: {"mode": "DEMO", "armed": True, "caps": {"max_contracts": 100, "max_notional_usd": 70.0}, "reasons": []})
    f = FakeFeed(); f.events = {"KXNCAAMBTOTAL-26NOV28AAABBB": {"event": "KXNCAAMBTOTAL-26NOV28AAABBB", "rungs": LADDER, "start": "2026-11-28T20:00:00Z", "teams": ("Alpha", "Beta")}}
    f.games = {"g1": {"id": "g1", "start": "2026-11-28T20:00:00Z", "home": {"name": "Beta", "display": "Beta", "abbr": "BET", "score": 26}, "away": {"name": "Alpha", "display": "Alpha", "abbr": "ALP", "score": 26}, "status": "STATUS_HALFTIME", "state": "in", "period": 1, "clock_s": 0.0}}
    return f, FakeEx()

def run(coro): return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)

def test_full_cycle_entry_fill_take_profit(monkeypatch, tmp_path):
    f, ex = mk(monkeypatch, tmp_path); t = [1000.0]; b = H.Bot(f, ex, now=lambda: t[0])
    run(b.tick()); assert not ex.sent                                              # first halftime receipt: dwell not met
    t[0] += 130; run(b.tick())
    kind, tk, px, q = ex.sent[0]; assert kind == "maker_buy_no" and q == 100 and 40 <= px <= 60 and b.S["KXNCAAMBTOTAL-26NOV28AAABBB"]["stage"] == "ENTRY"
    ex.st["o1"].update(filled=100.0, remaining=0.0); t[0] += 5; run(b.tick())
    kind, tk2, px2, q2 = ex.sent[1]; assert kind == "maker_sell_no" and px2 == px + 20 and q2 == 100 and b.S[tk.rsplit("-", 1)[0]]["stage"] == "HOLD"
    ex.st["o2"].update(filled=100.0, remaining=0.0); t[0] += 5; run(b.tick()); assert b.S[tk.rsplit("-", 1)[0]]["result"] == "tp"

def test_time_stop_pulls_offer_and_sells_once_at_the_bid(monkeypatch, tmp_path):
    f, ex = mk(monkeypatch, tmp_path); t = [1000.0]; b = H.Bot(f, ex, now=lambda: t[0]); ev = "KXNCAAMBTOTAL-26NOV28AAABBB"
    run(b.tick()); t[0] += 130; run(b.tick()); ex.st["o1"].update(filled=100.0, remaining=0.0); t[0] += 5; run(b.tick())
    f.games["g1"].update(status="STATUS_IN_PROGRESS", period=2, clock_s=7 * 60.0)    # game minute 33
    t[0] += 5; run(b.tick()); t[0] += 5; run(b.tick())
    kinds = [k for k, *_ in ex.sent]; assert kinds.count("ioc_sell_no") == 1 and "o2" in ex.cancelled and b.S[ev]["stage"] == "DONE"

def test_ineligible_gap_no_fill_shadow_pause_and_caps(monkeypatch, tmp_path):
    f, ex = mk(monkeypatch, tmp_path); t = [1000.0]
    f.games["g1"]["home"]["score"] = f.games["g1"]["away"]["score"] = 33              # S=66: gap about +2%
    b = H.Bot(f, ex, now=lambda: t[0]); run(b.tick()); t[0] += 130; run(b.tick()); assert not ex.sent and b.S["KXNCAAMBTOTAL-26NOV28AAABBB"]["result"] == "ineligible"
    f, ex = mk(monkeypatch, tmp_path); ex.avail = False; b = H.Bot(f, ex, now=lambda: t[0]); run(b.tick()); t[0] += 130; run(b.tick())
    assert not ex.sent and b.S["KXNCAAMBTOTAL-26NOV28AAABBB"]["result"] == "shadow_intent"               # SHADOW: decision logged, nothing sent
    f, ex = mk(monkeypatch, tmp_path); (tmp_path / "PAUSE").write_text("x"); b = H.Bot(f, ex, now=lambda: t[0]); run(b.tick()); t[0] += 130; run(b.tick())
    assert not ex.sent and b.S["KXNCAAMBTOTAL-26NOV28AAABBB"]["result"] == "capped"
    (tmp_path / "PAUSE").unlink(); f, ex = mk(monkeypatch, tmp_path); b = H.Bot(f, ex, now=lambda: t[0]); run(b.tick()); t[0] += 130; run(b.tick())
    t[0] += 400; ex.st["o1"]["remaining"] = 50.0; ex.st["o1"]["filled"] = 0.0; run(b.tick())             # TTL passed with no fill: cancelled, done
    assert "o1" in ex.cancelled and b.S["KXNCAAMBTOTAL-26NOV28AAABBB"]["result"] == "no_fill"

def test_halfbot_refuses_to_run_demo_mode_without_the_demo_target(monkeypatch):
    monkeypatch.delenv("MOMENTO_NCAAB_ORDERS", raising=False); monkeypatch.delenv("MOMENTO_NCAAB_TARGET", raising=False)
    try: run(H.run("demo")); raise AssertionError("should have exited")
    except SystemExit as e: assert "refusing" in str(e)
    assert H.NS == "hg1-"

def test_demo_market_not_open_logs_an_intent_and_sends_nothing(monkeypatch, tmp_path):
    f, ex = mk(monkeypatch, tmp_path); f.demo = "initialized"; t = [1000.0]; b = H.Bot(f, ex, now=lambda: t[0]); run(b.tick()); t[0] += 130; run(b.tick())
    assert not ex.sent and b.S["KXNCAAMBTOTAL-26NOV28AAABBB"]["result"] == "demo_market_unavailable"
