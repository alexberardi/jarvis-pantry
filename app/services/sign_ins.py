"""Account sign-ins a package declares (``sign_ins`` in jarvis_package.yaml).

After a Google or Microsoft sign-in, Jarvis offers the packages tied to that account. The SDK
validates the field; the Pantry only keeps the well-formed entries and drops the rest silently,
so a malformed entry never fails a submission.
"""
from __future__ import annotations

from typing import Any

PROVIDERS = {"google", "microsoft"}


def clean_sign_ins(raw: Any) -> list[dict[str, Any]]:
    """``[{provider, setting?: {key, value}}]`` with only known providers and well-formed settings."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict) or entry.get("provider") not in PROVIDERS:
            continue
        item: dict[str, Any] = {"provider": entry["provider"]}
        setting = entry.get("setting")
        if (
            isinstance(setting, dict)
            and isinstance(setting.get("key"), str)
            and isinstance(setting.get("value"), (str, int, float, bool))
        ):
            item["setting"] = {"key": setting["key"], "value": setting["value"]}
        out.append(item)
    return out
