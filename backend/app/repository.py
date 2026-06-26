from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from .db import Database
from .importers import ImportedAccount
from .scheduler import AccountPriority, rank_accounts_for_run


@dataclass
class ImportResult:
    created: int
    updated: int
    account_ids: list[int]


@dataclass
class PagedResult:
    total: int
    items: list[dict[str, Any]]


class Repository:
    def __init__(self, database: Database):
        self.database = database

    def import_accounts(self, accounts: list[ImportedAccount]) -> ImportResult:
        created = 0
        updated = 0
        ids: list[int] = []
        with self.database.connect() as connection:
            for account in accounts:
                existing = connection.execute(
                    "SELECT id FROM accounts WHERE email = ?",
                    (account.email.lower(),),
                ).fetchone()
                if existing:
                    account_id = int(existing["id"])
                    connection.execute(
                        """
                        UPDATE accounts
                        SET password = ?, group_name = ?, enabled = ?, note = ?,
                            network_group = ?, expected_ip = ?, ip_note = ?,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (
                            account.password,
                            account.group_name or "default",
                            int(account.enabled),
                            account.note,
                            account.network_group or "default",
                            account.expected_ip,
                            account.ip_note,
                            account_id,
                        ),
                    )
                    updated += 1
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO accounts(
                            email, password, group_name, enabled, note,
                            network_group, expected_ip, ip_note
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            account.email.lower(),
                            account.password,
                            account.group_name or "default",
                            int(account.enabled),
                            account.note,
                            account.network_group or "default",
                            account.expected_ip,
                            account.ip_note,
                        ),
                    )
                    account_id = int(cursor.lastrowid)
                    created += 1
                ids.append(account_id)
        return ImportResult(created=created, updated=updated, account_ids=ids)

    def create_account(self, account: ImportedAccount) -> int:
        result = self.import_accounts([account])
        return result.account_ids[0]

    def list_accounts(
        self,
        page: int = 1,
        page_size: int = 100,
        query: str | None = None,
        group_name: str | None = None,
        status: str | None = None,
        enabled: bool | None = None,
    ) -> PagedResult:
        where: list[str] = []
        params: list[Any] = []
        if query:
            where.append("(email LIKE ? OR note LIKE ?)")
            params.extend([f"%{query}%", f"%{query}%"])
        if group_name:
            where.append("group_name = ?")
            params.append(group_name)
        if status:
            where.append("status = ?")
            params.append(status)
        if enabled is not None:
            where.append("enabled = ?")
            params.append(int(enabled))
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        safe_page = max(page, 1)
        safe_page_size = min(max(page_size, 1), 500)
        offset = (safe_page - 1) * safe_page_size
        with self.database.connect() as connection:
            total = int(
                connection.execute(
                    f"SELECT COUNT(*) AS total FROM accounts {where_sql}",
                    params,
                ).fetchone()["total"]
            )
            rows = connection.execute(
                f"""
                SELECT *
                FROM accounts
                {where_sql}
                ORDER BY group_name ASC, email ASC
                LIMIT ? OFFSET ?
                """,
                [*params, safe_page_size, offset],
            ).fetchall()
        return PagedResult(total=total, items=[_account_row(row) for row in rows])

    def get_account(self, account_id: int) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM accounts WHERE id = ?",
                (account_id,),
            ).fetchone()
        if not row:
            raise KeyError(f"Account {account_id} not found")
        return _account_row(row)

    def update_account(self, account_id: int, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "email",
            "password",
            "group_name",
            "enabled",
            "note",
            "status",
            "network_group",
            "expected_ip",
            "ip_note",
        }
        fields = [field for field in updates.keys() if field in allowed]
        if not fields:
            return self.get_account(account_id)
        assignments = ", ".join(f"{field} = ?" for field in fields)
        values = [
            int(updates[field]) if field == "enabled" else updates[field]
            for field in fields
        ]
        with self.database.connect() as connection:
            connection.execute(
                f"""
                UPDATE accounts
                SET {assignments}, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                [*values, account_id],
            )
        return self.get_account(account_id)

    def delete_account(self, account_id: int) -> None:
        with self.database.connect() as connection:
            connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    def get_settings(self) -> dict[str, Any]:
        with self.database.connect() as connection:
            rows = connection.execute("SELECT key, value FROM settings").fetchall()
        raw = {row["key"]: row["value"] for row in rows}
        return {
            "concurrency": _int_setting(raw, "concurrency", 2),
            "max_retries_per_day": _int_setting(raw, "max_retries_per_day", 1),
            "search_delay_min": _int_setting(raw, "search_delay_min", 10),
            "search_delay_max": _int_setting(raw, "search_delay_max", 30),
            "coupon_20_points": _int_setting(raw, "coupon_20_points", 3600),
            "coupon_tims_points": _int_setting(raw, "coupon_tims_points", 5400),
            "coupon_streak_days": _int_setting(raw, "coupon_streak_days", 5),
            "automation_mode": raw.get("automation_mode", "simulate"),
            "headless": raw.get("headless", "true").lower() == "true",
            "chrome_major_version": raw.get("chrome_major_version", ""),
            "network_guard_enabled": raw.get("network_guard_enabled", "true").lower() == "true",
            "max_accounts_per_ip_daily": _int_setting(raw, "max_accounts_per_ip_daily", 10),
            "public_ip_check_url": raw.get(
                "public_ip_check_url",
                "https://api.ipify.org?format=json",
            ),
            "proxy_pool_enabled": raw.get("proxy_pool_enabled", "false").lower() == "true",
            "ydaili_api_url": raw.get("ydaili_api_url", ""),
            "proxy_protocol": _protocol_setting(raw.get("proxy_protocol", "http")),
            "proxy_auth_username": raw.get("proxy_auth_username", ""),
            "proxy_auth_password": raw.get("proxy_auth_password", ""),
            "proxy_max_retries": max(_int_setting(raw, "proxy_max_retries", 2), 0),
            "proxy_log_raw_response": raw.get("proxy_log_raw_response", "true").lower() == "true",
            "daily_points_target": max(_int_setting(raw, "daily_points_target", 160), 1),
            "account_run_timeout_minutes": max(
                _int_setting(raw, "account_run_timeout_minutes", 10),
                0,
            ),
        }

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = set(self.get_settings().keys())
        with self.database.connect() as connection:
            for key, value in updates.items():
                if key not in allowed:
                    continue
                stored = "true" if value is True else "false" if value is False else str(value)
                connection.execute(
                    """
                    INSERT INTO settings(key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, stored),
                )
        return self.get_settings()

    def create_task_run(
        self,
        account_id: int,
        status: str = "queued",
        public_ip: str | None = None,
        message: str = "",
    ) -> int:
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO task_runs(account_id, status, public_ip, message)
                VALUES (?, ?, ?, ?)
                """,
                (account_id, status, public_ip, message),
            )
        return int(cursor.lastrowid)

    def add_log(
        self,
        account_id: int | None,
        task_run_id: int | None,
        level: str,
        message: str,
    ) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO logs(account_id, task_run_id, level, message)
                VALUES (?, ?, ?, ?)
                """,
                (
                    account_id,
                    task_run_id,
                    str(level or "INFO").upper(),
                    str(message or ""),
                ),
            )

    def recover_interrupted_tasks(self) -> None:
        message = "应用重启，上一轮运行任务已中断，请重新运行。"
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT id, account_id
                FROM task_runs
                WHERE status IN ('queued', 'running')
                """
            ).fetchall()
            for row in rows:
                task_id = int(row["id"])
                account_id = int(row["account_id"])
                connection.execute(
                    """
                    UPDATE task_runs
                    SET status = 'failed',
                        finished_at = COALESCE(finished_at, CURRENT_TIMESTAMP),
                        message = ?
                    WHERE id = ?
                    """,
                    (message, task_id),
                )
                connection.execute(
                    """
                    INSERT INTO logs(account_id, task_run_id, level, message)
                    VALUES (?, ?, 'WARN', ?)
                    """,
                    (account_id, task_id, message),
                )
            connection.execute(
                """
                UPDATE accounts
                SET status = 'idle',
                    updated_at = CURRENT_TIMESTAMP
                WHERE status = 'running'
                """
            )

    def clear_runtime_state(self) -> dict[str, int]:
        with self.database.connect() as connection:
            log_count = int(connection.execute("SELECT COUNT(*) AS value FROM logs").fetchone()["value"])
            snapshot_count = int(
                connection.execute("SELECT COUNT(*) AS value FROM point_snapshots").fetchone()["value"]
            )
            task_count = int(
                connection.execute("SELECT COUNT(*) AS value FROM task_runs").fetchone()["value"]
            )
            connection.execute("DELETE FROM logs")
            connection.execute("DELETE FROM point_snapshots")
            connection.execute("DELETE FROM task_runs")
            connection.execute(
                """
                UPDATE accounts
                SET status = 'idle',
                    failed_attempts_today = 0,
                    last_error = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE status IN (
                    'queued', 'running', 'failed', 'needs_attention',
                    'needs_network_switch', 'stopped', 'completed'
                )
                """
            )
        return {
            "logs": log_count,
            "point_snapshots": snapshot_count,
            "task_runs": task_count,
        }

    def stop_active_tasks(self, message: str = "任务已停止") -> dict[str, int]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT id, account_id
                FROM task_runs
                WHERE status IN ('queued', 'running')
                """
            ).fetchall()
            task_ids = [int(row["id"]) for row in rows]
            account_ids = sorted({int(row["account_id"]) for row in rows})
            if task_ids:
                placeholders = ", ".join("?" for _ in task_ids)
                connection.execute(
                    f"""
                    UPDATE task_runs
                    SET status = 'stopped',
                        finished_at = COALESCE(finished_at, CURRENT_TIMESTAMP),
                        message = ?
                    WHERE id IN ({placeholders})
                    """,
                    [message, *task_ids],
                )
            if account_ids:
                placeholders = ", ".join("?" for _ in account_ids)
                connection.execute(
                    f"""
                    UPDATE accounts
                    SET status = 'idle',
                        last_error = NULL,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id IN ({placeholders})
                    """,
                    account_ids,
                )
        return {"stopped": len(task_ids), "accounts": len(account_ids)}

    def mark_task_running(self, task_id: int) -> bool:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT account_id, status FROM task_runs WHERE id = ?",
                (task_id,),
            ).fetchone()
            if not row or row["status"] != "queued":
                return False
            cursor = connection.execute(
                """
                UPDATE task_runs
                SET status = 'running', started_at = CURRENT_TIMESTAMP,
                    attempts = attempts + 1
                WHERE id = ? AND status = 'queued'
                """,
                (task_id,),
            )
            if cursor.rowcount == 0:
                return False
            connection.execute(
                """
                UPDATE accounts
                SET status = 'running', last_run_at = CURRENT_TIMESTAMP,
                    last_run_ip = (
                        SELECT public_ip FROM task_runs WHERE id = ?
                    )
                WHERE id = ?
                """,
                (task_id, int(row["account_id"])),
            )
        return True

    def record_task_success(
        self,
        task_id: int,
        account_id: int,
        total_points: int,
        today_points: int,
        streak_days: int,
        message: str,
        public_ip: str | None = None,
    ) -> None:
        settings = self.get_settings()
        today = date.today().isoformat()
        eligible_20 = int(
            streak_days >= settings["coupon_streak_days"]
            and total_points >= settings["coupon_20_points"]
        )
        eligible_30 = int(
            streak_days >= settings["coupon_streak_days"]
            and total_points >= settings["coupon_tims_points"]
        )
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE task_runs
                SET status = 'succeeded', finished_at = CURRENT_TIMESTAMP, message = ?
                WHERE id = ?
                """,
                (message, task_id),
            )
            connection.execute(
                """
                UPDATE accounts
                SET status = 'completed', total_points = ?, today_points = ?,
                    streak_days = ?, last_success_date = ?,
                    failed_attempts_today = 0, last_error = NULL,
                    last_run_ip = COALESCE(?, last_run_ip),
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (total_points, today_points, streak_days, today, public_ip, account_id),
            )
            connection.execute(
                """
                INSERT INTO point_snapshots(
                    account_id, total_points, today_points, streak_days,
                    eligible_20, eligible_30
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    account_id,
                    total_points,
                    today_points,
                    streak_days,
                    eligible_20,
                    eligible_30,
                ),
            )
            connection.execute(
                """
                INSERT INTO logs(account_id, task_run_id, level, message)
                VALUES (?, ?, 'INFO', ?)
                """,
                (account_id, task_id, message),
            )

    def record_network_block(
        self,
        task_id: int,
        account_id: int,
        message: str,
        public_ip: str | None,
    ) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE task_runs
                SET status = 'needs_network_switch',
                    finished_at = CURRENT_TIMESTAMP,
                    public_ip = ?,
                    message = ?
                WHERE id = ?
                """,
                (public_ip, message, task_id),
            )
            connection.execute(
                """
                UPDATE accounts
                SET status = 'needs_network_switch',
                    last_error = ?,
                    last_run_ip = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (message, public_ip, account_id),
            )
            connection.execute(
                """
                INSERT INTO logs(account_id, task_run_id, level, message)
                VALUES (?, ?, 'WARN', ?)
                """,
                (account_id, task_id, message),
            )

    def record_task_failure(
        self,
        task_id: int,
        account_id: int,
        status: str,
        message: str,
        screenshot_path: str | None = None,
    ) -> None:
        if status not in {"failed", "needs_attention", "needs_network_switch"}:
            status = "failed"
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE task_runs
                SET status = ?, finished_at = CURRENT_TIMESTAMP, message = ?,
                    screenshot_path = ?
                WHERE id = ?
                """,
                (status, message, screenshot_path, task_id),
            )
            connection.execute(
                """
                UPDATE accounts
                SET status = ?, failed_attempts_today = failed_attempts_today + 1,
                    last_error = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (status, message, account_id),
            )
            connection.execute(
                """
                INSERT INTO logs(account_id, task_run_id, level, message)
                VALUES (?, ?, 'ERROR', ?)
                """,
                (account_id, task_id, message),
            )

    def list_tasks(self, status: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if status:
            where = "WHERE task_runs.status = ?"
            params.append(status)
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT task_runs.*, accounts.email, accounts.group_name
                FROM task_runs
                JOIN accounts ON accounts.id = task_runs.account_id
                {where}
                ORDER BY task_runs.id DESC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
        return [_task_row(row) for row in rows]

    def count_tasks_for_ip_today(self, public_ip: str) -> int:
        today = date.today().isoformat()
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(DISTINCT account_id) AS value
                FROM task_runs
                WHERE public_ip = ?
                  AND status IN ('queued', 'running', 'succeeded')
                  AND (DATE(queued_at) = ? OR DATE(queued_at) = DATE('now'))
                """,
                (public_ip, today),
            ).fetchone()
        return int(row["value"])

    def get_task(self, task_id: int) -> dict[str, Any]:
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT task_runs.*, accounts.email, accounts.group_name
                FROM task_runs
                JOIN accounts ON accounts.id = task_runs.account_id
                WHERE task_runs.id = ?
                """,
                (task_id,),
            ).fetchone()
        if not row:
            raise KeyError(f"Task {task_id} not found")
        return _task_row(row)

    def next_queued_task(self) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT task_runs.*, accounts.email, accounts.group_name
                FROM task_runs
                JOIN accounts ON accounts.id = task_runs.account_id
                WHERE task_runs.status = 'queued'
                ORDER BY task_runs.id ASC
                LIMIT 1
                """
            ).fetchone()
        return _task_row(row) if row else None

    def list_logs(
        self,
        account_id: int | None = None,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if account_id is not None:
            where = "WHERE logs.account_id = ?"
            params.append(account_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT logs.*, accounts.email
                FROM logs
                LEFT JOIN accounts ON accounts.id = logs.account_id
                {where}
                ORDER BY logs.id DESC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
        return [dict(row) for row in rows]

    def point_history(self, account_id: int | None = None, limit: int = 300) -> list[dict[str, Any]]:
        params: list[Any] = []
        where = ""
        if account_id is not None:
            where = "WHERE point_snapshots.account_id = ?"
            params.append(account_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT point_snapshots.*, accounts.email
                FROM point_snapshots
                JOIN accounts ON accounts.id = point_snapshots.account_id
                {where}
                ORDER BY point_snapshots.id DESC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()
        return [dict(row) for row in rows]

    def dashboard(self) -> dict[str, Any]:
        with self.database.connect() as connection:
            account_count = connection.execute(
                "SELECT COUNT(*) AS value FROM accounts"
            ).fetchone()["value"]
            completed = connection.execute(
                "SELECT COUNT(*) AS value FROM accounts WHERE status = 'completed'"
            ).fetchone()["value"]
            failed = connection.execute(
                "SELECT COUNT(*) AS value FROM accounts WHERE status IN ('failed', 'needs_attention')"
            ).fetchone()["value"]
            running = connection.execute(
                "SELECT COUNT(*) AS value FROM task_runs WHERE status = 'running'"
            ).fetchone()["value"]
            total_points = connection.execute(
                "SELECT COALESCE(SUM(total_points), 0) AS value FROM accounts"
            ).fetchone()["value"]
        return {
            "accounts": int(account_count),
            "completed": int(completed),
            "failed": int(failed),
            "running": int(running),
            "total_points": int(total_points),
            "coupon_ready": len(self.list_coupon_ready_accounts()),
        }

    def list_coupon_ready_accounts(self) -> list[dict[str, Any]]:
        settings = self.get_settings()
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM accounts
                WHERE enabled = 1
                  AND streak_days >= ?
                  AND total_points >= ?
                ORDER BY total_points DESC, email ASC
                """,
                (settings["coupon_streak_days"], settings["coupon_20_points"]),
            ).fetchall()
        ready: list[dict[str, Any]] = []
        for row in rows:
            account = _account_row(row)
            account["coupon_20_ready"] = account["total_points"] >= settings["coupon_20_points"]
            account["coupon_tims_ready"] = (
                account["total_points"] >= settings["coupon_tims_points"]
            )
            ready.append(account)
        return ready

    def ranked_enabled_accounts(self, limit: int | None = None) -> list[dict[str, Any]]:
        settings = self.get_settings()
        today = date.today().isoformat()
        accounts = self.list_accounts(page=1, page_size=5000, enabled=True).items
        priority_accounts = [
            AccountPriority(
                account_id=int(account["id"]),
                email=account["email"],
                enabled=bool(account["enabled"]),
                total_points=int(account["total_points"]),
                streak_days=int(account["streak_days"]),
                last_success_date=account.get("last_success_date"),
                failed_attempts_today=int(account["failed_attempts_today"]),
            )
            for account in accounts
            if account["status"] not in {"running", "needs_attention"}
            and account.get("last_success_date") != today
        ]
        ranked = rank_accounts_for_run(
            priority_accounts,
            today=today,
            required_streak_days=settings["coupon_streak_days"],
            coupon_points=[settings["coupon_20_points"], settings["coupon_tims_points"]],
        )
        ids = [account.account_id for account in ranked[:limit]] if limit else [
            account.account_id for account in ranked
        ]
        return [self.get_account(account_id) for account_id in ids]


def _account_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    data["enabled"] = bool(data["enabled"])
    return data


def _task_row(row: Any) -> dict[str, Any]:
    return dict(row)


def _int_setting(raw: dict[str, str], key: str, default: int) -> int:
    try:
        return int(raw.get(key, default))
    except (TypeError, ValueError):
        return default


def _protocol_setting(value: str) -> str:
    lowered = str(value or "").lower()
    if lowered in {"https", "socks5"}:
        return lowered
    return "http"
