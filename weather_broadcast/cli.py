"""weather_broadcast 命令行入口。

子命令：
  demo    一键端到端演示：启动本机假模型 -> 生成问题稿 -> 校验定位 -> 修订 -> 复检
  check   对任意播报稿文本/文件做合规校验（输出逐句逐词问题）
  mock    启动本机假大模型应答程序（OpenAI 兼容，默认 127.0.0.1:8765）
  serve   启动 HTTP 服务（/check、/generate），可用 --with-mock 同时拉起假模型
  test    运行内置单元测试
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from .checker import check_broadcast
from .generator import generate_broadcast
from .llm_client import LLMClient
from .models import default_sample_path, load_bundle
from .policy import DEFAULT_POLICY, Policy


REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_text(args: argparse.Namespace) -> str:
    if args.text_file:
        return Path(args.text_file).read_text(encoding="utf-8")
    if args.text is not None:
        return args.text
    raise SystemExit("check 需要 --text “稿子内容” 或 --text-file 稿子文件路径")


def cmd_demo(args: argparse.Namespace) -> int:
    from .mock_server import MockLLMServer

    bundle = load_bundle(args.data or default_sample_path())
    policy = Policy(rain_pop_forbid_below=args.pop_forbid,
                     rain_pop_direct_min=args.pop_direct) \
        if (args.pop_forbid or args.pop_direct) else DEFAULT_POLICY

    print("=" * 72)
    print(f"天气预报播报稿生成服务 · 端到端演示（{bundle.station}）")
    print("=" * 72)
    print("区县播报口径（校验器与模型共用同一套数据）：")
    for d in bundle.districts:
        print(f"  · {d.name:<4} 最高{d.tmax_int:>2}℃ / 最低{d.tmin_int:>2}℃  "
              f"{d.wind_dir}风{d.wind_pair_text:<6} 降水概率{d.pop:>3}%  "
              f"24h降水{d.precip_mm:>5}mm  {d.weather}")
    for w in [w for d in bundle.districts for w in d.data_warnings]:
        print(f"  [数据告警] {w}")

    with MockLLMServer(port=args.mock_port, scenario="bad", bundle=bundle) as mock:
        client = LLMClient(base_url=mock.base_url, model="mock-bad", timeout=30.0)
        print(f"\n[1] 本机假模型已启动：{mock.base_url}（场景=bad，会返回植入违规的稿子）")
        trace = generate_broadcast(client, bundle, policy,
                                   max_repair_rounds=args.max_repair)

    for att in trace.attempts:
        print("\n" + "#" * 72)
        tag = "首次写稿" if att.kind == "generate" else f"第 {att.round} 轮修订稿"
        print(f"# {tag}（模型 {att.model}）")
        print("#" * 72)
        print(att.text)
        print("\n" + att.report.format_text())
        if att.report.findings:
            print("\n机器可读问题清单（节选定位字段）：")
            for f in att.report.findings:
                loc = f"第{f.sentence_index + 1}句" if f.sentence_index >= 0 else "整篇"
                off = f"[{f.start}:{f.end}]" if f.start >= 0 else "[无偏移]"
                print(f"  - {f.rule_id:<24} {loc} {off:<10} 词「{f.phrase}」 "
                      f"-> {f.suggestion or ''}")

    print("\n" + "=" * 72)
    if trace.compliant:
        print(f"演示结论：经过 {len(trace.attempts) - 1} 轮修订，终稿完全合规 ✅")
        return 0
    if trace.ok:
        print(f"演示结论：终稿无硬性错误，但仍有 {len(trace.final_report.warnings)} 条警告 ⚠️")
        return 0
    print("演示结论：达到最大修订轮数后仍存在合规错误 ❌（服务将保留审计链并拦截发布）")
    return 1


def cmd_check(args: argparse.Namespace) -> int:
    bundle = load_bundle(args.data or default_sample_path())
    policy = Policy()
    text = _load_text(args)
    report = check_broadcast(text, bundle, policy)
    if args.json:
        print(report.to_json())
    else:
        print(report.format_text())
    if args.strict and report.findings:
        return 2
    return 0 if report.ok else 2


def cmd_serve(args: argparse.Namespace) -> int:
    from .api import run_server
    from .mock_server import MockLLMServer

    mock = None
    client: Optional[LLMClient] = None
    if args.with_mock:
        bundle = load_bundle(args.data or default_sample_path())
        mock = MockLLMServer(host=args.mock_host, port=args.mock_port,
                             scenario=args.mock_scenario, bundle=bundle).start()
        client = LLMClient(base_url=mock.base_url, model=f"mock-{args.mock_scenario}",
                            timeout=args.llm_timeout)
        print(f"[serve] 已同时启动本机假模型：{mock.base_url}")
    else:
        client = LLMClient.from_env()
        if args.llm_base_url:
            client.base_url = args.llm_base_url.rstrip("/")
        if args.llm_model:
            client.model = args.llm_model
        client.timeout = args.llm_timeout

    try:
        run_server(host=args.host, port=args.port,
                   data_path=args.data, client=client)
    finally:
        if mock is not None:
            mock.stop()
    return 0


def cmd_test(_args: argparse.Namespace) -> int:
    import unittest
    # 保证测试模块 `import weather_broadcast` 可用（无论从哪个目录启动 CLI）
    root = str(REPO_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    loader = unittest.TestLoader()
    # 不传 top_level_dir：默认以 tests 目录为顶层，等价于
    # `python -m unittest discover -s tests -p "test_*.py"`
    suite = loader.discover(start_dir=str(REPO_ROOT / "tests"),
                            pattern="test_*.py")
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m weather_broadcast.cli",
        description="市气象台天气预报播报稿生成与合规校验服务（内网离线 / 零第三方依赖）",
    )
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("demo", help="端到端演示：假模型问题稿 -> 校验 -> 修订 -> 复检")
    d.add_argument("--data", help="格点数据 JSON（默认内置云州市样例）")
    d.add_argument("--mock-port", type=int, default=0, help="进程内假模型端口（0=随机）")
    d.add_argument("--max-repair", type=int, default=2, help="最大修订轮数")
    d.add_argument("--pop-forbid", type=int, default=None, help="覆盖门槛：低于该概率禁写雨（默认20）")
    d.add_argument("--pop-direct", type=int, default=None, help="覆盖门槛：达到该概率可肯定说雨（默认50）")
    d.set_defaults(func=cmd_demo)

    c = sub.add_parser("check", help="校验一篇稿子并输出逐句逐词问题")
    c.add_argument("--text", help="稿子文本")
    c.add_argument("--text-file", help="稿子文本文件（UTF-8）")
    c.add_argument("--data", help="格点数据 JSON（默认内置样例）")
    c.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    c.add_argument("--strict", action="store_true", help="有任何警告也返回非零")
    c.set_defaults(func=cmd_check)

    s = sub.add_parser("serve", help="启动 HTTP 服务")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--data", help="固定格点数据 JSON（默认内置样例；请求体也可传 data）")
    s.add_argument("--llm-base-url", default=None, help="模型端点，默认取 WB_LLM_BASE_URL")
    s.add_argument("--llm-model", default=None, help="模型名，默认取 WB_LLM_MODEL")
    s.add_argument("--llm-timeout", type=float, default=120.0)
    s.add_argument("--with-mock", action="store_true", help="同进程启动本机假应答程序")
    s.add_argument("--mock-host", default="127.0.0.1")
    s.add_argument("--mock-port", type=int, default=8765)
    s.add_argument("--mock-scenario", choices=["bad", "good"], default="bad")
    s.set_defaults(func=cmd_serve)

    t = sub.add_parser("test", help="运行单元测试")
    t.set_defaults(func=cmd_test)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # mock 子命令直接转发给假服务模块（它有自己的参数解析）
    if argv and argv[0] == "mock":
        from .mock_server import run_standalone
        run_standalone(argv[1:])
        return 0
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
