"""播报用语门槛（气象行业惯例 + 台里定制口径）。

本模块是全服务唯一的"口径事实来源"：校验器、提示词、修复建议都从这里取阈值。
台里若要调整门槛（例如把"肯定说有雨"的概率线从 50% 改成 60%），
只需修改 ``Policy`` 默认值或在调用时传入自定义 ``Policy``，不需要改规则代码。

门槛依据
--------
1. 风力等级采用 GB/T 28591-2012《风力等级》（蒲福风级）。
   广播稿中风力区间只允许写**相邻两级**（如"3到4级"），不得跨级
   （如"3到6级"）——跨级写法会夸大风力变化幅度，也是各级气象台
   广播稿审核中常见的退稿项。
2. 降水概率（PoP）的口语化门槛由本台按业务惯例划定：
   - < ``rain_pop_forbid_below`` (默认 20%)：降水可能性低，稿中不得出现
     "雨/阵雨/降水"等降水措辞（"无雨""没有降水"等否定表述除外）；
   - [20%, ``rain_pop_direct_min``)（默认 20%~50%）：只能作概率性、
     局地性表述，必须带"可能/局部/零星/短时/偶尔"等限定词，且现象词
     限于"阵雨/小雨"等弱降水；
   - >= ``rain_pop_direct_min`` (默认 50%)：降水与不降水可能性相当或
     更大，允许肯定表述"有雨/降雨/中雨……"。
   50% 对应概率预报中"概率过半"的通行语义；20% 对应"小概率、不宜主动
   报降水"的服务口径。
3. 降水量等级采用 GB/T 28592-2012《降水量等级》，按 24 小时降水量（mm）
   核对"小雨/中雨/大雨/暴雨……"等量级词；降雪同理（降雪量按融化水当量）。
4. 气温一律以数据中的最高/最低气温为准，广播口语用整数度（四舍五入），
   严禁最高、最低倒置；"X到Y度"区间按"最低到最高"的口语顺序书写。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Tuple


# 8 方位风向归一化表（文本可能写"北风/北/偏北风"等，这里只收规范写法）
WIND_DIRECTIONS_8: Tuple[str, ...] = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")

# 风向文本 -> 规范方位（用于把"东北风"归一为"东北"）
WIND_DIR_ALIASES = {
    "北风": "北", "北": "北",
    "东北风": "东北", "东北": "东北",
    "东风": "东", "东": "东",
    "东南风": "东南", "东南": "东南",
    "南风": "南", "南": "南",
    "西南风": "西南", "西南": "西南",
    "西风": "西", "西": "西",
    "西北风": "西北", "西北": "西北",
}

# 24h 降水量等级带（GB/T 28592-2012），单位 mm；区间左闭右开，末档上不封顶
RAIN_GRADE_BANDS_24H: Tuple[Tuple[str, float, float], ...] = (
    ("小雨", 0.1, 10.0),
    ("中雨", 10.0, 25.0),
    ("大雨", 25.0, 50.0),
    ("暴雨", 50.0, 100.0),
    ("大暴雨", 100.0, 250.0),
    ("特大暴雨", 250.0, float("inf")),
)

SNOW_GRADE_BANDS_24H: Tuple[Tuple[str, float, float], ...] = (
    ("小雪", 0.1, 2.5),
    ("中雪", 2.5, 5.0),
    ("大雪", 5.0, 10.0),
    ("暴雪", 10.0, float("inf")),
)

# 降水现象词，按长度降序排列，保证"特大暴雨"优先于"暴雨"被匹配
RAIN_TERMS: Tuple[str, ...] = (
    "特大暴雨", "大暴雨", "暴雨", "大雨", "中雨", "小雨",
    "雷阵雨", "阵雨", "雨夹雪", "冻雨",
    "小雪", "中雪", "大雪", "暴雪",
    "降雨", "降水", "下雨", "有雨",
    "雨", "雪",
)

# 带量级的降水词（需要与降水量 mm 核对）
RAIN_INTENSITY_TERMS: Tuple[str, ...] = (
    "特大暴雨", "大暴雨", "暴雨", "大雨", "中雨", "小雨",
    "小雪", "中雪", "大雪", "暴雪",
)

# 概率不足时允许的"不确定/局地"限定词
HEDGE_MARKERS: Tuple[str, ...] = (
    "可能", "也许", "或许", "大概", "局部", "局地", "零星",
    "偶有", "偶尔", "短时", "阵性", "不定时", "分散性",
)

# 概率在 [20,50) 区间时，即便带了限定词也只允许弱降水现象
HEDGE_ALLOWED_TERMS: frozenset = frozenset({
    "阵雨", "雷阵雨", "小雨", "雨", "雪", "小雪", "雨夹雪",
})

# 否定降水的表述（解析器在现象词前的同小句窗口内匹配，命中则该降水词不算违规）
# 注意："晴/多云"这类天气词不能放进否定窗口，否则"晴转小雨"会被误判为否定。
NEGATION_PHRASES: Tuple[str, ...] = (
    "无雨", "没有雨", "无降水", "没有降水", "不下雨", "不会下雨", "无雪", "没有雪",
)

# 裸"雨/雪"字后接这些字时是物品词，不是天气现象（如雨具、雨伞、雨衣、雪鞋）
RAIN_NOUN_SUFFIXES: frozenset = frozenset("具衣帽伞鞋靴")


@dataclass(frozen=True)
class Policy:
    """播报合规门槛。全部字段都可按台里口径覆盖。"""

    # 风力
    wind_range_must_be_adjacent: bool = True
    min_wind_grade: int = 0
    max_wind_grade: int = 17  # 蒲福风级上限 17（台风级以上）

    # 降水概率门槛（百分比整数）
    rain_pop_forbid_below: int = 20    # < 20：禁止降水措辞
    rain_pop_direct_min: int = 50      # >= 50：允许肯定表述"有雨"

    # 气温
    temp_round: str = "nearest_int"    # 格点浮点气温 -> 广播整数的取整方式

    # 校验开关（方便台里先只开硬规则）
    check_coverage: bool = True
    check_pop_value: bool = True

    extra_hedge_markers: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def hedge_markers(self) -> Tuple[str, ...]:
        return HEDGE_MARKERS + tuple(self.extra_hedge_markers)

    def pop_band(self, pop: int) -> str:
        """返回降水概率所处的口径区间：``forbid`` / ``hedge`` / ``direct``。"""
        if pop < self.rain_pop_forbid_below:
            return "forbid"
        if pop < self.rain_pop_direct_min:
            return "hedge"
        return "direct"

    def rain_grade_for_mm(self, mm: float) -> Tuple[str, str]:
        """按 24h 降水量返回 (量级词, 等级标准名)。雪量按同一函数粗略处理由调用方区分。"""
        for name, lo, hi in RAIN_GRADE_BANDS_24H:
            if lo <= mm < hi:
                return name, "GB/T 28592-2012 24h 降水量等级"
        return "—", ""

    def snow_grade_for_mm(self, mm: float) -> str:
        for name, lo, hi in SNOW_GRADE_BANDS_24H:
            if lo <= mm < hi:
                return name
        return "—"

    def wording_standard(self) -> str:
        """供提示词使用的门槛说明文本。"""
        return (
            "【播报用语硬性门槛】\n"
            f"1. 风力：只能写蒲福风级，区间必须是相邻两级（如 3到4级、4到5级），"
            f"严禁跨级（如 3到6级）；风向、级数必须与给定数据一致。\n"
            f"2. 降水概率：低于 {self.rain_pop_forbid_below}% 时不得出现任何降水措辞"
            f"（只能说晴/多云/无降水）；{self.rain_pop_forbid_below}%–{self.rain_pop_direct_min - 1}% 时"
            f"只能写带“可能/局部/零星/短时”限定的弱降水（如“局部可能有零星阵雨”），"
            f"不得肯定说“有雨”；达到 {self.rain_pop_direct_min}% 及以上才可以肯定表述有雨。\n"
            f"3. 雨量量级必须与 24 小时降水量一致："
            f"0.1–9.9mm 小雨、10.0–24.9mm 中雨、25.0–49.9mm 大雨、"
            f"50.0–99.9mm 暴雨（GB/T 28592-2012）。\n"
            f"4. 气温：最高气温、最低气温必须与数据逐字对应（整数摄氏度），"
            f"严禁写反；“X到Y度”区间按最低到最高书写。\n"
            f"5. 稿中写出的“降水概率 NN%”必须与数据一致。\n"
            f"6. 每个区县都要覆盖，区县名必须与数据中的名称完全一致。"
        )


DEFAULT_POLICY = Policy()
