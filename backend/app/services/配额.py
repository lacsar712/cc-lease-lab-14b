"""租户配额：核验与旁路切流册。

工程形态（合入前选定）：账实双写两轨 + 读集合分流。
- 租约表是唯一"实"轨：生效统计只在那里按租约去重读取。
- 配额申领册是旁路"账"轨：放行册、拒收册分列追加，核验瞬间的配额指纹随行写入。
- 两轨绝不并成单表回读：统计轨读具备份，拒收轨只作核对，不参与生效计数。
"""

from __future__ import annotations

import hashlib
import json

from app.db import 连接
from app.services import 校验

_状态生效 = ("生效中", "已续约")


def _留痕(conn, 操作: str, 租户: str, 详情: str = "") -> None:
    conn.execute(
        "INSERT INTO 操作留痕(时刻,操作,详情) VALUES (?,?,?)",
        (校验.此刻(), 操作, f"{租户}: {详情}"),
    )


def 取配额(conn, 租户: str) -> int | None:
    row = conn.execute("SELECT 配额 FROM 租户配额 WHERE 租户=?", (租户,)).fetchone()
    return None if row is None else int(row["配额"])


def 设配额(租户: str, 配额) -> dict:
    租户 = 校验.租户(租户)
    配额值 = 校验.正整数("配额", 配额, 下限=0, 上限=100000)
    conn = 连接()
    try:
        conn.execute(
            """INSERT INTO 租户配额(租户,配额,更新时) VALUES (?,?,?)
               ON CONFLICT(租户) DO UPDATE SET 配额=excluded.配额, 更新时=excluded.更新时""",
            (租户, 配额值, 校验.此刻()),
        )
        _留痕(conn, "设置租户配额", 租户, str(配额值))
        conn.commit()
        return {"租户": 租户, "配额": 配额值}
    finally:
        conn.close()


def _生效数(conn, 租户: str) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(DISTINCT 租约号) FROM 租约 WHERE 租户=? AND 状态 IN (?,?)",
            (租户, *_状态生效),
        ).fetchone()[0]
    )


def _指纹(时刻: str, 租户: str, 租约号: str, 池键: str, 结果: str, 配额) -> str:
    原料 = json.dumps(
        [时刻, 租户, 租约号, 池键, 结果, 配额], ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha1(原料.encode("utf-8")).hexdigest()


def 核验(conn, 租户: str) -> dict:
    """在调用方写事务内只做核验，不落册。拒绝分支由调用方回滚后另写拒收册。"""
    配额值 = 取配额(conn, 租户)
    生效数 = _生效数(conn, 租户)
    if 配额值 is not None and 生效数 >= 配额值:
        return {
            "放行": False,
            "配额": 配额值,
            "生效数": 生效数,
            "原因": f"配额已满（{生效数}/{配额值}）",
        }
    return {"放行": True, "配额": 配额值, "生效数": 生效数, "原因": ""}


def 记入册(conn, 租户: str, 租约号: str, 池键: str, 结果: str, 原因: str, 配额值) -> str:
    """把核验瞬间的配额指纹写入放行册或拒收册，返回指纹。"""
    时刻 = 校验.此刻()
    配额报 = 0 if 配额值 is None else int(配额值)
    指纹 = _指纹(时刻, 租户, 租约号, 池键, 结果, 配额值)
    conn.execute(
        """INSERT INTO 配额申领册(时刻,租户,租约号,池键,结果,原因,配额,指纹)
           VALUES (?,?,?,?,?,?,?,?)""",
        (时刻, 租户, 租约号, 池键, 结果, 原因, 配额报, 指纹),
    )
    return 指纹


def 记拒收(租户: str, 租约号: str, 池键: str, 原因: str, 配额值) -> None:
    """拒收分录独立成册：不被申领事务的回滚吞掉。"""
    conn = 连接()
    try:
        记入册(conn, 租户, 租约号, 池键, "拒收", 原因, 配额值)
        conn.commit()
    finally:
        conn.close()


def 租户视图() -> list:
    """配额页与租约台共用的一份读视图。

    生效数只读租约实轨并按租约号去重；放行册只作旁路核对；
    拒收册单列，绝不并入生效计数。
    """
    conn = 连接()
    try:
        配额表 = {
            r["租户"]: int(r["配额"])
            for r in conn.execute("SELECT 租户,配额 FROM 租户配额").fetchall()
        }
        生效表 = {
            r["租户"]: int(r["c"])
            for r in conn.execute(
                """SELECT 租户, COUNT(DISTINCT 租约号) AS c FROM 租约
                   WHERE 状态 IN (?,?) GROUP BY 租户""",
                _状态生效,
            ).fetchall()
        }
        放行表 = {
            r["租户"]: int(r["c"])
            for r in conn.execute(
                """SELECT 租户, COUNT(DISTINCT 租约号) AS c FROM 配额申领册
                   WHERE 结果='放行' GROUP BY 租户"""
            ).fetchall()
        }
        放行行数表 = {
            r["租户"]: int(r["c"])
            for r in conn.execute(
                "SELECT 租户, COUNT(*) AS c FROM 配额申领册 WHERE 结果='放行' GROUP BY 租户"
            ).fetchall()
        }
        拒收表 = {
            r["租户"]: int(r["c"])
            for r in conn.execute(
                "SELECT 租户, COUNT(*) AS c FROM 配额申领册 WHERE 结果='拒收' GROUP BY 租户"
            ).fetchall()
        }
        租户们 = sorted(set(配额表) | set(生效表) | set(放行表) | set(拒收表))
        出 = []
        for 租户 in 租户们:
            配额值 = 配额表.get(租户)
            生效数 = 生效表.get(租户, 0)
            已满 = 配额值 is not None and 生效数 >= 配额值
            出.append(
                {
                    "租户": 租户,
                    "配额": 配额值,
                    "生效数": 生效数,
                    "放行册去重数": 放行表.get(租户, 0),
                    "放行册行数": 放行行数表.get(租户, 0),
                    "拒收数": 拒收表.get(租户, 0),
                    "已满": 已满,
                }
            )
        return 出
    finally:
        conn.close()


def 拒收记录(租户: str | None = None) -> list:
    conn = 连接()
    try:
        if 租户:
            rows = conn.execute(
                "SELECT * FROM 配额申领册 WHERE 结果='拒收' AND 租户=? ORDER BY 编号",
                (租户,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM 配额申领册 WHERE 结果='拒收' ORDER BY 编号"
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def 核账() -> tuple[list, list]:
    """互证用的配额核对：返回 (逐租户核对行, 差异列表)。

    差异检测分列两轨，绝不把放行册与租约表并成单表回读：
    - 放行册同一租约号出现多次 → 双计影子
    - 拒收册里的租约号却以生效状态落在租约表 → 拒收却落约
    - 放行册有记录但实轨无此租约 → 空放行影子
    - 生效数超过配额 → 超额
    """
    conn = 连接()
    try:
        配额表 = {
            r["租户"]: int(r["配额"])
            for r in conn.execute("SELECT 租户,配额 FROM 租户配额").fetchall()
        }
        生效明细 = {}
        for r in conn.execute(
            """SELECT 租户, 租约号 FROM 租约
               WHERE 状态 IN (?,?) GROUP BY 租户, 租约号""",
            _状态生效,
        ).fetchall():
            生效明细.setdefault(r["租户"], set()).add(r["租约号"])
        放行计数 = {}
        for r in conn.execute(
            "SELECT 租户, 租约号, COUNT(*) AS c FROM 配额申领册 WHERE 结果='放行' GROUP BY 租户, 租约号"
        ).fetchall():
            放行计数[(r["租户"], r["租约号"])] = int(r["c"])
        拒收租约 = {}
        for r in conn.execute(
            "SELECT 租户, 租约号 FROM 配额申领册 WHERE 结果='拒收'"
        ).fetchall():
            拒收租约.setdefault(r["租户"], set()).add(r["租约号"])
        实轨租约 = {
            (r["租户"], r["租约号"])
            for r in conn.execute("SELECT 租户, 租约号 FROM 租约").fetchall()
        }

        租户们 = sorted(set(配额表) | set(生效明细) | set(拒收租约))
        核对, 差异 = [], []
        for 租户 in 租户们:
            配额值 = 配额表.get(租户)
            生效集 = 生效明细.get(租户, set())
            生效数 = len(生效集)
            拒收集 = 拒收租约.get(租户, set())
            双计 = sorted(
                号
                for (租, 号), c in 放行计数.items()
                if 租 == 租户 and c > 1
            )
            拒收落约 = sorted(拒收集 & 生效集)
            无约放行 = sorted(
                号 for (租, 号) in 放行计数 if 租 == 租户 and (租, 号) not in 实轨租约
            )
            超额 = 配额值 is not None and 生效数 > 配额值
            账实一致 = not 双计 and not 拒收落约 and not 无约放行 and not 超额
            if 双计:
                差异.append(f"配额双计：{租户} 放行册同一租约重复入册 {','.join(双计)}")
            if 拒收落约:
                差异.append(f"拒收却落租约：{租户} {','.join(拒收落约)}")
            if 无约放行:
                差异.append(f"放行册有实轨无：{租户} {','.join(无约放行)}")
            if 超额:
                差异.append(f"超额申领：{租户} 生效 {生效数} 超过配额 {配额值}")
            核对.append(
                {
                    "租户": 租户,
                    "配额": 配额值,
                    "生效数": 生效数,
                    "拒收数": len(拒收集),
                    "放行册去重数": len({号 for (租, 号) in 放行计数 if 租 == 租户}),
                    "账实一致": 账实一致,
                }
            )
        return 核对, 差异
    finally:
        conn.close()
