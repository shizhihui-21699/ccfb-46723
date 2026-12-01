"""播报稿生成/校验 HTTP 服务（标准库 http.server，内网部署无第三方依赖）。

接口：
- GET  /healthz           健康检查
- POST /check             只校验：{"text": "稿子", "data": {可选格点JSON}}
                          -> 合规报告 JSON（含逐条定位）
- POST /generate          生成并自动修订：{"data": {可选}, "max_repair_rounds": 2}
                          -> 完整审计链（每轮稿子+报告+最终结论）

默认数据为仓库内置样例；台里对接真实格点系统时由调用方在请求体传 ``data``，
或在启动时用 ``--data`` 指定固定数据文件。
"""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

from .checker import check_broadcast
from .generator import generate_broadcast
from .llm_client import LLMClient
from .models import ForecastBundle, bundle_from_dict, load_bundle, default_sample_path
from .policy import Policy


def policy_from_dict(d: Optional[Dict[str, Any]]) -> Policy:
    if not d:
        return Policy()
    allowed = {
        "wind_range_must_be_adjacent", "min_wind_grade", "max_wind_grade",
        "rain_pop_forbid_below", "rain_pop_direct_min", "temp_round",
        "check_coverage", "check_pop_value", "extra_hedge_markers",
    }
    kwargs: Dict[str, Any] = {k: v for k, v in d.items() if k in allowed}
    if "extra_hedge_markers" in kwargs:
        kwargs["extra_hedge_markers"] = tuple(kwargs["extra_hedge_markers"])
    return Policy(**kwargs)


class BroadcastHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple, handler: type, bundle: ForecastBundle,
                 client: Optional[LLMClient], policy: Policy):
        super().__init__(addr, handler)
        self.bundle = bundle
        self.client = client
        self.policy = policy


class _Handler(BaseHTTPRequestHandler):
    server: BroadcastHTTPServer  # type: ignore[assignment]

    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[api] {self.address_string()} - {fmt % args}", flush=True)

    def _send_json(self, status: int, obj: Dict[str, Any]) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path == "/healthz":
            self._send_json(200, {"status": "ok", "service": "weather-broadcast",
                                  "districts": len(self.server.bundle.districts),
                                  "llm_model": self.server.client.model if self.server.client else None})
        elif path == "/":
            self._send_json(200, {
                "service": "weather-broadcast",
                "endpoints": ["POST /check", "POST /generate", "GET /healthz"],
            })
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/")
        try:
            body = self._read_json()
            data_dict = body.get("data")
            bundle = bundle_from_dict(data_dict) if data_dict else self.server.bundle
            policy = policy_from_dict(body.get("policy"))
            if path == "/check":
                text = body.get("text")
                if not isinstance(text, str) or not text.strip():
                    self._send_json(400, {"error": "请求体缺少非空字符串字段 text"})
                    return
                report = check_broadcast(text, bundle, policy)
                self._send_json(200, {"report": report.to_dict(),
                                      "report_text": report.format_text()})
                return
            if path == "/generate":
                if self.server.client is None:
                    self._send_json(503, {"error": "未配置大模型客户端（启动服务时需指定 LLM 地址）"})
                    return
                max_rounds = int(body.get("max_repair_rounds", 2))
                temperature = body.get("temperature")
                trace = generate_broadcast(
                    self.server.client, bundle, policy,
                    max_repair_rounds=max(0, min(max_rounds, 5)),
                    temperature=float(temperature) if temperature is not None else None,
                )
                audit = trace.audit_dict()
                audit["final_report_text"] = trace.final_report.format_text() if trace.final_report else ""
                self._send_json(200, audit)
                return
            self._send_json(404, {"error": f"unknown path {self.path}"})
        except json.JSONDecodeError as e:
            self._send_json(400, {"error": f"请求 JSON 解析失败: {e}"})
        except Exception as e:  # 服务不因为单请求异常退出
            self._send_json(500, {"error": f"{type(e).__name__}: {e}"})


def create_server(host: str = "127.0.0.1", port: int = 8080,
                  data_path: Optional[str] = None,
                  client: Optional[LLMClient] = None,
                  policy: Optional[Policy] = None) -> BroadcastHTTPServer:
    bundle = load_bundle(data_path or default_sample_path())
    return BroadcastHTTPServer((host, port), _Handler, bundle, client, policy or Policy())


def run_server(host: str = "127.0.0.1", port: int = 8080,
               data_path: Optional[str] = None,
               client: Optional[LLMClient] = None) -> None:
    httpd = create_server(host, port, data_path, client)
    print(f"[api] 天气预报播报稿服务已启动: http://{host}:{port}", flush=True)
    print(f"[api] 数据: {data_path or default_sample_path()}（{len(httpd.bundle.districts)} 个区县）", flush=True)
    if client:
        print(f"[api] 模型端点: {client.base_url}，模型: {client.model}", flush=True)
    else:
        print("[api] 未配置模型客户端：/check 可用，/generate 返回 503", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[api] 服务已停止", flush=True)
    finally:
        httpd.server_close()
