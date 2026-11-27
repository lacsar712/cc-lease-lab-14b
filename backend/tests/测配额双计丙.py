import os
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_tmp = tempfile.mkdtemp()
os.environ["数据目录"] = _tmp
os.environ["夹具目录"] = str(Path(__file__).resolve().parents[2] / "fixtures")
os.environ["会话密钥"] = "test-quota-bing-key"

from fastapi.testclient import TestClient

from app import seed
from app.db import 连接
from app.factory import create_app
from app.services import 配额, 台账, 说明


def setup_module():
    seed.初始化库()


_STATIC = Path(__file__).resolve().parents[1] / "app" / "static"


def test_三页同源都挂配额():
    规 = (_STATIC / "js" / "pages" / "rules.js").read_text(encoding="utf-8")
    台 = (_STATIC / "js" / "pages" / "leases.js").read_text(encoding="utf-8")
    证 = (_STATIC / "js" / "pages" / "reconcile.js").read_text(encoding="utf-8")
    assert "配额" in 规 and "/api/配额" in 规
    assert "配额" in 台 and "/api/配额" in 台
    assert "配额" in 证
    for name in ("租账规.html", "租约台.html", "租账互证.html"):
        assert "配额" in (_STATIC / name).read_text(encoding="utf-8")


def _登录() -> TestClient:
    c = TestClient(create_app())
    r = c.post("/api/登录", json={"账号": "admin", "密码": "123456"})
    assert r.status_code == 200
    return c


def test_五页同源读一致():
    租户 = "丙同源租户"
    配额.设配额(租户, 1)
    c = _登录()
    ok = c.post(
        "/api/租约/申领",
        json={"池键": "pool-db", "租户": 租户, "租期分钟": 30, "立即生效": True, "租约号": "ls-bing-01"},
    )
    assert ok.status_code == 200
    bad = c.post(
        "/api/租约/申领",
        json={"池键": "pool-db", "租户": 租户, "租期分钟": 30, "立即生效": True, "租约号": "ls-bing-02"},
    )
    assert bad.status_code == 400
    assert "配额已满" in bad.json()["错误"]

    概览 = c.get("/api/概览").json()
    租约表 = c.get("/api/租约", params={"状态": "生效中"}).json()
    台账行 = next(r for r in c.get("/api/台账/租户").json() if r["租户"] == 租户)
    配额行 = next(r for r in c.get("/api/配额").json() if r["租户"] == 租户)
    互证rep = c.post("/api/互证/跑").json()
    核行 = next(r for r in 互证rep["配额核对"] if r["租户"] == 租户)

    同源生效数 = [
        len([x for x in 租约表 if x["租户"] == 租户]),
        台账行["活跃数"],
        配额行["生效数"],
        核行["生效数"],
    ]
    assert 同源生效数 == [1, 1, 1, 1]
    assert 概览["生效中"] >= 1
    assert 台账行["拒收数"] == 1
    assert 配额行["已满"] is True


def test_夹具键超额申领复现():
    from app.services import 夹具

    out = 夹具.批量申领("超额申领样例")
    assert len(out) == 3
    放行 = [x for x in out if x.get("状态") == "生效中"]
    拒收 = [x for x in out if x.get("结果") == "拒收"]
    assert len(放行) == 1
    assert len(拒收) == 2
    assert all("配额已满" in x["错误"] for x in 拒收)
    租户 = "fixture-over"
    assert len([x for x in 说明.租约列表() if x["租户"] == 租户]) == 1
    行 = next(r for r in 台账.租户汇总() if r["租户"] == 租户)
    assert 行["活跃数"] == 1
    assert 行["拒收数"] == 2


def test_双会话抢末席只放行一单():
    租户 = "丙争用租户"
    配额.设配额(租户, 1)
    for lid in ("ls-bing-a", "ls-bing-b"):
        assert 说明.租约一条(lid) is None

    客甲 = _登录()
    客乙 = _登录()
    栅栏 = threading.Barrier(2)
    结果 = []

    def 抢(客, 租约号):
        栅栏.wait(timeout=10)
        r = 客.post(
            "/api/租约/申领",
            json={"池键": "pool-db", "租户": 租户, "租期分钟": 30, "立即生效": True, "租约号": 租约号},
        )
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=2) as 池:
        for out in 池.map(lambda a: 抢(*a), [(客甲, "ls-bing-a"), (客乙, "ls-bing-b")]):
            结果.append(out)

    状态码 = sorted(s for s, _ in 结果)
    assert 状态码 == [200, 400]
    拒 = next(body for s, body in 结果 if s == 400)
    assert "配额已满" in 拒["错误"]

    conn = 连接()
    try:
        落租 = conn.execute(
            "SELECT 租约号 FROM 租约 WHERE 租户=? AND 状态 IN ('生效中','已续约')",
            (租户,),
        ).fetchall()
        assert len(落租) == 1
        放行 = conn.execute(
            "SELECT DISTINCT 租约号 FROM 配额申领册 WHERE 租户=? AND 结果='放行'",
            (租户,),
        ).fetchall()
        assert len(放行) == 1
        assert 放行[0]["租约号"] == 落租[0]["租约号"]
        拒收 = conn.execute(
            "SELECT COUNT(*) FROM 配额申领册 WHERE 租户=? AND 结果='拒收'",
            (租户,),
        ).fetchone()[0]
        assert 拒收 == 1
    finally:
        conn.close()

    行 = next(r for r in 台账.租户汇总() if r["租户"] == 租户)
    assert 行["活跃数"] == 1
    assert 行["拒收数"] == 1
