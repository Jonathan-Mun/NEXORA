"""Client du moteur Rust (socket Unix, une ligne JSON par message)."""
import json
import os
import socket
import threading
import uuid


class EngineError(Exception):
    pass


def default_socket_path() -> str:
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "pilote.sock")


class EngineClient:
    def __init__(self, path: str | None = None, timeout: float = 15.0):
        self.path = path or default_socket_path()
        self.timeout = timeout
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._file = None

    def __enter__(self) -> "EngineClient":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(self.timeout)
        try:
            s.connect(self.path)
        except (FileNotFoundError, ConnectionRefusedError) as e:
            s.close()
            raise EngineError(f"moteur injoignable sur {self.path} (lancer: tools/dev.sh engine)") from e
        self._sock, self._file = s, s.makefile("rw", encoding="utf-8")

    def close(self) -> None:
        if self._sock:
            self._sock.close()
            self._sock = self._file = None

    def call(self, obj: dict) -> dict:
        if not self._file:
            raise EngineError("non connecté")
        with self._lock:
            try:
                self._file.write(json.dumps(obj) + "\n")
                self._file.flush()
                line = self._file.readline()
            except (OSError, socket.timeout) as e:
                raise EngineError(f"échec de communication: {e}") from e
        if not line:
            raise EngineError("le moteur a fermé la connexion")
        return json.loads(line)

    # --- API simple ---
    def submit(self, action: str, params: dict | None = None, task_id: str | None = None) -> dict:
        return self.call({"task_id": task_id or str(uuid.uuid4()), "action": action, "params": params or {}})

    def confirm(self, confirmation_id: str, yes: bool) -> dict:
        return self.call({"confirm": confirmation_id, "answer": "oui" if yes else "non"})

    def cancel(self, task_id: str) -> dict:
        return self.call({"cancel_task": task_id})

    def status(self, task_id: str) -> dict:
        return self.call({"status": task_id})

    def emergency_stop(self) -> dict:
        return self.call({"emergency_stop": True})

    def resume(self) -> dict:
        return self.call({"resume": True})
