"""Adaptateur modulaire de l'Agent Enquêteur NEXORA v2 (diagnostic lecture seule, max 6 étapes).
Ne remplace pas pilote.agents.investigator : le complète pour le mode isolé et les règles locales."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

MAX_STEPS = 6
_VAGUE_GOALS = {"verifie", "regarde", "inspecte", "analyse", "probleme", "aide", "diagnostique", "check", "etat"}
_FORBIDDEN_SHELL = re.compile(r"(\$\(|`|\$\{|<|(?<!&)&(?!&)|\brm\s+|\bmkfs\b|\bdd\s+)")

_DIAG_RULES: list[tuple[tuple[str, ...], str, list[str]]] = [
    (("disque", "espace", "libre", "stockage", "go", "gb", "df"), "Espace disque et partitions", ["df -h", "du -sh ~/.cache 2>/dev/null || true"]),
    (("ram", "memoire", "mem", "swap", "lourd"), "Utilisation mémoire et top processus RAM", ["free -h", "ps aux --sort=-%mem | head -n 8"]),
    (("cpu", "processeur", "ralent", "lent", "charge", "lag", "freeze"), "Charge CPU et processus actifs", ["uptime", "ps aux --sort=-%cpu | head -n 10"]),
    (("reseau", "internet", "wifi", "wi fi", "deconnect", "coupure", "bluetooth", "ip", "connexion", "dns", "port"), "État réseau et ports en écoute", ["ip -brief addr", "nmcli device status 2>/dev/null || true", "ss -tulnp | head -n 15"]),
    (("service", "systemd", "daemon", "en echec", "failed"), "Services systemd en échec", ["systemctl --failed --no-pager"]),
    (("journal", "log", "logs", "erreur", "erreurs", "crash"), "Erreurs récentes dans les journaux", ["journalctl -p err -n 20 --no-pager"]),
    (("mp4", "video", "videos"), "Recherche de fichiers vidéo (.mp4)", ["find ~/ -maxdepth 3 -iname '*.mp4' | head -n 30"]),
    (("pdf", "document"), "Recherche de fichiers PDF", ["find ~/ -maxdepth 3 -iname '*.pdf' | head -n 30"]),
    (("paquet", "package", "apt", "installe"), "Paquets récemment installés / état dpkg", ["dpkg -l | head -n 30"]),
    (("batterie", "temperature", "chauffe", "ventilateur"), "Batterie et capteurs thermiques", ["upower -e", "cat /sys/class/power_supply/BAT0/capacity 2>/dev/null || true"]),
]


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def is_safe_readonly_command(command: str) -> bool:
    cmd = (command or "").strip()
    if not cmd:
        return False
    # Cas spécial interdit : $(...) et backticks
    if _FORBIDDEN_SHELL.search(cmd):
        return False
    return True


def build_diagnostic_plan(goal: str) -> dict[str, Any]:
    """Construit un plan de diagnostic lecture seule (ou needs_info si le but est trop vague)."""
    raw = (goal or "").strip()
    n = _norm(raw)
    if not n or len(n) < 4 or n in _VAGUE_GOALS:
        return {
            "needs_info": {
                "question": "Quel aspect du PC souhaitez-vous inspecter (disque, mémoire RAM, CPU, réseau, services, journaux ou fichiers) ?",
                "missing_fields": ["diagnostic_target"],
                "resume_context": {"original_text": raw},
            }
        }

    steps: list[dict[str, Any]] = []
    matched_labels: list[str] = []
    seen_cmds: set[str] = set()
    for keywords, label, commands in _DIAG_RULES:
        if any(kw in n for kw in keywords):
            matched_labels.append(label)
            for cmd in commands:
                if cmd not in seen_cmds and is_safe_readonly_command(cmd) and len(steps) < MAX_STEPS:
                    seen_cmds.add(cmd)
                    steps.append({"step": len(steps) + 1, "command": cmd, "read_only": True})
        if len(steps) >= MAX_STEPS:
            break
    matched_label = " + ".join(matched_labels) if matched_labels else "Inspection générale du système"

    if not steps:
        # Repli lecture seule générique et sûr (sans invention ni $(...))
        steps = [
            {"step": 1, "command": "uptime", "read_only": True},
            {"step": 2, "command": "free -h", "read_only": True},
            {"step": 3, "command": "df -h", "read_only": True},
        ]

    return {
        "goal": raw,
        "category": matched_label,
        "max_steps": MAX_STEPS,
        "read_only": True,
        "steps": steps,
        "command": steps[0]["command"],
        "dry_run": True,
    }
