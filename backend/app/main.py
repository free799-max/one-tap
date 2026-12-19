"""OneTap 应用入口模块。

负责创建 FastAPI 应用实例、注册中间件和路由、
管理应用生命周期（数据库初始化、插件发现、定时调度）。
"""

from contextlib import asynccontextmanager
from datetime import datetime

import logging

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.exceptions import APIException
from app.schemas.response import StandardResponse
from app.core.custom_route import CustomAPIRoute

from app.config import ensure_secret_key, settings
from app.api.auth import router as auth_router
from app.api.orchestration import deploy_tasks_router, orchestrations_router
from app.api.app_store import router as apps_router
from app.api.catalog import router as catalog_router
from app.api.dashboard import router as dashboard_router
from app.api.settings import router as settings_router
from app.api.integrations import router as integrations_router
from app.api.acceleration import router as acceleration_router
from app.api.license import router as license_router
from app.api.mcp import router as mcp_router, skills_router
from app.api.notifications import router as notifications_router
from app.api.resources import router as resources_router
from app.api.assets import router as assets_router

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理：启动时初始化资源，关闭时释放资源。"""
    ensure_secret_key()

    # 执行数据库迁移（包含 schema 与内置数据初始化）
    import asyncio
    from pathlib import Path
    from alembic.config import Config
    from alembic import command

    backend_dir = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    # alembic env 内部使用 asyncio.run，必须在独立线程执行以避免与当前事件循环冲突
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    # 建立宿主机路径软链别名，让 Compose 标签与相对挂载使用宿主机真实路径。
    # 旧项目数据库路径保持不变；任何映射失败都只告警，不阻断启动。
    from app.services.system.host_path_aliases import host_path_aliases

    try:
        await host_path_aliases.initialize()
    except Exception as exc:
        logger.warning("初始化宿主机路径别名失败：%s", exc)

    # 启动 reconciliation：进程重启后旧的部署协程已消亡，
    # 残留的 deploying 实例/实例组不可能仍在部署，统一置为 error 以便用户重试
    from sqlalchemy import update

    from app.database import async_session
    from app.models.orchestration import AppInstance, AppOrchestrationInstance

    async with async_session() as session:
        result = await session.execute(
            update(AppInstance)
            .where(AppInstance.status == "deploying")
            .values(status="error")
        )
        group_result = await session.execute(
            update(AppOrchestrationInstance)
            .where(AppOrchestrationInstance.status == "deploying")
            .values(status="error")
        )
        await session.commit()
        if result.rowcount:
            logger.warning(
                "启动 reconciliation：%s 个卡在 deploying 的实例已置为 error",
                result.rowcount,
            )
        if group_result.rowcount:
            logger.warning(
                "启动 reconciliation：%s 个卡在 deploying 的实例组已置为 error",
                group_result.rowcount,
            )

        # 清理 Docker 中已无容器的失败部署记录，避免它们长期出现在应用列表
        # 与集成选择器中；Docker 不可用或记录较新时不会删除。
        from app.services.orchestration.orphan_cleanup import (
            purge_orphaned_instances,
        )

        await purge_orphaned_instances(session)

    # 目录同步：配置管理端地址后，启动时同步一次并按间隔循环同步，
    # 失败仅告警不阻断启动；服务关闭时取消后台同步任务
    sync_task = None
    auto_update_task = None
    from app.services.manage_client import manage_base_urls

    if manage_base_urls():
        from app.services import catalog_sync

        async def _sync_catalog(stage: str) -> None:
            """依次同步分类字典、应用市场与编排方案，单类失败不影响其他。"""
            for label, sync in (
                ("分类字典", catalog_sync.sync_categories),
                ("应用市场", catalog_sync.sync_apps),
                ("编排方案", catalog_sync.sync_orchestrations),
            ):
                try:
                    await sync()
                except Exception as exc:
                    logger.warning("%s同步%s失败：%s", stage, label, exc)

        async def _auto_update_window() -> tuple[int, int] | None:
            """返回自动更新的夜间时段；未开启时返回 None。"""
            from app.database import async_session
            from app.services.system.config_service import system_config_service

            async with async_session() as db:
                config = await system_config_service.get_or_create(db)
                if not config.auto_update_enabled:
                    return None
                return (
                    int(config.auto_update_window_start),
                    int(config.auto_update_window_end),
                )

        async def _run_auto_update() -> None:
            """自动升级 OneTap 自己部署的实例，异常仅记录告警。"""
            from app.services.orchestration import auto_update

            try:
                await auto_update.run_auto_update()
            except Exception as exc:
                logger.warning("自动更新实例失败：%s", exc)

        # 只在夜间时段运行，且同一晚只跑一轮；启动时若正好在时段内则补跑一次
        from app.services.orchestration.auto_update import (
            in_update_window,
            window_key,
        )

        last_window: str | None = None
        if settings.MANAGE_SYNC_ON_STARTUP:
            await _sync_catalog("启动时")

        window = await _auto_update_window()
        if window is not None:
            now = datetime.now()
            if in_update_window(now, *window):
                last_window = window_key(now, *window)
                auto_update_task = asyncio.create_task(_run_auto_update())

        async def _sync_loop():
            """夜间时段内同步应用市场并自动升级，过了时段就跳过。"""
            nonlocal last_window
            while True:
                await asyncio.sleep(settings.MANAGE_SYNC_INTERVAL_MINUTES * 60)
                window = await _auto_update_window()
                if window is None:
                    continue
                now = datetime.now()
                if not in_update_window(now, *window):
                    continue
                key = window_key(now, *window)
                if key == last_window:
                    continue
                last_window = key
                await _sync_catalog("夜间")
                await _run_auto_update()

        sync_task = asyncio.create_task(_sync_loop())

    # 音乐自动整理：按实例组应用配置中的间隔定时扫描并调用
    # Music Tag Web 完成刮削/整理，不依赖改造镜像。
    from app.services.orchestration.music_auto import music_auto_service

    music_auto_service.start_scheduler()

    # Reader 自动同步：定时导出书架 EPUB 到二毛书库并触发扫描。
    from app.services.orchestration.reader_auto import reader_auto_service

    reader_auto_service.start_scheduler()

    # MoviePilot 分类目录出现后，为同组 Jellyfin/Emby 补齐媒体库。
    from app.services.orchestration.media_library_sync import (
        media_library_sync_service,
    )

    media_library_sync_service.start_scheduler()

    # 通知中心：分发 outbox，并同步各资源域的订阅/下载状态。
    from app.services.notifications.dispatcher import notification_dispatcher
    from app.services.notifications.sync import notification_sync_service

    notification_dispatcher.start_scheduler()
    notification_sync_service.start_scheduler()

    # 微信 ClawBot：长轮询上行消息，保持 context_token 新鲜并唤醒积压通知。
    from app.services.notifications.wechat_keeper import wechat_context_keeper

    wechat_context_keeper.start_scheduler()

    # Hosts 优选：按系统设置中的模式定时维护 AdGuard DNS 重写。
    from app.services.system.hosts_optimizer_service import hosts_optimizer_service

    hosts_optimizer_service.start_scheduler()

    # 网络加速：按数据库配置自动更新本机 Mihomo 订阅。
    from app.services.acceleration.sync_scheduler import accel_sync_service

    accel_sync_service.start_scheduler()

    # 授权证书启动时刷新一次，之后按配置周期刷新。
    from app.services.licensing import licensing_service

    licensing_service.start_scheduler()

    # 安装上报：启动时登记本机安装，之后每天上报一次，用于管理端统计。
    from app.services.installation_report import installation_reporter

    installation_reporter.start_scheduler()

    from app.services.system.self_update import self_update_service

    self_update_service.start_scheduler()

    from app.services.mcp.server import mcp_lifespan

    async with mcp_lifespan():
        try:
            yield
        finally:
            await music_auto_service.stop_scheduler()
            await reader_auto_service.stop_scheduler()
            await media_library_sync_service.stop_scheduler()
            await notification_sync_service.stop_scheduler()
            await notification_dispatcher.stop_scheduler()
            await wechat_context_keeper.stop_scheduler()
            await hosts_optimizer_service.stop_scheduler()
            await accel_sync_service.stop_scheduler()
            await licensing_service.stop_scheduler()
            await installation_reporter.stop_scheduler()
            await self_update_service.stop_scheduler()

            if auto_update_task is not None:
                auto_update_task.cancel()
                try:
                    await auto_update_task
                except asyncio.CancelledError:
                    pass

            if sync_task is not None:
                sync_task.cancel()
                try:
                    await sync_task
                except asyncio.CancelledError:
                    pass


# 创建 FastAPI 应用实例
app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
app.router.route_class = CustomAPIRoute


@app.exception_handler(APIException)
async def api_exception_handler(request: Request, exc: APIException):
    """捕获业务 API 异常，返回统一格式。"""
    return JSONResponse(
        status_code=exc.status_code,
        content=StandardResponse.fail(exc.message).model_dump(),
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    """捕获 FastAPI HTTPException，统一包装为标准格式。"""
    message = exc.detail if isinstance(exc.detail, str) else "请求失败"
    return JSONResponse(
        status_code=exc.status_code,
        content=StandardResponse.fail(message).model_dump(),
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    """捕获未预料异常，返回 500 统一格式。"""
    logger.exception("未处理异常: %s", exc)
    return JSONResponse(
        status_code=500,
        content=StandardResponse.fail("服务器内部错误").model_dump(),
    )

# 配置 CORS 中间件，允许的来源由 CORS_ORIGINS 配置（逗号分隔）
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list(),
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册所有 API 路由
app.include_router(auth_router)
app.include_router(orchestrations_router)
app.include_router(apps_router)
app.include_router(catalog_router)
app.include_router(dashboard_router)
app.include_router(deploy_tasks_router, prefix="/api")
app.include_router(settings_router)
app.include_router(integrations_router)
app.include_router(acceleration_router)
app.include_router(license_router)
app.include_router(mcp_router)
app.include_router(skills_router)
app.include_router(notifications_router)
app.include_router(resources_router)
app.include_router(assets_router)

# Docker 管理路由（依赖可选的 Docker 环境）
from app.api.docker import router as docker_router
app.include_router(docker_router)

# MCP 使用独立 ASGI 子应用，不能经过 StandardResponse 包装。
from app.services.mcp.routes import mcp_routes
app.router.routes.extend(mcp_routes)


@app.get("/api/health")
async def health_check():
    """健康检查端点，用于监控应用运行状态。"""
    return {"status": "ok", "app": settings.APP_NAME}
