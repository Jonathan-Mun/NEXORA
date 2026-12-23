"""Contrôle réel du volume système avec démute et vérification par relecture (wpctl / pactl / amixer)."""
from __future__ import annotations

import re
import shutil
import subprocess
from typing import Any


def _parse_wpctl_volume(output: str) -> tuple[int | None, bool]:
    muted = "[MUTED]" in (output or "")
    m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", output or "")
    if not m:
        return None, muted
    return round(float(m.group(1)) * 100), muted


def _parse_pactl_volume(output: str) -> int | None:
    m = re.search(r"(\d+)\s*%", output or "")
    return int(m.group(1)) if m else None


def _parse_amixer_volume(output: str) -> tuple[int | None, bool]:
    m = re.search(r"\[(\d+)%\]", output or "")
    muted = "[off]" in (output or "").lower()
    return (int(m.group(1)) if m else None), muted


def _try_wpctl(pct: int) -> dict[str, Any] | None:
    if not shutil.which("wpctl"):
        return None
    if pct > 0:
        subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"], capture_output=True, text=True, timeout=5)
    p_set = subprocess.run(
        ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{pct / 100:.2f}"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if p_set.returncode != 0:
        p_set = subprocess.run(
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{pct / 100:.2f}"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    if p_set.returncode != 0:
        return {"ok": False, "tool": "wpctl", "error": (p_set.stderr or p_set.stdout).strip()[:200]}
    p_get = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True, timeout=5)
    actual, muted = _parse_wpctl_volume(p_get.stdout if p_get.returncode == 0 else "")
    verified = actual is not None and abs(actual - pct) <= 2 and (pct == 0 or not muted)
    return {
        "ok": True,
        "tool": "wpctl",
        "actual_volume": actual,
        "muted": muted,
        "verified": verified,
        "raw": p_get.stdout.strip()[:120],
    }


def _try_pactl(pct: int) -> dict[str, Any] | None:
    if not shutil.which("pactl"):
        return None
    if pct > 0:
        subprocess.run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"], capture_output=True, text=True, timeout=5)
    p_set = subprocess.run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"], capture_output=True, text=True, timeout=5)
    if p_set.returncode != 0:
        return {"ok": False, "tool": "pactl", "error": (p_set.stderr or p_set.stdout).strip()[:200]}
    p_get = subprocess.run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"], capture_output=True, text=True, timeout=5)
    p_mute = subprocess.run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"], capture_output=True, text=True, timeout=5)
    actual = _parse_pactl_volume(p_get.stdout if p_get.returncode == 0 else "")
    muted = "yes" in (p_mute.stdout or "").lower()
    verified = actual is not None and abs(actual - pct) <= 2 and (pct == 0 or not muted)
    return {
        "ok": True,
        "tool": "pactl",
        "actual_volume": actual,
        "muted": muted,
        "verified": verified,
        "raw": p_get.stdout.strip()[:120],
    }


def _try_amixer(pct: int) -> dict[str, Any] | None:
    if not shutil.which("amixer"):
        return None
    if pct > 0:
        subprocess.run(["amixer", "sset", "Master", "unmute"], capture_output=True, text=True, timeout=5)
    p_set = subprocess.run(["amixer", "sset", "Master", f"{pct}%"], capture_output=True, text=True, timeout=5)
    if p_set.returncode != 0:
        return {"ok": False, "tool": "amixer", "error": (p_set.stderr or p_set.stdout).strip()[:200]}
    p_get = subprocess.run(["amixer", "get", "Master"], capture_output=True, text=True, timeout=5)
    actual, muted = _parse_amixer_volume(p_get.stdout if p_get.returncode == 0 else "")
    verified = actual is not None and abs(actual - pct) <= 2 and (pct == 0 or not muted)
    return {
        "ok": True,
        "tool": "amixer",
        "actual_volume": actual,
        "muted": muted,
        "verified": verified,
        "raw": p_get.stdout.strip()[:120],
    }


def set_volume(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        pct = max(0, min(100, int(params.get("percent", 50))))
    except (TypeError, ValueError):
        return {"ok": False, "data": {}, "verified": False, "error": "Pourcentage invalide", "recoverable": False}
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "volume": pct, "actual_volume": pct, "muted": False}, "verified": True, "error": None, "recoverable": False}

    errors: list[str] = []
    last_partial: dict[str, Any] | None = None
    for backend in (_try_wpctl, _try_pactl, _try_amixer):
        res = backend(pct)
        if res is None:
            continue
        if res.get("ok") and res.get("verified"):
            return {
                "ok": True,
                "data": {
                    "volume": pct,
                    "actual_volume": res.get("actual_volume"),
                    "muted": res.get("muted", False),
                    "tool": res["tool"],
                },
                "verified": True,
                "error": None,
                "recoverable": False,
            }
        if res.get("ok"):
            last_partial = res
            errors.append(f"{res['tool']}: relu={res.get('actual_volume')}% muted={res.get('muted')}")
        else:
            errors.append(f"{res['tool']}: {res.get('error')}")

    if last_partial is not None:
        return {
            "ok": False,
            "data": {
                "volume": pct,
                "actual_volume": last_partial.get("actual_volume"),
                "muted": last_partial.get("muted", False),
                "tool": last_partial["tool"],
                "raw": last_partial.get("raw", ""),
            },
            "verified": False,
            "error": "Volume non confirmé après relecture (" + " ; ".join(errors) + ")",
            "recoverable": False,
        }
    if not errors:
        return {"ok": False, "data": {}, "verified": False, "error": "Aucun outil audio (wpctl/pactl/amixer) trouvé", "recoverable": False}
    return {"ok": False, "data": {}, "verified": False, "error": " ; ".join(errors), "recoverable": False}
