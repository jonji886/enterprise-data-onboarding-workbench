from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

DEFAULT_BASE_URLS = {
    "deepseek": "https://api.deepseek.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
}

DEFAULT_MODELS = {"deepseek": "deepseek-chat", "qwen": "qwen-plus"}


class ProviderError(Exception):
    def __init__(self, message: str, retryable: bool = False, status_code: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


@dataclass
class ChatResult:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int


class OpenAICompatibleProvider:
    """Minimal OpenAI-compatible chat client (DeepSeek / Qwen compatible mode)."""

    def __init__(self, name: str, api_key: str, base_url: str, model: str, timeout: float, max_retries: int):
        self.name = name
        self.api_key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URLS.get(name, "")).rstrip("/")
        self.model = model or DEFAULT_MODELS.get(name, "")
        self.timeout = timeout
        self.max_retries = max_retries

    def _payload(self, system: str, user: str, max_tokens: int, temperature: float) -> dict:
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "stream": False,
        }

    def chat(self, system: str, user: str, *, max_tokens: int = 700, temperature: float = 0.0) -> ChatResult:
        if not self.base_url:
            raise ProviderError("AI base_url 未配置")
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        last_error: Exception | None = None
        started = time.perf_counter()
        for attempt in range(self.max_retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(
                        f"{self.base_url}/chat/completions",
                        json=self._payload(system, user, max_tokens, temperature),
                        headers=headers,
                    )
                if resp.status_code >= 500 or resp.status_code == 429:
                    last_error = ProviderError(f"AI 服务返回 {resp.status_code}", retryable=True, status_code=resp.status_code)
                elif resp.status_code >= 400:
                    raise ProviderError(f"AI 请求失败 {resp.status_code}: {resp.text[:200]}", status_code=resp.status_code)
                else:
                    body = resp.json()
                    choices = body.get("choices") or []
                    if not choices:
                        raise ProviderError("AI 响应缺少 choices")
                    usage = body.get("usage") or {}
                    return ChatResult(
                        text=choices[0]["message"]["content"] or "",
                        model=body.get("model") or self.model,
                        prompt_tokens=int(usage.get("prompt_tokens") or 0),
                        completion_tokens=int(usage.get("completion_tokens") or 0),
                        latency_ms=int((time.perf_counter() - started) * 1000),
                    )
            except httpx.TimeoutException as exc:
                last_error = ProviderError(f"AI 请求超时（{self.timeout}s）", retryable=True)
                last_error.__cause__ = exc
            except httpx.HTTPError as exc:
                last_error = ProviderError(f"AI 网络错误: {exc}", retryable=True)
            if attempt < self.max_retries:
                time.sleep(2**attempt)
        raise last_error or ProviderError("AI 调用失败")
