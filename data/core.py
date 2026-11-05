"""
core.py — служебная база программы (vsgutu_grades.db): где лежит, как открывается
(SQLCipher ключом устройства), перевод на шифрование и копии при выходе.

В ней живут только настройки этого ПК (data_store.local_*): адрес сервера, сессия,
журнал безопасности. Журнал колледжа программа держит в копии локального сервера
(data/local_db.py, desktop/local_mirror.py), не здесь. Qt-слой журнала, который жил в
этом модуле, перенесён в archive/fragments/data/core.py.txt 30.10.2026.
"""
#⚠️ Прямого `import sqlite3` здесь БОЛЬШЕ НЕТ и быть не должно: соединение к
#локальной базе открывает ТОЛЬКО `local_db.connect` (иначе файл откроется без
#ключа SQLCipher и ляжет открытым текстом). Держит
#`test_no_direct_sqlite_connect_to_the_sync_database`.
from data import local_db
import log

#Строка версии живёт в ОДНОМ месте — корневом `desktop_update.py` (там же, где логика
#сравнения версий). Здесь ре-экспорт, чтобы `core.APP_VERSION` продолжал работать у всех,
#кто им пользуется: заголовок окна, автообновление, раздел «Сервер».
#⚠️ Правится ТАМ. Держать её в нескольких местах уже пробовали — расходилась трижды
#(3.5.3, 3.5.6 и 3.7, где заголовок показывал 3.6.9, а сайт — 3.6.1).
from desktop_update import APP_VERSION  # noqa: F401  (ре-экспорт, см. выше)

import os as _os
import sys as _sys
import shutil as _shutil
import app_paths


#Об одном и том же сбое сообщаем ОДИН раз за запуск. Часть мест ниже зовётся на КАЖДОЕ
#соединение с базой, на каждое открытие журнала и на каждый пересчёт среднего — писать
#по строке на вызов значит превратить лог в шум, в котором не найти ни одной настоящей
#записи, и его перестанут читать. Тот же приём и та же причина, что в data/app_settings.py.
_reported: set[str] = set()


def _report_once(tag: str, message: str, *args, level: str = "warning") -> None:
    """Записать сбой в лог один раз за запуск (ключ повтора — tag)."""
    if tag in _reported:
        return
    _reported.add(tag)
    getattr(log.get("core"), level)(message, *args)


#Где лежит локальная база.
#ВАЖНО: SQLite ВСЕГДА на локальном диске машины — никогда на сетевой шаре
#(иначе блокировки и порча файла при работе нескольких ПК). Где именно лежит
#папка — решает app_paths: рядом с .exe (портативно) или в профиле (dev).


def _is_network_path(path: str) -> bool:
    """Эвристика: UNC-путь (\\\\server\\share) или сетевой диск Windows."""
    p = _os.path.abspath(path)
    if p.startswith("\\\\") or p.startswith("//"):
        return True
    if _sys.platform == "win32":
        try:
            import ctypes
            drive = _os.path.splitdrive(p)[0] + "\\"
            return ctypes.windll.kernel32.GetDriveTypeW(drive) == 4  # DRIVE_REMOTE
        except Exception as e:
            #Тип диска не определился — считаем путь локальным (как и раньше), иначе
            #программа не запустилась бы из-за неудавшейся проверки. Но молчать нельзя:
            #предупреждение о базе на сетевой шаре, ради которого функция и написана,
            #в этом случае не сработает НИКОГДА, и блокировки/порчу файла будут искать
            #где угодно, только не здесь.
            _report_once("drive_type", "[DBManager] тип диска для «%s» не определён (%s) — "
                         "проверка «база на сетевом пути» пропущена", p, e)
            return False
    return False


def _db_key() -> str:
    """Ключ шифрования базы ('' — на этой машине шифровать нечем).

    Тот же самый ключ устройства, которым уже шифруется копия локального сервера
    (`local_app_*.enc.db`). Второй ключ на одну машину означал бы, что одна из двух
    баз однажды не откроется — см. докстринг `data/device_key.py`."""
    from data import device_key
    return device_key.db_key()


DATA_DIR = app_paths.data_dir()
LOCAL_DB = _os.path.join(DATA_DIR, "vsgutu_grades.db")
BACKUP_DIR = _os.path.join(DATA_DIR, "backups")
MAX_BACKUPS = 48                                    #сколько копий держим (копия — на каждом выходе)

if _is_network_path(LOCAL_DB):
    log.get("core").warning("[DBManager] ВНИМАНИЕ: локальная база на сетевом пути — это вызывает "
          "блокировки и порчу. Используйте локальный диск.")


#Менеджер подключений
class DBManager:
    @classmethod
    def init(cls):
        """Вызывается при старте: открывает служебную базу и создаёт её таблицу.

        🔒 ЗДЕСЬ ЖЕ ПРОИСХОДИТ ПЕРЕВОД БАЗЫ НА ШИФРОВАНИЕ, и место выбрано не
        случайно: это единственная точка, которая заведомо отрабатывает ДО первого
        обращения к данным и ровно один раз за запуск. Перевод идемпотентен —
        зашифрованную базу `encrypt_in_place` не трогает вовсе."""
        key = _db_key()
        #Пропал файл ключа — программа завела новый, и прежняя база им не открывается:
        #запуск падал на первом CREATE TABLE («hmac check failed», 22.10.2026). Базу
        #откладываем в сторону (не удаляем), устройство может снова попросить одобрения.
        if local_db.set_aside_unreadable(LOCAL_DB, key):
            log.get("core").warning(
                "[DBManager] служебная база не открылась ключом устройства и отложена; "
                "вход и одобрение устройства понадобятся заново")
        if key and local_db.encrypt_in_place(LOCAL_DB, key):
            #Копии, снятые ДО перехода, — это полные снимки журнала открытым текстом.
            #Оставить их значило бы зашифровать дверь и не тронуть окно.
            local_db.purge_plaintext_backups(BACKUP_DIR)
        cls._init_sqlite_tables()
        #Разовая перекладка крупных значений в сжатую форму. На живых данных 92 %
        #файла занимал ОДИН ключ (кэш расписания), и сжимается он в 19.6 раза.
        local_db.repack_large_values(LOCAL_DB, key)
        if not key:
            #Молчать нельзя: человек вправе считать, что его данные защищены. Причина —
            #настоящая (`device_key.encryption_off_reason`): «нет драйвера» бывает только
            #при запуске из исходников, а в .exe ключ может не расшифроваться под DPAPI, и
            #здесь до 15.10.2026 и в этом случае писалось «драйвера нет».
            from data import device_key
            why = {"no-driver": "драйвера sqlcipher3 нет",
                   "key-unreadable": "ключ устройства не расшифровался (DPAPI)"}.get(
                device_key.encryption_off_reason(), "ключ шифрования не получен")
            log.get("core").warning(
                f"[DBManager] {why} — служебная база НЕ ЗАШИФРОВАНА в этом сеансе, "
                "сессия и настройки в файле читаются любым просмотрщиком")
        print("ℹ️  Локальный SQLite (синхронизация с сервером — через API)")

    @classmethod
    def get_conn(cls):
        """Всегда локальное соединение — ЗАШИФРОВАННОЕ, если на машине есть чем.

        ⚠️ Единственная точка, где эта база открывается. Раньше `sqlite3.connect`
        стоял в пяти местах, и добавить шифрование «в основном пути», забыв про
        резервное копирование или восстановление, было бы очень легко — а забытое
        место как раз и оставляло бы файл с ФИО открытым.
        WAL, busy_timeout и secure_delete ставит сам `local_db.connect`."""
        return local_db.connect(LOCAL_DB, _db_key(), timeout=10)

    @classmethod
    def backup(cls, reason: str = "") -> str:
        """Копирует файл базы в DATA_DIR/backups/ с меткой времени — на выходе из
        программы (desktop/webview2_app.py). Возвращает путь к копии ('' — копировать
        нечего). Копии сверх MAX_BACKUPS удаляются."""
        try:
            if not _os.path.exists(LOCAL_DB):
                return ""
            _os.makedirs(BACKUP_DIR, exist_ok=True)
            #Микросекунды (%f) в имени — чтобы две копии в одну секунду не затирали друг друга.
            import college_clock
            ts = college_clock.now().strftime("%Y%m%d_%H%M%S_%f")
            tag = ("_" + "".join(ch for ch in reason if ch.isalnum())[:16]) if reason else ""
            dst = _os.path.join(BACKUP_DIR, f"vsgutu_grades_{ts}{tag}.db")
            #На Windows datetime.now() имеет разрешение ~15 мс — два бэкапа подряд могут
            #получить ОДНУ микросекунду и одно имя, и второй затёр бы первый (потеря копии).
            #Гарантируем уникальность суффиксом, если файл с таким именем уже есть.
            if _os.path.exists(dst):
                base = _os.path.join(BACKUP_DIR, f"vsgutu_grades_{ts}{tag}")
                n = 1
                while _os.path.exists(f"{base}_{n}.db"):
                    n += 1
                dst = f"{base}_{n}.db"
            #WAL: гарантируем, что данные на диске, затем копируем
            try:
                c = local_db.connect(LOCAL_DB, _db_key())
                c.execute("PRAGMA wal_checkpoint(FULL)")
                c.close()
            except Exception as e:
                #Копию всё равно делаем (неполная лучше, чем никакой), но WAL не сброшен —
                #значит самые свежие правки могли остаться в -wal и в копию не попасть.
                #Без этой строки «после восстановления пропали последние оценки» нечем
                #объяснить: сам файл копии выглядит совершенно нормальным.
                log.get("core").warning("[DBManager] WAL не сброшен перед копией (%s) — копия "
                                        "может не содержать последних правок", e)
            _shutil.copy2(LOCAL_DB, dst)
            cls._prune_backups()
            return dst
        except Exception as e:
            log.get("core").warning(f"[DBManager] бэкап не удался: {e}")
            return ""

    @classmethod
    def _prune_backups(cls):
        failed = 0
        try:
            files = sorted(
                (f for f in _os.listdir(BACKUP_DIR) if f.endswith(".db")),
                reverse=True,
            )
            for old in files[MAX_BACKUPS:]:
                try:
                    _os.remove(_os.path.join(BACKUP_DIR, old))
                except Exception:
                    #Копий в папке до полусотни, и файл может быть занят антивирусом или
                    #проводником. Пишем ОДНУ строку с количеством после цикла, а не по
                    #строке на файл — иначе одна занятая папка даёт полсотни записей.
                    failed += 1
        except Exception as e:
            log.get("core").warning("[DBManager] уборка старых копий не выполнена: %s — папка "
                                    "бэкапов будет расти", e)
            return
        if failed:
            log.get("core").warning("[DBManager] не удалось удалить старых копий: %d — папка "
                                    "бэкапов будет расти", failed)

    @classmethod
    def _init_sqlite_tables(cls):
        """Схема служебной базы — одна таблица настроек ПК (data_store.local_*).

        Таблицы Qt-журнала (lessons, grades, groups, users…) новые установки не заводят
        с 30.10.2026: живой код их не читает, журнал программа берёт у локального
        сервера. На старых ПК они остаются как есть (решение Ярослава)."""
        conn = local_db.connect(LOCAL_DB, _db_key())
        try:
            conn.execute("CREATE TABLE IF NOT EXISTS kv_store "
                         "(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.commit()
        finally:
            conn.close()
