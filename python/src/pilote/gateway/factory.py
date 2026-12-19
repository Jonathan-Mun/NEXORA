"""Construit la passerelle depuis config/models.toml et .env."""
import sys

from pilote.config import api_key, load_models
from pilote.gateway.fallback import Gateway
from pilote.gateway.providers.fake import FakeProvider
from pilote.gateway.providers.openai_compatible import OpenAICompatibleProvider


def build_gateway(models: dict | None = None) -> Gateway:
    cfg = models or load_models()
    timeout = cfg.get("gateway", {}).get("timeout_seconds", 15)
    providers = []
    for name in cfg.get("gateway", {}).get("order", []):
        p = cfg.get("providers", {}).get(name)
        if not p or not p.get("enabled"):
            continue
        if p["kind"] == "fake":
            providers.append(FakeProvider(name))
        elif p["kind"] == "openai_compatible":
            key = api_key(p["api_key_env"])
            if not key or not p.get("model"):
                print(f"[gateway] {name} ignoré : clé ou modèle manquant", file=sys.stderr)
                continue
            providers.append(OpenAICompatibleProvider(name, p["base_url"], key, p["model"], timeout,
                                                      extra=p.get("extra")))
        else:
            print(f"[gateway] {name} ignoré : type inconnu {p['kind']!r}", file=sys.stderr)
    if not providers:
        raise RuntimeError("aucun fournisseur utilisable (voir config/models.toml et .env)")
    return Gateway(providers)
