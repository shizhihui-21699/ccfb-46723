"""播报稿生成流水线：模型写稿 → 确定性校验 → 问题回喂修订 → 复检。

每一轮的稿子和校验报告都保留在 :class:`GenerationTrace` 中，台里可审计
"模型原来怎么写的、挑出了哪些问题、修订后是否合规"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from .checker import ComplianceReport, check_broadcast
from .llm_client import LLMClient
from .models import ForecastBundle
from .policy import Policy, DEFAULT_POLICY
from .prompt import (
    build_generation_user_prompt,
    build_repair_user_prompt,
    build_system_prompt,
)
from .rules import Finding


@dataclass
class Attempt:
    round: int                       # 0 = 首次写稿；>=1 = 第 round 次修订
    kind: str                        # "generate" / "repair"
    text: str
    report: ComplianceReport
    model: str


@dataclass
class GenerationTrace:
    attempts: List[Attempt] = field(default_factory=list)
    max_repair_rounds: int = 2

    @property
    def final_text(self) -> str:
        return self.attempts[-1].text if self.attempts else ""

    @property
    def final_report(self) -> Optional[ComplianceReport]:
        return self.attempts[-1].report if self.attempts else None

    @property
    def compliant(self) -> bool:
        return bool(self.attempts and self.attempts[-1].report.compliant)

    @property
    def ok(self) -> bool:
        """无硬性错误（允许 warning）。"""
        return bool(self.attempts and self.attempts[-1].report.ok)

    def audit_dict(self) -> dict:
        return {
            "compliant": self.compliant,
            "ok": self.ok,
            "max_repair_rounds": self.max_repair_rounds,
            "rounds": len(self.attempts),
            "attempts": [
                {
                    "round": a.round,
                    "kind": a.kind,
                    "model": a.model,
                    "text": a.text,
                    "report": a.report.to_dict(),
                }
                for a in self.attempts
            ],
        }


def generate_broadcast(client: LLMClient, bundle: ForecastBundle,
                       policy: Optional[Policy] = None,
                       max_repair_rounds: int = 2,
                       temperature: Optional[float] = None) -> GenerationTrace:
    """运行完整生成-校验-修订循环。

    - 首次调用模型生成；
    - 每轮后用确定性规则校验；
    - 若存在 error，把带句/词定位的问题清单回喂模型要求整体重写；
    - 达到最大修订轮数仍不合规时停止，trace 中保留最后一份报告，
      由调用方决定人工退回或发布拦截。
    """
    policy = policy or DEFAULT_POLICY
    trace = GenerationTrace(max_repair_rounds=max_repair_rounds)
    system_prompt = build_system_prompt(policy)

    # 第一轮：写稿
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": build_generation_user_prompt(bundle, policy)},
    ]
    text = client.chat(messages, temperature=temperature)
    report = check_broadcast(text, bundle, policy)
    trace.attempts.append(Attempt(0, "generate", text, report, client.model))

    # 修订循环：只在有 error 时触发（warning 不触发模型重写，避免过度修改）
    repair_round = 0
    while not report.ok and repair_round < max_repair_rounds:
        repair_round += 1
        findings: List[Finding] = report.errors
        repair_user = build_repair_user_prompt(text, findings, bundle, policy)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": build_generation_user_prompt(bundle, policy)},
            {"role": "assistant", "content": text},
            {"role": "user", "content": repair_user},
        ]
        text = client.chat(messages, temperature=temperature)
        report = check_broadcast(text, bundle, policy)
        trace.attempts.append(Attempt(repair_round, "repair", text, report, client.model))

    return trace
