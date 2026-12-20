import json

from pilote.agents.repair import by_rule, clean, diagnose
from pilote.gateway.fallback import Gateway
from pilote.session import Session
from tests.unit.test_language import Scripted

NOISE = ("(zenity:8796): Gtk-WARNING **: 12:48:33.066: Trying to measure AdwMessageDialog 0x5e for height of 270\n"
         "WARNING: apt does not have a stable CLI interface. Use with caution in scripts.\n")
DPKG = "Erreur : dpkg a été interrompu. Il est nécessaire d'utiliser « sudo dpkg --configure -a » pour corriger le problème.\n"


def test_clean_retire_le_bruit_de_la_fenetre_de_mot_de_passe():
    out = clean(NOISE + DPKG)
    assert "Gtk" not in out and "stable CLI" not in out
    assert "dpkg a été interrompu" in out


def test_clean_masque_le_dossier_personnel(monkeypatch):
    monkeypatch.setenv("HOME", "/home/ruth")
    assert clean("ls: /home/ruth/x: introuvable") == "ls: ~/x: introuvable"


def test_regle_dpkg_interrompu():
    d = by_rule("sudo apt install -y vlc", DPKG)
    assert d["steps"] == ["sudo dpkg --configure -a", "sudo apt install -y vlc"]


def test_regle_droits_manquants_ajoute_sudo():
    d = by_rule("dpkg --configure -a", "dpkg: erreur: l'opération demandée requiert les privilèges du superutilisateur")
    assert d["steps"] == ["sudo dpkg --configure -a"]
    assert by_rule("sudo dpkg --configure -a", "requiert les privilèges du superutilisateur") is None
    assert by_rule("rm x", "Permission denied") is None          # jamais de sudo automatique hors administration


def test_regle_verrou_sans_action():
    d = by_rule("sudo apt install -y vlc", "E: Impossible d'obtenir le verrou /var/lib/dpkg/lock-frontend")
    assert d["steps"] == [] and "verrou" in d["diagnosis"]


def test_modele_sert_quand_aucune_regle():
    gw = Gateway([Scripted(json.dumps({"diagnosis": "Le fichier n'existe pas.", "steps": ["touch a.txt", "cat a.txt"]}))])
    d = diagnose(gw, {"goal": "g", "command": "cat a.txt", "exit_code": 1, "stderr": "cat: a.txt: Aucun fichier"})
    assert d["steps"] == ["touch a.txt", "cat a.txt"] and d["source"] == "modèle"


def test_modele_refuse_de_repeter_la_meme_commande_et_limite_les_etapes():
    gw = Gateway([Scripted(json.dumps({"diagnosis": "x", "steps": ["cat a.txt", "ls"]}))])
    assert diagnose(gw, {"goal": "g", "command": "cat a.txt", "exit_code": 1, "stderr": "?"})["steps"] == []
    gw = Gateway([Scripted(json.dumps({"diagnosis": "x", "steps": ["a", "b", "c", "d", "e"]}))])
    assert len(diagnose(gw, {"goal": "g", "command": "z", "exit_code": 1, "stderr": "?"})["steps"]) == 3


def test_reponse_invalide_du_modele_ne_plante_pas():
    gw = Gateway([Scripted("pas du json", "pas du json")])
    d = diagnose(gw, {"goal": "g", "command": "z", "exit_code": 1, "stderr": "?"})
    assert d["steps"] == [] and d["source"] == "échec"


def test_l_erreur_envoyee_au_modele_est_nettoyee():
    p = Scripted(json.dumps({"diagnosis": "x", "steps": []}))
    diagnose(Gateway([p]), {"goal": "g", "command": "z", "exit_code": 1, "stderr": NOISE + "vraie erreur"})
    sent = p.last.messages[-1]["content"]
    assert "Gtk" not in sent and "vraie erreur" in sent


# ---------- Session : boucle complète avec un faux moteur ----------
class Engine:
    """Faux moteur : répond selon la commande exacte ; garde la liste des commandes exécutées."""
    def __init__(self, results):
        self.results, self.ran, self.n = results, [], 0

    def _r(self, cmd):
        out = self.results[cmd]
        return out.pop(0) if isinstance(out, list) else out

    def submit(self, action, params=None, task_id=None):
        cmd = params["command"]
        self.ran.append(cmd)
        return {**self._r(cmd), "task_id": task_id}

    def confirm(self, cid, yes):
        return {"decision": "confirmed", "executed": True, "exit_code": 0, "stdout": "", "stderr": ""}


def fail(stderr, code=100):
    return {"decision": "allow", "executed": True, "exit_code": code, "stdout": "", "stderr": stderr}


OKR = {"decision": "allow", "executed": True, "exit_code": 0, "stdout": "", "stderr": ""}


def order(cmd):
    return json.dumps({"kind": "order", "tasks": [{"action": "run_command", "params": {"command": cmd}, "description": "x"}]})


def test_echec_dpkg_repare_puis_relance_automatiquement():
    eng = Engine({"sudo apt install -y vlc": [fail(NOISE + DPKG), OKR], "sudo dpkg --configure -a": OKR})
    lines = []
    s = Session(Gateway([Scripted(order("sudo apt install -y vlc"))]), eng, lambda r: True, out=lines.append)
    s.handle("installe vlc")
    assert eng.ran == ["sudo apt install -y vlc", "sudo dpkg --configure -a", "sudo apt install -y vlc"]
    txt = "\n".join(lines)
    assert "Diagnostic" in txt and "Gtk" not in txt
    assert lines[-1] == "pilote> Fait."
    assert s.last_failure is None


def test_la_reparation_est_limitee():
    eng = Engine({"sudo apt install -y vlc": fail(DPKG), "sudo dpkg --configure -a": fail("boum", 1)})
    s = Session(Gateway([Scripted(order("sudo apt install -y vlc"), json.dumps({"diagnosis": "?", "steps": []}))]),
                eng, lambda r: True, out=lambda t: None)
    s.handle("installe vlc")
    assert len(eng.ran) <= 6


def test_corrige_le_probleme_reutilise_le_dernier_echec():
    eng = Engine({"dpkg --configure -a": fail("dpkg: erreur: l'opération demandée requiert les privilèges du superutilisateur", 2),
                  "sudo dpkg --configure -a": OKR})
    # La réparation automatique est coupée pour ce test : on isole la commande « corrige ».
    s = Session(Gateway([Scripted(order("dpkg --configure -a"))]), eng, lambda r: False, out=lambda t: None)
    s.last_failure = {"goal": "x", "command": "dpkg --configure -a", "exit_code": 2,
                      "stderr": "requiert les privilèges du superutilisateur"}
    s.handle("corrige le problème")
    assert eng.ran == ["sudo dpkg --configure -a"]


def test_le_contexte_recent_est_transmis_au_classificateur():
    eng = Engine({"ls": OKR})
    prompts = []
    class Spy(Scripted):
        def complete(self, req):
            prompts.append(req.messages[-1]["content"])
            return super().complete(req)
    s = Session(Gateway([Spy(order("ls"), order("ls"))]), eng, lambda r: True, out=lambda t: None)
    s.handle("liste")
    s.handle("encore")
    assert '"recent"' in prompts[-1] and "ls -> réussi" in prompts[-1]


def test_roles_et_ordre_force(monkeypatch):
    from pilote.gateway import factory
    monkeypatch.setattr(factory, "api_key", lambda n: "k")
    cfg = {"gateway": {"order": ["a"]}, "roles": {"repair": ["b", "a"]},
           "providers": {n: {"kind": "openai_compatible", "base_url": "http://x", "api_key_env": "K",
                             "model": n, "enabled": True} for n in ("a", "b")}}
    cfg["providers"]["c"] = {**cfg["providers"]["a"], "model": "c", "enabled": False}
    assert [p.model for p in factory.build_gateway(cfg).providers] == ["a"]
    assert [p.model for p in factory.build_gateway(cfg, role="repair").providers] == ["b", "a"]
    assert [p.model for p in factory.build_gateway(cfg, order=["c"]).providers] == ["c"]   # test d'un modèle désactivé


def test_la_question_de_pilote_est_transmise_au_classificateur():
    prompts = []
    class Spy(Scripted):
        def complete(self, req):
            prompts.append(req.messages[-1]["content"])
            return super().complete(req)
    chat = json.dumps({"kind": "chat", "tasks": []})
    s = Session(Gateway([Spy(chat, "Lequel préférez-vous ?", chat, "ok")]), Engine({}), lambda r: True, out=lambda t: None)
    s.handle("ouvre un site")
    s.handle("celui de LaLiga")
    assert "Lequel préférez-vous ?" in prompts[2] and "last_assistant_question" in prompts[2]


def test_fausse_annonce_d_action_remplacee():
    from pilote.agents.language import CLAIM_REPLACEMENT, answer
    for fausse in ("J’ouvre le site https://www.laliga.com.", "Je lance firefox.", "J'ai ouvert le site."):
        assert answer(Gateway([Scripted(fausse)]), "x", []) == CLAIM_REPLACEMENT
    assert answer(Gateway([Scripted("Je peux ouvrir le site de LaLiga, voulez-vous ?")]), "x", []).startswith("Je peux")
