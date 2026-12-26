"""Tests complets hors-ligne du moteur NEXORA V4.0 (architecture OpenInterpreter / Codex)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from nexora_intelligence.engine.agent_loop import AgentLoop, ProgressAccounting, compact_messages
from nexora_intelligence.engine.apply_patch import apply_patch_text
from nexora_intelligence.engine.orchestrator import ApprovalRequirement, ToolOrchestrator
from nexora_intelligence.engine.tool_surface import EngineTool, ToolSurface, register_legacy_registry
from nexora_intelligence.engine.unified_exec import HeadTailBuffer, UNIFIED_EXEC_ENV, UnifiedExecManager
from nexora_intelligence.engine.wire_compat import (
    ToolCallItem,
    WireResponse,
    parse_chat_completion_response,
    sanitize_body_for_provider,
    sanitize_messages_for_provider,
)


def test_wire_compat_deepseek_and_groq_sanitization() -> None:
    msgs = [
        {"role": "user", "content": "test"},
        {
            "role": "assistant",
            "content": None,
            "reasoning_content": "pensée interne",
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "exec_command", "arguments": {"cmd": "ls"}}}],
        },
    ]
    groq_msgs = sanitize_messages_for_provider(msgs, provider_name="groq", base_url="https://api.groq.com/openai/v1")
    assert "reasoning_content" not in groq_msgs[1]
    assert isinstance(groq_msgs[1]["tool_calls"][0]["function"]["arguments"], str)

    ds_msgs = sanitize_messages_for_provider(msgs, provider_name="deepseek", base_url="https://api.deepseek.com", model="deepseek-v4-pro")
    assert ds_msgs[1].get("reasoning_content") == "pensée interne"

    body = sanitize_body_for_provider(
        {"model": "deepseek-v4-pro", "reasoning_effort": "low", "store": False, "service_tier": "auto", "verbosity": "low"},
        provider_name="deepseek",
        base_url="https://api.deepseek.com",
        model="deepseek-v4-pro",
    )
    for k in ("reasoning_effort", "store", "service_tier", "verbosity"):
        assert k not in body

    parsed = parse_chat_completion_response(
        {"choices": [{"message": {"content": '{"tool":"exec_command","arguments":{"cmd":"whoami"}}'}}], "usage": {"total_tokens": 42}},
        allowed_tool_names={"exec_command"},
    )
    assert len(parsed.tool_calls) == 1 and parsed.tool_calls[0].name == "exec_command"
    assert parsed.total_tokens == 42


def test_head_tail_buffer_preserves_head_and_tail() -> None:
    buf = HeadTailBuffer(max_bytes=512)
    buf.append(b"DEBUT_LOG\n" + b"x" * 2000 + b"\nERREUR_FINALE")
    text, tokens, truncated = buf.render(max_tokens=1000)
    assert truncated is True
    assert "DEBUT_LOG" in text
    assert "ERREUR_FINALE" in text
    assert tokens > 400


def test_unified_exec_sync_async_and_clean_env() -> None:
    mgr = UnifiedExecManager()
    res = mgr.exec_command("echo \"$PAGER:$NO_COLOR:$TERM\"", sandbox_mode="off")
    assert res["ok"] is True and res["exit_code"] == 0
    assert res["output"].strip() == "cat:1:dumb"
    assert UNIFIED_EXEC_ENV["GIT_PAGER"] == "cat"

    # Commande longue qui rend un session_id puis écriture stdin / polling
    bg = mgr.exec_command("read -r NAME; echo BONJOUR_$NAME", yield_time_ms=250, sandbox_mode="off")
    assert bg["status"] == "running" and "session_id" in bg
    sid = bg["session_id"]
    after = mgr.write_stdin(sid, "NEXORA\n", yield_time_ms=1000)
    assert after["status"] == "exited" and after["exit_code"] == 0
    assert "BONJOUR_NEXORA" in after["output"]

    # Terminaison propre d'un processus bloqué
    sleeper = mgr.exec_command("sleep 30", yield_time_ms=250, sandbox_mode="off")
    assert sleeper["status"] == "running"
    term = mgr.terminate_session(sleeper["session_id"])
    assert term["ok"] is True


def test_apply_patch_atomic_and_traversal_blocked() -> None:
    with tempfile.TemporaryDirectory(dir="/tmp") as td:
        target = Path(td) / "hello.txt"
        add_patch = f"*** Begin Patch\n*** Add File: {target}\n+alpha\n+beta\n+gamma\n*** End Patch\n"
        r1 = apply_patch_text(add_patch)
        assert r1["ok"] is True and str(target.resolve()) in r1["changed_files"]
        assert target.read_text(encoding="utf-8") == "alpha\nbeta\ngamma\n"

        upd_patch = f"*** Begin Patch\n*** Update File: {target}\n@@\n alpha\n-beta\n+BETA_V4\n gamma\n*** End Patch\n"
        r2 = apply_patch_text(upd_patch)
        assert r2["ok"] is True and "-beta" in r2["diff"] and "+BETA_V4" in r2["diff"]
        assert target.read_text(encoding="utf-8") == "alpha\nBETA_V4\ngamma\n"

        # No-op détecté proprement
        r_noop = apply_patch_text(add_patch.replace("beta", "BETA_V4"))
        assert r_noop["ok"] is True and r_noop["no_op"] is True

        # Traversal hors zones autorisées bloqué
        bad = apply_patch_text("*** Begin Patch\n*** Add File: /etc/nexora_forbidden_test\n+oops\n*** End Patch\n")
        assert bad["ok"] is False


def test_orchestrator_permissions_prefix_and_sandbox_escalation() -> None:
    prompts: list[tuple[str, bool]] = []

    def fake_confirm(action: str, reason: str, prefix: list[str], human_only: bool) -> str:
        prompts.append((action, human_only))
        if human_only and "escalade" in action:
            return "deny"
        return "prefix" if not human_only else "once"

    orch = ToolOrchestrator(sandbox_mode="off", approval_policy="on-request", confirm_fn=fake_confirm)
    assert orch.classify_command("rm -rf /").requirement == ApprovalRequirement.FORBIDDEN
    assert orch.classify_command("sudo apt install vlc").requirement == ApprovalRequirement.NEEDS_HUMAN_APPROVAL
    assert orch.classify_command("ls -la && uname -a").requirement == ApprovalRequirement.SKIP

    # Première exécution non-read-only -> demande confirmation -> prefix mémorisé
    r1 = orch.run_exec_command({"cmd": "python3 -c 'print(123)'"})
    assert r1["ok"] is True and "123" in r1["output"]
    assert len(prompts) == 1
    r2 = orch.run_exec_command({"cmd": "python3 -c 'print(456)'"})
    assert r2["ok"] is True and "456" in r2["output"]
    assert len(prompts) == 1  # mémorisé via prefix_rule !

    # Commande interdite jamais exécutée
    r_bad = orch.run_exec_command({"cmd": "rm -rf /"})
    assert r_bad["ok"] is False and r_bad.get("blocked") is True


def test_tool_surface_lazy_search_and_schema_reduction() -> None:
    class _FakeSpec:
        def __init__(self, desc: str, params: str) -> None:
            self.description = desc
            self.params = params
            self.handler = lambda p, d: {"ok": True, "echo": p}

    legacy = {
        "browser.smart_search": _FakeSpec("Recherche web intelligente", '{"query":"..."}'),
        "sys.wifi_info": _FakeSpec("Informations réseau Wi-Fi et DNS", "{}"),
        "sys.bt_status": _FakeSpec("État Bluetooth", "{}"),
        "system.run_command": _FakeSpec("Ancien shell", '{"command":"..."}'),
    }
    for i in range(40):
        legacy[f"sys.extra_tool_{i}"] = _FakeSpec(f"Outil métier numéro {i}", "{}")

    surface = ToolSurface()
    surface.register(EngineTool("exec_command", "exec", {"type": "object", "properties": {}}, "direct", False, lambda p, d: {"ok": True}))
    surface.register(EngineTool("tool_search", "search", {"type": "object", "properties": {}}, "direct", True, lambda p, d: surface.search_deferred(str(p.get("query", "")))))
    register_legacy_registry(surface, legacy)

    initial_schemas = surface.visible_schemas()
    assert len(initial_schemas) == 3  # exec_command + tool_search + browser.smart_search
    assert all(s["function"]["name"] != "system__run_command" for s in initial_schemas)

    found = surface.search_deferred("wifi dns", max_results=2)
    assert found["count"] >= 1
    assert any(item["real_name"] == "sys.wifi_info" for item in found["loaded"])
    after_schemas = surface.visible_schemas()
    assert any(s["function"]["name"] == "sys__wifi_info" for s in after_schemas)


def test_agent_loop_multi_step_and_no_progress_circuit_breaker() -> None:
    class _ScriptedLLM:
        def __init__(self, turns: list[WireResponse]) -> None:
            self._turns = list(turns)
            self.calls = 0

        def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> WireResponse:
            resp = self._turns[min(self.calls, len(self._turns) - 1)]
            self.calls += 1
            return resp

    llm_ok = _ScriptedLLM([
        WireResponse(text="", tool_calls=[ToolCallItem("c1", "exec_command", {"cmd": "echo RESULTAT_42"})], total_tokens=100),
        WireResponse(text="Le résultat retourné par le terminal est RESULTAT_42.", total_tokens=80),
    ])
    loop_ok = AgentLoop(llm_ok, orchestrator=ToolOrchestrator(sandbox_mode="off", approval_policy="never"))
    out_ok = loop_ok.run_turn("Affiche RESULTAT_42")
    assert out_ok["ok"] is True
    assert "RESULTAT_42" in out_ok["reply"]
    assert out_ok["steps"] == 2
    assert out_ok["total_tokens"] == 180

    # Test anti-boucle : même appel identique répété -> arrêt propre au bout de 3 tours sans progrès
    stuck_call = WireResponse(text="", tool_calls=[ToolCallItem("loop1", "exec_command", {"cmd": "echo MEME_SORTIE"})], total_tokens=50)
    llm_stuck = _ScriptedLLM([stuck_call])
    loop_stuck = AgentLoop(llm_stuck, orchestrator=ToolOrchestrator(sandbox_mode="off", approval_policy="never"), max_steps=10)
    out_stuck = loop_stuck.run_turn("Boucle infinie")
    assert out_stuck["ok"] is False
    assert "progrès" in str(out_stuck["stop_reason"])
    assert out_stuck["steps"] == 5

    from nexora_intelligence.engine.unified_exec import detect_sandbox_denial, build_bwrap_command
    assert detect_sandbox_denial('DBus error "org.freedesktop.DBus.Error.InvalidArgs": cannot create transient scope', 46, True) is True
    assert detect_sandbox_denial("dconf-WARNING: failed to create dir /run/user/1000/dconf: Permission denied", 1, True) is True
    bcmd = build_bwrap_command(["bash", "-c", "ps aux"], workdir=Path("/tmp"))
    assert "--unshare-pid" not in bcmd

    # Test auto-compaction
    big_msgs = [{"role": "system", "content": "sys"}]
    for i in range(10):
        big_msgs.append({"role": "tool", "tool_call_id": f"t{i}", "content": "A" * 2000})
    compacted = compact_messages(big_msgs, token_budget=500)
    assert len(str(compacted[1]["content"])) < 500


def test_env_context_and_quoted_tilde_hint() -> None:
    from nexora_intelligence.engine.agent_loop import build_environment_context
    ctx = build_environment_context("off")
    assert "HOME :" in ctx and "CWD :" in ctx and "Environnement courant" in ctx

    orch = ToolOrchestrator(sandbox_mode="off", approval_policy="never")
    r = orch.run_exec_command({"cmd": 'ls -la "~/dossier_inexistant_nexora"'})
    assert r["ok"] is False
    assert "hint" in r and "guillemets" in r["hint"]


def test_token_budget_and_history_trim() -> None:
    from nexora_intelligence.engine.agent_loop import _truncate_tool_payload, DEFAULT_MAX_TOOL_CHARS
    from nexora_intelligence.engine.wire_compat import WireClient, WireProviderSpec

    huge = {"ok": True, "exit_code": 0, "status": "exited", "sandbox_denied": False, "truncated": False, "original_token_count": 9999, "output": "L" * 20_000}
    slim = _truncate_tool_payload(huge)
    assert len(slim) <= DEFAULT_MAX_TOOL_CHARS
    assert "sandbox_denied" not in slim and "original_token_count" not in slim

    wc = WireClient(WireProviderSpec("groq_strong", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "openai/gpt-oss-120b"))
    body = {"messages": [{"role": "system", "content": "sys"}, {"role": "assistant", "content": "X" * 3000}, {"role": "user", "content": "ok"}]}
    assert wc._shrink_messages_for_413(body) is True
    assert len(body["messages"][1]["content"]) < 300


def test_find_files_smart_extension_first_and_normalization() -> None:
    from nexora_intelligence.engine.smart_files import find_files_smart

    with tempfile.TemporaryDirectory(dir="/tmp") as td:
        root = Path(td)
        sub = root / "Telegram Desktop"
        sub.mkdir()
        ep17 = sub / "Re_Zero_kara_Hajimeru_Isekai_Seikatsu_Saison_2_–_17_VOSTFR.mp4"
        ep18 = sub / "Re_Zero_kara_Hajimeru_Isekai_Seikatsu_Saison_2_–_18_VOSTFR.mp4"
        ep170 = sub / "Re_Zero_Saison_2_170_VOSTFR.mp4"
        wa = root / "WhatsApp Video 2026-11-04.mp4"
        book = root / "Le monde seffondre  roman (Chinua Achebe).pdf"
        note = root / "re_zero_notes.txt"
        for f in (ep17, ep18, ep170, wa, book, note):
            f.write_bytes(b"test")

        r17 = find_files_smart("re zero 17", category="video", root=str(root))
        assert r17["ok"] is True
        paths17 = [m["path"] for m in r17["matches"]]
        assert str(ep17) in paths17
        assert str(ep18) not in paths17
        assert str(ep170) not in paths17  # 17 ne doit pas matcher 170
        assert str(note) not in paths17   # filtré par extension vidéo d'abord

        r_book = find_files_smart("monde s'effondre", category="book", root=str(root))
        assert r_book["ok"] is True
        assert [m["path"] for m in r_book["matches"]] == [str(book)]

        # Requête sans correspondance -> renvoie les vrais fichiers du type dans candidates
        r_miss = find_files_smart("introuvable xyz 99", category="video", root=str(root))
        assert r_miss["ok"] is True
        assert len(r_miss["matches"]) == 0
        assert len(r_miss["candidates"]) >= 3


def test_web_promotion_launch_verification_and_binary_guard() -> None:
    from nexora_intelligence.engine.smart_files import web_read_page

    class _FakeSpec:
        def __init__(self, desc: str, params: str) -> None:
            self.description = desc
            self.params = params
            self.handler = lambda p, d: {"ok": True, "launched": p}

    legacy = {
        "browser.research": _FakeSpec("Recherche + synthèse web", '{"query":"..."}'),
        "browser.smart_search": _FakeSpec("Recherche web/youtube", '{"query":"..."}'),
        "browser.web_search": _FakeSpec("Ancienne recherche", '{"query":"..."}'),
        "browser.open_url": _FakeSpec("Ouvrir URL", '{"url":"..."}'),
        "system.launch_app": _FakeSpec("Lancer app", '{"app":"...","args":[]}'),
    }
    surface = ToolSurface()
    register_legacy_registry(surface, legacy)
    names = {s["function"]["name"] for s in surface.visible_schemas()}
    assert "browser__research" in names
    assert "browser__smart_search" in names
    assert "browser__open_url" in names
    assert "browser__web_search" not in names  # smart_search prioritaire

    # system.launch_app refuse les chemins inventés inexistants
    surface.search_deferred("launch_app", max_results=2)
    launcher = surface.get("system.launch_app")
    assert launcher is not None
    bad_launch = launcher.handler({"app": "vlc", "args": ["/tmp/nexora_fichier_inexistant_12345.mp4"]}, False)
    assert bad_launch["ok"] is False and "introuvable" in bad_launch["error"].lower()

    # apply_patch refuse la création de binaires (.mp4 / .pdf)
    bad_mp4 = apply_patch_text("*** Begin Patch\n*** Add File: /tmp/fake_video.mp4\n+hello\n*** End Patch\n")
    assert bad_mp4["ok"] is False and "binaire" in bad_mp4["error"].lower()
    bad_pdf = apply_patch_text("*** Begin Patch\n*** Add File: /tmp/fake_doc.pdf\n+hello\n*** End Patch\n")
    assert bad_pdf["ok"] is False

    # web_read_page bloque localhost (SSRF)
    ssrf = web_read_page("http://127.0.0.1:8080/secret")
    assert ssrf["ok"] is False


def test_env_hints_and_repeated_command_hint() -> None:
    from nexora_intelligence.engine.agent_loop import build_environment_context
    ctx = build_environment_context("auto")
    assert "HOME :" in ctx and "CWD :" in ctx and "Environnement courant" in ctx

    class _RepeatLLM:
        def __init__(self) -> None:
            self.seen_hints: list[str] = []
            self.calls = 0

        def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> WireResponse:
            for m in messages:
                if m.get("role") == "tool" and "hint" in str(m.get("content") or ""):
                    self.seen_hints.append(str(m["content"]))
            self.calls += 1
            if self.calls <= 2:
                return WireResponse(text="", tool_calls=[ToolCallItem(f"r{self.calls}", "exec_command", {"cmd": "echo PAREIL"})])
            return WireResponse(text="OK fini.")

    llm = _RepeatLLM()
    loop = AgentLoop(llm, orchestrator=ToolOrchestrator(sandbox_mode="off", approval_policy="never"))
    out = loop.run_turn("test repetition")
    assert out["ok"] is True
    assert len(llm.seen_hints) >= 1 and "approche" in llm.seen_hints[0].lower()


def test_find_files_smart_skips_hidden_venv_and_prioritizes_xdg() -> None:
    from nexora_intelligence.engine.smart_files import find_files_smart

    with tempfile.TemporaryDirectory(dir="/tmp") as td:
        home = Path(td)
        # Bruit massif dans .local et dans un venv (avec pyvenv.cfg)
        junk = home / ".local" / "share" / "junk"
        junk.mkdir(parents=True)
        for i in range(50):
            (junk / f"fake_{i}.mp4").write_bytes(b"x")
        venv_dir = home / "my_custom_env"
        venv_dir.mkdir()
        (venv_dir / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
        (venv_dir / "venv_video.mp4").write_bytes(b"x")

        # Dossier projet avec un fichier TypeScript (.ts) qui ne doit PAS être classé vidéo
        proj = home / "proj"
        proj.mkdir()
        (proj / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")

        # Vraie vidéo dans Téléchargements
        dl = home / "Téléchargements"
        dl.mkdir()
        wa = dl / "WhatsApp Video 2026-11-04 at 20.05.26.mp4"
        wa.write_bytes(b"real")

        # Même avec un petit max_scan, Téléchargements est visité en premier et les .local/venv/ts sont exclus
        res = find_files_smart("", category="video", root=str(home), max_scan=20)
        paths = [m["path"] for m in res["matches"]]
        assert paths == [str(wa)]

        res_wa = find_files_smart("whatsApp", category="video", root=str(home))
        assert [m["path"] for m in res_wa["matches"]] == [str(wa)]


def test_natural_dialogue_persona_and_temperature() -> None:
    from nexora_intelligence.engine.agent_loop import (
        DEFAULT_DIALOGUE_TEMPERATURE,
        DEFAULT_HISTORY_TURNS,
        SYSTEM_PROMPT_V4,
    )

    assert "égal à égal" in SYSTEM_PROMPT_V4
    assert "tableau Markdown" in SYSTEM_PROMPT_V4
    assert "Comment puis-je t'aider" in SYSTEM_PROMPT_V4  # listé explicitement parmi les tics bannis
    assert DEFAULT_HISTORY_TURNS >= 10
    assert 0.2 <= DEFAULT_DIALOGUE_TEMPERATURE <= 0.5

    seen_temp: list[float | None] = []

    class _TempLLM:
        def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> WireResponse:
            seen_temp.append(kwargs.get("temperature"))
            return WireResponse(text="Franchement, je trouve que Gollum rend la fin bien meilleure.")

    loop = AgentLoop(_TempLLM(), orchestrator=ToolOrchestrator(sandbox_mode="off", approval_policy="never"))
    out = loop.run_turn("T'en penses quoi de la fin du Seigneur des Anneaux ?")
    assert out["ok"] is True and seen_temp == [DEFAULT_DIALOGUE_TEMPERATURE]


def main() -> int:
    tests = [
        test_wire_compat_deepseek_and_groq_sanitization,
        test_head_tail_buffer_preserves_head_and_tail,
        test_unified_exec_sync_async_and_clean_env,
        test_apply_patch_atomic_and_traversal_blocked,
        test_orchestrator_permissions_prefix_and_sandbox_escalation,
        test_tool_surface_lazy_search_and_schema_reduction,
        test_agent_loop_multi_step_and_no_progress_circuit_breaker,
        test_env_context_and_quoted_tilde_hint,
        test_token_budget_and_history_trim,
        test_find_files_smart_extension_first_and_normalization,
        test_web_promotion_launch_verification_and_binary_guard,
        test_env_hints_and_repeated_command_hint,
        test_find_files_smart_skips_hidden_venv_and_prioritizes_xdg,
        test_natural_dialogue_persona_and_temperature,
    ]
    for fn in tests:
        fn()
        print(f"[OK] {fn.__name__}")
    print(f"=== NEXORA V4.5 : {len(tests)}/{len(tests)} tests passés ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
