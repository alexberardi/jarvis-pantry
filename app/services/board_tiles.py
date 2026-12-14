"""Board tiles a package declares (jarvis-server docs/PACKAGE-TILES.md P8).

The container harness runs the SDK's load-time check on each command's ``board_tiles`` and
lists what passed in its JSON output. Finalize keeps that list on the version (replacing any
``board_tiles`` an author wrote into the manifest) and the listing shows it.

The harness output passed through the package's own code, so it is checked again here: a
short list of short strings from closed sets, never anything else.
"""
from __future__ import annotations

import json
from typing import Any

_SHAPES = {"value", "list", "status"}
_SCOPES = {"household", "personal"}
_MAX_TILES = 20
_MAX_LEN = 80


def clean_board_tiles(raw: Any) -> list[dict[str, str]]:
    """The well-formed entries of a board-tiles list, at most 20; [] for anything else."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    for t in raw:
        if not isinstance(t, dict):
            continue
        entry = {k: t.get(k) for k in ("command", "id", "title", "shape", "scope")}
        if not all(isinstance(v, str) and 0 < len(v.strip()) <= _MAX_LEN for v in entry.values()):
            continue
        if entry["shape"] not in _SHAPES or entry["scope"] not in _SCOPES:
            continue
        out.append({k: v.strip() for k, v in entry.items()})
        if len(out) == _MAX_TILES:
            break
    return out


def board_tiles_from_output(raw_output: str) -> list[dict[str, str]]:
    """The board tiles in the harness's JSON output; [] when it has none or isn't JSON."""
    try:
        return clean_board_tiles(json.loads(raw_output).get("board_tiles"))
    except (ValueError, TypeError, AttributeError):
        return []
