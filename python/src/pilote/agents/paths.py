"""Normalisation locale des commandes : pas de shell => ni ~, ni $HOME, ni * ne sont développés par le système.
On le fait ici, de façon déterministe, avant d'envoyer la commande au Garde."""
import glob
import os
import re
import shlex
import subprocess

ALIASES = {"downloads": "DOWNLOAD", "telechargements": "DOWNLOAD", "téléchargements": "DOWNLOAD",
           "documents": "DOCUMENTS", "pictures": "PICTURES", "images": "PICTURES", "desktop": "DESKTOP",
           "bureau": "DESKTOP", "music": "MUSIC", "musique": "MUSIC", "videos": "VIDEOS", "vidéos": "VIDEOS"}
NO_GLOB = {"find", "grep", "egrep", "fgrep", "rg", "awk", "sed", "sudo"}
OPS = {"|", "||", "&&", ";"}
_REDIR = re.compile(r"^\d?>>?(&\d|\S*)$")
_cache: dict[str, str] = {}


def home() -> str:
    return os.path.expanduser("~")


def user_dir(kind: str) -> str:
    """Dossier utilisateur réel (Téléchargements, Documents...) selon la langue du système."""
    if kind not in _cache:
        path = None
        try:
            path = subprocess.run(["xdg-user-dir", kind], capture_output=True, text=True, timeout=2).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
        _cache[kind] = path if path and path != home() else os.path.join(home(), kind.capitalize())
    return _cache[kind]


def folders() -> dict[str, str]:
    return {"telechargements": user_dir("DOWNLOAD"), "documents": user_dir("DOCUMENTS"), "images": user_dir("PICTURES"),
            "bureau": user_dir("DESKTOP"), "musique": user_dir("MUSIC"), "videos": user_dir("VIDEOS")}


def fix_path(tok: str) -> str:
    h = home()
    for pre in ("$HOME", "${HOME}", "~"):
        if tok == pre or tok.startswith(pre + "/"):
            tok = h + tok[len(pre):]
            break
    if tok.startswith(h + "/") and not os.path.exists(tok.split("*")[0].rstrip("/") or h):
        parts = tok[len(h) + 1:].split("/", 1)
        kind = ALIASES.get(parts[0].lower())
        if kind:
            tok = user_dir(kind) + ("/" + parts[1] if len(parts) > 1 else "")
    return tok


_SAFE = re.compile(r"[^\w@%+=:,./-]")


def _q(t: str) -> str:
    if t in OPS or _REDIR.match(t) and t.startswith((">", "2>", "1>")):
        return t
    return t if t and not _SAFE.search(t) else shlex.quote(t)


def normalize(command: str) -> str:
    try:
        argv = shlex.split(command)
    except ValueError:
        return command
    if not argv:
        return command
    prog = os.path.basename(argv[0])
    out = [argv[0]]
    for t in argv[1:]:
        if t in OPS:                                   # enchaînement : l'étape suivante a son propre programme
            out.append(t)
            prog = None
            continue
        if prog is None:
            prog = os.path.basename(t)
        if _REDIR.match(t) and t.startswith((">", "2>", "1>")):
            out.append(t)
            continue
        if any(c in t for c in "|;&<>") and t not in OPS:
            return command                             # forme que l'on ne sait pas réécrire sans risque : inchangée
        t = fix_path(t)
        if prog not in NO_GLOB and "/" in t and any(c in t for c in "*?["):
            m = sorted(glob.glob(t))[:200]
            if m:
                out += m
                continue
        out.append(t)
    return " ".join(_q(t) for t in out)
