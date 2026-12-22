"""Runner d'exécution RÉELLE NEXORA via pilote.bus.client.EngineClient + pilote-guard."""
from __future__ import annotations

import argparse
import re
import sys
import time
import uuid
from typing import Any, Callable

from pilote.agents.orchestrator import (
    _CANCEL_WORDS,
    _CONFIRM_WORDS,
    _EMAIL_RE,
    _EMAIL_TRUNC_RE,
    _TrackingGateway,
    _is_emergency_stop,
)
from pilote.agents.registry import run_agent

_REAL_ACTIONS = {
    "date",
    "pwd",
    "notify",
    "set_volume",
    "open_folder",
    "open_app",
    "open_url",
    "run_command",
    "move_to_trash",
    "write_file",
    "launch_program",
}


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def interpret_engine_response(resp: dict[str, Any]) -> dict[str, Any]:
    """Normalise une réponse JSON de pilote-engine en verdict vérifié."""
    decision = str(resp.get("decision") or "").lower()
    if decision in ("confirm", "ask"):
        return {
            "status": "awaiting_confirmation",
            "decision": "confirm",
            "confirmation_id": resp.get("confirmation_id"),
            "reason": str(resp.get("reason") or resp.get("message") or "Confirmation exigée par le Garde Rust."),
            "command": resp.get("command") or resp.get("preview") or "",
            "raw": resp,
        }
    if decision in ("block", "deny", "refuse", "blocked"):
        return {
            "status": "blocked",
            "decision": "block",
            "error": str(resp.get("reason") or resp.get("error") or "Refusé par pilote-guard."),
            "raw": resp,
        }
    if decision == "error" or (resp.get("error") and resp.get("exit_code") is None):
        return {
            "status": "failed",
            "decision": decision or "error",
            "error": str(resp.get("error") or resp.get("reason") or "Erreur moteur"),
            "raw": resp,
        }
    if resp.get("timeout"):
        return {
            "status": "failed",
            "decision": decision or "allow",
            "error": "Délai dépassé dans pilote-engine.",
            "raw": resp,
        }
    exit_code = resp.get("exit_code")
    stdout = str(resp.get("stdout") or "").strip()
    stderr = str(resp.get("stderr") or "").strip()
    dry_run = bool(resp.get("dry_run", False))
    if exit_code is None or exit_code == 0:
        return {
            "status": "success",
            "decision": decision or "allow",
            "exit_code": 0 if exit_code is None else exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "dry_run": dry_run,
            "executed": not dry_run,
            "raw": resp,
        }
    return {
        "status": "failed",
        "decision": decision or "allow",
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "dry_run": dry_run,
        "executed": not dry_run,
        "error": stderr or f"Code de sortie {exit_code}",
        "raw": resp,
    }


def _clean_error_text(raw_err: str) -> str:
    """Extrait l'erreur utile sans le bruit de CLI apt (WARNING: apt does not have a stable CLI interface)."""
    lines = []
    for line in (raw_err or "").splitlines():
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        if low.startswith("warning: apt does not have a stable cli interface"):
            continue
        lines.append(s)
    if not lines:
        return (raw_err or "erreur inconnue").strip()[:180]
    for line in reversed(lines):
        if any(k in line.lower() for k in ("erreur", "error", "impossible", "échec", "failed", "not found", "permission denied", "introuvable", "interrupted")):
            return line[:180]
    return lines[-1][:180]


def _summarize_command_success(command: str, stdout: str) -> str:
    """Résume le résultat d'une commande réussie sans recopier la commande ni le journal brut."""
    cmd_low = (command or "").strip().lower()
    m_install = re.search(r"\bapt(?:-get)?\s+install\b(?:\s+-\w+)*\s+(.+)$", cmd_low)
    if m_install:
        pkgs = " ".join(p for p in m_install.group(1).split() if not p.startswith("-")).strip()
        if pkgs:
            return f"installation de {pkgs} réussie"
    if re.search(r"\bapt(?:-get)?\s+(?:update|upgrade|clean|autoremove)\b", cmd_low):
        return "maintenance des paquets effectuée"
    if re.search(r"\bapt(?:-get)?\s+(?:remove|purge)\b", cmd_low):
        return "désinstallation effectuée"
    # Sortie courte et propre : on la garde si elle ne ressemble pas à des logs de progression apt/dpkg
    clean = " ".join(line.strip() for line in (stdout or "").splitlines() if line.strip())
    noise = ("lecture de la base de données", "dépaquetage", "paramétrage de", "réception de", "sélection du paquet", "triggers")
    if clean and len(clean) <= 140 and not any(n in clean.lower() for n in noise):
        return f"résultat : {clean}"
    return "action effectuée"


def _describe_real_task(t: dict[str, Any]) -> str:
    ag = t.get("agent", "agent")
    st = t.get("status", "unknown")
    claimed = t.get("claimed_by_agent") or {}
    act = str(claimed.get("action") or "")
    params = claimed.get("params") if isinstance(claimed.get("params"), dict) else {}
    stdout = str(claimed.get("stdout") or "").strip()
    dry_run = bool(claimed.get("dry_run", False))
    suffix = " (simulation moteur)" if dry_run else ""

    if st == "blocked":
        reason = str(t.get("error") or "interdit par sécurité").strip()
        return f"une action a été bloquée par le Garde Rust ({reason})"
    if st == "cancelled":
        return f"une action a été annulée à votre demande"
    if st == "skipped":
        return f"une tâche a été ignorée ({t.get('error') or 'en attente'})"
    if st == "failed":
        err = _clean_error_text(str(t.get("error") or "erreur inconnue"))
        return f"une action a échoué : {err}"
    if ag == "repair":
        diag = str(claimed.get("diagnosis") or "").strip()
        return f"cause probable : {diag}" if diag else ""
    if ag == "investigator":
        return str(claimed.get("final") or stdout or "").strip()
    if act == "date" and stdout:
        return f"il est {stdout}"
    if act == "pwd" and stdout:
        return f"dossier courant : {stdout}"
    if act == "write_file":
        mode_lbl = "mis à jour" if params.get("mode") == "append" else "créé"
        return f"fichier « {params.get('path', '')} » {mode_lbl}{suffix}"
    if act == "set_volume":
        if "delta" in params:
            return f"volume ajusté de {params['delta']:+d} %{suffix}"
        if "percent" in params:
            return f"volume réglé à {params['percent']} %{suffix}"
    if act == "open_folder":
        return f"dossier « {params.get('folder', '')} » ouvert{suffix}"
    if act == "open_url":
        return f"page {params.get('url', 'demandée')} ouverte{suffix}"
    if act == "move_to_trash":
        return f"« {params.get('path', '')} » mis à la corbeille{suffix}"
    if act == "run_command":
        return _summarize_command_success(str(params.get("command") or ""), stdout) + suffix
    if ag == "browser":
        return f"tâche navigateur effectuée{suffix}"
    return f"action effectuée{suffix}"


class RealEcosystemRunner:
    """Connecte directement classifier -> pilote-engine (réel) -> repair / language."""

    def __init__(
        self,
        engine_client: Any,
        *,
        gateways: dict[str, Any] | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.eng = engine_client
        self.gateways = dict(gateways or {})
        self.on_progress = on_progress
        self.history: list[dict[str, str]] = []
        self.verified_results: list[dict[str, Any]] = []
        self.pending_confirmation: dict[str, Any] | None = None
        self.pending_needs_info: dict[str, Any] | None = None

    def reset(self) -> None:
        self.history.clear()
        self.verified_results.clear()
        self.pending_confirmation = None
        self.pending_needs_info = None

    def _gw(self, role: str) -> _TrackingGateway | None:
        raw_gw = self.gateways.get(role)
        if raw_gw is None:
            return None
        return raw_gw if isinstance(raw_gw, _TrackingGateway) else _TrackingGateway(raw_gw)

    @staticmethod
    def _model_label(gw: _TrackingGateway | None, fallback: str = "pilote-engine (réel)") -> str:
        if gw is not None and gw.calls:
            labels = []
            for c in gw.calls:
                lbl = f"{c['provider']}/{c['model']}"
                if lbl not in labels:
                    labels.append(lbl)
            return ", ".join(labels)
        return fallback

    def _emit(
        self,
        events: list[dict[str, Any]],
        event_type: str,
        src: str,
        dst: str,
        task_id: str,
        detail: str = "",
        *,
        model: str = "",
        duration_ms: int | None = None,
    ) -> None:
        entry: dict[str, Any] = {"event": event_type, "from": src, "to": dst, "task_id": task_id, "detail": detail}
        if model:
            entry["model"] = model
        if duration_ms is not None:
            entry["duration_ms"] = duration_ms
        events.append(entry)

    def _remember(self, result_dict: dict[str, Any]) -> None:
        if result_dict.get("verified_by_system"):
            self.verified_results.append(result_dict)
            if len(self.verified_results) > 12:
                self.verified_results = self.verified_results[-12:]

    def _build_reply(self, tasks: list[dict[str, Any]], chat_reply: str | None = None) -> str:
        # Une seule synthèse propre : si language a répondu normalement, on ne duplique plus avec un « Bilan réel ».
        action_tasks = [t for t in tasks if t.get("agent") != "language"]
        details = [d for t in action_tasks for d in [_describe_real_task(t)] if d]
        summary = ("; ".join(details).capitalize() + ".") if details else ""
        reply_clean = (chat_reply or "").strip()
        is_fallback = (
            not reply_clean
            or reply_clean.startswith("Je n'arrive pas à joindre le modèle")
            or (details and reply_clean.startswith("Je n'ai exécuté aucune action"))
        )
        if not is_fallback:
            return reply_clean
        if summary:
            return summary
        return reply_clean or "Traitement terminé."

    def _envelope(
        self,
        request_id: str,
        status: str,
        reply: str,
        tasks: list[dict[str, Any]],
        events: list[dict[str, Any]],
        started_at: float,
        pending: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        models_used: list[str] = []
        for e in events:
            m = e.get("model")
            if m and m not in models_used:
                models_used.append(m)
        return {
            "request_id": request_id,
            "status": status,
            "reply": reply,
            "tasks": tasks,
            "events": events,
            "models_used": models_used,
            "total_ms": int((time.perf_counter() - started_at) * 1000),
            "pending": pending,
        }

    def _engine_exec_cb(self, command: str, launch: bool = False) -> dict[str, Any]:
        action = "launch_program" if launch else "run_command"
        resp = self.eng.submit(action, {"command": command}, task_id=str(uuid.uuid4()))
        v = interpret_engine_response(resp)
        if v["status"] == "success":
            return {"status": "ok", "output": v.get("stdout", ""), "stderr": v.get("stderr", ""), "dry_run": v.get("dry_run", False)}
        return {"status": "error", "error": v.get("error") or v.get("reason") or f"decision={v['decision']}"}

    def _finalize_task(
        self,
        request_id: str,
        tid: str,
        agent: str,
        action: str,
        params: dict[str, Any],
        verdict: dict[str, Any],
        dur_ms: int,
        events: list[dict[str, Any]],
        results: list[dict[str, Any]],
        statuses: dict[str, str],
    ) -> None:
        st = verdict["status"]
        rdict = {
            "request_id": request_id,
            "task_id": tid,
            "agent": agent,
            "status": st,
            "claimed_by_agent": {
                "action": action,
                "params": params,
                "decision": verdict.get("decision"),
                "exit_code": verdict.get("exit_code"),
                "stdout": verdict.get("stdout", ""),
                "stderr": verdict.get("stderr", ""),
                "dry_run": verdict.get("dry_run", False),
                "executed": verdict.get("executed", False),
            },
            "verified_by_system": True,
            "objective_reached": st == "success" and not verdict.get("dry_run", False),
            "error": verdict.get("error"),
            "duration_ms": dur_ms,
            "model_used": "pilote-engine (réel)",
        }
        results.append(rdict)
        statuses[tid] = st
        self._remember(rdict)
        self._emit(events, "completed", agent, "runner", tid, f"{action} -> {st}", model="pilote-engine (réel)", duration_ms=dur_ms)

        # Handoff automatique vers repair sur vrai échec (exit_code != 0 / stderr)
        if st == "failed" and rdict.get("error"):
            rep_tid = f"{tid}_repair"
            err_msg = str(rdict["error"])
            cmd = str(params.get("command") or action)
            self._emit(events, "handoff_repair", agent, "repair", rep_tid, err_msg[:120])
            rep_gw = self._gw("repair")
            t_rep = time.perf_counter()
            rep_resp = run_agent("repair", err_msg, context={"command": cmd}, gateway=rep_gw, offline=False)
            rep_dur = int((time.perf_counter() - t_rep) * 1000)
            rep_dict = rep_resp.to_protocol_dict()
            rep_dict["task_id"] = rep_tid
            rep_dict["request_id"] = request_id
            rep_dict["duration_ms"] = rep_dur
            rep_model = self._model_label(rep_gw, fallback="local (règles repair)")
            rep_dict["model_used"] = rep_model
            results.append(rep_dict)
            statuses[rep_tid] = str(rep_dict["status"])
            self._remember(rep_dict)
            self._emit(events, "completed", "repair", "runner", rep_tid, statuses[rep_tid], model=rep_model, duration_ms=rep_dur)

    def _run_plan(
        self,
        request_id: str,
        queue: list[dict[str, Any]],
        *,
        chat_text: str | None,
        context: dict[str, Any] | None,
        events: list[dict[str, Any]],
        done_results: list[dict[str, Any]] | None = None,
        status_by_id: dict[str, str] | None = None,
        started_at: float,
    ) -> dict[str, Any]:
        results = list(done_results or [])
        statuses = dict(status_by_id or {})
        action_tasks = [t for t in queue if str(t.get("agent", "language")) != "language"]
        lang_tasks = [t for t in queue if str(t.get("agent", "language")) == "language"]
        ordered = [*action_tasks, *lang_tasks]

        for idx, task in enumerate(ordered):
            tid = str(task.get("id", f"t{idx + 1}"))
            agent = str(task.get("agent", "language"))
            action = str(task.get("action", ""))
            params = dict(task.get("params") or {})
            deps = list(task.get("depends_on") or [])

            if agent == "language":
                continue

            bad_deps = [d for d in deps if statuses.get(d) != "success"]
            if bad_deps:
                reason = f"Dépendance non satisfaite : {', '.join(bad_deps)}"
                skipped = {
                    "request_id": request_id,
                    "task_id": tid,
                    "agent": agent,
                    "status": "skipped",
                    "claimed_by_agent": {"action": action, "reason": reason},
                    "verified_by_system": True,
                    "objective_reached": False,
                    "error": reason,
                }
                results.append(skipped)
                statuses[tid] = "skipped"
                self._emit(events, "skipped", "runner", agent, tid, reason)
                continue

            if agent == "vision":
                skipped = {
                    "request_id": request_id,
                    "task_id": tid,
                    "agent": "vision",
                    "status": "skipped",
                    "claimed_by_agent": {"action": action, "reason": "Vision en attente"},
                    "verified_by_system": True,
                    "objective_reached": False,
                    "error": "Agent vision en attente.",
                }
                results.append(skipped)
                statuses[tid] = "skipped"
                self._emit(events, "skipped", "runner", "vision", tid, "en attente")
                continue

            if agent == "core-guard" and action == "emergency_stop":
                self.pending_confirmation = None
                self.pending_needs_info = None
                self.eng.emergency_stop()
                self._emit(events, "emergency_stop", "runner", "pilote-engine", tid, "Arrêt d'urgence envoyé")
                return self._envelope(request_id, "emergency_stop", "Arrêt d'urgence envoyé au moteur Rust.", results, events, started_at)

            if agent == "investigator":
                goal = str(params.get("goal") or "").strip()
                self._emit(events, "dispatched", "runner", "investigator", tid, "investigate (réel)")
                inv_gw = self._gw("investigator")
                t0 = time.perf_counter()
                iresp = run_agent("investigator", goal, context=context, gateway=inv_gw, engine=self._engine_exec_cb, offline=False)
                dur = int((time.perf_counter() - t0) * 1000)
                idict = iresp.to_protocol_dict()
                idict["task_id"] = tid
                idict["request_id"] = request_id
                idict["duration_ms"] = dur
                mlbl = self._model_label(inv_gw, fallback="local + pilote-engine")
                idict["model_used"] = mlbl
                results.append(idict)
                statuses[tid] = str(idict["status"])
                self._remember(idict)
                self._emit(events, "completed", "investigator", "runner", tid, statuses[tid], model=mlbl, duration_ms=dur)
                continue

            if agent == "repair":
                err = str(params.get("error") or params.get("goal") or "").strip()
                cmd = str(params.get("command") or "")
                self._emit(events, "dispatched", "runner", "repair", tid, "repair_task")
                rep_gw = self._gw("repair")
                t0 = time.perf_counter()
                rresp = run_agent("repair", err, context={"command": cmd}, gateway=rep_gw, offline=False)
                dur = int((time.perf_counter() - t0) * 1000)
                rdict = rresp.to_protocol_dict()
                rdict["task_id"] = tid
                rdict["request_id"] = request_id
                rdict["duration_ms"] = dur
                mlbl = self._model_label(rep_gw, fallback="local (règles repair)")
                rdict["model_used"] = mlbl
                results.append(rdict)
                statuses[tid] = str(rdict["status"])
                self._remember(rdict)
                self._emit(events, "completed", "repair", "runner", tid, statuses[tid], model=mlbl, duration_ms=dur)
                continue

            # Actions système / navigateur : soumission DIRECTE au moteur Rust + pilote-guard
            if action in _REAL_ACTIONS:
                self._emit(events, "dispatched", "runner", "pilote-engine", tid, f"{action} {params}")
                t0 = time.perf_counter()
                raw_resp = self.eng.submit(action, params, task_id=str(uuid.uuid4()))
                dur = int((time.perf_counter() - t0) * 1000)
                verdict = interpret_engine_response(raw_resp)
                if verdict["status"] == "awaiting_confirmation" and verdict.get("confirmation_id"):
                    q = f"Confirmation du Garde Rust pour [{agent}] « {action} » : {verdict['reason']} (oui / non)"
                    self.pending_confirmation = {
                        "request_id": request_id,
                        "task_id": tid,
                        "agent": agent,
                        "action": action,
                        "params": params,
                        "confirmation_id": verdict["confirmation_id"],
                        "remaining_queue": ordered[idx + 1 :],
                        "chat_text": chat_text,
                        "context": context,
                        "done_results": results,
                        "status_by_id": statuses,
                    }
                    self._emit(events, "awaiting_confirmation", "pilote-engine", "user", tid, q, model="pilote-guard (Rust)", duration_ms=dur)
                    return self._envelope(
                        request_id,
                        "awaiting_confirmation",
                        q,
                        results,
                        events,
                        started_at,
                        pending={"kind": "confirmation", "task_id": tid, "confirmation_id": verdict["confirmation_id"], "question": q},
                    )
                self._finalize_task(request_id, tid, agent, action, params, verdict, dur, events, results, statuses)
                continue

            # Action navigateur interactive non cataloguée côté moteur (ex: browser_task Playwright)
            skipped = {
                "request_id": request_id,
                "task_id": tid,
                "agent": agent,
                "status": "skipped",
                "claimed_by_agent": {"action": action, "params": params, "reason": "Exécuteur Playwright pas encore branché en réel"},
                "verified_by_system": True,
                "objective_reached": False,
                "error": f"Action « {action} » non encore branchée en exécution réelle.",
            }
            results.append(skipped)
            statuses[tid] = "skipped"
            self._emit(events, "skipped", "runner", agent, tid, f"{action} (non branché)")

        # Synthèse finale via language (si gateway présent)
        chat_reply: str | None = None
        lang_gw = self._gw("language")
        action_results = [t for t in results if t.get("agent") != "language"]
        details = [d for t in action_results for d in [_describe_real_task(t)] if d]
        if lang_gw is not None and (chat_text or details):
            if details and chat_text:
                prompt = (
                    f"Fais une synthèse courte et naturelle en français (2 à 3 phrases max, sans markdown). "
                    f"Réponds à « {chat_text} » et résume simplement ce qui a été fait d'après : {' ; '.join(details)}. "
                    f"Ne cite jamais le nom interne des commandes ni les logs de progression. "
                    f"Si une action a échoué ou été bloquée, précise brièvement pourquoi. N'invente rien."
                )
            elif details:
                prompt = (
                    f"Fais une synthèse courte et naturelle en français (1 à 3 phrases, sans markdown) de ce qui a été fait : "
                    f"{' ; '.join(details)}. "
                    f"Ne cite jamais le nom interne des commandes ni les logs bruts. "
                    f"Si une action a échoué ou été bloquée, explique brièvement pourquoi. N'invente rien."
                )
            else:
                prompt = str(chat_text or "")
            lang_tid = "t_lang"
            self._emit(events, "dispatched", "runner", "language", lang_tid, "synthesize")
            t0 = time.perf_counter()
            lresp = run_agent(
                "language",
                prompt,
                context={"history": list(self.history), "verified_results": list(self.verified_results)},
                gateway=lang_gw,
                offline=False,
            )
            dur = int((time.perf_counter() - t0) * 1000)
            ldict = lresp.to_protocol_dict()
            ldict["task_id"] = lang_tid
            ldict["request_id"] = request_id
            ldict["duration_ms"] = dur
            mlbl = self._model_label(lang_gw, fallback="language")
            ldict["model_used"] = mlbl
            results.append(ldict)
            statuses[lang_tid] = str(ldict["status"])
            chat_reply = str((ldict.get("claimed_by_agent") or {}).get("text", "")).strip() or None
            self._emit(events, "completed", "language", "runner", lang_tid, statuses[lang_tid], model=mlbl, duration_ms=dur)

        action_statuses = [s for tid, s in statuses.items() if tid != "t_lang"]
        overall = "success"
        if any(s == "failed" for s in action_statuses):
            overall = "failed"
        elif action_statuses and all(s == "blocked" for s in action_statuses):
            overall = "blocked"

        reply = self._build_reply(results, chat_reply=chat_reply)
        self.history.append({"role": "user", "content": chat_text or ""})
        self.history.append({"role": "assistant", "content": reply})
        if len(self.history) > 30:
            self.history = self.history[-30:]
        return self._envelope(request_id, overall, reply, results, events, started_at)

    def handle(self, user_text: str, *, context: dict[str, Any] | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        raw = (user_text or "").strip()
        request_id = _new_id("REAL")
        events: list[dict[str, Any]] = []

        if not raw:
            return self._envelope(request_id, "needs_info", "Que souhaitez-vous exécuter ?", [], events, started)

        if _is_emergency_stop(raw):
            self.pending_confirmation = None
            self.pending_needs_info = None
            self.eng.emergency_stop()
            self._emit(events, "emergency_stop", "user", "pilote-engine", "t0", raw)
            return self._envelope(request_id, "emergency_stop", "Arrêt d'urgence envoyé au moteur Rust.", [], events, started)

        if self.pending_confirmation is not None:
            pend = self.pending_confirmation
            low = raw.lower()
            if low in _CONFIRM_WORDS or low in _CANCEL_WORDS:
                yes = low in _CONFIRM_WORDS
                self.pending_confirmation = None
                self._emit(events, "confirmed" if yes else "cancelled", "user", "pilote-engine", pend["task_id"], raw)
                results = list(pend.get("done_results") or [])
                statuses = dict(pend.get("status_by_id") or {})
                t0 = time.perf_counter()
                resp = self.eng.confirm(pend["confirmation_id"], yes=yes)
                dur = int((time.perf_counter() - t0) * 1000)
                if yes:
                    verdict = interpret_engine_response(resp)
                    self._finalize_task(pend["request_id"], pend["task_id"], pend["agent"], pend["action"], pend["params"], verdict, dur, events, results, statuses)
                else:
                    cancelled = {
                        "request_id": pend["request_id"],
                        "task_id": pend["task_id"],
                        "agent": pend["agent"],
                        "status": "cancelled",
                        "claimed_by_agent": {"action": pend["action"], "params": pend["params"]},
                        "verified_by_system": True,
                        "objective_reached": False,
                        "error": "Refusé par l'utilisateur.",
                    }
                    results.append(cancelled)
                    statuses[pend["task_id"]] = "cancelled"
                    self._remember(cancelled)
                return self._run_plan(
                    pend["request_id"],
                    list(pend.get("remaining_queue") or []),
                    chat_text=pend.get("chat_text"),
                    context=pend.get("context"),
                    events=events,
                    done_results=results,
                    status_by_id=statuses,
                    started_at=started,
                )
            # Autre message : refuse proprement l'ancienne confirmation et traite la nouvelle demande
            self.eng.confirm(pend["confirmation_id"], yes=False)
            self.pending_confirmation = None
            self._emit(events, "cancelled", "runner", "pilote-engine", pend["task_id"], "Remplacé par une nouvelle demande")

        if self.pending_needs_info is not None:
            pend = self.pending_needs_info
            low = raw.lower()
            if low in _CANCEL_WORDS:
                self.pending_needs_info = None
                return self._envelope(request_id, "success", "Demande en attente annulée.", [], events, started)
            orig = str(pend.get("original_text") or "")
            self.pending_needs_info = None
            m_mail = _EMAIL_RE.search(raw)
            m_trunc = _EMAIL_TRUNC_RE.search(orig) if orig else None
            if m_mail and m_trunc:
                raw = _EMAIL_TRUNC_RE.sub(m_mail.group(0), orig)
            elif m_trunc:
                m_tld = re.search(r"\.([a-zA-Z]{2,10})\b", raw)
                if m_tld:
                    prefix = re.sub(r"\.{2,}$", "", m_trunc.group(0)).rstrip(".")
                    raw = _EMAIL_TRUNC_RE.sub(f"{prefix}.{m_tld.group(1).lower()}", orig)
                else:
                    raw = _EMAIL_TRUNC_RE.sub(raw, orig)
            elif orig:
                raw = f"{orig} (précision utilisateur : {raw})"

        self._emit(events, "received", "user", "classifier", "t0", raw[:120])
        cls_gw = self._gw("classifier")
        t0 = time.perf_counter()
        cresp = run_agent("classifier", raw, context=context, gateway=cls_gw, offline=False)
        dur = int((time.perf_counter() - t0) * 1000)
        cdict = cresp.to_protocol_dict()
        claimed = cdict.get("claimed_by_agent") or {}
        cls_model = self._model_label(cls_gw, fallback="classifier")

        if cdict.get("status") == "needs_info" and cdict.get("needs_info"):
            ni = cdict["needs_info"]
            self.pending_needs_info = {"original_text": raw, "needs_info": ni}
            self._emit(events, "needs_info", "classifier", "user", "t1", ni.get("question", ""), model=cls_model, duration_ms=dur)
            return self._envelope(request_id, "needs_info", str(ni.get("question", "Pouvez-vous préciser ?")), [cdict], events, started, pending=ni)

        plan = list(claimed.get("dispatch") or [])
        kind = str(claimed.get("kind", "chat"))
        chat_text = claimed.get("chat_text") or (raw if kind in ("chat", "unclear") else None)
        targets = ", ".join(str(t.get("agent", "?")) for t in plan) if plan else "language"
        self._emit(events, "classified", "classifier", "runner", "t0", f"{kind} -> [{targets}] ({len(plan)} tâche(s))", model=cls_model, duration_ms=dur)

        return self._run_plan(request_id, plan, chat_text=chat_text, context=context, events=events, started_at=started)


def _build_gateways() -> dict[str, Any]:
    from pilote.gateway.factory import build_gateway
    gws: dict[str, Any] = {}
    for role in ("classifier", "language", "investigator", "repair"):
        try:
            gws[role] = build_gateway(role=role)
        except Exception:
            gws[role] = None
    return gws


def main() -> int:
    from pilote.bus.client import EngineClient, EngineError

    parser = argparse.ArgumentParser(description="Exécution RÉELLE NEXORA via pilote-engine + pilote-guard")
    parser.add_argument("--socket", help="Chemin du socket Unix de pilote-engine")
    parser.add_argument("--show-events", action="store_true", help="Afficher la trace complète (agent, modèle, durée)")
    parser.add_argument("--check-engine", action="store_true", help="Vérifier uniquement que pilote-engine est joignable")
    parser.add_argument("--text", help="Exécuter une seule demande réelle")
    args = parser.parse_args()

    client = EngineClient(path=args.socket)
    def _on_progress(msg: dict[str, Any]) -> None:
        line = msg.get("line") or msg.get("output") or msg.get("message") or ""
        if line:
            print(f"  [direct] {line}", flush=True)
    client.on_progress = _on_progress

    try:
        client.connect()
    except EngineError as exc:
        print(f"ERREUR : {exc}")
        print("Démarrez d'abord le moteur dans un autre terminal : tools/dev.sh engine-exec")
        return 1

    try:
        if args.check_engine:
            resp = client.submit("date", {})
            v = interpret_engine_response(resp)
            mode = "DRY-RUN (lancez tools/dev.sh engine-exec pour exécuter)" if v.get("dry_run") else "EXÉCUTION RÉELLE"
            print(f"OK pilote-engine joignable [{mode}] -> status={v['status']} stdout={v.get('stdout', '')!r}")
            return 0

        runner = RealEcosystemRunner(client, gateways=_build_gateways())

        def _display(out: dict[str, Any]) -> None:
            models = ", ".join(out.get("models_used") or []) or "pilote-engine"
            print(f"NEXORA RÉEL [{out['status']} | {out['total_ms']} ms | modèles: {models}] > {out['reply']}")
            if args.show_events:
                for e in out.get("events", []):
                    extra = []
                    if e.get("model"):
                        extra.append(f"modèle={e['model']}")
                    if "duration_ms" in e:
                        extra.append(f"{e['duration_ms']} ms")
                    sfx = f" ({', '.join(extra)})" if extra else ""
                    print(f"  · {e['from']} -> {e['to']} [{e['event']}] {e.get('detail', '')}{sfx}")

        if args.text:
            _display(runner.handle(args.text))
            return 0

        print("NEXORA — Mode RÉEL (pilote-engine + pilote-guard). Tapez 'reset' ou 'quit'.")
        while True:
            try:
                text = input("nexora-real> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text in ("quit", "exit"):
                break
            if text == "reset":
                runner.reset()
                print("Mémoire réinitialisée.")
                continue
            _display(runner.handle(text))
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
