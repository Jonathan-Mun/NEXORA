"""Détecte les applications graphiques installées (fichiers .desktop) et écrit config/apps.local.toml.
Fichier propre à cette machine (ignoré par Git). Les alias de [apps] dans commands.toml restent prioritaires.
Les applications Flatpak sont ignorées : leur lancement exige des arguments."""
import json
import os
import shlex
import shutil
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIRS = [Path("/usr/share/applications"), Path("/usr/local/share/applications"),
        Path.home() / ".local/share/applications", Path("/var/lib/snapd/desktop/applications")]
SKIP = {"sh", "bash", "zsh", "fish", "dash", "env", "sudo", "su", "pkexec", "doas", "flatpak", "snap",
        "python", "python3", "perl", "ruby", "xdg-open"}
lang = (os.environ.get("LANG") or "fr")[:2]


def norm(t: str) -> str:
    t = "".join(c for c in unicodedata.normalize("NFD", t.lower()) if unicodedata.category(c) != "Mn")
    return "-".join("".join(c if c.isalnum() else " " for c in t).split())


def parse(path: Path) -> dict:
    d, inside = {}, False
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if line.startswith("["):
            inside = line == "[Desktop Entry]"
        elif inside and "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d


apps: dict[str, str] = {}
for folder in DIRS:
    for f in sorted(folder.glob("*.desktop")) if folder.is_dir() else []:
        e = parse(f)
        if e.get("Type") != "Application" or e.get("NoDisplay") == "true" or e.get("Hidden") == "true":
            continue
        try:
            first = shlex.split(e.get("Exec", ""))[0]
        except (ValueError, IndexError):
            continue
        base = os.path.basename(first)
        if base in SKIP or "=" in first or not (shutil.which(first) or os.access(first, os.X_OK)):
            continue
        name = e.get(f"Name[{lang}]") or e.get("Name") or base
        for alias in (norm(name), norm(base)):
            if alias and alias not in apps:
                apps[alias] = first

out = ROOT / "config" / "apps.local.toml"
lines = ["# Généré par tools/scan_apps.py : propre à cette machine, ignoré par Git.", "[apps]"]
lines += [f"{json.dumps(a)} = {json.dumps(p)}" for a, p in sorted(apps.items())]
out.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"{len(apps)} alias écrits dans {out.relative_to(ROOT)}")
print("exemples :", ", ".join(sorted(apps)[:20]))
