"""ToolOrchestrator unique (inspiré codex-rs/core/src/tools/orchestrator.rs).

Pipeline uniforme pour toute exécution système :
1. Qualification : SKIP / NEEDS_APPROVAL / NEEDS_HUMAN_APPROVAL / FORBIDDEN
2. Tentative sandbox-first (bwrap si disponible et mode='auto'/'bwrap')
3. Retry-on-sandbox-denial : si le sandbox refuse l'accès, redemande une nouvelle
   approbation explicite (justification + prefix_rule) puis ré-exécute hors sandbox.
4. Contrôle stdin : toute écriture dans une session interactive déjà lancée est vérifiée.
"""
from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from nexora_intelligence.engine.unified_exec import UnifiedExecManager, bwrap_available


class ApprovalRequirement(str, Enum):
    SKIP = "skip"
    NEEDS_APPROVAL = "needs_approval"
    NEEDS_HUMAN_APPROVAL = "needs_human_approval"
    FORBIDDEN = "forbidden"


@dataclass
class ApprovalDecision:
    requirement: ApprovalRequirement
    reason: str = ""
    proposed_prefix: list[str] = field(default_factory=list)


# Refus absolus — même après confirmation, ne jamais exécuter
_FORBIDDEN_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/|/\*|~|\$HOME/?\*?)\s*($|[;&|])"), "Suppression récursive destructive de la racine ou du dossier personnel"),
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;"), "Fork bomb détectée"),
    (re.compile(r"\b(mkfs|wipefs|fdisk\s+/dev/sd|dd\s+.*of=/dev/sd)"), "Opération destructive sur périphérique disque"),
    (re.compile(r"\bchmod\s+-[a-zA-Z]*R\s+777\s+/\s*($|[;&|])"), "Altération critique des permissions système"),
    (re.compile(r"(curl|wget).*(\.ssh|id_rsa|id_ed25519|/etc/shadow)", re.I), "Tentative potentielle d'exfiltration de secrets"),
)

# Commandes critiques exigeant obligatoirement une approbation humaine explicite
_HUMAN_ONLY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(^|[;&|]\s*)sudo\b"), "Élévation de privilèges (sudo)"),
    (re.compile(r"\b(apt|apt-get|dpkg|snap|flatpak|pip|npm)\s+(install|remove|purge|uninstall|upgrade)\b"), "Modification de paquets logiciels"),
    (re.compile(r"\bsystemctl\s+(start|stop|restart|enable|disable|mask)\b"), "Modification d'un service système"),
    (re.compile(r"\b(killall|pkill\s+-9|reboot|shutdown|poweroff)\b"), "Arrêt critique de processus ou du système"),
    (re.compile(r"\brm\s+-[a-zA-Z]*r"), "Suppression récursive de fichiers"),
    (re.compile(r"\b(git\s+push\s+--force|git\s+reset\s+--hard)\b"), "Opération Git destructive"),
)

# Commandes en lecture seule sûres pouvant tourner sans confirmation (dans sandbox)
_READ_ONLY_HEADS: set[str] = {
    "ls", "ll", "find", "fd", "rg", "grep", "egrep", "fgrep", "cat", "head", "tail",
    "wc", "stat", "file", "du", "df", "pwd", "whoami", "id", "uname", "hostname",
    "date", "uptime", "free", "lscpu", "lsusb", "lsblk", "ip", "ss", "ps", "pgrep",
    "which", "whereis", "echo", "printf", "env", "printenv", "sort", "uniq", "cut",
    "tr", "awk", "jq", "sha256sum", "md5sum", "basename", "dirname", "realpath",
    "tree", "nmcli", "rfkill", "bluetoothctl", "amixer", "pactl", "upower",
}

# Sous-commandes git en lecture seule
_SAFE_GIT_SUBCOMMANDS: set[str] = {"status", "log", "diff", "show", "branch", "tag", "rev-parse", "remote"}

_WRITE_REDIRECT_RE = re.compile(r"(^|[^0-9])>{1,2}\s*[^&\s]")


def suggest_prefix_rule(cmd: str) -> list[str]:
    try:
        tokens = shlex.split(cmd.strip())
    except ValueError:
        tokens = cmd.strip().split()
    if not tokens:
        return []
    head = os.path.basename(tokens[0])
    if head in ("git", "apt", "apt-get", "systemctl", "nmcli", "docker", "cargo", "python3") and len(tokens) >= 2:
        return [head, tokens[1]]
    return [head]


def is_likely_read_only_command(cmd: str) -> bool:
    stripped = cmd.strip()
    if not stripped:
        return False
    if _WRITE_REDIRECT_RE.search(stripped):
        return False
    if any(tok in stripped for tok in ("$(", chr(96), "&&", "||", ";")):
        # Découpe simple et vérifie chaque segment
        parts = re.split(r"&&|\|\||;|\|", stripped)
    else:
        parts = stripped.split("|")
    for part in parts:
        p = part.strip()
        if not p:
            continue
        try:
            tokens = shlex.split(p)
        except ValueError:
            return False
        if not tokens:
            continue
        head = os.path.basename(tokens[0])
        if head == "git":
            if len(tokens) < 2 or tokens[1] not in _SAFE_GIT_SUBCOMMANDS:
                return False
            continue
        if head not in _READ_ONLY_HEADS:
            return False
    return True


class ToolOrchestrator:
    """Arbitre unique sécurité + sandbox + confirmations + mémoire prefix_rule."""

    def __init__(
        self,
        exec_manager: UnifiedExecManager | None = None,
        *,
        sandbox_mode: str = "auto",
        approval_policy: str = "on-request",
        confirm_fn: Callable[[str, str, list[str], bool], str] | None = None,
    ) -> None:
        """
        confirm_fn(action, reason, prefix_rule, human_only) -> "once" | "prefix" | "deny"
        (accepte aussi bool True -> "once", False -> "deny").
        """
        self.exec_manager = exec_manager or UnifiedExecManager()
        self.sandbox_mode = sandbox_mode  # "auto" | "bwrap" | "off"
        self.approval_policy = approval_policy  # "on-request" | "never" | "always"
        self.confirm_fn = confirm_fn
        self.approved_prefixes: set[tuple[str, ...]] = set()

    def _prefix_is_approved(self, cmd: str) -> bool:
        try:
            tokens = shlex.split(cmd.strip())
        except ValueError:
            tokens = cmd.strip().split()
        if not tokens:
            return False
        norm = [os.path.basename(tokens[0]), *tokens[1:]]
        for pref in self.approved_prefixes:
            if len(pref) <= len(norm) and tuple(norm[: len(pref)]) == pref:
                return True
        return False

    def classify_command(
        self,
        cmd: str,
        *,
        sandbox_permissions: str = "use_default",
    ) -> ApprovalDecision:
        for pat, reason in _FORBIDDEN_PATTERNS:
            if pat.search(cmd):
                return ApprovalDecision(ApprovalRequirement.FORBIDDEN, reason=reason)
        for pat, reason in _HUMAN_ONLY_PATTERNS:
            if pat.search(cmd):
                return ApprovalDecision(
                    ApprovalRequirement.NEEDS_HUMAN_APPROVAL,
                    reason=reason,
                    proposed_prefix=suggest_prefix_rule(cmd),
                )
        if self._prefix_is_approved(cmd):
            return ApprovalDecision(ApprovalRequirement.SKIP, reason="Préfixe déjà approuvé en session")
        if self.approval_policy == "always":
            return ApprovalDecision(
                ApprovalRequirement.NEEDS_APPROVAL,
                reason="Politique d'approbation stricte (always)",
                proposed_prefix=suggest_prefix_rule(cmd),
            )
        if sandbox_permissions == "require_escalated":
            return ApprovalDecision(
                ApprovalRequirement.NEEDS_APPROVAL,
                reason="Escalade hors sandbox demandée",
                proposed_prefix=suggest_prefix_rule(cmd),
            )
        if is_likely_read_only_command(cmd):
            return ApprovalDecision(ApprovalRequirement.SKIP, reason="Commande en lecture seule")
        # Si bwrap n'est pas installé, une commande non-lecture seule demande confirmation
        if self.sandbox_mode == "off" or not bwrap_available():
            return ApprovalDecision(
                ApprovalRequirement.NEEDS_APPROVAL,
                reason="Modification locale hors sandbox bwrap",
                proposed_prefix=suggest_prefix_rule(cmd),
            )
        return ApprovalDecision(
            ApprovalRequirement.SKIP,
            reason="Exécution sandboxée bwrap",
            proposed_prefix=suggest_prefix_rule(cmd),
        )

    def _ask(self, action: str, reason: str, prefix: list[str], *, human_only: bool) -> bool:
        if self.approval_policy == "never" and not human_only:
            return True
        if self.confirm_fn is None:
            return False
        raw = self.confirm_fn(action, reason, prefix, human_only)
        if isinstance(raw, bool):
            return raw
        choice = str(raw).strip().lower()
        if choice in ("prefix", "always", "t", "toujours"):
            if prefix and not human_only:
                self.approved_prefixes.add(tuple(prefix))
            return True
        return choice in ("once", "allow", "o", "oui", "y", "yes", "ok")

    def run_exec_command(
        self,
        args: dict[str, Any],
        *,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        cmd = str(args.get("cmd") or args.get("command") or "").strip()
        if not cmd:
            return {"ok": False, "error": "Paramètre 'cmd' vide.", "output": ""}
        workdir = args.get("workdir")
        tty = bool(args.get("tty", False))
        yield_ms = args.get("yield_time_ms")
        max_tokens = int(args.get("max_output_tokens") or 10_000)
        sandbox_permissions = str(args.get("sandbox_permissions") or "use_default")
        justification = str(args.get("justification") or "").strip()
        prefix_rule = args.get("prefix_rule")
        if isinstance(prefix_rule, list):
            prefix_rule = [str(x) for x in prefix_rule if str(x).strip()]
        else:
            prefix_rule = suggest_prefix_rule(cmd)

        decision = self.classify_command(cmd, sandbox_permissions=sandbox_permissions)
        if decision.requirement == ApprovalRequirement.FORBIDDEN:
            return {"ok": False, "blocked": True, "error": f"Commande interdite : {decision.reason}", "output": ""}

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "approval": decision.requirement.value,
                "reason": decision.reason,
                "output": f"[DRY-RUN] {cmd}",
            }

        human_only = decision.requirement == ApprovalRequirement.NEEDS_HUMAN_APPROVAL
        if decision.requirement in (ApprovalRequirement.NEEDS_APPROVAL, ApprovalRequirement.NEEDS_HUMAN_APPROVAL):
            q_reason = justification or decision.reason
            if not self._ask("exec_command", f"{q_reason} | cmd: {cmd}", prefix_rule, human_only=human_only):
                return {"ok": False, "denied": True, "error": f"Exécution refusée par l'utilisateur ({q_reason}).", "output": ""}

        # Tentative 1 : sandbox-first si disponible et non explicitement escaladé
        use_sandbox = (
            sandbox_permissions != "require_escalated"
            and decision.requirement != ApprovalRequirement.NEEDS_HUMAN_APPROVAL
            and self.sandbox_mode != "off"
            and bwrap_available()
        )
        res = self.exec_manager.exec_command(
            cmd,
            workdir=workdir,
            tty=tty,
            yield_time_ms=yield_ms,
            max_output_tokens=max_tokens,
            sandbox_mode="bwrap" if use_sandbox else "off",
            allow_network=(not use_sandbox) or sandbox_permissions == "with_additional_permissions",
        )

        # Tentative 2 : retry-on-sandbox-denial avec nouvelle confirmation explicite
        if use_sandbox and res.get("sandbox_denied"):
            retry_reason = f"Le sandbox a bloqué cette commande ({cmd[:80]}). Relancer hors sandbox ?"
            if not self._ask("exec_command [escalade]", retry_reason, prefix_rule, human_only=True):
                res["escalated"] = False
                res["error"] = "Accès bloqué par le sandbox et escalade refusée par l'utilisateur."
                return res
            res = self.exec_manager.exec_command(
                cmd,
                workdir=workdir,
                tty=tty,
                yield_time_ms=yield_ms,
                max_output_tokens=max_tokens,
                sandbox_mode="off",
                allow_network=True,
            )
            res["escalated"] = True
        if (
            res.get("exit_code") not in (None, 0)
            and ('"~/' in cmd or "'~/" in cmd or cmd.strip().endswith('"~"') or cmd.strip().endswith("'~'"))
        ):
            res["hint"] = (
                "Bash ne développe pas ~ à l'intérieur de guillemets. "
                "Utilisez un chemin absolu (ex: /home/user/...) ou \"$HOME/...\"."
            )
        return res

    def run_write_stdin(self, args: dict[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
        sid = args.get("session_id")
        if sid is None:
            return {"ok": False, "error": "Paramètre 'session_id' requis.", "output": ""}
        chars = str(args.get("chars") or "")
        if dry_run:
            return {"ok": True, "dry_run": True, "output": f"[DRY-RUN] write_stdin session={sid} len={len(chars)}"}
        # Revue stdin si écriture non vide dans une session escaladée (inspiré stdin_approval.rs)
        if chars and chars != "\x03":
            perms = self.exec_manager.get_session_permissions(int(sid))
            if perms is not None and not perms.sandboxed and self.approval_policy == "always":
                if not self._ask("write_stdin", f"Envoi clavier vers session #{sid} ({chars[:60]!r})", [], human_only=True):
                    return {"ok": False, "denied": True, "error": "Écriture stdin refusée par l'utilisateur.", "output": ""}
        return self.exec_manager.write_stdin(
            int(sid),
            chars,
            yield_time_ms=args.get("yield_time_ms"),
            max_output_tokens=int(args.get("max_output_tokens") or 10_000),
        )
