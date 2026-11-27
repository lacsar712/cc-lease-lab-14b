import os
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["数据目录"] = _tmp
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")
os.environ["会话密钥"] = "test-quota-jia-key"

import pytest

from app import seed
from app.services import 配额, 台账, 说明, 租约


def setup_module():
    seed.初始化库()


def test_满配额拒申领且不落租约():
    租户 = "甲配额租户"
    配额.设配额(租户, 1)
    首单 = 租约.申领(
        {
            "池键": "pool-storage",
            "租户": 租户,
            "租期分钟": 30,
            "立即生效": True,
            "租约号": "ls-jia-01",
        }
    )
    assert 首单["状态"] == "生效中"

    with pytest.raises(ValueError) as 捕获:
        租约.申领(
            {
                "池键": "pool-storage",
                "租户": 租户,
                "租期分钟": 30,
                "立即生效": True,
                "租约号": "ls-jia-02",
            }
        )
    assert "配额已满" in str(捕获.value)
    assert 说明.租约一条("ls-jia-02") is None

    同租户 = [r for r in 说明.租约列表() if r["租户"] == 租户]
    assert len(同租户) == 1


def test_台账按去重后租约计数不双计():
    租户 = "甲配额租户"
    行 = next(r for r in 台账.租户汇总() if r["租户"] == 租户)
    assert 行["活跃数"] == 1
    assert 行["配额"] == 1
    assert 行["已满"] is True


def test_拒收册与统计轨分列():
    租户 = "甲配额租户"
    拒收 = [r for r in 配额.拒收记录() if r["租户"] == 租户]
    assert len(拒收) == 1
    assert 拒收[0]["结果"] == "拒收"
    assert 拒收[0]["租约号"] == "ls-jia-02"

    视图 = next(r for r in 配额.租户视图() if r["租户"] == 租户)
    assert 视图["生效数"] == 1
    assert 视图["拒收数"] == 1


def test_接口拒满额并回报配额已满():
    from fastapi.testclient import TestClient

    from app.factory import create_app

    租户 = "甲接口租户"
    配额.设配额(租户, 1)
    租约.申领(
        {
            "池键": "pool-net",
            "租户": 租户,
            "租期分钟": 30,
            "立即生效": True,
            "租约号": "ls-jiaapi-01",
        }
    )
    with TestClient(create_app()) as client:
        assert client.post("/api/登录", json={"账号": "admin", "密码": "123456"}).status_code == 200
        r = client.post(
            "/api/租约/申领",
            json={
                "池键": "pool-net",
                "租户": 租户,
                "租期分钟": 30,
                "立即生效": True,
            },
        )
        assert r.status_code == 400
        assert "配额已满" in r.json()["错误"]

        rows = client.get("/api/租约").json()
        assert len([x for x in rows if x["租户"] == 租户]) == 1
