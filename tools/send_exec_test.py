import json, os, socket, uuid
path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "pilote.sock")
tests = [("date", {}), ("notify", {"title": "Pilote", "body": "Test d'exécution réelle"}), ("sudo", {})]
with socket.socket(socket.AF_UNIX) as s:
    s.connect(path)
    f = s.makefile("rw")
    for action, params in tests:
        f.write(json.dumps({"task_id": str(uuid.uuid4()), "action": action, "params": params}) + "\n"); f.flush()
        print(action, "->", json.loads(f.readline()))
