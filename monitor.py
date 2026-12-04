import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import MetaTrader5 as mt5
from dotenv import load_dotenv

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


def print_snapshot(history_days: int = 7) -> None:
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
    args = parser.parse_args()

    login, password, server, terminal_path = load_config(args.account)
    connect_mt5(login, password, server, terminal_path)
    try:
        while True:
            print_snapshot(history_days=args.days)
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
