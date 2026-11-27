from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.db import 连接, 写连接
from app.services import 配额, 资源, 校验, 说明


def _默认租期分钟() -> int:
    规 = 说明.租账规()
    try:
        return max(5, int(规.get("默认租期分钟", "120")))
    except ValueError:
        return 120


def _留痕(conn, 操作, 租约号="", 池键="", 详情=""):
    conn.execute(
        "INSERT INTO 操作留痕(时刻,操作,租约号,池键,详情) VALUES (?,?,?,?,?)",
        (校验.此刻(), 操作, 租约号, 池键, 详情),
    )


class 配额拒收(ValueError):
    """配额核验未过的申领。拒收册在事务回滚后另写，故此异常携带核验快照。"""

    def __init__(self, 租户: str, 租约号: str, 池键: str, 核: dict):
        super().__init__(核["原因"])
        self.租户 = 租户
        self.租约号 = 租约号
        self.池键 = 池键
        self.核 = 核


def 申领(body: dict) -> dict:
    池键 = 校验.池键(body.get("池键"))
    租户 = 校验.租户(body.get("租户"))
    租约号 = str(body.get("租约号") or f"ls-{uuid.uuid4().hex[:10]}")
    租约号 = 校验.租约号(租约号)
    分钟 = int(body.get("租期分钟") or _默认租期分钟())
    分钟 = 校验.正整数("租期分钟", 分钟, 下限=5, 上限=60 * 24 * 30)
    生效 = bool(body.get("立即生效", True))

    conn = 写连接()
    try:
        # 串行化写事务：核验租户配额、占池、落租约在同一把锁内完成，
        # 两名操作员抢末席时必然一放一拒，不会双成功。
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM 租约 WHERE 租约号=?", (租约号,)).fetchone():
            raise ValueError("租约号已存在")
        if 生效:
            # 配额只约束"生效租约数"；立即生效的申领在此核验。
            核 = 配额.核验(conn, 租户)
            if not 核["放行"]:
                raise 配额拒收(租户, 租约号, 池键, 核)
        资源.预占一格入(conn, 池键)
        现在 = datetime.now(timezone.utc)
        到期 = 现在 + timedelta(minutes=分钟)
        iso = lambda dt: dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        状态 = "生效中" if 生效 else "待生效"
        conn.execute(
            """INSERT INTO 租约(租约号,池键,租户,状态,申领时,生效时,到期时刻,续约次数,更新时)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                租约号,
                池键,
                租户,
                状态,
                iso(现在),
                iso(现在) if 生效 else "",
                iso(到期),
                0,
                iso(现在),
            ),
        )
        if 生效:
            # 放行分录与租约同事务落册：放行册与实轨要么同成、要么同不成。
            配额.记入册(conn, 租户, 租约号, 池键, "放行", "", 核["配额"])
        # 待生效不占生效名额，但激活时会再次核验，防止先囤后激绕过配额。
        _留痕(conn, "申领租约", 租约号, 池键, 租户)
        conn.execute("COMMIT")
        return 说明.租约一条(租约号)
    except 配额拒收 as e:
        conn.execute("ROLLBACK")
        # 拒收分录独立成册：申领事务的回滚不得把它吞掉。
        配额.记拒收(e.租户, e.租约号, e.池键, str(e), e.核["配额"])
        raise
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def 激活(租约号: str) -> dict:
    租约号 = 校验.租约号(租约号)
    conn = 写连接()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM 租约 WHERE 租约号=?", (租约号,)).fetchone()
        if not row:
            raise ValueError("无此租约")
        if row["状态"] != "待生效":
            raise ValueError("仅待生效租约可激活")
        核 = 配额.核验(conn, row["租户"])
        if not 核["放行"]:
            raise 配额拒收(row["租户"], 租约号, row["池键"], 核)
        现在 = 校验.此刻()
        conn.execute(
            "UPDATE 租约 SET 状态='生效中', 生效时=?, 更新时=? WHERE 租约号=?",
            (现在, 现在, 租约号),
        )
        配额.记入册(conn, row["租户"], 租约号, row["池键"], "放行", "", 核["配额"])
        _留痕(conn, "激活租约", 租约号, row["池键"])
        conn.execute("COMMIT")
        return 说明.租约一条(租约号)
    except 配额拒收 as e:
        conn.execute("ROLLBACK")
        配额.记拒收(e.租户, e.租约号, e.池键, str(e), e.核["配额"])
        raise
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def 标记回收(租约号: str) -> dict:
    租约号 = 校验.租约号(租约号)
    conn = 写连接()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM 租约 WHERE 租约号=?", (租约号,)).fetchone()
        if not row:
            raise ValueError("无此租约")
        if row["状态"] == "已回收":
            conn.execute("COMMIT")
            return dict(row)
        池键 = row["池键"]
        conn.execute(
            "UPDATE 租约 SET 状态='已回收', 更新时=? WHERE 租约号=?",
            (校验.此刻(), 租约号),
        )
        资源.释放一格入(conn, 池键)
        _留痕(conn, "租约已回收", 租约号, 池键)
        conn.execute("COMMIT")
        return 说明.租约一条(租约号)
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def 扫描逾期() -> list:
    """将已过宽限的生效租约送入回收匣，返回处理列表。"""
    规 = 说明.租账规()
    try:
        宽限 = int(规.get("心跳宽限分钟", "15"))
    except ValueError:
        宽限 = 15
    conn = 连接()
    out = []
    try:
        rows = conn.execute(
            "SELECT * FROM 租约 WHERE 状态 IN ('生效中','已续约')"
        ).fetchall()
        for row in rows:
            if not 校验.是否到期(row["到期时刻"], 宽限):
                continue
            from app.services import 回收

            item = 回收.入匣(
                {
                    "租约号": row["租约号"],
                    "原因": "到期未续",
                }
            )
            标记回收(row["租约号"])
            out.append(item)
        return out
    finally:
        conn.close()