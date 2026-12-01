"""HTTP 服务测试：/healthz 与 /check（含 JSON 定位结果）。"""

import json
import threading
import unittest
import urllib.request

from weather_broadcast.api import create_server
from weather_broadcast.mock_server import PLANTED_BAD_SCRIPT


class TestHTTPService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = create_server(host="127.0.0.1", port=0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def _post(self, path: str, payload: dict):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_healthz(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/healthz", timeout=10) as r:
            obj = json.loads(r.read().decode("utf-8"))
        self.assertEqual(obj["status"], "ok")
        self.assertEqual(obj["districts"], 6)

    def test_check_endpoint_returns_word_level_findings(self):
        obj = self._post("/check", {"text": PLANTED_BAD_SCRIPT})
        report = obj["report"]
        self.assertEqual(report["error_count"], 8)
        rules = {f["rule_id"] for f in report["findings"]}
        self.assertIn("WIND_RANGE_ADJACENT", rules)
        self.assertIn("TEMP_SWAPPED", rules)
        # 每条定位都带句子序号与字符偏移
        for f in report["findings"]:
            self.assertIn("sentence_index", f)
            if f["start"] >= 0:
                self.assertEqual(PLANTED_BAD_SCRIPT[f["start"]:f["end"]], f["phrase"])
        self.assertIn("合规校验报告", obj["report_text"])

    def test_check_empty_text_400(self):
        import urllib.error
        try:
            self._post("/check", {"text": "   "})
            self.fail("应当返回 400")
        except urllib.error.HTTPError as cm:
            self.assertEqual(cm.code, 400)
            cm.read()
            cm.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
