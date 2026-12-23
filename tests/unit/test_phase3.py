"""Tests unitaires Phase 3 — Contrats, Permissions, Execution Manager, Browser Engine & Moteurs."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "python" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pilote.integrations import (
    BrowserEngine,
    ExecutionManager,
    GitHubEngine,
    IntegrationRegistry,
    SpotifyEngine,
    WhatsAppEngine,
    YouTubeEngine,
)
from pilote.integrations.contracts import (
    Capability,
    IntegrationResult,
    IntegrationTask,
    evaluate_permission,
    sanitize_for_llm,
)
from pilote.integrations.planner import Phase3Planner


class _DummyPage:
    def __init__(self, url="https://www.chess.com/home", title="Chess.com", dom=None):
        self.url = url
        self._title = title
        self._dom = dom or {
            "visible_text": "Welcome player123 Log Out",
            "buttons": ["Log Out", "Play"],
            "links": [{"text": "Play", "href": "https://www.chess.com/play"}],
            "inputs": [{"tag": "input", "type": "text", "name": "search"}],
            "has_password_field": False,
            "has_captcha": False,
        }
        self.visited = []
        self.closed = False
        self.filled = {}
        self.clicked = []

    def title(self):
        return self._title

    def goto(self, url, wait_until=None, timeout=None):
        self.visited.append(url)
        self.url = "https://www.chess.com/login_and_go" if url.endswith("/logout") else url

    def go_back(self, wait_until=None, timeout=None):
        self.url = "https://www.chess.com/prev"

    def go_forward(self, wait_until=None, timeout=None):
        self.url = "https://www.chess.com/next"

    def reload(self, wait_until=None, timeout=None):
        pass

    def wait_for_timeout(self, ms):
        pass

    def bring_to_front(self):
        pass

    def close(self):
        self.closed = True

    def evaluate(self, script):
        return dict(self._dom)

    def locator(self, sel):
        page = self
        class _L:
            first = None
            def click(self, timeout=None):
                page.clicked.append(sel)
        obj = _L()
        obj.first = obj
        return obj

    def get_by_role(self, role, name=None):
        return self.locator(f"{role}:{name}")

    def get_by_label(self, label):
        page = self
        class _F:
            first = None
            def fill(self, val, timeout=None):
                page.filled[label] = val
        obj = _F()
        obj.first = obj
        return obj

    def expect_download(self, timeout=None):
        class _DL:
            suggested_filename = "report.pdf"
            def save_as(self, dest):
                Path(dest).write_bytes(b"%PDF-1.4 fake-size")
        class _CM:
            value = _DL()
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                pass
        return _CM()


class _DummyCtx:
    def __init__(self, pages):
        self.pages = list(pages)
    def new_page(self):
        pg = _DummyPage("about:blank", "New Tab")
        self.pages.append(pg)
        return pg
    def close(self):
        pass


class _DummyBrowser:
    def __init__(self, pages):
        self.contexts = [_DummyCtx(pages)]


class _DummyPW:
    def __init__(self, browser):
        self.chromium = self
        self._browser = browser
    def connect_over_cdp(self, url):
        return self._browser
    def stop(self):
        pass


def test_contracts_sanitize_and_permissions():
    cleaned = sanitize_for_llm({"user": "alice", "password": "secret", "nested": {"cookies": "abc", "ok": 1}})
    assert cleaned["password"] == "[masqué]"
    assert cleaned["nested"]["cookies"] == "[masqué]"
    assert cleaned["nested"]["ok"] == 1

    cap_high = Capability("whatsapp.send_message", "whatsapp", "send_message", "send", risk_level="high", requires_confirmation=True)
    assert evaluate_permission(cap_high, IntegrationTask("whatsapp", "send_message"))["decision"] == "confirm"
    assert evaluate_permission(cap_high, IntegrationTask("whatsapp", "send_message", confirmed=True))["decision"] == "allow"

    cap_crit = Capability("sys.wipe", "sys", "wipe", "wipe", risk_level="critical")
    assert evaluate_permission(cap_crit, IntegrationTask("sys", "wipe", confirmed=True))["decision"] == "block"


def test_execution_manager_validates_depends_and_no_blind_retry():
    calls = {"click": 0, "inspect": 0}
    class _FakeEng:
        engine_id = "fake"
        version = "1.0"
        def initialize(self): pass
        def shutdown(self): pass
        def get_status(self): return {"available": True}
        def get_capabilities(self):
            return [
                Capability("fake.inspect", "fake", "inspect", "read", risk_level="low", idempotent=True),
                Capability("fake.click", "fake", "click", "click", risk_level="low", idempotent=False),
                Capability("fake.confirm", "fake", "confirm", "confirm", risk_level="high", requires_confirmation=True),
            ]
        def execute(self, task):
            if task.task == "inspect":
                calls["inspect"] += 1
                if calls["inspect"] == 1:
                    return IntegrationResult.fail("fake", "temp", "retry me", recoverable=True)
                return IntegrationResult("success", "fake", data={"ok": True})
            if task.task == "click":
                calls["click"] += 1
                return IntegrationResult.fail("fake", "temp", "no blind retry", recoverable=True)
            return IntegrationResult("success", "fake", data={"done": True})

    reg = IntegrationRegistry()
    reg.register(_FakeEng())
    mgr = ExecutionManager(reg, max_retries=1)

    assert mgr.execute_task(IntegrationTask("fake", "inspect")).status == "success"
    assert calls["inspect"] == 2  # idempotent -> 1 retry OK

    assert mgr.execute_task(IntegrationTask("fake", "click")).status == "error"
    assert calls["click"] == 1  # non-idempotent -> JAMAIS de retry aveugle

    plan = mgr.execute_plan([
        IntegrationTask("fake", "confirm", task_id="a"),
        IntegrationTask("fake", "inspect", task_id="b", depends_on=["a"]),
    ])
    assert plan["status"] == "pending"
    assert plan["pending_task"]["task_id"] == "a"
    assert len(plan["remaining_tasks"]) == 1


def test_browser_engine_dom_session_tabs_forms_download_and_switch():
    with tempfile.TemporaryDirectory() as tmp:
        pg_chess = _DummyPage("https://www.chess.com/home", "Chess.com")
        pg_other = _DummyPage("https://example.org", "Example")
        fake_b = _DummyBrowser([pg_other, pg_chess])
        eng = BrowserEngine(
            playwright_factory=lambda: _DummyPW(fake_b),
            cdp_probe=lambda url: True,
            pw_available_probe=lambda: True,
            download_dir=tmp,
        )

        # DOM + Session
        dom = eng.execute(IntegrationTask("browser", "inspect_page", {"url": "https://www.chess.com"}))
        assert dom.status == "success"
        assert dom.data["title"] == "Chess.com"
        assert dom.verification["result"] == "dom_inspected"

        sess = eng.execute(IntegrationTask("browser", "inspect_session", {"site": "chess"}))
        assert sess.status == "success"
        assert sess.data["session"]["authenticated"] is True

        # Tabs
        tabs = eng.execute(IntegrationTask("browser", "list_tabs"))
        assert len(tabs.data["tabs"]) == 2
        assert eng.execute(IntegrationTask("browser", "switch_tab", {"index": 0})).status == "success"

        # Fill form blocks password
        bad_fill = eng.execute(IntegrationTask("browser", "fill_form", {"fields": {"password": "123"}}))
        assert bad_fill.status == "blocked"
        ok_fill = eng.execute(IntegrationTask("browser", "fill_form", {"fields": {"Nom": "Jonathan"}, "confirmed": True}))
        assert ok_fill.status == "success"
        assert pg_chess.filled["Nom"] == "Jonathan"

        # Download verifies file exists & non-empty
        dl = eng.execute(IntegrationTask("browser", "download", {"url": "https://example.org/report.pdf"}))
        assert dl.status == "success"
        assert dl.data["size_bytes"] > 0
        assert Path(dl.data["path"]).exists()

        # Switch account reuses chess tab & stops on login_and_go
        sw = eng.execute(IntegrationTask("browser", "switch_account", {"site": "chess", "browser": "brave"}))
        assert sw.status == "success"
        assert sw.data["mode"] == "cdp"
        assert sw.data["manual_step_required"] is True
        assert pg_chess.visited[-1] == "https://www.chess.com/logout"

        # Reject invalid URL
        assert eng.execute(IntegrationTask("browser", "open_url", {"url": "javascript:alert(1)"})).status == "blocked"


def test_youtube_spotify_whatsapp_github_engines():
    # YouTube sans clé API -> pending honnête + URL de recherche
    yt = YouTubeEngine()
    res_yt = yt.execute(IntegrationTask("youtube", "search_videos", {"query": "Machine Learning"}))
    assert res_yt.status == "pending"
    assert "youtube.com/results" in res_yt.data["search_url"]

    # Spotify via playerctl simulé
    def _fake_run(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 0, stdout="Hans Zimmer - Interstellar (OST)\n", stderr="")
    sp = SpotifyEngine(run_cmd=_fake_run, playerctl_path="/usr/bin/playerctl")
    res_sp = sp.execute(IntegrationTask("spotify", "current_track"))
    assert res_sp.status == "success"
    assert "Interstellar" in res_sp.data["track"]
    sp_missing = SpotifyEngine(playerctl_path="")
    assert sp_missing.execute(IntegrationTask("spotify", "pause")).status == "error"

    # WhatsApp : jamais marqué envoyé
    wa = WhatsAppEngine()
    res_wa = wa.execute(IntegrationTask("whatsapp", "prepare_message", {"message": "Salut !", "phone": "+33600000000"}))
    assert res_wa.status == "success"
    assert res_wa.data["delivery_state"] == "message_prepared"
    assert "wa.me/33600000000" in res_wa.data["wa_url"]

    # GitHub REST API via http_get injecté
    def _fake_get(url, headers=None):
        if "search/repositories" in url:
            return {"items": [{"full_name": "Jonathan-Mun/NEXORA", "description": "Assistant", "stargazers_count": 5, "html_url": "https://github.com/Jonathan-Mun/NEXORA"}]}
        return []
    gh = GitHubEngine(http_get=_fake_get)
    res_gh = gh.execute(IntegrationTask("github", "search_repositories", {"query": "NEXORA"}))
    assert res_gh.status == "success"
    assert res_gh.data["repositories"][0]["full_name"] == "Jonathan-Mun/NEXORA"


def test_phase3_planner_routes_by_capability_registry():
    reg = IntegrationRegistry()
    for eng in (BrowserEngine(), YouTubeEngine(), SpotifyEngine(playerctl_path="/usr/bin/playerctl"), WhatsAppEngine(), GitHubEngine()):
        reg.register(eng)
    planner = Phase3Planner(reg)

    yt_tasks = planner.plan("Cherche un cours de Machine Learning sur YouTube")
    assert yt_tasks and yt_tasks[0].capability_id() == "youtube.search_videos"

    gh_tasks = planner.plan("Cherche le dépôt NEXORA sur GitHub")
    assert gh_tasks and gh_tasks[0].capability_id() == "github.search_repositories"

    wa_tasks = planner.plan('Prépare un message WhatsApp « Bonjour »')
    assert wa_tasks and wa_tasks[0].capability_id() == "whatsapp.prepare_message"

    sp_tasks = planner.plan("Quel morceau est en cours sur Spotify ?")
    assert sp_tasks and sp_tasks[0].capability_id() == "spotify.current_track"

    br_tasks = planner.plan("Vérifie quel compte est connecté sur Chess.com")
    assert br_tasks and br_tasks[0].capability_id() == "browser.inspect_session"
    assert br_tasks[0].params["site"] == "https://www.chess.com"

    sw_tasks = planner.plan("Ouvre Brave, va sur Chess.com, déconnecte-moi et reconnecte un autre compte")
    assert [t.capability_id() for t in sw_tasks] == ["browser.open_url", "browser.switch_account"]
    assert sw_tasks[1].depends_on == ["p3_br_open"]
