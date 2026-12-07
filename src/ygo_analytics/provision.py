"""Build the pinned upstream runtime into a local directory."""

import argparse
import json
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

from .runtime import RuntimePaths, _find_library


def _run(*args: str | Path, cwd: Path | None = None) -> None:
    subprocess.run(args, cwd=cwd, check=True)


def _git_output(directory: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", directory, *args], text=True
    ).strip()


def _checkout(directory: Path, source: dict[str, str]) -> None:
    _run("git", "init", "--quiet", directory)
    _run("git", "remote", "add", "origin", source["url"], cwd=directory)
    _run("git", "fetch", "--depth=1", "origin", source["revision"], cwd=directory)
    _run("git", "checkout", "--quiet", "--detach", "FETCH_HEAD", cwd=directory)
    if _git_output(directory, "rev-parse", "HEAD") != source["revision"]:
        raise ValueError(f"Unexpected revision in {directory}")


def provision(root: Path, *, jobs: int = 2) -> RuntimePaths:
    """Provision an empty destination, or reuse a runtime with the same lock."""
    if jobs < 1:
        raise ValueError("Build jobs must be positive")
    root = root.resolve()
    lock_text = files("ygo_analytics").joinpath("upstream-lock.json").read_text(encoding="utf-8")
    lock = json.loads(lock_text)
    installed_lock = root / "upstream-lock.json"
    if installed_lock.is_file():
        if json.loads(installed_lock.read_text(encoding="utf-8")) == lock:
            return RuntimePaths.discover(root)
        raise ValueError(f"Runtime at {root} uses a different lock. Choose a new destination.")
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError(f"Runtime destination must be absent or empty: {root}")

    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".ygo-provision-", dir=root.parent) as temporary:
        staging = Path(temporary) / "runtime"
        staging.mkdir()
        core = staging / "ocgcore"
        for dependency in ("ocgcore", "card_scripts", "babel_cdb"):
            _checkout(staging / dependency, lock[dependency])

        gitlink = _git_output(core, "rev-parse", "HEAD:lua/src")
        lua_url = _git_output(core, "config", "-f", ".gitmodules", "submodule.lua/src.url")
        if (gitlink, lua_url) != (lock["lua"]["revision"], lock["lua"]["url"]):
            raise ValueError("The Lua submodule does not match the upstream lock")
        _run("git", "submodule", "update", "--init", "--depth=1", "--", "lua/src", cwd=core)
        if _git_output(core / "lua/src", "rev-parse", "HEAD") != gitlink:
            raise ValueError("Unexpected Lua checkout revision")

        build = Path(temporary) / "build"
        _run("meson", "setup", "--buildtype=release", "--default-library=shared", build, core)
        _run("meson", "compile", "-C", build, "-j", str(jobs))
        native = staging / "native"
        native.mkdir()
        shutil.copy2(_find_library(build), native)
        RuntimePaths.discover(staging)
        (staging / "upstream-lock.json").write_text(lock_text, encoding="utf-8")
        # Windows cannot rename over an existing directory. rmdir only removes an empty one.
        if root.is_dir():
            root.rmdir()
        staging.rename(root)

    return RuntimePaths.discover(root)


def main() -> None:
    parser = argparse.ArgumentParser(description="Provision the pinned local SDK runtime")
    parser.add_argument("root", type=Path, help="runtime directory")
    parser.add_argument("--jobs", type=int, default=2, help="parallel native build jobs")
    args = parser.parse_args()
    try:
        paths = provision(args.root, jobs=args.jobs)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Provisioning failed: {error}\n")
    print(f"OCGCore: {paths.library}\nDatabase: {paths.database}\nScripts: {paths.scripts}")
