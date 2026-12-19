"""Faux classificateur à règles simples. Même contrat que le vrai :
texte + confirmation en attente -> {"kind": ..., "tasks": [...]}"""
import re
import unicodedata

FOLDERS = {"telechargements": "downloads", "documents": "documents",
           "images": "pictures", "bureau": "desktop"}
YES = {"oui", "ok", "d'accord", "vas-y", "confirme", "yes"}
NO = {"non", "annule", "laisse tomber", "no"}


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFD", t.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn").strip(" .!?")


def classify(text: str, pending_confirmation: bool = False) -> dict:
    n = _norm(text)
    if n in ("stop", "arrete", "arrete tout", "urgence"):
        return {"kind": "emergency_stop"}
    if pending_confirmation and n in YES | NO:
        return {"kind": "confirmation", "answer": "yes" if n in YES else "no"}
    if n in ("annule", "annule la tache"):
        return {"kind": "cancel"}

    if m := re.search(r"volume\D*(\d{1,3})", n):
        return _order("set_volume", {"percent": int(m.group(1))}, f"Volume à {m.group(1)} %")
    if m := re.search(r"\b(ouvre|ouvrir|affiche)\b.*\b(telechargements|documents|images|bureau)\b", n):
        return _order("open_folder", {"folder": FOLDERS[m.group(2)]}, f"Ouvrir {m.group(2)}")
    if m := re.search(r"notification\s+(.+)", text, re.I):
        return _order("notify", {"title": "Pilote", "body": m.group(1).strip()[:200]}, "Notification")
    if n.startswith(("lance ", "execute ")):
        return _order("run_command", {"command": text.split(" ", 1)[1].strip()}, "Commande libre")
    if re.search(r"\b(date|quel jour|quelle heure|heure)\b", n):
        return _order("date", {}, "Donner la date")
    return {"kind": "chat", "tasks": []}


def _order(action: str, params: dict, description: str) -> dict:
    return {"kind": "order", "tasks": [{"action": action, "params": params, "description": description}]}
