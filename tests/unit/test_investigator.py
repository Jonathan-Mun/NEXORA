import json

from pilote.agents.classifier import validate_output
from pilote.agents.investigator import investigate
from pilote.gateway.fallback import Gateway
from pilote.session import Session
from tests.unit.test_language import Scripted
from tests.unit.test_repair import Engine, OKR


def cmd(c): return json.dumps({"command": c})
def final(t): return json.dumps({"final": t})


def test_enquete_en_plusieurs_etapes_avec_resultats_renvoyes():
    p = Scripted(cmd("find /h -iname *.mp4"), cmd("ls -lS /h/a.mp4"), final("Un film : a.mp4 (1,2 Go)."))
    ran = []
    def run(c):
        ran.append(c)
        return {"status": "ok", "output": "/h/a.mp4\n" if len(ran) == 1 else "1288490188 a.mp4"}
    assert investigate(Gateway([p]), "films ?", run, {}) == "Un film : a.mp4 (1,2 Go)."
    assert ran == ["find /h -iname *.mp4", "ls -lS /h/a.mp4"]
    last = json.loads(p.last.messages[-1]["content"])
    assert last["statut"] == "ok" and "1288490188" in last["sortie"]


def test_limite_d_etapes_et_commande_repetee():
    cmds = [cmd(f"ls {i}") for i in range(10)]
    p = Scripted(*cmds[:4], final("Je m'arrête."))
    n = []
    res = investigate(Gateway([p]), "x", lambda c: n.append(c) or {"status": "ok", "output": ""}, {}, max_steps=3)
    assert len(n) == 3 and res == "Je m'arrête."
    p = Scripted(cmd("ls"), cmd("ls"), final("ok"))
    n = []
    investigate(Gateway([p]), "x", lambda c: n.append(c) or {"status": "ok", "output": ""}, {})
    assert n == ["ls"]                                   # la répétition n'est pas rejouée


def test_json_invalide_puis_reponse():
    p = Scripted("n'importe quoi", final("fini"))
    assert investigate(Gateway([p]), "x", lambda c: {"status": "ok", "output": ""}, {}) == "fini"


def test_le_classificateur_accepte_investigate():
    out = validate_output({"kind": "investigate", "goal": "films ?", "tasks": []}, False, False)
    assert out["goal"] == "films ?"
    for bad in ({"kind": "investigate", "tasks": []}, {"kind": "investigate", "goal": "x",
                 "tasks": [{"action": "date", "params": {}}]}):
        try:
            validate_output(bad, False, False)
            assert False
        except ValueError:
            pass


def test_session_enquete_passe_par_le_garde_et_conclut():
    eng = Engine({"ls /h": {**OKR, "stdout": "film.mp4\n"}})
    lines = []
    gw = Gateway([Scripted(json.dumps({"kind": "investigate", "goal": "films ?", "tasks": []}),
                           cmd("ls /h"), final("Un film : film.mp4."))])
    s = Session(gw, eng, lambda r: True, out=lines.append)
    s.handle("ai-je des films ?")
    assert eng.ran == ["ls /h"]
    assert lines[-1] == "pilote> Un film : film.mp4."
    assert any("· ls /h" in l for l in lines)


def test_la_sortie_triee_garde_son_debut():
    from pilote.agents.repair import head_clean
    out = "\n".join(["-rw 9999999 gros_film.mkv"] + [f"-rw {i} petit{i}.txt" for i in range(300)])
    res = head_clean(out)
    assert res.splitlines()[0].endswith("gros_film.mkv")
    assert "tronquée" in res and len(res) < 3000
    assert "tronquée" not in head_clean("a\nb\n")


def test_l_enquete_voit_le_plus_gros_fichier():
    big = "\n".join(["-rw 9999999 gros_film.mkv"] + [f"-rw {i} petit{i}.txt" for i in range(300)])
    p = Scripted(cmd("ls -lS /h"), final("Le plus gros : gros_film.mkv"))
    investigate(Gateway([p]), "plus gros fichier ?", lambda c: {"status": "ok", "output": big}, {})
    seen = json.loads(p.last.messages[-1]["content"])["sortie"]
    assert "gros_film.mkv" in seen


def test_l_enquete_peut_lancer_un_logiciel_apres_avoir_cherche():
    p = Scripted(cmd("find /v -name *17*"), json.dumps({"launch": "vlc --fullscreen /v/ep17.mkv"}), final("Épisode 17 lancé."))
    calls = []
    def run(c, launch=False):
        calls.append((c, launch))
        return {"status": "ok", "output": "/v/ep17.mkv"}
    shown = []
    assert investigate(Gateway([p]), "lance l'épisode 17", run, {}, show=shown.append) == "Épisode 17 lancé."
    assert calls == [("find /v -name *17*", False), ("vlc --fullscreen /v/ep17.mkv", True)]
    assert shown[-1].startswith("lancer : vlc")
