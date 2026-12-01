"""云州市气象台 · 天气预报播报稿生成与合规校验服务。

核心入口：
- :func:`weather_broadcast.checker.check_broadcast` —— 稿文 + 格点数据 -> 合规报告
- :func:`weather_broadcast.generator.generate_broadcast` —— 模型写稿 + 校验 + 修订闭环
- :class:`weather_broadcast.mock_server.MockLLMServer` —— 本机假模型应答程序
- :func:`weather_broadcast.api.run_server` —— HTTP 服务
"""

from .checker import ComplianceReport, check_broadcast
from .generator import GenerationTrace, generate_broadcast
from .models import ForecastBundle, load_bundle
from .policy import Policy, DEFAULT_POLICY
from .rules import Finding

__version__ = "1.0.0"

__all__ = [
    "check_broadcast",
    "ComplianceReport",
    "generate_broadcast",
    "GenerationTrace",
    "ForecastBundle",
    "load_bundle",
    "Policy",
    "DEFAULT_POLICY",
    "Finding",
    "__version__",
]
