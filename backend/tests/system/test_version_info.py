"""OneTap 当前版本与最新正式版查询测试。"""

import httpx

from app.config import settings
from app.services.system import version_info


async def _auth(client) -> dict:
    await client.post(
        "/api/auth/register", json={"username": "version", "password": "pass123456"}
    )
    login = await client.post(
        "/api/auth/login", json={"username": "version", "password": "pass123456"}
    )
    token = login.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_version_endpoint_returns_current_and_latest(client, monkeypatch):
    monkeypatch.setattr(settings, "APP_VERSION", "v1.2.3")

    async def latest_release():
        return {
            "version": "v1.3.0",
            "changelog": "- 新增版本展示",
            "release_url": "https://example.com/v1.3.0",
            "published_at": "2026-12-18T08:00:00Z",
        }, None

    monkeypatch.setattr(version_info, "fetch_latest_stable_release", latest_release)
    response = await client.get("/api/settings/version", headers=await _auth(client))

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["current_version"] == "v1.2.3"
    assert data["latest_release"]["version"] == "v1.3.0"
    assert data["latest_release"]["changelog"] == "- 新增版本展示"
    assert data["update_available"] is True
    assert data["update_check_error"] is None


async def test_version_endpoint_keeps_current_when_check_fails(client, monkeypatch):
    monkeypatch.setattr(settings, "APP_VERSION", "dev")

    async def failed_check():
        return None, "未配置管理端地址"

    monkeypatch.setattr(version_info, "fetch_latest_stable_release", failed_check)
    response = await client.get("/api/settings/version", headers=await _auth(client))

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "current_version": "dev",
        "latest_release": None,
        "update_available": False,
        "update_check_error": "未配置管理端地址",
    }


async def test_fetch_latest_stable_release_unwraps_manage_response(monkeypatch):
    monkeypatch.setattr(settings, "MANAGE_BASE_URL", "https://manage.example.com")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/public/onetap/releases/latest"
        assert request.url.params["channel"] == "stable"
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {"version": "v2.0.0", "changelog": "- 新功能"},
                "message": "ok",
            },
        )

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        version_info.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(
            transport=httpx.MockTransport(handler), **kwargs
        ),
    )

    release, error = await version_info.fetch_latest_stable_release()
    assert error is None
    assert release == {"version": "v2.0.0", "changelog": "- 新功能"}


def test_stable_version_comparison_handles_prerelease_and_dev():
    assert version_info.is_newer_stable("v1.3.0", "v1.2.9") is True
    assert version_info.is_newer_stable("v1.3.0", "v1.3.0-rc.2") is True
    assert version_info.is_newer_stable("v1.3.0", "v1.3.0") is False
    assert version_info.is_newer_stable("v1.3.0", "v1.4.0") is False
    assert version_info.is_newer_stable("v1.3.0", "dev") is False


async def test_release_history_endpoint(client, monkeypatch):
    async def release_data(path: str):
        assert path == ""
        return [
            {"version": "v1.3.0", "changelog": "- 新功能"},
            {"version": "v1.2.3", "changelog": "- 修复问题"},
        ], None

    monkeypatch.setattr(version_info, "_fetch_release_data", release_data)
    response = await client.get(
        "/api/settings/version/history", headers=await _auth(client)
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert [item["version"] for item in data["releases"]] == ["v1.3.0", "v1.2.3"]
    assert data["update_check_error"] is None
