"""Validation stricte des plans JSON produits par le LLM."""
from __future__ import annotations

import json
import re
from typing import Any

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)
_UNSAFE_SUDO_SPLIT_RE = re.compile(r"[|<>`]|\$\(")
_SUDO_WORD_RE = re.compile(r"\bsudo\b")


def extract_json_object(raw_text: str) -> dict[str, Any]:
    s = (raw_text or "").strip()
    m = _JSON_BLOCK_RE.search(s)
    if m:
        s = m.group(1)
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("Aucun objet JSON trouvé dans la réponse du modèle")
    obj = json.loads(s[start : end + 1])
    if not isinstance(obj, dict):
        raise ValueError("La réponse JSON doit être un objet")
    return obj


def _extract_input(rs: dict[str, Any]) -> dict[str, Any]:
    raw_in = rs.get("input")
    if raw_in is None:
        raw_in = rs.get("params")
    if raw_in is None:
        raw_in = rs.get("arguments")
    return dict(raw_in) if isinstance(raw_in, dict) else {}


def _split_chained_sudo_subtask(sub: dict[str, Any]) -> list[dict[str, Any]]:
    """Découpe `sudo a && sudo b` en sous-tâches séquentielles soumises chacune à pilote-guard."""
    if sub.get("action") != "system.run_command":
        return [sub]
    cmd = str((sub.get("input") or {}).get("command") or "").strip()
    if not cmd or not _SUDO_WORD_RE.search(cmd):
        return [sub]
    if ("&&" not in cmd and ";" not in cmd) or _UNSAFE_SUDO_SPLIT_RE.search(cmd):
        return [sub]
    parts = [p.strip() for p in re.split(r"\s*(?:&&|;)\s*", cmd) if p.strip()]
    if len(parts) <= 1 or len(parts) > 6:
        return [sub]

    out: list[dict[str, Any]] = []
    prev_id: str | None = None
    for idx, part in enumerate(parts, start=1):
        ns = dict(sub)
        ns["id"] = f"{sub['id']}_{idx}"
        ns["instruction"] = part
        ns["input"] = {"command": part}
        ns["depends_on"] = list(sub.get("depends_on") or []) if idx == 1 else [str(prev_id)]
        ns["output"] = sub.get("output") if idx == len(parts) else None
        out.append(ns)
        prev_id = ns["id"]
    return out


def _normalize_dependencies(tasks: list[dict[str, Any]]) -> None:
    """Résout les dépendances subtask.depends_on (task_id, output, sudo splitté)."""
    renamed_tail: dict[str, str] = {}
    for t in tasks:
        new_subs: list[dict[str, Any]] = []
        for s in t.get("subtasks") or []:
            orig_id = s["id"]
            expanded = _split_chained_sudo_subtask(s)
            if len(expanded) > 1:
                renamed_tail[orig_id] = expanded[-1]["id"]
            new_subs.extend(expanded)
        t["subtasks"] = new_subs

    sub_ids: set[str] = set()
    task_last_sub: dict[str, str] = {}
    output_to_sub: dict[str, str] = {}
    for t in tasks:
        subs = t.get("subtasks") or []
        for s in subs:
            sid = s["id"]
            sub_ids.add(sid)
            if s.get("output"):
                output_to_sub[str(s["output"])] = sid
        if subs:
            task_last_sub[t["id"]] = subs[-1]["id"]

    valid_task_ids = set(task_last_sub.keys())
    for t in tasks:
        t["depends_on"] = [d for d in t.get("depends_on") or [] if d in valid_task_ids and d != t["id"]]
        subs = t.get("subtasks") or []
        for idx, s in enumerate(subs):
            resolved: list[str] = []
            seen: set[str] = set()
            candidates = list(s.get("depends_on") or [])
            if idx == 0:
                for td in t["depends_on"]:
                    candidates.append(td)
            for dep in candidates:
                target = renamed_tail.get(dep, dep)
                if target not in sub_ids:
                    if target in task_last_sub:
                        target = task_last_sub[target]
                    elif target in output_to_sub:
                        target = output_to_sub[target]
                if target == s["id"] or target in seen:
                    continue
                resolved.append(target)
                seen.add(target)
            s["depends_on"] = resolved


def validate_plan_dict(obj: dict[str, Any], original_prompt: str, request_id: str, valid_actions: set[str]) -> dict[str, Any]:
    mode = str(obj.get("mode") or "plan").strip().lower()
    if mode not in ("plan", "chat"):
        mode = "plan"

    direct_reply = obj.get("direct_reply")
    if mode == "chat":
        return {
            "request_id": request_id,
            "original_prompt": original_prompt,
            "mode": "chat",
            "direct_reply": str(direct_reply or "").strip(),
            "tasks": [],
        }

    raw_tasks = obj.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ValueError("Le plan en mode 'plan' doit contenir une liste 'tasks' non vide")

    tasks: list[dict[str, Any]] = []
    seen_task_ids: set[str] = set()
    seen_sub_ids: set[str] = set()

    for ti, rt in enumerate(raw_tasks[:12], start=1):
        if not isinstance(rt, dict):
            continue
        tid = str(rt.get("id") or f"task_{ti:03d}").strip()
        if tid in seen_task_ids:
            tid = f"{tid}_{ti}"
        seen_task_ids.add(tid)

        exec_mode = str(rt.get("execution_mode") or "sequential").strip().lower()
        if exec_mode not in ("sequential", "parallel"):
            exec_mode = "sequential"

        raw_subs = rt.get("subtasks")
        if not isinstance(raw_subs, list) or not raw_subs:
            raw_subs = rt.get("steps")
        if (not isinstance(raw_subs, list) or not raw_subs) and str(rt.get("action") or "").strip():
            raw_subs = [{
                "id": f"{tid}_sub_001",
                "action": rt.get("action"),
                "instruction": rt.get("instruction") or rt.get("objective") or rt.get("action"),
                "depends_on": rt.get("depends_on") or [],
                "input": _extract_input(rt),
                "output": rt.get("output"),
                "tool_requirements": rt.get("tool_requirements") or [],
                "condition": rt.get("condition"),
                "verification": rt.get("verification"),
                "retry_policy": rt.get("retry_policy") or {},
            }]
        if not isinstance(raw_subs, list) or not raw_subs:
            raise ValueError(f"La tâche {tid} doit contenir au moins une sous-tâche")

        subs: list[dict[str, Any]] = []
        for si, rs in enumerate(raw_subs[:12], start=1):
            if not isinstance(rs, dict):
                continue
            sid = str(rs.get("id") or f"{tid}_sub_{si:03d}").strip()
            if sid in seen_sub_ids:
                sid = f"{sid}_{si}"
            seen_sub_ids.add(sid)

            action = str(rs.get("action") or "").strip()
            if not action:
                raise ValueError(f"Sous-tâche {sid} sans 'action'")
            if valid_actions and action not in valid_actions:
                raise ValueError(f"Action inconnue '{action}' sur {sid}")

            rp = rs.get("retry_policy") if isinstance(rs.get("retry_policy"), dict) else {}
            max_retries = max(0, min(5, int(rp.get("max_retries", 1))))
            backoff_ms = max(0, min(10000, int(rp.get("backoff_ms", 250))))

            subs.append({
                "id": sid,
                "action": action,
                "instruction": str(rs.get("instruction") or action).strip(),
                "depends_on": [str(d) for d in (rs.get("depends_on") or []) if d],
                "input": _extract_input(rs),
                "output": str(rs["output"]).strip() if rs.get("output") else None,
                "tool_requirements": [str(x) for x in (rs.get("tool_requirements") or []) if x],
                "condition": str(rs["condition"]).strip() if rs.get("condition") else None,
                "verification": str(rs["verification"]).strip() if rs.get("verification") else None,
                "retry_policy": {"max_retries": max_retries, "backoff_ms": backoff_ms},
            })
        tasks.append({
            "id": tid,
            "objective": str(rt.get("objective") or rt.get("instruction") or tid).strip(),
            "execution_mode": exec_mode,
            "depends_on": [str(d) for d in (rt.get("depends_on") or []) if d],
            "subtasks": subs,
        })

    _normalize_dependencies(tasks)

    return {
        "request_id": request_id,
        "original_prompt": original_prompt,
        "mode": "plan",
        "direct_reply": None,
        "tasks": tasks,
    }
