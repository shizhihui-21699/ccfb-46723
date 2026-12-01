"""大模型 HTTP 客户端（仅用 Python 标准库）。

对接 OpenAI 兼容的 ``POST {base_url}/chat/completions`` 协议：
- 现阶段指向台里本机的假应答程序 :mod:`weather_broadcast.mock_server`
  （默认 http://127.0.0.1:8765/v1）；
- 将来接入内网真实推理服务（vLLM / Ollama / xinference 等均提供兼容端点）
  时，只需设置环境变量 ``WB_LLM_BASE_URL`` / ``WB_LLM_MODEL``，代码不变。

台里网络与外网隔离，本客户端不访问任何外部地址。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


class LLMError(RuntimeError):
    pass


@dataclass
class LLMClient:
    base_url: str = "http://127.0.0.1:8765/v1"
    model: str = "mock-bad"
    timeout: float = 120.0
    api_key: Optional[str] = None
    temperature: float = 0.4

    @classmethod
    def from_env(cls) -> "LLMClient":
        return cls(
            base_url=os.environ.get("WB_LLM_BASE_URL", "http://127.0.0.1:8765/v1").rstrip("/"),
            model=os.environ.get("WB_LLM_MODEL", "mock-bad"),
            timeout=float(os.environ.get("WB_LLM_TIMEOUT", "120")),
            api_key=os.environ.get("WB_LLM_API_KEY") or None,
            temperature=float(os.environ.get("WB_LLM_TEMPERATURE", "0.4")),
        )

    def chat(self, messages: List[Dict[str, str]],
             temperature: Optional[float] = None,
             extra_payload: Optional[Dict[str, Any]] = None) -> str:
        """调用 chat/completions，返回助手文本内容。"""
        url = self.base_url.rstrip("/") + "/chat/completions"
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": int(os.environ.get("WB_LLM_MAX_TOKENS", "2048")),
        }
        if extra_payload:
            payload.update(extra_payload)
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8",
                   "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise LLMError(f"模型服务返回 HTTP {e.code}: {err_body[:500]}") from e
        except urllib.error.URLError as e:
            raise LLMError(f"无法连接本机模型服务 {url}: {e.reason}") from e

        try:
            obj = json.loads(body)
            return obj["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as e:
            raise LLMError(f"模型返回无法解析: {body[:500]}") from e


def messages_from_prompts(system_prompt: str, user_prompt: str) -> List[Dict[str, str]]:
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
