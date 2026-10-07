#!/bin/bash
# Load the NBA RV Theory Kalshi credential (a DEDICATED research key, not the production trading
# key) into the service's own tmpfs file. The service signs the WebSocket handshake only.
# Must not print the secret. Must not xtrace through the fetch. Must not touch any other service's path.
set -euo pipefail
set +x

REGION="${AWS_DEFAULT_REGION:-us-east-1}"
SECRET_ID="${NBARV_SECRET_ID:-momento/kalshi/nba-rv-theory}"
OUT="${MOMENTO_KALSHI_SECRET_FILE:?nbarv fetch requires MOMENTO_KALSHI_SECRET_FILE}"
case "$OUT" in
  /dev/shm/momento-kalshi-nba-rv-theory.json) ;;
  *)
    echo "nbarv fetch refuses a shared secret path" >&2
    exit 78
    ;;
esac

umask 077
TMP=$(mktemp /dev/shm/momento-kalshi-nba-rv-theory.XXXXXX)
if ! aws secretsmanager get-secret-value \
  --secret-id "$SECRET_ID" \
  --region "$REGION" \
  --query SecretString \
  --output text > "$TMP" 2>/dev/null; then
  rm -f "$TMP"
  echo "nbarv fetch: secret unavailable; service will run without the Kalshi WebSocket" >&2
  exit 0
fi
chmod 600 "$TMP"
mv "$TMP" "$OUT"
