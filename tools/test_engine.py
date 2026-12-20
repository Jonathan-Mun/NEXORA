"""Teste multi-clients, journal, annulation et arrêt d'urgence."""
import json, os, socket, sqlite3, threading, time, uuid

path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "pilote.sock")
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print("OK  " if cond else "FAIL", name, info)

def conn():
    s = socket.socket(socket.AF_UNIX); s.connect(path); return s.makefile("rw")

def send(f, obj):
    f.write(json.dumps(obj) + "\n"); f.flush(); return json.loads(f.readline())

def tid(): return str(uuid.uuid4())

A, B = conn(), conn()          # deux clients connectés en même temps

# 1. multi-clients + journal
t = tid()
r = send(B, {"task_id": t, "action": "date", "params": {}})
check("multi-clients (B répond pendant que A reste connecté)", r["decision"] == "allow")
check("journal: date terminée", send(A, {"status": t})["status"] == "terminee")
execute_mode = r.get("dry_run") is False

t = tid(); send(A, {"task_id": t, "action": "sudo", "params": {}})
check("journal: sudo échouée", send(B, {"status": t})["status"] == "echouee")

# 2. annulation d'une tâche en attente de confirmation
t = tid(); r = send(A, {"task_id": t, "action": "run_command", "params": {"command": "kill 99999999"}})
check("confirmation demandée", r["decision"] == "confirm")
check("cancel_task (autre client)", send(B, {"cancel_task": t})["decision"] == "cancelled")
check("confirmation périmée refusée", send(A, {"confirm": r["confirmation_id"], "answer": "oui"})["decision"] == "block")
check("journal: annulée", send(B, {"status": t})["status"] == "annulee")

# 3 et 4 : processus réels (seulement avec --execute)
def start_sleep(f):
    t = tid()
    r = send(f, {"task_id": t, "action": "run_command", "params": {"command": "sleep 4"}})
    out = {}
    th = threading.Thread(target=lambda: out.update(send(f, {"confirm": r["confirmation_id"], "answer": "oui"})))
    th.start(); time.sleep(0.6)
    return t, out, th

if execute_mode:
    t, out, th = start_sleep(A)
    check("cancel_task d'un processus en cours", send(B, {"cancel_task": t})["decision"] == "cancelling")
    th.join()
    check("processus tué", out.get("cancelled") is True and out["duration_ms"] < 3000, f"({out.get('duration_ms')} ms)")
    check("journal: annulée", send(B, {"status": t})["status"] == "annulee")

    t, out, th = start_sleep(A)
    r = send(B, {"emergency_stop": True})
    th.join()
    check("emergency_stop tue le processus", out.get("cancelled") is True, str(r))
else:
    print("SKIP tests de processus réels (moteur en dry-run, relancer avec --execute)")

send(B, {"resume": True})   # l'arrêt du test 4 est encore actif
if execute_mode:
    r = send(A, {"task_id": tid(), "action": "run_command", "params": {"command": "ls -R /usr/share"}})
    check("sortie volumineuse sans blocage", r.get("executed") and not r.get("timeout")
          and r.get("duration_ms", 99999) < 4500, f"({r.get('duration_ms')} ms)")

# 5. arrêt d'urgence : confirmations en attente + refus des nouvelles actions
t = tid(); send(A, {"task_id": t, "action": "run_command", "params": {"command": "kill 99999999"}})
r = send(B, {"emergency_stop": True})
check("emergency_stop annule les confirmations", r["pending_cancelled"] >= 1, str(r))
check("journal: annulée par l'arrêt", send(A, {"status": t})["status"] == "annulee")
check("actions refusées pendant l'arrêt", send(A, {"task_id": tid(), "action": "date", "params": {}})["decision"] == "block")
send(B, {"resume": True})
check("resume: actions de nouveau possibles", send(A, {"task_id": tid(), "action": "date", "params": {}})["decision"] == "allow")

print("\nDernières tâches du journal :")
db = sqlite3.connect(os.path.expanduser("~/.pilote/journal.db"))
for row in db.execute("SELECT substr(task_id,1,8), action, status, decision FROM tasks ORDER BY updated_at DESC LIMIT 8"):
    print("  ", row)
print("\nTOUT EST OK" if ok else "\nDES TESTS ONT ÉCHOUÉ")
