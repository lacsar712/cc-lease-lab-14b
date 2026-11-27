import os
import sqlite3
from pathlib import Path

数据目录 = Path(os.environ.get("数据目录", Path(__file__).resolve().parent.parent / "data"))
夹具目录 = Path(os.environ.get("夹具目录", Path(__file__).resolve().parent.parent.parent / "fixtures"))
库路径 = 数据目录 / "租约台.db"


def _整形(conn: sqlite3.Connection) -> sqlite3.Connection:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    # 已处于 WAL 时重复设置是空操作；首次建库时切到 WAL，读不挡写。
    if conn.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def 连接() -> sqlite3.Connection:
    数据目录.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(库路径, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    return _整形(conn)


def 写连接() -> sqlite3.Connection:
    """自动提交连接：由调用方显式 BEGIN IMMEDIATE 串行化写事务。"""
    数据目录.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(库路径, check_same_thread=False, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    return _整形(conn)
