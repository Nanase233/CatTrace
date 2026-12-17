"""PR-01：Web 认证、权限与数据保护回归测试。

覆盖：
- 删除重复匿名 /api/feed 后，游客调用受保护投喂接口返回 401。
- 登录用户投喂正确更新积分与投喂次数。
- 未配置测试验证码时登录返回 503；配置后可登录。
- /api/export 无管理员令牌拒绝、有令牌放行且不含用户 token。
- /api/reports 公开列表不含举报人联系方式。
- /api/location 不信任客户端 volunteer_id，仅服务端认证身份可得精确位置。
- 清理日志 / 训练 / 重置 / 求助解决等管理接口需要管理员令牌。

说明：这些测试需要 Flask + pydantic 依赖（见 requirements.txt）。
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "contracts" / "python"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@pytest.fixture()
def api(tmp_path, monkeypatch):
    """构造一个隔离了数据文件与环境变量的 app 测试客户端。"""
    data_file = tmp_path / "data.json"
    monkeypatch.setenv("PROJECTCAT_DATA_FILE", str(data_file))
    monkeypatch.setenv("PROJECTCAT_ADMIN_TOKEN", "test-admin-token")
    monkeypatch.setenv("CATTRACE_TEST_LOGIN_CODE", "8888")

    for name in list(sys.modules):
        if name == "app":
            del sys.modules[name]
    app_mod = importlib.import_module("app")
    app_mod.app.config.update(TESTING=True)
    client = app_mod.app.test_client()
    return client, app_mod, data_file


def _login(client, phone="13800000001", code="8888"):
    return client.post("/api/auth/login", json={"phone": phone, "code": code})


def _auth_header(client, phone="13800000001"):
    resp = _login(client, phone=phone)
    assert resp.status_code == 200
    return {"Authorization": "Bearer " + resp.get_json()["token"]}


# --- P0-1：重复路由 / 投喂鉴权 -------------------------------------------

def test_feed_requires_login(api):
    client, _, _ = api
    resp = client.post("/api/feed", json={"cat_id": 1})
    assert resp.status_code == 401
    assert resp.get_json().get("need_login") is True


def test_login_feed_updates_user_stats(api):
    client, app_mod, _ = api
    headers = _auth_header(client)
    resp = client.post("/api/feed", json={"cat_id": 1}, headers=headers)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body.get("success") is True
    assert body.get("is_guest") is False

    data = app_mod.load_data()
    user = next(u for u in data["users"] if u["phone"] == "13800000001")
    # 注册送 5 分，投喂一次 +1 => 6；注册初始 feed_count=0，投喂 +1 => 1
    assert user["points"] == 6
    assert user["feed_count"] == 1


def test_guest_feed_first_ok_then_limited(api):
    client, _, _ = api
    payload = {"cat_id": 1, "guest_id": "guest_test_001"}
    first = client.post("/api/feed-as-guest", json=payload)
    assert first.status_code == 200
    second = client.post("/api/feed-as-guest", json=payload)
    assert second.status_code == 403


# --- P0-2：固定验证码 -----------------------------------------------------

def test_login_503_when_no_test_code(api, monkeypatch):
    client, _, _ = api
    monkeypatch.delenv("CATTRACE_TEST_LOGIN_CODE", raising=False)
    resp = _login(client)
    assert resp.status_code == 503


def test_login_rejects_wrong_code(api, monkeypatch):
    client, _, _ = api
    monkeypatch.setenv("CATTRACE_TEST_LOGIN_CODE", "8888")
    resp = _login(client, code="0000")
    assert resp.status_code == 400


# --- P0-3：导出与举报数据保护 ---------------------------------------------

def test_export_requires_admin(api):
    client, _, _ = api
    assert client.get("/api/export").status_code in (401, 403)


def test_export_with_admin_token_strips_user_token(api):
    client, app_mod, _ = api
    _auth_header(client)  # 生成一个带 token 的用户
    resp = client.get("/api/export", headers={"X-Admin-Token": "test-admin-token"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert all("token" not in u for u in data.get("users", []))
    # load_data 仍保留 token，说明脱敏只影响响应，不破坏业务数据
    assert any(u.get("token") for u in app_mod.load_data().get("users", []))


def test_reports_public_list_has_no_contact(api):
    client, app_mod, _ = api
    data = app_mod.load_data()
    data["reports"].append({
        "id": 99, "cat_id": 1, "cat_name": "咪咪",
        "report_type": "injury", "description": "受伤",
        "reporter_name": "张三", "reporter_contact": "13800000000",
        "is_emergency": False, "status": "pending",
        "time": "2026-01-01T00:00:00", "evidence": [],
    })
    app_mod.save_data(data)

    resp = client.get("/api/reports")
    assert resp.status_code == 200
    row = resp.get_json()[0]
    assert "reporter_contact" not in row
    assert "reporter_name" not in row
    assert row["cat_name"] == "咪咪"


# --- P0-4：精确位置权限 ---------------------------------------------------

def test_location_ignores_forged_volunteer_id(api):
    client, app_mod, _ = api
    # 匿名 + 伪造 volunteer_id 只能拿到区域级位置
    resp = client.get("/api/location/1?volunteer_id=1")
    assert resp.status_code == 200
    assert resp.get_json()["is_precise"] is False
    assert " - " not in resp.get_json()["location"]


def test_location_precise_for_verified_volunteer(api):
    client, app_mod, _ = api
    headers = _auth_header(client, phone="13900000002")

    data = app_mod.load_data()
    data["volunteers"].append({
        "id": 1, "name": "志愿者", "phone": "13900000002",
        "status": "approved", "verified": True,
    })
    app_mod.save_data(data)

    resp = client.get("/api/location/1", headers=headers)
    assert resp.status_code == 200
    assert resp.get_json()["is_precise"] is True


# --- 管理接口鉴权 ---------------------------------------------------------

@pytest.mark.parametrize("method,path", [
    ("POST", "/api/admin/reset"),
    ("POST", "/api/cleanup-logs"),
    ("POST", "/api/learning/train"),
    ("POST", "/api/emergency/alert/1/resolve"),
])
def test_admin_endpoints_require_token(api, method, path):
    client, _, _ = api
    resp = client.open(path, method=method)
    assert resp.status_code == 401
