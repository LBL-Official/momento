#!/usr/bin/env python3
"""Production-identity guard for the Kalshi microstructure archive.

Proves the deployed NBA Bot 001 is untouched by archiver work. Two layers:

* LOCAL (byte level, no network): the production source paths are clean against
  git, their tree ids are recorded, the root Cargo.lock / toolchain / workspace
  manifest hashes are recorded, the dependency closure of ``momento-nba-001`` is
  hashed, and the contract blob at the deployed source commit is hashed.
* HOST (read-only, owner approved): the existing ``nba_001_runtime`` inspector
  is invoked through ``aws ssm send-command``. That script only reads files and
  runs ``systemctl show`` / ``is-active`` / ``journalctl``; it restarts nothing
  and never touches ``momento-live.service``. If it cannot run, every host
  field is recorded as UNVERIFIED rather than guessed.

Usage:
    prod_guard.py snapshot --label pre  --out proof/pre.json  [--ssm]
    prod_guard.py snapshot --label post --out proof/post.json [--ssm]
    prod_guard.py compare proof/pre.json proof/post.json

The tool never writes into any production path and sends no orders.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

# Paths whose bytes feed the deployed nba-001 binary, config, contract or deploy.
PROD_PATHS = [
    "apps/nba-001",
    "strategies",
    "crates/core",
    "crates/kalshi",
    "config",
    "deploy",
    "Cargo.lock",
    "Cargo.toml",
    "rust-toolchain.toml",
    "research/vital/bots/nba-001",
]

DEPLOYED_SOURCE = "09c52ca"
CONTRACT_REL = "research/vital/bots/nba-001/strategy/execution_contract_v1.json"
CONFIG_TEMPLATE = "config/nba-001-first78-live-v1.toml.example"
HOST_CONTRACT_PATH = "/etc/momento/nba-001/execution_contract.json"
HOST_MODE = "first78_live_v1"
CLOSURE_CMD = [
    "cargo", "tree", "-p", "momento-nba-001", "--locked", "--offline",
    "-e", "normal,build", "--prefix", "none", "-f", "{p} [{f}]",
]
UNVERIFIED = "UNVERIFIED"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def git(*args: str, check: bool = True) -> str:
    out = subprocess.run(
        ["git", *args], cwd=REPO, capture_output=True, text=True, check=False
    )
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {out.stderr.strip()}")
    return out.stdout


def render_host_config(template: str) -> str:
    """Mirror the deploy script's sed: contract_path and mode are rewritten."""
    out = re.sub(
        r'^contract_path = .*', f'contract_path = "{HOST_CONTRACT_PATH}"',
        template, flags=re.MULTILINE,
    )
    return re.sub(r'^mode = .*', f'mode = "{HOST_MODE}"', out, flags=re.MULTILINE)


def local_snapshot() -> dict:
    head = git("rev-parse", "HEAD").strip()
    tracked_dirty = git("status", "--porcelain", "--untracked-files=no", "--", *PROD_PATHS).strip()
    untracked = git("status", "--porcelain", "--untracked-files=all", "--", *PROD_PATHS).strip()
    tree_ids = {p: git("rev-parse", f"HEAD:{p}", check=False).strip() or "ABSENT" for p in PROD_PATHS}
    contract_blob = subprocess.run(
        ["git", "show", f"{DEPLOYED_SOURCE}:{CONTRACT_REL}"],
        cwd=REPO, capture_output=True, check=False,
    )
    template = (REPO / CONFIG_TEMPLATE).read_text()
    closure = subprocess.run(CLOSURE_CMD, cwd=REPO, capture_output=True, text=True, check=False)
    if closure.returncode == 0:
        closure_hash = sha256_bytes(
            ("\n".join(sorted(set(closure.stdout.splitlines()))) + "\n").encode()
        )
        closure_lines = len(set(closure.stdout.splitlines()))
    else:
        closure_hash, closure_lines = UNVERIFIED, 0
    return {
        "head": head,
        "prod_paths": PROD_PATHS,
        "prod_paths_clean_vs_head": tracked_dirty == "" and untracked == "",
        "prod_paths_dirty": tracked_dirty.splitlines(),
        "prod_paths_untracked": [l for l in untracked.splitlines() if l.startswith("??")],
        "prod_path_tree_ids": tree_ids,
        "cargo_lock_sha256": sha256_file(REPO / "Cargo.lock"),
        "cargo_toml_sha256": sha256_file(REPO / "Cargo.toml"),
        "rust_toolchain_sha256": sha256_file(REPO / "rust-toolchain.toml"),
        "nba001_closure_sha256": closure_hash,
        "nba001_closure_lines": closure_lines,
        "contract_blob_at_deployed_source_sha256": (
            sha256_bytes(contract_blob.stdout) if contract_blob.returncode == 0 else UNVERIFIED
        ),
        "contract_worktree_sha256": sha256_file(REPO / CONTRACT_REL),
        "rendered_host_config_sha256": sha256_bytes(render_host_config(template).encode()),
    }


def _unz(blob):
    if not isinstance(blob, str) or not blob:
        return None
    try:
        return json.loads(zlib.decompress(base64.b64decode(blob)).decode("utf-8", "replace"))
    except (ValueError, zlib.error, json.JSONDecodeError):
        return None


def host_snapshot() -> dict:
    """Read-only SSM inspect via the repo's own inspector. Never raises."""
    roller = REPO / "ROLLER"
    sys.path.insert(0, str(roller))
    try:
        from roller.momento import nba_001_runtime as rt  # type: ignore
    except Exception as exc:  # noqa: BLE001 - report, do not guess
        return {"status": UNVERIFIED, "reason": f"inspector import failed: {exc!r}"}
    raw = rt._ssm_inspect()
    if not raw.get("ok"):
        return {"status": UNVERIFIED, "reason": raw.get("reason", "inspect not ok")}
    v1 = _unz(raw.get("v1_z")) or {}
    room = v1.get("room") or {}
    identity = room.get("identity") or {}
    unit = raw.get("unit") or {}
    return {
        "status": "OBSERVED",
        "observed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "binary_sha256": raw.get("binary_sha256"),
        "config_sha256": raw.get("config_sha256"),
        "contract_sha256": raw.get("contract_sha256"),
        "policy_hash": room.get("policy_hash"),
        "config_hash_reported_by_binary": room.get("config_hash"),
        "identity": {k: identity.get(k) for k in ("git_sha", "build_id", "binary_sha256", "mode", "unit")},
        "production_orders_compiled": room.get("production_orders_compiled"),
        "armed": room.get("armed"),
        "executing": room.get("executing"),
        "unit": {k: unit.get(k) for k in (
            "ActiveState", "SubState", "MainPID", "NRestarts", "ActiveEnterTimestamp", "ExecMainStatus")},
        "momento_live_active": raw.get("momento_live_active"),
    }


def cmd_snapshot(args: argparse.Namespace) -> int:
    snap = {
        "label": args.label,
        "taken_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "local": local_snapshot(),
        "host": host_snapshot() if args.ssm else {"status": UNVERIFIED, "reason": "--ssm not requested"},
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snap, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"label": args.label, "out": str(out),
                      "local_clean": snap["local"]["prod_paths_clean_vs_head"],
                      "host": snap["host"]["status"]}))
    return 0


IDENTITY_LOCAL = (
    "prod_path_tree_ids", "cargo_lock_sha256", "cargo_toml_sha256", "rust_toolchain_sha256",
    "nba001_closure_sha256", "contract_blob_at_deployed_source_sha256",
    "contract_worktree_sha256", "rendered_host_config_sha256",
)
IDENTITY_HOST = (
    "binary_sha256", "config_sha256", "contract_sha256", "policy_hash",
    "config_hash_reported_by_binary", "identity", "production_orders_compiled",
)
RUNTIME_HOST = ("unit", "momento_live_active")
STATE_HOST = ("armed", "executing")


def cmd_compare(args: argparse.Namespace) -> int:
    pre = json.loads(Path(args.pre).read_text())
    post = json.loads(Path(args.post).read_text())
    changed: list[str] = []
    notes: list[str] = []
    for key in IDENTITY_LOCAL:
        if pre["local"].get(key) != post["local"].get(key):
            changed.append(f"local.{key}")
    for snap, name in ((pre, "pre"), (post, "post")):
        if not snap["local"]["prod_paths_clean_vs_head"]:
            changed.append(f"local.prod_paths_dirty[{name}]")
    host_verified = pre["host"]["status"] == "OBSERVED" and post["host"]["status"] == "OBSERVED"
    restarted = False
    state_changed = False
    if host_verified:
        for key in IDENTITY_HOST:
            if pre["host"].get(key) != post["host"].get(key):
                changed.append(f"host.{key}")
        restarted = pre["host"].get("unit") != post["host"].get("unit") or (
            pre["host"].get("momento_live_active") != post["host"].get("momento_live_active"))
        state_changed = any(pre["host"].get(k) != post["host"].get(k) for k in STATE_HOST)
    else:
        notes.append("host snapshot missing on at least one side: host fields UNVERIFIED")
    result = {
        "PRODUCTION_CHANGED": "YES" if changed else "NO",
        "changed_fields": changed,
        "HOST_VERIFIED": host_verified,
        "PRODUCTION_RESTARTED_OR_UNIT_STATE_CHANGED": restarted,
        "AUTHORIZATION_OR_ARM_STATE_CHANGED": state_changed,
        "notes": notes,
        "PRE_PRODUCTION_BINARY_SHA": pre["host"].get("binary_sha256", UNVERIFIED),
        "POST_PRODUCTION_BINARY_SHA": post["host"].get("binary_sha256", UNVERIFIED),
        "PRE_POLICY_HASH": pre["host"].get("policy_hash", UNVERIFIED),
        "POST_POLICY_HASH": post["host"].get("policy_hash", UNVERIFIED),
        "PRE_CONTRACT_HASH": pre["host"].get("contract_sha256", UNVERIFIED),
        "POST_CONTRACT_HASH": post["host"].get("contract_sha256", UNVERIFIED),
        "PRE_CONFIG_HASH": pre["host"].get("config_sha256", UNVERIFIED),
        "POST_CONFIG_HASH": post["host"].get("config_sha256", UNVERIFIED),
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if changed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    snap = sub.add_parser("snapshot")
    snap.add_argument("--label", required=True, choices=["pre", "post"])
    snap.add_argument("--out", required=True)
    snap.add_argument("--ssm", action="store_true", help="include the read-only host inspect")
    snap.set_defaults(fn=cmd_snapshot)
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("pre")
    cmp_.add_argument("post")
    cmp_.set_defaults(fn=cmd_compare)
    args = parser.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
