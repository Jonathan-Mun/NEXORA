"""Orchestrateur d'écosystème NEXORA v1 : communication inter-agents sans audio ni vision."""
from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Callable

from pilote.agents.registry import run_agent


class _TrackingGateway:
    """Enveloppe transparente autour d'un Gateway pour enregistrer fournisseur, modèle et latence."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.calls: list[dict[str, Any]] = []

    def reset_calls(self) -> None:
        self.calls.clear()

    def complete(self, req: Any) -> Any:
        t0 = time.perf_counter()
        resp = self._inner.complete(req)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        provider = str(getattr(resp, "provider", "") or "unknown")
        model = str(getattr(resp, "model", "") or "unknown")
        lat = int(getattr(resp, "latency_ms", elapsed_ms) or elapsed_ms)
        self.calls.append({"provider": provider, "model": model, "latency_ms": lat})
        return resp

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

_STOP_WORDS = (
    "stop",
    "arrete",
    "arrête",
    "arrete tout",
    "arrête tout",
    "stop arrete tout",
    "urgence",
    "annule tout",
)
_CANCEL_WORDS = ("annule", "annuler", "laisse tomber", "cancel", "non", "no", "noo", "nop", "nope", "nan", "refuse", "abandonne")
_CONFIRM_WORDS = ("oui", "ok", "d'accord", "daccord", "confirme", "confirmer", "valide", "valider", "vas-y", "vas y", "go")
_EMPTY_CONTENT_WORDS = ("rien", "vide", "aucun", "sans texte", "ne met rien", "ne mets rien", "ne met rien dedans", "ne mets rien dedans")
_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_EMAIL_TRUNC_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]*\.{2,}")


def _is_emergency_stop(text: str) -> bool:
    t = re.sub(r"[^a-zà-ÿ0-9 ]+", " ", (text or "").strip().lower())
    t = re.sub(r"\s+", " ", t).strip()
    return t in _STOP_WORDS or t.startswith("stop ")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def _format_task_payload(task: dict[str, Any]) -> str:
    agent = str(task.get("agent", ""))
    action = str(task.get("action", ""))
    params = dict(task.get("params") or {})
    if agent in ("execution", "browser"):
        return json.dumps({"action": action, "params": params}, ensure_ascii=False)
    if agent == "investigator":
        return str(params.get("goal", "")).strip()
    if agent == "repair":
        err = str(params.get("error") or params.get("goal") or "").strip()
        return err
    return str(params.get("text") or params.get("goal") or action)


class EcosystemOrchestrator:
    """Coordonne classifier -> agents spécialisés -> language avec bus d'événements et reprise."""

    def __init__(
        self,
        *,
        gateways: dict[str, Any] | None = None,
        engine: Callable[..., dict[str, Any]] | None = None,
        offline: bool = False,
        enable_vision: bool = False,
    ) -> None:
        self.gateways = dict(gateways or {})
        self.engine = engine
        self.offline = offline
        self.enable_vision = enable_vision
        self.history: list[dict[str, str]] = []
        self.verified_results: list[dict[str, Any]] = []
        self.pending_needs_info: dict[str, Any] | None = None
        self.pending_confirmation: dict[str, Any] | None = None

    def reset(self) -> None:
        self.history.clear()
        self.verified_results.clear()
        self.pending_needs_info = None
        self.pending_confirmation = None

    def _gw(self, role: str) -> _TrackingGateway | None:
        if self.offline:
            return None
        raw_gw = self.gateways.get(role)
        if raw_gw is None:
            return None
        return raw_gw if isinstance(raw_gw, _TrackingGateway) else _TrackingGateway(raw_gw)

    @staticmethod
    def _model_label(gw: _TrackingGateway | None, claimed: dict[str, Any] | None = None) -> str:
        if gw is not None and gw.calls:
            labels = []
            for c in gw.calls:
                lbl = f"{c['provider']}/{c['model']}"
                if lbl not in labels:
                    labels.append(lbl)
            return ", ".join(labels)
        src = str((claimed or {}).get("source", ""))
        if src == "local_rules" or src.startswith("rule:"):
            return f"local ({src})"
        if gw is None:
            return "local / sans modèle"
        return "local (aucun appel modèle)"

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
        entry: dict[str, Any] = {
            "event": event_type,
            "from": src,
            "to": dst,
            "task_id": task_id,
            "detail": detail,
        }
        if model:
            entry["model"] = model
        if duration_ms is not None:
            entry["duration_ms"] = duration_ms
        events.append(entry)

    def _remember_verified(self, result_dict: dict[str, Any]) -> None:
        if result_dict.get("verified_by_system"):
            self.verified_results.append(result_dict)
            if len(self.verified_results) > 12:
                self.verified_results = self.verified_results[-12:]

    @staticmethod
    def _describe_task(t: dict[str, Any]) -> str:
        ag = t.get("agent", "agent")
        st = t.get("status", "unknown")
        claimed = t.get("claimed_by_agent") or {}
        act = str(claimed.get("action") or "")
        params = claimed.get("params") if isinstance(claimed.get("params"), dict) else {}
        if st == "blocked":
            cmd = claimed.get("command") or params.get("command") or act
            return f"la commande « {cmd} » a été bloquée par sécurité ({t.get('error') or 'pré-Garde'})"
        if st == "cancelled":
            return f"l'action « {act or ag} » a été annulée à votre demande"
        if st == "skipped":
            return f"la tâche « {ag} » a été ignorée ({t.get('error') or claimed.get('reason') or 'en attente'})"
        if st == "failed":
            return f"la tâche « {act or ag} » a échoué ({t.get('error') or 'erreur inconnue'})"
        if ag == "repair":
            return f"diagnostic réparation : {claimed.get('diagnosis', 'proposé')} (étapes prêtes, confirmation requise si modification)"
        if ag == "investigator":
            return f"diagnostic système : {claimed.get('final') or claimed.get('category', 'plan lecture seule prêt')}"
        if ag == "execution":
            mode = "préparée en simulation" if claimed.get("dry_run", True) else "exécutée"
            if act == "set_volume":
                if "delta" in params:
                    d = params["delta"]
                    return f"volume ajusté de {d:+d} % ({mode})"
                if "percent" in params:
                    return f"volume réglé à {params['percent']} % ({mode})"
            if act == "write_file":
                return f"fichier « {params.get('path', 'sans nom')} » ({mode})"
            if act == "open_folder":
                return f"dossier « {params.get('folder', '')} » ({mode})"
            if act == "move_to_trash":
                return f"mise à la corbeille de « {params.get('path', '')} » ({mode})"
            if act == "date":
                return f"lecture de la date/heure ({mode})"
            if act == "run_command":
                return f"commande « {claimed.get('command') or params.get('command') or ''} » ({mode})"
            return f"action « {act or 'système'} » ({mode})"
        if ag == "browser":
            if act == "open_url":
                return f"ouverture de {claimed.get('url') or params.get('url') or 'URL'} ({claimed.get('browser') or 'navigateur'}, en simulation)"
            if act == "browser_task":
                return f"tâche navigateur « {claimed.get('goal') or params.get('goal') or ''} » prête (en simulation)"
            return f"action navigateur « {act or 'navigation'} » prête"
        return ""

    def _summarize_reply(self, tasks: list[dict[str, Any]], chat_reply: str | None = None) -> str:
        if not tasks and not chat_reply:
            return "Aucune action exécutée."
        details = [d for t in tasks if t.get("agent") != "language" for d in [self._describe_task(t)] if d]
        action_summary = ""
        if details:
            action_summary = "Voici le bilan : " + " ; ".join(details) + "."
        if chat_reply and action_summary:
            # Si language a déjà synthétisé le bilan dans sa réponse, on évite le doublon.
            if any(tok in chat_reply.lower() for tok in ("bilan", "simulation", "simulé", "préparé", "bloqué", "annulé")):
                return chat_reply
            return f"{chat_reply}\n{action_summary}"
        if chat_reply:
            return chat_reply
        return action_summary or "Traitement terminé."

    def _build_envelope(
        self,
        request_id: str,
        status: str,
        reply: str,
        tasks: list[dict[str, Any]],
        events: list[dict[str, Any]],
        pending: dict[str, Any] | None = None,
        *,
        started_at: float | None = None,
    ) -> dict[str, Any]:
        total_ms = int((time.perf_counter() - started_at) * 1000) if started_at is not None else 0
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
            "total_ms": total_ms,
            "pending": pending,
        }

    def _patch_resumed_task(self, task: dict[str, Any], needs_info: dict[str, Any], user_reply: str) -> dict[str, Any]:
        patched = {**task, "params": dict(task.get("params") or {})}
        missing = list(needs_info.get("missing_fields") or [])
        agent = patched.get("agent")
        params = patched["params"]

        if agent == "execution":
            if missing == ["content"]:
                cleaned = re.sub(r"[.!?,]+$", "", user_reply.strip().lower()).strip()
                if cleaned in _EMPTY_CONTENT_WORDS or cleaned.startswith(("ne met rien", "ne mets rien")):
                    params["content"] = ""
                    params["allow_empty"] = True
                else:
                    params["content"] = user_reply
            elif missing == ["path"]:
                params["path"] = user_reply
            elif missing == ["folder"]:
                params["folder"] = user_reply
            elif missing == ["app"]:
                params["app"] = user_reply
            elif missing == ["percent_or_delta"] or missing == ["percent"] or missing == ["delta"]:
                m_num = re.search(r"([+-]?\d{1,3})", user_reply)
                if m_num:
                    params.pop("percent", None)
                    params.pop("delta", None)
                    low = user_reply.lower()
                    if user_reply.lstrip().startswith(("+", "-")) or any(w in low for w in ("baisse", "monte", "diminue", "augmente")):
                        val = int(m_num.group(1))
                        params["delta"] = -abs(val) if ("baisse" in low or "diminue" in low) else val
                    else:
                        params["percent"] = int(m_num.group(1))
        elif agent == "browser":
            goal = str(params.get("goal", ""))
            m_mail = _EMAIL_RE.search(user_reply)
            if m_mail:
                mail = m_mail.group(0)
                if _EMAIL_TRUNC_RE.search(goal):
                    params["goal"] = _EMAIL_TRUNC_RE.sub(mail, goal)
                else:
                    params["goal"] = f"{goal} ({mail})".strip()
            else:
                params["goal"] = f"{goal} ({user_reply})".strip()
        elif agent == "investigator":
            params["goal"] = user_reply
        elif agent == "repair":
            params["error"] = user_reply
        elif agent == "classifier":
            params["raw_text"] = user_reply
        return patched

    def _run_plan(
        self,
        request_id: str,
        queue: list[dict[str, Any]],
        *,
        chat_text: str | None = None,
        context: dict[str, Any] | None = None,
        events: list[dict[str, Any]] | None = None,
        done_results: list[dict[str, Any]] | None = None,
        status_by_id: dict[str, str] | None = None,
        confirmed_ids: set[str] | None = None,
        started_at: float | None = None,
    ) -> dict[str, Any]:
        t_start = started_at if started_at is not None else time.perf_counter()
        ev = events if events is not None else []
        results = list(done_results or [])
        statuses = dict(status_by_id or {})
        confirmed = set(confirmed_ids or set())
        base_ctx = dict(context or {})
        # Toujours exécuter les actions AVANT language pour formuler la réponse finale à partir des résultats vérifiés.
        action_tasks = [t for t in queue if str(t.get("agent", "language")) != "language"]
        lang_tasks = [t for t in queue if str(t.get("agent", "language")) == "language"]
        queue = [*action_tasks, *lang_tasks]

        idx = 0
        while idx < len(queue):
            task = queue[idx]
            tid = str(task.get("id", f"t{idx + 1}"))
            agent = str(task.get("agent", "language"))
            deps = list(task.get("depends_on") or [])

            # Vérification des dépendances DAG
            failed_deps = [d for d in deps if statuses.get(d) not in ("success",)]
            if failed_deps:
                reason = f"Dépendance non satisfaite : {', '.join(failed_deps)}"
                skipped = {
                    "request_id": request_id,
                    "task_id": tid,
                    "agent": agent,
                    "status": "skipped",
                    "claimed_by_agent": {"action": task.get("action"), "reason": reason},
                    "verified_by_system": True,
                    "objective_reached": False,
                    "error": reason,
                }
                results.append(skipped)
                statuses[tid] = "skipped"
                self._emit(ev, "skipped", "orchestrator", agent, tid, reason)
                idx += 1
                continue

            if agent == "core-guard" and task.get("action") == "emergency_stop":
                self.pending_needs_info = None
                self.pending_confirmation = None
                stop_res = {
                    "request_id": request_id,
                    "task_id": tid,
                    "agent": "core-guard",
                    "status": "emergency_stop",
                    "claimed_by_agent": {"action": "emergency_stop"},
                    "verified_by_system": True,
                    "objective_reached": True,
                    "error": None,
                }
                results.append(stop_res)
                statuses[tid] = "emergency_stop"
                self._emit(ev, "emergency_stop", "orchestrator", "core-guard", tid, "Arrêt immédiat déclenché")
                return self._build_envelope(
                    request_id,
                    "emergency_stop",
                    "Arrêt d'urgence activé. Toutes les tâches en attente ont été annulées.",
                    results,
                    ev,
                    started_at=t_start,
                )

            if agent == "vision" and not self.enable_vision:
                reason = "Agent vision en attente (non activé sur cette branche)."
                skipped = {
                    "request_id": request_id,
                    "task_id": tid,
                    "agent": "vision",
                    "status": "skipped",
                    "claimed_by_agent": {"action": task.get("action"), "reason": reason},
                    "verified_by_system": True,
                    "objective_reached": False,
                    "error": reason,
                }
                results.append(skipped)
                statuses[tid] = "skipped"
                self._emit(ev, "skipped", "orchestrator", "vision", tid, reason)
                idx += 1
                continue

            # Confirmation humaine avant exécution si exigée par le plan
            if task.get("requires_confirmation") and tid not in confirmed:
                question = (
                    f"Confirmez-vous l'action « {task.get('action')} » "
                    f"sur l'agent {agent} ? (oui / non)"
                )
                pending = {
                    "kind": "confirmation",
                    "task_id": tid,
                    "agent": agent,
                    "question": question,
                    "request_id": request_id,
                    "task": task,
                    "remaining_queue": queue[idx:],
                    "chat_text": chat_text,
                    "context": base_ctx,
                    "done_results": results,
                    "status_by_id": statuses,
                    "confirmed_ids": list(confirmed),
                }
                self.pending_confirmation = pending
                self._emit(ev, "awaiting_confirmation", "orchestrator", agent, tid, question)
                return self._build_envelope(
                    request_id,
                    "awaiting_confirmation",
                    question,
                    results,
                    ev,
                    pending={"kind": "confirmation", "task_id": tid, "agent": agent, "question": question},
                    started_at=t_start,
                )

            # Préparation de la requête vers l'agent cible
            payload_text = _format_task_payload(task)
            call_ctx = dict(base_ctx)
            if agent == "repair":
                call_ctx["command"] = str((task.get("params") or {}).get("command", ""))
            if agent == "language":
                payload_text = chat_text or payload_text
                call_ctx["history"] = list(self.history)
                call_ctx["verified_results"] = list(self.verified_results)

            self._emit(ev, "dispatched", "orchestrator", agent, tid, str(task.get("action", "")))
            agent_gw = self._gw(agent)
            t_agent = time.perf_counter()
            resp = run_agent(
                agent,
                payload_text,
                context=call_ctx,
                gateway=agent_gw,
                offline=self.offline,
                engine=self.engine if agent in ("execution", "investigator") else None,
            )
            dur_ms = int((time.perf_counter() - t_agent) * 1000)
            rdict = resp.to_protocol_dict()
            rdict["task_id"] = tid
            rdict["request_id"] = request_id
            rdict["duration_ms"] = dur_ms
            claimed = rdict.get("claimed_by_agent") or {}
            model_lbl = self._model_label(agent_gw, claimed)
            rdict["model_used"] = model_lbl
            if (
                rdict.get("status") == "success"
                and claimed.get("requires_confirmation")
                and tid not in confirmed
                and agent in ("execution", "browser", "repair")
            ):
                question = (
                    f"Confirmation requise avant d'exécuter [{agent}] "
                    f"({claimed.get('action') or claimed.get('diagnosis') or 'action sensible'}). Confirmer ? (oui / non)"
                )
                pending = {
                    "kind": "confirmation",
                    "task_id": tid,
                    "agent": agent,
                    "question": question,
                    "request_id": request_id,
                    "task": {**task, "requires_confirmation": True},
                    "remaining_queue": queue[idx:],
                    "chat_text": chat_text,
                    "context": base_ctx,
                    "done_results": results,
                    "status_by_id": statuses,
                    "confirmed_ids": list(confirmed),
                    "preview": claimed,
                }
                self.pending_confirmation = pending
                self._emit(ev, "awaiting_confirmation", agent, "user", tid, question)
                return self._build_envelope(
                    request_id,
                    "awaiting_confirmation",
                    question,
                    results,
                    ev,
                    pending={"kind": "confirmation", "task_id": tid, "agent": agent, "question": question},
                    started_at=t_start,
                )

            # Pause universelle needs_info
            if rdict.get("status") == "needs_info" and rdict.get("needs_info"):
                ni = rdict["needs_info"]
                self.pending_needs_info = {
                    "kind": "needs_info",
                    "task_id": tid,
                    "agent": agent,
                    "needs_info": ni,
                    "request_id": request_id,
                    "task": task,
                    "remaining_queue": queue[idx + 1 :],
                    "chat_text": chat_text,
                    "context": base_ctx,
                    "done_results": list(results),
                    "status_by_id": statuses,
                    "confirmed_ids": list(confirmed),
                }
                paused_results = [*results, rdict]
                self._emit(ev, "needs_info", agent, "user", tid, ni.get("question", ""), model=model_lbl, duration_ms=dur_ms)
                return self._build_envelope(
                    request_id,
                    "needs_info",
                    str(ni.get("question", "Pouvez-vous préciser ?")),
                    paused_results,
                    ev,
                    pending=ni,
                    started_at=t_start,
                )

            results.append(rdict)
            statuses[tid] = str(rdict.get("status", "unknown"))
            self._remember_verified(rdict)
            self._emit(ev, "completed", agent, "orchestrator", tid, statuses[tid], model=model_lbl, duration_ms=dur_ms)

            # Handoff automatique execution -> repair en cas d'échec avec erreur
            if agent == "execution" and statuses[tid] == "failed" and rdict.get("error"):
                rep_tid = f"{tid}_repair"
                failed_cmd = str((claimed.get("command") or (task.get("params") or {}).get("command") or ""))
                err_msg = str(rdict.get("error"))
                self._emit(ev, "handoff_repair", "execution", "repair", rep_tid, err_msg)
                rep_gw = self._gw("repair")
                t_rep = time.perf_counter()
                rep_resp = run_agent(
                    "repair",
                    err_msg,
                    context={"command": failed_cmd},
                    gateway=rep_gw,
                    offline=self.offline,
                )
                rep_dur = int((time.perf_counter() - t_rep) * 1000)
                rep_dict = rep_resp.to_protocol_dict()
                rep_dict["task_id"] = rep_tid
                rep_dict["request_id"] = request_id
                rep_dict["duration_ms"] = rep_dur
                rep_model = self._model_label(rep_gw, rep_dict.get("claimed_by_agent") or {})
                rep_dict["model_used"] = rep_model
                results.append(rep_dict)
                statuses[rep_tid] = str(rep_dict.get("status", "unknown"))
                self._remember_verified(rep_dict)
                self._emit(ev, "completed", "repair", "orchestrator", rep_tid, statuses[rep_tid], model=rep_model, duration_ms=rep_dur)

            idx += 1

        # Synthèse finale : toujours demander à language (quand un modèle est dispo) de formuler
        # UNE réponse naturelle couvrant chaque tâche effectuée/simulée/bloquée/annulée + la question chat éventuelle.
        chat_reply: str | None = None
        action_results = [t for t in results if t.get("agent") != "language"]
        has_lang_task = any(t.get("agent") == "language" for t in results)
        lang_gw = self._gw("language")
        if (chat_text and not has_lang_task) or (action_results and not has_lang_task and lang_gw is not None):
            details = [d for t in action_results for d in [self._describe_task(t)] if d]
            if details and chat_text:
                synth_prompt = (
                    f"Réponds en français naturel (3 à 5 phrases courtes, sans markdown) en couvrant DEUX choses : "
                    f"1) la question de l'utilisateur : « {chat_text} » ; "
                    f"2) le bilan exact de chaque tâche : {' ; '.join(details)}. "
                    f"Reste strictement fidèle aux statuts indiqués (si une action est marquée 'en simulation' ou 'préparée', dis-le honnêtement sans prétendre qu'elle a été réellement exécutée sur le PC)."
                )
            elif details:
                synth_prompt = (
                    f"Fais un résumé court et naturel en français (sans markdown) du bilan exact suivant : "
                    f"{' ; '.join(details)}. "
                    f"Reste strictement fidèle aux statuts (ne prétends jamais qu'une action 'en simulation' a réellement été exécutée sur le PC)."
                )
            else:
                synth_prompt = str(chat_text or "")

            lang_tid = "t_lang"
            self._emit(ev, "dispatched", "orchestrator", "language", lang_tid, "synthesize")
            t_lang = time.perf_counter()
            lresp = run_agent(
                "language",
                synth_prompt,
                context={"history": list(self.history), "verified_results": list(self.verified_results)},
                gateway=lang_gw,
                offline=self.offline,
            )
            lang_dur = int((time.perf_counter() - t_lang) * 1000)
            ldict = lresp.to_protocol_dict()
            ldict["task_id"] = lang_tid
            ldict["request_id"] = request_id
            ldict["duration_ms"] = lang_dur
            lang_model = self._model_label(lang_gw, ldict.get("claimed_by_agent") or {})
            ldict["model_used"] = lang_model
            results.append(ldict)
            statuses[lang_tid] = ldict["status"]
            raw_reply = str((ldict.get("claimed_by_agent") or {}).get("text", "")).strip() or None
            if raw_reply and not raw_reply.startswith("[mode offline]"):
                chat_reply = raw_reply
            self._emit(ev, "completed", "language", "orchestrator", lang_tid, ldict["status"], model=lang_model, duration_ms=lang_dur)
        else:
            for t in reversed(results):
                if t.get("agent") == "language" and t.get("status") == "success":
                    raw_reply = str((t.get("claimed_by_agent") or {}).get("text", "")).strip() or None
                    if raw_reply and not raw_reply.startswith("[mode offline]"):
                        chat_reply = raw_reply
                    break

        overall = "success"
        if any(s == "failed" for s in statuses.values()):
            overall = "failed"
        elif statuses and all(s == "blocked" for s in statuses.values()):
            overall = "blocked"

        reply = self._summarize_reply(results, chat_reply=chat_reply)
        if chat_text or any(t.get("agent") == "language" for t in results):
            self.history.append({"role": "user", "content": chat_text or ""})
            self.history.append({"role": "assistant", "content": reply})
            if len(self.history) > 30:
                self.history = self.history[-30:]

        return self._build_envelope(request_id, overall, reply, results, ev, started_at=t_start)

    def handle(self, user_text: str, *, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Point d'entrée unique de l'écosystème NEXORA."""
        t_start = time.perf_counter()
        raw = (user_text or "").strip()
        request_id = _new_id("REQ")
        events: list[dict[str, Any]] = []

        if not raw:
            return self._build_envelope(request_id, "needs_info", "Que souhaitez-vous faire ?", [], events, started_at=t_start)

        # Priorité absolue : arrêt d'urgence
        if _is_emergency_stop(raw):
            self.pending_needs_info = None
            self.pending_confirmation = None
            self._emit(events, "emergency_stop", "user", "core-guard", "t0", raw)
            return self._build_envelope(
                request_id,
                "emergency_stop",
                "Arrêt d'urgence activé. Toutes les demandes en attente sont annulées.",
                [],
                events,
                started_at=t_start,
            )

        # 1. Reprise si une confirmation humaine est en attente
        if self.pending_confirmation is not None:
            pend = self.pending_confirmation
            low = raw.lower()
            if low in _CONFIRM_WORDS:
                self.pending_confirmation = None
                confirmed_ids = set(pend.get("confirmed_ids") or [])
                confirmed_ids.add(pend["task_id"])
                self._emit(events, "confirmed", "user", pend["agent"], pend["task_id"], raw)
                return self._run_plan(
                    pend["request_id"],
                    list(pend["remaining_queue"]),
                    chat_text=pend.get("chat_text"),
                    context=pend.get("context"),
                    events=events,
                    done_results=pend.get("done_results"),
                    status_by_id=pend.get("status_by_id"),
                    confirmed_ids=confirmed_ids,
                    started_at=t_start,
                )
            if low in _CANCEL_WORDS:
                self.pending_confirmation = None
                tid = pend["task_id"]
                self._emit(events, "cancelled", "user", pend["agent"], tid, raw)
                cancelled_entry = {
                    "request_id": pend["request_id"],
                    "task_id": tid,
                    "agent": pend["agent"],
                    "status": "cancelled",
                    "claimed_by_agent": {"action": (pend.get("task") or {}).get("action"), "reason": "Refusé par l'utilisateur"},
                    "verified_by_system": True,
                    "objective_reached": False,
                    "error": "Action annulée par l'utilisateur.",
                }
                done_results = [*list(pend.get("done_results") or []), cancelled_entry]
                status_by_id = {**dict(pend.get("status_by_id") or {}), tid: "cancelled"}
                self._remember_verified(cancelled_entry)
                rest = list(pend.get("remaining_queue") or [])[1:]
                if rest:
                    # Enchaîne proprement les tâches suivantes (dont d'autres confirmations en ordre).
                    return self._run_plan(
                        pend["request_id"],
                        rest,
                        chat_text=pend.get("chat_text"),
                        context=pend.get("context"),
                        events=events,
                        done_results=done_results,
                        status_by_id=status_by_id,
                        confirmed_ids=set(pend.get("confirmed_ids") or []),
                        started_at=t_start,
                    )
                return self._build_envelope(
                    pend["request_id"],
                    "success",
                    self._summarize_reply(done_results),
                    done_results,
                    events,
                    started_at=t_start,
                )
            # Autre message explicite : on annule l'ancienne confirmation et on traite comme nouvelle demande
            self.pending_confirmation = None
            self._emit(events, "cancelled", "orchestrator", pend["agent"], pend["task_id"], "Nouvelle demande reçue")

        # 2. Reprise si un agent attend un complément d'information (needs_info)
        if self.pending_needs_info is not None:
            pend = self.pending_needs_info
            low = raw.lower()
            if low in _CANCEL_WORDS:
                self.pending_needs_info = None
                self._emit(events, "cancelled", "user", pend["agent"], pend["task_id"], raw)
                return self._build_envelope(
                    pend["request_id"],
                    "success",
                    "Demande en attente annulée.",
                    list(pend.get("done_results") or []),
                    events,
                    started_at=t_start,
                )
            if not raw.startswith("{"):
                self.pending_needs_info = None
                # Si la pause venait du classifier, on recolle l'info dans la phrase d'origine et on RELANCE
                # toute la classification + exécution du plan complet (au lieu de s'arrêter à classify).
                if pend["agent"] == "classifier":
                    rctx = (pend.get("needs_info") or {}).get("resume_context") or {}
                    orig = str(rctx.get("original_text") or (pend.get("task") or {}).get("params", {}).get("raw_text") or "").strip()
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
                        raw = f"{orig} (précision utilisateur : {m_mail.group(0) if m_mail else raw})"
                    self._emit(events, "resumed", "user", "classifier", pend["task_id"], raw[:120])
                else:
                    patched_task = self._patch_resumed_task(pend["task"], pend["needs_info"], raw)
                    self._emit(events, "resumed", "user", pend["agent"], pend["task_id"], raw)
                    new_queue = [patched_task, *list(pend.get("remaining_queue") or [])]
                    return self._run_plan(
                        pend["request_id"],
                        new_queue,
                        chat_text=pend.get("chat_text"),
                        context=pend.get("context"),
                        events=events,
                        done_results=pend.get("done_results"),
                        status_by_id=pend.get("status_by_id"),
                        confirmed_ids=set(pend.get("confirmed_ids") or []),
                        started_at=t_start,
                    )
            else:
                self.pending_needs_info = None

        # 3. Classification de la nouvelle demande
        self._emit(events, "received", "user", "classifier", "t0", raw[:120])
        cls_gw = self._gw("classifier")
        t_cls = time.perf_counter()
        cresp = run_agent(
            "classifier",
            raw,
            context=context,
            gateway=cls_gw,
            offline=self.offline,
        )
        cls_dur = int((time.perf_counter() - t_cls) * 1000)
        cdict = cresp.to_protocol_dict()
        claimed = cdict.get("claimed_by_agent") or {}
        cls_model = self._model_label(cls_gw, claimed)
        cdict["duration_ms"] = cls_dur
        cdict["model_used"] = cls_model

        if cdict.get("status") == "needs_info" and cdict.get("needs_info"):
            ni = cdict["needs_info"]
            self.pending_needs_info = {
                "kind": "needs_info",
                "task_id": "t1",
                "agent": "classifier",
                "needs_info": ni,
                "request_id": request_id,
                "task": {"id": "t1", "agent": "classifier", "action": "classify", "params": {"raw_text": raw}},
                "remaining_queue": [],
                "chat_text": None,
                "context": dict(context or {}),
                "done_results": [],
                "status_by_id": {},
                "confirmed_ids": [],
            }
            self._emit(events, "needs_info", "classifier", "user", "t1", ni.get("question", ""), model=cls_model, duration_ms=cls_dur)
            return self._build_envelope(
                request_id,
                "needs_info",
                str(ni.get("question", "Pouvez-vous préciser ?")),
                [cdict],
                events,
                pending=ni,
                started_at=t_start,
            )

        # Lecture du vrai contrat registry.py ({**out, "dispatch": [...], "target_modules": [...]})
        # avec compatibilité ascendante si un stub renvoie {"classification": {...}, "plan": [...]}.
        if isinstance(claimed.get("classification"), dict):
            classification = claimed["classification"]
            plan = list(claimed.get("plan") or [])
        else:
            classification = claimed
            plan = list(claimed.get("dispatch") or claimed.get("plan") or [])

        kind = str(classification.get("kind", "chat"))
        chat_text = classification.get("chat_text")
        if kind in ("chat", "unclear") and not chat_text:
            chat_text = raw

        targets = ", ".join(str(t.get("agent", "?")) for t in plan) if plan else "language"
        self._emit(
            events,
            "classified",
            "classifier",
            "orchestrator",
            "t0",
            f"{kind} -> [{targets}] ({len(plan)} tâche(s))",
            model=cls_model,
            duration_ms=cls_dur,
        )
        if not plan:
            plan = [{"id": "t1", "agent": "language", "action": "reply", "depends_on": [], "requires_confirmation": False, "params": {}}]

        return self._run_plan(
            request_id,
            plan,
            chat_text=chat_text,
            context=context,
            events=events,
            started_at=t_start,
        )
