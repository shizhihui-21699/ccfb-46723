"""合规规则与精确定位测试：用内置样例数据 + 植入问题稿逐条验证。"""

import unittest
from collections import Counter

from weather_broadcast.checker import check_broadcast
from weather_broadcast.models import bundle_from_dict, load_bundle, default_sample_path
from weather_broadcast.mock_server import PLANTED_BAD_SCRIPT, render_good_script
from weather_broadcast.policy import Policy
from weather_broadcast.rules import (
    R_RAIN_FORBID, R_RAIN_HEDGE, R_RAIN_INTENSITY, R_TEMP_SWAPPED,
    R_WIND_ADJACENT, R_WIND_DIR, R_TEMP_HIGH,
)

BUNDLE = load_bundle(default_sample_path())
GOOD_SCRIPT = render_good_script(BUNDLE)


def rule_counter(report):
    return Counter(f.rule_id for f in report.findings)


class TestPlantedBadScript(unittest.TestCase):
    """mock-bad 返回的问题稿必须被精确挑出 8 处问题。"""

    def setUp(self):
        self.report = check_broadcast(PLANTED_BAD_SCRIPT, BUNDLE)

    def test_exact_rule_set(self):
        counts = rule_counter(self.report)
        expected = Counter({
            R_WIND_ADJACENT: 1,        # 云城区 3到6级 跨级
            R_TEMP_HIGH: 1,            # 云城区 最高21 vs 19
            R_RAIN_FORBID: 1,         # 云城区 15% 写小雨
            R_RAIN_HEDGE: 1,           # 河阳区 35% 肯定写阵雨
            R_WIND_DIR: 1,             # 河阳区 东南 vs 东北
            R_RAIN_INTENSITY: 2,       # 青溪 小雨->中雨；松山 中雨->小雨
            R_TEMP_SWAPPED: 1,        # 青溪 最高/最低整对写反
        })
        self.assertEqual(counts, expected, msg=f"实际规则分布: {counts}")
        self.assertEqual(len(self.report.errors), 8)
        self.assertFalse(self.report.ok)

    def test_offsets_point_exactly_at_words(self):
        for f in self.report.findings:
            if f.start >= 0 and f.end >= 0:
                self.assertEqual(
                    PLANTED_BAD_SCRIPT[f.start:f.end], f.phrase,
                    msg=f"规则 {f.rule_id} 的偏移 [{f.start}:{f.end}] 切出的不是「{f.phrase}」",
                )

    def test_wind_adjacent_finding_location_and_fix(self):
        f = next(f for f in self.report.findings if f.rule_id == R_WIND_ADJACENT)
        self.assertEqual(f.phrase, "3到6级")
        self.assertEqual(f.district, "云城区")
        self.assertEqual(f.sentence_index, 2)  # 第 3 句是云城区段
        self.assertTrue(f.sentence_text.startswith("云城区"))
        self.assertIn("相邻两级", f.message)
        self.assertIn("3到4级", f.suggestion)

    def test_temp_high_finding(self):
        f = next(f for f in self.report.findings if f.rule_id == R_TEMP_HIGH)
        self.assertEqual(f.phrase, "最高气温21度")
        self.assertEqual(f.district, "云城区")
        self.assertIn("19", f.expected)
        self.assertIn("最高气温19度", f.suggestion)

    def test_temp_swapped_finding(self):
        f = next(f for f in self.report.findings if f.rule_id == R_TEMP_SWAPPED)
        self.assertEqual(f.phrase, "最高气温6度")
        self.assertEqual(f.district, "青溪县")
        self.assertIn("写反", f.message)
        self.assertIn("最高气温11度", f.suggestion)
        self.assertIn("最低气温6度", f.suggestion)
        # 写反的整对不应再产生两条普通数值错误
        self.assertEqual(
            [x.rule_id for x in self.report.findings
             if x.district == "青溪县" and x.rule_id.startswith("TEMP_")],
            [R_TEMP_SWAPPED],
        )

    def test_rain_pop_forbidden(self):
        f = next(f for f in self.report.findings if f.rule_id == R_RAIN_FORBID)
        self.assertEqual(f.phrase, "小雨")
        self.assertEqual(f.district, "云城区")
        self.assertIn("15%", f.message)
        self.assertIn("20%", f.message)  # 门槛值出现在说明中

    def test_rain_hedge_required(self):
        f = next(f for f in self.report.findings if f.rule_id == R_RAIN_HEDGE)
        self.assertEqual(f.phrase, "阵雨")
        self.assertEqual(f.district, "河阳区")
        self.assertIn("35%", f.message)
        self.assertIn("50%", f.message)

    def test_wind_direction(self):
        f = next(f for f in self.report.findings if f.rule_id == R_WIND_DIR)
        self.assertEqual(f.phrase, "东南风")
        self.assertEqual(f.district, "河阳区")
        self.assertIn("东北风", f.suggestion)

    def test_rain_intensity_mapping(self):
        by_phrase = {f.phrase: f for f in self.report.findings
                     if f.rule_id == R_RAIN_INTENSITY}
        self.assertEqual(by_phrase["小雨"].district, "青溪县")
        self.assertEqual(by_phrase["小雨"].expected, "中雨")   # 16mm
        self.assertEqual(by_phrase["中雨"].district, "松山县")
        self.assertEqual(by_phrase["中雨"].expected, "小雨")   # 6mm

    def test_clean_districts_have_no_findings(self):
        # 临港县、栖霞市两段是正确对照，任何规则都不应落在这两个区县
        for f in self.report.findings:
            self.assertNotIn(f.district, ("临港县", "栖霞市"),
                             msg=f"正确段落被误报: {f}")

    def test_report_json_serializable(self):
        d = self.report.to_dict()
        self.assertEqual(d["error_count"], 8)
        self.assertIn("findings", d)


class TestGoodScriptPasses(unittest.TestCase):
    def test_rendered_good_script_compliant(self):
        report = check_broadcast(GOOD_SCRIPT, BUNDLE)
        self.assertEqual(report.findings, [],
                         msg="合规稿不应有任何问题：\n" + report.format_text())
        self.assertTrue(report.compliant)

    def test_good_script_covers_all_districts(self):
        for name in BUNDLE.district_names():
            self.assertIn(name, GOOD_SCRIPT)


MINI_DATA = {
    "city": "测试市", "station": "测试市气象台",
    "issue_time": "2026-12-02T17:00:00+08:00", "issue_text": "2026年12月2日17时",
    "forecast_date": "2026-12-03", "forecast_date_text": "12月3日",
    "period_text": "明天", "valid_window": "",
    "districts": [{
        "name": "测试区", "seat": "测试站",
        "grid_points": [
            {"id": "g1", "lon": 1.0, "lat": 2.0, "is_representative": True,
             "tmax": 20.0, "tmin": 10.0, "wind_dir": "北", "wind_grade": 3,
             "pop": 45, "precip_mm": 0.0, "weather": "多云"},
            {"id": "g2", "lon": 1.1, "lat": 2.1, "is_representative": False,
             "tmax": 19.0, "tmin": 9.0, "wind_dir": "北", "wind_grade": 4,
             "pop": 48, "precip_mm": 0.2, "weather": "多云"},
        ],
    }],
}
MINI = bundle_from_dict(MINI_DATA)
CLEAN_LINE = "测试区：明天多云，北风3到4级，最高气温20度，最低气温10度，降水概率45%。"


class TestThresholdBoundaries(unittest.TestCase):
    def test_clean_base_line(self):
        r = check_broadcast(CLEAN_LINE, MINI)
        self.assertEqual(r.findings, [], msg=r.format_text())

    def test_pop_below_forbid_cannot_say_rain(self):
        data = dict(MINI_DATA)
        data["districts"] = [dict(MINI_DATA["districts"][0])]
        data["districts"][0] = dict(data["districts"][0])
        data["districts"][0]["grid_points"] = [dict(g) for g in MINI_DATA["districts"][0]["grid_points"]]
        data["districts"][0]["grid_points"][0]["pop"] = 19
        b = bundle_from_dict(data)
        r = check_broadcast("测试区：明天有小雨，北风3到4级，最高气温20度，最低气温10度，降水概率19%。", b)
        self.assertIn(R_RAIN_FORBID, rule_counter(r))

    def test_pop_20_hedge_allows_local_showers(self):
        data = dict(MINI_DATA)
        d0 = dict(MINI_DATA["districts"][0])
        d0["grid_points"] = [dict(g) for g in MINI_DATA["districts"][0]["grid_points"]]
        d0["grid_points"][0]["pop"] = 20
        data["districts"] = [d0]
        b = bundle_from_dict(data)
        text = "测试区：明天局部可能有零星阵雨，北风3到4级，最高气温20度，最低气温10度，降水概率20%。"
        r = check_broadcast(text, b)
        self.assertNotIn(R_RAIN_HEDGE, rule_counter(r), msg=r.format_text())
        self.assertNotIn(R_RAIN_FORBID, rule_counter(r))

    def test_pop_49_definite_rain_rejected(self):
        data = dict(MINI_DATA)
        d0 = dict(MINI_DATA["districts"][0])
        d0["grid_points"] = [dict(g) for g in MINI_DATA["districts"][0]["grid_points"]]
        d0["grid_points"][0]["pop"] = 49
        data["districts"] = [d0]
        b = bundle_from_dict(data)
        r = check_broadcast("测试区：明天有雨，北风3到4级，最高气温20度，最低气温10度，降水概率49%。", b)
        self.assertIn(R_RAIN_HEDGE, rule_counter(r))

    def test_pop_50_definite_rain_allowed(self):
        data = dict(MINI_DATA)
        d0 = dict(MINI_DATA["districts"][0])
        d0["grid_points"] = [dict(g) for g in MINI_DATA["districts"][0]["grid_points"]]
        d0["grid_points"][0]["pop"] = 50
        d0["grid_points"][0]["precip_mm"] = 2.0
        data["districts"] = [d0]
        b = bundle_from_dict(data)
        text = "测试区：明天有雨，北风3到4级，最高气温20度，最低气温10度，降水概率50%。"
        r = check_broadcast(text, b)
        self.assertEqual(r.findings, [], msg=r.format_text())

    def test_negated_rain_not_flagged(self):
        data = dict(MINI_DATA)
        d0 = dict(MINI_DATA["districts"][0])
        d0["grid_points"] = [dict(g) for g in MINI_DATA["districts"][0]["grid_points"]]
        d0["grid_points"][0]["pop"] = 10
        data["districts"] = [d0]
        b = bundle_from_dict(data)
        r = check_broadcast("测试区：明天晴，无雨，北风3到4级，最高气温20度，最低气温10度，降水概率10%。", b)
        self.assertEqual(r.findings, [], msg=r.format_text())

    def test_wind_span_three_levels_flagged(self):
        text = "测试区：明天多云，北风2到5级，最高气温20度，最低气温10度，降水概率45%。"
        r = check_broadcast(text, MINI)
        self.assertIn(R_WIND_ADJACENT, rule_counter(r))
        f = next(f for f in r.findings if f.rule_id == R_WIND_ADJACENT)
        self.assertEqual(f.phrase, "2到5级")

    def test_temp_swap_in_range_form(self):
        text = "测试区：明天气温20到10度，北风3到4级，降水概率45%。"
        r = check_broadcast(text, MINI)
        self.assertIn(R_TEMP_SWAPPED, rule_counter(r))

    def test_pop_value_mismatch(self):
        text = "测试区：明天多云，北风3到4级，最高气温20度，最低气温10度，降水概率60%。"
        r = check_broadcast(text, MINI)
        self.assertIn("POP_VALUE_MISMATCH", rule_counter(r))

    def test_custom_policy_thresholds(self):
        policy = Policy(rain_pop_direct_min=60)
        data = dict(MINI_DATA)
        d0 = dict(MINI_DATA["districts"][0])
        d0["grid_points"] = [dict(g) for g in MINI_DATA["districts"][0]["grid_points"]]
        d0["grid_points"][0]["pop"] = 55
        data["districts"] = [d0]
        b = bundle_from_dict(data)
        text = "测试区：明天有雨，北风3到4级，最高气温20度，最低气温10度，降水概率55%。"
        r = check_broadcast(text, b, policy=policy)
        self.assertIn(R_RAIN_HEDGE, rule_counter(r))  # 55 < 自定义门槛 60


if __name__ == "__main__":
    unittest.main(verbosity=2)
