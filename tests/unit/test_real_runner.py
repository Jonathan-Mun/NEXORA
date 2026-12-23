"""Tests du runner réel NEXORA (protocole exact de pilote.bus.client.EngineClient)."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "python" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pilote.agents.contracts import AgentResponse
from pilote.agents.real_runner import RealEcosystemRunner, interpret_engine_response


class _FakeEngineClient:
    def __init__(self, handler):
        self.handler = handler
        self.submitted = []
        self.confirmed = []
        self.stopped = 0

    def submit(self, action, params=None, task_id=None):
        self.submitted.append((action, params or {}, task_id))
        return self.handler(action, params or {})

    def confirm(self, confirmation_id, yes):
        self.confirmed.append((confirmation_id, yes))
        if yes:
            return {"decision": "allow", "exit_code": 0, "stdout": "confirmé ok", "dry_run": False}
        return {"decision": "block", "reason": "refusé"}

    def emergency_stop(self):
        self.stopped += 1
        return {"status": "stopped"}


def _cls(kind, dispatch, chat_text=None):
    return AgentResponse("R", "t0", "classifier", "success", {"kind": kind, "dispatch": dispatch, "chat_text": chat_text}, verified_by_system=True)


def test_interpret_engine_response_variants():
    assert interpret_engine_response({"decision": "allow", "exit_code": 0, "stdout": "2026-12-22"})["status"] == "success"
    assert interpret_engine_response({"decision": "confirm", "confirmation_id": "C1"})["confirmation_id"] == "C1"
    assert interpret_engine_response({"decision": "block", "reason": "interdit"})["status"] == "blocked"
    assert interpret_engine_response({"decision": "allow", "exit_code": 1, "stderr": "dpkg error"})["status"] == "failed"


def test_real_allow_executes_date_without_simulation():
    eng = _FakeEngineClient(lambda a, p: {"decision": "allow", "exit_code": 0, "stdout": "2026-12-22 10:15:00", "dry_run": False})
    runner = RealEcosystemRunner(eng)
    with patch("pilote.agents.real_runner.run_agent", return_value=_cls("order", [{"id": "t1", "agent": "execution", "action": "date", "params": {}}])):
        out = runner.handle("quelle heure est-il ?")
    assert out["status"] == "success"
    assert eng.submitted[0][0] == "date"
    assert "2026-12-22 10:15:00" in out["reply"]
    assert out["tasks"][0]["objective_reached"] is True


def test_real_confirm_and_cancel_go_through_engine_confirm():
    eng = _FakeEngineClient(lambda a, p: {"decision": "confirm", "confirmation_id": "CONF-42", "reason": "sudo"})
    runner = RealEcosystemRunner(eng)
    with patch("pilote.agents.real_runner.run_agent", return_value=_cls("order", [{"id": "t1", "agent": "execution", "action": "run_command", "params": {"command": "sudo apt install vlc"}}])):
        r1 = runner.handle("sudo apt install vlc")
        assert r1["status"] == "awaiting_confirmation"
        r2 = runner.handle("oui")
    assert eng.confirmed == [("CONF-42", True)]
    assert r2["status"] == "success"

    eng2 = _FakeEngineClient(lambda a, p: {"decision": "confirm", "confirmation_id": "CONF-99", "reason": "sudo"})
    runner2 = RealEcosystemRunner(eng2)
    with patch("pilote.agents.real_runner.run_agent", return_value=_cls("order", [{"id": "t1", "agent": "execution", "action": "run_command", "params": {"command": "sudo apt remove gimp"}}])):
        assert runner2.handle("supprime gimp")["status"] == "awaiting_confirmation"
        r_no = runner2.handle("non")
    assert eng2.confirmed == [("CONF-99", False)]
    assert r_no["tasks"][0]["status"] == "cancelled"


def test_real_block_from_rust_guard_stops_action():
    eng = _FakeEngineClient(lambda a, p: {"decision": "block", "reason": "commande dangereuse"})
    runner = RealEcosystemRunner(eng)
    with patch("pilote.agents.real_runner.run_agent", return_value=_cls("order", [{"id": "t1", "agent": "execution", "action": "run_command", "params": {"command": "sudo rm -rf /"}}])):
        out = runner.handle("sudo rm -rf /")
    assert out["status"] == "blocked"
    assert not eng.confirmed
    assert "bloquée" in out["reply"]


def test_real_failure_handoffs_to_repair():
    eng = _FakeEngineClient(lambda a, p: {"decision": "allow", "exit_code": 100, "stderr": "dpkg was interrupted"})
    runner = RealEcosystemRunner(eng)
    def fake_run(agent, text, context=None, gateway=None, offline=False, engine=None):
        if agent == "classifier":
            return _cls("order", [{"id": "t1", "agent": "execution", "action": "run_command", "params": {"command": "apt install vlc"}}])
        if agent == "repair":
            return AgentResponse("R", "rep", "repair", "success", {"diagnosis": "dpkg interrompu", "steps": ["sudo dpkg --configure -a"]}, verified_by_system=True)
        raise AssertionError(agent)
    with patch("pilote.agents.real_runner.run_agent", side_effect=fake_run):
        out = runner.handle("installe vlc")
    assert out["status"] == "failed"
    assert any(e["event"] == "handoff_repair" and e["to"] == "repair" for e in out["events"])
    assert any(t["agent"] == "repair" for t in out["tasks"])


def test_real_emergency_stop_calls_engine():
    eng = _FakeEngineClient(lambda a, p: {"decision": "confirm", "confirmation_id": "C1"})
    runner = RealEcosystemRunner(eng)
    r = runner.handle("STOP ARRETE TOUT")
    assert r["status"] == "emergency_stop"
    assert eng.stopped == 1


def test_real_concise_reply_no_duplicate_bilan_and_blocked_status():
    eng = _FakeEngineClient(lambda a, p: {"decision": "block", "reason": "cible critique interdite"})
    class _FakeGw:
        calls = []
        def complete(self, req):
            class _R:
                text = "Cette action dangereuse a été bloquée par sécurité."
            return _R()
    runner = RealEcosystemRunner(eng, gateways={"language": _FakeGw()})
    def fake_run(agent, text, context=None, gateway=None, offline=False, engine=None):
        if agent == "classifier":
            return _cls("order", [{"id": "t1", "agent": "execution", "action": "run_command", "params": {"command": "sudo rm -rf /"}}])
        if agent == "language":
            return AgentResponse("R", "t_lang", "language", "success", {"text": "Cette action dangereuse a été bloquée par sécurité."}, verified_by_system=True)
        raise AssertionError(agent)
    with patch("pilote.agents.real_runner.run_agent", side_effect=fake_run):
        out = runner.handle("lance sudo rm -rf /")
    assert out["status"] == "blocked"
    assert "Bilan réel" not in out["reply"]
    assert "run_command" not in out["reply"]


def test_real_clean_apt_output_and_error_noise():
    from pilote.agents.real_runner import _describe_real_task
    ok_task = {
        "agent": "execution",
        "status": "success",
        "claimed_by_agent": {
            "action": "run_command",
            "params": {"command": "sudo apt install -y screenfetch"},
            "stdout": "(Lecture de la base de données... 85%\nParamétrage de screenfetch",
            "dry_run": False,
        },
    }
    desc_ok = _describe_real_task(ok_task)
    assert "screenfetch" in desc_ok and "install" in desc_ok
    assert "Lecture de la base" not in desc_ok
    assert "run_command" not in desc_ok

    err_task = {
        "agent": "execution",
        "status": "failed",
        "error": "WARNING: apt does not have a stable CLI interface. Use with caution in scripts.\n\nErreur : Impossible de trouver le paquet neofetch",
        "claimed_by_agent": {"action": "run_command", "params": {"command": "sudo apt install neofetch"}},
    }
    desc_err = _describe_real_task(err_task)
    assert "Impossible de trouver le paquet neofetch" in desc_err
    assert "WARNING:" not in desc_err


def test_real_browser_open_url_then_switch_account_inherits_site_and_confirms():
    eng = _FakeEngineClient(lambda a, p: {"decision": "allow", "exit_code": 0, "stdout": "", "dry_run": False})
    runner = RealEcosystemRunner(eng)
    plan = [
        {"id": "t1", "agent": "browser", "action": "open_url", "params": {"url": "https://www.chess.com", "browser": "brave"}},
        {"id": "t2", "agent": "browser", "action": "browser_task", "params": {"goal": "déconnecte moi et reconnecte un autre compte"}},
    ]
    with patch("pilote.agents.real_runner.run_agent", return_value=_cls("order", plan)):
        r1 = runner.handle("lance brave et ouvre chess puis deconnecte moi et reconnecte un autre compte")
    assert r1["status"] == "awaiting_confirmation"
    assert "chess.com/logout" in r1["reply"]
    assert "brave" in r1["reply"]
    assert not eng.confirmed  # confirmation humaine browser, jamais eng.confirm(None)

    r2 = runner.handle("oui")
    assert r2["status"] == "success"
    submitted_urls = [p.get("url") for a, p, _ in eng.submitted if a == "open_url"]
    assert "https://www.chess.com" in submitted_urls
    assert "https://www.chess.com/logout" in submitted_urls
    assert "https://www.chess.com/login_and_go" in submitted_urls
    assert "manuellement" in r2["reply"]


def test_real_browser_task_cancel_does_not_open_account_page():
    eng = _FakeEngineClient(lambda a, p: {"decision": "allow", "exit_code": 0, "stdout": "", "dry_run": False})
    runner = RealEcosystemRunner(eng)
    plan = [
        {"id": "t1", "agent": "browser", "action": "browser_task", "params": {"goal": "déconnecter le compte Google", "site": "https://www.chess.com", "browser": "brave"}},
    ]
    with patch("pilote.agents.real_runner.run_agent", return_value=_cls("order", plan)):
        r1 = runner.handle("déconnecte-moi")
        assert r1["status"] == "awaiting_confirmation"
        r2 = runner.handle("non")
    assert r2["tasks"][0]["status"] == "cancelled"
    assert not eng.submitted
    assert not eng.confirmed


def test_browser_driver_cdp_reuses_matching_tab():
    from pilote.agents import browser_driver

    class _FakePage:
        def __init__(self, url):
            self.url = url
            self.visited = []
            self.brought = False

        def goto(self, url, wait_until=None, timeout=None):
            self.visited.append(url)
            self.url = "https://www.chess.com/login_and_go" if url.endswith("/logout") else url

        def wait_for_timeout(self, ms):
            pass

        def bring_to_front(self):
            self.brought = True

    class _FakeCtx:
        def __init__(self, pages):
            self.pages = pages

    class _FakeBrowser:
        def __init__(self, pages):
            self.contexts = [_FakeCtx(pages)]

    class _FakePW:
        def __init__(self, browser):
            self.chromium = self
            self._browser = browser

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def connect_over_cdp(self, url):
            return self._browser

    other_tab = _FakePage("https://example.org")
    chess_tab = _FakePage("https://www.chess.com/home")
    fake_browser = _FakeBrowser([other_tab, chess_tab])

    import types
    fake_sync_mod = types.SimpleNamespace(sync_playwright=lambda: _FakePW(fake_browser))
    fake_pw_pkg = types.ModuleType("playwright")
    with patch("pilote.agents.browser_driver.is_playwright_available", return_value=True),          patch("pilote.agents.browser_driver.is_cdp_reachable", return_value=True),          patch.dict(sys.modules, {"playwright": fake_pw_pkg, "playwright.sync_api": fake_sync_mod}):
        res = browser_driver.execute_browser_task(
            {
                "action": "browser_task",
                "site": "https://www.chess.com",
                "action_urls": ["https://www.chess.com/logout", "https://www.chess.com/login_and_go"],
                "requires_confirmation": True,
            },
            open_url_cb=lambda u, b: (_ for _ in ()).throw(AssertionError("ne doit pas ouvrir un nouvel onglet")),
        )
    assert res["mode"] == "playwright_cdp"
    assert res["cdp_used"] is True
    assert chess_tab.visited == ["https://www.chess.com/logout"]  # s'arrête déjà sur login_and_go
    assert chess_tab.brought is True
    assert other_tab.visited == []
    assert "manuellement" in res["note"]
