"""Envoie quelques requêtes au moteur et affiche les réponses."""
import json, os, socket, uuid

path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "pilote.sock")
tests = [
    ("date", {}),
    ("set_volume", {"percent": 30}),
    ("open_folder", {"folder": "downloads"}),
    ("sudo", {}),
    ("rm -rf /", {}),
    ("set_volume", {"percent": 999}),
]
with socket.socket(socket.AF_UNIX) as s:
    s.connect(path)
    f = s.makefile("rw")
    for action, params in tests:
        req = {"task_id": str(uuid.uuid4()), "action": action, "params": params}
        f.write(json.dumps(req) + "\n"); f.flush()
        r = json.loads(f.readline())
        print(f"{action!r:14} -> {r['decision']:6}", r.get("program", ""), r.get("args", r.get("reason", "")))
