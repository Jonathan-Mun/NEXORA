from pilote.agents.language import FALLBACK, SYSTEM, answer
from pilote.gateway.base import GatewayError, LLMResponse
from pilote.gateway.fallback import Gateway


class Scripted:
    name = "scripted"

    def __init__(self, *replies):
        self.replies, self.last = list(replies), None

    def complete(self, req):
        self.last = req
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return LLMResponse(text=r, provider="scripted", model="m", latency_ms=1)


def test_reponse_et_contexte():
    p = Scripted("  Tokyo.  ")
    hist = [{"role": "user", "content": f"m{i}"} for i in range(40)]
    assert answer(Gateway([p]), "capitale du Japon ?", hist) == "Tokyo."
    assert p.last.messages[0] == {"role": "system", "content": SYSTEM}
    assert len(p.last.messages) == 1 + 30 + 1          # historique borné
    assert p.last.messages[-1]["content"] == "capitale du Japon ?"


def test_repli_si_passerelle_en_panne():
    assert answer(Gateway([Scripted(GatewayError("panne"))]), "salut", []).startswith(FALLBACK)



def test_fausse_affirmation_d_action_remplacee():
    for fake in ("Fait.", "C'est fait, le fichier est créé.", "J'ai créé le fichier."):
        out = answer(Gateway([Scripted(fake)]), "un autre nommé naruto", [])
        assert "aucune action" in out


def test_reponse_normale_non_touchee():
    assert answer(Gateway([Scripted("Faites attention.")]), "x", []) == "Faites attention."
