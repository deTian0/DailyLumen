"""C7: 本地 OpenAI 兼容模型（Ollama）、隐私开关与不可用降级测试。"""
from __future__ import annotations

import io
import json
import unittest
import urllib.error

from review_tool.integrations.local_llm import (
    LocalLlmUnavailableError,
    LocalOpenAIClient,
    chat_with_fallback,
    ensure_provider_allowed,
)


class _FakeResp:
    def __init__(self, payload: dict):
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


class TestLocalLlm(unittest.TestCase):
    def test_chat_success_and_graceful_fallback(self):
        client = LocalOpenAIClient(
            base_url="http://127.0.0.1:11434/v1",
            model="qwen2.5:7b",
            urlopen=lambda _req, timeout=5: _FakeResp({"choices": [{"message": {"content": "本地回复"}}]}),
        )
        out = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(out, "本地回复")

        # 服务不可达时：chat 抛 LocalLlmUnavailableError，chat_with_fallback 降级返回 None
        down_client = LocalOpenAIClient(
            urlopen=lambda _req, timeout=5: (_ for _ in ()).throw(urllib.error.URLError("connection refused")),
        )
        with self.assertRaises(LocalLlmUnavailableError):
            down_client.chat([{"role": "user", "content": "hi"}])
        self.assertIsNone(chat_with_fallback(down_client, [{"role": "user", "content": "hi"}]))

    def test_privacy_gate_blocks_sensitive_fields_on_remote_provider(self):
        # 含敏感字段（summary / weight_kg）时允许走 local，拒绝 deepseek
        ensure_provider_allowed("local", {"sleep_h": 7.5, "summary": "今日感想", "weight_kg": 65.0})
        with self.assertRaises(PermissionError):
            ensure_provider_allowed("deepseek", {"sleep_h": 7.5, "summary": "今日感想"})

        # 非敏感字段允许远端
        ensure_provider_allowed("deepseek", {"sleep_h": 7.5, "exercise_min": 30})


if __name__ == "__main__":
    unittest.main()
