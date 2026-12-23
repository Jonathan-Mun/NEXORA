"""Ouverture sécurisée d'applications, fichiers locaux et fond d'écran GNOME."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

_ALLOWED_APPS = {"firefox", "brave", "brave-browser", "chromium", "spotify", "vlc", "mpv", "code", "gnome-calculator", "nautilus", "evince", "eog", "loupe"}


def open_application(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    app = str(params.get("app") or params.get("name") or "").strip().lower()
    if not app:
        return {"ok": False, "data": {}, "verified": False, "error": "Nom d'application manquant", "recoverable": False}
    if app not in _ALLOWED_APPS and shutil.which(app) is None:
        return {"ok": False, "data": {}, "verified": False, "error": f"Application introuvable : {app}", "recoverable": False}
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "app": app}, "verified": True, "error": None, "recoverable": False}
    binary = shutil.which(app)
    if not binary:
        return {"ok": False, "data": {}, "verified": False, "error": f"Application introuvable : {app}", "recoverable": False}
    subprocess.Popen([binary], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return {"ok": True, "data": {"app": app, "binary": binary}, "verified": True, "error": None, "recoverable": False}


def open_local_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    raw = str(params.get("path") or "").strip()
    if not raw:
        return {"ok": False, "data": {}, "verified": False, "error": "Chemin manquant", "recoverable": False}
    p = Path(os.path.expanduser(raw)).resolve()
    try:
        p.relative_to(Path.home().resolve())
    except ValueError:
        return {"ok": False, "data": {}, "verified": False, "error": "Fichier hors du dossier personnel", "recoverable": False}
    if not p.is_file():
        return {"ok": False, "data": {}, "verified": False, "error": f"Fichier introuvable : {p}", "recoverable": False}
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "path": str(p)}, "verified": True, "error": None, "recoverable": False}
    launcher = shutil.which("xdg-open") or shutil.which("eog") or shutil.which("vlc")
    if not launcher:
        return {"ok": False, "data": {}, "verified": False, "error": "Aucun lanceur bureau disponible", "recoverable": False}
    subprocess.Popen([launcher, str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return {"ok": True, "data": {"path": str(p), "launcher": Path(launcher).name}, "verified": True, "error": None, "recoverable": False}


def set_wallpaper(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    raw = str(params.get("path") or "").strip()
    p = Path(os.path.expanduser(raw)).resolve()
    if not p.is_file() or p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
        return {"ok": False, "data": {}, "verified": False, "error": f"Image invalide : {raw}", "recoverable": False}
    uri = p.as_uri()
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "path": str(p), "uri": uri}, "verified": True, "error": None, "recoverable": False}
    if not shutil.which("gsettings"):
        return {"ok": False, "data": {}, "verified": False, "error": "gsettings indisponible", "recoverable": False}
    subprocess.run(["gsettings", "set", "org.gnome.desktop.background", "picture-uri", uri], check=True, timeout=5)
    subprocess.run(["gsettings", "set", "org.gnome.desktop.background", "picture-uri-dark", uri], check=True, timeout=5)
    got = subprocess.check_output(["gsettings", "get", "org.gnome.desktop.background", "picture-uri"], text=True, timeout=5).strip()
    ok = str(p.name) in got
    return {"ok": ok, "data": {"path": str(p), "uri": uri, "verified_uri": got}, "verified": ok, "error": None if ok else "Vérification gsettings échouée", "recoverable": False}
