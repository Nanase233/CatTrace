"""PR-05：健康检查与设备状态端点回归测试。

- /health/live 始终 200，不触碰依赖。
- /health/ready 在依赖就绪时返回 ready，数据不可写时返回 503。
- /api/device/status 在未配直播地址时明确标注 mock/demo。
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
    data_file = tmp_path / "data.json"
    monkeypatch.setenv("PROJECTCAT_DATA_FILE", str(data_file))
    monkeypatch.delenv("CATTRACE_LIVE_URL", raising=False)
    for name in list(sys.modules):
        if name == "app":
            del sys.modules[name]
    app_mod = importlib.import_module("app")
    app_mod.app.config.update(TESTING=True)
    return app_mod.app.test_client(), app_mod, data_file


def test_health_live_always_ok(api):
    client, _, _ = api
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"


def test_health_ready_ok_when_data_writable(api):
    client, _, _ = api
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ready"


def test_health_ready_returns_503_when_unwritable(api, monkeypatch):
    client, app_mod, _ = api
    monkeypatch.setattr(app_mod, "os", _FakeOs(app_mod.os))
    resp = client.get("/health/ready")
    assert resp.status_code == 503
    assert resp.get_json()["status"] == "not_ready"


class _FakeOs:
    """让 os.access 一律返回 False，模拟依赖未就绪。"""

    def __init__(self, real_os):
        self._real = real_os

    def access(self, *args, **kwargs):
        return False

    def __getattr__(self, name):
        return getattr(self._real, name)


def test_device_status_reports_mock_when_no_live_url(api):
    client, _, _ = api
    resp = client.get("/api/device/status")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["mock"] is True
    assert body["inference_mode"] == "demo"
    assert body["data_source"] == "local-json"
