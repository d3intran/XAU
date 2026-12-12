# XAU — XAUUSDc 实盘复盘、监控与 AI 协作归档

Exness `XAUUSDc`（标准美分实盘 `$200` 沙盒）的交易系统规范、MT5 只读监控脚本、本地 K 线复盘看板，以及逐日复盘与 AI 实盘协作对话记录归档。

## 核心归档入口

- **交易系统与风控规范**：[`AGENTS.md`](./AGENTS.md) — AI 协作反偏见准则、`$4 (1R)` 仓位公式、四大右侧战法（`BPB` / `BOF` / `IFVG-BPR` / `Build-up`）、A/B 退出协议与 33 交易日主力时段统计。
- **交易复盘归档**：[`reviews/README.md`](./reviews/README.md) — 两周（`2026-11-30 ~ 2026-12-12`）累计 `30` 笔平仓、`+$20.88 (+5.22R)`、PF `1.44`、`46` 条结构化复盘笔记（含按周进化、开仓序号/手数切面、MFE/MAE 体检表及逐日 Markdown / JSON 备份）。
- **完整对话归档**：[`chats/README.md`](./chats/README.md) — 历史阶段脱敏后的 AI 协作实盘复盘对话记录。

## 目录结构

```text
XAU/
├── AGENTS.md              # 交易体系、风控铁律与 AI 协作规范
├── monitor.py             # Exness MT5 只读监控 CLI（含 $4 敞口红警、日熔断、冷却与 VWAP/ATR 锚点）
├── review_app.py          # 本地 FastAPI + Lightweight Charts K 线复盘看板（支持 M1 滚动5日 / M5 / M15 / H1）
├── export_reviews.py      # 一键同步与导出 reviews/（含按周、切面、MFE/MAE 体检表及 JSON 备份）
├── journal.db             # SQLite 复盘数据库（K 线、成交明细与复盘笔记）
├── static/                # 复盘看板前端（index.html + lightweight-charts.js）
├── reviews/               # 按日导出的复盘记录（README.md + YYYY-MM-DD.md + JSON）
├── chats/                 # 脱敏后的项目全量 AI 协作对话记录
├── .env.example           # MT5 只读连接配置模板（不含真实凭据）
├── pyproject.toml         # Python 依赖声明（uv 管理）
└── uv.lock                # 依赖锁文件
```

## 快速开始

> 依赖管理工具统一使用 [`uv`](https://docs.astral.sh/uv/)（Python `>= 3.13`，MT5 官方包仅支持 Windows）。

### 1. 安装依赖

```powershell
uv sync
```

### 2. 配置 MT5 只读凭据（仅本地实时同步需要）

复制模板并填入 Exness **只读（观摩）密码**（`.env` 已在 `.gitignore` 中排除，绝不提交）：

```powershell
Copy-Item .env.example .env
```

### 3. 常用命令

```powershell
# 查看实盘账户只读快照 + 同步敞口/日熔断/冷却/VWAP & ATR 体检（支持 --watch 10 / -a demo）
uv run python monitor.py

# 启动本地 K 线复盘看板（默认 http://127.0.0.1:8765，支持 M1/M5/M15/H1 与离线浏览 journal.db）
uv run python review_app.py

# 收盘一键完成：MT5 同步最新 K 线与成交 -> 重新导出全部 reviews/ 体检报告与 JSON
uv run python export_reviews.py --sync

# 仅离线重新导出 reviews/（不连 MT5）
uv run python export_reviews.py
```

## 隐私与安全说明

- 本地密钥文件 `.env` 严格忽略且从未进入版本控制。
- 所有已导出的复盘与对话记录均已自动化剔除 MT5 密码、真实账号、服务器编号、个人昵称及本机绝对路径。
- 本仓库所有记录与脚本仅供个人交易学习与复盘留档，不构成任何投资建议。
