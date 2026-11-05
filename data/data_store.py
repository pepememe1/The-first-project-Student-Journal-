"""
data_store.py — локальные настройки этого ПК в служебной базе программы (kv_store).

Ключ → JSON, значение зашифровано ключом устройства (security.encrypt_value, DPAPI):
адрес сервера, сохранённая сессия, журнал безопасности и подобное. На сервер не уходит
и синк не будит — данные журнала программа берёт у своего локального сервера.
Qt-слой хранения (студенты, группы, пароль администратора, метки синка) перенесён в
archive/fragments/data/data_store.py.txt 30.10.2026.
"""
import json
import log

from data.core import DBManager
from data.security import encrypt_value, decrypt_value

#Сбой одного и того же рода сообщаем ОДИН раз за запуск (то же, что _report_once в
#data/core.py): чтение зовётся на каждое обращение к настройке, и построчный лог утопил бы
#настоящие записи.
_reported: set[str] = set()


def _report_once(tag: str, message: str, *args, level: str = "warning") -> None:
    """Записать сбой в лог один раз за запуск (ключ повтора — tag)."""
    if tag in _reported:
        return
    _reported.add(tag)
    getattr(log.get("data_store"), level)(message, *args)


def _ensure_kv(cur):
    cur.execute(
        "CREATE TABLE IF NOT EXISTS kv_store "
        "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )


def _kv_get(key: str, default):
    conn = DBManager.get_conn()
    cur = conn.cursor()
    _ensure_kv(cur)
    cur.execute("SELECT value FROM kv_store WHERE key=?", (key,))
    row = cur.fetchone()
    conn.close()
    if row:
        try:
            #decrypt_value прозрачно вернёт и открытый текст (на случай миграции).
            return json.loads(decrypt_value(row[0]))
        except Exception as e:
            #Значение в kv не расшифровалось/не разобралось — раньше молча возвращался
            #default, и «настройка сбросилась» было неотличимо от «её не задавали».
            #Значение по умолчанию оставляем (уронить чтение нельзя), но след обязателен.
            _report_once(f"kv:{key}", "[kv] значение «%s» не прочитано (%s) — взят default", key, e)
            return default
    return default


def _kv_set(key: str, value) -> bool:
    local_blob = encrypt_value(json.dumps(value, ensure_ascii=False))
    conn = DBManager.get_conn()
    cur = conn.cursor()
    _ensure_kv(cur)
    cur.execute("INSERT OR REPLACE INTO kv_store (key, value) VALUES (?, ?)", (key, local_blob))
    conn.commit()
    conn.close()
    return True


#Настройки лежат под префиксом "_local:": так их ключи не путаются с остатками Qt-слоя
#(students, groups, config), которые могли остаться в kv_store старых установок.
def local_get(key: str, default=None):
    """Читает локальную настройку этого ПК (default — если не задана)."""
    return _kv_get(f"_local:{key}", default)


def local_set(key: str, value) -> bool:
    """Сохраняет локальную настройку этого ПК."""
    return _kv_set(f"_local:{key}", value)
