#!/usr/bin/env bash
# Shared settings for the NCAAB injuries kit (extends ../common.sh). Source it; never run it directly.
source "$(dirname "$0")/../common.sh"
export INJ_DATA=/var/lib/momento/ncaab/injuries          # collector store (ONE writer: the collector unit); runtime/API read it read-only
export INJ_DB=$INJ_DATA/injuries.sqlite
export PYPATH=$BASE/current:$BASE/current/ncaab/machine/backend:$BASE/current/ncaab/machine
