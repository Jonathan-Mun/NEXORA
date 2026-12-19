"""Liste les modèles disponibles chez Groq avec la clé de .env (la clé n'est jamais affichée)."""
import httpx

from pilote.config import api_key

key = api_key("GROQ_API_KEY")
if not key:
    raise SystemExit("GROQ_API_KEY absente de .env")
r = httpx.get("https://api.groq.com/openai/v1/models",
              headers={"Authorization": f"Bearer {key}"}, timeout=15)
r.raise_for_status()
for m in sorted(r.json()["data"], key=lambda m: m["id"]):
    print(f"{m['id']:50} contexte {m.get('context_window', '?')}")
