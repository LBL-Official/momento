"""Deployment plan for the tennis collector: pure rendering, dry run by default, explicit ``--apply``.

Hard constraints (learned by the archive, ``research/kalshi_archive/python/momento_archive/launchd.py``): a process started by
launchd cannot read ``~/Desktop`` (macOS privacy), so the interpreter's real path, the runtime copy of ``src/``, the collector
binary, the archive root, the logs and the secret all live outside it. This module only checks the secret's SHAPE (the file exists, is
mode 0600, parses as JSON and carries the three expected key names); it never returns, logs or prints a value, and it
contains no signing or request code (the collector alone uses the credential).

Two jobs (both ``KeepAlive``):
  com.momento.tennis.collector   momento-tape run --root R --secret S --recovery-start reconnect --subscription-mode shared
  com.momento.tennis.agent       python -m tfx.agent --root R        (discovery + live-state poller; read-only public REST)
The collector is the UNMODIFIED ``research/kalshi_archive/collector`` build; ``INSTALL.json`` records the binary's SHA-256.
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

LABEL_COLLECTOR = "com.momento.tennis.collector"
LABEL_AGENT = "com.momento.tennis.agent"
LABELS = (LABEL_COLLECTOR, LABEL_AGENT)
DEFAULT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"
THROTTLE_S = 30
EXIT_TIMEOUT_S = 40


@dataclass(frozen=True)
class Layout:
    home: Path
    secret: Path
    python: Path

    @property
    def base(self) -> Path:
        return self.home / "MomentoArchive"

    @property
    def archive_root(self) -> Path:
        return self.base / "tennis-2026-27"

    @property
    def runtime(self) -> Path:
        return self.base / "tennis-runtime"

    @property
    def logs(self) -> Path:
        return self.base / "logs"

    @property
    def collector_bin(self) -> Path:
        return self.runtime / "bin" / "momento-tape"

    @property
    def src(self) -> Path:
        return self.runtime / "src"


def default_layout(home: Path | None = None, secret: str | None = None) -> Layout:
    home = home or Path.home()
    return Layout(home, Path(secret).expanduser() if secret else home / ".kalshi" / "archiver.json",
                  Path(os.path.realpath(sys.executable)))


def _env(layout: Layout) -> dict:
    return {"PATH": DEFAULT_PATH, "HOME": str(layout.home), "PYTHONUNBUFFERED": "1", "PYTHONPATH": str(layout.src),
            "MOMENTO_TENNIS_ROOT": str(layout.archive_root), "RUST_BACKTRACE": "1"}


def collector_plist(layout: Layout, *, recovery_start: str = "reconnect", subscription_mode: str = "shared") -> dict:
    return {
        "Label": LABEL_COLLECTOR,
        "ProgramArguments": [str(layout.collector_bin), "run", "--root", str(layout.archive_root), "--secret",
                             str(layout.secret), "--recovery-start", recovery_start, "--subscription-mode",
                             subscription_mode],
        "EnvironmentVariables": _env(layout), "WorkingDirectory": str(layout.runtime), "RunAtLoad": True,
        "KeepAlive": True, "ThrottleInterval": THROTTLE_S, "ExitTimeOut": EXIT_TIMEOUT_S,
        "StandardOutPath": str(layout.logs / "tennis-collector.log"),
        "StandardErrorPath": str(layout.logs / "tennis-collector.log"), "ProcessType": "Standard",
    }


def agent_plist(layout: Layout) -> dict:
    return {
        "Label": LABEL_AGENT,
        "ProgramArguments": [str(layout.python), "-m", "tfx.agent", "--root", str(layout.archive_root)],
        "EnvironmentVariables": _env(layout), "WorkingDirectory": str(layout.runtime), "RunAtLoad": True,
        "KeepAlive": True, "ThrottleInterval": THROTTLE_S, "ExitTimeOut": EXIT_TIMEOUT_S,
        "StandardOutPath": str(layout.logs / "tennis-agent.log"),
        "StandardErrorPath": str(layout.logs / "tennis-agent.log"), "ProcessType": "Standard",
    }


def render(plist: dict) -> bytes:
    return plistlib.dumps(plist, sort_keys=True)


def plist_path(label: str, layout: Layout) -> Path:
    return layout.home / "Library" / "LaunchAgents" / f"{label}.plist"


def _under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def desktop_violations(layout: Layout) -> list[str]:
    desk = layout.home / "Desktop"
    return [f"{n}={p}" for n, p in (("runtime", layout.runtime), ("archive_root", layout.archive_root),
                                    ("logs", layout.logs), ("secret", layout.secret), ("python", layout.python))
            if _under(p, desk)]


def check_secret(path: Path) -> dict:
    """Shape check only; never returns or prints a value."""
    out = {"exists": path.exists(), "mode_0600": False, "json_ok": False, "keys_present": False}
    if not path.exists():
        return out
    out["mode_0600"] = stat.S_IMODE(path.stat().st_mode) == 0o600
    try:
        d = json.loads(path.read_text())
        out["json_ok"] = isinstance(d, dict)
        out["keys_present"] = out["json_ok"] and {"environment", "api_key_id", "private_key_pem"} <= set(d)
        if out["keys_present"]:
            out["environment"] = str(d.get("environment")).lower()
    except (OSError, ValueError):
        pass
    return out


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    h.update(p.read_bytes())
    return h.hexdigest()


def install_runtime(study_dir: Path, layout: Layout, collector_binary: Path | None = None) -> dict:
    """Copy ``src/`` (tfx + the pinned vendored archive modules) and the collector binary under ``~/MomentoArchive``."""
    layout.runtime.mkdir(parents=True, exist_ok=True)
    layout.logs.mkdir(parents=True, exist_ok=True)
    layout.archive_root.mkdir(parents=True, exist_ok=True)
    if layout.src.exists():
        shutil.rmtree(layout.src)
    shutil.copytree(study_dir / "src", layout.src, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    info = {"python": str(layout.python), "src_files": len(list(layout.src.rglob("*.py")))}
    if collector_binary is not None:
        layout.collector_bin.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(collector_binary, layout.collector_bin)
        layout.collector_bin.chmod(0o755)
        info["collector_sha256"] = sha256_file(layout.collector_bin)
    from . import freeze as FZ
    info["src_manifest"] = {k: v for k, v in FZ.manifest(study_dir).items() if k.startswith(("src/tfx/", "src/vendor/"))}
    (layout.runtime / "INSTALL.json").write_text(json.dumps(info, indent=1, sort_keys=True) + "\n")
    return info


def commands(layout: Layout, uid: int | None = None) -> list[list[str]]:
    uid = os.getuid() if uid is None else uid
    cmds = []
    for label in LABELS:
        cmds.append(["launchctl", "bootout", f"gui/{uid}/{label}"])
        cmds.append(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path(label, layout))])
        cmds.append(["launchctl", "enable", f"gui/{uid}/{label}"])
        cmds.append(["launchctl", "kickstart", "-k", f"gui/{uid}/{label}"])
    return cmds


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Plan / install the tennis collector launchd jobs (dry run unless --apply).")
    ap.add_argument("--secret", help="read-only archiver credential JSON (default ~/.kalshi/archiver.json)")
    ap.add_argument("--collector-binary", help="path to the built momento-tape binary")
    ap.add_argument("--subscription-mode", default="shared", choices=["shared", "per_game"])
    ap.add_argument("--apply", action="store_true", help="copy the runtime, write plists, run launchctl")
    a = ap.parse_args(argv)
    study = Path(__file__).resolve().parents[2]
    layout = default_layout(secret=a.secret)
    problems = desktop_violations(layout)
    sec = check_secret(layout.secret)
    print(json.dumps({"layout": {k: str(getattr(layout, k)) for k in ("base", "archive_root", "runtime", "logs", "collector_bin", "secret", "python")},
                      "desktop_violations": problems, "secret_check": sec}, indent=1))
    plans = {LABEL_COLLECTOR: collector_plist(layout, subscription_mode=a.subscription_mode), LABEL_AGENT: agent_plist(layout)}
    if not a.apply:
        for label, p in plans.items():
            print(f"\n--- {plist_path(label, layout)} (not written) ---\n{render(p).decode()}")
        print("\nWould run:\n" + "\n".join(" ".join(c) for c in commands(layout)))
        return 0 if not problems else 1
    if problems:
        print("refusing: paths under ~/Desktop cannot be read by launchd jobs", file=sys.stderr)
        return 1
    if not (sec["exists"] and sec["mode_0600"] and sec["keys_present"]):
        print(f"refusing: secret {layout.secret} missing / not 0600 / not the expected JSON shape: {sec}", file=sys.stderr)
        return 1
    if sec.get("environment") not in ("production", "prod"):
        print(f"refusing: the study archives PRODUCTION market data; secret environment is {sec.get('environment')!r}", file=sys.stderr)
        return 1
    bin_path = Path(a.collector_binary).expanduser() if a.collector_binary else None
    if bin_path is None and not layout.collector_bin.exists():
        print("refusing: no collector binary (build it with tools/build_collector.sh and pass --collector-binary)", file=sys.stderr)
        return 1
    info = install_runtime(study, layout, bin_path)
    (layout.home / "Library" / "LaunchAgents").mkdir(parents=True, exist_ok=True)
    for label, p in plans.items():
        plist_path(label, layout).write_bytes(render(p))
    for c in commands(layout):
        subprocess.run(c, check=False)
    print(json.dumps(info, indent=1)[:2000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
