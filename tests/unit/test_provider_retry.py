import httpx
import pytest

from pilote.gateway.base import GatewayError, LLMRequest
from pilote.gateway.providers.openai_compatible import OpenAICompatibleProvider

REQ = LLMRequest(messages=[{"role": "user", "content": "salut"}])


def make(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenAICompatibleProvider("p", "https://exemple.test/v1/", "SECRET-KEY", "m1", client=client)


def ok(request):
    return httpx.Response(200, json={"choices": [{"message": {"content": "bonjour"}}]})


def test_nouvel_essai_sans_mode_json_apres_erreur_400():
    calls = []

    def handler(request):
        import json as _j
        body = _j.loads(request.content)
        calls.append("response_format" in body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "Failed to generate JSON"}})
        return ok(request)

    r = make(handler).complete(LLMRequest(messages=[{"role": "user", "content": "x"}], json_mode=True))
    assert r.text == "bonjour" and calls == [True, False]


def test_400_sans_mode_json_reste_une_erreur():
    with pytest.raises(GatewayError):
        make(lambda req: httpx.Response(400, text="mauvaise requête")).complete(REQ)
