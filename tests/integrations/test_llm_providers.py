"""P2.1: LLMProvider 协议与 stub 可注入。"""
from __future__ import annotations

import unittest

from review_tool.integrations.llm.base import LLMProvider, LLMRequest, LLMResponse
from review_tool.integrations.llm.stub import StubLLMProvider


class TestStubProvider(unittest.TestCase):
    def test_isinstance_protocol(self):
        stub = StubLLMProvider()
        self.assertIsInstance(stub, LLMProvider)

    def test_complete_default(self):
        stub = StubLLMProvider(text="hello")
        resp = stub.complete(LLMRequest(messages=({"role": "user", "content": "hi"},)))
        self.assertEqual(resp.text, "hello")
        self.assertEqual(resp.provider, "stub")
        self.assertEqual(stub.calls, ["complete"])

    def test_inject_complete_fn(self):
        def fn(req: LLMRequest, *, redact: bool) -> LLMResponse:
            return LLMResponse(text=f"echo:{req.messages[0]['content']}:{redact}", provider="stub", model="x")

        stub = StubLLMProvider(complete_fn=fn)
        resp = stub.complete(
            LLMRequest(messages=({"role": "user", "content": "ping"},)),
            redact=False,
        )
        self.assertEqual(resp.text, "echo:ping:False")

    def test_extract_from_images(self):
        stub = StubLLMProvider(structured={"sleep_h": 6.07})
        data = stub.extract_from_images([], template=None, system="s")
        self.assertEqual(data["sleep_h"], 6.07)
        self.assertEqual(stub.calls, ["extract_from_images"])


class TestOpenAICompatibleProvider(unittest.TestCase):
    def test_complete_via_fake_urlopen(self):
        import io
        import json

        from review_tool.integrations.llm.openai_compatible import (
            OpenAICompatibleProvider,
            deepseek_preset,
        )

        class _Resp:
            def __init__(self, payload):
                self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

            def read(self):
                return self._buf.read()

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        provider = OpenAICompatibleProvider(
            base_url="http://example.test/v1",
            model="m1",
            api_key="k",
            urlopen=lambda _req, timeout=5: _Resp({
                "choices": [{"message": {"content": "ok"}}],
                "model": "m1",
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            }),
            use_breaker=False,
            max_retries=0,
        )
        resp = provider.complete(LLMRequest(messages=({"role": "user", "content": "hi"},)))
        self.assertEqual(resp.text, "ok")
        self.assertEqual(resp.usage.get("completion_tokens"), 2)
        ds = deepseek_preset(api_key="x", urlopen=lambda *_a, **_k: _Resp({
            "choices": [{"message": {"content": "ds"}}],
        }))
        self.assertEqual(ds.name, "deepseek")


class TestFactoryAndWorkbuddy(unittest.TestCase):
    def test_workbuddy_rejects_image_extract(self):
        from review_tool.integrations.llm.factory import ProviderConfig, build_provider
        from review_tool.integrations.llm.workbuddy import WorkbuddyProvider

        wb = WorkbuddyProvider()
        with self.assertRaises(RuntimeError):
            wb.extract_from_images([], template=None, system="s")
        self.assertEqual(wb.accept_structured({"sleep_h": 6}), {"sleep_h": 6})

        p = build_provider(ProviderConfig(provider="workbuddy", confirm_payload=False))
        self.assertEqual(getattr(p, "name", ""), "workbuddy")

    def test_redact_and_preview_reject(self):
        from review_tool.core.privacy_redact import default_redact_rules
        from review_tool.integrations.llm.factory import (
            PayloadRejected,
            ProviderConfig,
            build_provider,
        )

        holder: dict[str, str] = {}
        cfg = ProviderConfig(
            provider="stub",
            redact_enabled=True,
            confirm_payload=True,
            redact_rules=default_redact_rules(terms=("张三",)),
        )
        p = build_provider(
            cfg,
            confirm_fn=lambda _preview: False,
            last_payload_holder=holder,
        )
        with self.assertRaises(PayloadRejected):
            p.complete(LLMRequest(messages=({
                "role": "user",
                "content": "张三的手机 13800138000",
            },)))

        p2 = build_provider(
            cfg,
            confirm_fn=lambda _preview: True,
            last_payload_holder=holder,
        )
        resp = p2.complete(LLMRequest(messages=({
            "role": "user",
            "content": "张三的手机 13800138000",
        },)))
        self.assertIn("[REDACTED]", holder["text"])
        self.assertIn("[PHONE]", holder["text"])
        self.assertEqual(resp.provider, "stub")

    def test_provider_switch(self):
        from review_tool.integrations.llm.factory import ProviderConfig, build_provider

        for name in ("workbuddy", "stub"):
            p = build_provider(ProviderConfig(provider=name, confirm_payload=False))
            self.assertEqual(getattr(p, "name", None), name)


if __name__ == "__main__":
    unittest.main()
