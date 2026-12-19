"""临时 updater 容器入口：备份、重建、健康检查与失败回滚。"""

from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from app.services.system.self_update_store import SelfUpdateStore, utc_now


class SelfUpdateRunner:
    def __init__(self):
        self.job_id = self._required("SELF_UPDATE_JOB_ID")
        self.target_image = self._required("TARGET_IMAGE")
        self.old_image = self._required("OLD_IMAGE")
        self.project = self._required("COMPOSE_PROJECT")
        self.working_dir = self._required("COMPOSE_WORKING_DIR")
        self.config_files = json.loads(self._required("COMPOSE_FILES"))
        if not isinstance(self.config_files, list) or not self.config_files:
            raise ValueError("Compose 配置文件为空")
        self.store = SelfUpdateStore(os.environ.get("DATA_ROOT", "/data"))
        self.job = self.store.read(self.job_id)
        if self.job is None:
            raise ValueError("更新任务状态不存在")
        self.backup_path: Path | None = None
        self.recreated = False
        self.health_timeout = int(os.environ.get("SELF_UPDATE_HEALTH_TIMEOUT", "180"))
        self.poll_interval = float(os.environ.get("SELF_UPDATE_POLL_INTERVAL", "2"))
        self.log_path = self.store.root / f"{self.job_id}.log"

    @staticmethod
    def _required(name: str) -> str:
        value = os.environ.get(name, "").strip()
        if not value:
            raise ValueError(f"缺少更新参数 {name}")
        return value

    def log(self, message: str) -> None:
        line = f"{utc_now()} {message}"
        print(line, flush=True)
        with self.log_path.open("a", encoding="utf-8") as output:
            output.write(line + "\n")

    def _compose(self, image: str) -> tuple[list[str], dict[str, str]]:
        command = [
            "docker",
            "compose",
            "--project-name",
            self.project,
            "--project-directory",
            self.working_dir,
        ]
        for config_file in self.config_files:
            command.extend(["-f", str(config_file)])
        environment = os.environ.copy()
        environment["APP_IMAGE"] = image
        return command, environment

    def _run(self, command: list[str], *, environment=None, stdout=None) -> None:
        self.log("执行：" + " ".join(command))
        result = subprocess.run(
            command,
            env=environment,
            stdout=stdout or subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode != 0:
            if stdout is None:
                output = (result.stdout or b"").decode("utf-8", errors="replace")
                if output.strip():
                    self.log(output.strip())
            error = (result.stderr or b"").decode("utf-8", errors="replace")
            raise RuntimeError(error.strip() or f"命令退出码 {result.returncode}")

    def _service_container(self, service: str) -> str:
        result = subprocess.run(
            [
                "docker",
                "ps",
                "-aq",
                "--filter",
                f"label=com.docker.compose.project={self.project}",
                "--filter",
                f"label=com.docker.compose.service={service}",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
        containers = result.stdout.decode().splitlines()
        if not containers:
            raise RuntimeError(f"找不到 Compose 服务容器：{service}")
        return containers[0]

    def _backup_database(self) -> None:
        postgres = self._service_container("postgres")
        backup_dir = Path(os.environ.get("DATA_ROOT", "/data")) / "backups" / "onetap"
        backup_dir.mkdir(parents=True, exist_ok=True)
        self.backup_path = backup_dir / f"{self.job_id}.sql.gz"
        command = [
            "docker",
            "exec",
            postgres,
            "sh",
            "-c",
            'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"',
        ]
        self.log("备份 PostgreSQL 数据库")
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
            assert process.stdout is not None
            with gzip.open(self.backup_path, "wb") as output:
                for chunk in iter(lambda: process.stdout.read(1024 * 1024), b""):
                    output.write(chunk)
            returncode = process.wait()
            if returncode != 0:
                errors.seek(0)
                message = errors.read().decode("utf-8", errors="replace")
                self.backup_path.unlink(missing_ok=True)
                raise RuntimeError(f"数据库备份失败：{message.strip()}")
        if self.backup_path.stat().st_size <= 32:
            raise RuntimeError("数据库备份内容为空")
        backups = sorted(backup_dir.glob("*.sql.gz"), key=lambda path: path.stat().st_mtime)
        for path in backups[:-3]:
            path.unlink(missing_ok=True)

    def _wait_healthy(self, service: str = "app") -> None:
        container = self._service_container(service)
        deadline = time.monotonic() + self.health_timeout
        while time.monotonic() < deadline:
            result = subprocess.run(
                ["docker", "inspect", "--format", "{{json .State}}", container],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if result.returncode == 0:
                state = json.loads(result.stdout.decode())
                health = (state.get("Health") or {}).get("Status")
                if health == "healthy":
                    return
                if state.get("Status") in {"exited", "dead"}:
                    raise RuntimeError(f"应用容器已退出，状态：{state.get('Status')}")
            time.sleep(self.poll_interval)
        raise RuntimeError(f"应用健康检查超过 {self.health_timeout} 秒仍未通过")

    def _restore_database(self) -> None:
        if self.backup_path is None or not self.backup_path.is_file():
            raise RuntimeError("没有可恢复的数据库备份")
        postgres = self._service_container("postgres")
        credentials = 'PGPASSWORD="$POSTGRES_PASSWORD" '
        self._run(
            [
                "docker",
                "exec",
                postgres,
                "sh",
                "-c",
                credentials
                + 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
                + '-c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"',
            ]
        )
        self.log("恢复升级前的数据库备份")
        with gzip.open(self.backup_path, "rb") as source:
            result = subprocess.run(
                [
                    "docker",
                    "exec",
                    "-i",
                    postgres,
                    "sh",
                    "-c",
                    credentials
                    + 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
                ],
                stdin=source,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))

    def _rollback(self, original_error: Exception) -> None:
        self.store.transition(self.job, status="rolling_back", error=str(original_error))
        command, environment = self._compose(self.old_image)
        self._run(command + ["up", "-d", "--no-deps", "app"], environment=environment)
        try:
            self._wait_healthy()
        except Exception:
            self.log("旧版本健康检查失败，恢复升级前数据库后重试")
            self._run(command + ["stop", "app"], environment=environment)
            self._restore_database()
            self._run(command + ["up", "-d", "--no-deps", "app"], environment=environment)
            self._wait_healthy()
        self.store.transition(
            self.job,
            status="rolled_back",
            error=f"更新失败，已回滚：{original_error}",
        )

    def run(self) -> int:
        try:
            self.store.transition(self.job, status="backup")
            self._backup_database()
            self.store.transition(self.job, status="recreating")
            command, environment = self._compose(self.target_image)
            self.recreated = True
            self._run(command + ["up", "-d", "--no-deps", "app"], environment=environment)
            self.store.transition(self.job, status="health_check")
            self._wait_healthy()
            self.store.transition(self.job, status="succeeded", error=None)
            self.log(f"OneTap 已更新到 {self.job.get('target_version')}")
            return 0
        except Exception as exc:
            self.log(f"更新失败：{exc}")
            if self.recreated:
                try:
                    self._rollback(exc)
                    return 1
                except Exception as rollback_error:
                    self.log(f"回滚失败：{rollback_error}")
                    self.store.transition(
                        self.job,
                        status="failed",
                        error=f"更新失败：{exc}；回滚失败：{rollback_error}",
                    )
                    return 1
            self.store.transition(self.job, status="failed", error=str(exc))
            return 1


def main() -> int:
    return SelfUpdateRunner().run()


if __name__ == "__main__":
    sys.exit(main())
