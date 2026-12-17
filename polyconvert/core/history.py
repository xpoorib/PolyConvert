"""Local conversion history (JSONL, append-only).

Stored under ``$POLYCONVERT_HOME`` if set, else ``~/.polyconvert``.
Never contains source code — only metadata (paths, languages, scores,
counts), so history stays safe to share.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import List, Optional


def home_dir() -> Path:
    override = os.environ.get("POLYCONVERT_HOME")
    base = Path(override) if override else Path.home() / ".polyconvert"
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError:
        base = Path.cwd() / ".polyconvert"
        base.mkdir(parents=True, exist_ok=True)
    return base


def history_path() -> Path:
    return home_dir() / "history.jsonl"


def record(entry: dict) -> None:
    entry = dict(entry)
    entry.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    try:
        with open(history_path(), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass  # history must never break a conversion


def load(limit: Optional[int] = None) -> List[dict]:
    path = history_path()
    if not path.exists():
        return []
    entries: List[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    if limit is not None:
        entries = entries[-limit:]
    return entries


def clear() -> None:
    try:
        history_path().unlink(missing_ok=True)
    except OSError:
        pass


def format_entries(entries: List[dict]) -> str:
    if not entries:
        return "no conversion history"
    lines = []
    for e in reversed(entries):
        status = "ok" if e.get("success", True) else "failed"
        lines.append(
            f"{e.get('ts', '?')}  {e.get('source', '?'):>12} -> {e.get('target', '?'):<12} "
            f"score={e.get('score', '-'):>3}  {status:>6}  "
            f"{e.get('input', '?')} -> {e.get('output', '?')}"
        )
    return "\n".join(lines)
