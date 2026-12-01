"""合规规则集。

每条规则产出 :class:`Finding`，精确定位到"第几句 + 哪个词 + 字符偏移"，
并携带数据值、门槛依据和修改建议。规则只做确定性判断，不依赖大模型，
因此内网离线、可复现、可测试。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional

from .models import ForecastBundle
from .policy import (
    DEFAULT_POLICY,
    HEDGE_ALLOWED_TERMS,
    RAIN_INTENSITY_TERMS,
    WIND_DIR_ALIASES,
    Policy,
)
from .textparse import TextAnalysis


SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"

# 规则编号（同时作为机器可读的违规类型）
R_WIND_ADJACENT = "WIND_RANGE_ADJACENT"          # 风力区间跨级（非相邻两级）
R_WIND_VALUE = "WIND_VALUE_MISMATCH"             # 风力级数与数据口径不符
R_WIND_DIR = "WIND_DIRECTION_MISMATCH"          # 风向与数据不符
R_TEMP_HIGH = "TEMP_HIGH_MISMATCH"               # 最高气温数值错误
R_TEMP_LOW = "TEMP_LOW_MISMATCH"                 # 最低气温数值错误
R_TEMP_SWAPPED = "TEMP_SWAPPED"                  # 最高/最低写反
R_TEMP_ORDER = "TEMP_ORDER_INVERSION"             # 温度区间顺序颠倒
R_TEMP_RANGE = "TEMP_RANGE_MISMATCH"             # "X到Y度"区间与数据不符
R_POP_VALUE = "POP_VALUE_MISMATCH"               # 稿中降水概率数值与数据不符
R_RAIN_FORBID = "RAIN_POP_FORBIDDEN"            # 概率过低仍写降水
R_RAIN_HEDGE = "RAIN_POP_NEED_HEDGE"            # 概率不足却肯定表述有雨
R_RAIN_INTENSITY = "RAIN_INTENSITY_MISMATCH"    # 雨量量级与降水量不符
R_DISTRICT_MISSING = "DISTRICT_MISSING"         # 区县未覆盖


@dataclass
class Finding:
    rule_id: str
    severity: str
    sentence_index: int          # 0 基句序号；-1 表示整篇级问题
    sentence_text: str
    phrase: str                   # 违规词/短语原文
    start: int                    # 在全文中的字符偏移（-1 表示无定位）
    end: int
    message: str                  # 给编辑/模型看的说明（含数据值与门槛）
    expected: Optional[str] = None
    suggestion: Optional[str] = None
    district: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class DistrictResolver:
    """把一个实体位置归属到区县。

    优先取同句中、位置在实体之前最近的区县名（适配"云城区：……"段首格式）；
    同句只有一个区县名时直接用；否则向前找最近出现过区县名的句子（跨句继承
    段上下文）。
    """

    def __init__(self, ana: TextAnalysis):
        self.ana = ana

    def resolve(self, pos: int, sentence_idx: int) -> Optional[str]:
        occs = [o for o in self.ana.districts if o.sentence_idx == sentence_idx]
        before = [o for o in occs if o.end <= pos]
        if before:
            return before[-1].name
        if len(occs) == 1:
            return occs[0].name
        if occs:
            return occs[0].name
        for i in range(sentence_idx - 1, -1, -1):
            prev = [o for o in self.ana.districts if o.sentence_idx == i]
            if prev:
                return prev[-1].name
        return None


def _sentence_text(ana: TextAnalysis, idx: int) -> str:
    s = ana.sentence(idx) if idx >= 0 else None
    return s.text if s else ""


def _normalize_dir(d: str) -> str:
    return WIND_DIR_ALIASES.get(d, d)


# ---------------------------------------------------------------- 风力

def check_winds(ana: TextAnalysis, bundle: ForecastBundle, policy: Policy,
                resolver: DistrictResolver) -> List[Finding]:
    findings: List[Finding] = []
    for w in ana.winds:
        dname = resolver.resolve(w.start, w.sentence_idx)
        d = bundle.get(dname) if dname else None
        sent = _sentence_text(ana, w.sentence_idx)

        # 1) 区间必须相邻两级
        if w.is_range and policy.wind_range_must_be_adjacent:
            lo, hi = sorted((w.a, w.b))  # type: ignore[arg-type]
            if hi - lo != 1:
                data_hint = f"数据中{d.name}的风力口径为{d.wind_pair_text}" if d else "应写相邻两级"
                findings.append(Finding(
                    rule_id=R_WIND_ADJACENT, severity=SEVERITY_ERROR,
                    sentence_index=w.sentence_idx, sentence_text=sent,
                    phrase=w.raw, start=w.start, end=w.end,
                    message=(
                        f"风力区间“{w.raw}”跨越 {hi - lo} 个级差（{lo}级到{hi}级）。"
                        f"按广播用语规范，风力区间只能写相邻两级（如 3到4级），不得跨级。{data_hint}。"
                    ),
                    expected=d.wind_pair_text if d else "相邻两级区间",
                    suggestion=(
                        f"改为“{d.wind_pair_text}”（相邻两级，与格点数据一致）"
                        if d else "改为相邻两级，如“3到4级”"
                    ),
                    district=dname,
                ))
                # 跨级已定位，级数一致性不再重复报
            elif d is not None:
                expressed = {w.a, w.b}
                allowed = {d.wind_lo, d.wind_hi}
                if not expressed.issubset(allowed):
                    findings.append(Finding(
                        rule_id=R_WIND_VALUE, severity=SEVERITY_ERROR,
                        sentence_index=w.sentence_idx, sentence_text=sent,
                        phrase=w.raw, start=w.start, end=w.end,
                        message=(
                            f"稿子写风力“{w.raw}”，但{d.name}格点口径风力为"
                            f"{d.wind_pair_text}（级数集合 {sorted(allowed)}），写出的级数超出数据范围。"
                        ),
                        expected=d.wind_pair_text,
                        suggestion=f"改为“{d.wind_pair_text}”",
                        district=dname,
                    ))
        elif not w.is_range and d is not None:
            if w.a not in {d.wind_lo, d.wind_hi}:
                findings.append(Finding(
                    rule_id=R_WIND_VALUE, severity=SEVERITY_ERROR,
                    sentence_index=w.sentence_idx, sentence_text=sent,
                    phrase=w.raw, start=w.start, end=w.end,
                    message=(
                        f"稿子写“{w.raw}”，但{d.name}格点口径风力为{d.wind_pair_text}，"
                        f"单级写法只能取数据区间内的级数。"
                    ),
                    expected=d.wind_pair_text,
                    suggestion=f"改为“{d.wind_pair_text}”或数据区间内的单级",
                    district=dname,
                ))

        # 2) 风向一致性
        if w.direction and d is not None:
            data_dir = _normalize_dir(d.wind_dir)
            if w.direction != data_dir:
                findings.append(Finding(
                    rule_id=R_WIND_DIR, severity=SEVERITY_ERROR,
                    sentence_index=w.sentence_idx, sentence_text=sent,
                    phrase=w.dir_raw or w.direction + "风",
                    start=w.dir_start if w.dir_start is not None else w.start,
                    end=w.dir_end if w.dir_end is not None else w.end,
                    message=(
                        f"稿子风向写“{w.dir_raw}”，但{d.name}格点数据风向为“{d.wind_dir}风”"
                        f"（归一化方位 {data_dir}）。"
                    ),
                    expected=f"{data_dir}风",
                    suggestion=f"把“{w.dir_raw}”改为“{data_dir}风”",
                    district=dname,
                ))
    return findings


# ---------------------------------------------------------------- 气温

def check_temps(ana: TextAnalysis, bundle: ForecastBundle, policy: Policy,
                resolver: DistrictResolver) -> List[Finding]:
    findings: List[Finding] = []

    for s in ana.sentences:
        mentions = [t for t in ana.temps if t.sentence_idx == s.idx]
        highs = [t for t in mentions if t.kind == "high"]
        lows = [t for t in mentions if t.kind == "low"]
        ranges = [t for t in mentions if t.kind == "range"]
        swap_handled: set[int] = set()

        # 最高/最低成对且倒置：优先识别"整对写反"
        for h in highs:
            for l in lows:
                dh = bundle.get(resolver.resolve(h.start, s.idx) or "")
                dl = bundle.get(resolver.resolve(l.start, s.idx) or "")
                if dh is None or dh is not dl:
                    continue
                hv, lv = h.values[0], l.values[0]
                if hv < lv and hv == dh.tmin_int and lv == dh.tmax_int:
                    swap_handled.add(id(h))
                    swap_handled.add(id(l))
                    findings.append(Finding(
                        rule_id=R_TEMP_SWAPPED, severity=SEVERITY_ERROR,
                        sentence_index=s.idx, sentence_text=s.text,
                        phrase=h.raw, start=h.start, end=h.end,
                        message=(
                            f"最高/最低气温写反：{h.raw}（最高={hv}℃）与{l.raw}（最低={lv}℃）"
                            f"正好互换；{dh.name}数据为最高 {dh.tmax_int}℃、最低 {dh.tmin_int}℃。"
                        ),
                        expected=f"最高气温{dh.tmax_int}度，最低气温{dh.tmin_int}度",
                        suggestion=(
                            f"对调两个数值：改为“最高气温{dh.tmax_int}度，"
                            f"最低气温{dh.tmin_int}度”"
                        ),
                        district=dh.name,
                    ))
                elif hv < lv:
                    findings.append(Finding(
                        rule_id=R_TEMP_ORDER, severity=SEVERITY_ERROR,
                        sentence_index=s.idx, sentence_text=s.text,
                        phrase=h.raw, start=h.start, end=h.end,
                        message=(
                            f"同一句中最高气温 {hv}℃ 低于最低气温 {lv}℃，"
                            f"最高/最低的顺序不成立，请核对标签与数值。"
                        ),
                        expected="最高气温 ≥ 最低气温",
                        suggestion="核对“最高/最低”标签与数值是否对应",
                        district=dh.name,
                    ))

        for t in highs:
            if id(t) in swap_handled:
                continue
            d = bundle.get(resolver.resolve(t.start, s.idx) or "")
            if d is None:
                continue
            v = t.values[0]
            if v != d.tmax_int:
                hint = ""
                if v == d.tmin_int:
                    hint = f"；注意 {v}℃ 恰好是{d.name}的最低气温，疑似最高/最低写反"
                findings.append(Finding(
                    rule_id=R_TEMP_HIGH, severity=SEVERITY_ERROR,
                    sentence_index=s.idx, sentence_text=s.text,
                    phrase=t.raw, start=t.start, end=t.end,
                    message=(
                        f"“{t.raw}”的最高气温为 {v}℃，与{d.name}格点口径最高气温 "
                        f"{d.tmax_int}℃（格点原始最高 {d.tmax}℃）不一致{hint}。"
                    ),
                    expected=f"最高气温{d.tmax_int}度",
                    suggestion=f"改为“最高气温{d.tmax_int}度”",
                    district=d.name,
                ))

        for t in lows:
            if id(t) in swap_handled:
                continue
            d = bundle.get(resolver.resolve(t.start, s.idx) or "")
            if d is None:
                continue
            v = t.values[0]
            if v != d.tmin_int:
                hint = ""
                if v == d.tmax_int:
                    hint = f"；注意 {v}℃ 恰好是{d.name}的最高气温，疑似最高/最低写反"
                findings.append(Finding(
                    rule_id=R_TEMP_LOW, severity=SEVERITY_ERROR,
                    sentence_index=s.idx, sentence_text=s.text,
                    phrase=t.raw, start=t.start, end=t.end,
                    message=(
                        f"“{t.raw}”的最低气温为 {v}℃，与{d.name}格点口径最低气温 "
                        f"{d.tmin_int}℃（格点原始最低 {d.tmin}℃）不一致{hint}。"
                    ),
                    expected=f"最低气温{d.tmin_int}度",
                    suggestion=f"改为“最低气温{d.tmin_int}度”",
                    district=d.name,
                ))

        for t in ranges:
            d = bundle.get(resolver.resolve(t.start, s.idx) or "")
            if d is None:
                continue
            a, b = t.values
            if a == d.tmax_int and b == d.tmin_int:
                findings.append(Finding(
                    rule_id=R_TEMP_SWAPPED, severity=SEVERITY_ERROR,
                    sentence_index=s.idx, sentence_text=s.text,
                    phrase=t.raw, start=t.start, end=t.end,
                    message=(
                        f"温度区间“{t.raw}”把最高/最低写反了；{d.name}应为 "
                        f"{d.tmin_int}到{d.tmax_int}度（最低到最高）。"
                    ),
                    expected=f"{d.tmin_int}到{d.tmax_int}度",
                    suggestion=f"改为“{d.tmin_int}到{d.tmax_int}度”",
                    district=d.name,
                ))
            elif a > b:
                findings.append(Finding(
                    rule_id=R_TEMP_ORDER, severity=SEVERITY_ERROR,
                    sentence_index=s.idx, sentence_text=s.text,
                    phrase=t.raw, start=t.start, end=t.end,
                    message=f"温度区间“{t.raw}”下限大于上限，区间顺序颠倒。",
                    expected=f"{d.tmin_int}到{d.tmax_int}度",
                    suggestion=f"按最低到最高书写为“{d.tmin_int}到{d.tmax_int}度”",
                    district=d.name,
                ))
            elif a != d.tmin_int or b != d.tmax_int:
                findings.append(Finding(
                    rule_id=R_TEMP_RANGE, severity=SEVERITY_ERROR,
                    sentence_index=s.idx, sentence_text=s.text,
                    phrase=t.raw, start=t.start, end=t.end,
                    message=(
                        f"温度区间“{t.raw}”与{d.name}数据不符；口径为最低 {d.tmin_int}℃、"
                        f"最高 {d.tmax_int}℃。"
                    ),
                    expected=f"{d.tmin_int}到{d.tmax_int}度",
                    suggestion=f"改为“{d.tmin_int}到{d.tmax_int}度”",
                    district=d.name,
                ))

    return findings


# ---------------------------------------------------------------- 降水概率数值

def check_pop_values(ana: TextAnalysis, bundle: ForecastBundle, policy: Policy,
                     resolver: DistrictResolver) -> List[Finding]:
    if not policy.check_pop_value:
        return []
    findings: List[Finding] = []
    for p in ana.pops:
        dname = resolver.resolve(p.start, p.sentence_idx)
        d = bundle.get(dname) if dname else None
        if d is None:
            continue
        if p.value != d.pop:
            findings.append(Finding(
                rule_id=R_POP_VALUE, severity=SEVERITY_ERROR,
                sentence_index=p.sentence_idx,
                sentence_text=_sentence_text(ana, p.sentence_idx),
                phrase=p.raw, start=p.start, end=p.end,
                message=(
                    f"稿中降水概率为 {p.value}%，与{d.name}格点数据 {d.pop}% 不一致。"
                ),
                expected=f"降水概率{d.pop}%",
                suggestion=f"改为“降水概率{d.pop}%”",
                district=d.name,
            ))
    return findings


# ---------------------------------------------------------------- 降水措辞与量级

def check_rainwording(ana: TextAnalysis, bundle: ForecastBundle, policy: Policy,
                      resolver: DistrictResolver) -> List[Finding]:
    findings: List[Finding] = []
    for r in ana.rains:
        if r.negated:
            continue
        dname = resolver.resolve(r.start, r.sentence_idx)
        d = bundle.get(dname) if dname else None
        if d is None:
            # 无法归属到具体区县的数据，不做概率门槛判定（避免误报）
            continue
        sent = _sentence_text(ana, r.sentence_idx)
        band = policy.pop_band(d.pop)

        if band == "forbid":
            findings.append(Finding(
                rule_id=R_RAIN_FORBID, severity=SEVERITY_ERROR,
                sentence_index=r.sentence_idx, sentence_text=sent,
                phrase=r.term, start=r.start, end=r.end,
                message=(
                    f"小句“{r.clause_text}”出现降水措辞“{r.term}”，但{d.name}降水概率仅 "
                    f"{d.pop}%，低于本台门槛 {policy.rain_pop_forbid_below}%："
                    f"降水可能性低，广播稿不得作降水表述。数据天气现象为“{d.weather}”。"
                ),
                expected=f"降水概率<{policy.rain_pop_forbid_below}% 时只写晴/多云/无降水",
                suggestion=f"删除降水措辞，按数据改写为“{d.weather}”类表述",
                district=d.name,
            ))
        elif band == "hedge":
            if not r.hedge or r.term not in HEDGE_ALLOWED_TERMS:
                findings.append(Finding(
                    rule_id=R_RAIN_HEDGE, severity=SEVERITY_ERROR,
                    sentence_index=r.sentence_idx, sentence_text=sent,
                    phrase=r.term, start=r.start, end=r.end,
                    message=(
                        f"小句“{r.clause_text}”对“{r.term}”作了肯定表述，但{d.name}降水概率为 "
                        f"{d.pop}%，处于 {policy.rain_pop_forbid_below}%–"
                        f"{policy.rain_pop_direct_min - 1}% 区间，未达到肯定说“有雨”的门槛 "
                        f"{policy.rain_pop_direct_min}%；该区间只允许带“可能/局部/零星/短时”"
                        f"限定的弱降水说法。"
                    ),
                    expected=f"{policy.rain_pop_forbid_below}%–{policy.rain_pop_direct_min - 1}% 仅允许不确定表述",
                    suggestion="改为“局部可能有零星阵雨”或“局部短时阵雨”之类带限定的说法",
                    district=d.name,
                ))

        # 量级词与 24h 降水量核对（有实测量级降水时才核对，0.0mm 不核对）
        if r.term in RAIN_INTENSITY_TERMS and d.precip_mm >= 0.1:
            if r.term in ("小雪", "中雪", "大雪", "暴雪"):
                expected_grade = d.snow_grade_for_mm(d.precip_mm)
                standard = "GB/T 28592-2012 降雪等级"
            else:
                expected_grade, standard = policy.rain_grade_for_mm(d.precip_mm)
            if expected_grade != "—" and r.term != expected_grade:
                findings.append(Finding(
                    rule_id=R_RAIN_INTENSITY, severity=SEVERITY_ERROR,
                    sentence_index=r.sentence_idx, sentence_text=sent,
                    phrase=r.term, start=r.start, end=r.end,
                    message=(
                        f"雨量量级词“{r.term}”与{d.name} 24小时降水量 {d.precip_mm}mm 不符；"
                        f"按{standard}，该降水量对应“{expected_grade}”。"
                    ),
                    expected=expected_grade,
                    suggestion=f"把“{r.term}”改为“{expected_grade}”",
                    district=d.name,
                ))
    return findings


# ---------------------------------------------------------------- 覆盖度

def check_coverage(ana: TextAnalysis, bundle: ForecastBundle, policy: Policy) -> List[Finding]:
    if not policy.check_coverage:
        return []
    present = {o.name for o in ana.districts}
    findings: List[Finding] = []
    for name in bundle.district_names():
        if name not in present:
            findings.append(Finding(
                rule_id=R_DISTRICT_MISSING, severity=SEVERITY_WARNING,
                sentence_index=-1, sentence_text="",
                phrase=name, start=-1, end=-1,
                message=f"稿中未出现区县“{name}”，但格点预报数据包含该区县，广播稿应逐区县覆盖。",
                expected=name,
                suggestion=f"补充“{name}：……”预报段",
                district=name,
            ))
    return findings


def run_all_checks(ana: TextAnalysis, bundle: ForecastBundle,
                    policy: Optional[Policy] = None) -> List[Finding]:
    policy = policy or DEFAULT_POLICY
    resolver = DistrictResolver(ana)
    findings: List[Finding] = []
    findings += check_winds(ana, bundle, policy, resolver)
    findings += check_temps(ana, bundle, policy, resolver)
    findings += check_pop_values(ana, bundle, policy, resolver)
    findings += check_rainwording(ana, bundle, policy, resolver)
    findings += check_coverage(ana, bundle, policy)
    findings.sort(key=lambda f: (f.sentence_index if f.sentence_index >= 0 else 10_000,
                                 f.start if f.start >= 0 else 0,
                                 f.rule_id))
    return findings
