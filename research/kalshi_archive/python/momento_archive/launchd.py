"""launchd agent rendering/installation for the archive (macOS host).

Hard-won constraint: a process launched by launchd cannot read files under ``~/Desktop``
(macOS privacy: the Auto Roller agents have exited 126 "Operation not permitted" every
night since Sep 12). Therefore every path an archive agent execs or reads lives under the
runtime directory (default ``~/MomentoArchive/runtime``), never under the repo checkout.

Rendering is pure and unit tested. Installation shells out to ``launchctl`` only when
``apply=True``; the default is a dry run that returns the commands it would run.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

LABEL_COLLECTOR = "com.momento.archive.collector"
LABEL_AGENT = "com.momento.archive.agent"
LABELS = (LABEL_COLLECTOR, LABEL_AGENT)

DEFAULT_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"
THROTTLE_S = 30        # a missing key / 401 must not re-authenticate every 10 s
EXIT_TIMEOUT_S = 40    # time to flush and seal tapes on SIGTERM


@dataclass(frozen=True)
class Layout:
    runtime: Path          # ~/MomentoArchive/runtime
    archive_root: Path     # ~/MomentoArchive/2026-27
    logs: Path             # ~/MomentoArchive/logs
    secret: Path           # ~/.kalshi/archiver.json (never read by this module)

    @property
    def collector_bin(self) -> Path:
        return self.runtime / "bin" / "momento-tape"

    @property
    def python(self) -> Path:
        return self.runtime / "venv" / "bin" / "python"

    @property
    def config(self) -> Path:
        return self.runtime / "config" / "archive.toml"


def default_layout(home: Path | None = None) -> Layout:
    home = home or Path.home()
    base = home / "MomentoArchive"
    return Layout(base / "runtime", base / "2026-27", base / "logs", home / ".kalshi" / "archiver.json")


def _env(layout: Layout) -> dict:
    return {"PATH": DEFAULT_PATH, "HOME": str(Path.home()), "PYTHONUNBUFFERED": "1",
            "MOMENTO_ARCHIVE_ROOT": str(layout.archive_root), "RUST_BACKTRACE": "1"}


def collector_plist(layout: Layout, *, recovery_start: str = "get_snapshot",
                    subscription_mode: str = "shared") -> dict:
    return {
        "Label": LABEL_COLLECTOR,
        "ProgramArguments": [
            str(layout.collector_bin), "run", "--root", str(layout.archive_root),
            "--secret", str(layout.secret), "--recovery-start", recovery_start,
            "--subscription-mode", subscription_mode,
        ],
        "EnvironmentVariables": _env(layout),
        "WorkingDirectory": str(layout.runtime),
        "RunAtLoad": True,
        # Gate on the credential file: launchd runs the collector only while the key exists
        # and restarts it if it dies. Without the file it simply waits (no crash loop), and it
        # starts by itself within seconds of the file appearing.
        "KeepAlive": {"PathState": {str(layout.secret): True}},
        "ThrottleInterval": THROTTLE_S,
        "ExitTimeOut": EXIT_TIMEOUT_S,
        "StandardOutPath": str(layout.logs / "collector.log"),
        "StandardErrorPath": str(layout.logs / "collector.log"),
        "ProcessType": "Standard",
    }


def agent_plist(layout: Layout) -> dict:
    return {
        "Label": LABEL_AGENT,
        "ProgramArguments": [
            str(layout.python), "-m", "momento_archive.agent",
            "--root", str(layout.archive_root), "--config", str(layout.config),
        ],
        "EnvironmentVariables": _env(layout),
        "WorkingDirectory": str(layout.runtime),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": THROTTLE_S,
        "ExitTimeOut": EXIT_TIMEOUT_S,
        "StandardOutPath": str(layout.logs / "agent.log"),
        "StandardErrorPath": str(layout.logs / "agent.log"),
        "ProcessType": "Standard",
    }


def render(plist: dict) -> bytes:
    return plistlib.dumps(plist, sort_keys=True)


def agents_dir(home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "LaunchAgents"


def plist_path(label: str, home: Path | None = None) -> Path:
    return agents_dir(home) / f"{label}.plist"


def _under(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def desktop_path_violations(layout: Layout, home: Path | None = None) -> list[str]:
    """Every path an agent execs/reads/writes must be outside ~/Desktop (TCC)."""
    desktop = (home or Path.home()) / "Desktop"
    bad = []
    for name, p in (("runtime", layout.runtime), ("archive_root", layout.archive_root),
                    ("logs", layout.logs), ("secret", layout.secret)):
        if _under(p, desktop):
            bad.append(f"{name}={p}")
    return bad


def commands(layout: Layout, *, uid: int | None = None, home: Path | None = None) -> list[list[str]]:
    uid = os.getuid() if uid is None else uid
    cmds: list[list[str]] = []
    for label in LABELS:
        cmds.append(["launchctl", "bootout", f"gui/{uid}/{label}"])
        cmds.append(["launchctl", "bootstrap", f"gui/{uid}", str(plist_path(label, home))])
        cmds.append(["launchctl", "enable", f"gui/{uid}/{label}"])
        # A forced start of the collector without its credential would only exit 78. launchd
        # starts it by itself (KeepAlive/PathState) once the key file exists.
        if label == LABEL_COLLECTOR and not layout.secret.exists():
            continue
        cmds.append(["launchctl", "kickstart", "-k", f"gui/{uid}/{label}"])
    return cmds


def install(layout: Layout, *, apply: bool = False, home: Path | None = None,
            recovery_start: str = "get_snapshot", subscription_mode: str = "shared",
            labels: tuple[str, ...] = LABELS, runner=subprocess.run) -> dict:
    """Write both plists (backing up any existing one) and, if ``apply``, load them.

    The collector job is gated on the credential file with launchd ``KeepAlive/PathState``:
    it is loaded now but only runs while the file exists. This module only tests existence of
    the file for the report; it never reads the key.
    """
    problems = desktop_path_violations(layout, home)
    if problems:
        raise RuntimeError("archive paths under ~/Desktop would fail under launchd: " + ", ".join(problems))
    missing = [str(p) for p in (layout.collector_bin, layout.python, layout.config) if not p.exists()]
    if missing:
        raise RuntimeError("runtime not installed, missing: " + ", ".join(missing))
    layout.logs.mkdir(parents=True, exist_ok=True)
    agents_dir(home).mkdir(parents=True, exist_ok=True)
    plists = {LABEL_COLLECTOR: collector_plist(layout, recovery_start=recovery_start,
                                               subscription_mode=subscription_mode),
              LABEL_AGENT: agent_plist(layout)}
    written: dict[str, str] = {}
    for label in labels:
        dest = plist_path(label, home)
        if dest.exists():
            shutil.copy2(dest, dest.with_name(f"{dest.name}.bak.{int(time.time())}"))
        dest.write_bytes(render(plists[label]))
        written[label] = str(dest)
    cmds = [c for c in commands(layout, home=home) if any(l in c[-1] or l in " ".join(c) for l in labels)]
    results: list[dict] = []
    if apply:
        for c in cmds:
            r = runner(c, capture_output=True, text=True, check=False)
            ignore = c[1] == "bootout"   # not-loaded is fine
            if c[1] == "bootout":
                time.sleep(1.5)          # bootout is asynchronous; bootstrapping too early fails with rc 5/37
            results.append({"cmd": c, "rc": r.returncode, "stderr": (r.stderr or "").strip()[:300],
                            "ok": r.returncode == 0 or ignore})
    return {"written": written, "commands": cmds, "applied": apply, "results": results,
            "collector_waiting_for_credential": LABEL_COLLECTOR in labels and not layout.secret.exists()}


def uninstall(*, apply: bool = False, home: Path | None = None, runner=subprocess.run) -> dict:
    uid = os.getuid()
    cmds = [["launchctl", "bootout", f"gui/{uid}/{l}"] for l in LABELS]
    results = []
    if apply:
        for c in cmds:
            r = runner(c, capture_output=True, text=True, check=False)
            results.append({"cmd": c, "rc": r.returncode})
        for l in LABELS:
            p = plist_path(l, home)
            if p.exists():
                p.rename(p.with_name(p.name + f".removed.{int(time.time())}"))
    return {"commands": cmds, "applied": apply, "results": results}


def status(*, runner=subprocess.run) -> dict:
    out = runner(["launchctl", "list"], capture_output=True, text=True, check=False).stdout
    rows = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[2] in LABELS:
            pid, rc, label = parts
            rows[label] = {"pid": None if pid == "-" else int(pid), "last_exit": int(rc)}
    return {l: rows.get(l, {"pid": None, "last_exit": None, "loaded": False}) for l in LABELS}
