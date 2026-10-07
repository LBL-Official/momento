"""launchd rendering, Desktop-path guard, install dry-run and runtime sync."""

from __future__ import annotations

import plistlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from momento_archive import launchd as L
from momento_archive import runtime as R


def layout(tmp_path: Path) -> L.Layout:
    return L.Layout(tmp_path / "runtime", tmp_path / "2026-27", tmp_path / "logs", tmp_path / "archiver.json")


def make_runtime(lo: L.Layout) -> None:
    for p in (lo.collector_bin, lo.python, lo.config):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    lo.secret.parent.mkdir(parents=True, exist_ok=True)
    lo.secret.write_text("{}")


def test_plists_have_throttle_keepalive_and_no_desktop(tmp_path):
    lo = layout(tmp_path)
    for plist in (L.collector_plist(lo), L.agent_plist(lo)):
        data = plistlib.loads(L.render(plist))
        assert data["KeepAlive"] and data["RunAtLoad"] is True
        assert data["ThrottleInterval"] >= 30
        assert data["ExitTimeOut"] >= 30
        assert "/opt/homebrew/bin" in data["EnvironmentVariables"]["PATH"]
        assert data["EnvironmentVariables"]["PYTHONUNBUFFERED"] == "1"
        assert "Desktop" not in " ".join(data["ProgramArguments"] + [data["WorkingDirectory"]])
    col = L.collector_plist(lo)["ProgramArguments"]
    assert col[1] == "run" and "--secret" in col and "--recovery-start" in col
    assert L.agent_plist(lo)["ProgramArguments"][1:3] == ["-m", "momento_archive.agent"]


def test_desktop_paths_are_rejected(tmp_path):
    home = tmp_path / "home"
    lo = L.Layout(home / "Desktop" / "x" / "runtime", home / "MomentoArchive" / "2026-27",
                  home / "MomentoArchive" / "logs", home / ".kalshi" / "archiver.json")
    assert any("runtime" in v for v in L.desktop_path_violations(lo, home))
    make_runtime(lo)
    with pytest.raises(RuntimeError, match="Desktop"):
        L.install(lo, home=home)
    assert not (home / "Library" / "LaunchAgents").exists()


def test_install_dry_run_writes_plists_but_runs_nothing(tmp_path):
    home = tmp_path / "home"
    lo = layout(tmp_path)
    make_runtime(lo)
    calls = []
    out = L.install(lo, apply=False, home=home, runner=lambda *a, **k: calls.append(a))
    assert calls == [] and out["applied"] is False
    for label in L.LABELS:
        assert (home / "Library" / "LaunchAgents" / f"{label}.plist").exists()
    assert any(c[1] == "bootstrap" for c in out["commands"])


def test_install_apply_runs_launchctl_and_backs_up(tmp_path):
    home = tmp_path / "home"
    lo = layout(tmp_path)
    make_runtime(lo)
    L.install(lo, apply=False, home=home)
    seen = []

    def runner(cmd, **kw):
        seen.append(cmd)
        return SimpleNamespace(returncode=0 if cmd[1] != "bootout" else 113, stderr="", stdout="")

    out = L.install(lo, apply=True, home=home, runner=runner)
    assert all(r["ok"] for r in out["results"])
    assert any(c[:2] == ["launchctl", "kickstart"] for c in seen)
    baks = list((home / "Library" / "LaunchAgents").glob("*.bak.*"))
    assert len(baks) == 2


def test_collector_is_gated_on_the_key_file_not_refused(tmp_path):
    lo = layout(tmp_path)
    make_runtime(lo)
    lo.secret.unlink()
    out = L.install(lo, home=tmp_path / "home")
    assert out["collector_waiting_for_credential"] is True
    data = plistlib.loads((tmp_path / "home" / "Library" / "LaunchAgents" / f"{L.LABEL_COLLECTOR}.plist").read_bytes())
    assert data["KeepAlive"] == {"PathState": {str(lo.secret): True}}
    # the agent keeps running unconditionally
    agent = plistlib.loads((tmp_path / "home" / "Library" / "LaunchAgents" / f"{L.LABEL_AGENT}.plist").read_bytes())
    assert agent["KeepAlive"] is True
    lo.secret.write_text("{}")
    assert L.install(lo, home=tmp_path / "home")["collector_waiting_for_credential"] is False


def test_install_requires_runtime(tmp_path):
    with pytest.raises(RuntimeError, match="runtime not installed"):
        L.install(layout(tmp_path), home=tmp_path / "home")


def test_status_parses_launchctl_list():
    out = "123\t0\tcom.momento.archive.collector\n-\t126\tcom.momento.archive.agent\n9\t0\tother\n"
    st = L.status(runner=lambda *a, **k: SimpleNamespace(stdout=out, returncode=0))
    assert st[L.LABEL_COLLECTOR] == {"pid": 123, "last_exit": 0}
    assert st[L.LABEL_AGENT] == {"pid": None, "last_exit": 126}


def test_sync_package_is_atomic_and_keeps_old(tmp_path):
    src = tmp_path / "src" / "momento_archive"
    src.mkdir(parents=True)
    (src / "a.py").write_text("v1")
    site = tmp_path / "site"
    site.mkdir()
    r1 = R.sync_package(src, site)
    (src / "a.py").write_text("v2")
    r2 = R.sync_package(src, site)
    assert (site / "momento_archive" / "a.py").read_text() == "v2"
    assert (site / "momento_archive.old" / "a.py").read_text() == "v1"
    assert r1["tree_sha256"] != r2["tree_sha256"]


def test_atomic_copy_replaces_running_binary_by_rename(tmp_path):
    src = tmp_path / "new"
    src.write_text("new")
    dst = tmp_path / "bin" / "momento-tape"
    dst.parent.mkdir()
    dst.write_text("old")
    held = open(dst, "rb")               # a "running" process holds the old inode
    R.atomic_copy(src, dst)
    assert dst.read_text() == "new" and held.read() == b"old"
    held.close()
