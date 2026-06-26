from __future__ import annotations

import sqlite3
from pathlib import Path


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = MEMORY")
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    password TEXT NOT NULL,
                    group_name TEXT NOT NULL DEFAULT 'default',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    note TEXT NOT NULL DEFAULT '',
                    network_group TEXT NOT NULL DEFAULT 'default',
                    expected_ip TEXT NOT NULL DEFAULT '',
                    ip_note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'idle',
                    total_points INTEGER NOT NULL DEFAULT 0,
                    today_points INTEGER NOT NULL DEFAULT 0,
                    streak_days INTEGER NOT NULL DEFAULT 0,
                    last_run_ip TEXT,
                    last_run_at TEXT,
                    last_success_date TEXT,
                    failed_attempts_today INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS task_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    task_type TEXT NOT NULL DEFAULT 'daily_pc',
                    status TEXT NOT NULL,
                    queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    started_at TEXT,
                    finished_at TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    public_ip TEXT,
                    message TEXT NOT NULL DEFAULT '',
                    screenshot_path TEXT,
                    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS point_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER NOT NULL,
                    total_points INTEGER NOT NULL,
                    today_points INTEGER NOT NULL,
                    streak_days INTEGER NOT NULL,
                    captured_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    eligible_20 INTEGER NOT NULL DEFAULT 0,
                    eligible_30 INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id INTEGER,
                    task_run_id INTEGER,
                    level TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE SET NULL,
                    FOREIGN KEY (task_run_id) REFERENCES task_runs(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                """
            )
            _ensure_column(connection, "accounts", "network_group", "TEXT NOT NULL DEFAULT 'default'")
            _ensure_column(connection, "accounts", "expected_ip", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(connection, "accounts", "ip_note", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(connection, "accounts", "last_run_ip", "TEXT")
            _ensure_column(connection, "task_runs", "public_ip", "TEXT")
            connection.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_accounts_group ON accounts(group_name);
                CREATE INDEX IF NOT EXISTS idx_accounts_network_group ON accounts(network_group);
                CREATE INDEX IF NOT EXISTS idx_accounts_status ON accounts(status);
                CREATE INDEX IF NOT EXISTS idx_task_runs_status ON task_runs(status);
                CREATE INDEX IF NOT EXISTS idx_task_runs_public_ip ON task_runs(public_ip);
                CREATE INDEX IF NOT EXISTS idx_logs_account ON logs(account_id);
                """
            )
            defaults = {
                "concurrency": "2",
                "max_retries_per_day": "1",
                "search_delay_min": "10",
                "search_delay_max": "30",
                "coupon_20_points": "3600",
                "coupon_tims_points": "5400",
                "coupon_streak_days": "5",
                "automation_mode": "simulate",
                "headless": "true",
                "chrome_major_version": "",
                "network_guard_enabled": "true",
                "max_accounts_per_ip_daily": "10",
                "public_ip_check_url": "https://api.ipify.org?format=json",
                "proxy_pool_enabled": "false",
                "ydaili_api_url": "",
                "proxy_protocol": "http",
                "proxy_auth_username": "",
                "proxy_auth_password": "",
                "proxy_max_retries": "2",
                "proxy_log_raw_response": "true",
                "daily_points_target": "160",
                "account_run_timeout_minutes": "10",
            }
            for key, value in defaults.items():
                connection.execute(
                    "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                    (key, value),
                )


def _ensure_column(connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
    existing = {row["name"] for row in rows}
    if column not in existing:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
