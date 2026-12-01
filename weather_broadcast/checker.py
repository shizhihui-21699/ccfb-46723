"""合规校验入口：文本 + 格点数据 -> 结构化报告 / 中文审校报告。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .models import ForecastBundle
from .policy import DEFAULT_POLICY, Policy
from .rules import Finding, run_all_checks
from .textparse import analyze


@dataclass
class ComplianceReport:
    findings: List[Finding]
    text_length: int
    district_count: int

    @property
    def errors(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> List[Finding]:
        return [f for f in self.findings if f.severity == "warning"]

    @property
    def ok(self) -> bool:
        """无 error 即合规（warning 如区县未覆盖也应处理，但不阻断？）。

        本服务把"区县未覆盖"定为 warning：稿子可能是分段生成的单区县稿。
        整档播报服务默认要求覆盖，调用方可据 warnings 决定是否放行。
        """
        return not self.errors

    @property
    def compliant(self) -> bool:
        """完全合规：无任何 finding（含 warning）。"""
        return not self.findings

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "compliant": self.compliant,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "text_length": self.text_length,
            "district_count": self.district_count,
            "findings": [f.to_dict() for f in self.findings],
        }

    def to_json(self, ensure_ascii: bool = False, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=ensure_ascii, indent=indent)

    def format_text(self) -> str:
        return format_report(self)


def check_broadcast(text: str, bundle: ForecastBundle,
                   policy: Optional[Policy] = None) -> ComplianceReport:
    """对一篇播报稿做完整合规校验。"""
    policy = policy or DEFAULT_POLICY
    ana = analyze(text, district_names=bundle.district_names())
    findings = run_all_checks(ana, bundle, policy)
    return ComplianceReport(
        findings=findings,
        text_length=len(text),
        district_count=len(bundle.districts),
    )


# ---------------------------------------------------------------- 中文报告

_RULE_CN = {
    "WIND_RANGE_ADJACENT": "风力区间跨级",
    "WIND_VALUE_MISMATCH": "风力级数与数据不符",
    "WIND_DIRECTION_MISMATCH": "风向与数据不符",
    "TEMP_HIGH_MISMATCH": "最高气温错误",
    "TEMP_LOW_MISMATCH": "最低气温错误",
    "TEMP_SWAPPED": "最高最低写反",
    "TEMP_ORDER_INVERSION": "温度顺序颠倒",
    "TEMP_RANGE_MISMATCH": "温度区间与数据不符",
    "POP_VALUE_MISMATCH": "降水概率数值不符",
    "RAIN_POP_FORBIDDEN": "低概率违规写雨",
    "RAIN_POP_NEED_HEDGE": "降水表述缺限定",
    "RAIN_INTENSITY_MISMATCH": "雨量量级不符",
    "DISTRICT_MISSING": "区县未覆盖",
}


def format_report(report: ComplianceReport, text: Optional[str] = None) -> str:
    lines: List[str] = []
    n_err, n_warn = len(report.errors), len(report.warnings)
    if not report.findings:
        lines.append("=" * 72)
        lines.append("合规校验通过：未发现与格点数据冲突的措辞。")
        lines.append("=" * 72)
        return "\n".join(lines)

    lines.append("=" * 72)
    lines.append(f"播报稿合规校验报告：发现 {len(report.findings)} 处问题"
                 f"（错误 {n_err}，警告 {n_warn}）")
    lines.append("=" * 72)

    for i, f in enumerate(report.findings, 1):
        level = "错误" if f.severity == "error" else "警告"
        rule_cn = _RULE_CN.get(f.rule_id, f.rule_id)
        loc = f"第 {f.sentence_index + 1} 句" if f.sentence_index >= 0 else "整篇"
        if f.start >= 0 and f.end >= 0:
            loc += f"，全文第 {f.start + 1}–{f.end} 字符"
        if f.district:
            loc += f"，区县：{f.district}"
        lines.append("")
        lines.append(f"[{i}] {level}｜{f.rule_id}（{rule_cn}）")
        lines.append(f"    位置：{loc}")
        if f.sentence_text:
            lines.append(f"    原句：{f.sentence_text}")
        if f.phrase:
            lines.append(f"    问题词：「{f.phrase}」")
        lines.append(f"    说明：{f.message}")
        if f.expected:
            lines.append(f"    数据口径：{f.expected}")
        if f.suggestion:
            lines.append(f"    修改建议：{f.suggestion}")

    lines.append("")
    lines.append("-" * 72)
    if n_err:
        lines.append(f"结论：不通过，存在 {n_err} 处必须修改的合规错误，"
                     f"请按上述定位修订后复检。")
    else:
        lines.append(f"结论：无硬性错误，有 {n_warn} 条覆盖/提示类警告，请人工确认。")
    lines.append("-" * 72)
    return "\n".join(lines)
