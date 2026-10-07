"""Install the archive runtime outside ``~/Desktop`` so launchd can execute and read it.

Everything the services need is *copied* into ``Layout.runtime``: the collector binary
(copy-to-temp then atomic rename; an in-place overwrite of a running signed binary can get
it killed on Apple Silicon), a venv with the python dependencies, the package itself, the
config and the schemas. Nothing here touches the production bot or its paths.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .launchd import Layout

PKG_NAME = "momento_archive"
UV_CANDIDATES = (
    os.environ.get("MOMENTO_UV", ""),
    shutil.which("uv") or "",
    str(Path.home() / "Projects" / "kalshi-desk" / ".tools" / "uv" / "uv"),
)
PY_DEPS = ["pyarrow>=22,<23", "duckdb>=1.1,<2", "requests>=2.31"]


def repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def find_uv() -> str | None:
    for c in UV_CANDIDATES:
        if c and Path(c).exists():
            return c
    return None


def _run(cmd: list[str], cwd: Path | None = None, runner=subprocess.run) -> subprocess.CompletedProcess:
    return runner(cmd, cwd=cwd, capture_output=True, text=True, check=False)


def atomic_copy(src: Path, dst: Path, mode: int = 0o755) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.tmp.{os.getpid()}")
    shutil.copyfile(src, tmp)
    os.chmod(tmp, mode)
    os.replace(tmp, dst)


def tree_hash(path: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
        h.update(str(f.relative_to(path)).encode())
        h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


def sync_package(src_pkg_dir: Path, site_packages: Path) -> dict:
    """Copy the package into the venv's site-packages atomically (old copy kept as .old)."""
    dst = site_packages / PKG_NAME
    tmp = site_packages / f".{PKG_NAME}.new.{os.getpid()}"
    if tmp.exists():
        shutil.rmtree(tmp)
    shutil.copytree(src_pkg_dir, tmp, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    old = site_packages / f"{PKG_NAME}.old"
    if dst.exists():
        if old.exists():
            shutil.rmtree(old)
        os.replace(dst, old)
    os.replace(tmp, dst)
    return {"package": str(dst), "tree_sha256": tree_hash(dst)}


def venv_site_packages(venv: Path) -> Path:
    cands = sorted((venv / "lib").glob("python3*/site-packages"))
    if not cands:
        raise RuntimeError(f"no site-packages under {venv}")
    return cands[0]


def ensure_venv(layout: Layout, *, allow_network: bool = False, runner=subprocess.run) -> dict:
    venv = layout.runtime / "venv"
    uv = find_uv()
    steps: list[dict] = []
    if not (venv / "bin" / "python").exists():
        if uv is None:
            raise RuntimeError("uv not found (set MOMENTO_UV) and no venv present")
        py = sys.executable if sys.version_info >= (3, 14) else "/opt/homebrew/bin/python3"
        r = _run([uv, "venv", "--python", py, str(venv)], runner=runner)
        steps.append({"step": "uv venv", "rc": r.returncode, "err": r.stderr[-300:]})
        if r.returncode != 0:
            raise RuntimeError("uv venv failed: " + r.stderr[-300:])
    vpy = str(venv / "bin" / "python")
    have = _run([vpy, "-c", "import pyarrow, duckdb, requests"], runner=runner)
    if have.returncode != 0:
        base = [uv, "pip", "install", "--python", vpy]
        r = _run(base + ["--offline"] + PY_DEPS, runner=runner)
        steps.append({"step": "uv pip install --offline", "rc": r.returncode, "err": r.stderr[-300:]})
        if r.returncode != 0:
            seed_src = repo_root() / "ROLLER" / ".venv"
            if seed_src.exists():
                copied = seed_from_venv(seed_src, venv_site_packages(venv))
                chk = _run([vpy, "-c", "import pyarrow, pyarrow.parquet, duckdb, requests"], runner=runner)
                steps.append({"step": "seed from ROLLER venv (no network)", "copied": copied,
                              "rc": chk.returncode, "err": chk.stderr[-300:]})
                if chk.returncode == 0:
                    return {"venv": str(venv), "steps": steps}
            if not allow_network:
                raise RuntimeError("offline dependency install failed and network not allowed: " + r.stderr[-300:])
            r = _run(base + PY_DEPS, runner=runner)
            steps.append({"step": "uv pip install (network)", "rc": r.returncode, "err": r.stderr[-300:]})
            if r.returncode != 0:
                raise RuntimeError("dependency install failed: " + r.stderr[-300:])
    return {"venv": str(venv), "steps": steps}


SEED_PACKAGES = ("pyarrow", "duckdb", "_duckdb", "requests", "urllib3", "certifi", "idna",
                 "charset_normalizer")


def seed_from_venv(src_venv: Path, dst_site: Path, names=SEED_PACKAGES) -> list[str]:
    """Copy already-installed, relocatable wheels (and their dist-info) from another venv that
    uses the same interpreter. This is the no-network fallback when the uv cache cannot satisfy
    the pinned versions. Read-only on the source."""
    src_site = venv_site_packages(src_venv)
    copied: list[str] = []
    for name in names:
        for entry in list(src_site.glob(name)) + list(src_site.glob(f"{name}-*.dist-info")) \
                + list(src_site.glob(f"{name}.cpython-*.so")):
            dst = dst_site / entry.name
            if dst.exists():
                continue
            if entry.is_dir():
                shutil.copytree(entry, dst, symlinks=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy2(entry, dst)
            copied.append(entry.name)
    return copied


def build_collector(repo: Path, *, runner=subprocess.run) -> Path:
    cdir = repo / "research" / "kalshi_archive" / "collector"
    r = _run(["cargo", "build", "--release", "--offline"], cwd=cdir, runner=runner)
    if r.returncode != 0:
        raise RuntimeError("collector build failed:\n" + r.stderr[-1500:])
    return cdir / "target" / "release" / "momento-tape"


def install_runtime(layout: Layout, *, repo: Path | None = None, build: bool = True,
                    allow_network: bool = False, runner=subprocess.run) -> dict:
    repo = repo or repo_root()
    report: dict = {"started": time.time()}
    for d in (layout.runtime / "bin", layout.runtime / "config", layout.runtime / "schemas",
              layout.logs, layout.archive_root):
        d.mkdir(parents=True, exist_ok=True)
    for sub in ("tape", "registry", "health", "alerts", "games", "index", "cache"):
        (layout.archive_root / sub).mkdir(parents=True, exist_ok=True)
    if build:
        binary = build_collector(repo, runner=runner)
        atomic_copy(binary, layout.collector_bin)
        report["collector_sha256"] = hashlib.sha256(layout.collector_bin.read_bytes()).hexdigest()
    report["venv"] = ensure_venv(layout, allow_network=allow_network, runner=runner)
    pkg = repo / "research" / "kalshi_archive" / "python" / PKG_NAME
    report["package"] = sync_package(pkg, venv_site_packages(layout.runtime / "venv"))
    cfg_example = repo / "research" / "kalshi_archive" / "config" / "archive.toml.example"
    if cfg_example.exists() and not layout.config.exists():
        shutil.copyfile(cfg_example, layout.config)
        report["config"] = "created from example"
    else:
        report["config"] = "kept existing" if layout.config.exists() else "example missing"
    for f in (repo / "research" / "kalshi_archive" / "schemas").glob("*.md"):
        shutil.copyfile(f, layout.runtime / "schemas" / f.name)
    head = _run(["git", "rev-parse", "HEAD"], cwd=repo, runner=runner).stdout.strip()
    (layout.runtime / "VERSION.json").write_text(json.dumps({
        "git_head": head, "installed_at": time.time(),
        "collector_sha256": report.get("collector_sha256"),
        "package_tree_sha256": report["package"]["tree_sha256"]}, indent=2) + "\n")
    report["finished"] = time.time()
    return report
