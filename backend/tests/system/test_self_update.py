"""OneTap 自身更新任务、执行器与配置接口测试。"""

import asyncio
import json

import pytest

from app.config import settings
from app.services.system import self_update
from app.services.system.self_update import SelfUpdateService
from app.services.system.self_update_runner import SelfUpdateRunner
from app.services.system.self_update_store import SelfUpdateStore


async def _auth(client) -> dict:
    await client.post(
        "/api/auth/register", json={"username": "selfupdate", "password": "pass123456"}
    )
    login = await client.post(
        "/api/auth/login", json={"username": "selfupdate", "password": "pass123456"}
    )
    token = login.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _deployment_spec():
    return {
        "old_image": "onetap:v1.2.3",
        "project": "onetap",
        "working_dir": "/srv/onetap",
        "config_files": ["/srv/onetap/docker-compose.yml"],
        "data_root": "/data",
        "volumes": {"/srv/onetap": {"bind": "/srv/onetap", "mode": "rw"}},
    }


class _UpdaterContainer:
    id = "updater-container-id"


class _FakeContainers:
    def __init__(self):
        self.updater_call = None

    def run(self, image, **kwargs):
        if kwargs.get("entrypoint") == ["python"]:
            return None
        self.updater_call = (image, kwargs)
        return _UpdaterContainer()


class _FakeImages:
    def __init__(self):
        self.pulled = []

    def pull(self, image):
        self.pulled.append(image)


class _FakeClient:
    def __init__(self):
        self.containers = _FakeContainers()
        self.images = _FakeImages()


async def test_start_update_pulls_target_and_launches_updater(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "APP_VERSION", "v1.2.3")

    async def releases():
        return {
            "releases": [
                {
                    "version": "v1.3.0",
                    "image": "harbor.example.com/library/onetap:v1.3.0",
                }
            ],
            "update_check_error": None,
        }

    monkeypatch.setattr(self_update, "get_release_history", releases)
    service = SelfUpdateService()
    monkeypatch.setattr(service, "_deployment_spec", lambda target: _deployment_spec())
    client = _FakeClient()
    from app.services.docker import docker_manager

    monkeypatch.setattr(docker_manager, "_client_obj", client)

    job = await service.start_update("v1.3.0")
    await asyncio.gather(*service._prepare_tasks)

    assert client.images.pulled == ["harbor.example.com/library/onetap:v1.3.0"]
    image, options = client.containers.updater_call
    assert image == "harbor.example.com/library/onetap:v1.3.0"
    assert options["entrypoint"] == ["/usr/local/bin/onetap-self-update"]
    assert options["auto_remove"] is True
    assert options["environment"]["TARGET_IMAGE"] == job["target_image"]
    assert options["environment"]["OLD_IMAGE"] == "onetap:v1.2.3"
    assert json.loads(options["environment"]["COMPOSE_FILES"]) == [
        "/srv/onetap/docker-compose.yml"
    ]
    saved = service.get_job(job["id"])
    assert saved["status"] == "pulling"
    assert saved["updater_container_id"] == "updater-container-id"


def test_deployment_spec_reads_compose_labels_and_data_mount(monkeypatch):
    container = type("Container", (), {})()
    container.attrs = {
        "Config": {
            "Image": "onetap:v1.2.3",
            "Labels": {
                "com.docker.compose.service": "app",
                "com.docker.compose.project": "onetap",
                "com.docker.compose.project.working_dir": "/srv/onetap",
                "com.docker.compose.project.config_files": "docker-compose.yml,/srv/override.yml",
            },
        },
        "Mounts": [{"Destination": "/data", "Source": "/srv/onetap-data"}],
    }
    client = type("Client", (), {})()
    client.containers = type("Containers", (), {"get": lambda self, _: container})()
    from app.services.docker import docker_manager

    monkeypatch.setattr(docker_manager, "_client_obj", client)
    monkeypatch.setattr(settings, "DATA_ROOT", "/data")

    spec = SelfUpdateService._deployment_spec("onetap:v1.3.0")
    assert spec["config_files"] == [
        "/srv/onetap/docker-compose.yml",
        "/srv/override.yml",
    ]
    assert spec["volumes"]["/srv/onetap-data"]["bind"] == "/data"
    assert spec["volumes"]["/srv/override.yml"]["mode"] == "ro"


def _runner(tmp_path, monkeypatch) -> SelfUpdateRunner:
    job_id = "a" * 32
    store = SelfUpdateStore(tmp_path)
    store.write(
        {
            "id": job_id,
            "status": "pulling",
            "target_version": "v1.3.0",
            "created_at": "2026-12-19T00:00:00+00:00",
        }
    )
    monkeypatch.setenv("SELF_UPDATE_JOB_ID", job_id)
    monkeypatch.setenv("TARGET_IMAGE", "onetap:v1.3.0")
    monkeypatch.setenv("OLD_IMAGE", "onetap:v1.2.3")
    monkeypatch.setenv("COMPOSE_PROJECT", "onetap")
    monkeypatch.setenv("COMPOSE_WORKING_DIR", "/srv/onetap")
    monkeypatch.setenv("COMPOSE_FILES", '["/srv/onetap/docker-compose.yml"]')
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("SELF_UPDATE_POLL_INTERVAL", "0")
    return SelfUpdateRunner()


def test_runner_success(tmp_path, monkeypatch):
    runner = _runner(tmp_path, monkeypatch)
    commands = []
    monkeypatch.setattr(runner, "_backup_database", lambda: None)
    monkeypatch.setattr(runner, "_run", lambda command, **kwargs: commands.append(command))
    monkeypatch.setattr(runner, "_wait_healthy", lambda: None)

    assert runner.run() == 0
    assert commands[0][-4:] == ["up", "-d", "--no-deps", "app"]
    assert runner.store.latest()["status"] == "succeeded"


def test_runner_health_failure_rolls_back(tmp_path, monkeypatch):
    runner = _runner(tmp_path, monkeypatch)
    commands = []
    monkeypatch.setattr(runner, "_backup_database", lambda: None)
    monkeypatch.setattr(runner, "_run", lambda command, **kwargs: commands.append(command))
    monkeypatch.setattr(
        runner,
        "_wait_healthy",
        lambda: (_ for _ in ()).throw(RuntimeError("健康检查失败")),
    )
    monkeypatch.setattr(runner, "_rollback", lambda error: runner.store.transition(runner.job, "rolled_back", error=str(error)))

    assert runner.run() == 1
    assert runner.store.latest()["status"] == "rolled_back"


def test_runner_rollback_restores_database_when_old_health_fails(
    tmp_path, monkeypatch
):
    runner = _runner(tmp_path, monkeypatch)
    commands = []
    restored = []
    monkeypatch.setattr(runner, "_backup_database", lambda: None)
    monkeypatch.setattr(runner, "_run", lambda command, **kwargs: commands.append(command))
    checks = iter([RuntimeError("new failed"), RuntimeError("old failed"), None])

    def wait_healthy():
        result = next(checks)
        if result is not None:
            raise result

    monkeypatch.setattr(runner, "_wait_healthy", wait_healthy)
    monkeypatch.setattr(runner, "_restore_database", lambda: restored.append(True))

    assert runner.run() == 1
    assert restored == [True]
    assert any(command[-2:] == ["stop", "app"] for command in commands)
    assert runner.store.latest()["status"] == "rolled_back"


def test_runner_backup_failure_does_not_recreate(tmp_path, monkeypatch):
    runner = _runner(tmp_path, monkeypatch)

    def backup_fails():
        raise RuntimeError("备份失败")

    monkeypatch.setattr(runner, "_backup_database", backup_fails)
    assert runner.run() == 1
    assert runner.recreated is False
    assert runner.store.latest()["status"] == "failed"


async def test_onetap_auto_update_config(client):
    headers = await _auth(client)
    initial = await client.get("/api/settings/version/auto-update", headers=headers)
    assert initial.json()["data"]["enabled"] is False

    enabled = await client.put(
        "/api/settings/version/auto-update", json={"enabled": True}, headers=headers
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["data"] == {
        "enabled": True,
        "window_start": 2,
        "window_end": 6,
    }

    current = await client.get("/api/settings/version/auto-update", headers=headers)
    assert current.json()["data"]["enabled"] is True
