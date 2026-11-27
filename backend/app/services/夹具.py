from __future__ import annotations

import json
from pathlib import Path

from app.db import 夹具目录
from app.services import 配额, 租约


def 列表() -> list:
    if not 夹具目录.is_dir():
        return []
    out = []
    for p in sorted(夹具目录.glob("*.json")):
        out.append({"名称": p.stem, "文件": p.name})
    return out


def 读取(name: str) -> dict:
    路径 = 夹具目录 / f"{name}.json"
    if not 路径.is_file():
        路径 = 夹具目录 / name
    if not 路径.is_file():
        raise FileNotFoundError(name)
    return json.loads(路径.read_text(encoding="utf-8"))


def 批量申领(name: str) -> list:
    体 = 读取(name)
    if 体.get("配额") is not None:
        # 夹具可声明配套配额：让超额申领成为可复现的固定用例。
        租户们 = {str(item.get("租户")) for item in 体.get("租约", [])}
        for 租户 in 租户们:
            配额.设配额(租户, 体["配额"])
    out = []
    for item in 体.get("租约", []):
        try:
            out.append(租约.申领(item))
        except ValueError as e:
            # 逐条回报：一条被拒收不拖垮整批，拒收原因与已放行条目一并返回。
            out.append(
                {
                    "租约号": item.get("租约号", ""),
                    "租户": item.get("租户", ""),
                    "结果": "拒收",
                    "错误": str(e),
                }
            )
    return out