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


if __name__ == "__main__":
    unittest.main()
