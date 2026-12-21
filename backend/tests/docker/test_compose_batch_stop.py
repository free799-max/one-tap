"""批量启停使用内存数据库，所有 Compose 操作均由测试替身执行。"""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from app.api.docker import compose
from app.core.security import get_current_user
from app.database import get_db
from app.main import app
from app.models.docker import DockerComposeProject
from app.services.orchestration.deploy_task_service import deploy_task_manager as manager


@pytest.fixture
async def submit(client, monkeypatch):
    session = asynccontextmanager(app.dependency_overrides[get_db])
    monkeypatch.setattr(compose, "async_session", session)
    monkeypatch.setattr(compose.compose_manager, "project_availability", lambda p: (True, None))
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role="admin")
    async with session() as db:
        db.add_all(DockerComposeProject(id=i, project_name=f"stack-{i}") for i in range(1, 30))

    async def post(ids, action="down"):
        endpoint = "batch-start" if action == "up" else "batch-stop"
        response = await client.post(f"/api/docker/compose/{endpoint}", json={"project_ids": ids})
        assert response.status_code == 202, response.text
        return response.json()["data"]["task_id"]

    return post


async def wait_done(task_id):
    job = manager.get_job(task_id)
    if job:
        await asyncio.wait_for(job, timeout=5)
    return manager.get_task(task_id)


async def test_batch_start_runs_up_and_reports_partial_success(submit, monkeypatch):
    started = []

    async def start(db, project, action):
        started.append((project.id, action))

    monkeypatch.setattr(compose.compose_manager, "action_async", start)
    task_id = await submit([1, 2, 99], action="up")
    task = await wait_done(task_id)
    assert sorted(started) == [(1, "up"), (2, "up")]
    assert task["status"] == "completed"
    assert task["action"] == "up"
    assert task["meta"]["project_count"] == 3
    assert task["progress"]["message"] == "已启动 2/3 个项目"
    history = manager.get_task_history(task_id)
    assert any(event.get("stage") == "starting_services" for event in history)
    assert "#99 不存在" in task["warning"]
    assert manager.available_slots() == 5


async def test_large_batch_respects_global_slots_and_runs_once(submit, monkeypatch):
    existing = [manager.create_task("app_deploy") for _ in range(2)]
    started = []
    active = peak = 0
    full = asyncio.Event()
    release = asyncio.Event()

    async def stop(db, project, action):
        nonlocal active, peak
        started.append((project.id, action))
        active += 1
        peak = max(peak, active)
        if active == 3:
            full.set()
        await release.wait()
        await asyncio.sleep(0)
        active -= 1

    monkeypatch.setattr(compose.compose_manager, "action_async", stop)
    task_id = await submit([*range(1, 30), 1])
    await asyncio.wait_for(full.wait(), timeout=3)
    assert manager.available_slots() == 0
    assert manager.has_active_task(project_id=29)
    assert set(manager.list_active_task_ids()) == {*existing, task_id}
    with pytest.raises(RuntimeError, match="并发"):
        manager.create_task("app_deploy")
    release.set()
    task = await wait_done(task_id)
    assert peak == 3
    assert sorted(started) == [(i, "down") for i in range(1, 30)]
    assert task["status"] == "completed"
    assert task["progress"]["message"] == "已停止 29/29 个项目"
    assert not manager.has_active_task(project_id=29)
    assert manager.available_slots() == 3


async def test_full_queue_waits_then_continues_after_project_failure(submit, monkeypatch):
    existing = [manager.create_task("compose_action", project_id=i) for i in range(1, 6)]
    stopped = []

    async def stop(db, project, action):
        stopped.append(project.id)
        if project.id == 6:
            raise RuntimeError("模拟失败")

    monkeypatch.setattr(compose.compose_manager, "action_async", stop)
    task_id = await submit([1, 6, 7, 99])
    await asyncio.sleep(0)
    assert not stopped
    assert manager.get_task(task_id)["progress"]["message"] == "等待空闲部署名额"
    manager.complete_task(existing[-1])
    task = await wait_done(task_id)
    assert stopped == [6, 7]
    assert task["progress"]["message"] == "已停止 1/4 个项目"
    assert "stack-6 停止失败" in task["warning"]
    assert "stack-1 已有进行中的任务" in task["warning"]
    assert "#99 不存在" in task["warning"]
    assert manager.available_slots() == 1


async def test_cancel_batch_releases_slots_and_skips_queue(client, submit, monkeypatch):
    started = asyncio.Event()
    calls = []

    async def stop(db, project, action):
        calls.append(project.id)
        started.set()
        await asyncio.sleep(30)

    monkeypatch.setattr(compose.compose_manager, "action_async", stop)
    task_id = await submit(list(range(1, 30)))
    await asyncio.wait_for(started.wait(), timeout=3)
    response = await client.post(f"/api/deploy-tasks/{task_id}/cancel")
    assert response.json()["data"]["status"] == "cancelled"
    assert 1 <= len(calls) <= 5
    assert manager.available_slots() == 5
    assert not manager.has_active_task(project_id=29)


async def test_batch_failure_is_reported_once_with_details(submit, monkeypatch):
    async def stop(db, project, action):
        raise RuntimeError("模拟停止失败")

    monkeypatch.setattr(compose.compose_manager, "action_async", stop)
    task_id = await submit([1, 2, 99])
    task = await wait_done(task_id)
    assert task["status"] == "failed"
    assert task["error"] == "已停止 0/3 个项目，请查看任务日志"
    history = manager.get_task_history(task_id)
    details = "\n".join(event.get("detail") or "" for event in history)
    assert all(name in details for name in ("stack-1", "stack-2", "#99"))
    assert manager.available_slots() == 5
