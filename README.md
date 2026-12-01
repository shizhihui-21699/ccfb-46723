# 市气象台 · 天气预报播报稿生成与合规校验服务

把各区县格点预报数据交给大模型写成广播稿，并用一套**确定性规则校验器**保证
"稿子里的说法必须和数据对得上"。模型先接本机假应答程序（OpenAI 兼容），
台里内网与外网隔离，全系统**零第三方依赖、纯 Python 标准库**，可直接离线运行。

核心能力：

- **生成闭环**：格点 JSON → 提示词（内含全部用语门槛与口径表）→ 本机假模型
  写稿 → 规则校验 → 把"第几句、哪个词、错在哪、改成什么"回喂模型修订 → 复检；
- **逐句逐词挑错**：中文分句/分小句 + 实体抽取，每条违规都给出
  `规则编号 + 句子序号 + 原文 + 问题词 + 字符偏移 + 数据值 + 修改建议`，
  同时输出人读报告和机器可读 JSON；
- **行业口径门槛**（见下文[播报用语门槛](#二播报用语门槛本台按行业惯例划定)）：
  风力只准相邻两级、降水概率分档决定能否说雨、雨量级按 GB/T 28592 核对、
  最高最低气温不得写反、风向/概率数值/区县覆盖逐项核对；
- **三种使用方式**：命令行一键演示与审稿、HTTP 服务（`/check`、`/generate`）、
  作为 Python 库嵌入现有预报业务系统；
- **29 个测试**覆盖规则边界、偏移定位、HTTP 接口和"问题稿→修订→合规"全链路。

---

## 一、快速开始

需要 Python 3.9+（开发验证环境为 Python 3.15，macOS）。无需安装任何依赖。

```bash
# 1) 跑全部测试（29 个，约 1 秒）
bash scripts/run_tests.sh

# 2) 一键端到端演示：进程内启动假模型 → 8 处植入违规的问题稿 →
#    校验器逐条定位 → 回喂修订 → 终稿合规
bash scripts/run_demo.sh

# 也可以只看审稿能力（对示例问题稿）：
python3 -m weather_broadcast.cli check --text-file examples/draft_with_errors.txt
echo $?   # 发现 8 处错误时退出码为 2，可直接接入审核流水线
```

演示中假模型第一轮返回的问题稿与 `examples/draft_with_errors.txt` 相同，
8 处违规分别是：

| # | 区县 | 问题词 | 规则 | 数据口径 |
|---|------|--------|------|----------|
| 1 | 云城区 | `3到6级` | 风力区间跨级（只许相邻两级） | 东北风 3到4级 |
| 2 | 云城区 | `最高气温21度` | 最高气温数值错误 | 最高 19 度 |
| 3 | 云城区 | `小雨` | 概率仅 15%（<20%）禁写降水 | 晴转多云，15% |
| 4 | 河阳区 | `阵雨` | 概率 35% 未达 50% 却肯定说雨 | 需"局部短时阵雨"限定 |
| 5 | 河阳区 | `东南风` | 风向与数据不符 | 东北风 |
| 6 | 青溪县 | `小雨` | 16mm 应为中雨（GB/T 28592） | 中雨 |
| 7 | 青溪县 | `最高气温6度` | 最高/最低整对写反 | 最高 11、最低 6 |
| 8 | 松山县 | `中雨` | 6mm 应为小雨 | 小雨 |

修订一轮后假模型返回 `examples/good_script.txt` 同款合规稿，校验零问题。

---

## 二、播报用语门槛（本台按行业惯例划定）

门槛集中在 `weather_broadcast/policy.py` 的 `Policy`，是校验器、提示词、
修复建议的**唯一口径来源**，台里可按业务调整（见[第六节](#六调整门槛与扩展)）。

### 1. 风力（蒲福风级，GB/T 28591-2012）

- 稿中风力区间**只能写相邻两级**：`3到4级`、`4到5级` 合法；
  `3到6级`、`2到5级` 判 `WIND_RANGE_ADJACENT`。跨级会夸大风力变化幅度，
  是广播稿审核的典型退稿项。
- 写出的级数集合必须落在该区县格点汇总口径 `[wind_lo, wind_hi]` 内
  （样例数据中各区县格点风力极值恰好为相邻两级），否则判
  `WIND_VALUE_MISMATCH`；单级写法（如 `东风2级`）取区间内级数即合法。
- 风向按 8 方位归一化核对（`北/东北/东/东南/南/西南/西/西北`，兼容
  "北风""东北风"写法），不一致判 `WIND_DIRECTION_MISMATCH`，定位到风向词。

### 2. 降水概率（PoP）分档用语

| 降水概率 | 口径区间 | 允许的说法 | 违规规则 |
|----------|----------|------------|----------|
| `< 20%` | `forbid` | 只能写晴/多云/无降水等；**不得出现任何降水措辞**（"无雨"等否定句除外） | `RAIN_POP_FORBIDDEN` |
| `20%–49%` | `hedge` | 只能写带"可能/局部/零星/短时/偶尔/分散性"等限定词的弱降水（阵雨、雷阵雨、小雨等），如"局部可能有零星阵雨" | 无限定肯定表述 → `RAIN_POP_NEED_HEDGE` |
| `≥ 50%` | `direct` | 允许肯定表述"有雨/降雨/中雨……" | — |

门槛依据：50% 是概率预报中"降水与不降水可能性相当/过半"的通行语义，
适合作为广播中能否肯定说"有雨"的分界线；20% 对应"小概率、不宜主动报降水"
的服务口径。两个阈值均为可调参数 `rain_pop_forbid_below` /
`rain_pop_direct_min`。

### 3. 雨量量级（GB/T 28592-2012，24h 降水量 mm）

| 量级词 | 24h 降水量 |
|--------|-----------|
| 小雨 | 0.1 – 9.9 |
| 中雨 | 10.0 – 24.9 |
| 大雨 | 25.0 – 49.9 |
| 暴雨 | 50.0 – 99.9 |
| 大暴雨 | 100.0 – 249.9 |
| 特大暴雨 | ≥ 250.0 |

稿中出现"小雨/中雨/大雨/暴雨……"等量级词时，与该区县代表格点
`precip_mm` 对照，不符判 `RAIN_INTENSITY_MISMATCH` 并给出应改的量级
（降雪按同标准降雪等级带核对）。

### 4. 气温

- `最高气温NN度` 必须等于数据最高温的广播取整值（四舍五入，支持负值），
  否则 `TEMP_HIGH_MISMATCH`；`最低气温` 同理（`TEMP_LOW_MISMATCH`）。
- 同句最高值 < 最低值判 `TEMP_ORDER_INVERSION`；若两个数恰好互换
  （稿中最高=数据最低、稿中最低=数据最高）判更明确的 `TEMP_SWAPPED`，
  并直接给出对调后的完整写法。
- `X到Y度` 区间按"最低到最高"口语顺序核对：写反判 `TEMP_SWAPPED`，
  颠倒且非精确互换判 `TEMP_ORDER_INVERSION`，数值不符判 `TEMP_RANGE_MISMATCH`。

### 5. 其他硬核对

- 稿中写出的"降水概率 NN%"必须与数据一致 → `POP_VALUE_MISMATCH`；
- 每个数据中的区县都应在稿中出现 → `DISTRICT_MISSING`（警告级，
  适配单区县分段生成场景；整档服务默认要求全覆盖）；
- 否定语境（"无雨/没有降水/不会下雨"）和物品词（"雨具/雨伞"）不误报；
- "降水概率"中的"降水"不会被当成降水措辞。

---

## 三、架构与目录

```
workspace/
├── weather_broadcast/          # 服务包（纯标准库）
│   ├── policy.py               # ★ 用语门槛/等级带/阈值（唯一口径来源，可调）
│   ├── models.py               # 格点数据模型、JSON 加载、区县播报口径汇总
│   ├── textparse.py            # 中文分句/分小句、风/温/概率/降水词抽取（带偏移）
│   ├── rules.py                # ★ 13 条确定性合规规则 -> Finding（句/词/偏移/建议）
│   ├── checker.py               # check_broadcast() 入口 + 中文报告/JSON 渲染
│   ├── prompt.py                # 写稿提示词、门槛文本、带问题清单的修订提示词
│   ├── llm_client.py           # OpenAI 兼容 HTTP 客户端（urllib，可换真实模型）
│   ├── mock_server.py           # ★ 本机假应答程序（/v1/chat/completions，含问题稿）
│   ├── generator.py             # 生成→校验→回喂修订→复检 闭环 + 审计链
│   ├── api.py                   # HTTP 服务：GET /healthz，POST /check、/generate
│   └── cli.py                   # 命令行：demo / check / mock / serve / test
├── data/
│   └── grid_forecast_yunzhou.json   # 虚构"云州市"6 区县 × 3 格点样例数据
├── examples/
│   ├── draft_with_errors.txt   # 植入 8 处违规的问题稿（演示/审稿输入）
│   └── good_script.txt          # 与数据完全一致的合规稿
├── tests/                      # 29 个 unittest（规则/边界/偏移/流水线/HTTP）
├── scripts/
│   ├── run_tests.sh            # 跑测试
│   ├── run_demo.sh              # 测试 + 端到端演示
│   └── smoke_api.py             # 对运行中的 HTTP 服务做冒烟测试
└── requirements.txt            # 说明：零第三方依赖
```

数据流：

```
格点预报 JSON ──> models.load_bundle()
                      │  代表格点(气温/风向/概率/降水/天气) + 全格点风力极值
                      ▼
              ForecastBundle（区县播报口径表）
                      │
        ┌─────────────┴──────────────┐
        ▼                            ▼
 prompt.build_*_prompt()      checker.check_broadcast()
        │                            ▲
        ▼                            │  TextAnalysis + rules
 LLMClient ──HTTP──> 本机 mock 或内网真实模型
        │  返回稿子                   │
        └──────────────> 稿子文本 ───┘
                      │ 有 error？
                      ▼ 是：build_repair_user_prompt(逐条 Finding)
                 再调模型 → 再校验（最多 N 轮，默认 2）
                      │
                      ▼
              GenerationTrace（每轮稿子+报告，可审计/可拦截）
```

设计要点：**提示词负责"尽量写对"，确定性规则负责"保证不错"**。规则不调用模型、
不依赖外网，结果可复现、可测试、可作为审核追责依据；模型只是语言生成器，
合规判定权在规则引擎。

---

## 四、三种使用方式

### 1. 命令行审稿（可直接接进现有审核流程）

```bash
# 人读报告；有硬性错误退出码 2，全部通过退出码 0
python3 -m weather_broadcast.cli check \
    --text-file /path/to/某篇稿件.txt \
    --data data/grid_forecast_yunzhou.json

# 机器可读 JSON（含每条 finding 的 rule_id/sentence_index/start/end/phrase/建议）
python3 -m weather_broadcast.cli check --text "云城区：……" --json

# 有警告（如区县未覆盖）也返回非零：
python3 -m weather_broadcast.cli check --text-file draft.txt --strict
```

### 2. 启动本机假模型 + HTTP 服务

```bash
# 终端 A：假应答程序（默认 127.0.0.1:8765，可用 --port 改；
#         --scenario bad 返回问题稿，good 返回合规模板稿；
#         任何含修订标记的请求都会返回合规修订稿）
python3 -m weather_broadcast.cli mock --port 8765 --scenario bad

# 终端 B：播报服务（默认读内置样例数据；模型端点可用环境变量覆盖）
WB_LLM_BASE_URL=http://127.0.0.1:8765/v1 \
WB_LLM_MODEL=mock-bad \
python3 -m weather_broadcast.cli serve --host 127.0.0.1 --port 8080

# 或者一条命令同时拉起假模型和 API（适合演示/联调）：
python3 -m weather_broadcast.cli serve --with-mock --port 8080 --mock-port 8765

# 冒烟测试
python3 scripts/smoke_api.py http://127.0.0.1:8080
```

接口示例：

```bash
# 只校验（请求体可带 data 覆盖默认格点数据，带 policy 覆盖门槛）
curl -s http://127.0.0.1:8080/check \
  -H 'Content-Type: application/json' \
  --data-binary @- <<'JSON' | python3 -m json.tool
{"text": "云城区：明天东北风3到6级，最高气温21度，降水概率15%有小雨。"}
JSON

# 生成并自动修订，返回完整审计链（每轮稿子 + 每轮报告）
curl -s http://127.0.0.1:8080/generate \
  -H 'Content-Type: application/json' \
  -d '{"max_repair_rounds": 2}'
```

`POST /generate` 返回结构：

```json
{
  "compliant": false, "ok": true, "rounds": 2,
  "attempts": [
    {"round": 0, "kind": "generate", "model": "mock-bad",
     "text": "……首稿……", "report": {"error_count": 8, "findings": [ … ]}},
    {"round": 1, "kind": "repair", "text": "……修订稿……",
     "report": {"error_count": 0, "findings": []}}
  ],
  "final_report_text": "合规校验通过：……"
}
```

建议台里业务系统按 `compliant`/`ok` 决定**自动放行、退回模型再修、还是转人工
审核**；达到最大修订轮仍有 error 时服务不替模型"改数字"，而是保留审计链并
标记不通过（避免服务端擅自篡改预报内容）。

### 3. 作为 Python 库嵌入

```python
from weather_broadcast import load_bundle, check_broadcast, generate_broadcast
from weather_broadcast.policy import Policy
from weather_broadcast.llm_client import LLMClient

bundle = load_bundle("data/grid_forecast_yunzhou.json")

# 只校验一篇稿子
report = check_broadcast(稿文, bundle, Policy(rain_pop_direct_min=60))
for f in report.findings:
    print(f.sentence_index, f.phrase, f.rule_id, f.suggestion)

# 生成闭环（接真实模型时把 base_url/model 换掉即可）
client = LLMClient(base_url="http://127.0.0.1:8765/v1", model="mock-bad")
trace = generate_broadcast(client, bundle, max_repair_rounds=2)
print(trace.final_text, trace.compliant)
```

---

## 五、格点数据格式与口径

样例 `data/grid_forecast_yunzhou.json` 为虚构城市数据，结构：

```json
{
  "station": "云州市气象台",
  "issue_text": "2026年12月2日17时",
  "forecast_date_text": "12月3日",
  "districts": [{
    "name": "云城区",
    "seat": "云城街道国家站",
    "grid_points": [
      {"id": "YC-01", "lon": 113.21, "lat": 23.14,
       "is_representative": true,
       "tmax": 19.0, "tmin": 12.0,
       "wind_dir": "东北", "wind_grade": 3,
       "pop": 15, "precip_mm": 0.0, "weather": "晴转多云"}
    ]
  }]
}
```

接入真实格点系统时，把各区县格点转成同样结构即可（也可在 HTTP 请求体的
`data` 字段直接传 JSON 对象，或由业务系统调用 `bundle_from_dict()`）。
汇总口径（`models.aggregate_district`，提示词与校验器共用）：

- 最高/最低气温、风向、降水概率、24h 降水量、天气现象 ←
  `is_representative: true` 的代表格点（区县城关/国家站；未标记则取第一个
  并给出数据告警）；
- 风力区间 ← 该区县全部格点 `wind_grade` 的 min/max；跨度 >1 时产生
  数据质量告警（正常播出口径应先归并为相邻两级）。

---

## 六、调整门槛与扩展

- **改阈值**：`Policy(rain_pop_forbid_below=15, rain_pop_direct_min=60,
  check_coverage=False)`；HTTP `/check`、`/generate` 请求体可传
  `"policy": {"rain_pop_direct_min": 60, "extra_hedge_markers": ["间歇性"]}`。
- **换真实内网模型**：设置 `WB_LLM_BASE_URL` / `WB_LLM_MODEL`（或代码里
  构造 `LLMClient`）。任何兼容 OpenAI Chat Completions 的本地推理服务
  （vLLM、Ollama 的 `/v1`、xinference、one-api 等）均可直接接入，
  请求只发往台内地址。
- **加规则**：在 `weather_broadcast/rules.py` 新增 `check_*` 函数并在
  `run_all_checks` 注册；实体抽取在 `textparse.py` 加正则即可，Finding 结构
  天然支持句/词/偏移定位。例如可扩展：相对湿度/能见度/寒潮预警词核对、
  播报名与台名规范、禁用词（"最""绝对"等广告化表述）、方言用词等。
- **句式覆盖**：当前解析器面向标准广播稿句式（"区县名：……最高气温X度，
  最低气温Y度，东北风3到4级，降水概率Z%"）。新增常见句式时用
  `tests/test_checker.py` 的方式补回归用例。

## 七、验证情况

- `scripts/run_tests.sh`：**29 个测试全部通过**，包含 8 处植入违规的精确
  规则集合、偏移切片与问题词一致、门槛边界（19/20/49/50%）、否定句、
  自定义 Policy、流水线收敛（8 errors → 1 轮修订 → 0）、HTTP 接口。
- `scripts/run_demo.sh`：端到端演示退出码 0，终稿完全合规。
- 双进程 HTTP 冒烟（独立 mock:8766 + API:8081）：`/check` 返回 8 errors，
  `/generate` rounds=2 且 `compliant=true`（`scripts/smoke_api.py` 输出
  "全部通过"）。

## 八、边界与后续建议

1. 规则引擎是**高召回的确定性审核层**：对标准广播句式定位准确、零误报于
   样例合规稿；对模型生成的自由句式，建议上线初期把每条 finding 与人工
   审核结果对照，持续补充 `textparse.py` 的句式与词典。
2. 修订闭环目前只把 error 回喂模型；若模型两轮仍改不对，服务保留审计链并
   标记不通过，应由值班编辑按报告中的定位手工修订（报告可直接作为退稿单）。
3. 生产部署建议：API 以 systemd/launchd 常驻、只监听内网地址；格点数据由
   台里业务系统定时写入 `data/` 或经请求体传入；可把每次 `GenerationTrace`
   落库/落日志，用于模型与规则的质量复盘。
4. 本项目不访问任何外网地址；`mock_server` 仅监听本机/内网指定地址。
