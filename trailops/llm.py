from __future__ import annotations

import json
import os
import urllib.request
from typing import Any


class OptionalLLM:
    """OpenAI-compatible LLM adapter (Ollama or cloud) with safe fallback.

    The deterministic harness remains in control of tools and approvals. When
    configured, the LLM only rewrites a grounded draft; it cannot call tools.
    """

    def __init__(self, base_url: str | None = None, model: str | None = None, api_key: str | None = None):
        self.base_url = (base_url or os.getenv("LLM_BASE_URL", "")).rstrip("/")
        self.model = model or os.getenv("LLM_MODEL", "")
        self.api_key = api_key or os.getenv("LLM_API_KEY", "")

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.model)

    def rewrite_grounded(self, task: str, draft: str, citations: list[dict[str, Any]]) -> str:
        if not self.enabled:
            return draft
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": "你是登山用品客服。只能改寫草稿，不得新增規格、價格或政策；保留所有引用標記。",
                },
                {
                    "role": "user",
                    "content": f"任務：{task}\n草稿：{draft}\n引用：{json.dumps(citations, ensure_ascii=False)}",
                },
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.loads(response.read().decode("utf-8"))
            text = data["choices"][0]["message"]["content"].strip()
            # Citation preservation is a hard gate; otherwise keep the draft.
            if all(c["source"] in text or c["chunk_id"] in text for c in citations):
                return text
        except Exception:
            return draft
        return draft
