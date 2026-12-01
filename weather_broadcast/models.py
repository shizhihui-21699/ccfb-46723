"""格点预报数据模型、加载与"区县播报口径"汇总。

台里的格点预报通常一个区县有多个格点；广播稿按区县播出时需要一套
确定性的口径值。本模块规定：

- 气温（最高/最低）、风向、降水概率、降水量、天气现象：取
  ``is_representative=true`` 的代表格点（一般是区县城关/国家站）；
- 风力级数区间：取该区县全部格点 ``wind_grade`` 的最小值/最大值，
  正常数据跨度应恰为相邻两级；若跨度大于 1，加载时给出数据质量告警
  （校验器仍会按稿子实际写法执法）。

提示词和合规校验器使用同一个 ``DistrictForecast``，保证"给模型的数据"
和"核对稿子的数据"是同一套口径。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class GridPoint:
    id: str
    lon: float
    lat: float
    tmax: float
    tmin: float
    wind_dir: str
    wind_grade: int
    pop: int
    precip_mm: float
    weather: str
    is_representative: bool = False

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "GridPoint":
        return cls(
            id=str(d["id"]),
            lon=float(d["lon"]),
            lat=float(d["lat"]),
            tmax=float(d["tmax"]),
            tmin=float(d["tmin"]),
            wind_dir=str(d["wind_dir"]),
            wind_grade=int(d["wind_grade"]),
            pop=int(d["pop"]),
            precip_mm=float(d["precip_mm"]),
            weather=str(d["weather"]),
            is_representative=bool(d.get("is_representative", False)),
        )


@dataclass
class DistrictForecast:
    name: str
    seat: str
    grid_points: List[GridPoint]
    # 以下为汇总后的播报口径值
    tmax: float
    tmin: float
    wind_dir: str
    wind_lo: int
    wind_hi: int
    pop: int
    precip_mm: float
    weather: str
    data_warnings: List[str] = field(default_factory=list)

    @property
    def tmax_int(self) -> int:
        """广播口语整数气温（四舍五入，支持负值）。"""
        return round_half_up(self.tmax)

    @property
    def tmin_int(self) -> int:
        return round_half_up(self.tmin)

    @property
    def wind_pair_text(self) -> str:
        if self.wind_lo == self.wind_hi:
            return f"{self.wind_lo}级"
        return f"{self.wind_lo}到{self.wind_hi}级"

    def to_broadcast_dict(self) -> Dict[str, Any]:
        """给大模型的"播报口径表"单行。"""
        return {
            "区县": self.name,
            "代表格点": self.seat,
            "最高气温(℃)": self.tmax_int,
            "最低气温(℃)": self.tmin_int,
            "风向": self.wind_dir,
            "风力": self.wind_pair_text,
            "降水概率(%)": self.pop,
            "24h降水量(mm)": self.precip_mm,
            "天气现象": self.weather,
        }


@dataclass
class ForecastBundle:
    city: str
    station: str
    issue_time: str
    issue_text: str
    forecast_date: str
    forecast_date_text: str
    period_text: str
    valid_window: str
    districts: List[DistrictForecast]
    raw: Dict[str, Any]

    def district_names(self) -> List[str]:
        return [d.name for d in self.districts]

    def get(self, name: str) -> Optional[DistrictForecast]:
        for d in self.districts:
            if d.name == name:
                return d
        return None

    def to_prompt_payload(self) -> Dict[str, Any]:
        """构造给模型的完整数据：原始格点 + 确定性口径表。"""
        return {
            "发布单位": self.station,
            "发布时间": self.issue_text,
            "预报日期": self.forecast_date_text,
            "预报时段": self.period_text,
            "有效时段": self.valid_window,
            "区县播报口径表": [d.to_broadcast_dict() for d in self.districts],
            "原始格点预报": self.raw.get("districts", []),
            "口径说明": (
                "“区县播报口径表”是本服务按代表格点+格点风力极值汇总的播出口径，"
                "稿中每个区县的气温、风向、风力、降水概率必须与该表严格一致；"
                "“原始格点预报”用于描述区县内部差异（如山区局部更强），"
                "但不得据此写出与口径表冲突的数值。"
            ),
        }


def round_half_up(x: float) -> int:
    """中文广播常用的四舍五入（Python 内置 round 是银行家舍入，这里不用）。"""
    if x >= 0:
        return int(math.floor(x + 0.5))
    return -int(math.floor(-x + 0.5))


def aggregate_district(raw: Dict[str, Any]) -> DistrictForecast:
    points = [GridPoint.from_dict(g) for g in raw.get("grid_points", [])]
    if not points:
        raise ValueError(f"区县 {raw.get('name')} 没有格点数据")

    reps = [p for p in points if p.is_representative]
    rep = reps[0] if reps else points[0]

    warnings: List[str] = []
    grades = [p.wind_grade for p in points]
    wind_lo, wind_hi = min(grades), max(grades)
    if wind_hi - wind_lo > 1:
        warnings.append(
            f"区县 {raw.get('name')} 格点风力跨度为 {wind_lo}~{wind_hi} 级（超过相邻两级），"
            "播报口径需人工确认；校验器仍按稿子实际区间执法。"
        )
    if not any(p.is_representative for p in points):
        warnings.append(f"区县 {raw.get('name')} 未标记 is_representative 代表格点，已取第一个格点 {rep.id} 作为口径。")

    return DistrictForecast(
        name=str(raw["name"]),
        seat=str(raw.get("seat", rep.id)),
        grid_points=points,
        tmax=rep.tmax,
        tmin=rep.tmin,
        wind_dir=rep.wind_dir,
        wind_lo=wind_lo,
        wind_hi=wind_hi,
        pop=rep.pop,
        precip_mm=rep.precip_mm,
        weather=rep.weather,
        data_warnings=warnings,
    )


def load_bundle(path: str | Path) -> ForecastBundle:
    p = Path(path)
    with p.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    districts = [aggregate_district(d) for d in raw.get("districts", [])]
    return ForecastBundle(
        city=str(raw.get("city", "")),
        station=str(raw.get("station", "")),
        issue_time=str(raw.get("issue_time", "")),
        issue_text=str(raw.get("issue_text", "")),
        forecast_date=str(raw.get("forecast_date", "")),
        forecast_date_text=str(raw.get("forecast_date_text", raw.get("forecast_date", ""))),
        period_text=str(raw.get("period_text", "明天")),
        valid_window=str(raw.get("valid_window", "")),
        districts=districts,
        raw=raw,
    )


def bundle_from_dict(raw: Dict[str, Any]) -> ForecastBundle:
    districts = [aggregate_district(d) for d in raw.get("districts", [])]
    return ForecastBundle(
        city=str(raw.get("city", "")),
        station=str(raw.get("station", "")),
        issue_time=str(raw.get("issue_time", "")),
        issue_text=str(raw.get("issue_text", "")),
        forecast_date=str(raw.get("forecast_date", "")),
        forecast_date_text=str(raw.get("forecast_date_text", raw.get("forecast_date", ""))),
        period_text=str(raw.get("period_text", "明天")),
        valid_window=str(raw.get("valid_window", "")),
        districts=districts,
        raw=raw,
    )


def default_sample_path() -> Path:
    """仓库内置样例数据路径（相对本包向上找）。"""
    return Path(__file__).resolve().parent.parent / "data" / "grid_forecast_yunzhou.json"
