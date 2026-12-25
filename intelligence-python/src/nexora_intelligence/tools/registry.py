"""Registre unique et extensible des outils NEXORA V1."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from nexora_intelligence.tools.browser import web as browser_web
from nexora_intelligence.tools.development import dev as dev_tools
from nexora_intelligence.tools.documents import docs as doc_tools
from nexora_intelligence.tools.system import filesystem, process, terminal, volume
from nexora_intelligence.tools.browser import reader as browser_reader
from nexora_intelligence.tools.system import inspect_pc as system_inspect_pc
from nexora_intelligence.tools.system import apps as system_apps
from nexora_intelligence.tools.system import file_filter as system_file_filter
from nexora_intelligence.tools.browser import search as browser_search
from nexora_intelligence.tools.documents import reader as doc_reader
from nexora_intelligence.tools.system import duplicates, scripts, sysmgr


@dataclass(frozen=True)
class ToolSpec:
    action: str
    description: str
    params: str
    handler: Callable[[dict[str, Any], bool], dict[str, Any]]


def build_default_registry() -> dict[str, ToolSpec]:
    specs = [
        ToolSpec("system.find_files", "Rechercher des fichiers dans $HOME (video/image/document/any, pattern glob/mots-clés, max_size_kb optionnel)", '{"kind":"video|image|document|any","directory":"Téléchargements","pattern":"","max_results":50,"max_size_kb":null}', terminal.find_files),
        ToolSpec("system.info", "Lire les vraies infos PC (OS, kernel, CPU, RAM, disque, top processus)", "{}", terminal.system_info),
        ToolSpec("system.run_command", "Exécuter une commande shell contrôlée par pilote-guard", '{"command":"..."}', terminal.run_command),
        ToolSpec("system.verify_file", "Vérifier qu'un fichier existe et est non vide", '{"path":"/chemin/absolu"}', filesystem.verify_file),
        ToolSpec("system.read_file", "Lire un fichier texte sous $HOME", '{"path":"/chemin/absolu"}', filesystem.read_file),
        ToolSpec("system.write_file", "Créer/modifier un fichier sous $HOME (confirmation requise)", '{"path":"/chemin","content":"...","mode":"overwrite|append"}', filesystem.write_file),
        ToolSpec("system.trash_files", "Déplacer un ou plusieurs fichiers sous $HOME vers la corbeille (confirmation requise, réversible)", '{"items":"$cle.items"}', filesystem.trash_files),
        ToolSpec("system.restore_trash", "Restaurer tous les fichiers (ou ceux filtrés par pattern) de la corbeille vers leur emplacement d'origine", '{"pattern":""}', filesystem.restore_trash),
        ToolSpec("system.move_files", "Regrouper/déplacer un lot de fichiers sous $HOME vers un dossier créé si besoin (sans écraser doublons, confirmation requise)", '{"items":"$cle.items","dst_dir":"Téléchargements/CSV"}', filesystem.move_files),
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
        ToolSpec("system.check_app", "Vérifier si une application est installée (PATH, Snap, Flatpak, .desktop, AppImage) et proposer son installation si absente", '{"app":"localsend"}', system_apps.check_app),
        ToolSpec("system.launch_app", "Ouvrir une application installée en mode détaché non-bloquant (sinon propose son installation)", '{"app":"brave","args":[]}', system_apps.launch_app),
        ToolSpec("system.list_files_filtered", "Lister les fichiers avec contrôle strict non-récursif (recursive=false) et multi-extensions", '{"directory":"Téléchargements","recursive":false,"extensions":[".epub",".pdf"],"pattern":"","max_results":100}', system_file_filter.list_files_filtered),
        ToolSpec("system.select_files_by_name", "Lire les noms de fichiers candidats et sélectionner ceux qui correspondent au critère (ex: romans, cours, factures)", '{"directory":"Téléchargements","recursive":false,"extensions":[".epub",".pdf"],"criteria":"romans","items":[]}', system_file_filter.select_files_by_name),
        ToolSpec("browser.youtube_search", "Chercher de vraies vidéos YouTube (sans clé API) avec URLs youtube.com/watch?v=... vérifiées et tri par pertinence", '{"query":"Damso","max_results":5}', browser_search.youtube_search),
        ToolSpec("browser.smart_search", "Recherche Web améliorée (DuckDuckGo HTML, YouTube auto, Wikipedia, extraits textuels et URLs directes)", '{"query":"...","mode":"auto|web|news|youtube|wiki","max_results":6}', browser_search.smart_search),
        ToolSpec("browser.research", "Rechercher sur le Web ET lire le texte réel des meilleurs articles pour répondre avec les vrais faits (scores, dates, vainqueurs)", '{"query":"score dernier match Real Madrid","max_pages":3}', browser_reader.research),
        ToolSpec("system.cpu_usage", "Mesurer le vrai pourcentage d'utilisation CPU global (/proc/stat), la charge et les top processus CPU", "{}", system_inspect_pc.cpu_usage),
        ToolSpec("system.list_installed_apps", "Lister les applications installées sur le PC (desktop, Snap, Flatpak, local) avec filtre optionnel", '{"filter":"","max_results":80}', system_inspect_pc.list_installed_apps),
        ToolSpec("system.run_script", "Exécuter un script multi-lignes (bash/sh/python3) après confirmation ; pour les tâches complexes qu'une seule commande ne couvre pas", '{"interpreter":"bash|sh|python3","script":"...","timeout":120}', scripts.run_script),
        ToolSpec("documents.read", "Lire un document (txt, md, csv, pdf, docx, odt) sous $HOME avec pagination (offset, max_chars)", '{"path":"/chemin","offset":0,"max_chars":12000}', doc_reader.read),
        ToolSpec("documents.search_content", "Retrouver des documents par leur CONTENU (mots-clés) dans un dossier", '{"query":"régression linéaire","directory":"Documents","max_results":20}', doc_reader.search_content),
        ToolSpec("files.duplicate_search", "Trouver les doublons (même contenu, empreinte SHA-256) dans un dossier, sans rien supprimer", '{"directory":"Téléchargements","min_size_bytes":1}', duplicates.duplicate_search),
        ToolSpec("system.battery", "Niveau, état et santé de la batterie", "{}", sysmgr.battery),
        ToolSpec("system.storage", "Espace disque total/utilisé/libre", "{}", sysmgr.storage),
        ToolSpec("system.process_list", "Lister les processus (filtre par nom, tri CPU)", '{"filter":"","max_results":30}', sysmgr.process_list),
        ToolSpec("system.process_action", "Envoyer un signal TERM/KILL/STOP/CONT à un PID (confirmation requise)", '{"pid":1234,"signal":"TERM"}', sysmgr.process_action),
        ToolSpec("system.service_list", "Lister les services systemd (filtre optionnel)", '{"filter":""}', sysmgr.service_list),
        ToolSpec("system.service_status", "État d'un service systemd", '{"unit":"ssh.service"}', sysmgr.service_status),
        ToolSpec("system.log_search", "Chercher dans le journal systemd (unité, priorité, mot-clé)", '{"unit":"","pattern":"","priority":"warning","lines":50}', sysmgr.log_search),
        ToolSpec("network.status", "État réseau : interfaces, adresses IP, Wi-Fi, passerelle", "{}", sysmgr.network_status),
        ToolSpec("bluetooth.status", "État du contrôleur Bluetooth (absent, éteint, bloqué logiciel/matériel)", "{}", sysmgr.bluetooth_status),
        ToolSpec("audio.status", "Volume et sourdine de la sortie audio par défaut", "{}", sysmgr.audio_status),
        ToolSpec("system.window_list", "Lister les fenêtres ouvertes (X11)", "{}", sysmgr.window_list),
        ToolSpec("app.close", "Fermer une application par nom de processus puis vérifier sa disparition (confirmation requise)", '{"app":"firefox"}', sysmgr.app_close),
        ToolSpec("python.environment_list", "Lister les installations Python et environnements virtuels", "{}", sysmgr.python_environment_list),
        ToolSpec("python.package_check", "Vérifier si un paquet Python est installé", '{"package":"numpy","python":"python3"}', sysmgr.python_package_check),
    ]
    return {s.action: s for s in specs}


def describe_for_planner(registry: dict[str, ToolSpec]) -> str:
    return "\n".join(f"- {s.action} : {s.description} | input={s.params}" for s in registry.values())
