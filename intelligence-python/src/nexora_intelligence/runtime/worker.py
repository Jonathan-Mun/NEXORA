"""Worker persistant JSON (stdin/stdout) piloté par le noyau Rust NEXORA V1."""
from __future__ import annotations

import json
import sys
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from nexora_intelligence.models.client import FallbackLLMRouter
from nexora_intelligence.synthesis.response_generator import report_needs_llm, synthesize_report
from nexora_intelligence.tools.registry import build_default_registry
from nexora_intelligence.understanding.task_planner import create_plan


PROTOCOL_VERSION = 1


def normalize_result(action: str, raw: dict[str, Any], duration_ms: int) -> dict[str, Any]:
    """Ajoute le statut normalisé (cahier des charges §58) sans retirer les champs existants.

    success = exécuté ET vérifié ; unknown = exécuté mais non vérifié ; failed = erreur.
    Un code de retour nul seul n'est jamais un succès (§62).
    """
    out = dict(raw)
    ok = bool(out.get("ok"))
    verified = bool(out.get("verified"))
    if out.get("blocked"):
        status = "blocked"
    elif not ok:
        status = "failed"
    elif verified:
        status = "success"
    else:
        status = "unknown"
    out.setdefault("operation_id", f"op_{uuid.uuid4().hex[:10]}")
    out["operation"] = action
    out["status"] = status
    out["duration_ms"] = duration_ms
    out["verification"] = {"status": "success" if verified else ("failed" if not ok else "unknown")}
    return out


class NexoraWorker:
    def __init__(self, repo_root: Path | None = None, llm_factory: Any = None) -> None:
        self.repo_root = repo_root or Path.cwd()
        self.registry = build_default_registry()
        self._llm_factory = llm_factory

    def _llm(self, role: str) -> Any:
        if self._llm_factory is not None:
            return self._llm_factory(role)
        return FallbackLLMRouter.from_config(self.repo_root, role=role)

    def handle(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "ping":
            return {"pong": True, "tools": len(self.registry)}
        if method == "list_tools":
            return {"tools": list(self.registry.keys())}
        if method == "plan":
            return create_plan(
                str(params.get("prompt") or ""),
                self._llm("planner"),
                self.registry,
                history=list(params.get("history") or []),
                state=dict(params.get("state") or {}),
                request_id=params.get("request_id"),
            )
        if method == "execute_tool":
            action = str(params.get("action") or "").strip()
            spec = self.registry.get(action)
            if spec is None:
                return {"ok": False, "data": {}, "verified": False, "error": f"Outil inconnu : {action}", "recoverable": False}
            t0 = time.monotonic()
            raw = spec.handler(dict(params.get("params") or {}), bool(params.get("dry_run", False)))
            return normalize_result(action, raw, int((time.monotonic() - t0) * 1000))
        if method == "synthesize":
            report = dict(params.get("report") or {})
            needs_llm = report_needs_llm(report)
            llm = self._llm("synthesis") if needs_llm else None
            return {"reply": synthesize_report(str(params.get("prompt") or ""), report, llm=llm)}
        raise ValueError(f"Méthode RPC inconnue : {method}")


def main() -> int:
    worker = NexoraWorker(repo_root=Path.cwd())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req_id = 0
        try:
            msg = json.loads(line)
            req_id = int(msg.get("id", 0))
            version = int(msg.get("protocol", PROTOCOL_VERSION))
            if version != PROTOCOL_VERSION:
                raise ValueError(f"Version de protocole non supportée : {version} (attendu {PROTOCOL_VERSION})")
            res = worker.handle(str(msg.get("method") or ""), dict(msg.get("params") or {}))
            out = {"protocol": PROTOCOL_VERSION, "id": req_id, "ok": True, "result": res, "error": None}
        except Exception as exc:
            print(f"[worker error] {exc}\n{traceback.format_exc(limit=3)}", file=sys.stderr, flush=True)
            out = {"protocol": PROTOCOL_VERSION, "id": req_id, "ok": False, "result": None, "error": str(exc)[:300]}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
