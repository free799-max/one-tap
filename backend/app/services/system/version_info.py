"""OneTap 当前版本与管理端正式版更新信息。"""

import logging
import re

import httpx

from app.config import settings
from app.services.manage_client import ManageRequestError, with_manage_fallback

logger = logging.getLogger(__name__)

_VERSION_PATTERN = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.]+))?$"
)


def is_newer_stable(candidate: str, current: str) -> bool:
    """比较正式版本；开发版和无法识别的版本不提示更新。"""
    candidate_match = _VERSION_PATTERN.fullmatch(candidate.strip())
    current_match = _VERSION_PATTERN.fullmatch(current.strip())
    if not candidate_match or not current_match or candidate_match.group(4):
        return False

    candidate_core = tuple(int(value) for value in candidate_match.groups()[:3])
    current_core = tuple(int(value) for value in current_match.groups()[:3])
    if candidate_core != current_core:
        return candidate_core > current_core
    return bool(current_match.group(4))


async def _fetch_release_data(path: str) -> tuple[object | None, str | None]:
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            response, _ = await with_manage_fallback(
                lambda base_url: client.get(
                    f"{base_url}/api/public/onetap/releases{path}",
                    params={"channel": "stable", "limit": 100},
                )
            )
    except (ManageRequestError, httpx.HTTPError, OSError) as exc:
        logger.warning("查询 OneTap 版本记录失败：%s", exc)
        return None, str(exc)

    if response.status_code == 404:
        return None, None
    if response.is_error:
        return None, f"管理端返回 HTTP {response.status_code}"

    try:
        payload = response.json()
        if isinstance(payload, dict) and "data" in payload:
            return payload["data"], None
        return payload, None
    except (ValueError, TypeError) as exc:
        logger.warning("解析 OneTap 版本记录响应失败：%s", exc)
        return None, "管理端版本响应格式无法识别"


async def fetch_latest_stable_release() -> tuple[dict | None, str | None]:
    """读取最新正式版；网络或响应异常只影响更新信息，不影响当前版本展示。"""
    release, error = await _fetch_release_data("/latest")
    if error or release is None:
        return None, error
    if not isinstance(release, dict) or not release.get("version"):
        return None, "管理端版本响应格式无法识别"
    return release, None


async def get_release_history() -> dict:
    releases, error = await _fetch_release_data("")
    if error:
        return {"releases": [], "update_check_error": error}
    if releases is None:
        return {"releases": [], "update_check_error": None}
    if not isinstance(releases, list) or not all(
        isinstance(item, dict) and item.get("version") for item in releases
    ):
        return {"releases": [], "update_check_error": "管理端版本响应格式无法识别"}
    return {"releases": releases, "update_check_error": None}


async def get_version_info() -> dict:
    current_version = settings.APP_VERSION.strip() or "dev"
    latest_release, update_check_error = await fetch_latest_stable_release()
    latest_version = str(latest_release.get("version", "")) if latest_release else ""
    return {
        "current_version": current_version,
        "latest_release": latest_release,
        "update_available": bool(
            latest_version and is_newer_stable(latest_version, current_version)
        ),
        "update_check_error": update_check_error,
    }
