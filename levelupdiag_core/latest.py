"""Publish a last-run pointer and a complete compatibility view.

Use latest.json to locate the immutable run. The directory view is for existing
readers. A directory swap can briefly hide it, so never use it for verification.
"""
from contextlib import contextmanager
import filecmp
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import uuid

from .util import read_json, write_json


@contextmanager
def _publisher(control):
    """Serialize the short swap across processes. Closing releases the lock."""
    with (control / ".latest.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def _is_copy(folder, run, levels):
    """Only discard a prior view if every file is still available in runs/."""
    if not run.is_dir() or run.is_symlink():
        return False
    allowed = {Path("summary.json"), Path("levels")}
    for row in levels:
        lid = row["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", lid):
            return False
        for parent in (Path("levels") / lid, Path(lid)):
            allowed.update((parent, parent / "result.json"))
    for item in folder.rglob("*"):
        if item.relative_to(folder) not in allowed:
            return False
        if item.is_symlink() or getattr(item, "is_junction", lambda: False)():
            return False
        if item.is_dir():
            continue
        relative = item.relative_to(folder)
        if len(relative.parts) == 2 and item.name == "result.json":
            relative = Path("levels") / relative
        original = run / relative
        if not item.is_file() or not original.is_file() or not filecmp.cmp(item, original, shallow=False):
            return False
    return True


def _retire(folder, control):
    # Preserve mixed legacy caches, missing runs and unrecognized content.
    try:
        old = read_json(folder / "summary.json")
        run_id = old["run_id"]
        if (re.fullmatch(r"[A-Za-z0-9_-]+", run_id)
                and _is_copy(folder, control / "runs" / run_id, old["levels"])):
            shutil.rmtree(folder)
    except (OSError, ValueError, KeyError, TypeError):
        pass


def latest_summary(control):
    """Read one committed pointer, with a fallback for pre-pointer reports."""
    pointer = control / "latest.json"
    legacy = control / "latest" / "summary.json"
    if pointer.is_symlink():
        raise ValueError("Unexpected latest pointer link")
    old = not pointer.exists()
    if old and not legacy.exists():
        return legacy
    data = read_json(legacy if old else pointer)
    run_id = data["run_id"]
    if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
        raise ValueError("Invalid campaign identifier")
    relative = f"runs/{run_id}/summary.json"
    original = control / relative
    if (not old and data.get("summary") != relative) or original.resolve() != control.resolve() / relative:
        raise ValueError("Unexpected campaign summary path")
    summary = read_json(original)
    if summary["run_id"] != run_id or summary["verdict"] != data["verdict"]:
        raise ValueError("Pointer and campaign disagree")
    return original


def publish_latest(control, run_root, summary):
    run_id = summary["run_id"]
    if (not re.fullmatch(r"[A-Za-z0-9_-]+", run_id) or run_root != control / "runs" / run_id
            or read_json(run_root / "summary.json") != summary):
        raise ValueError("Unexpected run directory")
    levels = [row["id"] for row in summary["levels"]]
    if not levels or len(set(levels)) != len(levels) or levels != summary["expected_levels"]:
        raise ValueError("Incomplete or duplicated campaign levels")
    latest = control / "latest"
    previous = control / (".latest-previous-" + uuid.uuid4().hex)
    with TemporaryDirectory(dir=control, prefix=".latest-stage-") as folder:
        stage = Path(folder)
        view = stage / "view"
        view.mkdir()
        for row in summary["levels"]:
            level = row["id"]
            rel = Path("levels") / level / "result.json"
            if not re.fullmatch(r"[A-Za-z0-9_-]+", level) or Path(row["result"]) != rel:
                raise ValueError("Invalid level path")
            source = run_root / rel
            data = read_json(source)
            if (data["run_id"], data["level_id"], data["verdict"]) != (run_id, level, row["verdict"]):
                raise ValueError("Result does not match the completed campaign")
            for dest in (view / rel, view / level / "result.json"):
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
        shutil.copy2(run_root / "summary.json", view / "summary.json")
        write_json(stage / "pointer.json", {"run_id": run_id, "summary": f"runs/{run_id}/summary.json",
                                            "verdict": summary["verdict"]})
        with _publisher(control):
            if latest.is_symlink() or getattr(latest, "is_junction", lambda: False)():
                raise ValueError("Unexpected latest link")
            if latest.exists():
                if not latest.is_dir():
                    raise ValueError("Expected a latest directory")
                latest.rename(previous)
            try:
                view.rename(latest)
                os.replace(stage / "pointer.json", control / "latest.json")
            except BaseException:
                if not view.exists():
                    latest.rename(view)
                if previous.exists():
                    previous.rename(latest)
                raise
    if previous.exists():
        _retire(previous, control)
