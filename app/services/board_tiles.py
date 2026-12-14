"""Board tiles a package declares (jarvis-server docs/PACKAGE-TILES.md P8).

The container harness runs the SDK's load-time check on each command's ``board_tiles`` and
lists what passed in its JSON output. Finalize keeps that list on the version (replacing any
``board_tiles`` an author wrote into the manifest) and the listing shows it.

The harness output passed through the package's own code, so it is checked again here: a
short list of short strings from closed sets, and each preview rebuilt
from known fields (``clean_preview``), never anything else.
"""
from __future__ import annotations

import json
import re
from typing import Any

_SHAPES = {"value", "list", "status"}
_SCOPES = {"household", "personal"}
_MAX_TILES = 20
_MAX_LEN = 80
_ICON = re.compile(r"^[a-z0-9-]{1,60}$")  # a MaterialCommunityIcons name


def _text(v: Any, limit: int) -> str | None:
    return v.strip() if isinstance(v, str) and 0 < len(v.strip()) <= limit else None


def _icon(v: Any) -> dict[str, str]:
    return {"icon": v} if isinstance(v, str) and _ICON.match(v) else {}


def clean_preview(raw: Any, shape: str) -> dict[str, Any] | None:
    """A tile's sample data (SDK 0.26.0 ``BoardTile.preview``), rebuilt from known fields of
    bounded length; None when it is missing, of another shape or lacks a required field.
    Buttons keep only their labels: the listing shows them, it never runs them."""
    if not isinstance(raw, dict) or raw.get("shape") != shape:
        return None
    out: dict[str, Any] = {"shape": shape}
    if shape == "value":
        value, label = _text(raw.get("value"), 20), _text(raw.get("label"), _MAX_LEN)
        if not value or not label:
            return None
        out |= {"value": value, "label": label, **_icon(raw.get("icon"))}
        if detail := _text(raw.get("detail"), 120):
            out["detail"] = detail
    elif shape == "list":
        rows = []
        for r in raw.get("rows") if isinstance(raw.get("rows"), list) else []:
            if isinstance(r, dict) and (title := _text(r.get("title"), _MAX_LEN)):
                row = {"title": title, **_icon(r.get("icon"))}
                if sub := _text(r.get("subtitle"), 120):
                    row["subtitle"] = sub
                rows.append(row)
        out["rows"] = rows[:5]
        more = raw.get("more")
        out["more"] = more if isinstance(more, int) and not isinstance(more, bool) and 0 <= more <= 9999 else 0
        if empty := _text(raw.get("empty"), _MAX_LEN):
            out["empty"] = empty
    else:
        title, status = _text(raw.get("title"), _MAX_LEN), _text(raw.get("status"), _MAX_LEN)
        if not title or not status:
            return None
        out |= {"title": title, "status": status, **_icon(raw.get("icon"))}
        p = raw.get("progress")
        if isinstance(p, (int, float)) and not isinstance(p, bool) and 0 <= p <= 1:
            out["progress"] = float(p)
    buttons = raw.get("buttons") if isinstance(raw.get("buttons"), list) else []
    out["buttons"] = [{"label": lb} for b in buttons[:2] if isinstance(b, dict) and (lb := _text(b.get("label"), 40))]
    return out


def clean_board_tiles(raw: Any) -> list[dict[str, Any]]:
    """The well-formed entries of a board-tiles list, at most 20; [] for anything else."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for t in raw:
        if not isinstance(t, dict):
            continue
        entry = {k: t.get(k) for k in ("command", "id", "title", "shape", "scope")}
        if not all(isinstance(v, str) and 0 < len(v.strip()) <= _MAX_LEN for v in entry.values()):
            continue
        if entry["shape"] not in _SHAPES or entry["scope"] not in _SCOPES:
            continue
        tile: dict[str, Any] = {k: v.strip() for k, v in entry.items()}
        if preview := clean_preview(t.get("preview"), tile["shape"]):
            tile["preview"] = preview
        out.append(tile)
        if len(out) == _MAX_TILES:
            break
    return out


def board_tiles_from_output(raw_output: str) -> list[dict[str, Any]]:
    """The board tiles in the harness's JSON output; [] when it has none or isn't JSON."""
    try:
        return clean_board_tiles(json.loads(raw_output).get("board_tiles"))
    except (ValueError, TypeError, AttributeError):
        return []
