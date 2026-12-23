"""Package pilote.integrations — Moteurs de contrôle et Planner Phase 3."""
from __future__ import annotations

from typing import Any, Callable

from pilote.integrations.browser_engine import BrowserEngine
from pilote.integrations.engines import GitHubEngine, SpotifyEngine, WhatsAppEngine, YouTubeEngine
from pilote.integrations.manager import ExecutionManager
from pilote.integrations.registry import IntegrationRegistry
from pilote.integrations.deep_research import DeepResearchEngine
from pilote.integrations.download_engine import DownloadEngine
from pilote.integrations.web_research import WebResearchEngine


def build_default_registry(
    *,
    open_url_cb: Callable[[str, str | None], dict[str, Any]] | None = None,
    cdp_url: str | None = None,
) -> IntegrationRegistry:
    """Enregistre les 6 moteurs Phase 3 indépendants dans un registre commun."""
    reg = IntegrationRegistry()
    reg.register(BrowserEngine(open_url_cb=open_url_cb, cdp_url=cdp_url))
    reg.register(YouTubeEngine())
    reg.register(SpotifyEngine())
    reg.register(WhatsAppEngine())
    reg.register(GitHubEngine())
    reg.register(WebResearchEngine())
    reg.register(DownloadEngine())
    reg.register(DeepResearchEngine())
    return reg


__all__ = [
    "BrowserEngine",
    "ExecutionManager",
    "GitHubEngine",
    "IntegrationRegistry",
    "SpotifyEngine",
    "WebResearchEngine",
    "WhatsAppEngine",
    "YouTubeEngine",
    "build_default_registry",
]
