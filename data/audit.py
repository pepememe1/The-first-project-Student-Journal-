"""
audit.py — локальный журнал событий безопасности этого ПК (152-ФЗ, приказ ФСТЭК №21).

Пишут его действия раздела «Сервер» (desktop/server_admin.py) и судьба неотправленных
правок при смене владельца (desktop/local_api.py). Хранится в зашифрованной служебной
базе (data_store.local_*, ключ под DPAPI), на сервер не уходит; прежний открытый файл
audit.log разово переносится внутрь. Экрана просмотра с удаления Qt нет: журнал копится
кольцом последних записей, прочитать его можно только из базы.
Защита от перебора паролей программы перенесена в архив 30.10.2026: вход из программы
идёт через сервер, и считает попытки он (server/app/throttle.py).

Модуль намеренно «не падающий»: любая ошибка ввода-вывода тут не должна ронять вход
в программу, поэтому всё обёрнуто в try/except и логируется молча. data_store
импортируем ЛЕНИВО внутри функций — чтобы импорт audit на раннем старте не тянул БД
и не падал, если хранилище ещё не готово.
"""

import os
import log

import app_paths

#Ключ в локальном (зашифрованном, несинхронизируемом) хранилище.
_AUDIT_KEY = "audit_log"          # список строк «ts\tevent\tactor\tdetail»

#Кольцевой буфер журнала: держим последние N записей, чтобы зашифрованная запись не росла
#бесконечно. Полное хранение — на сервере.
_AUDIT_CAP = 1000

#Прежний открытый файл журнала — переносим внутрь программы и удаляем при первом запуске.
_LEGACY_AUDIT = app_paths.data_file("audit.log")

_migrated = False


def _ds():
    """Ленивая ссылка на data_store (см. пояснение в шапке)."""
    from data import data_store
    return data_store


def _migrate_once():
    """Разовый перенос старого файла журнала в зашифрованное хранилище.

    Файл удаляем ТОЛЬКО после успешной записи внутрь — если хранилище ещё не готово
    (нет ключа/БД), данные не теряем, попробуем в следующий запуск.
    """
    global _migrated
    if _migrated:
        return
    _migrated = True       # в этой сессии повторно не дёргаем (файл переживёт до успеха)
    try:
        ds = _ds()
        if os.path.exists(_LEGACY_AUDIT):
            with open(_LEGACY_AUDIT, encoding="utf-8") as f:
                lines = [ln.rstrip("\n") for ln in f if ln.strip()]
            ok = True
            if lines:
                cur = ds.local_get(_AUDIT_KEY, []) or []
                ok = ds.local_set(_AUDIT_KEY, (cur + lines)[-_AUDIT_CAP:])
            if ok:
                os.remove(_LEGACY_AUDIT)
    except Exception as e:
        #миграция не критична: упадём молча, файл останется до следующего запуска
        log.get("audit").warning(f"[audit] перенос старого журнала отложен: {e}")


#Журнал аудита
def log_event(event: str, actor: str = "", detail: str = ""):
    """
    Записывает строку в журнал: время | событие | кто | подробность.
    actor/detail НЕ должны содержать паролей или расшифрованных ПДн — пишем
    только логины/роли и обезличенные пометки.
    """
    try:
        _migrate_once()
        #Время — на часах колледжа (`college_clock`), формат прежний, без смещения.
        import college_clock
        ts = college_clock.now().strftime("%Y-%m-%dT%H:%M:%S")
        #экранируем переводы строк, чтобы одна запись = одна строка
        actor = (actor or "").replace("\n", " ").strip()
        detail = (detail or "").replace("\n", " ").strip()
        line = f"{ts}\t{event}\t{actor}\t{detail}"
        ds = _ds()
        cur = ds.local_get(_AUDIT_KEY, []) or []
        cur.append(line)
        ds.local_set(_AUDIT_KEY, cur[-_AUDIT_CAP:])
    except Exception as e:
        #аудит не должен ломать работу приложения
        log.get("audit").warning(f"[audit] не удалось записать событие: {e}")


