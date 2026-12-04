"""Export XAUUSDc trading deals and review notes from journal.db to Markdown & JSON.

Usage:
    uv run python export_reviews.py
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "journal.db"
REVIEWS_DIR = BASE_DIR / "reviews"

BJ_TZ = timezone(timedelta(hours=8))
UNIT_R_USD = 4.0  # 1R = $4.00 (400 USC)


def fmt_bj(ts: int, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    return datetime.fromtimestamp(ts, tz=BJ_TZ).strftime(fmt)


def to_usd(amount: float, currency: str) -> float:
    return amount / 100.0 if currency.upper() == "USC" else amount


def fmt_usd(val: float, signed: bool = True) -> str:
    if signed:
        sign = "+" if val >= 0 else "-"
        return f"{sign}${abs(val):.2f}"
    return f"${val:.2f}"


def fmt_r(usd: float) -> str:
    r_val = usd / UNIT_R_USD
    sign = "+" if r_val >= 0 else "-"
    return f"{sign}{abs(r_val):.2f}R"


def load_data() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"未找到数据库文件: {DB_PATH}")
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        deals = [
            dict(r)
            for r in conn.execute(
                """
                SELECT account, ticket, time, symbol, side, entry_type, volume, price, profit, currency
                FROM deals
                ORDER BY time ASC, ticket ASC
                """
            ).fetchall()
        ]
        notes = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, time, price, timeframe, tag, title, pattern, reflection, created_at
                FROM notes
                ORDER BY time ASC, id ASC
                """
            ).fetchall()
        ]
    return deals, notes


def build_daily_markdown(
    day: str,
    day_deals: list[dict[str, Any]],
    day_notes: list[dict[str, Any]],
) -> str:
    closed = [d for d in day_deals if d["entry_type"] == "OUT"]
    day_usd = sum(to_usd(d["profit"], d["currency"]) for d in closed)
    wins = sum(1 for d in closed if d["profit"] > 0)
    losses = sum(1 for d in closed if d["profit"] < 0)

    lines: list[str] = [
        f"# {day} 复盘记录",
        "",
        f"> 平仓笔数：`{len(closed)}`（盈 `{wins}` / 亏 `{losses}`） | 当日已实现净盈亏：`{fmt_usd(day_usd)}`（`{fmt_r(day_usd)}`） | 复盘笔记：`{len(day_notes)}` 条",
        "",
    ]

    if day_deals:
        lines.extend(
            [
                "## 成交明细",
                "",
                "| 时间 (UTC+8) | 票号 | 方向 | 开平 | 手数 | 成交价 | 净盈亏 (USD) | 盈亏 (R) |",
                "| --- | --- | --- | --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for d in day_deals:
            t_str = fmt_bj(d["time"], "%H:%M:%S")
            if d["entry_type"] == "OUT":
                usd = to_usd(d["profit"], d["currency"])
                pnl_s = f"`{fmt_usd(usd)}`"
                r_s = f"`{fmt_r(usd)}`"
            else:
                pnl_s = "-"
                r_s = "-"
            lines.append(
                f"| {t_str} | #{d['ticket']} | {d['side']} | {d['entry_type']} | "
                f"{d['volume']:.2f} | {d['price']:.3f} | {pnl_s} | {r_s} |"
            )
        lines.append("")

    if day_notes:
        lines.extend(["## 盘面与复盘笔记", ""])
        for n in day_notes:
            t_str = fmt_bj(n["time"], "%H:%M")
            lines.extend(
                [
                    f"### #{n['id']:02d} [{n['tag']}] {n['title']}",
                    "",
                    f"- **时间**：`{day} {t_str}` (UTC+8)　|　**价格**：`{n['price']:.2f}`　|　**周期**：`{n['timeframe']}`",
                ]
            )
            if n["pattern"].strip():
                lines.append(f"- **盘面形态 / 经过**：{n['pattern'].strip()}")
            lines.append(f"- **复盘结论 / 规则沉淀**：{n['reflection'].strip()}")
            lines.append("")

    lines.extend(["---", "", "[← 返回复盘总览](./README.md)", ""])
    return "\n".join(lines)


def build_index_markdown(
    deals: list[dict[str, Any]],
    notes: list[dict[str, Any]],
    days: list[str],
    deals_by_day: dict[str, list[dict[str, Any]]],
    notes_by_day: dict[str, list[dict[str, Any]]],
) -> str:
    closed = [d for d in deals if d["entry_type"] == "OUT"]
    total_usd = sum(to_usd(d["profit"], d["currency"]) for d in closed)
    wins = [to_usd(d["profit"], d["currency"]) for d in closed if d["profit"] > 0]
    losses = [to_usd(d["profit"], d["currency"]) for d in closed if d["profit"] < 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    win_rate = (len(wins) / len(closed) * 100.0) if closed else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else float("inf")
    pf_str = f"{pf:.2f}" if pf != float("inf") else "∞"

    lines: list[str] = [
        "# XAUUSDc 交易复盘归档",
        "",
        "本目录由 `uv run python export_reviews.py` 从本地 SQLite 数据库 [`journal.db`](../journal.db) 自动导出，便于在 GitHub 直接浏览与版本追踪。",
        "",
        "## 累计统计（实盘 `XAUUSDc`，`1R = $4.00`）",
        "",
        "| 指标 | 数值 |",
        "| --- | --- |",
        f"| 覆盖日期 | `{days[0]}` ~ `{days[-1]}`（共 `{len(days)}` 个记录日） |",
        f"| 成交明细 / 平仓笔数 | `{len(deals)}` 条成交 / `{len(closed)}` 笔平仓 |",
        f"| 胜 / 负 | `{len(wins)}` 胜 / `{len(losses)}` 负（胜率 `{win_rate:.1f}%`） |",
        f"| 总盈利 / 总亏损 | `+{fmt_usd(gross_win, signed=False)}` / `-{fmt_usd(gross_loss, signed=False)}`（盈亏比 PF `{pf_str}`） |",
        f"| 累计净盈亏 | **`{fmt_usd(total_usd)}`**（**`{fmt_r(total_usd)}`**） |",
        f"| 复盘笔记总数 | `{len(notes)}` 条 |",
        "",
        "## 按日归档索引",
        "",
        "| 日期 | 平仓笔数 | 盈 / 亏 | 当日净盈亏 | 盈亏 (R) | 复盘笔记 | 详情 |",
        "| --- | ---: | :---: | ---: | ---: | ---: | --- |",
    ]

    for day in days:
        d_closed = [d for d in deals_by_day[day] if d["entry_type"] == "OUT"]
        d_usd = sum(to_usd(d["profit"], d["currency"]) for d in d_closed)
        d_w = sum(1 for d in d_closed if d["profit"] > 0)
        d_l = sum(1 for d in d_closed if d["profit"] < 0)
        d_notes = notes_by_day[day]
        pnl_cell = f"`{fmt_usd(d_usd)}`" if d_closed else "-"
        r_cell = f"`{fmt_r(d_usd)}`" if d_closed else "-"
        wl_cell = f"{d_w} / {d_l}" if d_closed else "-"
        lines.append(
            f"| {day} | {len(d_closed)} | {wl_cell} | {pnl_cell} | {r_cell} | "
            f"{len(d_notes)} | [查看 {day}.md](./{day}.md) |"
        )

    lines.extend(
        [
            "",
            "## 复盘笔记标签分布",
            "",
        ]
    )
    tag_counts: dict[str, int] = defaultdict(int)
    for n in notes:
        tag_counts[n["tag"]] += 1
    tag_items = sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    lines.append(" · ".join(f"`{tag}` × {cnt}" for tag, cnt in tag_items))
    lines.extend(
        [
            "",
            "## 结构化备份",
            "",
            "- 完整 JSON 导出：[`journal_export.json`](./journal_export.json)（含全部 `deals` 与 `notes`，UTF-8 编码）",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    deals, notes = load_data()
    REVIEWS_DIR.mkdir(parents=True, exist_ok=True)

    deals_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    notes_by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for d in deals:
        deals_by_day[fmt_bj(d["time"], "%Y-%m-%d")].append(d)
    for n in notes:
        notes_by_day[fmt_bj(n["time"], "%Y-%m-%d")].append(n)

    days = sorted(set(deals_by_day.keys()) | set(notes_by_day.keys()))
    if not days:
        print("数据库中暂无成交与笔记记录。")
        return

    for day in days:
        md = build_daily_markdown(day, deals_by_day[day], notes_by_day[day])
        (REVIEWS_DIR / f"{day}.md").write_text(md, encoding="utf-8", newline="\n")

    index_md = build_index_markdown(deals, notes, days, deals_by_day, notes_by_day)
    (REVIEWS_DIR / "README.md").write_text(index_md, encoding="utf-8", newline="\n")

    export_payload = {
        "symbol": "XAUUSDc",
        "unit_r_usd": UNIT_R_USD,
        "deals": [
            {
                **d,
                "time_bj": fmt_bj(d["time"]),
                "profit_usd": round(to_usd(d["profit"], d["currency"]), 4),
            }
            for d in deals
        ],
        "notes": [
            {
                **n,
                "time_bj": fmt_bj(n["time"]),
            }
            for n in notes
        ],
    }
    (REVIEWS_DIR / "journal_export.json").write_text(
        json.dumps(export_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    print(
        f"导出完成: {len(days)} 个日期文件 + README.md + journal_export.json "
        f"(deals={len(deals)}, notes={len(notes)}) -> {REVIEWS_DIR}"
    )


if __name__ == "__main__":
    main()
