#!/bin/bash
# Builds ~/.kalshi/archiver.json (the collector's credential file) from the two things Kalshi gives you when you create an API key:
# the KEY ID and the downloaded PRIVATE KEY PEM. Run it YOURSELF in your own terminal: this repository never creates, fetches or
# guesses a credential. It never prints a secret, refuses to overwrite, requires an RSA key (the collector signs RSA-PSS only; an
# Ed25519 key will not work), and writes the file mode 0600.
#
#   tools/make_archiver_secret.sh --pem ~/Downloads/kalshi_key.pem            # prompts for the key id (hidden)
#   tools/make_archiver_secret.sh --pem K.pem --key-id XXXXXXXX-XXXX-...      # non-interactive (id visible in shell history)
#   optional: --out PATH (default ~/.kalshi/archiver.json)   --env production|demo (default production)
set -euo pipefail
PEM=""; KEYID=""; OUT="$HOME/.kalshi/archiver.json"; ENVN="production"
while [ $# -gt 0 ]; do case "$1" in
  --pem) PEM="$2"; shift 2;; --key-id) KEYID="$2"; shift 2;; --out) OUT="$2"; shift 2;; --env) ENVN="$2"; shift 2;;
  *) echo "unknown argument: $1" >&2; exit 2;; esac; done
[ -n "$PEM" ] && [ -f "$PEM" ] || { echo "need --pem FILE (the private key PEM Kalshi gave you)" >&2; exit 2; }
[ ! -e "$OUT" ] || { echo "refusing to overwrite $OUT" >&2; exit 1; }
case "$ENVN" in production|demo) ;; *) echo "--env must be production or demo" >&2; exit 2;; esac
if ! openssl rsa -in "$PEM" -check -noout >/dev/null 2>&1; then
  echo "that PEM is not a valid RSA private key. The collector signs RSA-PSS: create the Kalshi key as type RSA, not Ed25519." >&2; exit 1
fi
if [ -z "$KEYID" ]; then read -r -s -p "Kalshi API key id (input hidden): " KEYID; echo; fi
[ -n "$KEYID" ] || { echo "empty key id" >&2; exit 2; }
mkdir -p "$(dirname "$OUT")"; umask 077
KEYID="$KEYID" PEM="$PEM" OUT="$OUT" ENVN="$ENVN" python3 - <<'PY'
import json, os
pem = open(os.environ["PEM"]).read()
doc = {"environment": os.environ["ENVN"], "api_key_id": os.environ["KEYID"].strip(), "private_key_pem": pem}
fd = os.open(os.environ["OUT"], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as fh:
    json.dump(doc, fh)
PY
chmod 600 "$OUT"
echo "wrote $OUT (mode 600, environment=$ENVN). No value was printed."
echo "Next: move/delete the downloaded PEM (it is now duplicated), then:  PYTHONPATH=src ../../ROLLER/.venv/bin/python -m tfx.deploy --secret $OUT"
