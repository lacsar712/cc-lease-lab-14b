from __future__ import annotations

from app.db import 连接
from app.services import 校验, 说明

_状态生效 = ("生效中", "已续约")


def 租约台账(池键: str | None = None) -> dict:
    conn = 连接()
    try:
        池列表 = 说明.资源池列表()
        if 池键:
            池列表 = [p for p in 池列表 if p["池键"] == 池键]
        明细 = []
        for p in 池列表:
            # 按租约号去重：同一张租约绝不因旁路账而加两次。
            租约 = conn.execute(
                """SELECT 状态, COUNT(DISTINCT 租约号) AS c FROM 租约
                   WHERE 池键=? GROUP BY 状态""",
                (p["池键"],),
            ).fetchall()
            状态分布 = {r["状态"]: r["c"] for r in 租约}
            明细.append(
                {
                    "池键": p["池键"],
                    "名称": p["名称"],
                    "容量": p["容量"],
                    "已占": p["已占"],
                    "启用": bool(p["启用"]),
                    "状态分布": 状态分布,
                    "生效计数": 状态分布.get("生效中", 0) + 状态分布.get("已续约", 0),
                }
            )
        return {"生成于": 校验.此刻(), "池数": len(明细), "明细": 明细}
    finally:
        conn.close()


def 租户汇总() -> list:
    """租户台账：实轨去重计数，配额与拒收数分列，绝不并表相加。

    活跃数只读租约表（COUNT DISTINCT 租约号）；
    拒收数只读拒收册；两者不相加、不互替。
    """
    conn = 连接()
    try:
        租约行 = conn.execute(
            """SELECT 租户,
               COUNT(DISTINCT 租约号) AS 租约数,
               COUNT(DISTINCT CASE WHEN 状态 IN (?,?) THEN 租约号 END) AS 活跃数
               FROM 租约 GROUP BY 租户""",
            _状态生效,
        ).fetchall()
        配额表 = {
            r["租户"]: int(r["配额"])
            for r in conn.execute("SELECT 租户,配额 FROM 租户配额").fetchall()
        }
        拒收表 = {
            r["租户"]: int(r["c"])
            for r in conn.execute(
                "SELECT 租户, COUNT(*) AS c FROM 配额申领册 WHERE 结果='拒收' GROUP BY 租户"
            ).fetchall()
        }
        出 = []
        见 = set()
        for r in 租约行:
            租户 = r["租户"]
            见.add(租户)
            活跃数 = int(r["活跃数"])
            配额值 = 配额表.get(租户)
            出.append(
                {
                    "租户": 租户,
                    "租约数": int(r["租约数"]),
                    "活跃数": 活跃数,
                    "配额": 配额值,
                    "拒收数": 拒收表.get(租户, 0),
                    "已满": 配额值 is not None and 活跃数 >= 配额值,
                }
            )
        只设配额无租约 = [t for t in 配额表 if t not in 见]
        for 租户 in 只设配额无租约:
            配额值 = 配额表[租户]
            出.append(
                {
                    "租户": 租户,
                    "租约数": 0,
                    "活跃数": 0,
                    "配额": 配额值,
                    "拒收数": 拒收表.get(租户, 0),
                    "已满": 配额值 is not None and 0 >= 配额值,
                }
            )
        出.sort(key=lambda x: (-x["活跃数"], x["租户"]))
        return 出
    finally:
        conn.close()