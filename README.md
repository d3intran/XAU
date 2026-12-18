# XAU — XAUUSDc 实盘复盘、风控与交易知识库

Exness `XAUUSDc` 美分实盘（`$200` 沙盒，以低成本跑满 30~100 笔干净统计样本）的交易体系文档、MT5 只读监控、本地 K 线复盘看板与全量实盘复盘归档。

## 账户快照（Week 3 收盘 · 2026-12-18）

| 周期 | 账户余额 | 累计同步成交 / 平仓 | Week 3 表现 (12-14 ~ 12-18) | Week 4 风控体制 |
| --- | ---: | :---: | :---: | --- |
| 2026-11-30 ~ 2026-12-18 | **$196.53** | 128 条 / 64 笔 | 34 笔 · **-$26.83**（胜率 47.1%） | 单笔 `<= $2` · 日熔断 `$4` · 日限 `2` 单 |

## 核心导航

| 模块 | 入口 | 说明 |
| --- | --- | --- |
| **交易复盘归档** | [`reviews/README.md`](./reviews/README.md) | 累计统计、按周进化、行为切面、MFE/MAE 体检与逐日复盘记录 |
| **交易实战手册** | [`docs/trading-playbook.md`](./docs/trading-playbook.md) | 市场体制识别、5 套右侧武器、DOL 倒推决策、逻辑止损与微结构工具 |
| **交易心理与踩坑红线** | [`docs/mindset-and-pitfalls.md`](./docs/mindset-and-pitfalls.md) | 高频心理陷阱、违规盈利警示、情绪命名法与历史统计漏财红线 |
| **Week 3 周度复盘** | [`docs/weekly-reports/2026-W51-week3.md`](./docs/weekly-reports/2026-W51-week3.md) | 2026 W51 逐日复盘、Week 2 vs Week 3 对照归因与 Week 4 行动清单 |
| **AI 协作与风控规范** | [`AGENTS.md`](./AGENTS.md) | AI 反偏见准则、仓位与熔断铁律、黄金主力时段与工程红线 |
| **历史对话归档** | [`chats/README.md`](./chats/README.md) | 脱敏后的历史阶段 AI 协作实盘复盘记录 |

## 仓库结构

```text
XAU/
├── README.md                  # 项目首页与核心导航
├── AGENTS.md                  # AI 协作反偏见准则与现行风控规范
├── docs/                      # 沉淀后的交易知识库与周报
│   ├── trading-playbook.md
│   ├── mindset-and-pitfalls.md
│   └── weekly-reports/
│       └── 2026-W51-week3.md
├── reviews/                   # 由 journal.db 自动导出的复盘归档（Markdown + JSON）
├── chats/                     # 脱敏后的历史 AI 协作对话
├── monitor.py                 # MT5 只读监控 CLI（敞口红警、日熔断、冷却与 VWAP/ATR）
├── review_app.py              # 本地 FastAPI + Lightweight Charts K 线复盘看板
├── export_reviews.py          # 一键同步并导出 reviews/ 报告与 JSON
├── journal.db                 # SQLite 复盘数据库（K 线、成交与复盘笔记）
└── static/                    # 复盘看板前端资源
```

## 常用命令

> 环境统一使用 [`uv`](https://docs.astral.sh/uv/)（Python `>= 3.13`，Windows MT5）；本地凭据请复制 `.env.example` 为 `.env` 并填入只读观摩密码。

```powershell
# 实时只读监控（支持 --watch 10 / -a demo）
uv run python monitor.py

# 仅从 MT5 同步最新 K 线与成交到 journal.db
uv run python review_app.py --sync-only

# 启动本地 K 线复盘看板（默认 http://127.0.0.1:8765）
uv run python review_app.py

# 离线重新导出 reviews/（加 --sync 可先同步 MT5 再导出）
uv run python export_reviews.py
```

## 隐私与免责声明

- `.env` 本地凭据严格被 `.gitignore` 排除，从未进入版本控制；导出的复盘与对话记录均已脱敏。
- 本仓库仅用于个人交易记录、统计分析与复盘沉淀，不构成任何投资建议。
