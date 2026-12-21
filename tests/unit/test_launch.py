import json

from pilote.gateway.fallback import Gateway
from pilote.session import Session, verify_launch
from tests.unit.test_language import Scripted
from tests.unit.test_repair import Engine, OKR


def test_verification_par_pid_et_par_nom(monkeypatch):
    import os
    assert verify_launch("peu_importe", os.getpid(), timeout=0.1)                 # pid vivant
    assert not verify_launch("processus_inexistant_xyz", 999999, timeout=0.2, step=0.05)


def test_attente_du_demarrage(monkeypatch):
    import pilote.session as s
    states = iter([False, False, True])
    monkeypatch.setattr(s, "_alive", lambda pid, name: next(states))
    t = [0.0]
    assert verify_launch("vlc", 1, timeout=5, step=1, clock=lambda: t[0], sleep=lambda d: t.__setitem__(0, t[0] + d))


def order(cmd):
    return json.dumps({"kind": "order", "tasks": [{"action": "launch_program", "params": {"command": cmd}, "description": "x"}]})


def test_lancement_annonce_et_verifie(monkeypatch):
    import os
    import pilote.session as s
    eng = Engine({"vlc --fullscreen /x.mp4": {"decision": "allow", "detached": True, "executed": True, "pid": os.getpid()}})
    lines = []
    sess = Session(Gateway([Scripted(order("vlc --fullscreen /x.mp4"))]), eng, lambda r: True, out=lines.append)
    sess.handle("lance vlc")
    assert lines[0].startswith("pilote> Lancé et vérifié : vlc tourne")


def test_lancement_sans_processus_est_signale(monkeypatch):
    import pilote.session as s
    monkeypatch.setattr(s, "verify_launch", lambda *a, **k: False)
    eng = Engine({"vlc": {"decision": "allow", "detached": True, "executed": True, "pid": 1}})
    lines = []
    Session(Gateway([Scripted(order("vlc"))]), eng, lambda r: True, out=lines.append).handle("lance vlc")
    assert "ne trouve aucun processus" in lines[0]
