"""
test_audit_store.py — журнал аудита в зашифрованном хранилище (152-ФЗ).

Проверяем: события пишутся в локальный kv (не плейнтекст-файл), кольцевой буфер
ограничивает размер, и разовая миграция переносит старый audit.log внутрь и удаляет файл.
Читаем журнал прямо из хранилища: экрана просмотра в продукте нет (data/audit.py).

Используем fresh_db (conftest) — временный профиль и инициализированная БД.
"""
import os

import pytest

import app_paths
from data import audit
from data.data_store import local_get


@pytest.fixture(autouse=True)
def _reset_migration_flag():
    """Перед каждым тестом сбрасываем флаг миграции — она разовая на процесс."""
    audit._migrated = False
    yield


def _events() -> list:
    return local_get(audit._AUDIT_KEY, []) or []


def test_log_roundtrip(fresh_db):
    audit.log_event("login_ok", "ivanov", "роль=student")
    audit.log_event("password_change", "admin", "")
    events = _events()
    assert any("login_ok" in e and "ivanov" in e for e in events)
    assert any("password_change" in e for e in events)
    #формат записи — табличный: ts \t event \t actor \t detail
    assert events[0].count("\t") == 3


def test_no_plaintext_file_created(fresh_db):
    """Новый журнал НЕ должен создавать открытый audit.log на диске (152-ФЗ)."""
    audit.log_event("login_fail", "hacker", "")
    assert not os.path.exists(app_paths.data_file("audit.log"))


def test_ring_buffer_cap(fresh_db, monkeypatch):
    """Журнал не растёт бесконечно — держим последние _AUDIT_CAP записей.

    Cap на время теста понижаем (иначе тысяча Fernet-записей — это медленно)."""
    monkeypatch.setattr(audit, "_AUDIT_CAP", 20)
    for i in range(70):
        audit.log_event("evt", "u", str(i))
    events = _events()
    assert len(events) == 20
    #последняя запись — самая свежая
    assert events[-1].endswith("69")


def test_migration_imports_and_removes_legacy(fresh_db):
    """Старый audit.log переносится внутрь и удаляется."""
    legacy_audit = app_paths.data_file("audit.log")
    with open(legacy_audit, "w", encoding="utf-8") as f:
        f.write("2025-01-01T10:00:00\tlogin_ok\tlegacy_user\tроль=admin\n")

    audit.log_event("evt", "u", "")          # первая запись запускает миграцию

    assert any("legacy_user" in e for e in _events())
    assert not os.path.exists(legacy_audit)
