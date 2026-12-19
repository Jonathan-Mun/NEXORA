"""Client pour toute API au format OpenAI (Groq, Gemini, OpenRouter...)."""
import time

import httpx

from pilote.gateway.base import GatewayError, LLMRequest, LLMResponse


class OpenAICompatibleProvider:
    def __init__(self, name: str, base_url: str, api_key: str, model: str,
                 timeout: float = 15.0, client: httpx.Client | None = None):
        self.name, self.model = name, model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self._key = api_key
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
        t0 = time.perf_counter()
        try:
            r = self._client.post(self.url, json=body,
                                  headers={"Authorization": f"Bearer {self._key}"})
        except httpx.TimeoutException as e:
            raise GatewayError(f"{self.name}: délai dépassé") from e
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
