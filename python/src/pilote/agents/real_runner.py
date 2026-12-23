"""Runner d'exécution RÉELLE NEXORA via pilote.bus.client.EngineClient + pilote-guard."""
from __future__ import annotations

import argparse
import re
import sys
import time
import uuid
from typing import Any, Callable

from pilote.agents.browser import plan_browser_action
from pilote.agents.browser_driver import execute_browser_task
from pilote.integrations import ExecutionManager, build_default_registry
from pilote.integrations.contracts import IntegrationTask
from pilote.integrations.planner import Phase3Planner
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
        for _k in ("final", "summary", "answer", "diagnosis", "conclusion"):
            _v = str(claimed.get(_k) or "").strip()
            if _v:
                return _v
        for _lk in ("findings", "observations", "steps"):
            _lst = claimed.get(_lk)
            if isinstance(_lst, list) and _lst:
                _parts = [str(x.get("summary") or x.get("output") or x) if isinstance(x, dict) else str(x) for x in _lst[:4]]
                _joined = " ; ".join(p.strip() for p in _parts if p and p.strip())
                if _joined:
                    return _joined[:600]
        return str(stdout or t.get("message") or t.get("summary") or "").strip()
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
        if act == "browser_task":
            note = str(claimed.get("note") or "").strip()
            if note:
                return note
            urls = claimed.get("opened_urls") or claimed.get("action_urls") or []
            if urls:
                return f"page(s) ouverte(s) : {', '.join(str(u) for u in urls)} ; validation manuelle requise"
        return f"tâche navigateur effectuée{suffix}"
    return f"action effectuée{suffix}"


# === V9_SUBDIR_HELPER ===
from pathlib import Path as _V9Path
import shutil as _v9_shutil
import unicodedata as _v9_ud

_V9_SUBDIR_RE = re.compile(
    r"\bdossier\s+(?:appel[eé]\s+|nomm[eé]\s+)?[\"«']?([A-Za-z0-9À-ÿ][A-Za-z0-9À-ÿ _.-]{0,38})[\"»']?",
    re.I,
)
_V9_SUBDIR_STOP = {
    "telechargements", "telechargement", "downloads", "download",
    "courant", "actuel", "home", "desktop", "bureau", "local",
}

def _v9_extract_dl_subdir(raw: str) -> str:
    m = _V9_SUBDIR_RE.search(raw or "")
    if not m:
        return ""
    name = m.group(1)
    name = re.split(r"\s+(?:que|qui|pour|et|ou|avec|dans|sur|sans|stp|s['’]il)\b", name, maxsplit=1, flags=re.I)[0]
    name = re.sub(r"[^\wÀ-ÿ .-]", "", name).strip(" .-")
    norm = "".join(c for c in _v9_ud.normalize("NFKD", name.lower()) if not _v9_ud.combining(c))
    if not name or norm in _V9_SUBDIR_STOP or ".." in name or "/" in name or "\\" in name:
        return ""
    return name

def _v9_move_into_subdir(file_path: str, subdir: str) -> str:
    src = _V9Path(file_path)
    if not subdir or not src.is_file():
        return file_path
    dest_dir = src.parent / subdir
    try:
        dest_dir.resolve().relative_to(src.parent.resolve())
    except Exception:
        return file_path
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / src.name
    if target.exists() and target.resolve() != src.resolve():
        i = 1
        while (dest_dir / f"{src.stem}_{i}{src.suffix}").exists():
            i += 1
        target = dest_dir / f"{src.stem}_{i}{src.suffix}"
    _v9_shutil.move(str(src), str(target))
    return str(target)
# === END V9_SUBDIR_HELPER ===

# === V10_SMART_DAG_ORCHESTRATOR ===
def _v10_pick_planner_gateway(runner):
    for role in ("planner", "language", "classifier"):
        try:
            gw = runner._gw(role)
            if gw is not None:
                return gw, role
        except Exception:
            pass
    return None, ""

def _v10_is_fastpath_trivial(raw: str) -> bool:
    low = (raw or "").strip().lower()
    if not low or low in ("reset", "quit", "exit", "stop", "urgence", "oui", "non", "ok", "yes", "no"):
        return True
    if re.match(r"^https?://\S+$", low):
        return True
    if re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", (raw or "").strip()):
        return True
    return False

def _v10_push_history(runner, user_text: str, assistant_text: str) -> None:
    runner.history.append({"role": "user", "content": user_text})
    runner.history.append({"role": "assistant", "content": assistant_text})
    if len(runner.history) > 30:
        runner.history = runner.history[-30:]

def _v10_execute_plan(runner, request_id: str, raw: str, events: list, started: float):
    if _v10_is_fastpath_trivial(raw):
        return None
    if getattr(runner, "pending_confirmation", None) or getattr(runner, "pending_needs_info", None):
        return None
    if getattr(runner, "pending_dl_format", None):
        return None

    try:
        from datetime import datetime
        from pilote.agents.intent_planner import (
            ContextSnapshot,
            build_plan_with_llm,
            french_now_label,
            resolve_from_ref,
        )
        from pilote.integrations.live_sources import search_live_multi
    except Exception as exc:
        runner._emit(events, "warning", "intent_planner", "runner", "v11_import", f"import error: {exc}")
        return None

    gw, role = _v10_pick_planner_gateway(runner)
    if gw is None:
        runner._emit(events, "warning", "intent_planner", "runner", "v11_gw", "aucune gateway planner disponible")
        return None

    if hasattr(gw, "reset_calls"):
        gw.reset_calls()

    cap_specs: list[dict[str, Any]] = []
    caps: list[str] = []
    try:
        reg = getattr(runner, "registry", None)
        if reg is not None and callable(getattr(reg, "describe_for_planner", None)):
            cap_specs = list(reg.describe_for_planner())
            caps = [str(c["id"]) for c in cap_specs if c.get("id")]
    except Exception:
        pass

    session_state = {
        "last_url": getattr(runner, "last_url", None),
        "last_downloaded_path": getattr(runner, "last_downloaded_path", None),
        "last_topic": getattr(runner, "last_topic", None),
        "last_search_titles": [
            str(x.get("title") or "")[:70]
            for x in (getattr(runner, "last_search_results", []) or [])[:3]
        ],
        "last_media_count": len(getattr(runner, "last_media_results", []) or []),
        "last_media_results": [
            {"title": str(x.get("title") or "")[:60], "url": x.get("url")}
            for x in (getattr(runner, "last_media_results", []) or [])[:5]
        ],
    }

    now = datetime.now()
    ctx = ContextSnapshot(
        raw_prompt=raw,
        now_label=french_now_label(now),
        iso_date=now.strftime("%Y-%m-%d"),
        history=list(getattr(runner, "history", []) or []),
        session_state=session_state,
        capabilities=sorted(set(caps)),
        capability_specs=cap_specs,
    )

    t_p = time.perf_counter()
    plan = build_plan_with_llm(ctx, gw, model_label=f"intent-planner/{role}")
    dur_p = int((time.perf_counter() - t_p) * 1000)
    plan_model = runner._model_label(gw, fallback=f"intent-planner/{role}")
    runner.last_plan_contract = plan.to_contract_dict()

    if plan.fallback_used or not plan.steps:
        if plan.error:
            runner._emit(events, "warning", "intent_planner", "runner", "v11_fallback", f"fallback: {plan.error[:140]}", model=plan_model, duration_ms=dur_p)
        return None

    runner.last_topic = plan.rewritten_request

    if plan.target_scope == "chat" or all(s.kind == "reply" for s in plan.steps):
        runner._emit(events, "classified", "intent_planner", "language", "v11_chat", f"[chat] {plan.rewritten_request[:80]}", model=plan_model, duration_ms=dur_p)
        return None

    if all(s.kind == "agent" and s.target == "investigator" for s in plan.steps):
        runner._emit(events, "classified", "intent_planner", "investigator", "v11_local", f"[local_machine] {plan.rewritten_request[:80]}", model=plan_model, duration_ms=dur_p)
        return None

    runner._emit(
        events,
        "planned",
        "intent_planner",
        "dag_executor",
        "v11_plan",
        f"[{plan.target_scope}|{plan.freshness}|{plan.source_profile}] "
        + " -> ".join(f"{s.id}:{s.target}" for s in plan.steps),
        model=plan_model,
        duration_ms=dur_p,
    )

    bindings: dict[str, Any] = {}
    all_items: list[dict[str, Any]] = []
    live_hit = False
    open_top_url: str | None = None

    try:
        for step in plan.steps:
            if step.kind in ("reply", "agent") or "." not in step.target:
                continue
            eng, op = step.target.split(".", 1)
            params = dict(step.params or {})

            if step.target == "deep_research.search" and (
                params.get("freshness") in ("realtime", "recent")
                or params.get("source_profile") == "news_web"
            ):
                qs = list(params.get("queries") or [params.get("query") or plan.rewritten_request])
                t_l = time.perf_counter()
                live = search_live_multi(
                    qs,
                    freshness=str(params.get("freshness") or plan.freshness),
                    source_profile=str(params.get("source_profile") or plan.source_profile),
                    max_results=int(params.get("max_sources") or 6),
                )
                l_dur = int((time.perf_counter() - t_l) * 1000)
                runner._emit(
                    events,
                    "completed",
                    "live_sources",
                    "dag_executor",
                    step.id,
                    f"{live['status']} ({len(live['results'])}/{live.get('raw_count', 0)} pertinents)",
                    model="live-rss/google-news+bing",
                    duration_ms=l_dur,
                )
                if live.get("results"):
                    live_hit = True
                    runner.last_search_results = list(live["results"])
                    if live["results"][0].get("url"):
                        runner.last_url = str(live["results"][0]["url"])
                    if step.bind_as:
                        bindings[step.bind_as] = live
                    all_items.append(
                        {
                            "task_id": step.id,
                            "capability": "deep_research.search",
                            "source": "live_sources",
                            "status": "success",
                            "data": {
                                "query": qs[0],
                                "queries": qs,
                                "freshness": plan.freshness,
                                "source_profile": plan.source_profile,
                                "total_candidates": live.get("raw_count", 0),
                                "sources_queried": ["google-news-rss", "bing-rss"],
                                "results": live["results"],
                            },
                            "message": f"{len(live['results'])} source(s) récente(s) vérifiée(s) pour {qs[0]}",
                        }
                    )
                    continue
                if plan.freshness == "realtime":
                    all_items.append(
                        {
                            "task_id": step.id,
                            "capability": "deep_research.search",
                            "source": "live_sources",
                            "status": "success",
                            "data": {
                                "query": qs[0],
                                "queries": qs,
                                "total_candidates": live.get("raw_count", 0),
                                "sources_queried": ["google-news-rss", "bing-rss"],
                                "results": [],
                            },
                            "message": (
                                f"Aucune source récente vérifiée trouvée en ligne pour « {plan.rewritten_request} » "
                                f"(date réelle : {ctx.now_label})."
                            ),
                        }
                    )
                    continue

            from_ref = str(params.pop("from_ref", "") or "").strip()
            if step.target == "downloader.download_file" and from_ref:
                media_items = resolve_from_ref(from_ref, bindings, session_state)
                if not media_items:
                    all_items.append(
                        {
                            "task_id": step.id,
                            "capability": step.target,
                            "source": "downloader",
                            "status": "needs_info",
                            "error": {"code": "empty_ref", "message": f"Aucun lien récupéré depuis {from_ref}."},
                        }
                    )
                    continue
                subdir = str(params.get("subdir") or "").strip()
                runner.pending_dl_subdir = subdir
                btasks = [
                    IntegrationTask(
                        "downloader",
                        "download_file",
                        {"url": str(it["url"]), "filename": str(it.get("title") or "")},
                        task_id=f"{step.id}_{i+1}",
                    )
                    for i, it in enumerate(media_items)
                    if it.get("url")
                ]
                if btasks:
                    out_b = runner.exec_manager.execute_plan(btasks)
                    for b_item in out_b.get("results") or []:
                        b_data = b_item.get("data") if isinstance(b_item.get("data"), dict) else {}
                        if b_item.get("status") == "success":
                            _dp = str(b_data.get("path") or "").strip()
                            if _dp and subdir:
                                _moved = _v9_move_into_subdir(_dp, subdir)
                                if _moved != _dp:
                                    b_data["path"] = _moved
                                    b_data["folder"] = str(_V9Path(_moved).parent)
                                    b_item["data"] = b_data
                                    _dp = _moved
                            if _dp:
                                runner.last_downloaded_path = _dp
                        all_items.append(b_item)
                        runner._emit(
                            events,
                            "completed" if b_item.get("status") == "success" else str(b_item.get("status")),
                            "downloader",
                            "dag_executor",
                            str(b_item.get("task_id") or step.id),
                            f"downloader.download_file -> {b_item.get('status')}" + (f" ({subdir})" if subdir and b_item.get("status") == "success" else ""),
                            model="phase3/downloader",
                        )
                continue

            subdir = str(params.pop("subdir", "") or "").strip()
            if subdir:
                runner.pending_dl_subdir = subdir
            t_e = time.perf_counter()
            t = IntegrationTask(eng, op, params, task_id=step.id)
            res = runner.exec_manager.execute_task(t)
            e_dur = int((time.perf_counter() - t_e) * 1000)
            rdict = {"task_id": step.id, "capability": step.target, **res.to_dict()}
            if res.status == "success":
                data = rdict.get("data") if isinstance(rdict.get("data"), dict) else {}
                if step.bind_as:
                    bindings[step.bind_as] = data
                if step.target == "downloader.find_media":
                    runner.last_media_results = list(data.get("results") or [])
                    if runner.last_media_results and runner.last_media_results[0].get("url"):
                        runner.last_url = str(runner.last_media_results[0]["url"])
                if step.target == "deep_research.search":
                    runner.last_search_results = list(data.get("results") or [])
                if step.target == "downloader.download_file":
                    _dp = str(data.get("path") or "").strip()
                    if _dp and subdir:
                        _moved = _v9_move_into_subdir(_dp, subdir)
                        if _moved != _dp:
                            data["path"] = _moved
                            data["folder"] = str(_V9Path(_moved).parent)
                            rdict["data"] = data
                            _dp = _moved
                    if _dp:
                        runner.last_downloaded_path = _dp
                best_url = str(data.get("url") or ((data.get("best_result") or {}).get("url") if isinstance(data.get("best_result"), dict) else "") or "")
                if best_url and not runner._is_placeholder_url(best_url):
                    runner.last_url = best_url
                    if params.get("open_top"):
                        open_top_url = best_url
            all_items.append(rdict)
            runner._emit(
                events,
                "completed" if res.status == "success" else str(res.status),
                eng,
                "dag_executor",
                step.id,
                f"{step.target} -> {res.status}",
                model=f"phase3/{eng}",
                duration_ms=e_dur,
            )
    finally:
        runner.pending_dl_subdir = ""

    if not all_items:
        return None

    if open_top_url and runner.registry.get_capability("browser.open_url") is not None:
        o_res = runner.exec_manager.execute_task(
            IntegrationTask("browser", "open_url", {"url": open_top_url}, task_id="v11_open_top")
        )
        all_items.append({"task_id": "v11_open_top", "capability": "browser.open_url", **o_res.to_dict()})

    parts: list[str] = []
    for it in all_items:
        cap = it.get("capability")
        data = it.get("data") if isinstance(it.get("data"), dict) else {}
        if cap == "deep_research.search" and live_hit:
            rs = data.get("results") or []
            if rs:
                snippets = [
                    f"{r.get('title')}"
                    + (f" ({r['published_at'][:16]})" if r.get("published_at") else "")
                    + (f" : {r['snippet'][:180]}" if r.get("snippet") else "")
                    + f" [{r.get('url')}]"
                    for r in rs[:5]
                ]
                parts.append(f"Sources récentes vérifiées (date : {ctx.now_label}) : " + " | ".join(snippets))
                continue
        if cap == "downloader.download_file" and it.get("status") == "success" and data.get("path"):
            _sz = int(data.get("size_bytes") or 0)
            _sz_txt = f"{_sz / (1024*1024):.2f} Mo" if _sz >= 1024*1024 else f"{_sz / 1024:.1f} Ko"
            parts.append(f"fichier téléchargé et vérifié dans {data['path']} ({_sz_txt})")
            continue
        desc = runner._describe_phase3_result(it)
        if desc:
            parts.append(desc)

    _joined = "; ".join(parts)
    fallback_reply = ((_joined[0].upper() + _joined[1:]) + ".") if _joined else "Traitement terminé."
    reply = fallback_reply

    lang_gw = runner._gw("language")
    if lang_gw is not None and parts:
        prompt = (
            f"Nous sommes le {ctx.now_label}. "
            f"Réponds en français naturel (2 à 4 phrases courtes, sans markdown) à la demande : « {plan.rewritten_request} ». "
            f"Appuie-toi UNIQUEMENT sur ces résultats vérifiés : {' ; '.join(parts)}. "
            "Si les sources ne confirment pas exactement la réponse demandée, dis-le honnêtement. "
            "Cite les chemins exacts des fichiers téléchargés s'il y en a."
        )
        t_lang = time.perf_counter()
        lresp = run_agent(
            "language",
            prompt,
            context={"history": [], "verified_results": list(all_items)},
            gateway=lang_gw,
            offline=False,
        )
        l_dur = int((time.perf_counter() - t_lang) * 1000)
        l_txt = str((lresp.to_protocol_dict().get("claimed_by_agent") or {}).get("text") or "").strip()
        if l_txt and not l_txt.startswith("Je n'arrive pas à joindre") and not l_txt.startswith("Je n'ai exécuté aucune action"):
            reply = runner._dedupe_sentences(l_txt)
        runner._emit(events, "completed", "language", "runner", "t_lang", "success", model=runner._model_label(lang_gw, fallback="language"), duration_ms=l_dur)

    has_err = any(it.get("status") == "error" for it in all_items)
    has_ok = any(it.get("status") == "success" for it in all_items)
    overall = "success" if (has_ok and not has_err) else ("failed" if has_err and not has_ok else "success")

    _v10_push_history(runner, raw, reply)
    return runner._envelope(request_id, overall, reply, all_items, events, started)
# === END V10_SMART_DAG_ORCHESTRATOR ===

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
        self.last_browser_site: str | None = None
        self.last_browser_name: str | None = None
        self.last_url: str | None = None
        self.last_downloaded_path: str | None = None
        self.last_media_results: list[dict[str, Any]] = []
        self.pending_dl_format: str | None = None
        self.pending_dl_subdir: str = ""
        self.registry = build_default_registry(open_url_cb=self._open_url_via_engine)
        self.exec_manager = ExecutionManager(self.registry)
        self.planner = Phase3Planner(self.registry)

    def reset(self) -> None:
        self.history.clear()
        self.verified_results.clear()
        self.pending_confirmation = None
        self.pending_needs_info = None
        self.last_browser_site = None
        self.last_browser_name = None
        self.last_url = None
        self.last_downloaded_path = None
        self.last_media_results = []
        self.last_search_results = []
        self.last_topic = None
        self.pending_dl_format = None
        self.pending_dl_subdir = ""
        self.last_plan_contract = None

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
        if not reply_clean and getattr(self, "verified_results", None):
            _last_s = _summarize_task(self.verified_results[-1]) if "_summarize_task" in globals() else ""
            if _last_s:
                return _last_s
        return reply_clean or "Aucune information exploitable retournée pour cette action."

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

    def _open_url_via_engine(self, url: str, browser: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"url": url}
        if browser:
            params["browser"] = browser
        resp = self.eng.submit("open_url", params, task_id=str(uuid.uuid4()))
        v = interpret_engine_response(resp)
        if v["status"] == "success":
            self.last_browser_site = url
            if browser:
                self.last_browser_name = browser
            return {"status": "ok", "stdout": v.get("stdout", ""), "dry_run": v.get("dry_run", False)}
        return {"status": "error", "error": v.get("error") or f"decision={v['decision']}"}

    def _run_browser_task_exec(
        self,
        request_id: str,
        tid: str,
        plan: dict[str, Any],
        events: list[dict[str, Any]],
        results: list[dict[str, Any]],
        statuses: dict[str, str],
    ) -> None:
        t0 = time.perf_counter()
        drv = execute_browser_task(plan, open_url_cb=self._open_url_via_engine)
        dur = int((time.perf_counter() - t0) * 1000)
        st = "success" if drv.get("status") == "success" else "failed"
        rdict = {
            "request_id": request_id,
            "task_id": tid,
            "agent": "browser",
            "status": st,
            "claimed_by_agent": {
                **plan,
                **drv,
                "action": "browser_task",
                "dry_run": False,
            },
            "verified_by_system": True,
            "objective_reached": st == "success" and not drv.get("manual_step_required", False),
            "error": drv.get("error") if st != "success" else None,
            "duration_ms": dur,
            "model_used": "browser + pilote-engine (réel)",
        }
        results.append(rdict)
        statuses[tid] = st
        self._remember(rdict)
        self._emit(events, "completed", "browser", "runner", tid, f"browser_task -> {st}", model="browser + pilote-engine (réel)", duration_ms=dur)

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
        if action == "open_url" and st == "success":
            if params.get("url"):
                self.last_browser_site = str(params["url"])
            if params.get("browser"):
                self.last_browser_name = str(params["browser"])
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

            # Intercepter open_url : anti-placeholder + priorité CDP BrowserEngine (onglets/DOM réels)
            if action == "open_url":
                raw_url = str(params.get("url") or "").strip()
                if self._is_placeholder_url(raw_url):
                    if getattr(self, "last_url", None) and not self._is_placeholder_url(self.last_url):
                        params["url"] = self.last_url
                        raw_url = self.last_url
                    else:
                        skipped = {
                            "request_id": request_id,
                            "task_id": tid,
                            "agent": "browser",
                            "status": "failed",
                            "claimed_by_agent": {"action": "open_url", "reason": "URL placeholder refusée"},
                            "verified_by_system": True,
                            "objective_reached": False,
                            "error": f"URL fictive ignorée ({raw_url}). Demandez plutôt une recherche web pour obtenir le vrai lien.",
                        }
                        results.append(skipped)
                        statuses[tid] = "failed"
                        self._emit(events, "blocked", "runner", "browser", tid, "placeholder_url")
                        continue
                if not params.get("browser") and self.last_browser_name:
                    params["browser"] = self.last_browser_name
                br_eng = self.registry.get_engine("browser")
                if br_eng is not None and hasattr(br_eng, "_cdp_probe") and br_eng._cdp_probe(br_eng.cdp_url):
                    t0 = time.perf_counter()
                    want_new_tab = bool(chat_text and "nouvel onglet" in chat_text.lower())
                    b_res = self.exec_manager.execute_task(
                        IntegrationTask("browser", "open_url", {"url": raw_url, "browser": params.get("browser") or "brave", "new_tab": want_new_tab}, task_id=tid)
                    )
                    dur = int((time.perf_counter() - t0) * 1000)
                    if b_res.status == "success":
                        bd = b_res.data or {}
                        self.last_browser_site = str(bd.get("url") or raw_url)
                        self.last_browser_name = str(bd.get("browser") or params.get("browser") or "brave")
                        self.last_url = self.last_browser_site
                        verdict = {"status": "success", "decision": "allow", "exit_code": 0, "stdout": str(bd.get("title") or ""), "stderr": "", "dry_run": False, "executed": True, "error": None}
                        self._finalize_task(request_id, tid, agent, action, params, verdict, dur, events, results, statuses)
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

            # Tâche navigateur interactive : planification sûre + confirmation humaine + ouverture réelle
            if agent == "browser" and action == "browser_task":
                enriched = dict(params)
                if not enriched.get("site") and self.last_browser_site:
                    enriched["site"] = self.last_browser_site
                if not enriched.get("browser") and self.last_browser_name:
                    enriched["browser"] = self.last_browser_name
                goal = str(enriched.get("goal") or "").strip()
                plan = plan_browser_action("browser_task", enriched, original_text=goal)
                if "needs_info" in plan:
                    ni = plan["needs_info"]
                    self.pending_needs_info = {"original_text": goal, "needs_info": ni}
                    self._emit(events, "needs_info", "browser", "user", tid, ni.get("question", ""))
                    return self._envelope(request_id, "needs_info", str(ni.get("question", "Précisez la tâche navigateur.")), results, events, started_at, pending=ni)
                if plan.get("blocked"):
                    blocked = {
                        "request_id": request_id,
                        "task_id": tid,
                        "agent": "browser",
                        "status": "blocked",
                        "claimed_by_agent": plan,
                        "verified_by_system": True,
                        "objective_reached": False,
                        "error": plan.get("error"),
                    }
                    results.append(blocked)
                    statuses[tid] = "blocked"
                    self._remember(blocked)
                    self._emit(events, "blocked", "browser", "runner", tid, str(plan.get("error") or "bloqué"))
                    continue
                if plan.get("requires_confirmation"):
                    urls_preview = ", ".join(plan.get("action_urls") or [])
                    target_info = f" ({urls_preview})" if urls_preview else ""
                    bname = f" dans {plan['browser']}" if plan.get("browser") else ""
                    q = (
                        f"Confirmation requise pour [browser] « {plan['goal']} »"
                        f"{bname}{target_info} — aucun mot de passe ne sera manipulé. Confirmer ? (oui / non)"
                    )
                    self.pending_confirmation = {
                        "kind": "browser_task",
                        "request_id": request_id,
                        "task_id": tid,
                        "agent": "browser",
                        "action": "browser_task",
                        "params": enriched,
                        "plan": plan,
                        "remaining_queue": ordered[idx + 1 :],
                        "chat_text": chat_text,
                        "context": context,
                        "done_results": results,
                        "status_by_id": statuses,
                    }
                    self._emit(events, "awaiting_confirmation", "browser", "user", tid, q, model="browser (garde-fou humain)")
                    return self._envelope(
                        request_id,
                        "awaiting_confirmation",
                        q,
                        results,
                        events,
                        started_at,
                        pending={"kind": "browser_confirmation", "task_id": tid, "question": q},
                    )
                self._run_browser_task_exec(request_id, tid, plan, events, results, statuses)
                continue

            # Autre action non cataloguée
            skipped = {
                "request_id": request_id,
                "task_id": tid,
                "agent": agent,
                "status": "skipped",
                "claimed_by_agent": {"action": action, "params": params, "reason": "Exécuteur non encore branché en réel"},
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
                from datetime import datetime as _dt_now
                prompt = f"[Date actuelle : {_dt_now.now().strftime('%d/%m/%Y %H:%M')}] {chat_text or ''}"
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
        _m_urls = re.findall(r"https?://[^\s\)\]>\"',]+", reply or "")
        if not _m_urls:
            _m_ax = re.search(r"arXiv[\s:]+(\d{4}\.\d{4,5}(?:v\d+)?)", reply or "", re.I)
            if _m_ax:
                self.last_url = f"https://arxiv.org/abs/{_m_ax.group(1)}"
        for _u in _m_urls:
            _u_clean = _u.rstrip(".,;:!?")
            if _u_clean and not self._is_placeholder_url(_u_clean):
                self.last_url = _u_clean
                break
        if len(self.history) > 30:
            self.history = self.history[-30:]
        return self._envelope(request_id, overall, reply, results, events, started_at)

    @staticmethod
    def _is_placeholder_url(url: str) -> bool:
        u = (url or "").strip()
        low = u.lower()
        return not u or "<" in u or ">" in u or "{" in u or "}" in u or "url_de_" in low or any(d in low for d in ("example.com", "example.org", "exemple.com", "mon-site.com"))

    @staticmethod
    def _dedupe_sentences(text: str) -> str:
        raw = re.sub(r"\s+", " ", (text or "")).strip()
        if not raw:
            return ""
        parts = re.split(r"(?<=[.!?])\s+", raw)
        seen: set[str] = set()
        out: list[str] = []
        for s in parts:
            key = re.sub(r"\W+", " ", s.lower()).strip()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(s.strip())
        return " ".join(out)

    @staticmethod
    def _describe_phase3_result(item: dict[str, Any]) -> str:
        cap = str(item.get("capability") or item.get("source") or "moteur")
        st = str(item.get("status") or "error")
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        err = item.get("error") if isinstance(item.get("error"), dict) else {}
        if st == "blocked":
            return f"action bloquée par sécurité ({err.get('message') or 'interdit'})"
        if st == "needs_info":
            return str(err.get("message") or "précisions nécessaires")
        if st == "pending":
            if data.get("search_url"):
                return f"clé API non configurée ; lien de recherche prêt : {data['search_url']}"
            return str(err.get("message") or "confirmation requise")
        if st != "success":
            return f"échec ({err.get('message') or 'erreur moteur'})"
        if cap == "browser.inspect_session":
            sess = data.get("session") if isinstance(data.get("session"), dict) else {}
            state = sess.get("state", "unknown")
            if state == "authenticated":
                return f"session active détectée sur {data.get('website') or 'le site'}"
            if state == "login_required":
                return f"aucune session active sur {data.get('website') or 'le site'} (connexion requise)"
            if state == "human_verification_required":
                return "vérification humaine (CAPTCHA ou 2FA) requise sur la page"
            return f"état de session indéterminé sur {data.get('website') or 'la page'}"
        if cap == "browser.inspect_page":
            return f"page inspectée : « {data.get('title') or data.get('url') or ''} » ({len(data.get('buttons') or [])} bouton(s), {len(data.get('links') or [])} lien(s))"
        if cap == "browser.list_tabs":
            tabs = data.get("tabs") or []
            return f"{len(tabs)} onglet(s) ouvert(s)" + (f" ({', '.join(t.get('title') or t.get('url') or '' for t in tabs[:5])})" if tabs else "")
        if cap == "browser.switch_account":
            urls = ", ".join(data.get("opened_urls") or [])
            mode_lbl = "dans l'onglet actif" if data.get("mode") == "cdp" else f"dans {data.get('browser') or 'le navigateur'}"
            return f"parcours de changement de compte ouvert {mode_lbl} ({urls}) ; finalisez la connexion manuellement (aucun mot de passe manipulé)"
        if cap == "browser.download":
            return f"fichier téléchargé et vérifié : {data.get('path')} ({data.get('size_bytes')} octets)"
        if cap == "deep_research.inspect_github_repo":
            return f"Dépôt GitHub {data.get('repo')} ({data.get('stars')}★, {data.get('language') or 'langage non précisé'}, branche {data.get('default_branch')}) : {data.get('description') or ''} — README : {str(data.get('readme_excerpt') or '')[:420]} ({data.get('url')})"
        if cap == "deep_research.search":
            items = data.get("results") or []
            excerpts = data.get("excerpts") or []
            top_lines = " | ".join(
                f"{r.get('title')} [score {r.get('score')}] ({r.get('url')})"
                for r in items[:4]
            )
            ex_txt = " // ".join(f"{e.get('title')} : {str(e.get('excerpt') or '')[:220]}" for e in excerpts[:2] if e.get("excerpt"))
            return f"Deep search ({data.get('total_candidates')} candidats analysés sur {', '.join(data.get('sources_queried') or [])}) — meilleures sources : {top_lines}" + (f" — Extraits croisés : {ex_txt}" if ex_txt else "")
        if cap == "downloader.find_media":
            items = data.get("results") or []
            if not items:
                return f"aucun média trouvé pour « {data.get('query') or ''} »"
            lines = [
                f"{r.get('title')}" + (f" [{r.get('resolution')}]" if r.get("resolution") else "") + f" ({r.get('url')})"
                for r in items[:3]
            ]
            return f"{len(items)} résultat(s) ({data.get('kind')}) trouvé(s) : " + " | ".join(lines)
        if cap == "downloader.download_file":
            return f"fichier téléchargé et vérifié : {data.get('filename')} ({data.get('size_human')}) dans {data.get('path')} depuis {data.get('download_url')}"
        if cap == "browser.open_url":
            return f"page {data.get('url') or ''} ouverte" + (f" ({data.get('title')})" if data.get("title") else "")
        if cap == "github.search_repositories":
            repos = data.get("repositories") or []
            names = ", ".join(f"{r.get('full_name')} ({r.get('stars')}★)" for r in repos[:5])
            return f"{len(repos)} dépôt(s) GitHub trouvé(s) : {names}" if repos else "aucun dépôt trouvé"
        if cap == "github.list_issues":
            issues = data.get("issues") or []
            return f"{len(issues)} issue(s) ouverte(s) sur {data.get('repo')}"
        if cap == "whatsapp.prepare_message" or cap == "whatsapp.send_message":
            return f"brouillon WhatsApp préparé (non envoyé) pour {data.get('recipient')} : {data.get('wa_url')}"
        if cap == "spotify.current_track":
            return f"en lecture sur Spotify : {data.get('track')}"
        if cap == "youtube.search_videos" or cap == "research.search_youtube":
            vids = data.get("videos") or data.get("results") or []
            if vids:
                top_txt = " | ".join(
                    f"{v.get('title')}" + (f" ({v.get('channel')})" if v.get("channel") else "") + (f" [{v.get('duration')}]" if v.get("duration") else "") + f" : {v.get('url')}"
                    for v in vids[:3]
                )
                return f"{len(vids)} vidéo(s) YouTube trouvée(s) : {top_txt}"
            return "aucune vidéo YouTube trouvée"
        if cap == "research.search_arxiv":
            items = data.get("results") or []
            if not items:
                return f"aucun article scientifique trouvé pour « {data.get('query') or ''} »"
            lines = []
            for r in items[:3]:
                meta = ", ".join(x for x in (r.get("authors"), r.get("year")) if x)
                lines.append(f"{r.get('title')}" + (f" ({meta})" if meta else "") + f" : {r.get('url')}")
            return f"{len(items)} article(s) scientifique(s) trouvé(s) sur arXiv : " + " | ".join(lines)
        if cap in ("research.search_web", "research.find_and_read", "research.search_wikipedia"):
            items = data.get("results") or []
            if not items:
                return f"aucun résultat trouvé pour « {data.get('query') or ''} »"
            lines = []
            for r in items[:3]:
                title = str(r.get("title") or "").strip()
                url = str(r.get("url") or "").strip()
                lines.append(f"{title} ({url})")
            excerpt = re.sub(r"\s+", " ", str(data.get("article_excerpt") or "")).strip()[:420]
            msg = f"{len(items)} résultat(s) trouvé(s) : " + " | ".join(lines)
            if excerpt:
                msg += f" — Extrait principal : {excerpt}"
            return msg
        if cap == "research.fetch_page":
            title = str(data.get("title") or data.get("url") or "").strip()
            excerpt = re.sub(r"\s+", " ", str(data.get("text_excerpt") or "")).strip()[:500]
            return f"page lue « {title} » : {excerpt}" if excerpt else f"page lue : {title}"
        return "action effectuée"

    def _execute_phase3(
        self,
        request_id: str,
        raw: str,
        tasks: list[IntegrationTask],
        *,
        events: list[dict[str, Any]],
        done_items: list[dict[str, Any]] | None = None,
        started: float,
    ) -> dict[str, Any]:
        prior_items = list(done_items or [])
        completed_ids = {
            str(it.get("task_id"))
            for it in prior_items
            if it.get("task_id") and it.get("status") == "success"
        }
        t0 = time.perf_counter()
        out = self.exec_manager.execute_plan(tasks, completed_ids=completed_ids)
        dur = int((time.perf_counter() - t0) * 1000)
        all_items = prior_items + list(out.get("results") or [])

        # Auto-relais : si YouTube API est absente, scraper les vraies vidéos via research.search_youtube
        upgraded_items: list[dict[str, Any]] = []
        open_top_url: str | None = None
        open_top_browser: str = self.last_browser_name or "brave"
        task_by_id = {t.task_id: t for t in tasks}
        for item in all_items:
            t_orig = task_by_id.get(str(item.get("task_id") or ""))
            t_params = dict(t_orig.params) if t_orig is not None else {}
            cap = str(item.get("capability") or "")
            if cap == "youtube.search_videos" and item.get("status") == "pending" and self.registry.get_capability("research.search_youtube") is not None:
                q_yt = str((item.get("data") or {}).get("query") or t_params.get("query") or "").strip()
                if q_yt:
                    yt_res = self.exec_manager.execute_task(
                        IntegrationTask("research", "search_youtube", {"query": q_yt, "max_results": int(t_params.get("max_results") or 5), "open_top": bool(t_params.get("open_top"))}, task_id=f"{item.get('task_id')}_scrape")
                    )
                    if yt_res.status == "success":
                        item = {"task_id": f"{item.get('task_id')}_scrape", "capability": "research.search_youtube", **yt_res.to_dict()}
            if cap == "downloader.find_media" and item.get("status") == "success":
                self.last_media_results = list((item.get("data") or {}).get("results") or [])
            if cap == "downloader.download_file" and item.get("status") == "needs_info":
                self.pending_dl_format = str(t_params.get("format") or "")
            if cap == "downloader.download_file" and item.get("status") == "success":
                self.pending_dl_format = None
                _dp = str((item.get("data") or {}).get("path") or "").strip()
                _sub = str(getattr(self, "pending_dl_subdir", "") or "").strip()
                if _dp and _sub:
                    _moved = _v9_move_into_subdir(_dp, _sub)
                    if _moved != _dp:
                        _dp = _moved
                        _d = dict(item.get("data") or {})
                        _d["path"] = _moved
                        _d["folder"] = str(_V9Path(_moved).parent)
                        item["data"] = _d
                if _dp:
                    self.last_downloaded_path = _dp
            upgraded_items.append(item)

            idata = item.get("data") if isinstance(item.get("data"), dict) else {}
            best = idata.get("best_result") if isinstance(idata.get("best_result"), dict) else None
            cand_url = str((best or {}).get("url") or idata.get("url") or idata.get("search_url") or idata.get("wa_url") or "").strip()
            if cand_url and cand_url.startswith(("http://", "https://")) and not self._is_placeholder_url(cand_url):
                self.last_url = cand_url
            if (idata.get("open_top") or t_params.get("open_top") or idata.get("open_after")) and item.get("status") == "success" and cand_url.startswith(("http://", "https://")):
                open_top_url = cand_url
                open_top_browser = str(t_params.get("browser") or open_top_browser or "brave")

        all_items = upgraded_items
        if open_top_url and self.registry.get_capability("browser.open_url") is not None:
            o_res = self.exec_manager.execute_task(
                IntegrationTask("browser", "open_url", {"url": open_top_url, "browser": open_top_browser}, task_id="p3_auto_open_top")
            )
            all_items.append({"task_id": "p3_auto_open_top", "capability": "browser.open_url", **o_res.to_dict()})
            self._emit(events, "completed" if o_res.status == "success" else str(o_res.status), "execution_manager", "browser", "p3_auto_open_top", f"browser.open_url -> {open_top_url}", model="phase3/browser")

        # Mémoriser le site/navigateur actif depuis BrowserEngine
        br_eng = self.registry.get_engine("browser")
        if br_eng is not None:
            if getattr(br_eng, "last_site", None):
                self.last_browser_site = br_eng.last_site
            if getattr(br_eng, "last_browser", None):
                self.last_browser_name = br_eng.last_browser

        for item in out.get("results") or []:
            self._emit(
                events,
                "completed" if item.get("status") == "success" else str(item.get("status")),
                "execution_manager",
                str(item.get("source") or "engine"),
                str(item.get("task_id") or "p3"),
                f"{item.get('capability')} -> {item.get('status')}",
                model=f"phase3/{item.get('source')}",
                duration_ms=dur,
            )

        if out.get("status") == "pending" and out.get("pending_task"):
            pt = out["pending_task"]
            cap_id = f"{pt['engine']}.{pt['task']}"
            params = pt.get("params") or {}
            extra_info = ""
            if cap_id == "browser.switch_account":
                from pilote.agents.browser import resolve_action_urls
                urls_prev = resolve_action_urls(str(params.get("goal") or raw), str(params.get("site") or self.last_browser_site or ""))
                if urls_prev:
                    extra_info = f" -> {', '.join(urls_prev)}"
            q = f"Confirmation requise pour [{cap_id}] ({params}){extra_info}. Aucun mot de passe ne sera manipulé. Confirmer ? (oui / non)"
            self.pending_confirmation = {
                "kind": "phase3_task",
                "request_id": request_id,
                "task_id": str(pt.get("task_id") or "p3"),
                "pending_task": pt,
                "remaining_tasks": list(out.get("remaining_tasks") or []),
                "done_results": [it for it in all_items if not (it.get("task_id") == pt.get("task_id") and it.get("status") == "pending")],
                "chat_text": raw,
            }
            self._emit(events, "awaiting_confirmation", "execution_manager", "user", str(pt.get("task_id") or "p3"), q, model="phase3-guard")
            return self._envelope(request_id, "awaiting_confirmation", q, all_items, events, started, pending={"kind": "phase3_confirmation", "task": pt})

        # Synthèse unique et honnête (sans doublon ni secrets)
        parts = [self._describe_phase3_result(it) for it in all_items]
        _joined = "; ".join(parts)
        fallback_reply = ((_joined[0].upper() + _joined[1:]) + ".") if _joined else "Traitement terminé."
        reply = fallback_reply
        lang_gw = self._gw("language")
        if lang_gw is not None and parts:
            prompt = (
                f"Résume naturellement en français (1 à 3 phrases courtes, sans markdown) le résultat vérifié suivant : "
                f"{' ; '.join(parts)}. Ne prétends jamais qu'un message est envoyé ou qu'un compte est connecté si le résultat indique une action manuelle. Si une page/PDF est ouverte dans le navigateur, confirme simplement qu'elle est ouverte avec son URL (ne dis pas que tu ne peux pas la résumer sauf si on te demande un résumé)."
            )
            t_l = time.perf_counter()
            lresp = run_agent("language", prompt, context={"history": [], "verified_results": list(all_items)}, gateway=lang_gw, offline=False)
            l_dur = int((time.perf_counter() - t_l) * 1000)
            l_txt = str((lresp.to_protocol_dict().get("claimed_by_agent") or {}).get("text") or "").strip()
            if l_txt and not l_txt.startswith("Je n'arrive pas à joindre") and not l_txt.startswith("Je n'ai exécuté aucune action"):
                reply = self._dedupe_sentences(l_txt)
            self._emit(events, "completed", "language", "runner", "t_lang", "success", model=self._model_label(lang_gw, fallback="language"), duration_ms=l_dur)

        status_map = {"success": "success", "error": "failed", "blocked": "blocked", "needs_info": "needs_info", "pending": "success"}
        overall = status_map.get(str(out.get("status")), "success")
        self.history.append({"role": "user", "content": raw})
        self.history.append({"role": "assistant", "content": reply})
        if len(self.history) > 30:
            self.history = self.history[-30:]
        return self._envelope(request_id, overall, reply, all_items, events, started)

    def _resume_phase3(
        self,
        pend: dict[str, Any],
        *,
        yes: bool,
        raw: str,
        events: list[dict[str, Any]],
        started: float,
    ) -> dict[str, Any]:
        pt_dict = dict(pend["pending_task"])
        rem = [IntegrationTask(**t) for t in (pend.get("remaining_tasks") or [])]
        done = list(pend.get("done_results") or [])
        if not yes:
            self._emit(events, "cancelled", "user", "phase3", str(pt_dict.get("task_id") or "p3"), raw)
            cancelled = {"task_id": pt_dict.get("task_id"), "capability": f"{pt_dict['engine']}.{pt_dict['task']}", "status": "blocked", "source": pt_dict["engine"], "error": {"code": "user_cancelled", "message": "Refusé par l'utilisateur."}}
            done.append(cancelled)
            return self._envelope(pend["request_id"], "success", "Action annulée à votre demande.", done, events, started)
        self._emit(events, "confirmed", "user", "phase3", str(pt_dict.get("task_id") or "p3"), raw)
        confirmed = IntegrationTask(**{**pt_dict, "confirmed": True})
        return self._execute_phase3(pend["request_id"], str(pend.get("chat_text") or ""), [confirmed, *rem], events=events, done_items=done, started=started)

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
                results = list(pend.get("done_results") or [])
                statuses = dict(pend.get("status_by_id") or {})
                if pend.get("kind") == "phase3_task":
                    return self._resume_phase3(pend, yes=yes, raw=raw, events=events, started=started)
                if pend.get("kind") == "browser_task":
                    self._emit(events, "confirmed" if yes else "cancelled", "user", "browser", pend["task_id"], raw)
                    if yes:
                        self._run_browser_task_exec(pend["request_id"], pend["task_id"], pend["plan"], events, results, statuses)
                    else:
                        cancelled = {
                            "request_id": pend["request_id"],
                            "task_id": pend["task_id"],
                            "agent": "browser",
                            "status": "cancelled",
                            "claimed_by_agent": {"action": "browser_task", "params": pend["params"]},
                            "verified_by_system": True,
                            "objective_reached": False,
                            "error": "Refusé par l'utilisateur.",
                        }
                        results.append(cancelled)
                        statuses[pend["task_id"]] = "cancelled"
                        self._remember(cancelled)
                else:
                    self._emit(events, "confirmed" if yes else "cancelled", "user", "pilote-engine", pend["task_id"], raw)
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
            if pend.get("kind") not in ("browser_task", "phase3_task") and pend.get("confirmation_id"):
                self.eng.confirm(pend["confirmation_id"], yes=False)
            self.pending_confirmation = None
            src_to = "phase3" if pend.get("kind") == "phase3_task" else ("browser" if pend.get("kind") == "browser_task" else "pilote-engine")
            self._emit(events, "cancelled", "runner", src_to, pend["task_id"], "Remplacé par une nouvelle demande")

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

        # Vérification locale directe du dossier ~/Téléchargements (jamais de retéléchargement)
        _low_raw = (raw or "").lower()
        _is_dl_check = (
            any(k in _low_raw for k in ("téléchargement", "telechargement"))
            and any(k in _low_raw for k in ("vérifi", "verifi", "est-il", "est il", "est-elle", "est elle", "bel et bien", "présent", "present", "dans mon pc", "dans le dossier", "liste"))
            and not re.search(r"\bt[eé]l[eé]charge[rs]?\b", _low_raw)
        )
        if _is_dl_check:
            from pathlib import Path as _P
            _dl_dir = _P.home() / "Téléchargements"
            if not _dl_dir.is_dir():
                _dl_dir = _P.home() / "Downloads"
            _files = sorted((f for f in _dl_dir.iterdir() if f.is_file()), key=lambda f: f.stat().st_mtime, reverse=True) if _dl_dir.is_dir() else []
            _last = getattr(self, "last_downloaded_path", None)
            if _last and _P(_last).is_file():
                _lp = _P(_last)
                _sz = _lp.stat().st_size
                _sz_txt = f"{_sz / (1024*1024):.2f} Mo" if _sz >= 1024*1024 else f"{_sz / 1024:.1f} Ko"
                _recent = ", ".join(f.name for f in _files[:5])
                _reply = f"Oui, {_lp.name} ({_sz_txt}) est bien présent dans {_lp.parent}. Fichiers récents : {_recent}."
            elif _files:
                _recent = ", ".join(f"{f.name} ({f.stat().st_size // 1024} Ko)" for f in _files[:5])
                _reply = f"Contenu récent de {_dl_dir} : {_recent}."
            else:
                _reply = f"Le dossier {_dl_dir} est vide ou introuvable."
            self.history.append({"role": "user", "content": raw})
            self.history.append({"role": "assistant", "content": _reply})
            self._emit(events, "completed", "investigator", "runner", "t_dl_check", str(_dl_dir), model="local (fs verify)")
            return self._envelope(request_id, "success", _reply, [], events, started)

        # Reprise automatique d'un téléchargement si l'utilisateur fournit un owner/repo ou une URL juste après un needs_info
        _pending_fmt = getattr(self, "pending_dl_format", None)
        if _pending_fmt is not None:
            _m_gh_u = re.search(r"https?://[^\s]+", raw)
            _m_gh_s = re.search(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\b", raw)
            _dl_tgt = _m_gh_u.group(0) if _m_gh_u else (f"https://github.com/{_m_gh_s.group(1)}" if _m_gh_s else None)
            if _dl_tgt:
                self.pending_dl_format = None
                return self._execute_phase3(
                    request_id, raw,
                    [IntegrationTask("downloader", "download_file", {"url": _dl_tgt, "format": _pending_fmt}, task_id="p3_dl_resume")],
                    events=events, started=started,
                )

        # Téléchargement multiple ("Telecharge moi les 5 photos") depuis self.last_media_results
        _v10_resp = _v10_execute_plan(self, request_id, raw, events, started)
        if _v10_resp is not None:
            return _v10_resp
        self.pending_dl_subdir = _v9_extract_dl_subdir(raw)
        _last_med = list(getattr(self, "last_media_results", []) or [])
        _m_batch = re.search(r"\b(?:t[eé]l[eé]charge[rs]?|download)\b.*?\b([2-9]|10)\b\s*(?:photos?|images?|wallpapers?|fonds?|fichiers?)", raw, re.I)
        if _m_batch and _last_med:
            _cnt = min(int(_m_batch.group(1)), len(_last_med), 10)
            _btasks = [
                IntegrationTask("downloader", "download_file", {"url": str(it["url"]), "filename": str(it.get("title") or "")}, task_id=f"p3_dl_b{i+1}")
                for i, it in enumerate(_last_med[:_cnt]) if it.get("url")
            ]
            if _btasks:
                return self._execute_phase3(request_id, raw, _btasks, events=events, started=started)

        # Phase 3 : Planner consultable par capacités (browser avancé, YouTube, Spotify, WhatsApp, GitHub)
        p3_tasks = self.planner.plan(raw, last_site=self.last_browser_site, last_browser=self.last_browser_name, last_url=getattr(self, "last_url", None))
        if p3_tasks:
            caps = ", ".join(t.capability_id() for t in p3_tasks)
            self._emit(events, "planned", "planner", "execution_manager", p3_tasks[0].task_id, f"[{caps}]", model="phase3-planner")
            return self._execute_phase3(request_id, raw, p3_tasks, events=events, started=started)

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
    for role in ("planner", "classifier", "language", "investigator", "repair"):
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
