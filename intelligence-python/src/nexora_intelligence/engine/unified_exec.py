"""Exécution shell/PTY unifiée pour NEXORA V4.0 (inspirée unified_exec de OpenInterpreter/Codex).

Deux primitives suffisent pour piloter tout Linux :
- exec_command : lance une commande (pipes ou PTY), rend la main immédiatement si elle finit
  avant yield_time_ms, sinon renvoie un session_id pour interaction/polling.
- write_stdin  : écrit dans stdin d'une session active (ex: réponse interactive ou Ctrl+C),
  ou polle la sortie sans écrire si chars="".

Inclut :
- UNIFIED_EXEC_ENV (10 variables normalisées anti-pager / anti-couleurs ANSI)
- HeadTailBuffer 1 MiB (préserve début ET fin des logs volumineux)
- Budget de sortie borné (max_output_tokens, défaut 10 000) avec original_token_count
- Sandbox Linux bubblewrap (bwrap) si disponible + détection propre de sandbox_denied
- Snapshot de permissions figé au lancement pour contrôler write_stdin
"""
from __future__ import annotations

import errno
import fcntl
import os
import pty
import re
import selectors
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MIN_YIELD_TIME_MS = 250
MAX_YIELD_TIME_MS = 30_000
DEFAULT_INITIAL_YIELD_TIME_MS = 10_000
MIN_EMPTY_YIELD_TIME_MS = 5_000
DEFAULT_MAX_BACKGROUND_TIMEOUT_MS = 300_000
DEFAULT_MAX_OUTPUT_TOKENS = 10_000
UNIFIED_EXEC_OUTPUT_MAX_BYTES = 1024 * 1024  # 1 MiB
MAX_UNIFIED_EXEC_PROCESSES = 64
INTERRUPT_CHAR = "\x03"

# Environnement propre normalisé (inspiré codex-rs/core/src/unified_exec/process_manager.rs)
UNIFIED_EXEC_ENV: dict[str, str] = {
    "NO_COLOR": "1",
    "TERM": "dumb",
    "LANG": "C.UTF-8",
    "LC_CTYPE": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "COLORTERM": "",
    "PAGER": "cat",
    "GIT_PAGER": "cat",
    "GH_PAGER": "cat",
    "NEXORA_CI": "1",
}

_SANDBOX_DENIAL_PATTERNS = (
    re.compile(r"read-only file system", re.I),
    re.compile(r"permission denied", re.I),
    re.compile(r"operation not permitted", re.I),
    re.compile(r"network is unreachable", re.I),
    re.compile(r"temporary failure in name resolution", re.I),
    re.compile(r"could not resolve host", re.I),
    re.compile(r"bwrap:", re.I),
    re.compile(r"cannot create transient scope", re.I),
    re.compile(r"dbus error|org\.freedesktop\.dbus", re.I),
    re.compile(r"cannot open display|unable to open x display", re.I),
    re.compile(r"dconf.*(permission|error|failed|cannot)", re.I),
    re.compile(r"/run/user/\d+.*(permission|failed|cannot|no such)", re.I),
)


class HeadTailBuffer:
    """Buffer borné qui conserve le début et la fin des sorties volumineuses."""

    def __init__(self, max_bytes: int = UNIFIED_EXEC_OUTPUT_MAX_BYTES) -> None:
        self.max_bytes = max(256, int(max_bytes))
        self._head_cap = self.max_bytes // 2
        self._tail_cap = self.max_bytes - self._head_cap
        self._head = bytearray()
        self._tail = bytearray()
        self._total_bytes = 0
        self._omitted_bytes = 0

    def append(self, chunk: bytes) -> None:
        if not chunk:
            return
        self._total_bytes += len(chunk)
        if len(self._head) < self._head_cap:
            take = min(len(chunk), self._head_cap - len(self._head))
            self._head.extend(chunk[:take])
            chunk = chunk[take:]
        if not chunk:
            return
        self._tail.extend(chunk)
        if len(self._tail) > self._tail_cap:
            drop = len(self._tail) - self._tail_cap
            del self._tail[:drop]
            self._omitted_bytes += drop

    @property
    def total_bytes(self) -> int:
        return self._total_bytes

    @property
    def omitted_bytes(self) -> int:
        return self._omitted_bytes

    def render(self, max_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS) -> tuple[str, int, bool]:
        """Retourne (texte, original_token_count, truncated)."""
        original_tokens = max(0, (self._total_bytes + 3) // 4)
        if self._omitted_bytes > 0:
            marker = f"\n\n... [{self._omitted_bytes} octets omis au milieu — début et fin conservés] ...\n\n"
            text = (
                self._head.decode("utf-8", errors="replace")
                + marker
                + self._tail.decode("utf-8", errors="replace")
            )
            truncated = True
        else:
            text = (self._head + self._tail).decode("utf-8", errors="replace")
            truncated = False

        max_chars = max(512, int(max_tokens) * 4)
        if len(text) > max_chars:
            half = max_chars // 2
            omitted_chars = len(text) - max_chars
            text = (
                text[:half]
                + f"\n\n... [{omitted_chars} caractères tronqués — augmenter max_output_tokens si besoin] ...\n\n"
                + text[-half:]
            )
            truncated = True
        return text, original_tokens, truncated


def build_clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.update(UNIFIED_EXEC_ENV)
    if extra:
        env.update(extra)
    return env


def bwrap_available() -> bool:
    return shutil.which("bwrap") is not None


def build_bwrap_command(
    shell_cmd: list[str],
    *,
    workdir: Path,
    writable_roots: list[Path] | None = None,
    allow_network: bool = False,
    mask_secrets: bool = True,
) -> list[str]:
    """Construit une commande bubblewrap (bwrap) réaliste et sûre pour Linux."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return shell_cmd

    roots = writable_roots or [workdir, Path("/tmp")]
    home = Path.home().resolve()

    cmd: list[str] = [
        bwrap,
        "--die-with-parent",
        "--new-session",
        "--ro-bind", "/", "/",
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", "/tmp",
    ]
    if not allow_network:
        cmd.append("--unshare-net")

    seen_writable: set[str] = set()
    for r in roots:
        try:
            rp = r.resolve()
        except OSError:
            continue
        if not rp.exists() or str(rp) in seen_writable or str(rp) == "/":
            continue
        if str(rp) == "/tmp":
            continue
        seen_writable.add(str(rp))
        cmd.extend(["--bind", str(rp), str(rp)])

    if mask_secrets:
        for secret_dir in (".ssh", ".gnupg", ".aws", ".kube"):
            sp = home / secret_dir
            if sp.exists() and sp.is_dir():
                cmd.extend(["--tmpfs", str(sp)])

    cmd.extend(["--chdir", str(workdir)])
    cmd.append("--")
    cmd.extend(shell_cmd)
    return cmd


def detect_sandbox_denial(output: str, exit_code: int | None, sandboxed: bool) -> bool:
    if not sandboxed or exit_code in (None, 0):
        return False
    return any(p.search(output) for p in _SANDBOX_DENIAL_PATTERNS)


def _clamp_yield(yield_time_ms: int | None, *, default_ms: int, min_ms: int = MIN_YIELD_TIME_MS) -> int:
    val = default_ms if yield_time_ms is None else int(yield_time_ms)
    return max(min_ms, min(MAX_YIELD_TIME_MS, val))


def _set_nonblocking(fd: int) -> None:
    flags = fcntl.fcntl(fd, fcntl.F_GETFL)
    fcntl.fcntl(fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)


def _kill_process_group(pid: int) -> None:
    try:
        pgid = os.getpgid(pid)
    except OSError:
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except OSError:
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:
        pass


@dataclass
class LaunchPermissions:
    sandboxed: bool
    allow_network: bool
    writable_roots: list[str] = field(default_factory=list)
    policy_label: str = "sandbox_default"


class ManagedSession:
    def __init__(
        self,
        session_id: int,
        proc: subprocess.Popen[bytes],
        cmd_text: str,
        workdir: str,
        permissions: LaunchPermissions,
        *,
        pty_master_fd: int | None = None,
        stdout_fd: int | None = None,
        stderr_fd: int | None = None,
        stdin_fd: int | None = None,
    ) -> None:
        self.session_id = session_id
        self.proc = proc
        self.cmd_text = cmd_text
        self.workdir = workdir
        self.permissions = permissions
        self.pty_master_fd = pty_master_fd
        self.stdout_fd = stdout_fd
        self.stderr_fd = stderr_fd
        self.stdin_fd = stdin_fd
        self.started_at = time.monotonic()
        self.buffer = HeadTailBuffer()
        self._unread = bytearray()
        self._lock = threading.Lock()
        self._closed = False
        self._eof = threading.Event()
        self._reader = threading.Thread(target=self._drain_loop, daemon=True)
        self._reader.start()

    def _drain_loop(self) -> None:
        sel = selectors.DefaultSelector()
        fds: list[int] = []
        for fd in (self.pty_master_fd, self.stdout_fd, self.stderr_fd):
            if fd is not None:
                try:
                    _set_nonblocking(fd)
                    sel.register(fd, selectors.EVENT_READ)
                    fds.append(fd)
                except OSError:
                    pass
        try:
            while fds:
                events = sel.select(timeout=0.05)
                if not events:
                    if self.proc.poll() is not None:
                        # Petite grâce pour vider les derniers octets
                        time.sleep(0.05)
                        for fd in list(fds):
                            self._read_available(fd, sel, fds)
                        if not fds:
                            break
                    continue
                for key, _mask in events:
                    self._read_available(key.fd, sel, fds)
        finally:
            sel.close()
            self._eof.set()

    def _read_available(self, fd: int, sel: selectors.BaseSelector, fds: list[int]) -> None:
        while True:
            try:
                data = os.read(fd, 8192)
            except BlockingIOError:
                return
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    data = b""
                else:
                    return
            if not data:
                try:
                    sel.unregister(fd)
                except Exception:
                    pass
                if fd in fds:
                    fds.remove(fd)
                return
            with self._lock:
                self.buffer.append(data)
                self._unread.extend(data)
                if len(self._unread) > UNIFIED_EXEC_OUTPUT_MAX_BYTES:
                    del self._unread[: len(self._unread) - UNIFIED_EXEC_OUTPUT_MAX_BYTES]

    def wait_and_collect(self, yield_time_ms: int, max_output_tokens: int) -> dict[str, Any]:
        t0 = time.monotonic()
        deadline = t0 + (yield_time_ms / 1000.0)
        while time.monotonic() < deadline:
            if self.proc.poll() is not None and self._eof.wait(timeout=0.05):
                break
            time.sleep(0.02)

        exit_code = self.proc.poll()
        if exit_code is not None:
            self._eof.wait(timeout=0.15)
            self._close_fds()

        wall = round(time.monotonic() - t0, 3)
        with self._lock:
            chunk = bytes(self._unread)
            self._unread.clear()
        full_text, original_tokens, truncated = self.buffer.render(max_output_tokens)
        out_text = chunk.decode("utf-8", errors="replace") if (exit_code is None and chunk) else full_text
        if len(out_text) > max(512, max_output_tokens * 4):
            half = max(256, max_output_tokens * 2)
            out_text = out_text[:half] + "\n\n... [sortie tronquée] ...\n\n" + out_text[-half:]
            truncated = True

        result: dict[str, Any] = {
            "wall_time_seconds": wall,
            "output": out_text,
            "original_token_count": original_tokens,
            "truncated": truncated,
            "sandboxed": self.permissions.sandboxed,
        }
        if exit_code is not None:
            result["exit_code"] = exit_code
            result["status"] = "exited"
            result["sandbox_denied"] = detect_sandbox_denial(out_text, exit_code, self.permissions.sandboxed)
        else:
            result["session_id"] = self.session_id
            result["status"] = "running"
        return result

    def write(self, chars: str) -> None:
        if not chars:
            return
        data = chars.encode("utf-8", errors="replace")
        fd = self.pty_master_fd if self.pty_master_fd is not None else self.stdin_fd
        if fd is None:
            raise RuntimeError("stdin indisponible pour cette session")
        os.write(fd, data)

    def terminate(self) -> int | None:
        if self.proc.poll() is None:
            _kill_process_group(self.proc.pid)
        rc = self.proc.poll()
        self._close_fds()
        return rc

    def _close_fds(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.pty_master_fd is not None:
            try:
                os.close(self.pty_master_fd)
            except OSError:
                pass
            self.pty_master_fd = None
        if self._reader.is_alive() and threading.current_thread() is not self._reader:
            self._reader.join(timeout=0.15)
        for stream_name in ("stdin", "stdout", "stderr"):
            stream = getattr(self.proc, stream_name, None)
            if stream is not None and not getattr(stream, "closed", True):
                try:
                    stream.close()
                except OSError:
                    pass
        self.stdout_fd = None
        self.stderr_fd = None
        self.stdin_fd = None
        try:
            if self.proc.poll() is not None:
                self.proc.wait(timeout=0.05)
        except Exception:
            pass


class UnifiedExecManager:
    """Gestionnaire central des processus et sessions interactives NEXORA V4.0."""

    def __init__(self, max_processes: int = MAX_UNIFIED_EXEC_PROCESSES) -> None:
        self.max_processes = max_processes
        self._sessions: dict[int, ManagedSession] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    def _reap_finished(self) -> None:
        stale: list[int] = []
        now = time.monotonic()
        for sid, sess in self._sessions.items():
            if sess.proc.poll() is not None:
                stale.append(sid)
            elif (now - sess.started_at) * 1000 > DEFAULT_MAX_BACKGROUND_TIMEOUT_MS:
                sess.terminate()
                stale.append(sid)
        for sid in stale:
            self._sessions.pop(sid, None)

    def exec_command(
        self,
        cmd: str,
        *,
        workdir: str | Path | None = None,
        tty: bool = False,
        yield_time_ms: int | None = None,
        max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
        shell: str | None = None,
        login: bool = False,
        sandbox_mode: str = "off",
        allow_network: bool = True,
        writable_roots: list[Path] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(cmd, str) or not cmd.strip():
            return {"ok": False, "error": "La commande (cmd) ne peut pas être vide.", "exit_code": None, "output": "", "wall_time_seconds": 0.0}

        cwd = Path(os.path.expanduser(str(workdir))).resolve() if workdir else Path.cwd().resolve()
        if not cwd.exists() or not cwd.is_dir():
            return {"ok": False, "error": f"Répertoire de travail introuvable : {cwd}", "exit_code": None, "output": "", "wall_time_seconds": 0.0}

        shell_bin = shell or shutil.which("bash") or "/bin/sh"
        shell_args = [shell_bin, "-lc" if login else "-c", cmd]

        use_bwrap = False
        if sandbox_mode == "bwrap":
            use_bwrap = bwrap_available()
        elif sandbox_mode == "auto":
            use_bwrap = bwrap_available()

        launch_cmd = (
            build_bwrap_command(
                shell_args,
                workdir=cwd,
                writable_roots=writable_roots or [cwd, Path("/tmp")],
                allow_network=allow_network,
                mask_secrets=True,
            )
            if use_bwrap
            else shell_args
        )
        perms = LaunchPermissions(
            sandboxed=use_bwrap,
            allow_network=allow_network,
            writable_roots=[str(p) for p in (writable_roots or [cwd, Path("/tmp")])],
            policy_label="bwrap" if use_bwrap else "unsandboxed",
        )

        with self._lock:
            self._reap_finished()
            if len(self._sessions) >= self.max_processes:
                return {"ok": False, "error": f"Limite de {self.max_processes} sessions atteinte.", "exit_code": None, "output": "", "wall_time_seconds": 0.0}
            sid = self._next_id
            self._next_id += 1

        env = build_clean_env()
        try:
            if tty:
                master_fd, slave_fd = pty.openpty()
                proc = subprocess.Popen(
                    launch_cmd,
                    cwd=str(cwd),
                    env=env,
                    stdin=slave_fd,
                    stdout=slave_fd,
                    stderr=slave_fd,
                    start_new_session=True,
                    close_fds=True,
                )
                os.close(slave_fd)
                sess = ManagedSession(sid, proc, cmd, str(cwd), perms, pty_master_fd=master_fd)
            else:
                proc = subprocess.Popen(
                    launch_cmd,
                    cwd=str(cwd),
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                    close_fds=True,
                )
                sess = ManagedSession(
                    sid,
                    proc,
                    cmd,
                    str(cwd),
                    perms,
                    stdout_fd=proc.stdout.fileno() if proc.stdout else None,
                    stderr_fd=proc.stderr.fileno() if proc.stderr else None,
                    stdin_fd=proc.stdin.fileno() if proc.stdin else None,
                )
        except OSError as exc:
            return {"ok": False, "error": f"Impossible de lancer la commande : {exc}", "exit_code": None, "output": "", "wall_time_seconds": 0.0}

        with self._lock:
            self._sessions[sid] = sess

        y_ms = _clamp_yield(yield_time_ms, default_ms=DEFAULT_INITIAL_YIELD_TIME_MS)
        res = sess.wait_and_collect(y_ms, max_output_tokens)
        if res.get("status") == "exited":
            with self._lock:
                self._sessions.pop(sid, None)
            res["ok"] = res.get("exit_code") == 0
        else:
            res["ok"] = True
        return res

    def write_stdin(
        self,
        session_id: int,
        chars: str = "",
        *,
        yield_time_ms: int | None = None,
        max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    ) -> dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(int(session_id))
        if sess is None:
            return {"ok": False, "error": f"Session introuvable ou terminée : {session_id}", "output": "", "wall_time_seconds": 0.0}
        if chars:
            try:
                sess.write(chars)
            except OSError as exc:
                return {"ok": False, "error": f"Échec écriture stdin : {exc}", "output": "", "wall_time_seconds": 0.0}
            y_ms = _clamp_yield(yield_time_ms, default_ms=MIN_YIELD_TIME_MS)
        else:
            y_ms = _clamp_yield(yield_time_ms, default_ms=MIN_EMPTY_YIELD_TIME_MS)
        res = sess.wait_and_collect(y_ms, max_output_tokens)
        if res.get("status") == "exited":
            with self._lock:
                self._sessions.pop(int(session_id), None)
            res["ok"] = res.get("exit_code") == 0
        else:
            res["ok"] = True
        return res

    def terminate_session(self, session_id: int) -> dict[str, Any]:
        with self._lock:
            sess = self._sessions.pop(int(session_id), None)
        if sess is None:
            return {"ok": False, "error": f"Session introuvable : {session_id}"}
        rc = sess.terminate()
        return {"ok": True, "session_id": int(session_id), "exit_code": rc, "status": "terminated"}

    def get_session_permissions(self, session_id: int) -> LaunchPermissions | None:
        with self._lock:
            sess = self._sessions.get(int(session_id))
            return sess.permissions if sess else None

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            self._reap_finished()
            return [
                {
                    "session_id": s.session_id,
                    "cmd": s.cmd_text[:120],
                    "workdir": s.workdir,
                    "sandboxed": s.permissions.sandboxed,
                    "age_seconds": round(time.monotonic() - s.started_at, 1),
                }
                for s in self._sessions.values()
            ]
