# XAU — XAUUSDc 实盘复盘、监控与 AI 协作归档

Exness `XAUUSDc`（标准美分实盘 `$200` 沙盒）的交易系统规范、MT5 只读监控脚本、本地 K 线复盘看板，以及逐日复盘与 AI 实盘协作对话记录归档。

## 核心归档入口

- **交易系统与风控规范**：[`AGENTS.md`](./AGENTS.md) — AI 协作反偏见准则、`$4 (1R)` 仓位公式、四大右侧战法（`BPB` / `BOF` / `IFVG-BPR` / `Build-up`）、A/B 退出协议与 33 交易日主力时段统计。
- **交易复盘归档**：[`reviews/README.md`](./reviews/README.md) — 第一周（`2026-11-30 ~ 2026-12-04`）累计 `13` 笔平仓、`+$1.13 (+0.28R)`、`24` 条结构化复盘笔记（含逐日 Markdown 与 JSON 备份）。
- **完整对话归档**：[`chats/README.md`](./chats/README.md) — 本项目下全部 `2` 段历史会话（共 `261` 轮实盘盯盘、工具搭建与心理复盘记录，已自动脱敏）。

## 目录结构

```text
XAU/
├── AGENTS.md              # 交易体系、风控铁律与 AI 协作规范
├── monitor.py             # Exness MT5 账户只读监控 CLI（不含任何下单接口）
├── review_app.py          # 本地 FastAPI + Lightweight Charts K 线复盘看板
├── export_reviews.py      # 从 journal.db 导出 reviews/ Markdown 与 JSON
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
# 查看实盘账户只读快照（支持 --watch 10 持续轮询 / -a demo 切模拟盘）
uv run python monitor.py

# 启动本地 K 线复盘看板（默认 http://127.0.0.1:8765，支持直接离线浏览已有 journal.db）
uv run python review_app.py

# 仅从 MT5 同步最新 K 线与成交记录到 journal.db
uv run python review_app.py --sync-only

# 将 journal.db 中的最新成交与笔记重新导出到 reviews/
uv run python export_reviews.py
```

## 隐私与安全说明

- 本地密钥文件 `.env` 严格忽略且从未进入版本控制。
- 所有已导出的复盘与对话记录均已自动化剔除 MT5 密码、真实账号、服务器编号、个人昵称及本机绝对路径。
- 本仓库所有记录与脚本仅供个人交易学习与复盘留档，不构成任何投资建议。
