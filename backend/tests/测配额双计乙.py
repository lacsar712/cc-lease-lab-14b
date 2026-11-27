import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["数据目录"] = _tmp
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")
os.environ["会话密钥"] = "test-quota-yi-key"

from app import seed
from app.db import 连接
from app.services import 互证, 台账, 配额, 说明, 租约


def setup_module():
    seed.初始化库()


def _播种():
    租户 = "乙配额租户"
    # 名额 1：首单占满，第二单必须被拒收，从而留下拒收影子。
    配额.设配额(租户, 1)
    if 说明.租约一条("ls-yi-01") is None:
        租约.申领(
            {
                "池键": "pool-storage",
                "租户": 租户,
                "租期分钟": 30,
                "立即生效": True,
                "租约号": "ls-yi-01",
            }
        )
    if not [r for r in 配额.拒收记录(租户)]:
        try:
            租约.申领(
                {
                    "池键": "pool-storage",
                    "租户": 租户,
                    "租期分钟": 30,
                    "立即生效": True,
                    "租约号": "ls-yi-shadow",
                }
            )
        except ValueError:
            pass
    return 租户


def test_拒收影子不被互证当成配额内合法():
    租户 = _播种()
    rep = 互证.跑一次()
    核 = next(r for r in rep["配额核对"] if r["租户"] == 租户)
    assert 核["生效数"] == 1
    assert 核["拒收数"] == 1
    assert 核["账实一致"] is True
    assert rep["配额全对齐"] is True
    assert "双计" not in rep["差异摘要"]


def test_互证发现放行册双计影子():
    租户 = _播种()
    conn = 连接()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(配额申领册)").fetchall()]
        assert {"租户", "租约号", "池键", "结果", "配额", "指纹"} <= set(cols)
        conn.execute(
            """INSERT INTO 配额申领册(时刻,租户,租约号,池键,结果,原因,配额,指纹)
               VALUES (?,?,?,?,?,?,?,?)""",
            ("2026-11-27T00:00:00Z", 租户, "ls-yi-01", "pool-storage", "放行", "重复影子", 2, "dup"),
        )
        conn.commit()
    finally:
        conn.close()

    try:
        rep = 互证.跑一次()
        assert rep["配额全对齐"] is False
        assert "双计" in rep["差异摘要"]
        核 = next(r for r in rep["配额核对"] if r["租户"] == 租户)
        assert 核["账实一致"] is False
    finally:
        conn = 连接()
        try:
            conn.execute(
                "DELETE FROM 配额申领册 WHERE 租户=? AND 指纹=? AND 原因=?",
                (租户, "dup", "重复影子"),
            )
            conn.commit()
        finally:
            conn.close()


def test_拒收影不进统计轨():
    租户 = _播种()
    行 = next(r for r in 台账.租户汇总() if r["租户"] == 租户)
    assert 行["活跃数"] == 1
    assert 行["租约数"] == 1
    assert 行["拒收数"] == 1
    视图 = next(r for r in 配额.租户视图() if r["租户"] == 租户)
    assert 视图["生效数"] == 1
    assert 视图["放行册去重数"] == 1


def test_互证发现拒收却落租约():
    租户 = "乙幽灵租户"
    配额.设配额(租户, 1)
    conn = 连接()
    try:
        conn.execute(
            """INSERT INTO 租约(租约号,池键,租户,状态,申领时,生效时,到期时刻,续约次数,更新时)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                "ls-yi-ghost",
                "pool-net",
                租户,
                "生效中",
                "2026-11-27T00:00:00Z",
                "2026-11-27T00:00:00Z",
                "2099-01-01T00:00:00Z",
                0,
                "2026-11-27T00:00:00Z",
            ),
        )
        conn.execute(
            """INSERT INTO 配额申领册(时刻,租户,租约号,池键,结果,原因,配额,指纹)
               VALUES (?,?,?,?,?,?,?,?)""",
            ("2026-11-27T00:00:00Z", 租户, "ls-yi-ghost", "pool-net", "拒收", "配额已满", 1, "ghost"),
        )
        conn.commit()
    finally:
        conn.close()

    try:
        rep = 互证.跑一次()
        assert rep["配额全对齐"] is False
        assert "拒收" in rep["差异摘要"]
        核 = next(r for r in rep["配额核对"] if r["租户"] == 租户)
        assert 核["账实一致"] is False
        assert 核["拒收数"] == 1
    finally:
        conn = 连接()
        try:
            conn.execute("DELETE FROM 租约 WHERE 租约号=?", ("ls-yi-ghost",))
            conn.execute("DELETE FROM 配额申领册 WHERE 指纹=?", ("ghost",))
            conn.execute("DELETE FROM 租户配额 WHERE 租户=?", (租户,))
            conn.commit()
        finally:
            conn.close()
