"""Conformité au cahier des charges : résultats normalisés (§58, §62) et protocole versionné (§76)."""
from nexora_intelligence.runtime.worker import NexoraWorker, PROTOCOL_VERSION, normalize_result


def test_status_success_requires_verification():
    assert normalize_result("a", {"ok": True, "verified": True}, 1)["status"] == "success"
    # code de retour 0 sans preuve : jamais « success » (§62)
    assert normalize_result("a", {"ok": True, "verified": False}, 1)["status"] == "unknown"


def test_status_failed_and_blocked():
    assert normalize_result("a", {"ok": False}, 1)["status"] == "failed"
    assert normalize_result("a", {"ok": False, "blocked": True}, 1)["status"] == "blocked"


def test_normalized_result_keeps_legacy_fields():
    r = normalize_result("system.info", {"ok": True, "data": {"x": 1}, "verified": True}, 7)
    assert r["data"] == {"x": 1} and r["operation"] == "system.info" and r["duration_ms"] == 7
    assert r["operation_id"].startswith("op_")


def test_unknown_tool_is_explicit_failure():
    r = NexoraWorker().handle("execute_tool", {"action": "nope.nope", "params": {}})
    assert r["ok"] is False


def test_execute_tool_returns_status():
    r = NexoraWorker().handle("execute_tool", {"action": "system.info", "params": {}, "dry_run": True})
    assert r["status"] in {"success", "unknown", "failed"} and "operation_id" in r


def test_protocol_version_constant():
    assert PROTOCOL_VERSION == 1
