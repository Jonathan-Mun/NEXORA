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


def test_succes_et_requete_bien_formee():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"] = str(request.url), request.headers["authorization"]
        return ok(request)

    r = make(handler).complete(REQ)
    assert (r.text, r.provider, r.model) == ("bonjour", "p", "m1")
    assert seen["url"] == "https://exemple.test/v1/chat/completions"
    assert seen["auth"] == "Bearer SECRET-KEY"


def test_json_mode():
    seen = {}

    def handler(request):
        seen["body"] = request.read()
        return ok(request)

    make(handler).complete(LLMRequest(messages=REQ.messages, json_mode=True))
    assert b"json_object" in seen["body"]


def test_quota_429_porte_retry_after():
    p = make(lambda r: httpx.Response(429, headers={"retry-after": "12"}))
    with pytest.raises(GatewayError) as e:
        p.complete(REQ)
    assert e.value.retry_after == 12.0


def test_erreur_http_sans_fuite_de_cle():
    p = make(lambda r: httpx.Response(401, text="clé refusée"))
    with pytest.raises(GatewayError) as e:
        p.complete(REQ)
    assert "401" in str(e.value) and "SECRET-KEY" not in str(e.value)


def test_delai_depasse():
    def handler(request):
        raise httpx.ReadTimeout("lent")

    with pytest.raises(GatewayError, match="délai"):
        make(handler).complete(REQ)


@pytest.mark.parametrize("payload", [{}, {"choices": []}, {"choices": [{"message": {"content": ""}}]}])
def test_reponses_invalides(payload):
    with pytest.raises(GatewayError):
        make(lambda r: httpx.Response(200, json=payload)).complete(REQ)


def test_connexion_reessayee_une_fois():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("réseau instable")
        return ok(request)

    assert make(handler).complete(REQ).text == "bonjour"
    assert calls["n"] == 2


def test_connexion_impossible_apres_deux_essais():
    def handler(request):
        raise httpx.ConnectError("hors ligne")

    with pytest.raises(GatewayError, match="connexion impossible"):
        make(handler).complete(REQ)
