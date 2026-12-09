"""Archive dsh lineage sessions so a LoopX Turn can start clean.

Why this exists (measured 2026-12-07):
  dsh keys a session by lineage: ``dsh-lineage-v1-<sha256(goal,agent,todo)>``.
  LoopX 2.4.1 only binds a session when `_dsh_session_profile()` returns a
  digest, but its version gate is hard-coded to ``{"0.2.2rc2"}`` while the
  pinned SDK is ``0.1.5rc1`` -> the digest is always None -> every Turn is
  ``start_new`` -> the second attempt on the same Turn hits
  ``JsonRpcError: session "..." already exists`` and surfaces as
  ``host_failure: unknown``.

  Real session storage is ``~/.dsh/sessions/<workspace-slug>/<session-id>/``
  (a directory per session). ``~/.dsh/storages/session_projcache`` is a stale
  cache and is *not* what dsh checks, so cleaning it changes nothing.

Usage:
  python scripts/dsh_session_reset.py                 # archive every lineage session
  python scripts/dsh_session_reset.py --dry-run
  python scripts/dsh_session_reset.py --keep-recent 0
"""
from __future__ import annotations

import argparse
import os
import shutil
import time
from pathlib import Path


def dsh_home() -> Path:
    env = os.environ.get("DSH_HOME", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".dsh"


def lineage_sessions(home: Path):
    root = home / "sessions"
    if not root.is_dir():
        return []
    out = []
    for workspace in root.iterdir():
        if not workspace.is_dir():
            continue
        out.extend(sorted(p for p in workspace.iterdir() if p.name.startswith("dsh-lineage-v1-")))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsh-home", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-recent", type=int, default=0,
                    help="keep the N most recently modified sessions")
    a = ap.parse_args()

    home = Path(a.dsh_home).expanduser() if a.dsh_home else dsh_home()
    sessions = lineage_sessions(home)
    if a.keep_recent > 0 and sessions:
        sessions.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        sessions = sessions[a.keep_recent:]
    if not sessions:
        print("no lineage sessions to archive")
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = home / "_archive_sessions" / f"reset-{stamp}"
    print(f"dsh_home={home}")
    print(f"archive_dir={dest}")
    for p in sessions:
        print(("would archive " if a.dry_run else "archiving ") + p.name)
    if a.dry_run:
        return 0
    dest.mkdir(parents=True, exist_ok=True)
    moved = 0
    for p in sessions:
        target = dest / p.name
        n = 1
        while target.exists():
            target = dest / f"{p.name}.{n}"
            n += 1
        shutil.move(str(p), str(target))
        moved += 1
    print(f"archived={moved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
