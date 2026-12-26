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

    def clear_api_key(self) -> None:
        """Forget the in-memory credential without changing provider metadata."""
        self.api_key = ""
        self.last_error = None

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
        except error.HTTPError as exc:
            code = None
            try:
                error_payload = json.loads(exc.read().decode("utf-8"))
                details = error_payload.get("error", {}) if isinstance(error_payload, dict) else {}
                code = details.get("code") if isinstance(details, dict) else None
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
            if exc.code in {401, 403} or code in {"invalid_api_key", "authentication_error"}:
                self.last_error = "外部模型服务密钥错误"
            elif code in {"model_not_found", "model_not_available"}:
                self.last_error = "外部模型服务模型不存在"
            elif code in {"invalid_endpoint", "invalid_api_endpoint"}:
                self.last_error = "外部模型服务地址错误"
            elif exc.code == 404:
                self.last_error = "外部模型服务地址错误或模型不存在"
            elif exc.code == 429 or code in {"insufficient_quota", "rate_limit_exceeded"}:
                self.last_error = "外部模型服务额度不足或请求过频"
            elif exc.code >= 500:
                self.last_error = "外部模型服务暂时不可用"
            else:
                self.last_error = f"外部模型服务请求被拒绝（HTTP {exc.code}）"
            raise ProviderNotConfigured(self.last_error) from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            self.last_error = "\u5916\u90e8\u6a21\u578b\u670d\u52a1\u8fd4\u56de\u4e86\u65e0\u6cd5\u8bc6\u522b\u7684\u7ed3\u679c"
            raise ProviderNotConfigured(self.last_error) from exc
        except (OSError, error.URLError) as exc:
            reason = getattr(exc, "reason", None)
            if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
                self.last_error = "外部模型服务请求超时"
            else:
                self.last_error = "外部模型服务网络连接失败"
            raise ProviderNotConfigured(self.last_error) from exc
        try:
            content = result["choices"][0]["message"].get("content")
            if not isinstance(content, str) or not content.strip():
                raise KeyError("content")
            self.last_error = None
            return content.strip()
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            self.last_error = "\u5916\u90e8\u6a21\u578b\u670d\u52a1\u8fd4\u56de\u4e86\u65e0\u6cd5\u8bc6\u522b\u7684\u7ed3\u679c"
            raise ProviderNotConfigured(self.last_error) from exc
