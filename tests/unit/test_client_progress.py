import json
import socket
import threading

import pytest

from pilote.bus.client import EngineClient, EngineError


def pair():
    a, b = socket.socketpair()
    c = EngineClient()
    c._sock, c._file = a, a.makefile("rw", encoding="utf-8")
    return c, b.makefile("rw", encoding="utf-8")


def test_les_messages_de_progression_sont_transmis_puis_la_reponse_finale():
    c, srv = pair()
    seen = []
    c.on_progress = seen.append

    def server():
        srv.readline()
        for m in ({"progress": True, "stream": "out", "line": "Lecture des listes de paquets..."},
                  {"progress": True, "event": "alive", "elapsed_s": 5},
                  {"decision": "confirmed", "exit_code": 0}):
            srv.write(json.dumps(m) + "\n")
            srv.flush()

    threading.Thread(target=server).start()
    assert c.call({"confirm": "c1", "answer": "oui"})["decision"] == "confirmed"
    assert [m.get("line") for m in seen] == ["Lecture des listes de paquets...", None]
    assert seen[1]["elapsed_s"] == 5


def test_sans_callback_la_progression_est_ignoree():
    c, srv = pair()

    def server():
        srv.readline()
        srv.write(json.dumps({"progress": True, "line": "x"}) + "\n")
        srv.write(json.dumps({"decision": "allow"}) + "\n")
        srv.flush()

    threading.Thread(target=server).start()
    assert c.call({"x": 1})["decision"] == "allow"


def test_connexion_fermee_par_le_moteur():
    c, srv = pair()
    srv.close()
    c._sock.shutdown(socket.SHUT_WR)
    with pytest.raises(EngineError):
        c.call({"x": 1})
