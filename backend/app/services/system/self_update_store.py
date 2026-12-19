"""自更新任务的持久化状态，主程序与临时 updater 共用。"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

ACTIVE_STATUSES = {
    "queued",
    "pulling",
    "backup",
    "recreating",
    "health_check",
    "rolling_back",
}
TERMINAL_STATUSES = {"succeeded", "failed", "rolled_back"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SelfUpdateStore:
    def __init__(self, data_root: str | Path):
        self.root = Path(data_root) / "self-update"
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, job_id: str) -> Path:
        if len(job_id) != 32 or any(char not in "0123456789abcdef" for char in job_id):
            raise ValueError("更新任务 ID 无效")
        return self.root / f"{job_id}.json"

    def read(self, job_id: str) -> dict | None:
        path = self.path(job_id)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    def write(self, job: dict) -> dict:
        job = dict(job)
        job["updated_at"] = utc_now()
        path = self.path(str(job["id"]))
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, path)
        return job

    def transition(self, job: dict, status: str, **changes) -> dict:
        job.update(changes)
        job["status"] = status
        if status in TERMINAL_STATUSES:
            job["finished_at"] = utc_now()
        return self.write(job)

    def history(self, limit: int = 20) -> list[dict]:
        jobs = []
        for path in self.root.glob("*.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(job, dict) and job.get("id"):
                jobs.append(job)
        jobs.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
        return jobs[:limit]

    def latest(self) -> dict | None:
        jobs = self.history(limit=1)
        return jobs[0] if jobs else None
