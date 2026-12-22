"""Adaptateur modulaire de l'Agent de Réparation NEXORA v2 (règles locales + filtre de sécurité).
Ne remplace pas pilote.agents.repair : réutilise ses règles et son diagnostic modèle quand disponibles."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

MAX_STEPS = 3
_VAGUE = {"repare", "erreur", "bug", "ca marche pas", "marche pas", "aide", "corrige", "probleme"}
_UNSAFE_STEP = re.compile(r"(\brm\s+-[a-z]*r[a-z]*f|\brm\s+-rf\b|\bmkfs\b|\bdd\s+.*\bof=/dev/|\bchmod\s+777\b|:\(\)\{)", re.I)


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def sanitize_steps(steps: list[Any]) -> tuple[list[str], bool]:
    """Filtre toute étape destructive, limite à 3 étapes et indique si sudo/modification exige confirmation."""
    clean: list[str] = []
    needs_conf = False
    for raw in steps or []:
        step = str(raw).strip()
        if not step or _UNSAFE_STEP.search(step):
            continue
        clean.append(step)
        if re.search(r"(^sudo\b|\bapt(-get)?\s+(install|remove|purge|upgrade)|\bdpkg\s+--configure|\bpip\s+install|\bgit\s+pull|\bsystemctl\s+(restart|start|stop))", step, re.I):
            needs_conf = True
        if len(clean) >= MAX_STEPS:
            break
    return clean, needs_conf


def local_repair_rules(command: str, stderr: str) -> dict[str, Any] | None:
    """Règles déterministes instantanées couvrant les erreurs Linux courantes."""
    blob = f"{command}\n{stderr}".lower()
    n = _norm(blob)

    if "dpkg was interrupted" in blob or "dpkg interrompu" in blob:
        steps, conf = sanitize_steps(["sudo dpkg --configure -a"])
        return {
            "diagnosis": "La base de paquets dpkg a été interrompue pendant une installation précédente.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:dpkg_interrupted",
        }
    if "could not get lock" in blob or "unable to acquire the dpkg frontend lock" in blob or "verrou apt" in n or "lock frontend" in blob:
        steps, conf = sanitize_steps(["ps aux | grep -E 'apt|dpkg' | grep -v grep"])
        return {
            "diagnosis": "Un autre processus apt/dpkg détient actuellement le verrou de gestion des paquets.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:apt_lock",
        }
    m_mod = re.search(r"No module named ['\"]?([a-zA-Z0-9_.-]+)['\"]?", stderr or "")
    if m_mod:
        pkg = m_mod.group(1).split(".")[0]
        steps, conf = sanitize_steps([f"python3 -m pip install {pkg}"])
        return {
            "diagnosis": f"Le module Python « {pkg} » n'est pas installé dans l'environnement actif.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:python_module_missing",
        }
    if "no space left on device" in blob or "disque plein" in n:
        steps, conf = sanitize_steps(["df -h", "du -sh ~/.cache 2>/dev/null || true"])
        return {
            "diagnosis": "La partition disque manque d'espace libre. Inspectez d'abord l'occupation avant toute suppression manuelle.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:disk_full",
        }
    if "address already in use" in blob or "port already in use" in blob or "eaddrinuse" in blob:
        steps, conf = sanitize_steps(["ss -tulnp | head -n 20"])
        return {
            "diagnosis": "Le port demandé est déjà utilisé par un autre processus.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:port_in_use",
        }
    if "command not found" in blob or "commande introuvable" in blob:
        m_cmd = re.search(r"(?:bash:|sh:|zsh:)?\s*([a-zA-Z0-9._-]+):\s*command not found", stderr or "")
        hint = m_cmd.group(1) if m_cmd else (command.split()[0] if command.strip() else "")
        cands = [f"which {hint}" if hint else "echo $PATH"]
        if hint:
            cands.append(f"apt-cache search ^{hint}$ | head -n 5")
        steps, conf = sanitize_steps(cands)
        return {
            "diagnosis": f"La commande « {hint or 'demandée'} » est introuvable dans le PATH.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:command_not_found",
        }
    if "permission denied" in blob or "permission non accordee" in n:
        target = command.split()[-1] if len(command.split()) > 1 else "."
        cands = [f"ls -la {target}"]
        if command.strip() and not command.strip().startswith("sudo"):
            cands.append(f"sudo {command.strip()}")
        steps, conf = sanitize_steps(cands)
        return {
            "diagnosis": "Droits insuffisants pour accéder à la ressource ou exécuter la commande.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:permission_denied",
        }
    if "temporary failure resolving" in blob or "network is unreachable" in blob or "name or service not known" in blob:
        steps, conf = sanitize_steps(["ip -brief addr", "ping -c 2 1.1.1.1"])
        return {
            "diagnosis": "Problème de connectivité réseau ou de résolution DNS.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:network_dns",
        }
    if "non-fast-forward" in blob or "merge conflict" in blob or "conflit de fusion" in n:
        steps, conf = sanitize_steps(["git status", "git pull --rebase"])
        return {
            "diagnosis": "Le dépôt Git local est désynchronisé ou présente un conflit à résoudre.",
            "steps": steps,
            "requires_confirmation": conf,
            "source": "rule:git_conflict",
        }
    return None


def diagnose_safely(stderr_or_text: str, command: str = "", gateway: Any = None, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Diagnostique un échec (needs_info -> règles existantes -> règles étendues -> modèle IA filtré)."""
    ctx = context or {}
    text = (stderr_or_text or "").strip()
    cmd = (command or str(ctx.get("command", ""))).strip()
    n = _norm(text)

    if (not text or n in _VAGUE) and not cmd:
        return {
            "needs_info": {
                "question": "Quelle commande a échoué et quel est le message d'erreur exact ?",
                "missing_fields": ["command", "error"],
                "resume_context": {"original_text": text},
            }
        }

    # 1. Règles d'origine de pilote.agents.repair.by_rule si présentes
    legacy_result: dict[str, Any] | None = None
    try:
        from pilote.agents.repair import by_rule
        orig = by_rule(cmd, text)
        if orig:
            steps, conf = sanitize_steps(orig.get("steps", []))
            legacy_result = {
                "diagnosis": str(orig.get("diagnosis", "")),
                "steps": steps,
                "requires_confirmation": conf,
                "command": cmd,
                "source": "rule:legacy",
            }
            if steps:
                return legacy_result
    except Exception:
        pass

    # 2. Catalogue étendu local (complète aussi un rule:legacy sans étape exécutable)
    ruled = local_repair_rules(cmd, text)
    if ruled:
        if legacy_result and legacy_result["diagnosis"]:
            return {**ruled, "diagnosis": legacy_result["diagnosis"], "command": cmd}
        return {**ruled, "command": cmd}

    if legacy_result:
        return legacy_result

    # 3. Modèle IA si disponible
    if gateway is not None:
        try:
            from pilote.agents.repair import diagnose
            failure = {
                "goal": ctx.get("goal", text),
                "command": cmd or "inconnue",
                "exit_code": ctx.get("exit_code", 1),
                "stderr": text,
            }
            ai = diagnose(gateway, failure, ctx.get("recent", []))
            steps, conf = sanitize_steps(ai.get("steps", []))
            return {
                "diagnosis": str(ai.get("diagnosis", "Diagnostic IA disponible.")),
                "steps": steps,
                "requires_confirmation": conf,
                "command": cmd,
                "source": "model",
            }
        except Exception as exc:
            return {
                "diagnosis": "Aucune règle locale trouvée et le modèle est indisponible pour le moment.",
                "steps": [],
                "requires_confirmation": False,
                "command": cmd,
                "source": "rule-missing",
                "model_error": str(exc)[:140],
            }

    return {
        "diagnosis": "Aucune règle déterministe locale ne correspond à cette erreur. Relancez sans --offline pour un diagnostic IA.",
        "steps": [],
        "requires_confirmation": False,
        "command": cmd,
        "source": "rule-missing",
    }
