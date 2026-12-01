"""构造发给大模型的提示词。

设计原则：提示词里明确写出全部硬性门槛和确定性口径表，让模型"第一次就尽量
写对"；但提示词不是合规保证——所有输出仍须经 :mod:`weather_broadcast.checker`
 deterministic 校验，问题精确回喂后修订。
"""

from __future__ import annotations

import json
from typing import List

from .models import ForecastBundle
from .policy import Policy, DEFAULT_POLICY
from .rules import Finding


SYSTEM_PROMPT = """你是市气象台的天气预报广播稿撰写助手，为广播电台/电视台写口语化天气预报稿。

你的唯一任务：根据给定的区县格点预报数据，撰写一篇可直接播音的中文天气预报稿。

写作要求：
1. 严格遵守用户给出的《播报用语硬性门槛》，任何数值、风向、风力、降水措辞都必须与数据一致，不得臆造、不得四舍五入到与数据不同的整数。
2. 口语化、短句、适合朗读；数字读出来不产生歧义（温度写"最高气温19度，最低气温12度"这样带标签的完整说法）。
3. 结构：开场（发布单位、发布时间、预报日期）→ 各区县分段（每段以"区县名："开头，依次含天气现象、风向风力、最高/最低气温、降水概率）→ 一句生活提示（可选）。
4. 每个区县都必须覆盖，区县名与数据完全一致。
5. 只输出播报稿正文本身，不要输出解释、不要输出 Markdown 标记、不要输出校验说明。"""


def build_system_prompt(policy: Policy = DEFAULT_POLICY) -> str:
    return SYSTEM_PROMPT + "\n\n" + policy.wording_standard()


def build_generation_user_prompt(bundle: ForecastBundle,
                                  policy: Policy = DEFAULT_POLICY) -> str:
    payload = bundle.to_prompt_payload()
    data_json = json.dumps(payload, ensure_ascii=False, indent=2)
    return (
        f"以下是 {bundle.station} 的格点预报数据（JSON）。\n\n"
        f"{data_json}\n\n"
        f"请按系统提示中的《播报用语硬性门槛》和"
        f"“区县播报口径表”撰写 {bundle.forecast_date_text}（{bundle.period_text}）"
        f"全市各区县天气预报广播稿。再次强调：\n"
        f"- 风力区间只能是相邻两级且与口径表一致；\n"
        f"- 降水概率按门槛决定能否肯定说雨；\n"
        f"- 最高气温、最低气温按口径表数值写，不得颠倒；\n"
        f"- 雨量量级按 24h 降水量对照等级。\n"
        f"直接输出稿子正文。"
    )


def _finding_brief(f: Finding) -> str:
    loc = f"第{f.sentence_index + 1}句" if f.sentence_index >= 0 else "整篇"
    word = f"，问题词「{f.phrase}」" if f.phrase else ""
    sug = f"；修改要求：{f.suggestion}" if f.suggestion else ""
    return f"- [{f.rule_id}] {loc}{word}：{f.message}{sug}"


REPAIR_MARKER = "【合规修订请求】"


def build_repair_user_prompt(original: str, findings: List[Finding],
                              bundle: ForecastBundle,
                              policy: Policy = DEFAULT_POLICY) -> str:
    """把校验报告转成模型可执行的修订指令。"""
    briefs = "\n".join(_finding_brief(f) for f in findings)
    return (
        f"{REPAIR_MARKER}\n"
        f"你上一版播报稿未通过确定性合规校验，共 {len(findings)} 处问题。"
        f"请逐条对照修改，修改后必须满足全部门槛与数据口径。\n\n"
        f"《播报用语硬性门槛》：\n{policy.wording_standard()}\n\n"
        f"区县播报口径表（唯一数值依据）：\n"
        f"{json.dumps([d.to_broadcast_dict() for d in bundle.districts], ensure_ascii=False, indent=2)}\n\n"
        f"校验发现的问题（含定位与修改建议）：\n{briefs}\n\n"
        f"上一版稿子原文：\n<<<DRAFT-BEGIN>>>\n{original}\n<<<DRAFT-END>>>\n\n"
        f"请输出修订后的**完整**播报稿正文（不要只输出修改片段，不要解释，不要 Markdown），"
        f"确保上述每一处问题都已消除且不引入新的数值错误。"
    )
