"""Tests indépendants du module agents/language/ (v2 : conversation, TTS, anti-hallucination)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.contracts import AgentRequest
from pilote.agents.language import (
    FALLBACK,
    SYSINFO_REPLACEMENT,
    SYSTEM,
    TIME_REPLACEMENT,
    answer,
    clean_for_speech,
    has_fake_action_claim,
    has_fake_sysinfo_claim,
    has_fake_time_claim,
)
from pilote.gateway.base import GatewayError, LLMResponse
from pilote.gateway.fallback import Gateway
from agent import LanguageModule


class _Scripted:
    name = "scripted"

    def __init__(self, *replies):
        self.replies = list(replies)
        self.last = None

    def complete(self, req):
        self.last = req
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return LLMResponse(text=r, provider="scripted", model="m", latency_ms=1)


def test_module_metadata():
    mod = LanguageModule()
    assert mod.name == "language"
    assert mod.model_role == "language"


def test_reponse_et_historique_borne():
    p = _Scripted("  Tokyo.  ")
    hist = [{"role": "user", "content": f"m{i}"} for i in range(40)]
    assert answer(Gateway([p]), "capitale du Japon ?", hist) == "Tokyo."
    assert p.last.messages[0] == {"role": "system", "content": SYSTEM}
    assert len(p.last.messages) == 1 + 30 + 1
    assert p.last.max_tokens <= 800


def test_clean_for_speech_retire_markdown():
    assert clean_for_speech("**Tokyo** est la capitale.") == "Tokyo est la capitale."
    assert clean_for_speech("- Premier point") == "Premier point"
    assert clean_for_speech("Utilise `ls`.") == "Utilise ls."


def test_fausse_affirmation_d_action_bloquee_meme_apres_intro():
    for fake in (
        "Fait.",
        "C'est fait, le fichier est créé.",
        "J'ai créé le fichier.",
        "Voilà, j'ai ouvert Firefox.",
        "Parfait, c'est supprimé.",
        "Je viens de lancer Brave.",
        "D'accord, j'ai baissé le volume.",
        "Je vais ouvrir le dossier « Images » de votre compte ; confirmez-vous ?",
        "La corbeille a été vidée.",
        "Fichier « naruto.txt » créé dans le dossier Téléchargements.",
        "Commande exécutée : git checkout -b feat/test.",
    ):
        assert has_fake_action_claim(fake), f"Devrait bloquer : {fake}"
        out = answer(Gateway([_Scripted(fake)]), "action", [])
        assert "aucune action" in out


def test_reponses_legitimes_non_bloquees():
    for safe in (
        "Faites attention.",
        "Je n'ai exécuté aucune action pour cette phrase.",
        "Je peux ouvrir Firefox si tu me le demandes.",
        "La capitale du Japon est Tokyo.",
    ):
        assert not has_fake_action_claim(safe), f"Ne devrait pas bloquer : {safe}"
        assert answer(Gateway([_Scripted(safe)]), "x", []) == safe


def test_repli_sur_panne_passerelle():
    out = answer(Gateway([_Scripted(GatewayError("timeout"))]), "salut", [])
    assert out.startswith(FALLBACK)


def test_verified_results_uniquement_si_verifies():
    p = _Scripted("Selon le résultat vérifié, chess.com est bien accessible.")
    results = [
        {"agent": "execution", "status": "success", "verified_by_system": False, "objective_reached": False, "claimed_by_agent": "FAKE"},
        {"agent": "browser", "status": "success", "verified_by_system": True, "objective_reached": True, "claimed_by_agent": {"url": "https://chess.com"}},
    ]
    out = answer(Gateway([p]), "C'est bon ?", [], verified_results=results)
    assert out == "Selon le résultat vérifié, chess.com est bien accessible."
    sys_msg = p.last.messages[0]["content"]
    assert "FAKE" not in sys_msg
    assert "chess.com" in sys_msg


def test_language_module_garde_memoire_multi_tours():
    mod = LanguageModule()
    scripted = _Scripted("Tokyo.", "Environ 14 millions.")
    gw = Gateway([scripted])
    r1 = mod.run(AgentRequest("REQ-1", "T-1", "Capitale du Japon ?"), gateway=gw)
    r2 = mod.run(AgentRequest("REQ-2", "T-2", "Et sa population ?"), gateway=gw)
    assert r1.claimed_by_agent["text"] == "Tokyo."
    assert r2.claimed_by_agent["text"] == "Environ 14 millions."
    assert r1.claimed_by_agent["history_length"] == 2
    assert r2.claimed_by_agent["history_length"] == 4
    assert any(m["content"] == "Tokyo." for m in scripted.last.messages)
    mod.reset_history()
    assert len(mod.history) == 0


def test_hallucination_heure_bloquee_sans_resultat_verifie():
    fake = "Il est actuellement 21h15. Voulez-vous que je vous montre l'heure ?"
    assert has_fake_time_claim(fake, "")
    assert answer(Gateway([_Scripted(fake)]), "On est le soir", []) == TIME_REPLACEMENT

    # Autorisée si le contexte vérifié contient réellement l'heure.
    verified = [{"agent": "execution", "status": "success", "verified_by_system": True, "objective_reached": True, "claimed_by_agent": "21h15"}]
    assert answer(Gateway([_Scripted(fake)]), "Quelle heure est-il ?", [], verified_results=verified) == fake


def test_poeme_minuit_non_bloque():
    line = "Il est minuit sur la ville endormie."
    assert not has_fake_time_claim(line, "")
    assert answer(Gateway([_Scripted(line)]), "écris un vers", []) == line


def test_hallucination_sysinfo_bloquee_sans_resultat_verifie():
    fake = "OS: Ubuntu 22.04 LTS x86_64\nKernel: 6.5.0-28-generic\nCPU: Intel Core i7\nGPU: GTX 1650"
    assert has_fake_sysinfo_claim(fake, "")
    assert answer(Gateway([_Scripted(fake)]), "bah utilise ça pour un exemple", []) == SYSINFO_REPLACEMENT

    # Autorisée si le contexte vérifié contient réellement la sortie système.
    verified = [{"agent": "investigator", "status": "success", "verified_by_system": True, "objective_reached": True, "claimed_by_agent": {"final": fake}}]
    assert answer(Gateway([_Scripted(fake)]), "résume", [], verified_results=verified) == clean_for_speech(fake)
