"""本机假大模型应答程序（离线、零依赖、OpenAI 兼容）。

用途：台里内网隔离、真实模型尚未接入时，用它模拟 ``/v1/chat/completions``
端点，供生成流水线端到端联调，也用于自动化测试。

三种应答行为：
1. 普通写稿请求且模型名/场景为 ``bad``（默认 ``mock-bad``）：返回一篇
   **故意植入各类违规措辞**的稿子（与样例格点数据精确对应，便于验证校验器
   能否逐句逐词挑出问题）；
2. 普通写稿请求且场景为 ``good`` / 模型名含 ``good``：返回按数据口径
   模板渲染的合规稿（模拟"严格按数据写"的模型）；
3. 任何含修订标记 :data:`weather_broadcast.prompt.REPAIR_MARKER` 的请求：
   返回合规修订稿（模拟模型拿到精确问题清单后改对）。

独立运行：
    python -m weather_broadcast.mock_server --port 8765 --scenario bad
"""

from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any, Dict, Optional

from .models import ForecastBundle, load_bundle, default_sample_path
from .prompt import REPAIR_MARKER


# ---------------------------------------------------------------- 植入问题的稿子
# 每一处违规都与 data/grid_forecast_yunzhou.json 的代表格点/汇总口径对应：
#   云城区：风力 3到6级（跨级，数据 3到4）；最高 21（数据 19）；
#           降水概率 15% 却写"局部有小雨"（<20% 禁写降水）
#   河阳区："阴有阵雨"在 35% 概率下无限定词（需 50% 才能肯定说雨）；
#           风向写东南（数据东北）
#   青溪县：最高6/最低11 与数据最高11/最低6 整对写反；
#           16mm 应为中雨却写小雨
#   松山县：6mm 应为小雨却写中雨
#   临港县、栖霞市：全部正确（对照样本，校验器不应误报）
PLANTED_BAD_SCRIPT = """云州市气象台2026年12月2日17时发布12月3日天气预报：
明天全市天气变化较大，请注意防范。
云城区：明天晴到多云，东北风3到6级，最高气温21度，最低气温12度，降水概率15%，白天局部有小雨。
河阳区：明天阴有阵雨，东南风4到5级，最高气温18度，最低气温13度，降水概率35%。
青溪县：明天小雨，西北风2到3级，最高气温6度，最低气温11度，降水概率75%。
松山县：明天中雨，北风3到4级，最高气温9度，最低气温2度，降水概率80%。
临港县：明天多云，东风2级，最高气温17度，最低气温11度，降水概率25%。
栖霞市：明天晴，南风3到4级，最高气温20度，最低气温10度，降水概率10%。
各县区具体天气以当地气象台站发布为准。"""


def render_good_script(bundle: ForecastBundle) -> str:
    """按确定性口径渲染一篇合规广播稿（假模型的"合格应答"）。"""
    lines = [
        f"{bundle.station}{bundle.issue_text}发布{bundle.forecast_date_text}天气预报：",
        f"{bundle.forecast_date_text}（{bundle.period_text}），请各区县关注天气变化。",
    ]
    for d in bundle.districts:
        wind = f"{d.wind_dir}风{d.wind_pair_text}"
        lines.append(
            f"{d.name}：{bundle.period_text}{d.weather}，{wind}，"
            f"最高气温{d.tmax_int}度，最低气温{d.tmin_int}度，"
            f"降水概率{d.pop}%。"
        )
    lines.append("温馨提示：请各区县根据天气变化合理安排出行与生产，"
                 "具体预报以当地气象台站发布为准。")
    return "\n".join(lines)


# ---------------------------------------------------------------- HTTP 服务

class _MockHandler(BaseHTTPRequestHandler):
    server: "MockLLMHTTPServer"  # type: ignore[assignment]

    def log_message(self, fmt: str, *args: Any) -> None:
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def _send_json(self, status: int, obj: Dict[str, Any]) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") in ("/healthz", "/"):
            self._send_json(200, {"status": "ok", "mock": "weather-llm",
                                  "scenario": self.server.scenario})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send_json(404, {"error": f"unknown path {self.path}"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8"))
            content = self.server.responder(payload)
        except Exception as e:  # 假服务也要把错误以 OpenAI 风格返回
            self._send_json(400, {"error": {"message": f"mock server error: {e}", "type": "mock_error"}})
            return

        model = str(payload.get("model", "mock-bad"))
        resp = {
            "id": "chatcmpl-mock-0001",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
        self._send_json(200, resp)


class MockLLMHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple, handler: type, responder, scenario: str, verbose: bool):
        super().__init__(addr, handler)
        self.responder = responder
        self.scenario = scenario
        self.verbose = verbose


class MockLLMServer:
    """线程内启动的假模型服务，便于演示与测试（也可独立运行）。"""

    def __init__(self, host: str = "127.0.0.1", port: int = 0,
                 scenario: str = "bad", bundle: Optional[ForecastBundle] = None,
                 verbose: bool = False):
        self.host = host
        self.port = port
        self.scenario = scenario
        self.bundle = bundle or load_bundle(default_sample_path())
        self._httpd = MockLLMHTTPServer((host, port), _MockHandler,
                                        self._respond, scenario, verbose)
        self._thread = Thread(target=self._httpd.serve_forever, name="mock-llm", daemon=True)

    @property
    def actual_port(self) -> int:
        return self._httpd.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.actual_port}/v1"

    def start(self) -> "MockLLMServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def __enter__(self) -> "MockLLMServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def _respond(self, payload: Dict[str, Any]) -> str:
        messages = payload.get("messages", []) or []
        joined = "\n".join(str(m.get("content", "")) for m in messages)
        if REPAIR_MARKER in joined:
            return render_good_script(self.bundle)
        model = str(payload.get("model", ""))
        if self.scenario == "good" or "good" in model:
            return render_good_script(self.bundle)
        return PLANTED_BAD_SCRIPT


def run_standalone(argv: Optional[list] = None) -> None:
    parser = argparse.ArgumentParser(description="云州市气象台-本机假大模型应答程序")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--scenario", choices=["bad", "good"], default="bad",
                        help="普通写稿请求的应答：bad=植入违规的问题稿；good=合规模板稿")
    parser.add_argument("--data", default=str(default_sample_path()), help="格点数据 JSON 路径")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    bundle = load_bundle(args.data)
    server = MockLLMServer(host=args.host, port=args.port, scenario=args.scenario,
                           bundle=bundle, verbose=args.verbose).start()
    print(f"[mock-llm] OpenAI 兼容假应答已启动: {server.base_url}/chat/completions", flush=True)
    print(f"[mock-llm] 场景={args.scenario}；修订请求将返回合规稿；Ctrl+C 停止", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[mock-llm] 已停止", flush=True)
    finally:
        server.stop()


if __name__ == "__main__":
    run_standalone()
