"""广播稿中文文本解析：分句、分小句、抽取风/温/降水概率/降水词实体。

所有实体都带在原文中的字符偏移（Python 字符串按码位计数，与 Read 看到的
字符位置一致），校验器据此给出"第几句、哪个词、位置区间"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .policy import (
    HEDGE_MARKERS,
    NEGATION_PHRASES,
    RAIN_TERMS,
    WIND_DIR_ALIASES,
)

# ---------------------------------------------------------------- 分句/分小句

_SENTENCE_RE = re.compile(r"[^。！？!?；;\n\r]+(?:[。！？!?；;\n\r]+)?")
_CLAUSE_RE = re.compile(r"[^，,、：:]+(?:[，,、：:]+)?")


@dataclass
class Sentence:
    idx: int
    raw: str          # 原文切片（可能含句末标点/换行）
    text: str         # 去掉首尾空白和句末标点后的正文
    start: int
    end: int


@dataclass
class Clause:
    text: str
    start: int
    end: int
    sentence_idx: int


def split_sentences(text: str) -> List[Sentence]:
    out: List[Sentence] = []
    for i, m in enumerate(_SENTENCE_RE.finditer(text)):
        raw = m.group(0)
        body = raw.strip()
        body = body.rstrip("。！？!?；;")
        out.append(Sentence(idx=len(out), raw=raw, text=body, start=m.start(), end=m.end()))
    return out


def split_clauses(text: str, sentences: List[Sentence]) -> List[Clause]:
    clauses: List[Clause] = []
    for s in sentences:
        for m in _CLAUSE_RE.finditer(s.raw):
            ctext = m.group(0).strip().strip("，,、：:。！？!?；; \t\r\n")
            if not ctext:
                continue
            clauses.append(Clause(
                text=ctext,
                start=s.start + m.start(),
                end=s.start + m.end(),
                sentence_idx=s.idx,
            ))
    return clauses


def clause_at(clauses: List[Clause], pos: int) -> Optional[Clause]:
    for c in clauses:
        if c.start <= pos < c.end:
            return c
    # 退化：落在标点上时找最近的前一个小句
    best = None
    for c in clauses:
        if c.end <= pos + 1:
            best = c
    return best


# ---------------------------------------------------------------- 实体结构

@dataclass
class WindMention:
    raw: str
    start: int
    end: int
    a: Optional[int]
    b: Optional[int]            # None 表示单级
    is_range: bool
    direction: Optional[str]     # 归一化 8 方位
    dir_raw: Optional[str]
    dir_start: Optional[int]
    dir_end: Optional[int]
    is_gust: bool
    sentence_idx: int
    clause_start: int


@dataclass
class TempMention:
    kind: str                   # "high" / "low" / "range"
    raw: str
    start: int
    end: int
    values: Tuple[int, ...]     # labeled: (value,)；range: (low, high) 按文本顺序
    label: Optional[str]        # 原始标签，如"最高气温"
    sentence_idx: int
    clause_start: int


@dataclass
class PopMention:
    value: int
    raw: str
    start: int
    end: int
    sentence_idx: int


@dataclass
class RainMention:
    term: str
    start: int
    end: int
    sentence_idx: int
    clause_text: str
    clause_start: int
    negated: bool
    hedge: Optional[str]         # 命中的限定词
    before_text: str             # 同小句内、现象词之前的文本


@dataclass
class DistrictOccurrence:
    name: str
    start: int
    end: int
    sentence_idx: int


@dataclass
class TextAnalysis:
    text: str
    sentences: List[Sentence]
    clauses: List[Clause]
    winds: List[WindMention] = field(default_factory=list)
    temps: List[TempMention] = field(default_factory=list)
    pops: List[PopMention] = field(default_factory=list)
    rains: List[RainMention] = field(default_factory=list)
    districts: List[DistrictOccurrence] = field(default_factory=list)

    def sentence(self, idx: int) -> Optional[Sentence]:
        return self.sentences[idx] if 0 <= idx < len(self.sentences) else None


# ---------------------------------------------------------------- 正则

_GRADE_RE = re.compile(
    r"(?P<a>\d{1,2})\s*"
    r"(?:(?P<sep>[到至～~–\-—])\s*(?P<b>\d{1,2})\s*)?"
    r"级"
)

_DIR_RE = re.compile(r"(东北|西北|东南|西南|北|南|东|西)\s*风?")

_LABELED_TEMP_RE = re.compile(
    r"(?P<label>最高气温|最高温度|白天最高气温|夜间最高气温|最高温|最高|"
    r"最低气温|最低温度|白天最低气温|夜间最低气温|最低温|最低)"
    r"\s*(?:为|是|达|到|有)?\s*"
    r"(?P<sign>[－\-])?\s*(?P<num>\d{1,2})\s*"
    r"(?P<unit>℃|°C|°c|°|摄氏度|度)?"
)

_TEMP_RANGE_RE = re.compile(
    r"(?P<a_sign>[－\-])?\s*(?P<a>\d{1,2})\s*(?P<u1>℃|°C|°c|°|摄氏度|度)?\s*"
    r"[到至～~–\-—]{1,2}\s*"
    r"(?P<b_sign>[－\-])?\s*(?P<b>\d{1,2})\s*(?P<u2>℃|°C|°c|°|摄氏度|度)?"
)

_POP_RE = re.compile(r"降水概率\s*(?:为|是|达)?\s*(?P<v>\d{1,3})\s*(?:%|％)?")

_RAIN_RE = re.compile("|".join(re.escape(t) for t in RAIN_TERMS))

_NEG_TAIL_RE = re.compile(r"(?:没有|没|无|不|未)\s*[会能]?\s*[有下]?\s*$")

_RAIN_NOUN_SUFFIX = frozenset("具衣帽伞鞋靴")


def _to_int(sign: Optional[str], num: str) -> int:
    v = int(num)
    return -v if sign else v


# ---------------------------------------------------------------- 主解析

def analyze(text: str, district_names: Optional[List[str]] = None) -> TextAnalysis:
    sentences = split_sentences(text)
    clauses = split_clauses(text, sentences)
    ana = TextAnalysis(text=text, sentences=sentences, clauses=clauses)

    sent_of_pos = _sentence_index_map(sentences)

    # 区县名出现位置（长名优先，避免短名是长名子串时重复）
    if district_names:
        for name in sorted(set(district_names), key=len, reverse=True):
            for m in re.finditer(re.escape(name), text):
                ana.districts.append(DistrictOccurrence(
                    name=name, start=m.start(), end=m.end(),
                    sentence_idx=sent_of_pos[m.start()],
                ))
        ana.districts.sort(key=lambda d: d.start)

    _parse_winds(ana, sent_of_pos)
    _parse_temps(ana, clauses, sent_of_pos)
    _parse_pops(ana, sent_of_pos)
    _parse_rains(ana, clauses, sent_of_pos)
    return ana


def _sentence_index_map(sentences: List[Sentence]) -> Dict[int, int]:
    """字符位置 -> 句子序号（按句子区间二分太麻烦，稿子里句子不多，线性建映射）。"""
    mapping: Dict[int, int] = {}
    for s in sentences:
        for p in range(s.start, max(s.end, s.start + 1)):
            mapping[p] = s.idx
    return mapping


def _sent_idx(sentences: List[Sentence], pos: int, sent_map: Dict[int, int]) -> int:
    if pos in sent_map:
        return sent_map[pos]
    for s in sentences:
        if s.start <= pos < s.end:
            return s.idx
    return len(sentences) - 1 if sentences else -1


def _parse_winds(ana: TextAnalysis, sent_map: Dict[int, int]) -> None:
    for m in _GRADE_RE.finditer(ana.text):
        a = int(m.group("a"))
        b = int(m.group("b")) if m.group("b") is not None else None
        clause = clause_at(ana.clauses, m.start())
        clause_start = clause.start if clause else m.start()
        prefix = ana.text[clause_start:m.start()]

        direction = dir_raw = None
        dir_start = dir_end = None
        dm_matches = list(_DIR_RE.finditer(prefix))
        if dm_matches:
            dm = dm_matches[-1]  # 离级数最近的风向
            dir_raw = dm.group(0)
            direction = WIND_DIR_ALIASES.get(dm.group(1), dm.group(1))
            dir_start = clause_start + dm.start()
            dir_end = clause_start + dm.end()

        is_gust = bool(re.search(r"阵风\s*$", prefix)) or ("阵风" in prefix[-6:])

        ana.winds.append(WindMention(
            raw=m.group(0), start=m.start(), end=m.end(),
            a=a, b=b, is_range=b is not None,
            direction=direction, dir_raw=dir_raw,
            dir_start=dir_start, dir_end=dir_end,
            is_gust=is_gust,
            sentence_idx=_sent_idx(ana.sentences, m.start(), sent_map),
            clause_start=clause_start,
        ))


def _parse_temps(ana: TextAnalysis, clauses: List[Clause], sent_map: Dict[int, int]) -> None:
    consumed: List[Tuple[int, int]] = []  # 已被标签温度占用的区间，避免区间正则重复

    def overlaps_consumed(s: int, e: int) -> bool:
        return any(not (e <= cs or s >= ce) for cs, ce in consumed)

    # 1) 带"最高/最低"标签的温度
    for m in _LABELED_TEMP_RE.finditer(ana.text):
        val = _to_int(m.group("sign"), m.group("num"))
        consumed.append((m.start(), m.end()))
        clause = clause_at(clauses, m.start())
        ana.temps.append(TempMention(
            kind="high" if "最高" in m.group("label") else "low",
            raw=m.group(0), start=m.start(), end=m.end(),
            values=(val,), label=m.group("label"),
            sentence_idx=_sent_idx(ana.sentences, m.start(), sent_map),
            clause_start=clause.start if clause else m.start(),
        ))

    # 2) "X到Y度"式区间温度（要求带温度单位，或所在小句含"气温/温度"）
    for m in _TEMP_RANGE_RE.finditer(ana.text):
        if overlaps_consumed(m.start(), m.end()):
            continue
        clause = clause_at(clauses, m.start())
        ctext = clause.text if clause else ""
        has_unit = bool(m.group("u1") or m.group("u2"))
        if not has_unit and ("气温" not in ctext and "温度" not in ctext):
            continue  # 多半是日期/编号/风力区间等，不是温度
        a = _to_int(m.group("a_sign"), m.group("a"))
        b = _to_int(m.group("b_sign"), m.group("b"))
        ana.temps.append(TempMention(
            kind="range", raw=m.group(0), start=m.start(), end=m.end(),
            values=(a, b), label=None,
            sentence_idx=_sent_idx(ana.sentences, m.start(), sent_map),
            clause_start=clause.start if clause else m.start(),
        ))


def _parse_pops(ana: TextAnalysis, sent_map: Dict[int, int]) -> None:
    for m in _POP_RE.finditer(ana.text):
        ana.pops.append(PopMention(
            value=int(m.group("v")), raw=m.group(0),
            start=m.start(), end=m.end(),
            sentence_idx=_sent_idx(ana.sentences, m.start(), sent_map),
        ))


def _parse_rains(ana: TextAnalysis, clauses: List[Clause], sent_map: Dict[int, int]) -> None:
    for m in _RAIN_RE.finditer(ana.text):
        term = m.group(0)
        # "降水概率"里的"降水"不是降水措辞
        if term in ("降水", "降雨") and ana.text[m.end():m.end() + 2] == "概率":
            continue
        # 裸"雨/雪"构成物品词（雨具、雨伞、雨衣、雪鞋……）时不算
        if term in ("雨", "雪") and m.end() < len(ana.text) and ana.text[m.end()] in _RAIN_NOUN_SUFFIX:
            continue

        clause = clause_at(clauses, m.start())
        ctext = clause.text if clause else ana.text
        cstart = clause.start if clause else 0
        before = ana.text[cstart:m.start()]

        negated = any(mark in before for mark in NEGATION_PHRASES)
        if not negated and _NEG_TAIL_RE.search(before):
            negated = True

        hedge = None
        for h in HEDGE_MARKERS:
            if h in before:
                hedge = h
                break

        ana.rains.append(RainMention(
            term=term, start=m.start(), end=m.end(),
            sentence_idx=_sent_idx(ana.sentences, m.start(), sent_map),
            clause_text=ctext, clause_start=cstart,
            negated=negated, hedge=hedge, before_text=before,
        ))
