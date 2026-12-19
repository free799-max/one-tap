"""OneTap 自身的手动与自动更新协调服务。"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import uuid
from datetime import datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import APIException
from app.database import async_session
from app.models.system_config import SystemConfig
from app.services.manage_client import ManageRequestError
from app.services.system.self_update_store import (
    ACTIVE_STATUSES,
    TERMINAL_STATUSES,
    SelfUpdateStore,
    utc_now,
)
from app.services.system.version_info import get_release_history, is_newer_stable

logger = logging.getLogger(__name__)


class SelfUpdateService:
    def __init__(self):
        self._start_lock = asyncio.Lock()
        self._prepare_tasks: set[asyncio.Task] = set()
        self._scheduler_task: asyncio.Task | None = None
        self._last_auto_window: str | None = None

    @property
    def store(self) -> SelfUpdateStore:
        return SelfUpdateStore(settings.DATA_ROOT)

    def latest_job(self) -> dict | None:
        return self.store.latest()

    def get_job(self, job_id: str) -> dict | None:
        return self.store.read(job_id)

    def history(self, limit: int = 20) -> list[dict]:
        return self.store.history(limit)

    async def start_update(self, target_version: str, mode: str = "manual") -> dict:
        if self._start_lock.locked():
            raise APIException("已有 OneTap 更新任务正在启动", 409)
        async with self._start_lock:
            latest = self.store.latest()
            if latest and latest.get("status") in ACTIVE_STATUSES:
                raise APIException("已有 OneTap 更新任务正在执行", 409)

            release = await self._target_release(target_version)
            current_version = settings.APP_VERSION.strip()
            if not is_newer_stable(target_version, current_version):
                raise APIException("当前部署版本不支持更新到该版本", 400)
            target_image = str(release.get("image") or "").strip()
            if not target_image:
                raise APIException("目标版本缺少镜像地址", 400)

            spec = await asyncio.to_thread(self._deployment_spec, target_image)
            job = {
                "id": uuid.uuid4().hex,
                "status": "queued",
                "mode": mode,
                "current_version": current_version,
                "target_version": target_version,
                "current_image": spec["old_image"],
                "target_image": target_image,
                "created_at": utc_now(),
                "updated_at": utc_now(),
                "finished_at": None,
                "error": None,
                "notification_sent_at": None,
            }
            self.store.write(job)
            task = asyncio.create_task(self._prepare_and_launch(job, spec))
            self._prepare_tasks.add(task)
            task.add_done_callback(self._prepare_tasks.discard)
            return job

    async def _target_release(self, target_version: str) -> dict:
        result = await get_release_history()
        if result.get("update_check_error"):
            raise APIException(
                f"无法读取管理端发布信息：{result['update_check_error']}", 503
            )
        release = next(
            (
                item
                for item in result["releases"]
                if item.get("version") == target_version
            ),
            None,
        )
        if release is None:
            raise APIException("目标版本未在管理端发布", 404)
        return release

    @staticmethod
    def _deployment_spec(target_image: str) -> dict:
        from app.services.docker import docker_manager

        try:
            client = docker_manager._client
            container = client.containers.get(socket.gethostname())
        except Exception as exc:
            raise APIException(
                "仅支持通过 Docker Compose 部署的 OneTap 进行页面更新", 400
            ) from exc

        labels = container.attrs.get("Config", {}).get("Labels", {}) or {}
        if labels.get("com.docker.compose.service") != "app":
            raise APIException("当前容器不是 OneTap Compose app 服务", 400)
        project = str(labels.get("com.docker.compose.project") or "").strip()
        working_dir = str(
            labels.get("com.docker.compose.project.working_dir") or ""
        ).strip()
        config_files = [
            item.strip()
            for item in str(
                labels.get("com.docker.compose.project.config_files") or ""
            ).split(",")
            if item.strip()
        ]
        if not project or not working_dir or not config_files:
            raise APIException("无法读取 OneTap 的 Compose 部署信息", 400)
        config_files = [
            str(
                Path(path)
                if Path(path).is_absolute()
                else Path(working_dir) / path
            )
            for path in config_files
        ]

        data_root = str(Path(settings.DATA_ROOT).resolve())
        data_mount = next(
            (
                mount
                for mount in container.attrs.get("Mounts", []) or []
                if str(mount.get("Destination") or "") == data_root
            ),
            None,
        )
        if data_mount is None:
            raise APIException("无法确定 OneTap 数据目录的宿主机挂载", 400)
        data_source = str(data_mount.get("Source") or data_mount.get("Name") or "")
        if not data_source:
            raise APIException("OneTap 数据目录挂载信息不完整", 400)

        old_image = str(container.attrs.get("Config", {}).get("Image") or "").strip()
        if not old_image:
            raise APIException("无法确定当前 OneTap 镜像", 400)
        if old_image == target_image:
            raise APIException("当前已经使用目标镜像", 400)

        volumes = {
            "/var/run/docker.sock": {"bind": "/var/run/docker.sock", "mode": "rw"},
            working_dir: {"bind": working_dir, "mode": "rw"},
            data_source: {"bind": data_root, "mode": "rw"},
        }
        for config_file in config_files:
            path = Path(config_file)
            if not path.is_relative_to(working_dir):
                volumes[str(path)] = {"bind": str(path), "mode": "ro"}

        return {
            "old_image": old_image,
            "project": project,
            "working_dir": working_dir,
            "config_files": config_files,
            "data_root": data_root,
            "volumes": volumes,
        }

    async def _prepare_and_launch(self, job: dict, spec: dict) -> None:
        try:
            self.store.transition(job, status="pulling")
            from app.services.docker import docker_manager

            client = docker_manager._client
            await asyncio.to_thread(client.images.pull, job["target_image"])
            await asyncio.to_thread(self._check_updater_image, client, job["target_image"])
            updater = await asyncio.to_thread(
                self._launch_updater, client, job, spec
            )
            current = self.store.read(job["id"]) or job
            self.store.write(
                {
                    **current,
                    "updater_container_id": updater.id,
                    "updater_started_at": utc_now(),
                }
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("启动 OneTap updater 失败：%s", exc)
            self.store.transition(job, status="failed", error=str(exc))

    @staticmethod
    def _check_updater_image(client, image: str) -> None:
        client.containers.run(
            image,
            entrypoint=["python"],
            command=[
                "-c",
                "from pathlib import Path; "
                "raise SystemExit(0 if Path('/usr/local/bin/onetap-self-update').is_file() else 1)",
            ],
            remove=True,
        )

    @staticmethod
    def _launch_updater(client, job: dict, spec: dict):
        return client.containers.run(
            job["target_image"],
            entrypoint=["/usr/local/bin/onetap-self-update"],
            detach=True,
            auto_remove=True,
            init=True,
            network_disabled=True,
            name=f"onetap-self-update-{job['id'][:8]}",
            labels={"vip.one-tap.self-update": job["id"]},
            environment={
                "SELF_UPDATE_JOB_ID": job["id"],
                "TARGET_IMAGE": job["target_image"],
                "OLD_IMAGE": spec["old_image"],
                "COMPOSE_PROJECT": spec["project"],
                "COMPOSE_WORKING_DIR": spec["working_dir"],
                "COMPOSE_FILES": json.dumps(spec["config_files"]),
                "DATA_ROOT": spec["data_root"],
            },
            volumes=spec["volumes"],
        )

    async def set_auto_update(self, db: AsyncSession, enabled: bool) -> dict:
        from app.services.system import system_config_service

        config = await system_config_service.get_or_create(db)
        config.onetap_auto_update_enabled = enabled
        await db.flush()
        return self.auto_update_config(config)

    @staticmethod
    def auto_update_config(config) -> dict:
        return {
            "enabled": bool(config.onetap_auto_update_enabled),
            "window_start": int(config.auto_update_window_start),
            "window_end": int(config.auto_update_window_end),
        }

    async def run_auto_update(self) -> dict:
        from app.services.orchestration.auto_update import in_update_window, window_key

        async with async_session() as db:
            config = await db.get(SystemConfig, 1)
            if config is None or not config.onetap_auto_update_enabled:
                return {"skipped": True, "reason": "disabled"}
            window = (
                int(config.auto_update_window_start),
                int(config.auto_update_window_end),
            )
        now = datetime.now()
        if not in_update_window(now, *window):
            return {"skipped": True, "reason": "outside_window"}
        key = window_key(now, *window)
        if key == self._last_auto_window:
            return {"skipped": True, "reason": "already_checked"}
        latest = self.store.latest()
        if latest and latest.get("status") in ACTIVE_STATUSES:
            return {"skipped": True, "reason": "active"}
        result = await get_release_history()
        if result.get("update_check_error"):
            return {"skipped": True, "reason": "check_failed"}
        self._last_auto_window = key
        releases = result.get("releases") or []
        if not releases:
            return {"skipped": True, "reason": "no_release"}
        target = str(releases[0].get("version") or "")
        if not is_newer_stable(target, settings.APP_VERSION):
            return {"skipped": True, "reason": "latest"}
        if any(
            job.get("target_version") == target
            and job.get("status") in {"failed", "rolled_back"}
            for job in self.store.history()
        ):
            return {"skipped": True, "reason": "failed_version"}
        job = await self.start_update(target, mode="auto")
        return {"started": True, "job_id": job["id"]}

    async def _notify_latest(self) -> None:
        job = self.store.latest()
        if (
            not job
            or job.get("status") not in TERMINAL_STATUSES
            or job.get("notification_sent_at")
        ):
            return
        from app.services.notifications.events import emit

        status = job["status"]
        title = (
            f"OneTap 已更新到 {job['target_version']}"
            if status == "succeeded"
            else f"OneTap 更新到 {job['target_version']} 失败"
        )
        async with async_session() as db:
            await emit(
                db,
                event_type="system.updated" if status == "succeeded" else "action.failed",
                title=title,
                markdown=f"**{title}**\n\n{job.get('error') or '更新与健康检查均已通过。'}",
                subject_key=job["id"],
                dedupe_key=f"self-update:{job['id']}",
                severity="normal" if status == "succeeded" else "high",
                payload={"job_id": job["id"], "status": status},
            )
            await db.commit()
        job["notification_sent_at"] = utc_now()
        self.store.write(job)

    def _recover_unlaunched(self) -> None:
        job = self.store.latest()
        if (
            job
            and job.get("status") in ACTIVE_STATUSES
            and not job.get("updater_container_id")
            and not self._prepare_tasks
        ):
            self.store.transition(
                job,
                status="failed",
                error="主程序在更新器启动前退出，未重建应用容器",
            )

    async def _loop(self) -> None:
        ticks = 0
        while True:
            try:
                self._recover_unlaunched()
                await self._notify_latest()
                if ticks % 6 == 0:
                    await self.run_auto_update()
            except (APIException, ManageRequestError) as exc:
                logger.info("OneTap 自动更新跳过：%s", exc)
            except Exception as exc:
                logger.warning("OneTap 自更新后台任务失败：%s", exc)
            ticks += 1
            await asyncio.sleep(5)

    def start_scheduler(self) -> None:
        if self._scheduler_task and not self._scheduler_task.done():
            return
        self._scheduler_task = asyncio.create_task(self._loop())

    async def stop_scheduler(self) -> None:
        task = self._scheduler_task
        self._scheduler_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


self_update_service = SelfUpdateService()
