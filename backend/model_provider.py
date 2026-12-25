"""Provider-neutral remote chat adapter.

The first adapter uses the common OpenAI-compatible chat-completions shape.
Provider-specific adapters can be added later without changing the frontend API.
"""

from __future__ import annotations

import json
import os
from urllib import error, request


class ProviderNotConfigured(RuntimeError):
    pass


class ModelProvider:
    def __init__(self, *, base_url: str | None = None, model: str | None = None,
                 api_key: str | None = None, name: str | None = None,
                 protocol: str | None = None):
        self.base_url = (base_url or os.environ.get("MODEL_PROVIDER_BASE_URL", "")).strip().rstrip("/")
        self.api_key = (api_key if api_key is not None else os.environ.get("MODEL_PROVIDER_API_KEY", "")).strip()
        self.model = (model or os.environ.get("MODEL_PROVIDER_MODEL", "")).strip()
        self.protocol = (protocol or os.environ.get("MODEL_PROVIDER_PROTOCOL", "openai_compatible")).strip()
        self.name = (name or os.environ.get("MODEL_PROVIDER_NAME", "外部模型服务")).strip() or "外部模型服务"
        self.timeout = float(os.environ.get("MODEL_PROVIDER_TIMEOUT", "1800"))
        self.last_error: str | None = None

    def status(self) -> dict:
        configured = bool(self.base_url and self.api_key and self.model)
        return {
            "configured": configured,
            "connected": None,
            "provider": self.name,
            "protocol": self.protocol,
            "model": self.model or None,
            "base_url": self.base_url or None,
            "error": self.last_error,
        }

    def _check(self) -> None:
        if self.protocol != "openai_compatible":
            raise ProviderNotConfigured("当前只支持 OpenAI 兼容协议，后续可增加供应商适配器")
        if not self.base_url or not self.api_key or not self.model:
            raise ProviderNotConfigured(
                "尚未配置模型服务。请设置 MODEL_PROVIDER_BASE_URL、MODEL_PROVIDER_API_KEY 和 MODEL_PROVIDER_MODEL"
            )

    def chat(self, messages: list[dict], *, max_tokens: int = 1200) -> str:
        self._check()
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.25,
            "top_p": 0.9,
            "max_tokens": max(64, min(int(max_tokens), 4096)),
            "stream": False,
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = request.Request(
            self.base_url + "/chat/completions",
            data=body,
            headers={
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except (OSError, error.URLError, json.JSONDecodeError) as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
                self.last_error = "外部模型服务请求超时"
            else:
                self.last_error = "外部模型服务请求失败"
            raise ProviderNotConfigured(self.last_error) from exc
        try:
            content = result["choices"][0]["message"].get("content")
            if not isinstance(content, str) or not content.strip():
                raise KeyError("content")
            self.last_error = None
            return content.strip()
        except (KeyError, IndexError, TypeError) as exc:
            self.last_error = "外部模型服务返回了无法识别的结果"
            raise ProviderNotConfigured(self.last_error) from exc
