# FIRST78 V1 implementation status — 2026-09-30

Policy: `MOMENTO_FIRST78_LIVE_V1`.
Incoming: `0ffd6ca79b29cbee09771fb02cbf1f343f3395af`.
Working tree: uncommitted October 3 completion on `main` @ `7dcaadc`.
Contract: `research/vital/bots/nba-001/strategy/execution_contract_v1.json` sha256 `f7cd691b909e257439924caa9a901d2b96ec0c46fefda2af1ab67790aff06892`.
Host binary: `37103bc29364be934906178935a34de3e3f0a6f1d78258472fee47ca79fd538f` (`nba001-20260930T145400Z`).
This is not FIRST78_67. This is not a Kalshi demo bot.

## Honesty terms

| Term | This increment |
|---|---|
| IMPLEMENTED | yes |
| TESTED | yes locally (strategy-nba lib + nba-001 recon/money) |
| CONNECTED | yes — production Kalshi GET on the host |
| RECONCILED | yes — signed GET `cash_centicents=579782`, `portfolio_value_cents=0` |
| DEPLOYED | yes — `momento-nba-001.service` `mode=first78_live_v1` |
| HEALTHY | yes — heartbeat + recon after restart |
| ARMED | no |
| EXECUTING | no |

## Account (do not substitute $20)

Owner-stated starting balance: `$20.00` (200000 centicents).
Signed production GET after V1 deploy: **579782 centicents ($57.9782)**.
`portfolio_value_cents=0`. Positions 0. Resting 0. `non_get_sent=false`.
Discrepancy vs stated $20: **+$37.9782**. V1 sizes 6% of the observed equity, not `$20` and not `$20,000`.
October 15 funding is an external deposit, not a software rewrite.

## What is running

- Host `i-0f0849d5829476c31` polls the production Kalshi account (`momento/kalshi/production`).
- Emergency ladder **25→01** is on the deployed contract.
- Production orders **compiled out**. `live.enabled=false`. `submits=false`.
- ESPN mapping store is still `[]` (no VERIFIED games yet). Same Q3 window; no October 20 switch.
- `momento-live.service` is **masked**. Shared secret not revoked.
- Jump `momento-demo@*` units remain on Kalshi **demo**. They are not NBA 001.

## Still blocking ARMED

Five unnamed owner fields. `ENABLE_LIVE_TRADING` + `live.enabled`. AWS production-adapter compile-in. NCAAB P5 2026–27 VERIFIED if NCAAB entries are wanted. Genuine eligible FIRST78 signal.
