from __future__ import annotations

import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .db import Database
from .importers import ImportedAccount, parse_accounts_file
from .repository import Repository
from .task_manager import TaskManager, _sanitize_proxy_provider_error


DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DEFAULT_DB = DEFAULT_DATA_DIR / "rewards_desktop.sqlite3"


class AccountPayload(BaseModel):
    email: str
    password: str
    group_name: str = Field(default="default")
    enabled: bool = True
    note: str = ""
    network_group: str = "default"
    expected_ip: str = ""
    ip_note: str = ""


class AccountPatch(BaseModel):
    email: str | None = None
    password: str | None = None
    group_name: str | None = None
    enabled: bool | None = None
    note: str | None = None
    status: str | None = None
    network_group: str | None = None
    expected_ip: str | None = None
    ip_note: str | None = None


class TaskStartPayload(BaseModel):
    account_ids: list[int] | None = None
    limit: int | None = None


INT_SETTING_RULES: dict[str, tuple[int, int | None, int | None]] = {
    "concurrency": (2, 1, 5),
    "max_retries_per_day": (1, 0, None),
    "search_delay_min": (10, 1, None),
    "search_delay_max": (30, 1, None),
    "coupon_20_points": (3600, 1, None),
    "coupon_tims_points": (5400, 1, None),
    "coupon_streak_days": (5, 1, None),
    "max_accounts_per_ip_daily": (10, 1, None),
    "proxy_max_retries": (2, 0, 10),
    "daily_points_target": (160, 1, 500),
    "account_run_timeout_minutes": (10, 1, 60),
}


def _bounded_int(value: Any, default: int, minimum: int | None, maximum: int | None) -> int:
    try:
        if value is None or str(value).strip() == "":
            parsed = default
        else:
            parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    if minimum is not None:
        parsed = max(parsed, minimum)
    if maximum is not None:
        parsed = min(parsed, maximum)
    return parsed


def create_app(database_path: Path | str | None = None) -> FastAPI:
    database = Database(Path(database_path) if database_path else DEFAULT_DB)
    database.initialize()
    repository = Repository(database)
    repository.clear_runtime_state()
    task_manager = TaskManager(repository)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            task_manager.stop()
            repository.clear_runtime_state()

    app = FastAPI(title="Bing Rewards Desktop Backend", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.repository = repository
    app.state.task_manager = task_manager

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/dashboard")
    def dashboard() -> dict[str, Any]:
        return repository.dashboard()

    @app.get("/api/accounts")
    def list_accounts(
        page: int = 1,
        page_size: int = 100,
        query: str | None = None,
        group_name: str | None = None,
        status: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        result = repository.list_accounts(
            page=page,
            page_size=page_size,
            query=query,
            group_name=group_name,
            status=status,
            enabled=enabled,
        )
        return {"total": result.total, "items": result.items}

    @app.post("/api/accounts")
    def create_account(payload: AccountPayload) -> dict[str, Any]:
        account_id = repository.create_account(
            ImportedAccount(
                email=payload.email,
                password=payload.password,
                group_name=payload.group_name,
                enabled=payload.enabled,
                note=payload.note,
                network_group=payload.network_group,
                expected_ip=payload.expected_ip,
                ip_note=payload.ip_note,
            )
        )
        return repository.get_account(account_id)

    @app.get("/api/accounts/{account_id}")
    def get_account(account_id: int) -> dict[str, Any]:
        try:
            return repository.get_account(account_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.patch("/api/accounts/{account_id}")
    def update_account(account_id: int, payload: AccountPatch) -> dict[str, Any]:
        updates = payload.model_dump(exclude_unset=True)
        try:
            return repository.update_account(account_id, updates)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: int) -> dict[str, bool]:
        repository.delete_account(account_id)
        return {"deleted": True}

    @app.post("/api/import")
    async def import_file(file: UploadFile = File(...), commit: bool = True) -> dict[str, Any]:
        suffix = Path(file.filename or "").suffix
        import_dir = DEFAULT_DATA_DIR / "imports"
        import_dir.mkdir(parents=True, exist_ok=True)
        temp_path = import_dir / f"{uuid4().hex}{suffix}"
        with temp_path.open("wb") as handle:
            shutil.copyfileobj(file.file, handle)
        preview = parse_accounts_file(temp_path)
        response: dict[str, Any] = {"preview": preview.to_dict()}
        if commit:
            result = repository.import_accounts(preview.accounts)
            response["result"] = {
                "created": result.created,
                "updated": result.updated,
                "account_ids": result.account_ids,
            }
        return response

    @app.post("/api/tasks/start")
    def start_tasks(payload: TaskStartPayload) -> dict[str, Any]:
        return task_manager.start(account_ids=payload.account_ids, limit=payload.limit)

    @app.post("/api/tasks/pause")
    def pause_tasks() -> dict[str, Any]:
        return task_manager.pause()

    @app.post("/api/tasks/stop")
    def stop_tasks() -> dict[str, Any]:
        return task_manager.stop()

    @app.post("/api/runtime/cleanup")
    def cleanup_runtime() -> dict[str, Any]:
        stop_result = task_manager.stop()
        cleanup_result = repository.clear_runtime_state()
        return {"stop": stop_result, "cleanup": cleanup_result}

    @app.post("/api/proxy/test")
    def test_proxy() -> dict[str, Any]:
        try:
            return task_manager.test_proxy()
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=_sanitize_proxy_provider_error(str(exc)),
            ) from exc

    @app.post("/api/tasks/{task_id}/retry")
    def retry_task(task_id: int) -> dict[str, Any]:
        try:
            return task_manager.retry(task_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/tasks")
    def list_tasks(status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        return repository.list_tasks(status=status, limit=limit)

    @app.get("/api/logs")
    def list_logs(account_id: int | None = None, limit: int = 300) -> list[dict[str, Any]]:
        return repository.list_logs(account_id=account_id, limit=limit)

    @app.get("/api/points/history")
    def point_history(
        account_id: int | None = None,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        return repository.point_history(account_id=account_id, limit=limit)

    @app.get("/api/points/coupon-ready")
    def coupon_ready() -> list[dict[str, Any]]:
        return repository.list_coupon_ready_accounts()

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return repository.get_settings()

    @app.patch("/api/settings")
    def update_settings(updates: dict[str, Any]) -> dict[str, Any]:
        for key, (default, minimum, maximum) in INT_SETTING_RULES.items():
            if key in updates:
                updates[key] = _bounded_int(updates[key], default, minimum, maximum)
        if "search_delay_min" in updates and "search_delay_max" in updates:
            updates["search_delay_max"] = max(
                int(updates["search_delay_max"]),
                int(updates["search_delay_min"]),
            )
        if "proxy_protocol" in updates:
            protocol = str(updates["proxy_protocol"]).lower()
            updates["proxy_protocol"] = protocol if protocol in {"http", "https", "socks5"} else "http"
        return repository.update_settings(updates)

    @app.get("/api/network/current-ip")
    def current_ip() -> dict[str, str]:
        try:
            ip = task_manager.network_guard.ip_resolver()
            return {"ip": ip}
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail=f"无法检测当前公网 IP: {exc}",
            ) from exc

    return app
