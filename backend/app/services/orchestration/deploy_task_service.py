"""部署任务管理服务。

为应用商店部署和 Compose 部署提供统一的后台任务管理、
进度状态维护与 SSE 推送能力。
"""

import asyncio
import logging
import uuid

from app.services.orchestration.credentials import SENSITIVE_KEY_PATTERN
from app.core.task_manager import BaseTaskManager

logger = logging.getLogger(__name__)

# meta 中需要脱敏的敏感字段名（密码/密钥/令牌类）
_SENSITIVE_KEY_PATTERN = SENSITIVE_KEY_PATTERN
# meta 中完全不对外推送的字段（可能包含明文密码的渲染结果等）
_META_EXCLUDED_KEYS = frozenset({"rendered_yaml"})
_MASKED_VALUE = "***"


def sanitize_meta(meta: dict | None) -> dict | None:
    """对任务 meta 做脱敏处理，用于 SSE 事件对外推送。

    移除可能包含明文敏感信息的字段（如 rendered_yaml），
    并对 password/secret/token/key 类字段打码。
    """
    if meta is None:
        return None
    if not isinstance(meta, dict):
        return meta
    result = {}
    for key, value in meta.items():
        key_str = str(key)
        if key_str in _META_EXCLUDED_KEYS:
            continue
        if _SENSITIVE_KEY_PATTERN.search(key_str):
            result[key] = _MASKED_VALUE
        else:
            result[key] = value
    return result


class DeployTaskManager(BaseTaskManager):
    """部署任务管理器。

    管理后台部署任务的进度状态，支持 SSE 推送。
    """

    _active_status = "deploying"
    _timeout_error = "部署超时，请检查网络或 Compose 配置"

    def __init__(
        self,
        max_tasks: int = 50,
        ttl_seconds: int = 3600,
        max_concurrent: int = 5,
        task_timeout_seconds: int = 1800,
        max_history_size: int = 200,
    ):
        super().__init__(
            max_tasks=max_tasks,
            ttl_seconds=ttl_seconds,
            max_concurrent=max_concurrent,
            task_timeout_seconds=task_timeout_seconds,
        )
        self._max_history_size = max_history_size
        # 任务执行协程：停止按钮通过它中断镜像拉取等阻塞操作
        self._jobs: dict[str, asyncio.Task] = {}

    def track_job(self, task_id: str, job: asyncio.Task) -> None:
        """登记任务的执行协程，供停止按钮中断；协程结束后自动清理。"""
        if job is None:  # 测试或降级环境下可能没有真实协程
            return
        self._jobs[task_id] = job

        def _cleanup(done: asyncio.Task) -> None:
            if self._jobs.get(task_id) is done:
                self._jobs.pop(task_id, None)

        job.add_done_callback(_cleanup)

    def get_job(self, task_id: str) -> asyncio.Task | None:
        """获取仍在执行的协程，任务已结束或未登记时返回 None。"""
        job = self._jobs.get(task_id)
        if job is None or job.done():
            return None
        return job

    def can_stop(self, task: dict) -> bool:
        """判断任务当前是否支持停止。

        升级/装配任务由各自的执行登记表管理，其余任务以执行协程是否在跑为准。
        """
        if task.get("status") != self._active_status:
            return False
        if task.get("type") in ("app_upgrade", "orchestration_provision"):
            return True
        return self.get_job(task["task_id"]) is not None

    def _concurrency_limit_error(self) -> str:
        return (
            f"并发部署任务数已达上限（{self._max_concurrent}个），"
            f"请等待现有任务完成后再试"
        )

    def _available_slots(self) -> int:
        """持锁调用。普通部署占一个槽位，跟踪任务不占，批量任务按实际并发数计。"""
        running = sum(
            task["slots"]
            for task in self._tasks.values()
            if task.get("status") == self._active_status
        )
        return max(self._max_concurrent - running, 0)

    def _check_concurrency_limit(self):
        if not self._available_slots():
            raise RuntimeError(self._concurrency_limit_error())

    def available_slots(self) -> int:
        """返回当前可用的并发部署槽位数量（不含进度跟踪任务）。"""
        with self._lock:
            return self._available_slots()

    async def reserve_batch_slots(self, task_id: str) -> int:
        """等待空闲槽位并一次性分配给批量任务，等待期间不占用槽位。"""
        while True:
            with self._lock:
                for task in self._tasks.values():
                    self._check_task_timeout(task)
                batch = self._tasks.get(task_id)
                if not batch or batch["status"] != self._active_status:
                    return 0
                slots = min(self._available_slots(), len(batch["project_ids"]))
                if slots:
                    batch["slots"] = slots
                    return slots
            await asyncio.sleep(0.5)

    def finish_batch_project(self, task_id: str, project_id: int) -> None:
        """释放项目互斥保护，批次收尾时逐个归还空闲槽位。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if task:
                task["project_ids"].discard(project_id)
                task["slots"] = min(task["slots"], len(task["project_ids"]))

    def has_active_group_task(self, group_id: int) -> bool:
        """是否存在指定编排实例组的进行中任务（如组级升级、删除）。

        升级任务用 ``orchestration_group_id``，删除任务用 ``group_id``，
        两种都要识别，否则并发保护会漏判。
        """
        with self._lock:
            for task in self._tasks.values():
                if task.get("status") != self._active_status:
                    continue
                meta = task.get("meta") or {}
                if group_id in (
                    meta.get("orchestration_group_id"),
                    meta.get("group_id"),
                ):
                    return True
            return False

    def _new_progress(self, stage: str, percentage: int, message: str, detail: str | None = None) -> dict:
        """构造新的进度字典。"""
        return {
            "stage": stage,
            "percentage": max(0, min(100, percentage)),
            "message": message,
            "detail": detail,
        }

    def _build_notify(self, task: dict, **extra) -> dict:
        """构造对外推送的通知，meta 统一脱敏。"""
        notify = task["progress"].copy()
        notify["_task_status"] = task["status"]
        notify["_meta"] = sanitize_meta(task.get("meta"))
        notify["_can_stop"] = self.can_stop(task)
        notify.update(extra)
        return notify

    def create_task(
        self,
        task_type: str,
        instance_id: int | None = None,
        project_id: int | None = None,
        action: str | None = None,
        meta: dict | None = None,
        enforce_limit: bool = True,
        project_ids: set[int] | None = None,
    ) -> str:
        """创建新部署任务并返回 task_id。

        Args:
            enforce_limit: 是否占用并发槽位；进度跟踪类任务设为 False
        """
        task_id = str(uuid.uuid4())
        now = self._now()
        # 并发上限检查与任务插入在同一个锁临界区内完成，消除 TOCTOU 竞态
        with self._lock:
            if enforce_limit:
                self._check_concurrency_limit()
            self._cleanup_expired()
            self._tasks[task_id] = {
                "task_id": task_id,
                "type": task_type,
                "status": "deploying",
                "stage": "preparing",
                "progress": self._new_progress("preparing", 0, "准备中"),
                "error": None,
                "instance_id": instance_id,
                "project_id": project_id,
                "action": action,
                "meta": meta or {},
                "slots": int(enforce_limit),
                "project_ids": set(project_ids or ()),
                "created_at": now,
                "updated_at": now,
                "completed_at": None,
            }
            self._listeners[task_id] = []
            self._append_history(task_id, self._build_notify(self._tasks[task_id]))
        return task_id

    def _append_history(self, task_id: str, notify: dict):
        """追加进度快照到任务历史，便于 SSE 重连后回放。"""
        if task_id not in self._tasks:
            return
        history = self._tasks[task_id].setdefault("progress_history", [])
        history.append(notify)
        if len(history) > self._max_history_size:
            history[:] = history[-self._max_history_size :]

    def update_progress(
        self,
        task_id: str,
        stage: str,
        percentage: int,
        message: str,
        detail: str | None = None,
    ):
        """更新任务进度并通知所有监听器。"""
        progress = self._new_progress(stage, percentage, message, detail)
        with self._lock:
            if task_id not in self._tasks:
                return
            self._tasks[task_id]["progress"] = progress
            self._tasks[task_id]["stage"] = stage
            self._tasks[task_id]["updated_at"] = self._now()
            notify = self._build_notify(self._tasks[task_id])
            self._append_history(task_id, notify)
            self._notify_listeners(task_id, notify)

    def complete_task(
        self, task_id: str, message: str = "部署完成", warning: str | None = None
    ):
        """标记任务为已完成，可自定义完成提示与附加警告。

        warning 用于“任务成功但结果有遗留问题”的场景（如删除实例组时
        部分数据目录未能备份），前端会以警告样式展示，而不是当作完全成功。
        """
        with self._lock:
            if task_id not in self._tasks:
                return
            task = self._tasks[task_id]
            task["status"] = "completed"
            task["stage"] = "completed"
            task["warning"] = warning
            task["completed_at"] = self._now()
            task["updated_at"] = self._now()
            task["progress"] = self._new_progress("completed", 100, message)
            notify = self._build_notify(task, _warning=warning)
            self._append_history(task_id, notify)
            self._notify_listeners(task_id, notify)

    def fail_task(self, task_id: str, error: str):
        """标记任务为失败。"""
        with self._lock:
            if task_id not in self._tasks:
                return
            task = self._tasks[task_id]
            task["status"] = "failed"
            task["stage"] = "failed"
            task["error"] = error
            task["completed_at"] = self._now()
            task["updated_at"] = self._now()
            progress = task["progress"]
            progress["stage"] = "failed"
            progress["message"] = f"部署失败: {error}"
            notify = self._build_notify(task, _error=error)
            self._append_history(task_id, notify)
            self._notify_listeners(task_id, notify)

    def cancel_task(self, task_id: str, message: str = "任务已停止") -> bool:
        """停止进行中的任务并通知监听器，已结束任务保持不变。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task.get("status") != self._active_status:
                return False
            task["status"] = "cancelled"
            task["stage"] = "cancelled"
            task["error"] = None
            task["completed_at"] = self._now()
            task["updated_at"] = self._now()
            percentage = task["progress"].get("percentage", 0)
            task["progress"] = self._new_progress("cancelled", percentage, message)
            notify = self._build_notify(task)
            self._append_history(task_id, notify)
            self._notify_listeners(task_id, notify)
            return True

    def _on_timeout(self, task: dict):
        """部署任务超时：更新进度阶段并推送脱敏后的失败通知。"""
        task["stage"] = "failed"
        progress = task["progress"]
        progress["stage"] = "failed"
        progress["message"] = task["error"]
        notify = self._build_notify(task, _error=task["error"])
        self._append_history(task["task_id"], notify)
        self._notify_listeners(task["task_id"], notify)

    def list_active_task_ids(self) -> list[str]:
        """列出进行中的部署任务 ID，供前端刷新或重新登录后恢复进度。"""
        with self._lock:
            active: list[tuple[str, str]] = []
            for task_id, task in self._tasks.items():
                if task.get("status") != self._active_status:
                    continue
                # 顺带处理已超时任务，避免把实际已失效的任务返回给前端
                self._check_task_timeout(task)
                if task.get("status") != self._active_status:
                    continue
                active.append((task.get("created_at", ""), task_id))
            active.sort()
            return [task_id for _, task_id in active]

    def get_task_history(self, task_id: str) -> list[dict]:
        """获取任务进度历史快照，用于 SSE 连接时回放。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return []
            self._check_task_timeout(task)
            return [entry.copy() for entry in task.get("progress_history", [])]


# 全局单例，供其他模块直接导入使用
deploy_task_manager = DeployTaskManager()
