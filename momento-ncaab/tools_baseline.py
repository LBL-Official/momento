"""Record the reproducible V1 baseline: code commit, active params + hash, fee treatment, data sources, bot-owned inventory (legacy reconciliation).
Run: MOMENTO_NCAAB_ORDERS=1 MOMENTO_NCAAB_TARGET=demo python tools_baseline.py   (read-only signed GETs on the demo exchange). Writes BASELINE_V1.json."""
import glob, json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import autobot, lots, orders

root = Path(__file__).parent
legacy, meta, tickers = set(), {}, set()
for f in sorted(glob.glob(str(autobot.LOG_DIR / "order-*.jsonl"))):
    for line in open(f):
        r = json.loads(line)
        if r.get("order_id"): legacy.add(r["order_id"]); tickers.add(r["ticker"]); meta[r["order_id"]] = {"hash": r.get("hash"), "signal": r.get("why")}
manual = set()
for f in sorted(glob.glob(str(Path.home() / "MomentoArchive/momento-ncaab/orders/*.jsonl"))):
    for line in open(f):
        r = json.loads(line)
        if r.get("event") == "live_send" and r.get("order_id"): manual.add(r["order_id"]); tickers.add(r["ticker"])
inv, fills_total = {}, 0
for t in sorted(tickers):
    fl = orders.fills_for(t); fills_total += len(fl)
    b = lots.rebuild(fl, legacy, meta).get(t)
    if b and (b["owned_qty"] > 0 or b["sold_qty"] > 0): inv[t] = {k: b[k] for k in ("owned_qty", "cost_usd", "basis_c", "sold_qty", "realized_usd", "fills")}
    mine_other = [f for f in fl if f.get("order_id") in manual and f.get("order_id") not in legacy]
    if mine_other: inv.setdefault(t, {})["manual_ticket_fills_not_owned"] = len(mine_other)
p = json.loads((root / "auto_params_v1_baseline.json").read_text())
v1 = {k: v for k, v in p.items() if k not in ("exit_controller", "tp_target_c", "allow_new_bids", "allow_maker_exits", "allow_reduce_only_taker_exits", "age_reduce_s", "age_max_loss_c", "age_reduce_frac", "flatten_elapsed", "bid_improve", "adverse_cancel_c")}
out = {"recorded_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "code_commit": "ce377913 (V1 market maker); V2 changes on top are uncommitted at record time",
       "git_head": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=root).stdout.strip(),
       "v1_params_hash": autobot.params_hash(v1), "v1_params": v1, "v1_hash_expected_active_segment": "847ac02307d0",
       "fee_treatment": "model: maker 0.0175*p*(1-p), taker 0.07*p*(1-p) per contract, ceil to the cent per fill (calc.fee). The demo exchange reported fee_cost 0.000000 on a maker fill, so reported fees are logged beside the model and P&L headlines use the MODEL (conservative).",
       "data_sources": {"production": "Kalshi production REST market list (every strike's quotes, sizes), ESPN, Kalshi live_data; used for fair value, spreads, neighbors, the dashboard ladder",
                        "demo": "Kalshi demo REST (orderbook, market status/tick, our orders, fills, positions): used for identity, crossing checks, exit depth and every executed price"},
       "owned_inventory_legacy_reconciled": inv, "legacy_order_ids_reconciled": len(legacy), "manual_ticket_order_ids_excluded": len(manual), "fills_read": fills_total,
       "note": "ownership = client_order_id prefix mm1. or an order id our own order logs recorded; the account is shared, account-wide positions are never used to establish ownership"}
(root / "BASELINE_V1.json").write_text(json.dumps(out, indent=2)); print(json.dumps(out, indent=2))
