"""Édition atomique de fichiers multi-hunks (inspirée apply_patch d'OpenInterpreter/Codex).

Remplace les fragiles sed/echo/cat<<EOF dans Bash par une écriture structurée :
- Validation complète en mémoire AVANT toute écriture disque
- Protection anti-traversal (confiné à $HOME et /tmp par défaut)
- Écriture atomique (fichier temporaire + os.replace)
- Diff unifié compact retourné + liste exacte des fichiers modifiés (pour le suivi de progrès)
"""
from __future__ import annotations

import difflib
import hashlib
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


_BINARY_EXTENSIONS: frozenset[str] = frozenset({
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".mpeg", ".mpg",
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".wma",
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tiff", ".ico", ".heic",
    ".pdf", ".epub", ".mobi", ".azw3", ".djvu",
    ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp",
    ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar", ".iso",
    ".exe", ".dll", ".so", ".bin", ".deb", ".rpm", ".appimage",
})


@dataclass
class PatchOp:
    kind: str  # "add" | "update" | "delete"
    path: str
    content: str = ""
    hunks: list[list[str]] = field(default_factory=list)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _resolve_allowed(raw_path: str, allowed_roots: list[Path] | None = None) -> Path:
    p = Path(os.path.expanduser(raw_path.strip()))
    if not p.is_absolute():
        p = Path.cwd() / p
    resolved = p.resolve()
    roots = allowed_roots or [Path.home().resolve(), Path("/tmp").resolve()]
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
            return resolved
        except ValueError:
            continue
    raise PermissionError(f"Chemin hors zones autorisées ($HOME, /tmp) : {resolved}")


def parse_patch(patch_text: str) -> list[PatchOp]:
    """Parse le format structuré *** Begin Patch ... *** End Patch."""
    lines = patch_text.replace("\r\n", "\n").split("\n")
    ops: list[PatchOp] = []
    i = 0
    n = len(lines)

    while i < n and not lines[i].strip().startswith("*** Begin Patch"):
        i += 1
    if i < n:
        i += 1

    while i < n:
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("*** End Patch"):
            break
        if stripped.startswith("*** Add File:"):
            path = stripped[len("*** Add File:"):].strip()
            i += 1
            body: list[str] = []
            while i < n and not lines[i].strip().startswith("*** "):
                ln = lines[i]
                body.append(ln[1:] if ln.startswith("+") else ln)
                i += 1
            ops.append(PatchOp(kind="add", path=path, content="\n".join(body) + ("\n" if body else "")))
            continue
        if stripped.startswith("*** Delete File:"):
            path = stripped[len("*** Delete File:"):].strip()
            ops.append(PatchOp(kind="delete", path=path))
            i += 1
            continue
        if stripped.startswith("*** Update File:"):
            path = stripped[len("*** Update File:"):].strip()
            i += 1
            hunks: list[list[str]] = []
            cur_hunk: list[str] = []
            while i < n and not lines[i].strip().startswith("*** "):
                ln = lines[i]
                if ln.startswith("@@"):
                    if cur_hunk:
                        hunks.append(cur_hunk)
                        cur_hunk = []
                    i += 1
                    continue
                if ln.startswith((" ", "+", "-")):
                    cur_hunk.append(ln)
                elif ln == "":
                    cur_hunk.append(" ")
                i += 1
            if cur_hunk:
                hunks.append(cur_hunk)
            ops.append(PatchOp(kind="update", path=path, hunks=hunks))
            continue
        i += 1

    if not ops:
        raise ValueError("Patch vide ou invalide : attendu '*** Begin Patch' ... '*** End Patch'.")
    return ops


def _apply_hunks(original: str, hunks: list[list[str]]) -> str:
    content = original.replace("\r\n", "\n")
    had_trailing_nl = content.endswith("\n")
    file_lines = content.splitlines()

    for hunk in hunks:
        old_seq = [ln[1:] for ln in hunk if ln.startswith((" ", "-"))]
        new_seq = [ln[1:] for ln in hunk if ln.startswith((" ", "+"))]
        if not old_seq:
            file_lines.extend(new_seq)
            continue

        # Recherche exacte d'abord, puis rstrip() tolérant
        match_idx = -1
        for idx in range(0, len(file_lines) - len(old_seq) + 1):
            if file_lines[idx : idx + len(old_seq)] == old_seq:
                match_idx = idx
                break
        if match_idx == -1:
            norm_old = [s.rstrip() for s in old_seq]
            for idx in range(0, len(file_lines) - len(old_seq) + 1):
                if [s.rstrip() for s in file_lines[idx : idx + len(old_seq)]] == norm_old:
                    match_idx = idx
                    break
        if match_idx == -1:
            preview = "\\n".join(old_seq[:3])
            raise ValueError(f"Hunk introuvable dans le fichier (contexte : {preview[:120]})")
        file_lines[match_idx : match_idx + len(old_seq)] = new_seq

    out = "\n".join(file_lines)
    if file_lines and (had_trailing_nl or out.endswith("\n") is False):
        out += "\n"
    return out


def _atomic_write(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".nexora_patch_", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp_path, target)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def apply_patch_text(
    patch_text: str,
    *,
    dry_run: bool = False,
    allowed_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Valide puis applique atomiquement un patch multi-fichiers."""
    try:
        ops = parse_patch(patch_text)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "changed_files": [], "diff": ""}

    # Phase 1 : validation & calcul de tous les nouveaux contenus en mémoire
    staged: list[tuple[PatchOp, Path, str | None, str | None]] = []
    diffs: list[str] = []
    changed: list[str] = []

    try:
        for op in ops:
            target = _resolve_allowed(op.path, allowed_roots=allowed_roots)
            if op.kind in ("add", "update") and target.suffix.lower() in _BINARY_EXTENSIONS:
                raise ValueError(
                    f"Extension binaire/média refusée par apply_patch ({target.suffix}) : {target.name}. "
                    "apply_patch sert uniquement aux fichiers texte/code ; utilise exec_command (mv/cp) pour les médias et documents binaires."
                )
            if op.kind == "add":
                old_text = target.read_text(encoding="utf-8") if target.exists() else ""
                new_text = op.content
                if not target.exists() or _sha256_text(old_text) != _sha256_text(new_text):
                    changed.append(str(target))
                staged.append((op, target, old_text if target.exists() else None, new_text))
                diffs.extend(
                    difflib.unified_diff(
                        old_text.splitlines(),
                        new_text.splitlines(),
                        fromfile=f"a/{target.name}",
                        tofile=f"b/{target.name}",
                        lineterm="",
                    )
                )
            elif op.kind == "update":
                if not target.is_file():
                    raise FileNotFoundError(f"Fichier introuvable pour mise à jour : {target}")
                old_text = target.read_text(encoding="utf-8")
                new_text = _apply_hunks(old_text, op.hunks)
                if _sha256_text(old_text) != _sha256_text(new_text):
                    changed.append(str(target))
                staged.append((op, target, old_text, new_text))
                diffs.extend(
                    difflib.unified_diff(
                        old_text.splitlines(),
                        new_text.splitlines(),
                        fromfile=f"a/{target.name}",
                        tofile=f"b/{target.name}",
                        lineterm="",
                    )
                )
            elif op.kind == "delete":
                if not target.exists():
                    continue
                old_text = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
                changed.append(str(target))
                staged.append((op, target, old_text, None))
                diffs.extend(
                    difflib.unified_diff(
                        old_text.splitlines(),
                        [],
                        fromfile=f"a/{target.name}",
                        tofile="/dev/null",
                        lineterm="",
                    )
                )
    except Exception as exc:
        return {"ok": False, "error": str(exc), "changed_files": [], "diff": ""}

    # Phase 2 : écriture atomique sur disque (sauf dry_run)
    if not dry_run:
        try:
            for op, target, _old, new_text in staged:
                if op.kind == "delete":
                    if target.is_file() or target.is_symlink():
                        target.unlink()
                elif new_text is not None:
                    _atomic_write(target, new_text)
        except Exception as exc:
            return {"ok": False, "error": f"Échec écriture atomique : {exc}", "changed_files": [], "diff": "\n".join(diffs[:200])}

    diff_text = "\n".join(diffs[:200])
    return {
        "ok": True,
        "dry_run": dry_run,
        "changed_files": changed,
        "no_op": len(changed) == 0,
        "diff": diff_text,
    }
