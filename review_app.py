import argparse
import os
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import MetaTrader5 as mt5
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "journal.db"
STATIC_DIR = BASE_DIR / "static"

SYMBOL = "XAUUSDc"
BJ_TZ = timezone(timedelta(hours=8))
# 仅从 2026-11-30 00:00 (北京时间) 开始拉取 K 线，不囤积此前历史数据
START_DT_BJ = datetime(2026, 11, 30, 0, 0, 0, tzinfo=BJ_TZ)
START_TS = int(START_DT_BJ.timestamp())
_SYNC_LOCK = threading.Lock()

M1_KEEP_DAYS = 5  # M1 仅滚动保留近 5 天，兼顾本周微观拐点复盘与数据库轻量

TF_MAP = {
    "M1": mt5.TIMEFRAME_M1,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "H1": mt5.TIMEFRAME_H1,
}


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS candles (
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                time INTEGER NOT NULL,
                open REAL NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                close REAL NOT NULL,
                volume INTEGER NOT NULL,
                PRIMARY KEY (symbol, timeframe, time)
            );

            CREATE TABLE IF NOT EXISTS deals (
                account TEXT NOT NULL,
                ticket INTEGER PRIMARY KEY,
                time INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                volume REAL NOT NULL,
                price REAL NOT NULL,
                profit REAL NOT NULL,
                currency TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                time INTEGER NOT NULL,
                price REAL NOT NULL,
                timeframe TEXT NOT NULL DEFAULT 'M5',
                tag TEXT NOT NULL,
                title TEXT NOT NULL,
                pattern TEXT NOT NULL DEFAULT '',
                reflection TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )


def bj_ts(year: int, month: int, day: int, hour: int, minute: int) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=BJ_TZ).timestamp())


def seed_today_notes() -> int:
    """若 notes 表为空，写入 2026-11-30 首日复盘的 6 个关键时间点。"""
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0]
        if count > 0:
            return 0

        now_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
        initial_notes = [
            (
                bj_ts(2026, 11, 30, 7, 40),
                3695.48,
                "M5",
                "踩坑",
                "3695 左侧接针被黄雀在后扫损",
                "早盘薄盘口急拉逼近 3700，第一根插针左侧抄顶/接针，二次冲高至 3704.8 扫掉 3702 止损（模拟盘 -$248）",
                "绝不在早盘薄盘口的第一根插针硬接；等 M5 收阴或二次冲高受阻确认后再右侧进场，止损避开整数关口外侧。",
                now_str,
            ),
            (
                bj_ts(2026, 11, 30, 14, 8),
                3670.05,
                "M15",
                "过早锁盈",
                "3688 天胡底仓被加仓单拖累提前全平",
                "H1 箱体上沿 3677.8 结构未破，仅因 M5 假下破反抽至 3670，将 3688 主底仓与加仓单一起平掉（虽赚 $1,980 但错过破位 3650 大肉）",
                "铁律：底仓与加仓单必须分开管理！底仓只认 H1/M15 结构破位才走；加仓单认 M5 走弱单独先撤，绝不牵连底仓。",
                now_str,
            ),
            (
                bj_ts(2026, 11, 30, 19, 10),
                3665.80,
                "M15",
                "生活成本",
                "19:10 绝佳高空位在睡觉错过",
                "欧盘反抽最高 3665.82 受阻滞涨，紧接着放量下砸跌破 3650，止损极小、盈亏比极佳的实盘起爆点",
                "正常生活成本，别内耗也别因此报复性追单；人不可能 24 小时盯盘，接受错过才能保持好心态。",
                now_str,
            ),
            (
                bj_ts(2026, 11, 30, 20, 26),
                3651.73,
                "M5",
                "完美执行",
                "实盘首单 3651.7 空 → 3627.5 精准止盈 (+2.41R)",
                "20:00 放量跌破 3646 后缩量反抽 3651.7（顶底转换位）开空 0.40 手，严守 $4 止损，破 3640 推保本，21:34 于 3627.57 精准落袋 +$9.66",
                "实盘首战纪律 10/10！唯一可进化点：下次空间充足时，可在 2R 处先平 70% 落袋，留 30% 保本底仓去格局后续跌至 3608 的大肉。",
                now_str,
            ),
            (
                bj_ts(2026, 11, 30, 23, 0),
                3661.20,
                "M5",
                "盘面观察",
                "美股开盘天量冲撞 VWAP 反杀 -$20",
                "22:55–23:00 连续两根 6000+ 天量 M5 10 分钟暴拉 $53 至 3661.2，精准撞击日内 VWAP 与下午阻力位后 5 分钟反砸回 3640.9",
                "别被大阳线本身吓住：天量冲进强阻力带（VWAP + 前高）收长上影，往往不是反转而是巨型诱多/机构强压信号。",
                now_str,
            ),
            (
                bj_ts(2026, 11, 30, 23, 55),
                3646.40,
                "M5",
                "踏空",
                "3644~3646 犹豫踏空（后跌至 3624.8）",
                "撞击 VWAP 回落后的次级反抽高点，逻辑失效位清晰在 3654 上方（仅 $10 止损），因犹豫错过后续 -$20 下跌",
                "核心心法悟透：先找逻辑失效点（3654），价格靠近失效点且盈亏比 ≥ 2:1、M5 停顿滞涨时，按 $4 算好手数果断扣扳机。",
                now_str,
            ),
        ]

        conn.executemany(
            """
            INSERT INTO notes (time, price, timeframe, tag, title, pattern, reflection, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            initial_notes,
        )
        return len(initial_notes)


def sync_from_mt5(account_profile: str = "real") -> dict[str, Any]:
    load_dotenv(BASE_DIR / ".env")
    profile = account_profile.strip().upper()
    terminal_path = os.getenv(
        "MT5_TERMINAL_PATH",
        r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe",
    ).strip()
    login_raw = os.getenv(f"MT5_{profile}_LOGIN", "").strip()
    password = os.getenv(f"MT5_{profile}_PASSWORD", "").strip()
    server = os.getenv(f"MT5_{profile}_SERVER", "").strip()

    if not login_raw or not password or not server:
        raise RuntimeError(f".env 中缺少 MT5_{profile}_LOGIN / PASSWORD / SERVER")

    target_login = int(login_raw)
    attached = False
    # 优先无参静默附着已运行且同账号的 MT5 终端，避免重复登录或弹出 Exness 窗口
    if mt5.initialize(timeout=15000):
        acc = mt5.account_info()
        if acc is not None and int(acc.login) == target_login and acc.server == server:
            attached = True
        elif mt5.login(login=target_login, password=password, server=server, timeout=30000):
            time.sleep(0.8)
            attached = True
        else:
            mt5.shutdown()

    if not attached:
        if not mt5.initialize(
            path=terminal_path,
            login=target_login,
            password=password,
            server=server,
            timeout=30000,
        ):
            code, msg = mt5.last_error()
            raise RuntimeError(f"MT5 连接失败: code={code}, msg={msg}")
        time.sleep(0.8)
    try:
        mt5.symbol_select(SYMBOL, True)
        account = mt5.account_info()
        currency = account.currency if account else "USC"

        date_from = datetime.fromtimestamp(START_TS)
        date_to = datetime.now() + timedelta(days=2)
        m1_cutoff_ts = max(START_TS, int((datetime.now(BJ_TZ) - timedelta(days=M1_KEEP_DAYS)).timestamp()))
        m1_date_from = datetime.fromtimestamp(m1_cutoff_ts)

        candle_counts: dict[str, int] = {}
        with get_conn() as conn:
            for tf_name, tf_const in TF_MAP.items():
                tf_from = m1_date_from if tf_name == "M1" else date_from
                tf_min_ts = m1_cutoff_ts if tf_name == "M1" else START_TS
                rates = mt5.copy_rates_range(SYMBOL, tf_const, tf_from, date_to)
                if rates is None or len(rates) == 0:
                    candle_counts[tf_name] = 0
                    continue
                rows = [
                    (
                        SYMBOL,
                        tf_name,
                        int(r[0]),
                        float(r[1]),
                        float(r[2]),
                        float(r[3]),
                        float(r[4]),
                        int(r[5]),
                    )
                    for r in rates
                    if int(r[0]) >= tf_min_ts
                ]
                if tf_name == "M1":
                    conn.execute(
                        "DELETE FROM candles WHERE symbol = ? AND timeframe = 'M1' AND time < ?",
                        (SYMBOL, m1_cutoff_ts),
                    )
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO candles (symbol, timeframe, time, open, high, low, close, volume)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
                candle_counts[tf_name] = len(rows)

            deals = mt5.history_deals_get(date_from, date_to) or ()
            deal_rows = []
            for d in deals:
                if d.type not in (mt5.DEAL_TYPE_BUY, mt5.DEAL_TYPE_SELL):
                    continue
                if int(d.time) < START_TS:
                    continue
                side = "BUY" if d.type == mt5.DEAL_TYPE_BUY else "SELL"
                entry_type = "IN" if d.entry == mt5.DEAL_ENTRY_IN else "OUT"
                deal_rows.append(
                    (
                        account_profile.lower(),
                        int(d.ticket),
                        int(d.time),
                        d.symbol,
                        side,
                        entry_type,
                        float(d.volume),
                        float(d.price),
                        float(d.profit + d.swap + d.commission),
                        currency,
                    )
                )
            if deal_rows:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO deals
                    (account, ticket, time, symbol, side, entry_type, volume, price, profit, currency)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    deal_rows,
                )

        return {
            "ok": True,
            "symbol": SYMBOL,
            "candles": candle_counts,
            "deals_synced": len(deal_rows),
            "synced_at": datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }
    finally:
        mt5.shutdown()


def compute_session_vwap(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按北京时间每日 06:00（外盘结算切换点）重置计算日内 VWAP。"""
    vwap_points: list[dict[str, Any]] = []
    current_session_day: tuple[int, int, int] | None = None
    cum_pv = 0.0
    cum_v = 0.0

    for c in candles:
        dt_bj = datetime.fromtimestamp(c["time"], tz=BJ_TZ)
        # 06:00 之前算上一个交易日
        session_dt = dt_bj - timedelta(hours=6)
        session_key = (session_dt.year, session_dt.month, session_dt.day)
        if session_key != current_session_day:
            current_session_day = session_key
            cum_pv = 0.0
            cum_v = 0.0

        typical_price = (c["high"] + c["low"] + c["close"]) / 3.0
        vol = max(float(c["volume"]), 1.0)
        cum_pv += typical_price * vol
        cum_v += vol
        vwap_points.append({"time": c["time"], "value": round(cum_pv / cum_v, 3)})

    return vwap_points


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="XAUUSDc 交易复盘日志", lifespan=lifespan)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class NoteIn(BaseModel):
    time: int
    price: float
    timeframe: str = "M5"
    tag: str = Field(..., min_length=1, max_length=30)
    title: str = Field(..., min_length=1, max_length=120)
    pattern: str = Field(default="", max_length=2000)
    reflection: str = Field(..., min_length=1, max_length=3000)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.get("/api/candles")
def get_candles(tf: str = "M5") -> dict[str, Any]:
    tf_upper = tf.upper()
    if tf_upper not in TF_MAP:
        raise HTTPException(status_code=400, detail="tf 仅支持 M1, M5, M15, H1")
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT time, open, high, low, close, volume
            FROM candles
            WHERE symbol = ? AND timeframe = ? AND time >= ?
            ORDER BY time ASC
            """,
            (SYMBOL, tf_upper, START_TS),
        ).fetchall()
    candles = [dict(r) for r in rows]
    return {
        "symbol": SYMBOL,
        "timeframe": tf_upper,
        "candles": candles,
        "vwap": compute_session_vwap(candles),
    }


@app.get("/api/deals")
def get_deals() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT account, ticket, time, symbol, side, entry_type, volume, price, profit, currency
            FROM deals
            WHERE time >= ?
            ORDER BY time ASC
            """,
            (START_TS,),
        ).fetchall()
    return {"deals": [dict(r) for r in rows]}


@app.get("/api/notes")
def get_notes() -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, time, price, timeframe, tag, title, pattern, reflection, created_at
            FROM notes
            ORDER BY time ASC, id ASC
            """
        ).fetchall()
    return {"notes": [dict(r) for r in rows]}


@app.post("/api/notes")
def create_note(note: NoteIn) -> dict[str, Any]:
    now_str = datetime.now(BJ_TZ).strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO notes (time, price, timeframe, tag, title, pattern, reflection, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                note.time,
                note.price,
                note.timeframe.upper(),
                note.tag.strip(),
                note.title.strip(),
                note.pattern.strip(),
                note.reflection.strip(),
                now_str,
            ),
        )
        note_id = cur.lastrowid
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    return {"note": dict(row)}


@app.put("/api/notes/{note_id}")
def update_note(note_id: int, note: NoteIn) -> dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE notes
            SET time = ?, price = ?, timeframe = ?, tag = ?, title = ?, pattern = ?, reflection = ?
            WHERE id = ?
            """,
            (
                note.time,
                note.price,
                note.timeframe.upper(),
                note.tag.strip(),
                note.title.strip(),
                note.pattern.strip(),
                note.reflection.strip(),
                note_id,
            ),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="笔记不存在")
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    return {"note": dict(row)}


@app.delete("/api/notes/{note_id}")
def delete_note(note_id: int) -> dict[str, Any]:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="笔记不存在")
    return {"ok": True, "deleted_id": note_id}


@app.post("/api/sync")
def api_sync() -> dict[str, Any]:
    if not _SYNC_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="正在同步 MT5，请稍候")
    try:
        return sync_from_mt5("real")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        _SYNC_LOCK.release()


def main() -> None:
    parser = argparse.ArgumentParser(description="XAUUSDc 本地 K 线复盘日志服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--sync-only", action="store_true", help="仅同步 MT5 数据与初始化笔记后退出")
    args = parser.parse_args()

    init_db()
    if args.sync_only:
        res = sync_from_mt5("real")
        seeded = seed_today_notes()
        print(f"同步完成: {res}, 初始化首日复盘笔记: {seeded} 条")
        return

    print(f"复盘日志服务已启动: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
