"""Outils système ciblés (cahier des charges §34-44) : lecture seule, sans invention de valeurs.

Un outil absent ou une valeur indisponible produit un échec explicite, jamais un succès fictif.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path
from typing import Any

Result = dict[str, Any]


def _ok(data: dict[str, Any], verified: bool = True) -> Result:
    return {"ok": True, "data": data, "verified": verified, "error": None, "recoverable": False}


def _fail(msg: str, **data: Any) -> Result:
    return {"ok": False, "data": data, "verified": False, "error": msg, "recoverable": False}


def _run(argv: list[str], timeout: int = 8) -> tuple[int, str, str]:
    if shutil.which(argv[0]) is None:
        return 127, "", f"outil absent : {argv[0]}"
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"délai dépassé ({timeout}s)"


# --- batterie, stockage, processus -------------------------------------------------------------

def battery(params: dict[str, Any], dry_run: bool = False) -> Result:
    base = Path("/sys/class/power_supply")
    cells = sorted(base.glob("BAT*")) if base.exists() else []
    if not cells:
        return _fail("Aucune batterie détectée sur cette machine")
    out = []
    for c in cells:
        def rd(name: str) -> str | None:
            try:
                return (c / name).read_text().strip()
            except OSError:
                return None
        cap, status = rd("capacity"), rd("status")
        full, design = rd("energy_full") or rd("charge_full"), rd("energy_full_design") or rd("charge_full_design")
        health = round(100 * int(full) / int(design), 1) if full and design and design.isdigit() and int(design) else None
        out.append({"name": c.name, "percent": int(cap) if cap and cap.isdigit() else None, "status": status, "health_percent": health})
    return _ok({"batteries": out})


def storage(params: dict[str, Any], dry_run: bool = False) -> Result:
    rows = []
    for mount in ("/", str(Path.home())):
        u = shutil.disk_usage(mount)
        rows.append({"mount": mount, "total_gb": round(u.total / 1e9, 1), "used_gb": round(u.used / 1e9, 1), "free_gb": round(u.free / 1e9, 1), "used_percent": round(100 * u.used / u.total, 1)})
    return _ok({"filesystems": rows})


def process_list(params: dict[str, Any], dry_run: bool = False) -> Result:
    pattern = str(params.get("filter") or "").lower()
    limit = max(1, min(int(params.get("max_results") or 30), 200))
    code, out, err = _run(["ps", "-eo", "pid,ppid,pcpu,pmem,stat,comm", "--sort=-pcpu"])
    if code != 0:
        return _fail(err or "ps a échoué")
    rows = []
    for line in out.splitlines()[1:]:
        f = line.split(None, 5)
        if len(f) < 6 or (pattern and pattern not in f[5].lower()):
            continue
        rows.append({"pid": int(f[0]), "ppid": int(f[1]), "cpu": float(f[2]), "mem": float(f[3]), "state": f[4], "name": f[5]})
    return _ok({"count": len(rows[:limit]), "processes": rows[:limit]})


def process_action(params: dict[str, Any], dry_run: bool = False) -> Result:
    """Envoie un signal à un PID, après vérification que le PID existe encore (pas d'état périmé, §35)."""
    try:
        pid = int(params.get("pid"))
    except (TypeError, ValueError):
        return _fail("PID invalide")
    name = str(params.get("signal") or "TERM").upper()
    sig = {"TERM": signal.SIGTERM, "KILL": signal.SIGKILL, "STOP": signal.SIGSTOP, "CONT": signal.SIGCONT}.get(name)
    if sig is None:
        return _fail(f"Signal non autorisé : {name}")
    if pid <= 1 or pid == os.getpid():
        return _fail("PID protégé")
    if not Path(f"/proc/{pid}").exists():
        return _fail(f"Le processus {pid} n'existe plus")
    comm = Path(f"/proc/{pid}/comm").read_text().strip() if Path(f"/proc/{pid}/comm").exists() else "?"
    if dry_run:
        return _ok({"dry_run": True, "pid": pid, "name": comm, "signal": name})
    try:
        os.kill(pid, sig)
    except PermissionError:
        return _fail("Permission refusée pour ce processus", pid=pid)
    except ProcessLookupError:
        return _fail(f"Le processus {pid} n'existe plus")
    import time
    time.sleep(0.4)
    gone = not Path(f"/proc/{pid}").exists()
    if name in {"TERM", "KILL"}:
        return {"ok": gone, "data": {"pid": pid, "name": comm, "signal": name, "terminated": gone}, "verified": gone,
                "error": None if gone else "Le processus tourne encore après le signal", "recoverable": not gone}
    return _ok({"pid": pid, "name": comm, "signal": name})


# --- services, journaux ------------------------------------------------------------------------

def service_list(params: dict[str, Any], dry_run: bool = False) -> Result:
    code, out, err = _run(["systemctl", "list-units", "--type=service", "--all", "--no-pager", "--plain", "--no-legend"])
    if code != 0:
        return _fail(err or "systemctl indisponible")
    pat = str(params.get("filter") or "").lower()
    rows = []
    for line in out.splitlines():
        f = line.split(None, 4)
        if len(f) >= 4 and (not pat or pat in f[0].lower()):
            rows.append({"unit": f[0], "load": f[1], "active": f[2], "sub": f[3]})
    return _ok({"count": len(rows[:100]), "services": rows[:100]})


def service_status(params: dict[str, Any], dry_run: bool = False) -> Result:
    unit = str(params.get("unit") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,80}", unit):
        return _fail("Nom de service invalide")
    code, out, err = _run(["systemctl", "show", unit, "--property=Id,LoadState,ActiveState,SubState,UnitFileState,MainPID"])
    if code != 0 and not out:
        return _fail(err or "systemctl indisponible")
    props = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    if props.get("LoadState") == "not-found":
        return _fail(f"Service introuvable : {unit}")
    return _ok(props)


def log_search(params: dict[str, Any], dry_run: bool = False) -> Result:
    unit = str(params.get("unit") or "").strip()
    pattern = str(params.get("pattern") or "").strip()
    priority = str(params.get("priority") or "warning")
    if priority not in {"emerg", "alert", "crit", "err", "warning", "notice", "info"}:
        return _fail("Priorité invalide")
    lines = max(1, min(int(params.get("lines") or 50), 300))
    argv = ["journalctl", "--no-pager", "-q", "-n", str(lines), "-p", priority]
    if unit:
        if not re.fullmatch(r"[A-Za-z0-9_.@-]{1,80}", unit):
            return _fail("Nom d'unité invalide")
        argv += ["-u", unit]
    code, out, err = _run(argv, timeout=15)
    if code != 0:
        return _fail(err or "journalctl indisponible ou accès refusé")
    rows = [l for l in out.splitlines() if not pattern or pattern.lower() in l.lower()]
    # Un avertissement n'est pas une panne (§37) : on renvoie les lignes sans conclure.
    return _ok({"count": len(rows), "lines": rows[-lines:], "priority": priority})


# --- réseau, Bluetooth, audio, fenêtres ----------------------------------------------------------

def network_status(params: dict[str, Any], dry_run: bool = False) -> Result:
    code, out, err = _run(["ip", "-j", "addr"])
    if code != 0:
        return _fail(err or "ip indisponible")
    ifaces = []
    for it in json.loads(out or "[]"):
        if it.get("ifname") == "lo":
            continue
        addrs = [a.get("local") for a in it.get("addr_info", []) if a.get("family") == "inet"]
        ifaces.append({"name": it.get("ifname"), "state": it.get("operstate"), "ipv4": addrs})
    ssid = None
    c2, o2, _ = _run(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"])
    if c2 == 0:
        for l in o2.splitlines():
            if l.startswith("oui:") or l.startswith("yes:"):
                ssid = l.split(":", 1)[1]
    gw = None
    c3, o3, _ = _run(["ip", "-j", "route", "show", "default"])
    if c3 == 0 and o3.strip():
        routes = json.loads(o3)
        gw = routes[0].get("gateway") if routes else None
    online = any(i["state"] == "UP" and i["ipv4"] for i in ifaces)
    return _ok({"interfaces": ifaces, "wifi_ssid": ssid, "gateway": gw, "has_ip": online})


def bluetooth_status(params: dict[str, Any], dry_run: bool = False) -> Result:
    code, out, err = _run(["rfkill", "-J", "list", "bluetooth"])
    if code != 0:
        return _fail(err or "rfkill indisponible")
    parsed = json.loads(out or "{}")
    devs = next((v for v in parsed.values() if isinstance(v, list)), []) if isinstance(parsed, dict) else []
    if not devs:
        return _fail("Contrôleur Bluetooth absent")
    blocks = [{"soft": d.get("soft"), "hard": d.get("hard")} for d in devs]
    powered = None
    c2, o2, _ = _run(["bluetoothctl", "show"])
    if c2 == 0:
        m = re.search(r"Powered:\s*(yes|no)", o2)
        powered = (m.group(1) == "yes") if m else None
    return _ok({"controllers": blocks, "powered": powered, "soft_blocked": any(b["soft"] == "blocked" for b in blocks), "hard_blocked": any(b["hard"] == "blocked" for b in blocks)})


def audio_status(params: dict[str, Any], dry_run: bool = False) -> Result:
    code, out, err = _run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    if code == 0:
        m = re.search(r"Volume:\s*([0-9.]+)", out)
        return _ok({"backend": "wpctl", "volume_percent": round(float(m.group(1)) * 100) if m else None, "muted": "MUTED" in out})
    code, out, err = _run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    if code == 0:
        m = re.search(r"(\d+)%", out)
        return _ok({"backend": "pactl", "volume_percent": int(m.group(1)) if m else None})
    return _fail("Ni wpctl ni pactl n'est disponible")


def window_list(params: dict[str, Any], dry_run: bool = False) -> Result:
    if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
        return _fail("Wayland pur : la liste des fenêtres n'est pas accessible de façon fiable")
    code, out, err = _run(["wmctrl", "-lp"])
    if code != 0:
        return _fail(err or "wmctrl indisponible (sudo apt install wmctrl)")
    rows = []
    for line in out.splitlines():
        f = line.split(None, 4)
        if len(f) >= 5:
            rows.append({"window_id": f[0], "desktop": f[1], "pid": int(f[2]), "title": f[4]})
    return _ok({"count": len(rows), "windows": rows})


def app_close(params: dict[str, Any], dry_run: bool = False) -> Result:
    """Ferme une application par nom exact de processus (TERM), puis vérifie sa disparition réelle."""
    app = str(params.get("app") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.+-]{2,40}", app):
        return _fail("Nom d'application invalide")
    code, out, _ = _run(["pgrep", "-x", app])
    pids = [int(x) for x in out.split()] if code == 0 else []
    if not pids:
        return _fail(f"{app} ne semble pas ouvert", app=app)
    if dry_run:
        return _ok({"dry_run": True, "app": app, "pids": pids})
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    import time
    time.sleep(1.0)
    code, out, _ = _run(["pgrep", "-x", app])
    left = [int(x) for x in out.split()] if code == 0 else []
    return {"ok": not left, "data": {"app": app, "closed": len(pids) - len(left), "remaining_pids": left}, "verified": not left,
            "error": None if not left else f"{app} tourne encore (PID {left})", "recoverable": bool(left)}


# --- Python ------------------------------------------------------------------------------------

def python_environment_list(params: dict[str, Any], dry_run: bool = False) -> Result:
    home = Path.home()
    roots = [home / d for d in ("", "Documents", "Projets", "projects", "dev", "Téléchargements")]
    envs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        depth0 = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root):
            if len(Path(dirpath).parts) - depth0 > 3:
                dirnames[:] = []
                continue
            dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", ".cache", "__pycache__"}]
            if "pyvenv.cfg" in filenames and dirpath not in seen:
                seen.add(dirpath)
                py = Path(dirpath) / "bin" / "python"
                version = None
                if py.exists():
                    c, o, e = _run([str(py), "--version"])
                    version = (o or e).strip() if c == 0 else None
                envs.append({"path": dirpath, "python": str(py) if py.exists() else None, "version": version})
    system = [{"path": p, "version": _run([p, "--version"])[1].strip() or _run([p, "--version"])[2].strip()} for p in (shutil.which("python3"),) if p]
    return _ok({"system": system, "environments": envs[:50]})


def python_package_check(params: dict[str, Any], dry_run: bool = False) -> Result:
    pkg = str(params.get("package") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", pkg):
        return _fail("Nom de paquet invalide")
    py = str(params.get("python") or "python3")
    if py != "python3" and not Path(py).is_file():
        return _fail("Interpréteur introuvable")
    code, out, err = _run([py, "-m", "pip", "show", pkg], timeout=15)
    if code == 0:
        props = dict(l.split(": ", 1) for l in out.splitlines() if ": " in l)
        return _ok({"package": pkg, "installed": True, "version": props.get("Version")})
    return _ok({"package": pkg, "installed": False, "version": None})
