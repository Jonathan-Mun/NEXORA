"""Enveloppe commune des messages et validation par les schémas de protocols/."""
import json
import uuid
from datetime import datetime, timezone
from functools import lru_cache

from jsonschema import Draft202012Validator, FormatChecker

from pilote.config import ROOT


@lru_cache(maxsize=None)
def _validator(kind: str) -> Draft202012Validator:
    schema = json.loads((ROOT / "protocols" / f"{kind}.schema.json").read_text(encoding="utf-8"))
    return Draft202012Validator(schema, format_checker=FormatChecker())


def validate(kind: str, obj: dict) -> None:
    """kind = 'messages' | 'task' | 'events'. Lève ValueError si invalide."""
    errors = sorted(_validator(kind).iter_errors(obj), key=lambda e: list(e.path))
    if errors:
        raise ValueError("; ".join(f"{'/'.join(map(str, e.path)) or '.'}: {e.message}" for e in errors))


def make_message(source: str, type_: str, payload: dict, conversation_id: str,
                 segment_id: str | None = None, task_id: str | None = None,
                 correlation_id: str | None = None) -> dict:
    msg = {
        "version": 1,
        "message_id": str(uuid.uuid4()),
        "conversation_id": conversation_id,
        "segment_id": segment_id,
        "task_id": task_id,
        "source": source,
        "type": type_,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "payload": payload,
        "correlation_id": correlation_id,
    }
    validate("messages", msg)
    return msg
