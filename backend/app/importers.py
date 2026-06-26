from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from openpyxl import load_workbook


@dataclass
class ImportedAccount:
    email: str
    password: str
    group_name: str = "default"
    enabled: bool = True
    note: str = ""
    network_group: str = "default"
    expected_ip: str = ""
    ip_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ImportRowError:
    row: int
    message: str


@dataclass
class ImportPreview:
    accounts: list[ImportedAccount]
    duplicate_count: int
    errors: list[ImportRowError]

    @property
    def valid_count(self) -> int:
        return len(self.accounts)

    @property
    def error_count(self) -> int:
        return len(self.errors)

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid_count": self.valid_count,
            "duplicate_count": self.duplicate_count,
            "error_count": self.error_count,
            "accounts": [account.to_dict() for account in self.accounts],
            "errors": [asdict(error) for error in self.errors],
        }


def parse_accounts_file(path: Path | str) -> ImportPreview:
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix == ".csv":
        rows = _read_csv(source)
    elif suffix in {".xlsx", ".xlsm"}:
        rows = _read_xlsx(source)
    elif suffix == ".json":
        rows = _read_json(source)
    elif suffix == ".txt":
        rows = _read_txt(source)
    else:
        raise ValueError(f"Unsupported import file type: {source.suffix}")
    return _normalize_rows(rows)


def _read_csv(path: Path) -> list[tuple[int, dict[str, Any]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return [(index, dict(row)) for index, row in enumerate(reader, start=2)]


def _read_xlsx(path: Path) -> list[tuple[int, dict[str, Any]]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return []
    headers = [str(value).strip() if value is not None else "" for value in rows[0]]
    records: list[tuple[int, dict[str, Any]]] = []
    for row_index, values in enumerate(rows[1:], start=2):
        record = {
            headers[column_index]: value
            for column_index, value in enumerate(values)
            if column_index < len(headers) and headers[column_index]
        }
        records.append((row_index, record))
    return records


def _read_json(path: Path) -> list[tuple[int, dict[str, Any]]]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    rows: list[tuple[int, dict[str, Any]]] = []
    if isinstance(payload, list):
        for index, item in enumerate(payload, start=1):
            rows.append((index, item if isinstance(item, dict) else {}))
        return rows
    if isinstance(payload, dict):
        row_index = 1
        for group_name, accounts in payload.items():
            if not isinstance(accounts, list):
                continue
            for account in accounts:
                row_index += 1
                record = dict(account) if isinstance(account, dict) else {}
                record.setdefault("group", group_name)
                rows.append((row_index, record))
    return rows


def _read_txt(path: Path) -> list[tuple[int, dict[str, Any]]]:
    rows: list[tuple[int, dict[str, Any]]] = []
    for row_index, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        parts = [part.strip() for part in value.split("----")]
        if len(parts) >= 2:
            rows.append((row_index, {"email": parts[0], "password": parts[1]}))
            continue
        rows.append((row_index, {"email": value, "password": ""}))
    return rows


def _normalize_rows(rows: list[tuple[int, dict[str, Any]]]) -> ImportPreview:
    accounts: list[ImportedAccount] = []
    errors: list[ImportRowError] = []
    seen: set[str] = set()
    duplicate_count = 0
    for row_index, raw in rows:
        email = _string_value(raw, "email").lower()
        password = _string_value(raw, "password")
        if not email:
            errors.append(ImportRowError(row=row_index, message="email is required"))
            continue
        if "@" not in email:
            errors.append(ImportRowError(row=row_index, message="email is invalid"))
            continue
        if not password:
            errors.append(ImportRowError(row=row_index, message="password is required"))
            continue
        if email in seen:
            duplicate_count += 1
            continue
        seen.add(email)
        group_name = _string_value(raw, "group_name") or _string_value(raw, "group")
        accounts.append(
            ImportedAccount(
                email=email,
                password=password,
                group_name=group_name or "default",
                enabled=_bool_value(raw.get("enabled"), default=True),
                note=_string_value(raw, "note"),
                network_group=_string_value(raw, "network_group") or "default",
                expected_ip=_string_value(raw, "expected_ip"),
                ip_note=_string_value(raw, "ip_note"),
            )
        )
    return ImportPreview(
        accounts=accounts,
        duplicate_count=duplicate_count,
        errors=errors,
    )


def _string_value(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    if value is None:
        return ""
    return str(value).strip()


def _bool_value(value: Any, default: bool) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on", "启用"}
