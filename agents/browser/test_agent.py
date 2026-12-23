"""Tests indépendants du module agents/browser/ (v2 : URL stricte, plans, confirmation, needs_info)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.contracts import AgentRequest
from agent import BrowserModule


def test_module_metadata():
    mod = BrowserModule()
    assert mod.name == "browser"
    assert mod.model_role == "browser"


def test_open_url_valid_and_safe_argv():
    mod = BrowserModule()
    res = mod.run(AgentRequest("B1", "T1", "ouvre youtube.com sur brave"))
    assert res.status == "success"
    assert res.claimed_by_agent["action"] == "open_url"
    assert res.claimed_by_agent["argv"] == ["brave-browser", "https://youtube.com"]
    assert res.claimed_by_agent["password_handling"] == "user_only"


def test_open_url_blocks_javascript_and_missing_url_asks_info():
    mod = BrowserModule()
    bad = mod.run(AgentRequest("B2", "T2", json.dumps({"action": "open_url", "params": {"url": "javascript:alert(1)"}})))
    assert bad.status == "blocked"

    miss = mod.run(AgentRequest("B3", "T3", "ouvre le navigateur"))
    assert miss.status == "needs_info"
    assert "url" in miss.needs_info["missing_fields"]


def test_browser_task_email_needs_info_then_plans_with_confirmation():
    mod = BrowserModule()
    inc = mod.run(AgentRequest("B4", "T4", "envoi un mail à ma maman, son mail ce monique@gmail...."))
    assert inc.status == "needs_info"
    assert "recipient_email" in inc.needs_info["missing_fields"]

    no_addr = mod.run(AgentRequest("B5", "T5", "envoie un e-mail à mon professeur"))
    assert no_addr.status == "needs_info"

    ok = mod.run(AgentRequest("B6", "T6", "envoie un mail à monique@gmail.com"))
    assert ok.status == "success"
    assert ok.claimed_by_agent["requires_confirmation"] is True
    assert ok.claimed_by_agent["steps"][-1]["op"] == "await_confirmation"


def test_browser_task_google_account_forces_confirmation():
    mod = BrowserModule()
    res = mod.run(AgentRequest("B7", "T7", json.dumps({"action": "browser_task", "params": {"goal": "Déconnecter le compte Google", "site": "https://www.chess.com"}})))
    assert res.status == "success"
    assert res.claimed_by_agent["requires_confirmation"] is True
    assert res.claimed_by_agent["password_handling"] == "user_only"


def test_browser_task_blocks_unsafe_browser():
    mod = BrowserModule()
    res = mod.run(AgentRequest("B8", "T8", json.dumps({"action": "open_url", "params": {"url": "https://example.com", "browser": "rm -rf"}})))
    assert res.status == "blocked"


def test_browser_switch_account_routes_and_context_inheritance():
    mod = BrowserModule()
    res = mod.run(
        AgentRequest(
            "B9",
            "T9",
            "déconnecte moi et reconnecte un autre compte",
            context={"last_site": "https://www.chess.com", "last_browser": "brave"},
        )
    )
    assert res.status == "success"
    p = res.claimed_by_agent
    assert p["site"] == "https://www.chess.com"
    assert p["browser"] == "brave"
    assert p["requires_confirmation"] is True
    assert p["password_handling"] == "user_only"
    assert p["action_urls"] == [
        "https://www.chess.com/logout",
        "https://www.chess.com/login_and_go",
    ]


def test_browser_known_site_shortcut_and_gmail_compose():
    mod = BrowserModule()
    chess = mod.run(AgentRequest("B10", "T10", "ouvre chess sur brave"))
    assert chess.status == "success"
    assert chess.claimed_by_agent["url"] == "https://www.chess.com"
    assert chess.claimed_by_agent["browser"] == "brave"

    mail = mod.run(AgentRequest("B11", "T11", "envoie un mail à monique@gmail.com"))
    assert mail.status == "success"
    assert "view=cm" in mail.claimed_by_agent["action_urls"][0]
    assert "monique%40gmail.com" in mail.claimed_by_agent["action_urls"][0]
