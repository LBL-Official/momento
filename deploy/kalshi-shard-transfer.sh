#!/usr/bin/env bash
# Owner-run: move cash between exchange shards (intra_exchange_instance_transfer).
# NOT part of the bot. The bot is read-only and never moves funds.
#
#   KALSHI_KEY_ID=<api key id> KALSHI_KEY_PEM=/path/to/private_key.pem \
#     deploy/kalshi-shard-transfer.sh <from_shard> <to_shard> <dollars>          # dry run (prints the request)
#   ... deploy/kalshi-shard-transfer.sh <from_shard> <to_shard> <dollars> --send # really sends it
#
# Needs an API key with WRITE scope (RSA). Amount is converted to centicents (1 dollar = 10000).
# Cross-shard transfers are non-atomic: re-check balances afterwards.
set -euo pipefail
# Credentials: env vars, or ~/.kalshi/transfer.env (owner-created, chmod 600) containing
#   KALSHI_KEY_ID=...  and  KALSHI_KEY_PEM=/path/to/private_key_file
# Never commit or paste key material; this script only ever reads the file path.
[[ -z "${KALSHI_KEY_ID:-}" || -z "${KALSHI_KEY_PEM:-}" ]] && [[ -f "$HOME/.kalshi/transfer.env" ]] && source "$HOME/.kalshi/transfer.env"
# RSA keys sign RSA-PSS/SHA-256; Ed25519 keys sign the message directly (Kalshi supports both).
sign_b64() {
  if openssl pkey -in "$KALSHI_KEY_PEM" -noout -text 2>/dev/null | head -1 | grep -qi ed25519; then
    local m; m=$(mktemp); cat > "$m"
    openssl pkeyutl -sign -inkey "$KALSHI_KEY_PEM" -rawin -in "$m" | openssl base64 -A
    rm -f "$m"
  else
    openssl dgst -sha256 -sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:-1 -sign "$KALSHI_KEY_PEM" | openssl base64 -A
  fi
}
if [[ "${1:-}" == "--check" ]]; then
  : "${KALSHI_KEY_ID:?set KALSHI_KEY_ID}"; : "${KALSHI_KEY_PEM:?set KALSHI_KEY_PEM}"
  P="/trade-api/v2/portfolio/balance"; TS=$(python3 -c "import time;print(int(time.time()*1000))")
  SIG=$(printf '%s' "${TS}GET${P}" | sign_b64)
  curl -sS "https://api.elections.kalshi.com$P" -H "KALSHI-ACCESS-KEY: $KALSHI_KEY_ID" -H "KALSHI-ACCESS-TIMESTAMP: $TS" -H "KALSHI-ACCESS-SIGNATURE: $SIG"; echo; exit 0
fi
FROM="${1:?from shard}"; TO="${2:?to shard}"; USD="${3:?dollars}"; MODE="${4:-dry}"
: "${KALSHI_KEY_ID:?set KALSHI_KEY_ID}"; : "${KALSHI_KEY_PEM:?set KALSHI_KEY_PEM}"
HOST="https://api.elections.kalshi.com"
PATH_="/trade-api/v2/portfolio/intra_exchange_instance_transfer"
AMOUNT=$(python3 -c "from decimal import Decimal;import sys;print(int(Decimal(sys.argv[1])*10000))" "$USD")
BODY=$(printf '{"source":"event_contract","destination":"event_contract","amount":%s,"source_exchange_shard":%s,"destination_exchange_shard":%s}' "$AMOUNT" "$FROM" "$TO")
echo "request: POST $PATH_"; echo "$BODY"
echo "= \$$USD from shard $FROM to shard $TO"
if [[ "$MODE" != "--send" ]]; then echo "DRY RUN: nothing sent. Add --send to execute."; exit 0; fi
TS=$(python3 -c "import time;print(int(time.time()*1000))")
SIG=$(printf '%s' "${TS}POST${PATH_}" | sign_b64)
curl -sS -X POST "$HOST$PATH_" -H "Content-Type: application/json" \
  -H "KALSHI-ACCESS-KEY: $KALSHI_KEY_ID" -H "KALSHI-ACCESS-TIMESTAMP: $TS" -H "KALSHI-ACCESS-SIGNATURE: $SIG" -d "$BODY"
echo
echo "--- balances after send (transfers settle asynchronously; re-run with --check if unchanged) ---"
sleep 3; exec "$0" --check
