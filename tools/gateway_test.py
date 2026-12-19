"""Teste la passerelle en direct : fournisseur utilisé, latence, réponse."""
import sys

from pilote.gateway.base import GatewayError, LLMRequest
from pilote.gateway.factory import build_gateway

gw = build_gateway()
print("fournisseurs actifs :", ", ".join(p.name for p in gw.providers))
prompt = " ".join(sys.argv[1:]) or "Réponds uniquement par le mot : ok"
for i in range(3):
    try:
        r = gw.complete(LLMRequest(messages=[{"role": "user", "content": prompt}], max_tokens=40))
        print(f"{i+1}. {r.provider}/{r.model} {r.latency_ms} ms -> {r.text.strip()[:80]!r}")
    except GatewayError as e:
        print(f"{i+1}. ÉCHEC: {e}")
