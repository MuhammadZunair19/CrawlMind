"""Ollama native API adapter with local model verification and bounded transport."""

import asyncio
import json
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, ValidationError

from crawlmind.ai.policy import APPROVED_HOSTS, internal_address, validate_model_name
from crawlmind.ai.provider import AIError, AIUsage, GenerationRequest, LocalModel
from crawlmind.config import Settings
from crawlmind.scraping.errors import UnsafeUrlError
from crawlmind.scraping.security import system_resolver


class _ChatMessage(BaseModel):
    content: str = Field(max_length=100_000)


class _ChatResponse(BaseModel):
    done: bool
    done_reason: str | None = None
    message: _ChatMessage
    prompt_eval_count: int | None = Field(default=None, ge=0)
    eval_count: int | None = Field(default=None, ge=0)
    load_duration: int | None = Field(default=None, ge=0)
    total_duration: int | None = Field(default=None, ge=0)


class OllamaProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient) -> None:
        self.settings = settings
        self.client = client
        self.usage = AIUsage()
        self._verified: LocalModel | None = None

    @property
    def model(self) -> LocalModel | None:
        return self._verified

    async def _request(
        self, method: str, path: str, *, body: dict[str, Any] | None = None, seconds: float
    ) -> dict[str, Any]:
        origin = urlsplit(self.settings.ollama_base_url)
        endpoint = self.settings.ollama_base_url + path
        headers: dict[str, str] = {"Accept-Encoding": "identity"}
        extensions: dict[str, Any] = {}
        try:
            async with asyncio.timeout(seconds):
                if origin.hostname in APPROVED_HOSTS:
                    assert origin.hostname is not None
                    addresses = await system_resolver(
                        origin.hostname, origin.port or (443 if origin.scheme == "https" else 80)
                    )
                    if not addresses or not all(internal_address(ip) for ip in addresses):
                        raise AIError("ai_endpoint_rejected", "Ollama origin must resolve locally")
                    address = min(addresses, key=lambda ip: (":" in ip, ip))
                    host = f"[{address}]" if ":" in address else address
                    port_suffix = f":{origin.port}" if origin.port is not None else ""
                    endpoint = f"{origin.scheme}://{host}{port_suffix}{path}"
                    headers["Host"] = origin.netloc
                    extensions["sni_hostname"] = origin.hostname
                async with self.client.stream(
                    method,
                    endpoint,
                    json=body,
                    headers=headers,
                    extensions=extensions,
                    follow_redirects=False,
                ) as response:
                    if response.status_code == 404:
                        raise AIError(
                            "ai_model_unavailable", "Configured local model is unavailable"
                        )
                    if response.status_code >= 500 or response.status_code == 429:
                        raise AIError(
                            "ai_unavailable", "Local Ollama is unavailable", retryable=True
                        )
                    if not response.is_success:
                        raise AIError("ai_provider_rejected", "Ollama rejected the request")
                    payload = bytearray()
                    async for chunk in response.aiter_bytes(chunk_size=16384):
                        payload.extend(chunk)
                        if len(payload) > 512_000:
                            raise AIError(
                                "ai_response_invalid", "Ollama response exceeded its limit"
                            )
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise AIError("ai_timeout", "Local inference timed out", retryable=True) from exc
        except (httpx.RequestError, OSError, UnsafeUrlError) as exc:
            raise AIError("ai_unavailable", "Local Ollama is unavailable", retryable=True) from exc
        except ValueError as exc:
            raise AIError("ai_endpoint_rejected", "Ollama origin could not be verified") from exc
        try:
            parsed = json.loads(payload)
        except (ValueError, RecursionError) as exc:
            raise AIError("ai_response_invalid", "Ollama returned an invalid response") from exc
        if not isinstance(parsed, dict):
            raise AIError("ai_response_invalid", "Ollama returned an invalid response")
        return dict(parsed)

    async def inspect(self) -> LocalModel:
        if self._verified is not None:
            return self._verified
        name = validate_model_name(self.settings.ollama_model)
        tags = await self._request("GET", "/api/tags", seconds=3)
        local_name = name if ":" in name else f"{name}:latest"
        models = tags.get("models")
        model = (
            next(
                (m for m in models if isinstance(m, dict) and m.get("name") in {name, local_name}),
                None,
            )
            if isinstance(models, list)
            else None
        )
        if model is None or model.get("remote_host") or model.get("remote_model"):
            raise AIError("ai_model_unavailable", "Configured local model is unavailable")
        details = await self._request("POST", "/api/show", body={"model": name}, seconds=3)
        if details.get("remote_host") or details.get("remote_model"):
            raise AIError("ai_model_unavailable", "Remote Ollama models are forbidden")
        capabilities = details.get("capabilities", [])
        if not isinstance(capabilities, list) or "completion" not in capabilities:
            raise AIError("ai_model_unsupported", "Configured model does not report completion")
        self._verified = LocalModel(
            name=name,
            capabilities=[c for c in capabilities if isinstance(c, str)],
            digest=model.get("digest") if isinstance(model.get("digest"), str) else None,
        )
        return self._verified

    async def generate(self, request: GenerationRequest) -> str:
        started = perf_counter()
        deadline = self.settings.ai_timeout_seconds
        model = await self.inspect()
        body: dict[str, Any] = {
            "model": model.name,
            "stream": False,
            "format": request.schema,
            "messages": [
                {"role": "system", "content": request.instructions},
                {"role": "user", "content": request.data},
            ],
            "options": {
                "temperature": self.settings.ai_temperature,
                "num_ctx": self.settings.ai_max_context_tokens,
                "num_predict": request.output_tokens,
            },
        }
        if "thinking" in model.capabilities:
            body["think"] = False
        for retry in range(self.settings.ai_max_retries + 1):
            remaining = deadline - (perf_counter() - started)
            if remaining <= 0:
                raise AIError("ai_timeout", "Local inference timed out")
            self.usage.calls += 1
            self.usage.retries += int(retry > 0)
            call_started = perf_counter()
            try:
                raw = await self._request("POST", "/api/chat", body=body, seconds=remaining)
            except AIError as exc:
                if not exc.retryable or self.usage.retries >= self.settings.ai_max_retries:
                    raise
                await asyncio.sleep(min(2**retry, max(0, deadline - (perf_counter() - started))))
                continue
            finally:
                self.usage.inference_ms += int((perf_counter() - call_started) * 1000)
            try:
                parsed = _ChatResponse.model_validate(raw)
            except ValidationError as exc:
                raise AIError(
                    "ai_response_invalid", "Ollama returned an invalid chat result"
                ) from exc
            if not parsed.done or parsed.done_reason == "length":
                raise AIError(
                    "ai_response_incomplete", "Model output exceeded its completion budget"
                )
            self.usage.completed_calls += 1
            if parsed.prompt_eval_count is not None:
                self.usage.input_tokens = (self.usage.input_tokens or 0) + parsed.prompt_eval_count
            if parsed.eval_count is not None:
                self.usage.output_tokens = (self.usage.output_tokens or 0) + parsed.eval_count
            if parsed.load_duration is not None:
                self.usage.model_load_ms = (
                    self.usage.model_load_ms or 0
                ) + parsed.load_duration / 1e6
            if parsed.total_duration is not None:
                self.usage.provider_total_ms = (
                    self.usage.provider_total_ms or 0
                ) + parsed.total_duration / 1e6
            return parsed.message.content
        raise AssertionError("generation attempts exhausted")
