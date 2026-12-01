"""端到端流水线测试：进程内启动假模型，验证 生成->校验->修订->复检 闭环。"""

import unittest

from weather_broadcast.generator import generate_broadcast
from weather_broadcast.llm_client import LLMClient
from weather_broadcast.mock_server import MockLLMServer
from weather_broadcast.models import load_bundle, default_sample_path
from weather_broadcast.rules import R_WIND_ADJACENT


class TestGenerationPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = load_bundle(default_sample_path())
        cls.mock = MockLLMServer(port=0, scenario="bad", bundle=cls.bundle).start()
        cls.client = LLMClient(base_url=cls.mock.base_url, model="mock-bad", timeout=10)

    @classmethod
    def tearDownClass(cls):
        cls.mock.stop()

    def test_bad_draft_then_repair_converges(self):
        trace = generate_broadcast(self.client, self.bundle, max_repair_rounds=2)
        # 首次稿 8 处错误 -> 至少一轮修订
        self.assertGreaterEqual(len(trace.attempts), 2)
        first = trace.attempts[0]
        self.assertEqual(first.kind, "generate")
        self.assertIn(R_WIND_ADJACENT, [f.rule_id for f in first.report.findings])
        self.assertEqual(len(first.report.errors), 8)

        # 修订请求被假模型识别并返回合规稿
        final = trace.attempts[-1]
        self.assertEqual(final.kind, "repair")
        self.assertTrue(trace.compliant,
                        msg="修订终稿仍不合规：\n" + final.report.format_text())
        self.assertEqual(final.report.findings, [])
        # 审计链可序列化
        audit = trace.audit_dict()
        self.assertEqual(audit["rounds"], len(trace.attempts))
        self.assertTrue(audit["compliant"])

    def test_zero_repair_rounds_keeps_bad_report(self):
        trace = generate_broadcast(self.client, self.bundle, max_repair_rounds=0)
        self.assertEqual(len(trace.attempts), 1)
        self.assertFalse(trace.ok)
        self.assertEqual(len(trace.final_report.errors), 8)

    def test_good_model_first_try_passes(self):
        good_client = LLMClient(base_url=self.mock.base_url, model="mock-good", timeout=10)
        trace = generate_broadcast(good_client, self.bundle, max_repair_rounds=2)
        self.assertEqual(len(trace.attempts), 1)
        self.assertTrue(trace.compliant)


if __name__ == "__main__":
    unittest.main(verbosity=2)
