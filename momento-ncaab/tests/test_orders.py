"""Order-ticket tests. No network, no real files: arming/disarm files and the Kalshi client are replaced."""
import datetime as dt, json, os, sys, time
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orders

NOW = 1_800_000_000.0
def arm(mode="DRY", armed=True, mc=5, notional=5.0):
    return {"mode": mode, "armed": armed, "caps": {"max_contracts": mc, "max_notional_usd": notional}, "reasons": [] if armed else ["not armed"]}
def ctx(**kw):
    c = {"now": NOW, "arming": arm("LIVE"), "qty": 2, "price_c": 52, "identity_ok": True, "identity_reason": None, "tick": 0.01, "best_no_ask_c": 54,
         "ladder_age_s": 1.0, "book_age_s": 0.4, "espn_poll_age_s": 2.0, "state": "in", "score_age_s": 6.0, "timeout": False}
    c.update(kw); return c

# ---------------- price mapping and body shape (the highest-risk line)
def test_no_bid_52_is_yes_ask_48_post_only_gtc_with_expiry():
    b = orders.order_body("KXNCAAMBTOTAL-26NOV26MDSDSU-148", 52, 3, NOW + 120)
    assert b["side"] == "ask" and b["price"] == "0.4800" and b["count"] == "3.00"
    assert b["post_only"] is True and b["time_in_force"] == "good_till_canceled" and b["reduce_only"] is False and b["expiration_time"] == int(NOW + 120)
    assert b["client_order_id"].startswith("man-") and b["self_trade_prevention_type"] == "taker_at_cross"

def test_body_matches_what_kalshi_common_send_limit_builds(monkeypatch, tmp_path):
    import kalshi_common as kc
    sent = {}
    class K:
        def call(self, method, path, body=None, signed=True): sent.update(method=method, path=path, body=body); return 201, {"order": {"order_id": "abc"}}
    class U:
        def placed(self, *a, **k): pass
    monkeypatch.setattr(kc, "DRY", False); monkeypatch.setattr(kc, "expect", lambda *a, **k: None); monkeypatch.setattr(kc, "note_placed", lambda *a, **k: None)
    monkeypatch.setattr(kc, "UNDO", U()); monkeypatch.setattr(kc, "status", lambda *a, **k: None)
    oid = kc.send_limit(K(), "KXNCAAMBTOTAL-26NOV26MDSDSU-148", "ask", 48, 3, False, "x", tif="good_till_canceled", post_only=True, expires=NOW + 120)
    assert oid == "abc" and sent["path"].endswith("/portfolio/events/orders")
    mine = orders.order_body("KXNCAAMBTOTAL-26NOV26MDSDSU-148", 52, 3, NOW + 120)
    for k in mine:
        if k != "client_order_id": assert sent["body"][k] == mine[k], k

def test_manual_ticket_path_has_no_taker_and_bot_kinds_are_demo_only():
    import inspect
    src = inspect.getsource(orders.send_maker_no_bid) + inspect.getsource(orders.order_body)
    assert "immediate_or_cancel" not in src and '"reduce_only": True' not in src          # the manual ticket (stage/confirm) can only rest a post-only bid
    for kind in ("maker_sell_no", "ioc_buy_no", "ioc_sell_no"):                            # the bot's extra kinds refuse the production target
        assert orders.send_order(kind, "KXNCAAMBTOTAL-X-1", 50, 1, {"mode": "LIVE"})["ok"] is False

# ---------------- gates
def test_clean_context_passes(): assert orders.gates(ctx()) == []
def test_quantity_and_notional_caps():
    assert any("cap of 5 contracts" in r for r in orders.gates(ctx(qty=6)))
    assert not any("notional" in r for r in orders.gates(ctx(qty=5, price_c=98, best_no_ask_c=99)))    # $4.90 <= $5 cap: passes
def test_notional_cap_blocks():
    a = arm("LIVE", mc=100, notional=5.0); assert any("notional" in r for r in orders.gates(ctx(arming=a, qty=20, price_c=50)))
def test_bad_numbers():
    assert orders.gates(ctx(qty=0)) and orders.gates(ctx(qty=1.5)) and orders.gates(ctx(price_c=0)) and orders.gates(ctx(price_c=100)) and orders.gates(ctx(price_c=52.5))
def test_crossing_bid_refused_and_one_below_ask_allowed():
    assert any("cross" in r for r in orders.gates(ctx(price_c=54, best_no_ask_c=54)))
    assert any("cross" in r for r in orders.gates(ctx(price_c=60, best_no_ask_c=54)))
    assert orders.gates(ctx(price_c=53, best_no_ask_c=54)) == []
    assert any("no NO ask" in r for r in orders.gates(ctx(best_no_ask_c=None)))
def test_identity_mismatch_blocks(): assert any("identity" in r for r in orders.gates(ctx(identity_ok=False, identity_reason="strike mismatch")))
def test_tick_must_be_one_cent(): assert any("tick" in r for r in orders.gates(ctx(tick=0.02))) and any("tick" in r for r in orders.gates(ctx(tick=None)))
def test_stale_feeds_block():
    assert any("ladder" in r for r in orders.gates(ctx(ladder_age_s=6)))
    assert any("order book" in r for r in orders.gates(ctx(book_age_s=3.5)))
    assert any("ESPN" in r for r in orders.gates(ctx(espn_poll_age_s=11)))
    assert any("score/clock" in r for r in orders.gates(ctx(score_age_s=40)))
    assert orders.gates(ctx(score_age_s=40, timeout=True)) == []                       # a flagged timeout may legitimately be old
    assert any("unknown" in r for r in orders.gates(ctx(score_age_s=None)))
def test_final_game_and_pregame():
    assert any("final" in r for r in orders.gates(ctx(state="post")))
    assert orders.gates(ctx(state="pre", score_age_s=None)) == []
def test_disarmed_and_off_refuse_everything():
    assert any("DISARM" in r for r in orders.gates(ctx(arming={**arm("DISARMED"), "reasons": ["DISARM file present"]})))
    assert orders.gates(ctx(arming={**arm("OFF"), "reasons": ["orders disabled"]}))
def test_live_requires_arming(): assert orders.gates(ctx(arming=arm("LIVE", armed=False)))

# ---------------- arming from files
def test_arming_files(monkeypatch, tmp_path):
    af, df = tmp_path / "armed.json", tmp_path / "DISARM"
    monkeypatch.setattr(orders, "ARMED_FILE", af); monkeypatch.setattr(orders, "DISARM_FILE", df)
    monkeypatch.delenv("MOMENTO_NCAAB_ORDERS", raising=False); monkeypatch.delenv("MOMENTO_NCAAB_LIVE", raising=False)
    assert orders.arming(NOW)["mode"] == "OFF"
    monkeypatch.setenv("MOMENTO_NCAAB_ORDERS", "1"); a = orders.arming(NOW); assert a["mode"] == "DRY" and a["caps"] == orders.DEFAULT_CAPS
    monkeypatch.setenv("MOMENTO_NCAAB_LIVE", "1"); a = orders.arming(NOW); assert a["mode"] == "LIVE" and not a["armed"]      # no file: not armed
    af.write_text(json.dumps({"max_contracts": 10, "max_notional_usd": 8, "expires_utc": dt.datetime.fromtimestamp(NOW + 3600, dt.UTC).isoformat()}))
    a = orders.arming(NOW); assert a["mode"] == "LIVE" and a["armed"] and a["caps"] == {"max_contracts": 10, "max_notional_usd": 8.0}
    assert not orders.arming(NOW + 7200)["armed"]                                                                               # expired
    af.write_text("{bad"); assert not orders.arming(NOW)["armed"]
    af.write_text(json.dumps({"max_contracts": 0, "max_notional_usd": 8, "expires_utc": dt.datetime.fromtimestamp(NOW + 3600, dt.UTC).isoformat()})); assert not orders.arming(NOW)["armed"]
    df.write_text("x"); assert orders.arming(NOW)["mode"] == "DISARMED"

def test_dry_never_calls_the_exchange(monkeypatch, tmp_path):
    monkeypatch.setattr(orders, "AUDIT_DIR", tmp_path); monkeypatch.setattr(orders, "client", lambda: (_ for _ in ()).throw(AssertionError("exchange touched")))
    r = orders.send_maker_no_bid("KXNCAAMBTOTAL-26NOV26MDSDSU-148", 52, 2, arm("DRY"))
    assert r["ok"] and r["dry"] and r["body"]["post_only"] is True
    assert list(tmp_path.glob("*.jsonl")), "audit log written"

def test_cancel_stays_available_when_disarmed_and_dry_by_default(monkeypatch, tmp_path):
    monkeypatch.setattr(orders, "AUDIT_DIR", tmp_path); monkeypatch.delenv("MOMENTO_NCAAB_LIVE", raising=False)
    assert orders.cancel("KXNCAAMBTOTAL-26NOV26MDSDSU-148", "oid")["dry"] is True
    assert orders.cancel("KXNBAGAME-26NOV26LALBOS-LAL", "oid")["ok"] is False                      # wrong series is refused

# ---------------- stage store, rate limit, origin/token
def test_stage_is_single_use_and_expires(monkeypatch, tmp_path):
    monkeypatch.setattr(orders, "AUDIT_DIR", tmp_path)
    sid = orders.new_stage({"a": 1}, {"p": 1}, {}, now=NOW)
    s, why = orders.take_stage(sid, now=NOW + 3); assert s and why is None
    assert orders.take_stage(sid, now=NOW + 4)[0] is None                                           # single use
    sid2 = orders.new_stage({"a": 2}, {}, {}, now=NOW)
    s, why = orders.take_stage(sid2, now=NOW + 11); assert s is None and "expired" in why
    assert orders.take_stage("nope")[0] is None

def test_rate_limit():
    orders._sent.clear()
    assert orders.rate_ok(NOW)[0] and not orders.rate_ok(NOW + 0.5)[0] and orders.rate_ok(NOW + 1.1)[0]
    orders._sent.clear()
    for i in range(20): assert orders.rate_ok(NOW + i * 1.01)[0]
    assert not orders.rate_ok(NOW + 21)[0]
    orders._sent.clear()

def test_origin_and_token():
    ok = ("127.0.0.1:3751", "http://127.0.0.1:3751", orders.TOKEN)
    assert orders.origin_ok(*ok)
    assert not orders.origin_ok("127.0.0.1:3751", "http://evil.example", orders.TOKEN)
    assert not orders.origin_ok("evil.example:3751", "http://127.0.0.1:3751", orders.TOKEN)
    assert not orders.origin_ok("127.0.0.1:3751", "http://127.0.0.1:3751", "wrong") and not orders.origin_ok("127.0.0.1:3751", "http://127.0.0.1:3751", "")
    assert not orders.origin_ok("127.0.0.1:8787", "http://127.0.0.1:8787", orders.TOKEN)           # the desk's origin is not ours

def test_preview_numbers():
    p = orders.preview(52, 100); assert p["maker_fee"] == 0.44 and abs(p["all_in_c"] - 52.44) < 1e-9 and abs(p["win_net"] - 47.56) < 1e-9 and abs(p["lose_net"] + 52.44) < 1e-9


# ---------------- DEMO target: real sends to the DEMO exchange only
def test_demo_mode_has_caps_without_arming_file_but_honors_disarm(monkeypatch, tmp_path):
    monkeypatch.setattr(orders, "ARMED_FILE", tmp_path / "none.json"); monkeypatch.setattr(orders, "DISARM_FILE", tmp_path / "DISARM")
    monkeypatch.setenv("MOMENTO_NCAAB_ORDERS", "1"); monkeypatch.setenv("MOMENTO_NCAAB_TARGET", "demo"); monkeypatch.delenv("MOMENTO_NCAAB_LIVE", raising=False)
    a = orders.arming(NOW); assert a["mode"] == "DEMO" and a["armed"] and a["caps"]["max_contracts"] == 25 and orders.api_base().startswith("https://demo-api.kalshi.co")
    assert orders.account_read() and orders.sends_for_real()
    (tmp_path / "DISARM").write_text("x"); assert orders.arming(NOW)["mode"] == "DISARMED"

def test_demo_empty_book_may_not_cross_but_prod_requires_an_ask():
    assert orders.gates(ctx(arming=arm("DEMO"), best_no_ask_c=None)) == []
    assert any("no NO ask" in r for r in orders.gates(ctx(arming=arm("LIVE"), best_no_ask_c=None)))
    assert any("cross" in r for r in orders.gates(ctx(arming=arm("DEMO"), price_c=60, best_no_ask_c=55)))

def test_demo_client_uses_demo_host_and_demo_key_only(monkeypatch, tmp_path):
    import kalshi_common as kc
    monkeypatch.setenv("MOMENTO_NCAAB_ORDERS", "1"); monkeypatch.setenv("MOMENTO_NCAAB_TARGET", "demo")
    (tmp_path / "id").write_text("00000000-0000-0000-0000-000000000000\n"); monkeypatch.setattr(orders, "DEMO_ID_FILE", tmp_path / "id"); monkeypatch.setattr(orders, "DEMO_PEM_FILE", tmp_path / "pem")
    seen = {}
    class K:
        def __init__(self, kid, pem): seen.update(kid=kid, pem=pem)
        def call(self, m, path, body=None, signed=True): seen["host_at_call"] = kc.HOST; return 200, {"balance": 1}
    monkeypatch.setattr(kc, "Kalshi", K); monkeypatch.setattr(kc, "HOST", "api.elections.kalshi.com"); monkeypatch.setattr(kc, "RECENT_FILE", kc.RECENT_FILE)
    monkeypatch.setattr(orders, "_K", {"k": None, "kc": kc})
    orders.client()
    assert kc.HOST == "demo-api.kalshi.co" and seen["host_at_call"] == "demo-api.kalshi.co" and seen["pem"] == str(tmp_path / "pem") and "ncaab-demo-recent" in str(kc.RECENT_FILE)

def test_demo_never_lists_or_cancels_other_bots_orders(monkeypatch):
    import kalshi_common as kc
    rest = {"KXNCAAMBTOTAL-26NOV26MDSDSU-148": [{"order_id": "m1", "client_order_id": "man-1", "yes_price_dollars": "0.4900", "remaining_count_fp": "2.00"},
                                                 {"order_id": "b1", "client_order_id": "rv-abc", "yes_price_dollars": "0.4000", "remaining_count_fp": "5.00"}],
            "KXNBAGAME-26NOV26LALBOS-LAL": [{"order_id": "x", "client_order_id": "man-2"}]}
    monkeypatch.setattr(kc, "my_resting_tickers", lambda k: rest); monkeypatch.setattr(orders, "client", lambda: object()); monkeypatch.setattr(orders, "_kc", lambda: kc)
    out = orders.list_orders()["orders"]; assert [o["order_id"] for o in out] == ["m1"]
    calls = []; monkeypatch.setattr(kc, "cancel_all", lambda k, t, os_: calls.extend(o["order_id"] for o in os_))
    monkeypatch.setenv("MOMENTO_NCAAB_ORDERS", "1"); monkeypatch.setenv("MOMENTO_NCAAB_TARGET", "demo"); monkeypatch.setattr(orders, "AUDIT_DIR", Path("/private/tmp/claude-501/ordtest"))
    assert orders.cancel("KXNCAAMBTOTAL-26NOV26MDSDSU-148", "b1")["ok"] is False and calls == []          # the rv-bot's order cannot be cancelled here
    orders.cancel("KXNCAAMBTOTAL-26NOV26MDSDSU-148", "m1"); assert calls == ["m1"]
