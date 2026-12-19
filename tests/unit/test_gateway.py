import pytest

from pilote.gateway.base import GatewayError, LLMRequest
from pilote.gateway.fallback import Gateway
from pilote.gateway.providers.fake import FakeProvider

REQ = LLMRequest(messages=[{"role": "user", "content": "salut"}])


def test_premier_fournisseur_repond():
    a, b = FakeProvider("a", "A"), FakeProvider("b", "B")
    assert Gateway([a, b]).complete(REQ).text == "A"
    assert b.calls == 0


def test_bascule_si_le_premier_tombe():
    a, b = FakeProvider("a", fail_times=5), FakeProvider("b", "B")
    r = Gateway([a, b]).complete(REQ)
    assert (r.provider, r.text) == ("b", "B")


def test_tous_en_panne():
    with pytest.raises(GatewayError):
        Gateway([FakeProvider("a", fail_times=1), FakeProvider("b", fail_times=1)]).complete(REQ)


def test_fournisseur_en_quota_est_mis_en_pause():
    from pilote.gateway.providers.fake import FakeProvider as F

    class Quota(F):
        def complete(self, req):
            self.calls += 1
            raise GatewayError("quota", retry_after=30)

    now = [0.0]
    a, b = Quota("a"), F("b", "B")
    g = Gateway([a, b], clock=lambda: now[0])
    g.complete(REQ)
    g.complete(REQ)
    assert a.calls == 1          # le 2e appel saute "a" (en pause)
    now[0] = 31.0
    g.complete(REQ)
    assert a.calls == 2          # la pause est terminée
