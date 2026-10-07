# demo_real: a REAL tape from the Kalshi demo exchange

Recorded 2026-10-06 by `momento-tape run --demo --probe-get-snapshot-after-s 30` against
`wss://external-api-ws.demo.kalshi.co` (signed handshake, demo credential, nothing sent but subscribe /
update_subscription). It is the first tape recorded from a real Kalshi WebSocket and pins venue behaviour that the
docs do not state:

* one sid per channel per connection; a repeat `subscribe` returns `ok` on the existing sid;
* `ok` replies to `update_subscription` carry `sid` + `seq` and **consume a sequence number** (orderbook and trade sids);
* `get_snapshot` is answered by `orderbook_snapshot` frames that carry the command `id` and **no `ok`**;
* the tape also contains an `ACK_TIMEOUT` reconnect: the collector then waited for an `ok` to `get_snapshot`
  that never comes (fixed since; the tape is kept as recorded).

No credentials are present (checked). The demo markets had empty order books and no trade/ticker activity, so delta,
trade and ticker payloads are still unverified against real traffic.
