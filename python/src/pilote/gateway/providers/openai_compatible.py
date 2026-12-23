"""Client pour toute API au format OpenAI (Groq, Gemini, OpenRouter...)."""
import time

import httpx

from pilote.gateway.base import GatewayError, LLMRequest, LLMResponse


class OpenAICompatibleProvider:
    def __init__(self, name: str, base_url: str, api_key: str, model: str,
                 timeout: float = 15.0, client: httpx.Client | None = None,
                 extra: dict | None = None):
        self.name, self.model = name, model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self._key = api_key
        self.extra = dict(extra or {})
        self._client = client or httpx.Client(timeout=timeout)

    def complete(self, req: LLMRequest) -> LLMResponse:
        body = {
            "model": self.model,
            "messages": req.messages,
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
        }
        if req.json_mode:
            body["response_format"] = {"type": "json_object"}
        body.update(self.extra)
        t0 = time.perf_counter()
        for attempt in (1, 2):
            try:
                r = self._client.post(self.url, json=body,
                                      headers={"Authorization": f"Bearer {self._key}"})
                break
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                # La requête n'est pas partie : un second essai est sans risque.
                if attempt == 2:
                    raise GatewayError(f"{self.name}: connexion impossible ({type(e).__name__})") from e
                time.sleep(0.5)
            except httpx.TimeoutException as e:
                raise GatewayError(f"{self.name}: délai dépassé") from e
            except httpx.HTTPError as e:
                raise GatewayError(f"{self.name}: erreur réseau ({type(e).__name__})") from e

        if r.status_code == 400 and req.json_mode and "response_format" in body:
            # Certains modèles échouent en « mode JSON » strict (JSON invalide, appel d'outil) : nouvel essai libre.
            # L'extraction et la validation du JSON se font localement, côté agent.
            body.pop("response_format")
            try:
                r = self._client.post(self.url, json=body, headers={"Authorization": f"Bearer {self._key}"})
            except httpx.HTTPError as e:
                raise GatewayError(f"{self.name}: erreur réseau ({type(e).__name__})") from e
        if r.status_code == 400 and "tool" in (r.text or "").lower():
            retry_body = dict(body)
            retry_body["messages"] = [
                *body["messages"],
                {"role": "system", "content": "Réponds uniquement en texte brut ou JSON. N'appelle aucun outil ni fonction."},
            ]
            retry_body["temperature"] = 0.0
            try:
                r = self._client.post(self.url, json=retry_body, headers={"Authorization": f"Bearer {self._key}"})
            except httpx.HTTPError as e:
                raise GatewayError(f"{self.name}: erreur réseau ({type(e).__name__})") from e
        if r.status_code == 429:
            try:
                wait = float(r.headers.get("retry-after", "30"))
            except ValueError:
                wait = 30.0
            raise GatewayError(f"{self.name}: quota atteint (429)", retry_after=wait)
        if r.status_code >= 400:
            # La clé n'est jamais incluse dans le message ; le corps est tronqué.
            raise GatewayError(f"{self.name}: HTTP {r.status_code} {r.text[:200]!r}")
        try:
            text = r.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise GatewayError(f"{self.name}: réponse invalide") from e
        if not isinstance(text, str) or not text.strip():
            raise GatewayError(f"{self.name}: réponse vide")
        return LLMResponse(text=text, provider=self.name, model=self.model,
                           latency_ms=int((time.perf_counter() - t0) * 1000))
