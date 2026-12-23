"""Opérations fichiers confinées au dossier personnel."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any


def _safe_home_path(raw: str) -> Path:
    home = Path.home().resolve()
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = home / p
    resolved = p.resolve()
    resolved.relative_to(home)
    for forbidden in (".ssh", ".gnupg", ".aws", ".env"):
        if forbidden in resolved.parts:
            raise PermissionError(f"Accès interdit à {forbidden}")
    return resolved


def verify_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    raw = str(params.get("path") or "").strip()
    if not raw:
        return {"ok": False, "data": {}, "verified": False, "error": "Chemin manquant", "recoverable": False}
    p = Path(os.path.expanduser(raw))
    exists = p.is_file()
    size = p.stat().st_size if exists else 0
    ok = exists and size > 0
    return {
        "ok": ok,
        "data": {"path": str(p), "exists": exists, "size_bytes": size},
        "verified": ok,
        "error": None if ok else ("Fichier vide" if exists else "Fichier introuvable"),
        "recoverable": False,
    }


def read_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        p = _safe_home_path(str(params.get("path") or ""))
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    if not p.is_file():
        return {"ok": False, "data": {}, "verified": False, "error": f"Introuvable : {p}", "recoverable": False}
    text = p.read_text(encoding="utf-8", errors="replace")[:12000]
    return {"ok": True, "data": {"path": str(p), "content": text, "chars": len(text)}, "verified": True, "error": None, "recoverable": False}


def write_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        p = _safe_home_path(str(params.get("path") or ""))
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    content = str(params.get("content") or "")
    mode = str(params.get("mode") or "overwrite")
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "path": str(p), "bytes": len(content.encode())}, "verified": True, "error": None, "recoverable": False}
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a" if mode == "append" else "w", encoding="utf-8") as f:
        f.write(content)
    return {"ok": True, "data": {"path": str(p), "exists": p.is_file(), "size_bytes": p.stat().st_size}, "verified": p.is_file(), "error": None, "recoverable": False}


def move_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        src = _safe_home_path(str(params.get("src") or ""))
        dst = _safe_home_path(str(params.get("dst") or ""))
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    if not src.exists():
        return {"ok": False, "data": {}, "verified": False, "error": f"Source introuvable : {src}", "recoverable": False}
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "src": str(src), "dst": str(dst)}, "verified": True, "error": None, "recoverable": False}
    dst.parent.mkdir(parents=True, exist_ok=True)
    final = shutil.move(str(src), str(dst))
    return {"ok": True, "data": {"path": str(final), "exists": Path(final).exists()}, "verified": Path(final).exists(), "error": None, "recoverable": False}


def _trash_one_freedesktop(src: Path) -> Path:
    from datetime import datetime
    from urllib.parse import quote

    trash_root = Path.home() / ".local" / "share" / "Trash"
    files_dir = trash_root / "files"
    info_dir = trash_root / "info"
    files_dir.mkdir(parents=True, exist_ok=True)
    info_dir.mkdir(parents=True, exist_ok=True)

    dest = files_dir / src.name
    stem, suffix = src.stem, src.suffix
    idx = 1
    while dest.exists() or (info_dir / f"{dest.name}.trashinfo").exists():
        dest = files_dir / f"{stem}_{idx}{suffix}"
        idx += 1

    shutil.move(str(src), str(dest))
    del_date = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    info_txt = f"[Trash Info]\nPath={quote(str(src))}\nDeletionDate={del_date}\n"
    (info_dir / f"{dest.name}.trashinfo").write_text(info_txt, encoding="utf-8")
    return dest


def trash_files(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Déplace un ou plusieurs fichiers sous $HOME vers la corbeille (réversible, vérifié)."""
    import subprocess

    raw_items: list[Any] = []
    if isinstance(params.get("items"), list):
        raw_items.extend(params["items"])
    if isinstance(params.get("paths"), list):
        raw_items.extend(params["paths"])
    if params.get("path"):
        raw_items.append(params["path"])

    candidates: list[str] = []
    for entry in raw_items:
        if isinstance(entry, dict) and entry.get("path"):
            candidates.append(str(entry["path"]).strip())
        elif isinstance(entry, str) and entry.strip():
            if entry.strip().startswith("$"):
                return {"ok": False, "data": {}, "verified": False, "error": f"Référence non résolue : {entry}", "recoverable": False}
            candidates.append(entry.strip())

    unique_paths = list(dict.fromkeys(candidates))
    if not unique_paths:
        return {"ok": False, "data": {}, "verified": False, "error": "Aucun fichier fourni pour la corbeille", "recoverable": False}

    safe_paths: list[Path] = []
    for raw in unique_paths:
        try:
            sp = _safe_home_path(raw)
        except Exception as exc:
            return {"ok": False, "data": {}, "verified": False, "error": f"Chemin refusé ({raw}) : {exc}", "recoverable": False}
        if not sp.exists():
            continue
        safe_paths.append(sp)

    if not safe_paths:
        return {"ok": False, "data": {}, "verified": False, "error": "Aucun des fichiers indiqués n'existe", "recoverable": False}

    if dry_run:
        return {
            "ok": True,
            "data": {"dry_run": True, "trashed_paths": [str(x) for x in safe_paths], "count": len(safe_paths)},
            "verified": True,
            "error": None,
            "recoverable": False,
        }

    gio = shutil.which("gio")
    trashed: list[str] = []
    errors: list[str] = []
    for sp in safe_paths:
        try:
            if gio:
                proc = subprocess.run([gio, "trash", str(sp)], capture_output=True, text=True, timeout=10)
                if proc.returncode == 0 and not sp.exists():
                    trashed.append(str(sp))
                    continue
            _trash_one_freedesktop(sp)
            if not sp.exists():
                trashed.append(str(sp))
            else:
                errors.append(f"Toujours présent : {sp}")
        except Exception as exc:
            errors.append(f"{sp.name}: {str(exc)[:120]}")

    ok = len(trashed) > 0 and not errors
    return {
        "ok": ok,
        "data": {"trashed_paths": trashed, "count": len(trashed), "errors": errors},
        "verified": len(trashed) > 0 and all(not Path(t).exists() for t in trashed),
        "error": None if ok else (" ; ".join(errors) or "Échec du déplacement vers la corbeille"),
        "recoverable": False,
    }


def move_files(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Déplace un lot de fichiers sous $HOME dans un dossier cible (créé si besoin, sans écraser)."""
    raw_dst_dir = str(params.get("dst_dir") or params.get("destination") or params.get("directory") or "").strip()
    if not raw_dst_dir:
        return {"ok": False, "data": {}, "verified": False, "error": "Dossier destination (dst_dir) manquant", "recoverable": False}
    try:
        dst_dir = _safe_home_path(raw_dst_dir)
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": f"Destination refusée ({raw_dst_dir}) : {exc}", "recoverable": False}

    raw_items: list[Any] = []
    if isinstance(params.get("items"), list):
        raw_items.extend(params["items"])
    if isinstance(params.get("paths"), list):
        raw_items.extend(params["paths"])
    if params.get("src"):
        raw_items.append(params["src"])

    candidates: list[str] = []
    for entry in raw_items:
        if isinstance(entry, dict) and entry.get("path"):
            candidates.append(str(entry["path"]).strip())
        elif isinstance(entry, str) and entry.strip():
            if entry.strip().startswith("$"):
                return {"ok": False, "data": {}, "verified": False, "error": f"Référence non résolue : {entry}", "recoverable": False}
            candidates.append(entry.strip())

    unique_paths = list(dict.fromkeys(candidates))
    if not unique_paths:
        return {"ok": False, "data": {}, "verified": False, "error": "Aucun fichier fourni à déplacer", "recoverable": False}

    safe_sources: list[Path] = []
    skipped_already = 0
    for raw in unique_paths:
        try:
            sp = _safe_home_path(raw)
        except Exception as exc:
            return {"ok": False, "data": {}, "verified": False, "error": f"Source refusée ({raw}) : {exc}", "recoverable": False}
        if not sp.is_file():
            continue
        try:
            sp.relative_to(dst_dir)
            skipped_already += 1
            continue
        except ValueError:
            pass
        safe_sources.append(sp)

    if not safe_sources:
        if skipped_already > 0:
            return {
                "ok": True,
                "data": {"dst_dir": str(dst_dir), "moved_paths": [], "count": 0, "skipped_already": skipped_already},
                "verified": True,
                "error": None,
                "recoverable": False,
            }
        return {"ok": False, "data": {}, "verified": False, "error": "Aucun fichier source existant à déplacer", "recoverable": False}

    if dry_run:
        return {
            "ok": True,
            "data": {"dry_run": True, "dst_dir": str(dst_dir), "moved_paths": [str(x) for x in safe_sources], "count": len(safe_sources)},
            "verified": True,
            "error": None,
            "recoverable": False,
        }

    dst_dir.mkdir(parents=True, exist_ok=True)
    moved: list[str] = []
    errors: list[str] = []
    for sp in safe_sources:
        target = dst_dir / sp.name
        if target.exists():
            idx = 1
            while (dst_dir / f"{sp.stem}_{idx}{sp.suffix}").exists():
                idx += 1
            target = dst_dir / f"{sp.stem}_{idx}{sp.suffix}"
        try:
            final = Path(shutil.move(str(sp), str(target)))
            if final.is_file():
                moved.append(str(final))
            else:
                errors.append(f"Déplacement non vérifié : {sp.name}")
        except Exception as exc:
            errors.append(f"{sp.name}: {str(exc)[:120]}")

    ok = len(moved) > 0 and not errors
    return {
        "ok": ok,
        "data": {
            "dst_dir": str(dst_dir),
            "moved_paths": moved,
            "count": len(moved),
            "skipped_already": skipped_already,
            "errors": errors,
        },
        "verified": len(moved) > 0 and all(Path(m).is_file() for m in moved),
        "error": None if ok else (" ; ".join(errors) or "Échec du regroupement"),
        "recoverable": False,
    }


def restore_trash(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Restaure les fichiers de la corbeille Freedesktop vers leur chemin d'origine (vérifié)."""
    from urllib.parse import unquote

    pattern = str(params.get("pattern") or "").strip().lower()
    trash_root = Path.home() / ".local" / "share" / "Trash"
    files_dir = trash_root / "files"
    info_dir = trash_root / "info"
    if not info_dir.is_dir() or not files_dir.is_dir():
        return {"ok": True, "data": {"restored_paths": [], "count": 0, "skipped_existing": 0}, "verified": True, "error": None, "recoverable": False}

    plan: list[tuple[Path, Path, Path]] = []
    for info_file in sorted(info_dir.glob("*.trashinfo")):
        name = info_file.name[: -len(".trashinfo")]
        src = files_dir / name
        if not src.exists():
            continue
        orig_raw = ""
        try:
            for line in info_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("Path="):
                    orig_raw = unquote(line[len("Path="):].strip())
                    break
        except OSError:
            continue
        if not orig_raw:
            continue
        if pattern and pattern not in Path(orig_raw).name.lower() and pattern not in name.lower():
            continue
        try:
            dst = _safe_home_path(orig_raw)
        except Exception:
            continue
        plan.append((src, dst, info_file))

    if dry_run:
        return {
            "ok": True,
            "data": {"dry_run": True, "restored_paths": [str(dst) for _, dst, _ in plan], "count": len(plan)},
            "verified": True,
            "error": None,
            "recoverable": False,
        }

    restored: list[str] = []
    skipped_existing = 0
    errors: list[str] = []
    for src, dst, info_file in plan:
        if dst.exists():
            skipped_existing += 1
            continue
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            if dst.exists():
                info_file.unlink(missing_ok=True)
                restored.append(str(dst))
            else:
                errors.append(f"Restauration non vérifiée : {dst}")
        except Exception as exc:
            errors.append(f"{src.name}: {str(exc)[:120]}")

    ok = not errors
    return {
        "ok": ok,
        "data": {
            "restored_paths": restored,
            "count": len(restored),
            "skipped_existing": skipped_existing,
            "errors": errors,
        },
        "verified": ok and all(Path(r).exists() for r in restored),
        "error": None if ok else " ; ".join(errors),
        "recoverable": False,
    }
