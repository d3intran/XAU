import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
from dotenv import load_dotenv

UNIT_R_USD = 4.0
DAILY_LOSS_CAP_USD = 8.0
COOLDOWN_MINUTES = 15
DEFAULT_SYMBOL = "XAUUSDc"
BJ_TZ = timezone(timedelta(hours=8))

TRADE_MODE_MAP = {
    mt5.ACCOUNT_TRADE_MODE_DEMO: "模拟盘 (Demo)",
    mt5.ACCOUNT_TRADE_MODE_CONTEST: "竞赛盘 (Contest)",
    mt5.ACCOUNT_TRADE_MODE_REAL: "实盘 (Real)",
}

POSITION_TYPE_MAP = {
    mt5.POSITION_TYPE_BUY: "BUY (多)",
    mt5.POSITION_TYPE_SELL: "SELL (空)",
}

DEAL_TYPE_MAP = {
    mt5.DEAL_TYPE_BUY: "BUY",
    mt5.DEAL_TYPE_SELL: "SELL",
    mt5.DEAL_TYPE_BALANCE: "BALANCE",
}


def load_config(account_profile: str | None = None) -> tuple[int, str, str, str]:
    load_dotenv()
    profile = (account_profile or os.getenv("MT5_DEFAULT_ACCOUNT", "real")).strip().upper()
    terminal_path = os.getenv(
        "MT5_TERMINAL_PATH",
        r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe",
    ).strip()

    login_raw = os.getenv(f"MT5_{profile}_LOGIN", os.getenv("MT5_LOGIN", "")).strip()
    password = os.getenv(f"MT5_{profile}_PASSWORD", os.getenv("MT5_PASSWORD", "")).strip()
    server = os.getenv(f"MT5_{profile}_SERVER", os.getenv("MT5_SERVER", "")).strip()

    if not login_raw or not password or not server:
        raise ValueError(
            f"请在 .env 中配置 MT5_{profile}_LOGIN、MT5_{profile}_PASSWORD 和 MT5_{profile}_SERVER"
        )

    return int(login_raw), password, server, terminal_path


def connect_mt5(login: int, password: str, server: str, terminal_path: str) -> None:
    """优先静默附着已运行且同账号的 MT5 终端，避免重复登录或弹出 Exness 窗口。"""
    # 1. 尝试无参静默附着已运行的终端（不传 path/login，不抢焦点、不触发重登弹窗）
    if mt5.initialize(timeout=15000):
        acc = mt5.account_info()
        if acc is not None and int(acc.login) == login and acc.server == server:
            return
        # 终端已启动但当前账号/服务器不匹配时，仅做一次静默切换
        if mt5.login(login=login, password=password, server=server, timeout=30000):
            time.sleep(0.8)
            return
        mt5.shutdown()

    # 2. 终端未启动时，再按路径启动并用 .env 只读凭据登录
    kwargs: dict = {
        "login": login,
        "password": password,
        "server": server,
        "timeout": 30000,
    }
    if terminal_path:
        kwargs["path"] = terminal_path

    if not mt5.initialize(**kwargs):
        code, message = mt5.last_error()
        raise RuntimeError(f"MT5 初始化/登录失败: code={code}, msg={message}")
    # 等待终端同步最新历史成交记录
    time.sleep(1.0)


def fmt_money(value: float, currency: str, signed: bool = False) -> str:
    fmt = f"{value:+,.2f}" if signed else f"{value:,.2f}"
    if currency.upper() == "USC":
        usd_fmt = f"{value / 100:+,.2f}" if signed else f"{value / 100:,.2f}"
        return f"{fmt} USC (≈ {usd_fmt} USD)"
    return f"{fmt} {currency}"


def to_usd(value: float, currency: str) -> float:
    return value / 100.0 if currency.upper() == "USC" else value


def calc_sl_pnl_usd(
    symbol: str,
    is_buy: bool,
    volume: float,
    price_open: float,
    sl: float,
    currency: str,
) -> float | None:
    """估算单笔持仓/挂单若触发 SL 时的净盈亏（USD）；未设 SL 返回 None。"""
    if sl <= 0:
        return None
    si = mt5.symbol_info(symbol)
    contract_size = float(si.trade_contract_size) if si else 1.0
    diff = (sl - price_open) if is_buy else (price_open - sl)
    # Exness 美分合约 (如 XAUUSDc) contract_size=1.0 表示 1手=1盎司，即每跳$1对应$1.00 USD (100 USC)
    if currency.upper() == "USC" and contract_size <= 10.0:
        return diff * volume * contract_size
    return to_usd(diff * volume * contract_size, currency)


def print_risk_and_anchors(
    positions: tuple | list,
    orders: tuple | list,
    deals: tuple | list,
    currency: str,
    symbol: str = DEFAULT_SYMBOL,
) -> None:
    """输出同步风险敞口预警、当日熔断额度、冷却状态及盘面核心锚点。"""
    print("-" * 72)
    print("风控体检 & 盘面锚点:")

    # 1. 同步风险敞口（持仓 + 挂单）
    no_sl_items: list[str] = []
    pos_sl_net = 0.0
    pos_risk = 0.0
    for p in positions:
        pnl_sl = calc_sl_pnl_usd(
            p.symbol,
            p.type == mt5.POSITION_TYPE_BUY,
            float(p.volume),
            float(p.price_open),
            float(p.sl),
            currency,
        )
        if pnl_sl is None:
            no_sl_items.append(f"持仓#{p.ticket}")
        else:
            pos_sl_net += pnl_sl
            if pnl_sl < 0:
                pos_risk += -pnl_sl

    ord_risk = 0.0
    for o in orders:
        is_buy = o.type in (
            mt5.ORDER_TYPE_BUY,
            mt5.ORDER_TYPE_BUY_LIMIT,
            mt5.ORDER_TYPE_BUY_STOP,
            mt5.ORDER_TYPE_BUY_STOP_LIMIT,
        )
        pnl_sl = calc_sl_pnl_usd(
            o.symbol,
            is_buy,
            float(o.volume_current),
            float(o.price_open),
            float(o.sl),
            currency,
        )
        if pnl_sl is None:
            no_sl_items.append(f"挂单#{o.ticket}")
        elif pnl_sl < 0:
            ord_risk += -pnl_sl

    total_worst_risk = max(0.0, -pos_sl_net) + ord_risk
    risk_status = "正常"
    alerts: list[str] = []
    if no_sl_items:
        alerts.append(f"无止损裸单: {', '.join(no_sl_items)}")
    if total_worst_risk > UNIT_R_USD + 1e-6:
        alerts.append(f"同步最坏敞口 ${total_worst_risk:.2f} > 1R (${UNIT_R_USD:.2f})")
    if alerts:
        risk_status = f"!!! [风控红警] {' | '.join(alerts)}"

    print(
        f"  同步敞口: 持仓风险 ${pos_risk:.2f} / 持仓SL净额 {pos_sl_net:+.2f} USD | "
        f"挂单风险 ${ord_risk:.2f} | 合计上限 ${total_worst_risk:.2f}/${UNIT_R_USD:.2f} -> {risk_status}"
    )

    # 2. 今日（UTC 08:00 BJT 换日）已实现盈亏、开仓笔数与平仓冷却
    now_utc = datetime.now(timezone.utc)
    utc_day_start = int(now_utc.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    trade_deals = [d for d in deals if d.type in (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL)]
    today_in = [d for d in trade_deals if d.entry == mt5.DEAL_ENTRY_IN and int(d.time) >= utc_day_start]
    today_out = [d for d in trade_deals if d.entry != mt5.DEAL_ENTRY_IN and int(d.time) >= utc_day_start]
    today_pnl_usd = sum(to_usd(d.profit + d.swap + d.commission, currency) for d in today_out)
    remaining_budget = max(0.0, DAILY_LOSS_CAP_USD + min(0.0, today_pnl_usd))

    budget_flag = " [!!! 已触发日熔断停盘]" if today_pnl_usd <= -DAILY_LOSS_CAP_USD + 1e-6 else ""
    count_flag = " [已达每日2单建议上限]" if len(today_in) >= 2 else ""
    print(
        f"  今日纪律: 已实现 {today_pnl_usd:+.2f} USD | 剩余日亏损额度 ${remaining_budget:.2f}/${DAILY_LOSS_CAP_USD:.2f}{budget_flag} | "
        f"今日开仓 {len(today_in)} 笔{count_flag}"
    )

    all_out = [d for d in trade_deals if d.entry != mt5.DEAL_ENTRY_IN]
    if all_out:
        last_out = max(all_out, key=lambda d: int(d.time))
        elapsed_min = (time.time() - int(last_out.time)) / 60.0
        last_out_bj = datetime.fromtimestamp(int(last_out.time), tz=BJ_TZ).strftime("%m-%d %H:%M")
        if 0 <= elapsed_min < COOLDOWN_MINUTES:
            print(
                f"  冷却状态: !!! [冷却中] 距上单平仓 ({last_out_bj}) 仅 {elapsed_min:.1f} 分钟 "
                f"(需满 {COOLDOWN_MINUTES} 分钟)"
            )
        else:
            print(f"  冷却状态: 已就绪 (上单平仓于 {last_out_bj} BJT)")

    # 3. 盘面核心锚点（现价 / VWAP / DayH / DayL / PDH / PDL / H1 ATR14 / 近6根M5波动）
    tick = mt5.symbol_info_tick(symbol)
    h1_rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_H1, 0, 20)
    m5_rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_M5, 0, 320)
    d1_rates = mt5.copy_rates_from_pos(symbol, mt5.TIMEFRAME_D1, 0, 7)

    atr14 = 0.0
    if h1_rates is not None and len(h1_rates) >= 16:
        # 使用最近 14 根已收盘 H1 K 线计算真实波幅均值
        trs: list[float] = []
        for i in range(len(h1_rates) - 15, len(h1_rates) - 1):
            hi, lo, prev_c = float(h1_rates[i][2]), float(h1_rates[i][3]), float(h1_rates[i - 1][4])
            trs.append(max(hi - lo, abs(hi - prev_c), abs(lo - prev_c)))
        atr14 = sum(trs) / len(trs)

    vwap_str = "-"
    range_str = "-"
    m5_vol_str = "-"
    day_h: float | None = None
    day_l: float | None = None
    if m5_rates is not None and len(m5_rates) > 0:
        last_bar_utc = datetime.fromtimestamp(int(m5_rates[-1][0]), tz=timezone.utc)
        sess_start = int(last_bar_utc.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        sess_bars = [r for r in m5_rates if int(r[0]) >= sess_start]
        if sess_bars:
            cum_pv = sum(((float(r[2]) + float(r[3]) + float(r[4])) / 3.0) * max(float(r[5]), 1.0) for r in sess_bars)
            cum_v = sum(max(float(r[5]), 1.0) for r in sess_bars)
            vwap = cum_pv / cum_v if cum_v > 0 else 0.0
            day_h = max(float(r[2]) for r in sess_bars)
            day_l = min(float(r[3]) for r in sess_bars)
            sess_label = last_bar_utc.strftime("%m-%d")
            vwap_str = f"{vwap:.2f}"
            range_str = f"DayH {day_h:.2f} / DayL {day_l:.2f} (波幅 ${day_h - day_l:.2f}, {sess_label} UTC日)"
        if len(m5_rates) >= 7:
            closed_m5 = m5_rates[-7:-1]
            m5_avg_rng = sum(float(r[2]) - float(r[3]) for r in closed_m5) / len(closed_m5)
            if m5_avg_rng < 4.0:
                regime = "低波(可轻仓窄损)"
            elif m5_avg_rng < 7.5:
                regime = "中波(标准结构损)"
            else:
                regime = "高波(严禁窄损/必等收盘)"
            m5_vol_str = f"${m5_avg_rng:.2f} [{regime}]"

    pd_str = "-"
    if d1_rates is not None and len(d1_rates) >= 2:
        # 跳过 Exness 服务器周日仅 1 小时的迷你 D1 棒 (UTC Sunday, weekday == 6)
        full_days = [
            r
            for r in d1_rates[:-1]
            if datetime.fromtimestamp(int(r[0]), tz=timezone.utc).weekday() != 6
        ]
        prev_d1 = full_days[-1] if full_days else d1_rates[-2]
        prev_date = datetime.fromtimestamp(int(prev_d1[0]), tz=timezone.utc).strftime("%m-%d")
        pdh = float(prev_d1[2])
        pdl = float(prev_d1[3])
        bid = float(tick.bid) if tick else float(d1_rates[-1][4])

        if day_h is not None and day_h > pdh:
            pdh_state = (
                f"已扫+${day_h - pdh:.1f}并收回" if bid < pdh else f"已站上+${bid - pdh:.1f}"
            )
        else:
            pdh_state = f"距+${pdh - bid:.1f}"

        if day_l is not None and day_l < pdl:
            pdl_state = (
                f"已扫-${pdl - day_l:.1f}并收回" if bid > pdl else f"已跌破-${pdl - bid:.1f}"
            )
        else:
            pdl_state = f"距-${bid - pdl:.1f}"

        pd_str = f"PDH {pdh:.2f} ({pdh_state}) / PDL {pdl:.2f} ({pdl_state}) [{prev_date}]"

    price_str = f"Bid {tick.bid:.2f} / Ask {tick.ask:.2f} (点差 {tick.ask - tick.bid:.2f})" if tick else "-"
    rec_lot = min(0.20, round(UNIT_R_USD / max(atr14, 15.0), 2)) if atr14 > 0 else 0.20
    print(f"  {symbol}: {price_str} | VWAP {vwap_str} | H1 ATR(14) ${atr14:.2f} (建议手数 <= {rec_lot:.2f})")
    print(f"  日内区间: {range_str} | 近6M5均幅 {m5_vol_str}")
    print(f"  前日池子: {pd_str}")


def print_recent_bars(symbol: str = DEFAULT_SYMBOL) -> None:
    """单进程附带输出近期 H1 / M15 / M5 K 线，避免并行起第二个 MT5 进程导致弹窗。"""
    specs = [
        ("H1 (近8根)", mt5.TIMEFRAME_H1, 8),
        ("M15 (近8根)", mt5.TIMEFRAME_M15, 8),
        ("M5 (近12根)", mt5.TIMEFRAME_M5, 12),
    ]
    for title, tf, count in specs:
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
        if rates is None or len(rates) == 0:
            continue
        print(f"近期K线 {title}:")
        for r in rates:
            dt = datetime.fromtimestamp(int(r[0]), tz=BJ_TZ).strftime("%m-%d %H:%M")
            o, h, l, c, v = float(r[1]), float(r[2]), float(r[3]), float(r[4]), int(r[5])
            print(f"  {dt} | O={o:.2f} H={h:.2f} L={l:.2f} C={c:.2f} chg={c - o:+.2f} rng={h - l:.2f} v={v}")


def print_snapshot(history_days: int = 7, show_bars: bool = False) -> None:
    account = mt5.account_info()
    if account is None:
        code, message = mt5.last_error()
        raise RuntimeError(f"读取账户信息失败: code={code}, msg={message}")

    terminal = mt5.terminal_info()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    trade_mode = TRADE_MODE_MAP.get(account.trade_mode, str(account.trade_mode))
    readonly_status = "只读模式 (服务端禁止交易)" if not account.trade_allowed else "可交易模式 (建议改用只读密码)"
    cur = account.currency

    print("=" * 72)
    print(f"MT5 账户监控快照 | {now_str}")
    print("=" * 72)
    print(f"账号:       {account.login} ({account.name})")
    print(f"服务器:     {account.server} | 类型: {trade_mode}")
    print(f"权限状态:   {readonly_status}")
    if terminal is not None:
        print(f"终端连接:   {'已连接' if terminal.connected else '未连接'} | 延迟: {terminal.ping_last / 1000:.1f} ms")
    print("-" * 72)
    print(f"余额 (Balance):       {fmt_money(account.balance, cur)}")
    print(f"净值 (Equity):        {fmt_money(account.equity, cur)}")
    print(f"当前浮盈 (Profit):    {fmt_money(account.profit, cur, signed=True)}")
    print(f"已用保证金 (Margin):  {fmt_money(account.margin, cur)}")
    print(f"可用保证金 (Free):    {fmt_money(account.margin_free, cur)}")
    print(f"保证金比例 (Level):   {account.margin_level:,.2f}% | 杠杆: 1:{account.leverage}")

    positions = mt5.positions_get()
    print("-" * 72)
    if positions is None:
        print(f"当前持仓: 读取失败 {mt5.last_error()}")
    elif len(positions) == 0:
        print("当前持仓: 无")
    else:
        print(f"当前持仓 ({len(positions)} 笔):")
        for p in positions:
            side = POSITION_TYPE_MAP.get(p.type, str(p.type))
            open_time = datetime.fromtimestamp(p.time).strftime("%m-%d %H:%M:%S")
            print(
                f"  #{p.ticket} | {p.symbol:<10} | {side:<8} | {p.volume:>5.2f}手 | "
                f"开仓 {p.price_open:.3f} -> 现价 {p.price_current:.3f} | "
                f"SL:{p.sl:.3f} TP:{p.tp:.3f} | 浮盈 {fmt_money(p.profit, cur, signed=True)} | {open_time}"
            )

    orders = mt5.orders_get()
    print("-" * 72)
    if orders is None:
        print(f"当前挂单: 读取失败 {mt5.last_error()}")
    elif len(orders) == 0:
        print("当前挂单: 无")
    else:
        print(f"当前挂单 ({len(orders)} 笔):")
        for o in orders:
            print(
                f"  #{o.ticket} | {o.symbol:<10} | 量 {o.volume_current:.2f} | "
                f"挂单价 {o.price_open:.3f} | SL:{o.sl:.3f} TP:{o.tp:.3f}"
            )

    date_to = datetime.now() + timedelta(days=2)
    date_from = date_to - timedelta(days=history_days + 2)
    deals = mt5.history_deals_get(date_from, date_to)
    print("-" * 72)
    if deals is None:
        print(f"近 {history_days} 天历史成交: 读取失败 {mt5.last_error()}")
    elif len(deals) == 0:
        print(f"近 {history_days} 天历史成交: 无")
    else:
        trade_deals = [d for d in deals if d.type in (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL)]
        total_profit = sum(d.profit + d.swap + d.commission for d in trade_deals)
        print(
            f"近 {history_days} 天历史记录: 共 {len(deals)} 条 "
            f"(交易成交 {len(trade_deals)} 条, 净盈亏 {fmt_money(total_profit, cur, signed=True)})"
        )
        for d in deals[-5:]:
            dt = datetime.fromtimestamp(d.time).strftime("%m-%d %H:%M:%S")
            dtype = DEAL_TYPE_MAP.get(d.type, str(d.type))
            sym = d.symbol or "-"
            print(
                f"  {dt} | #{d.ticket} | {sym:<10} | {dtype:<7} | "
                f"量 {d.volume:>5.2f} | 价 {d.price:.3f} | 盈亏 {fmt_money(d.profit, cur, signed=True)}"
            )
    print_risk_and_anchors(
        positions=positions or (),
        orders=orders or (),
        deals=deals or (),
        currency=cur,
    )
    if show_bars:
        print("-" * 72)
        print_recent_bars()
    print("=" * 72)


def main() -> int:
    parser = argparse.ArgumentParser(description="Exness MT5 账户只读监控脚本")
    parser.add_argument(
        "-a",
        "--account",
        choices=["real", "demo"],
        default=None,
        help="选择监控账户: real (实盘只读) 或 demo (模拟盘)，默认读取 .env 中的 MT5_DEFAULT_ACCOUNT",
    )
    parser.add_argument("--watch", type=int, default=0, help="持续监控轮询间隔（秒），0 表示仅读取一次")
    parser.add_argument("--days", type=int, default=7, help="查询最近 N 天的历史成交（默认 7 天）")
    parser.add_argument("--bars", action="store_true", help="单次连接同时输出近期 H1/M15/M5 K 线")
    args = parser.parse_args()

    login, password, server, terminal_path = load_config(args.account)
    connect_mt5(login, password, server, terminal_path)
    try:
        while True:
            print_snapshot(history_days=args.days, show_bars=args.bars)
            if args.watch <= 0:
                break
            time.sleep(args.watch)
    except KeyboardInterrupt:
        print("\n已停止监控。")
    finally:
        mt5.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
