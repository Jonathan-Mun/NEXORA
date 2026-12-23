"""Planification centralisée : 1 appel LLM -> validation JSON stricte."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

from nexora_intelligence.models.client import LLMRequest
from nexora_intelligence.prompts.planner import PLANNER_SYSTEM
from nexora_intelligence.schemas.contracts import extract_json_object, validate_plan_dict
from nexora_intelligence.tools.registry import ToolSpec, describe_for_planner


def create_plan(
    prompt: str,
    llm: Any,
    registry: dict[str, ToolSpec],
    *,
    history: list[dict[str, str]] | None = None,
    state: dict[str, Any] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    req_id = request_id or f"req_{uuid.uuid4().hex[:8]}"
    user_payload = {
        "date": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "request_id": req_id,
        "original_prompt": prompt,
        "session_state": state or {},
        "recent_history": (history or [])[-6:],
    }
    sys_msg = PLANNER_SYSTEM + "\n\nOUTILS DISPONIBLES :\n" + describe_for_planner(registry)
    messages = [
        {"role": "system", "content": sys_msg},
        {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
    ]

    last_err: Exception | None = None
    last_text = ""
    valid_actions = set(registry.keys())
    for attempt in range(2):
        if attempt == 1 and last_err is not None:
            if last_text:
                messages.append({"role": "assistant", "content": last_text[:1500]})
            messages.append({
                "role": "user",
                "content": (
                    f"Plan JSON invalide ({last_err}). "
                    "Renvoie UNIQUEMENT un objet JSON valide avec 'tasks': [{'id':'task_001','objective':'...','execution_mode':'sequential','depends_on':[],'subtasks':[{'id':'s1','action':'...','instruction':'...','depends_on':[],'input':{}}]}]."
                ),
            })
        resp = llm.complete(LLMRequest(messages=messages, max_tokens=1400, temperature=0.0, json_mode=True))
        last_text = resp.text
        try:
            raw_obj = extract_json_object(resp.text)
            return validate_plan_dict(raw_obj, prompt, req_id, valid_actions)
        except Exception as exc:
            last_err = exc
    raise ValueError(f"Impossible d'obtenir un plan JSON valide : {last_err}")
