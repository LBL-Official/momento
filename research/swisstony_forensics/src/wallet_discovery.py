"""Verify the SwissTony wallet <-> profile link and snapshot every public aggregate.

Writes verbatim responses to data/raw/wallet/ and a summary to
data/normalized/wallet_identity.json. Nothing here touches the operator's
identity beyond the public profile fields Polymarket serves for the address.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_API, GAMMA_API, NORM, RAW, WALLET, RawWriter, get  # noqa: E402


def utc(y, m, d):
    return int(dt.datetime(y, m, d, tzinfo=dt.timezone.utc).timestamp())


REQUESTS = {
    "gamma_public_profile": (f"{GAMMA_API}/public-profile", {"address": WALLET}),
    "user_stats": (f"{DATA_API}/v2/user-stats", {"user": WALLET}),
    "leaderboard_all": (f"{DATA_API}/v2/leaderboard", {"user": WALLET, "time_period": "all"}),
    "leaderboard_all_sports": (f"{DATA_API}/v2/leaderboard", {"user": WALLET, "time_period": "all", "category": "sports"}),
    "user_pnl_max_1d": (f"{DATA_API}/v2/user-pnl", {"user": WALLET, "interval": "max", "fidelity": "1d"}),
    "user_volume_all": (f"{DATA_API}/v2/user-volume", {"user": WALLET}),
    "user_volume_2025": (f"{DATA_API}/v2/user-volume", {"user": WALLET, "start": 1, "end": utc(2026, 1, 1) - 1}),
    "user_volume_2026": (f"{DATA_API}/v2/user-volume", {"user": WALLET, "start": utc(2026, 1, 1), "end": utc(2027, 1, 1) - 1}),
    "user_volume_wc": (f"{DATA_API}/v2/user-volume", {"user": WALLET, "start": utc(2026, 6, 11), "end": utc(2026, 7, 20) - 1}),
    "value": (f"{DATA_API}/v2/value", {"user": WALLET}),
    "v1_traded": (f"{DATA_API}/traded", {"user": WALLET}),
}


def main() -> None:
    w = RawWriter(RAW / "wallet" / f"snapshot_{dt.date.today().isoformat()}.jsonl.gz")
    out = {}
    for name, (url, params) in REQUESTS.items():
        status, final, body = get(url, params)
        w.write(final, status, body, name=name)
        out[name] = json.loads(body) if status == 200 else {"status": status, "body": body[:500]}
    w.close()

    prof = out["gamma_public_profile"]
    stats = out["user_stats"]["data"]
    pnl_pts = out["user_pnl_max_1d"]["data"]["points"]

    def pnl_at(ts):
        prev = None
        for p in pnl_pts:
            if p["timestamp"] > ts:
                break
            prev = p
        return prev

    marks = {}
    for label, ts in [("2026-01-01", utc(2026, 1, 1)), ("2026-06-11", utc(2026, 6, 11)),
                      ("2026-07-20", utc(2026, 7, 20)), ("2026-08-27", utc(2026, 8, 27)), ("latest", 10**11)]:
        p = pnl_at(ts)
        marks[label] = {k: p.get(k) for k in ("timestamp", "realized_pnl", "economic_pnl", "position_pnl", "fees",
                                               "fees_refunded", "maker_rebate", "taker_rebate", "reward_income",
                                               "volume", "volume_usdc", "trade_count")}
    summary = {
        "wallet": WALLET,
        "verified_link": {
            "gamma_proxyWallet_matches": prof.get("proxyWallet", "").lower() == WALLET,
            "name": prof.get("name"),
            "pseudonym": prof.get("pseudonym"),
            "profile_created": prof.get("createdAt"),
            "bio": prof.get("bio"),
            "takerTierName": prof.get("takerTierName"),
            "leaderboard_user_name": out["leaderboard_all"]["data"].get("user_name"),
        },
        "user_stats": {k: stats[k] for k in ("trades", "biggest_win", "join_date")},
        "all_time_pnl": stats["all_time_pnl"],
        "leaderboard_all": out["leaderboard_all"]["data"],
        "leaderboard_all_sports": out["leaderboard_all_sports"]["data"],
        "user_volume": {k: out[k]["data"] for k in REQUESTS if k.startswith("user_volume")},
        "pnl_marks": marks,
        "derived": {
            "realized_pnl_2026": marks["latest"]["realized_pnl"] - marks["2026-01-01"]["realized_pnl"],
            "economic_pnl_2026": marks["latest"]["economic_pnl"] - marks["2026-01-01"]["economic_pnl"],
            "realized_pnl_world_cup_window": marks["2026-07-20"]["realized_pnl"] - marks["2026-06-11"]["realized_pnl"],
            "economic_pnl_world_cup_window": marks["2026-07-20"]["economic_pnl"] - marks["2026-06-11"]["economic_pnl"],
        },
    }
    NORM.mkdir(parents=True, exist_ok=True)
    (NORM / "wallet_identity.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary["verified_link"], indent=1))
    print(json.dumps(summary["derived"], indent=1))


if __name__ == "__main__":
    main()
