"""Faux Langage : ne rapporte que ce que le moteur a effectivement répondu."""


def say(resp: dict) -> str:
    d = resp.get("decision")
    cmd = " ".join([resp.get("program", ""), *resp.get("args", [])]).strip()
    if d == "block":
        return f"Refusé : {resp.get('reason')}."
    if d == "confirm":
        return f"Je dois exécuter « {cmd} ». Confirmez-vous ? (oui/non)"
    if d == "cancelled":
        return "D'accord, j'annule."
    if d == "cancelling":
        return "J'interromps la tâche."
    if d == "emergency_stop":
        return "Arrêt d'urgence activé. Envoyez « reprends » pour continuer."
    if d == "resumed":
        return "Reprise."
    if d in ("allow", "confirmed"):
        if resp.get("dry_run"):
            return f"Simulation : j'aurais exécuté « {cmd} »."
        if resp.get("detached"):
            return "Lancé."
        if resp.get("cancelled"):
            return "Interrompu."
        if resp.get("timeout"):
            return "Trop long, abandonné."
        if resp.get("executed") is False:
            return f"Impossible de lancer : {resp.get('error')}."
        if resp.get("exit_code") == 0:
            if resp.get("program") == "sudo":
                return "Terminé avec succès."
            out = (resp.get("stdout") or "").strip()
            return f"Fait. {out}" if out else "Fait."
        return f"Échec (code {resp.get('exit_code')}) : {(resp.get('stderr') or '').strip()}"
    return f"Réponse inattendue du moteur : {resp}"
