"""Flat-file state: which SKUs we've already alerted on, per target.

Shape:
    {
      "seen": {"pennywise": ["sku1", ...], "art_the_clown": [...]},
      "last_run_at": "2026-06-12T19:00:00",
      "last_heartbeat_at": "2026-06-12T08:00:00"
    }

Writes are atomic (temp file + replace) so a crash mid-write can't corrupt it.
"""
from __future__ import annotations

import json
from pathlib import Path


def load(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(path)
