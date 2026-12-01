#!/usr/bin/env python3
"""对正在运行的播报服务做冒烟测试：/healthz、/check、/generate。

用法：python3 scripts/smoke_api.py [API_BASE_URL]
默认 http://127.0.0.1:8080
仅使用标准库。
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def post(base: str, path: str, payload: dict, timeout: float = 120) -> dict:
    req = urllib.request.Request(
        base.rstrip("/") + path,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get(base: str, path: str) -> dict:
    with urllib.request.urlopen(base.rstrip("/") + path, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"
    print(f"[smoke] API = {base}")

    health = get(base, "/healthz")
    print(f"[smoke] /healthz -> {health}")
    assert health["status"] == "ok"

    draft = (ROOT / "examples" / "draft_with_errors.txt").read_text(encoding="utf-8")
    check = post(base, "/check", {"text": draft})
    rep = check["report"]
    print(f"[smoke] /check -> errors={rep['error_count']} warnings={rep['warning_count']}")
    assert rep["error_count"] == 8, rep
    rules = {f["rule_id"] for f in rep["findings"]}
    assert {"WIND_RANGE_ADJACENT", "TEMP_SWAPPED", "RAIN_POP_FORBIDDEN"} <= rules

    gen = post(base, "/generate", {"max_repair_rounds": 2})
    print(f"[smoke] /generate -> compliant={gen['compliant']} ok={gen['ok']} rounds={gen['rounds']}")
    for i, att in enumerate(gen["attempts"]):
        r = att["report"]
        print(f"        attempt {i} ({att['kind']}): errors={r['error_count']} "
              f"warnings={r['warning_count']}")
    assert gen["compliant"] is True, "生成流水线终稿未合规"
    assert gen["rounds"] == 2, "假模型场景下应经过 1 轮修订"

    print("[smoke] 全部通过 ✅")
    return 0


if __name__ == "__main__":
    sys.exit(main())
