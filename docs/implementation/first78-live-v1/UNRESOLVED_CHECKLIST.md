# FIRST78 Live V1 — unresolved checklist

Critical blanks block **ARMED**, not fixture or shadow work.

- [x] Owner names emergency price protection: residual-A IOC **25 → 01**. Encoded in `execution_contract_v1.json`. Not ENABLE_LIVE_TRADING.
- [ ] Owner names session boundary and the 8-trade counting rule.
- [ ] Owner names entry reprice timing and lifetime.
- [ ] Owner names deterioration comparator.
- [ ] Owner names hedge timeout and retry limits.
- [ ] Owner names exposure / drawdown limits.
- [ ] Engineering: 2026–27 NCAAB P5-vs-P5 membership + ESPN IDs verified (`status=VERIFIED`).
- [x] Fractional holdings represented as hundredths. Incompatible submit is `UNSUPPORTED_PRECISION`, not a process-wide ARMED veto.
- [x] MLB/WNBA `momento-live.service` disabled and masked after signed GET (0 positions, 0 resting, 0 UNKNOWN). Shared secret not revoked.
- [x] Whole-account V1 recon on the host: `cash_centicents=579782`, not a `$20` rewrite.
- [ ] Production adapter compiled in only after a reviewed contract and owner approval. AWS stays compiled out.
- [ ] Genuine eligible-signal canary, not a synthetic production order.
- [ ] `ENABLE_LIVE_TRADING` + `live.enabled`.

Until remaining ARMED blockers clear: `armed=false`, `executing=false`, production orders compiled out on AWS.
