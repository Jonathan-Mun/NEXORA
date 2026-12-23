"""Registre unique et extensible des outils NEXORA V1."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from nexora_intelligence.tools.browser import web as browser_web
from nexora_intelligence.tools.development import dev as dev_tools
from nexora_intelligence.tools.documents import docs as doc_tools
from nexora_intelligence.tools.system import filesystem, process, terminal, volume


@dataclass(frozen=True)
class ToolSpec:
    action: str
    description: str
    params: str
    handler: Callable[[dict[str, Any], bool], dict[str, Any]]


def build_default_registry() -> dict[str, ToolSpec]:
    specs = [
        ToolSpec("system.find_files", "Rechercher des fichiers dans $HOME (video/image/document/any)", '{"kind":"video|image|document|any","directory":"Téléchargements","pattern":"","max_results":50}', terminal.find_files),
        ToolSpec("system.info", "Lire les vraies infos PC (OS, kernel, CPU, RAM, disque, top processus)", "{}", terminal.system_info),
        ToolSpec("system.run_command", "Exécuter une commande shell contrôlée par pilote-guard", '{"command":"..."}', terminal.run_command),
        ToolSpec("system.verify_file", "Vérifier qu'un fichier existe et est non vide", '{"path":"/chemin/absolu"}', filesystem.verify_file),
        ToolSpec("system.read_file", "Lire un fichier texte sous $HOME", '{"path":"/chemin/absolu"}', filesystem.read_file),
        ToolSpec("system.write_file", "Créer/modifier un fichier sous $HOME (confirmation requise)", '{"path":"/chemin","content":"...","mode":"overwrite|append"}', filesystem.write_file),
        ToolSpec("system.move_file", "Déplacer un fichier sous $HOME", '{"src":"...","dst":"..."}', filesystem.move_file),
        ToolSpec("system.set_volume", "Régler le volume audio (0..100)", '{"percent":70}', volume.set_volume),
        ToolSpec("system.open_application", "Ouvrir une application autorisée (firefox, brave, vlc, spotify...)", '{"app":"brave"}', process.open_application),
        ToolSpec("system.open_local_file", "Ouvrir un fichier local avec l'application bureau par défaut", '{"path":"/chemin/absolu"}', process.open_local_file),
        ToolSpec("system.set_wallpaper", "Définir et vérifier le fond d'écran GNOME", '{"path":"/chemin/image.jpg"}', process.set_wallpaper),
        ToolSpec("browser.web_search", "Rechercher des sources récentes en ligne (RSS Bing/Google News)", '{"query":"...","max_results":5}', browser_web.web_search),
        ToolSpec("browser.open_url", "Ouvrir une URL http/https vérifiée dans le navigateur", '{"url":"https://..."}', browser_web.open_url),
        ToolSpec("browser.download", "Télécharger un fichier public (anti-SSRF, sous-dossier optionnel)", '{"url":"https://...","subdir":"Naruto"}', browser_web.download_file),
        ToolSpec("documents.read_csv_summary", "Analyser un fichier CSV (lignes, colonnes, valeurs manquantes)", '{"path":"/chemin.csv"}', doc_tools.read_csv_summary),
        ToolSpec("development.git_status", "Afficher le statut Git court d'un dépôt", '{"repo":"."}', dev_tools.git_status),
    ]
    return {s.action: s for s in specs}


def describe_for_planner(registry: dict[str, ToolSpec]) -> str:
    return "\n".join(f"- {s.action} : {s.description} | input={s.params}" for s in registry.values())
