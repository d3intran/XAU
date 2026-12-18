"""Export XAUUSDc trading deals and review notes from journal.db to Markdown & JSON.

Usage:
    uv run python export_reviews.py
    uv run python export_reviews.py --sync   # 先从 MT5 同步最新数据再导出
"""

from __future__ import annotations

import argparse
import bisect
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
TRADING_DAY_ROLLOVER_HOURS = 6  # 北京时间 06:00 换日（匹配黄金 07:00 开盘 / 次日 05:59 收盘）
UNIT_R_USD = 4.0  # 基准统计单位 1R = $4.00 (400 USC)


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


def trading_day_dt(ts: int) -> datetime:
    """按北京时间 06:00 换日，避免周一 07:xx 误归入上周日 UTC。"""
    return datetime.fromtimestamp(ts, tz=BJ_TZ) - timedelta(hours=TRADING_DAY_ROLLOVER_HOURS)


def load_data() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[int, float, float]]]:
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
        m5_candles = [
            (int(r[0]), float(r[1]), float(r[2]))
            for r in conn.execute(
                """
                SELECT time, high, low
                FROM candles
                WHERE timeframe = 'M5'
                ORDER BY time ASC
                """
            ).fetchall()
        ]
    return deals, notes, m5_candles


def pair_trades(
    deals: list[dict[str, Any]],
    m5_candles: list[tuple[int, float, float]],
) -> list[dict[str, Any]]:
    """将 IN/OUT 成交配对为完整交易，并基于 M5 K 线计算每笔交易的 MFE / MAE。"""
    candle_times = [c[0] for c in m5_candles]
    open_stack: list[dict[str, Any]] = []
    paired: list[dict[str, Any]] = []

    for d in deals:
        if d["entry_type"] == "IN":
            open_stack.append(d)
            continue
        if not open_stack:
            continue

        vol = float(d["volume"])
        out_price = float(d["price"])
        act_usd = to_usd(float(d["profit"]), d["currency"])

        best_idx = 0
        for idx, od in enumerate(open_stack):
            if abs(float(od["volume"]) - vol) > 1e-6:
                continue
            in_price = float(od["price"])
            exp_usd = (out_price - in_price) * vol if od["side"] == "BUY" else (in_price - out_price) * vol
            if abs(exp_usd - act_usd) < 0.50:
                best_idx = idx
                break

        od = open_stack.pop(best_idx)
        t_in = int(od["time"])
        t_out = int(d["time"])
        p_in = float(od["price"])
        side = od["side"]

        t0 = (t_in // 300) * 300
        t1 = (t_out // 300) * 300
        lo = bisect.bisect_left(candle_times, t0)
        hi = bisect.bisect_right(candle_times, t1)
        window = m5_candles[lo:hi]
        if window:
            max_h = max(c[1] for c in window)
            min_l = min(c[2] for c in window)
            if side == "BUY":
                mfe_pts = max(0.0, max_h - p_in)
                mae_pts = max(0.0, p_in - min_l)
            else:
                mfe_pts = max(0.0, p_in - min_l)
                mae_pts = max(0.0, max_h - p_in)
        else:
            mfe_pts = mae_pts = 0.0

        tdt = trading_day_dt(t_in)
        iso_year, iso_week, _ = tdt.isocalendar()
        paired.append(
            {
                "in_time": t_in,
                "out_time": t_out,
                "trading_day": tdt.strftime("%Y-%m-%d"),
                "week_key": (iso_year, iso_week),
                "symbol": od["symbol"],
                "side": side,
                "volume": vol,
                "in_price": p_in,
                "out_price": out_price,
                "pnl_usd": act_usd,
                "mfe_pts": mfe_pts,
                "mae_pts": mae_pts,
                "mfe_usd": mfe_pts * vol,
                "mae_usd": mae_pts * vol,
            }
        )

    day_seq: dict[str, int] = defaultdict(int)
    for t in sorted(paired, key=lambda x: x["in_time"]):
        day_seq[t["trading_day"]] += 1
        t["day_order"] = day_seq[t["trading_day"]]
    return paired


def _stats_row(trades: list[dict[str, Any]]) -> tuple[int, int, int, float, float, str, float, float, float]:
    n = len(trades)
    wins = [t["pnl_usd"] for t in trades if t["pnl_usd"] > 0]
    losses = [t["pnl_usd"] for t in trades if t["pnl_usd"] < 0]
    net = sum(t["pnl_usd"] for t in trades)
    gw = sum(wins)
    gl = abs(sum(losses))
    wr = (len(wins) / n * 100.0) if n else 0.0
    pf_s = f"{(gw / gl):.2f}" if gl > 0 else ("∞" if gw > 0 else "-")
    avg_w = (gw / len(wins)) if wins else 0.0
    avg_l = (gl / len(losses)) if losses else 0.0
    avg_all = (net / n) if n else 0.0
    return n, len(wins), len(losses), wr, net, pf_s, avg_w, avg_l, avg_all


def build_daily_markdown(
    day: str,
    day_deals: list[dict[str, Any]],
    day_notes: list[dict[str, Any]],
    prev_day: str | None = None,
    next_day: str | None = None,
) -> str:
    closed = [d for d in day_deals if d["entry_type"] == "OUT"]
    day_usd = sum(to_usd(d["profit"], d["currency"]) for d in closed)
    wins = sum(1 for d in closed if d["profit"] > 0)
    losses = sum(1 for d in closed if d["profit"] < 0)

    nav_parts = [
        "[← 复盘总览](./README.md)",
        "[项目首页](../README.md)",
        "[交易实战手册](../docs/trading-playbook.md)",
    ]
    lines: list[str] = [
        " · ".join(nav_parts),
        "",
        f"# {day} 复盘记录",
        "",
        f"> 平仓 **{len(closed)}** 笔（{wins} 胜 / {losses} 负） · 净盈亏 **{fmt_usd(day_usd)}**（{fmt_r(day_usd)}） · 笔记 **{len(day_notes)}** 条",
        "",
    ]

    if day_deals:
        has_multi_symbol = len({d["symbol"] for d in day_deals}) > 1
        lines.append("## 成交明细")
        lines.append("")
        if has_multi_symbol:
            lines.extend(
                [
                    "| 时间 (UTC+8) | 品种 | 方向 | 开平 | 手数 | 成交价 | 净盈亏 | R |",
                    "| --- | --- | :---: | :---: | ---: | ---: | ---: | ---: |",
                ]
            )
        else:
            lines.extend(
                [
                    "| 时间 (UTC+8) | 方向 | 开平 | 手数 | 成交价 | 净盈亏 | R |",
                    "| --- | :---: | :---: | ---: | ---: | ---: | ---: |",
                ]
            )

        for d in day_deals:
            t_str = fmt_bj(d["time"], "%H:%M:%S")
            if d["entry_type"] == "OUT":
                usd = to_usd(d["profit"], d["currency"])
                pnl_s = f"**{fmt_usd(usd)}**"
                r_s = fmt_r(usd)
            else:
                pnl_s = "-"
                r_s = "-"
            if has_multi_symbol:
                lines.append(
                    f"| {t_str} | {d['symbol']} | {d['side']} | {d['entry_type']} | "
                    f"{d['volume']:.2f} | {d['price']:.3f} | {pnl_s} | {r_s} |"
                )
            else:
                lines.append(
                    f"| {t_str} | {d['side']} | {d['entry_type']} | "
                    f"{d['volume']:.2f} | {d['price']:.3f} | {pnl_s} | {r_s} |"
                )
        lines.append("")

    if day_notes:
        lines.extend(["## 复盘笔记", ""])
        for n in day_notes:
            t_str = fmt_bj(n["time"], "%H:%M")
            lines.extend(
                [
                    f"### #{n['id']:02d} · `{n['tag']}` {n['title']}",
                    "",
                    f"> `{day} {t_str}` (UTC+8) · 价格 `{n['price']:.2f}` · 周期 `{n['timeframe']}`",
                    "",
                ]
            )
            pattern_text = n["pattern"].strip()
            if pattern_text:
                lines.extend(["**盘面形态 / 经过**", "", pattern_text, ""])
            reflection_text = n["reflection"].strip()
            if reflection_text:
                lines.extend(["**复盘结论 / 规则沉淀**", "", reflection_text, ""])

    footer_links: list[str] = []
    if prev_day:
        footer_links.append(f"[← {prev_day}](./{prev_day}.md)")
    footer_links.append("[复盘总览](./README.md)")
    if next_day:
        footer_links.append(f"[{next_day} →](./{next_day}.md)")

    lines.extend(["---", "", " · ".join(footer_links), ""])
    return "\n".join(lines)


def build_index_markdown(
    deals: list[dict[str, Any]],
    notes: list[dict[str, Any]],
    paired_trades: list[dict[str, Any]],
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
        "[← 项目首页](../README.md) · [交易实战手册](../docs/trading-playbook.md) · [交易心理与红线](../docs/mindset-and-pitfalls.md) · [Week 3 周报](../docs/weekly-reports/2026-W51-week3.md)",
        "",
        "# XAUUSDc 交易复盘归档",
        "",
        f"自动导出自 [`journal.db`](../journal.db)（`uv run python export_reviews.py`），基准统计单位 `1R = ${UNIT_R_USD:.2f}`。",
        "",
        "## 核心统计概览",
        "",
        "| 覆盖周期 | 平仓笔数 | 胜率 (胜/负) | 总盈 / 总亏 | PF | 累计净盈亏 | 复盘笔记 |",
        "| --- | ---: | :---: | :---: | ---: | ---: | ---: |",
        (
            f"| {days[0]} ~ {days[-1]} ({len(days)}天) | {len(closed)} | {win_rate:.1f}% ({len(wins)}/{len(losses)}) | "
            f"+{fmt_usd(gross_win, signed=False)} / -{fmt_usd(gross_loss, signed=False)} | {pf_str} | "
            f"**{fmt_usd(total_usd)}** ({fmt_r(total_usd)}) | {len(notes)} |"
        ),
        "",
    ]

    if paired_trades:
        by_week: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
        for t in paired_trades:
            by_week[t["week_key"]].append(t)

        lines.extend(
            [
                "## 按周进化（按北京时间 `06:00` 交易日归属）",
                "",
                "| 周次 | 交易日范围 | 笔数 | 胜率 (胜/负) | 净盈亏 | PF | 均盈 / 均亏 |",
                "| --- | --- | ---: | :---: | ---: | ---: | :---: |",
            ]
        )
        for idx, wk in enumerate(sorted(by_week.keys()), 1):
            w_trades = by_week[wk]
            n, wn, ln, wr, net, pf_s, avg_w, avg_l, _ = _stats_row(w_trades)
            d_min = min(t["trading_day"] for t in w_trades)[5:]
            d_max = max(t["trading_day"] for t in w_trades)[5:]
            lines.append(
                f"| Week {idx} (W{wk[1]:02d}) | {d_min} ~ {d_max} | {n} | {wr:.1f}% ({wn}/{ln}) | "
                f"**{fmt_usd(net)}** | {pf_s} | +{fmt_usd(avg_w, signed=False)} / -{fmt_usd(avg_l, signed=False)} |"
            )
        lines.append("")

        slices = [
            ("每日第 1~2 单（主精力区）", [t for t in paired_trades if t["day_order"] <= 2]),
            ("每日第 3+ 单（疲劳衰减区）", [t for t in paired_trades if t["day_order"] >= 3]),
            ("正常手数 <= 0.20", [t for t in paired_trades if t["volume"] <= 0.20 + 1e-9]),
            ("偏重手数 > 0.20", [t for t in paired_trades if t["volume"] > 0.20 + 1e-9]),
        ]
        lines.extend(
            [
                "## 行为切面与利润捕获体检",
                "",
                "| 切面维度 | 笔数 | 胜率 (胜/负) | 净盈亏 | R | PF | 单笔均值 |",
                "| --- | ---: | :---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for label, group in slices:
            if not group:
                continue
            n, wn, ln, wr, net, pf_s, _, _, avg_all = _stats_row(group)
            lines.append(
                f"| {label} | {n} | {wr:.1f}% ({wn}/{ln}) | "
                f"**{fmt_usd(net)}** | {fmt_r(net)} | {pf_s} | {fmt_usd(avg_all)} |"
            )
        lines.append("")

        n_all = len(paired_trades)
        win_t = [t for t in paired_trades if t["pnl_usd"] > 0]
        loss_t = [t for t in paired_trades if t["pnl_usd"] < 0]
        hit_1r = sum(1 for t in paired_trades if t["mfe_usd"] >= UNIT_R_USD)
        hit_15r = sum(1 for t in paired_trades if t["mfe_usd"] >= UNIT_R_USD * 1.5)
        loss_ever_green = sum(1 for t in loss_t if t["mfe_usd"] >= 2.0)
        avg_win_mfe = (sum(t["mfe_usd"] for t in win_t) / len(win_t)) if win_t else 0.0
        avg_win_pnl = (sum(t["pnl_usd"] for t in win_t) / len(win_t)) if win_t else 0.0
        capture_pct = (
            (sum(t["pnl_usd"] for t in win_t) / sum(t["mfe_usd"] for t in win_t) * 100.0)
            if win_t and sum(t["mfe_usd"] for t in win_t) > 0
            else 0.0
        )
        avg_mae_all = sum(t["mae_pts"] for t in paired_trades) / n_all
        avg_mae_win = (sum(t["mae_pts"] for t in win_t) / len(win_t)) if win_t else 0.0
        avg_mae_loss = (sum(t["mae_pts"] for t in loss_t) / len(loss_t)) if loss_t else 0.0

        lines.extend(
            [
                f"- **MFE 空间（基于 M5 回溯）**：曾浮盈 `>= +1R` 占 **{hit_1r}/{n_all}**（{hit_1r / n_all * 100:.1f}%），`>= +1.5R` 占 **{hit_15r}/{n_all}**（{hit_15r / n_all * 100:.1f}%）",
                f"- **利润捕获率**：盈利单均 MFE `+{fmt_usd(avg_win_mfe, signed=False)}` vs 均实赚 `+{fmt_usd(avg_win_pnl, signed=False)}`（捕获率 **{capture_pct:.1f}%**）；亏损单曾浮盈 `>= +$2` 占 **{loss_ever_green}/{len(loss_t)}**（{(loss_ever_green / len(loss_t) * 100) if loss_t else 0:.1f}%）",
                f"- **平均 MAE（全 / 盈 / 亏）**：`{avg_mae_all:.1f}` / `{avg_mae_win:.1f}` / `{avg_mae_loss:.1f}` 点",
                "",
            ]
        )

    lines.extend(
        [
            "## 每日归档（按日期倒序）",
            "",
            "| 日期 | 平仓 | 胜 / 负 | 净盈亏 | R | 笔记 |",
            "| --- | ---: | :---: | ---: | ---: | ---: |",
        ]
    )

    for day in reversed(days):
        d_closed = [d for d in deals_by_day[day] if d["entry_type"] == "OUT"]
        d_usd = sum(to_usd(d["profit"], d["currency"]) for d in d_closed)
        d_w = sum(1 for d in d_closed if d["profit"] > 0)
        d_l = sum(1 for d in d_closed if d["profit"] < 0)
        d_notes = notes_by_day[day]
        pnl_cell = f"**{fmt_usd(d_usd)}**" if d_closed else "-"
        r_cell = fmt_r(d_usd) if d_closed else "-"
        wl_cell = f"{d_w} / {d_l}" if d_closed else "-"
        lines.append(
            f"| [{day}](./{day}.md) | {len(d_closed)} | {wl_cell} | {pnl_cell} | {r_cell} | {len(d_notes)} |"
        )

    tag_counts: dict[str, int] = defaultdict(int)
    for n in notes:
        tag_counts[n["tag"]] += 1
    tag_items = sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    tag_line = " · ".join(f"`{tag}` × {cnt}" for tag, cnt in tag_items)

    lines.extend(
        [
            "",
            "---",
            "",
            "<details>",
            f"<summary>复盘笔记标签分布（共 {len(notes)} 条）与结构化 JSON 导出</summary>",
            "",
            tag_line,
            "",
            "- 完整数据备份：[`journal_export.json`](./journal_export.json)（含全部 `deals` 与 `notes`，UTF-8）",
            "</details>",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="从 journal.db 导出复盘 Markdown 与 JSON")
    parser.add_argument(
        "--sync",
        action="store_true",
        help="导出前先从 MT5 同步最新 K 线与成交记录到 journal.db",
    )
    args = parser.parse_args()

    if args.sync:
        import review_app

        review_app.init_db()
        res = review_app.sync_from_mt5("real")
        print(f"MT5 同步完成: {res}")

    deals, notes, m5_candles = load_data()
    paired_trades = pair_trades(deals, m5_candles)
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

    for idx, day in enumerate(days):
        prev_day = days[idx - 1] if idx > 0 else None
        next_day = days[idx + 1] if idx + 1 < len(days) else None
        md = build_daily_markdown(day, deals_by_day[day], notes_by_day[day], prev_day=prev_day, next_day=next_day)
        (REVIEWS_DIR / f"{day}.md").write_text(md, encoding="utf-8", newline="\n")

    index_md = build_index_markdown(deals, notes, paired_trades, days, deals_by_day, notes_by_day)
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
