"""Structural barriers against live submission. Import-time checks plus runtime self-test.

1. ``MODE == "SHADOW"`` and ``LIVE_EXECUTION is False`` are module constants in the package root.
2. The only order sink is ``ShadowExecutionRouter``; it owns no venue client and no credentials.
3. No module of this package imports an order-creation path; ``forbidden_import_scan`` greps the
   package source for the production order symbols and the Kalshi order endpoint.
4. The Kalshi credential is used for ONE purpose: signing the WebSocket handshake (GET). The REST
   client is unsigned (public endpoints only).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from roller.nba_rv_theory import LIVE_EXECUTION, MODE

FORBIDDEN_PATTERNS = (
    r"portfolio/orders", r"portfolio/events/orders", r"create_order", r"CREATE_ORDER_PATH", r"amend_order",
    r"cancel_order", r"ProductionTradingTransport", r"NbaVenue", r"momento_kalshi::", r"\"cmd\":\s*\"(?!subscribe|unsubscribe|update_subscription)",
    r"ENABLE_LIVE_TRADING", r"VITAL_AWS_CONTROL",
)
ALLOWED_WS_COMMANDS = ("subscribe", "unsubscribe", "update_subscription")


class LiveBarrierViolation(RuntimeError):
    pass


def assert_shadow() -> None:
    if MODE != "SHADOW" or LIVE_EXECUTION is not False:
        raise LiveBarrierViolation("mode constants altered")
    env_mode = os.environ.get("NBA_RV_MODE", "SHADOW")
    env_live = os.environ.get("NBA_RV_LIVE_EXECUTION", "false").lower()
    if env_mode != "SHADOW" or env_live not in ("false", "0", "no"):
        raise LiveBarrierViolation(f"environment requests {env_mode}/{env_live}; refused")


def forbidden_import_scan(package_dir: Path | None = None) -> list[str]:
    root = package_dir or Path(__file__).resolve().parent
    hits = []
    for path in sorted(root.glob("*.py")):
        if path.name == "safety.py":
            continue
        text = path.read_text(encoding="utf-8")
        for pat in FORBIDDEN_PATTERNS:
            for m in re.finditer(pat, text):
                line = text.count("\n", 0, m.start()) + 1
                hits.append(f"{path.name}:{line}:{pat}")
    return hits


def self_test() -> dict:
    assert_shadow()
    hits = forbidden_import_scan()
    if hits:
        raise LiveBarrierViolation("forbidden order symbols present: " + ", ".join(hits))
    from roller.nba_rv_theory.shadow_exec import ShadowExecutionRouter
    for attr in ("submit", "create", "place_live", "send", "http", "session", "client", "venue"):
        if hasattr(ShadowExecutionRouter, attr):
            raise LiveBarrierViolation(f"router exposes {attr}")
    return {"mode": MODE, "live_execution": LIVE_EXECUTION, "forbidden_hits": 0, "router": "ShadowExecutionRouter",
            "ws_commands_allowed": list(ALLOWED_WS_COMMANDS)}
