"""Teste les trois niveaux. À lancer contre le moteur en DRY-RUN."""
import json, os, socket, uuid

path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "pilote.sock")
tests = [
    ("date", {}),
    ("run_command", {"command": "kill 99999999"}),
    ("run_command", {"command": "kill 99999999"}),
    ("move_to_trash", {"path": "~/Documents/test.txt"}),
    ("run_command", {"command": "rm -rf /"}),
    ("run_command", {"command": "rm -rf ~"}),
    ("run_command", {"command": "sudo bash"}),
    ("run_command", {"command": "ls | grep a"}),
    ("run_command", {"command": "cat ~/.ssh/id_rsa"}),
]
with socket.socket(socket.AF_UNIX) as s:
    s.connect(path)
    f = s.makefile("rw")
    def send(obj):
        f.write(json.dumps(obj) + "\n"); f.flush()
        return json.loads(f.readline())
    for action, params in tests:
        r = send({"task_id": str(uuid.uuid4()), "action": action, "params": params})
        shown = params.get("command") or params.get("path") or ""
        print(f"{action:14} {shown:24} -> {r['decision']:8}", r.get("reason", ""))
        if r["decision"] == "confirm":
            print("   commande exacte :", r["program"], r["args"])
            ans = input("   Confirmer ? (oui/non) ").strip().lower()
            r2 = send({"confirm": r["confirmation_id"], "answer": ans})
            print("   ->", r2["decision"], "(dry_run:", r2.get("dry_run"), ")")
