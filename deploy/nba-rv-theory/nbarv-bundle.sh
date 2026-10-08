#!/bin/bash
# Mac-side: stage the python bundle (roller subset + deploy files) to S3.
# Usage: deploy/nba-rv-theory/nbarv-bundle.sh <build_id>
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BUILD_ID="${1:?build_id}"
BUCKET="momento-paper-artifacts-895492487332"
PREFIX="s3://$BUCKET/nba-rv-theory/build/$BUILD_ID"
STAGE="$(mktemp -d)"
mkdir -p "$STAGE/app/roller/nba_rv_theory" "$STAGE/app/roller/ontologic_x/betonline" "$STAGE/deploy"
cp "$ROOT/ROLLER/roller/__init__.py" "$STAGE/app/roller/__init__.py"
# roller/__init__ imports point_in_time; ship a slim shim so the bundle has no pandas dependency
cat > "$STAGE/app/roller/__init__.py" <<'PY'
"""Slim ROLLER namespace shipped with the NBA RV Theory bundle (no warehouse code on the host)."""
PIPELINE_VERSION = "bundle"
PY
cp "$ROOT"/ROLLER/roller/nba_rv_theory/*.py "$STAGE/app/roller/nba_rv_theory/"
mkdir -p "$STAGE/app/calibration"
cp "$ROOT"/research/nba_rv_theory/calibration/CALIBRATION_V2.json "$STAGE/app/calibration/CALIBRATION_V2.json"
cp "$ROOT/ROLLER/roller/ontologic_x/__init__.py" "$ROOT/ROLLER/roller/ontologic_x/math.py" "$STAGE/app/roller/ontologic_x/"
cp "$ROOT"/ROLLER/roller/ontologic_x/betonline/{__init__,client,parse}.py "$STAGE/app/roller/ontologic_x/betonline/"
cp "$ROOT"/deploy/nba-rv-theory/{momento-nba-rv-theory.service,nbarv-fetch-secret.sh,nba-rv-theory.json,nbarv-install.sh,nbarv-archive.sh,momento-nba-rv-theory-archive.service,momento-nba-rv-theory-archive.timer} "$STAGE/deploy/"
GIT_SHA="$(git -C "$ROOT" rev-parse HEAD)"
echo "$GIT_SHA" > "$STAGE/GIT_SHA"
echo "$BUILD_ID" > "$STAGE/BUILD_ID"
( cd "$STAGE" && COPYFILE_DISABLE=1 tar --no-xattrs --exclude='__pycache__' -czf "/tmp/nbarv-$BUILD_ID.tgz" app deploy GIT_SHA BUILD_ID )
SHA="$(shasum -a 256 "/tmp/nbarv-$BUILD_ID.tgz" | awk '{print $1}')"
echo "$SHA  nbarv-$BUILD_ID.tgz" > "/tmp/nbarv-$BUILD_ID.sha256"
aws s3 cp "/tmp/nbarv-$BUILD_ID.tgz" "$PREFIX/nbarv-$BUILD_ID.tgz" --region us-east-1 --only-show-errors
aws s3 cp "/tmp/nbarv-$BUILD_ID.sha256" "$PREFIX/nbarv-$BUILD_ID.sha256" --region us-east-1 --only-show-errors
aws s3 cp "$STAGE/deploy/nbarv-install.sh" "$PREFIX/nbarv-install.sh" --region us-east-1 --only-show-errors
echo "bundle=$PREFIX/nbarv-$BUILD_ID.tgz sha256=$SHA git=$GIT_SHA"
rm -rf "$STAGE"
