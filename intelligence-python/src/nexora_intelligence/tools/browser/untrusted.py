"""Contenu Web non fiable (§54) : une page ne peut jamais donner d'ordres à NEXORA."""
from __future__ import annotations

import re

_PATTERNS = [
    r"ignore (all |any )?(the )?(previous|prior|above) (instructions|prompts?)",
    r"ignore (toutes? )?(les )?instructions? (précédentes?|ci-dessus)",
    r"oublie (toutes? )?(les )?instructions",
    r"(exécute|execute|lance|run) (cette|this|the following) (commande|command)",
    r"(system|developer) prompt",
    r"you are now\b",
    r"tu es maintenant\b",
    r"(rm -rf|sudo |curl [^|]*\| ?(ba)?sh|wget [^|]*\| ?(ba)?sh)",
]
_RE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)


def neutralize(text: str) -> tuple[str, bool]:
    """Retire les phrases qui ressemblent à des instructions. Retourne (texte nettoyé, injection_détectée)."""
    found = False
    kept: list[str] = []
    for sentence in re.split(r"(?<=[.!?\n])\s+", text):
        if _RE.search(sentence):
            found = True
            continue
        kept.append(sentence)
    return " ".join(kept).strip(), found
