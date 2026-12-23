"""Détection universelle et lancement détaché (non-bloquant) d'applications Linux.

Outils additifs :
- system.check_app : vérifie si une application est installée (PATH, Snap, Flatpak, .desktop, AppImage)
  et propose des commandes d'installation honnêtes si elle est absente.
- system.launch_app : vérifie d'abord la présence, puis lance l'application en processus détaché
  (stdin/stdout/stderr -> DEVNULL, start_new_session=True) sans jamais bloquer le terminal.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import time
import tomllib
import unicodedata
from pathlib import Path
from typing import Any

_DESKTOP_DIRS = (
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local/share/applications",
    Path("/var/lib/snapd/desktop/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
)

_SKIP_BINARIES = {
    "sh", "bash", "zsh", "fish", "dash", "env", "sudo", "su", "pkexec", "doas",
    "python", "python3", "perl", "ruby", "xdg-open",
}

_EXEC_FIELD_CODES = {"%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m"}

# Alias courants FR/EN -> candidats binaires / noms .desktop / paquets
_APP_ALIASES: dict[str, list[str]] = {
    "brave": ["brave", "brave-browser", "brave-browser-stable", "com.brave.Browser"],
    "firefox": ["firefox", "org.mozilla.firefox"],
    "chrome": ["google-chrome", "google-chrome-stable", "chromium", "com.google.Chrome"],
    "chromium": ["chromium", "chromium-browser", "org.chromium.Chromium"],
    "localsend": ["localsend", "localsend_app", "org.localsend.localsend_app"],
    "vscode": ["code", "codium", "com.visualstudio.code"],
    "vs-code": ["code", "codium", "com.visualstudio.code"],
    "code": ["code", "codium", "com.visualstudio.code"],
    "spotify": ["spotify", "com.spotify.Client"],
    "vlc": ["vlc", "org.videolan.VLC"],
    "mpv": ["mpv", "io.mpv.Mpv"],
    "discord": ["discord", "com.discordapp.Discord"],
    "telegram": ["telegram-desktop", "telegram", "org.telegram.desktop"],
    "calculatrice": ["gnome-calculator", "kcalc", "galculator", "org.gnome.Calculator"],
    "calculator": ["gnome-calculator", "kcalc", "galculator", "org.gnome.Calculator"],
    "fichiers": ["nautilus", "dolphin", "thunar", "nemo", "pcmanfm", "org.gnome.Nautilus"],
    "files": ["nautilus", "dolphin", "thunar", "nemo", "pcmanfm", "org.gnome.Nautilus"],
    "terminal": ["gnome-terminal", "ptyxis", "kgx", "konsole", "kitty", "alacritty", "xfce4-terminal"],
    "gimp": ["gimp", "org.gimp.GIMP"],
    "libreoffice": ["libreoffice", "org.libreoffice.LibreOffice"],
    "obsidian": ["obsidian", "md.obsidian.Obsidian"],
    "notion": ["notion", "notion-snap", "notion-app"],
    "thunderbird": ["thunderbird", "org.mozilla.Thunderbird"],
    "evince": ["evince", "okular", "org.gnome.Evince"],
    "calibre": ["calibre", "com.calibre_ebook.calibre"],
    "okular": ["okular", "org.kde.okular"],
    "steam": ["steam", "com.valvesoftware.Steam"],
    "blender": ["blender", "org.blender.Blender"],
    "inkscape": ["inkscape", "org.inkscape.Inkscape"],
    "obs": ["obs", "com.obsproject.Studio"],
    "whatsapp": ["whatsapp-for-linux", "whatsdesk", "zapzap"],
}

# Suggestions de paquets connues (apt / snap / flatpak)
_INSTALL_HINTS: dict[str, dict[str, str]] = {
    "brave": {"snap": "brave", "flatpak": "com.brave.Browser"},
    "localsend": {"snap": "localsend", "flatpak": "org.localsend.localsend_app"},
    "spotify": {"snap": "spotify", "flatpak": "com.spotify.Client"},
    "vlc": {"apt": "vlc", "snap": "vlc", "flatpak": "org.videolan.VLC"},
    "mpv": {"apt": "mpv", "flatpak": "io.mpv.Mpv"},
    "code": {"snap": "code --classic", "flatpak": "com.visualstudio.code"},
    "discord": {"snap": "discord", "flatpak": "com.discordapp.Discord"},
    "telegram": {"apt": "telegram-desktop", "snap": "telegram-desktop", "flatpak": "org.telegram.desktop"},
    "firefox": {"apt": "firefox", "snap": "firefox", "flatpak": "org.mozilla.firefox"},
    "gimp": {"apt": "gimp", "snap": "gimp", "flatpak": "org.gimp.GIMP"},
    "calibre": {"apt": "calibre", "flatpak": "com.calibre_ebook.calibre"},
    "libreoffice": {"apt": "libreoffice", "flatpak": "org.libreoffice.LibreOffice"},
    "obsidian": {"snap": "obsidian --classic", "flatpak": "md.obsidian.Obsidian"},
    "blender": {"apt": "blender", "snap": "blender --classic", "flatpak": "org.blender.Blender"},
    "inkscape": {"apt": "inkscape", "snap": "inkscape", "flatpak": "org.inkscape.Inkscape"},
    "obs": {"apt": "obs-studio", "flatpak": "com.obsproject.Studio"},
    "gnome-calculator": {"apt": "gnome-calculator", "flatpak": "org.gnome.Calculator"},
    "nautilus": {"apt": "nautilus"},
    "thunderbird": {"apt": "thunderbird", "snap": "thunderbird", "flatpak": "org.mozilla.Thunderbird"},
    "evince": {"apt": "evince", "flatpak": "org.gnome.Evince"},
    "okular": {"apt": "okular", "flatpak": "org.kde.okular"},
    "steam": {"apt": "steam", "flatpak": "com.valvesoftware.Steam"},
}

_UNSAFE_ARG_RE = re.compile(r"[;&|" + chr(96) + r"$<>]")


def _norm(text: str) -> str:
    s = "".join(
        c for c in unicodedata.normalize("NFD", str(text or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return "-".join("".join(c if c.isalnum() else " " for c in s).split())


def _candidate_names(app_query: str) -> list[str]:
    norm_q = _norm(app_query)
    if not norm_q:
        return []
    out: list[str] = []
    seen: set[str] = set()

    def add(v: str) -> None:
        vv = v.strip()
        if vv and vv.lower() not in seen:
            seen.add(vv.lower())
            out.append(vv)

    add(app_query.strip())
    add(norm_q)
    add(norm_q.replace("-", ""))
    add(norm_q.replace("-", "_"))
    for key, aliases in _APP_ALIASES.items():
        if norm_q == _norm(key) or norm_q in {_norm(a) for a in aliases}:
            for a in aliases:
                add(a)
    return out


def _clean_exec_cmd(exec_line: str) -> list[str]:
    try:
        tokens = shlex.split(exec_line)
    except ValueError:
        return []
    cleaned = [t for t in tokens if t not in _EXEC_FIELD_CODES]
    while cleaned and "=" in cleaned[0] and not cleaned[0].startswith("/"):
        cleaned.pop(0)
    return cleaned


def _parse_desktop_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    inside = False
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return data
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            inside = line == "[Desktop Entry]"
            continue
        if inside and "=" in line:
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    return data


def _find_in_local_toml(candidates: list[str]) -> dict[str, Any] | None:
    root_env = os.environ.get("NEXORA_ROOT")
    cfg = (Path(root_env) / "config/apps.local.toml") if root_env else Path("config/apps.local.toml")
    if not cfg.is_file():
        return None
    try:
        parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
    except Exception:
        return None
    apps = parsed.get("apps") if isinstance(parsed, dict) else None
    if not isinstance(apps, dict):
        return None
    cand_norms = {_norm(c) for c in candidates}
    for alias, binary in apps.items():
        if _norm(str(alias)) in cand_norms and isinstance(binary, str):
            resolved = shutil.which(binary) or (binary if os.path.isfile(binary) and os.access(binary, os.X_OK) else None)
            if resolved:
                return {"source": "apps_local_toml", "command": [resolved], "binary": resolved, "desktop_name": str(alias)}
    return None


def _find_in_path_and_snap(candidates: list[str]) -> dict[str, Any] | None:
    # 1. PATH classique
    for c in candidates:
        exe = shutil.which(c)
        if exe and os.path.basename(exe) not in _SKIP_BINARIES:
            src = "snap" if "/snap/" in exe else "path"
            return {"source": src, "command": [exe], "binary": exe, "desktop_name": c}
    # 2. Snap explicite (/snap/bin) au cas où PATH ne contient pas /snap/bin
    snap_bin_dir = Path("/snap/bin")
    if snap_bin_dir.is_dir():
        for c in candidates:
            sp = snap_bin_dir / c
            if sp.exists() and os.access(sp, os.X_OK):
                return {"source": "snap", "command": [str(sp)], "binary": str(sp), "desktop_name": c}
    # 3. ~/.local/bin
    local_bin = Path.home() / ".local/bin"
    if local_bin.is_dir():
        for c in candidates:
            lp = local_bin / c
            if lp.is_file() and os.access(lp, os.X_OK):
                return {"source": "local_bin", "command": [str(lp)], "binary": str(lp), "desktop_name": c}
    return None


def _find_in_desktop_entries(candidates: list[str]) -> dict[str, Any] | None:
    lang = (os.environ.get("LANG") or "fr")[:2]
    cand_norms = {_norm(c) for c in candidates}
    cand_norms_compact = {n.replace("-", "") for n in cand_norms}
    partial_hit: dict[str, Any] | None = None

    for folder in _DESKTOP_DIRS:
        if not folder.is_dir():
            continue
        for f in sorted(folder.glob("*.desktop")):
            entry = _parse_desktop_file(f)
            if entry.get("Type") != "Application":
                continue
            if entry.get("NoDisplay", "").lower() == "true" or entry.get("Hidden", "").lower() == "true":
                continue
            exec_cmd = _clean_exec_cmd(entry.get("Exec", ""))
            if not exec_cmd:
                continue
            first = exec_cmd[0]
            base = os.path.basename(first)
            if base in _SKIP_BINARIES:
                continue
            names = [
                entry.get(f"Name[{lang}]", ""),
                entry.get("Name", ""),
                f.stem,
                base,
            ]
            name_norms = {_norm(n) for n in names if n}
            name_compact = {n.replace("-", "") for n in name_norms}
            exact = bool(cand_norms & name_norms) or bool(cand_norms_compact & name_compact)
            partial = False
            if not exact:
                for cn in cand_norms:
                    if len(cn) >= 4 and any(cn in nn for nn in name_norms):
                        partial = True
                        break
            if not (exact or partial):
                continue

            resolved_first = shutil.which(first) or (first if os.path.isfile(first) and os.access(first, os.X_OK) else None)
            if not resolved_first:
                continue
            cmd = [resolved_first, *exec_cmd[1:]]
            src = "snap_desktop" if "/snap" in str(f) or "/snap/" in resolved_first else (
                "flatpak_desktop" if "flatpak" in str(f) or base == "flatpak" else "desktop"
            )
            hit = {
                "source": src,
                "command": cmd,
                "binary": resolved_first,
                "desktop_file": str(f),
                "desktop_name": entry.get(f"Name[{lang}]") or entry.get("Name") or f.stem,
            }
            if exact:
                return hit
            if partial_hit is None:
                partial_hit = hit
    return partial_hit


def _find_in_flatpak(candidates: list[str]) -> dict[str, Any] | None:
    flatpak_bin = shutil.which("flatpak")
    if not flatpak_bin:
        return None
    try:
        out = subprocess.check_output(
            [flatpak_bin, "list", "--app", "--columns=application,name"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
    except Exception:
        return None
    cand_norms = {_norm(c) for c in candidates}
    for line in out.splitlines():
        parts = line.split("\t")
        if not parts or not parts[0].strip():
            continue
        app_id = parts[0].strip()
        app_name = parts[1].strip() if len(parts) > 1 else app_id
        id_norm = _norm(app_id)
        id_tail = _norm(app_id.split(".")[-1])
        name_norm = _norm(app_name)
        if id_norm in cand_norms or id_tail in cand_norms or name_norm in cand_norms:
            return {
                "source": "flatpak",
                "command": [flatpak_bin, "run", app_id],
                "binary": flatpak_bin,
                "app_id": app_id,
                "desktop_name": app_name,
            }
    return None


def _find_appimage(candidates: list[str]) -> dict[str, Any] | None:
    cand_norms = {_norm(c) for c in candidates if len(_norm(c)) >= 3}
    for folder in (Path.home() / "Applications", Path.home() / ".local/bin", Path("/opt")):
        if not folder.is_dir():
            continue
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_file():
                continue
            low = entry.name.lower()
            if not low.endswith(".appimage"):
                continue
            if not os.access(entry, os.X_OK):
                continue
            enorm = _norm(entry.stem)
            if any(cn in enorm for cn in cand_norms):
                return {
                    "source": "appimage",
                    "command": [str(entry)],
                    "binary": str(entry),
                    "desktop_name": entry.stem,
                }
    return None


def resolve_app(app_query: str) -> dict[str, Any] | None:
    """Résout une application Linux sans lancer de shell."""
    candidates = _candidate_names(app_query)
    if not candidates:
        return None
    for finder in (
        _find_in_local_toml,
        _find_in_path_and_snap,
        _find_in_desktop_entries,
        _find_in_flatpak,
        _find_appimage,
    ):
        hit = finder(candidates)
        if hit:
            return hit
    return None


def build_install_suggestions(app_query: str) -> list[str]:
    """Propose des commandes d'installation adaptées aux gestionnaires présents."""
    norm_q = _norm(app_query)
    canonical = norm_q
    for key, aliases in _APP_ALIASES.items():
        if norm_q == _norm(key) or norm_q in {_norm(a) for a in aliases}:
            canonical = aliases[0]
            break

    hint = _INSTALL_HINTS.get(canonical) or _INSTALL_HINTS.get(norm_q)
    suggestions: list[str] = []
    has_apt = bool(shutil.which("apt") or shutil.which("apt-get"))
    has_snap = bool(shutil.which("snap"))
    has_flatpak = bool(shutil.which("flatpak"))

    if hint:
        if "apt" in hint and has_apt:
            suggestions.append(f"sudo apt install -y {hint['apt']}")
        if "snap" in hint and has_snap:
            suggestions.append(f"sudo snap install {hint['snap']}")
        if "flatpak" in hint and has_flatpak:
            suggestions.append(f"flatpak install -y flathub {hint['flatpak']}")
        if not suggestions:
            if "snap" in hint:
                suggestions.append(f"sudo snap install {hint['snap']}")
            if "flatpak" in hint:
                suggestions.append(f"flatpak install -y flathub {hint['flatpak']}")
            if "apt" in hint:
                suggestions.append(f"sudo apt install -y {hint['apt']}")
    else:
        pkg = re.sub(r"[^a-z0-9._-]", "", canonical) or "app"
        if has_apt:
            suggestions.append(f"sudo apt install -y {pkg}")
        if has_snap:
            suggestions.append(f"sudo snap install {pkg}")
        if has_flatpak:
            suggestions.append(f"flatpak search {pkg}")
    return suggestions


def check_app(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    app = str(params.get("app") or params.get("name") or "").strip()
    if not app:
        return {"ok": False, "data": {}, "verified": False, "error": "Nom d'application manquant", "recoverable": False}

    hit = resolve_app(app)
    if hit:
        return {
            "ok": True,
            "data": {
                "app": app,
                "installed": True,
                "source": hit["source"],
                "binary": hit["binary"],
                "command": hit["command"],
                "display_name": hit.get("desktop_name") or app,
                "needs_install_confirmation": False,
                "install_suggestions": [],
            },
            "verified": True,
            "error": None,
            "recoverable": False,
        }

    suggestions = build_install_suggestions(app)
    return {
        "ok": True,
        "data": {
            "app": app,
            "installed": False,
            "source": None,
            "binary": None,
            "command": [],
            "needs_install_confirmation": True,
            "install_suggestions": suggestions,
        },
        "verified": True,
        "error": None,
        "recoverable": False,
    }


def launch_app(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    app = str(params.get("app") or params.get("name") or "").strip()
    if not app:
        return {"ok": False, "data": {}, "verified": False, "error": "Nom d'application manquant", "recoverable": False}

    raw_args = params.get("args") or []
    extra_args: list[str] = []
    if isinstance(raw_args, list):
        for a in raw_args[:8]:
            s = str(a).strip()
            if s and not _UNSAFE_ARG_RE.search(s):
                extra_args.append(s)
    elif isinstance(raw_args, str) and raw_args.strip() and not _UNSAFE_ARG_RE.search(raw_args):
        extra_args.append(raw_args.strip())

    hit = resolve_app(app)
    if not hit:
        suggestions = build_install_suggestions(app)
        return {
            "ok": True,
            "data": {
                "app": app,
                "installed": False,
                "launched": False,
                "detached": False,
                "needs_install_confirmation": True,
                "install_suggestions": suggestions,
            },
            "verified": True,
            "error": None,
            "recoverable": False,
        }

    cmd = list(hit["command"]) + extra_args
    if dry_run:
        return {
            "ok": True,
            "data": {
                "dry_run": True,
                "app": app,
                "display_name": hit.get("desktop_name") or app,
                "installed": True,
                "launched": False,
                "detached": True,
                "source": hit["source"],
                "binary": hit["binary"],
                "command": cmd,
            },
            "verified": True,
            "error": None,
            "recoverable": False,
        }

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        time.sleep(0.05)
        rc = proc.poll()
        if rc is not None and rc != 0:
            return {
                "ok": False,
                "data": {"app": app, "source": hit["source"], "command": cmd, "returncode": rc},
                "verified": False,
                "error": f"L'application {app} s'est fermée immédiatement (code {rc})",
                "recoverable": False,
            }
        return {
            "ok": True,
            "data": {
                "app": app,
                "display_name": hit.get("desktop_name") or app,
                "installed": True,
                "launched": True,
                "detached": True,
                "pid": proc.pid,
                "source": hit["source"],
                "binary": hit["binary"],
                "command": cmd,
            },
            "verified": True,
            "error": None,
            "recoverable": False,
        }
    except Exception as exc:
        return {
            "ok": False,
            "data": {"app": app, "source": hit["source"], "command": cmd},
            "verified": False,
            "error": f"Impossible de lancer {app} : {str(exc)[:180]}",
            "recoverable": False,
        }
