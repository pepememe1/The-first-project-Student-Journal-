"""
security.py — шифрование данных программы на диске.

Что здесь живёт:
  • encrypt_value / decrypt_value — симметричное шифрование значений служебной базы
    через Fernet (AES-128-CBC + HMAC).
  • get_data_key — 32-байтный ключ шифрования. На диске он НЕ лежит открытым:
    защищён Windows DPAPI (CryptProtectData) и привязан к учётной записи Windows.
  • os_protect / os_unprotect — обёртки DPAPI для защиты секретов «на диске»
    (например, ключа шифрования данных).
Хеша паролей здесь нет: он один на продукт — server/app/security.py (копия программы
перенесена в archive/fragments/data/security.py.txt 30.10.2026).

⚠️ 152-ФЗ / приказ ФСТЭК России №21:
  Для боевой эксплуатации пакет `cryptography` ОБЯЗАТЕЛЕН. Раньше при его
  отсутствии модуль молча откатывался на самописный XOR-«шифр» — это давало
  ложное ощущение защиты, а по факту ПДн лежали почти открыто. Теперь так нельзя:
  если `cryptography` не установлен, операции шифрования намеренно падают с
  понятной ошибкой (см. _require_crypto). Приложение проверяет это на старте
  и предупреждает администратора (main.py).
"""

import os
import log
import sys
import base64
import secrets

try:
    from cryptography.fernet import Fernet, InvalidToken
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False


def _require_crypto():
    """Падаем громко, если нет cryptography. Никаких слабых фолбэков для ПДн."""
    if not CRYPTO_AVAILABLE:
        raise RuntimeError(
            "Пакет 'cryptography' не установлен — шифрование персональных данных "
            "недоступно. Установите его: pip install cryptography"
        )


#Защита секретов на диске через Windows DPAPI
#DPAPI шифрует данные ключом, производным от учётной записи Windows. Файл,
#скопированный на другой ПК или другому пользователю, расшифровать нельзя —
#именно это свойство и нужно для ключа шифрования данных.
def _dpapi(data: bytes, unprotect: bool) -> bytes:
    """Вызов CryptProtectData/CryptUnprotectData через ctypes (только Windows)."""
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    in_blob = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = DATA_BLOB()
    func = (ctypes.windll.crypt32.CryptUnprotectData if unprotect
            else ctypes.windll.crypt32.CryptProtectData)
    #сигнатура: (pDataIn, szDescr, pEntropy, reserved, pPrompt, flags, pDataOut)
    ok = func(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob))
    if not ok:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def os_protect(data: bytes) -> bytes:
    """Защищает байты для хранения на диске. На Windows — DPAPI, иначе — как есть."""
    if sys.platform == "win32":
        return _dpapi(data, unprotect=False)
    #На не-Windows DPAPI нет. Целевая ОС проекта — Windows; на прочих платформах
    #полагаемся на права доступа к файлу (см. _data_key_path). Это компромисс,
    #задокументированный осознанно, а не молчаливое ослабление.
    return data


def os_unprotect(blob: bytes) -> bytes:
    """Снимает защиту os_protect. Возвращает b'' при неудаче."""
    if sys.platform == "win32":
        try:
            return _dpapi(blob, unprotect=True)
        except Exception:
            return b""
    return blob


#Симметричное шифрование значений (Fernet)
def _encrypt_bytes(plaintext: bytes, key32: bytes) -> bytes:
    _require_crypto()
    return Fernet(base64.urlsafe_b64encode(key32)).encrypt(plaintext)


def _decrypt_bytes(ciphertext: bytes, key32: bytes) -> bytes:
    _require_crypto()
    try:
        return Fernet(base64.urlsafe_b64encode(key32)).decrypt(ciphertext)
    except InvalidToken:
        #Чужой ключ, повреждение или данные старого формата (XOR) — не наши.
        return b""


#Ключ шифрования данных «на диске»
#Ключ хранится рядом с базой (см. app_paths) и защищён DPAPI — у каждого ПК
#он свой. ПДн в локальном SQLite шифруются этим ключом; обмен с общей базой
#колледжа идёт через API-сервер по TLS (см. data_store, sync_client).
_ENC_PREFIX = "enc:"
_DATA_KEY_CACHE = None


def _data_key_path() -> str:
    #Ключ держим там же, где базу (см. app_paths): рядом с .exe (портативно) или
    #в профиле (dev). Раньше ключ уезжал в %APPDATA% (Roaming), а база — в
    #%LOCALAPPDATA% (Local): данные растекались по двум каталогам. Теперь — вместе.
    import app_paths
    return app_paths.data_file("data.key")


def _legacy_data_key_path() -> str:
    """Старое расположение ключа: %APPDATA% (Roaming)/GradeBookAI/data.key.
    Нужно для бесшовной миграции — ключ переехал в общую папку данных (app_paths).
    Без переноса существующая база, зашифрованная старым ключом, стала бы нечитаемой."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    else:
        base = os.path.expanduser("~")
    return os.path.join(base, "GradeBookAI", "data.key")


def get_data_key() -> bytes:
    """32-байтный ключ шифрования. Читается из защищённого файла или создаётся."""
    global _DATA_KEY_CACHE
    if _DATA_KEY_CACHE is not None:
        return _DATA_KEY_CACHE

    _log = log.get("security")
    path = _data_key_path()
    #🔥 Существовал ли файл ключа. Отличать «ключа не было» (первый запуск, штатно) от
    #«ключ был, но прочитать не вышло» ОБЯЗАТЕЛЬНО: во втором случае ниже создаётся НОВЫЙ
    #ключ, и все ранее зашифрованные ПДн превращаются в нечитаемый мусор НАВСЕГДА.
    #Раньше обе ветки молчали одинаково (`except Exception: pass`), и человек видел лишь
    #«программа открылась, а данных нет» — без единой строки в логе, по которой это можно
    #было бы понять. Ключ мы всё равно создаём (отказаться запускаться из-за битого файла
    #у того, кто ещё ничего не шифровал, — хуже), но след теперь остаётся.
    had_key_file = False
    if os.path.exists(path):
        had_key_file = True
        try:
            with open(path, "rb") as f:
                raw = f.read().strip()
            #Основной путь — ключ под DPAPI.
            key = os_unprotect(raw)
            if len(key) == 32:
                _DATA_KEY_CACHE = key
                return key
            #Миграция: старый ключ лежал base64 открытым текстом. Читаем его и
            #тут же перешифровываем под DPAPI, чтобы открытого ключа не осталось.
            try:
                legacy = base64.urlsafe_b64decode(raw)
            except Exception as e:                  # noqa: BLE001
                _log.warning("[Security] ключ %s не разбирается как base64 (%s) — "
                             "проверю запасное расположение", path, e)
                legacy = b""
            if len(legacy) == 32:
                _save_data_key(legacy, path)
                _DATA_KEY_CACHE = legacy
                return legacy
        except Exception as e:                      # noqa: BLE001
            _log.error("[Security] файл ключа %s не прочитался: %s", path, e)

    #Миграция со старого расположения (ключ переехал из Roaming в общую папку).
    #Переносим один раз; старый файл не трогаем — на случай отката.
    old = _legacy_data_key_path()
    if old != path and os.path.exists(old):
        had_key_file = True
        try:
            with open(old, "rb") as f:
                raw = f.read().strip()
            key = os_unprotect(raw)
            if len(key) != 32:
                try:
                    key = base64.urlsafe_b64decode(raw)
                except Exception as e:              # noqa: BLE001
                    _log.warning("[Security] прежний ключ %s не разбирается: %s", old, e)
                    key = b""
            if len(key) == 32:
                _save_data_key(key, path)
                _DATA_KEY_CACHE = key
                return key
        except Exception as e:                      # noqa: BLE001
            _log.error("[Security] прежний файл ключа %s не прочитался: %s", old, e)

    if had_key_file:
        #Самое дорогое сообщение в этом файле. Ключ БЫЛ, но не подошёл — значит либо файл
        #повреждён, либо DPAPI отказал (типично: профиль перенесли на другую машину или
        #под другого пользователя Windows — DPAPI привязан к учётной записи). Данные,
        #зашифрованные прежним ключом, этим запуском уже не расшифруются.
        _log.error("[Security] файл ключа найден, но НЕ ПОДОШЁЛ — создаю новый. "
                   "Ранее зашифрованные данные этим ключом больше не прочитаются. "
                   "Обычная причина: копию программы перенесли на другую машину или под "
                   "другого пользователя Windows (защита DPAPI привязана к учётной записи). "
                   "Если данные важны — восстановите их из резервной копии вместе со "
                   "старым файлом ключа: %s", path)
    else:
        _log.info("[Security] файла ключа нет — первый запуск, создаю новый: %s", path)

    key = secrets.token_bytes(32)
    _save_data_key(key, path)
    _DATA_KEY_CACHE = key
    return key


def _save_data_key(key: bytes, path: str):
    try:
        with open(path, "wb") as f:
            f.write(os_protect(key))
        #Сужаем права доступа к файлу ключа (особенно важно вне Windows/DPAPI).
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
    except Exception as e:
        log.get("security").warning(f"[Security] не удалось сохранить ключ: {e}")


#━━ СЖАТАЯ ФОРМА ЗНАЧЕНИЯ ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
#Замер 28.08.2026 (просьба Ярослава «желательно чтобы файл был максимально мелким»):
#из 2 785 280 байт локальной базы 2 565 284 занимал ОДИН ключ `_local:schedule_cache`,
#то есть 92 % файла. Разобрали по слоям:
#   • сам JSON расписания                        1 442 897 байт
#   • токен Fernet (внутри уже base64)           1 923 960   (+33 %)
#   • наш ВТОРОЙ base64 поверх токена            2 565 284   (+33 % ещё раз)
#Итого структура раздувала данные в 1.78 раза, а JSON при этом сжимается в 19.6 раза.
#
#Отсюда сжатая форма `encz:`, и в ней два отличия от `enc:`:
#   1. текст сжимается ДО шифрования (после — бессмысленно: шифротекст не сжимается
#      по построению, иначе он был бы предсказуем; замер это подтвердил — 1.3x);
#   2. токен Fernet кладётся КАК ЕСТЬ. Он и так ascii-безопасен, и второй base64
#      поверх него был чистой потерей трети объёма.
#Итог на живых данных: файл базы 2.78 МБ → ~300 КБ.
#
#⚠️ ПОРОГ, А НЕ «ВСЕГДА», И ПРИЧИНА НЕ В ПРОИЗВОДИТЕЛЬНОСТИ. Старая сборка про
#`encz:` не знает: `is_encrypted` вернёт False, и значение придёт к ней строкой
#«encz:gAAAA…» как будто это открытый текст. Для КЭША это неприятно и только (он
#скачается заново), а для токена, сохранённого входа или журнала аудита — потеря.
#Поэтому сжимаем лишь заведомо крупные блобы, где выигрыш реальный, а содержимое
#восстановимо. Всё мелкое (токены, сессия, device_id, config) остаётся в прежней
#форме байт в байт, и откат на предыдущую версию программы их читает как раньше.
_ENCZ_PREFIX = "encz:"
_COMPRESS_MIN = 64 * 1024


def is_encrypted(value) -> bool:
    """Значение зашифровано — в любой из двух форм.

    ⚠️ Проверять надо ОБЕ. Забыв здесь `encz:`, мы получили бы худший из возможных
    исходов: `decrypt_value` вернул бы шифротекст как «обычный текст старых данных»,
    и он молча уехал бы дальше по программе вместо расписания."""
    if not isinstance(value, str):
        return False
    return value.startswith(_ENC_PREFIX) or value.startswith(_ENCZ_PREFIX)


def encrypt_value(plaintext: str) -> str:
    """Шифрует строку: 'enc:<base64>' либо (для крупных) сжатую 'encz:<токен>'."""
    if plaintext is None:
        plaintext = ""
    raw = plaintext.encode("utf-8")
    key = get_data_key()
    if len(raw) >= _COMPRESS_MIN:
        try:
            import zlib
            packed = _ENCZ_PREFIX + _encrypt_bytes(zlib.compress(raw, 9), key).decode("ascii")
            plain = _ENC_PREFIX + base64.urlsafe_b64encode(
                _encrypt_bytes(raw, key)).decode("ascii")
            #Сравниваем РЕЗУЛЬТАТЫ, а не верим, что сжатие всегда выигрывает: уже
            #сжатое содержимое (архив, картинка) от zlib только растёт.
            return packed if len(packed) < len(plain) else plain
        except Exception as e:                      # noqa: BLE001
            #Сжатие — оптимизация. Не вышло — пишем как раньше, но не молча: иначе
            #«почему база снова разбухла» будет нечем объяснить.
            log.get("security").warning(f"[Security] значение не сжалось ({e}) — пишем как есть")
    ct = _encrypt_bytes(raw, key)
    return _ENC_PREFIX + base64.urlsafe_b64encode(ct).decode("ascii")


def decrypt_value(value: str) -> str:
    """Расшифровывает обе формы. Обычный текст (старые данные) возвращает как есть."""
    if not is_encrypted(value):
        return value
    try:
        if value.startswith(_ENCZ_PREFIX):
            import zlib
            pt = _decrypt_bytes(value[len(_ENCZ_PREFIX):].encode("ascii"), get_data_key())
            return zlib.decompress(pt).decode("utf-8")
        ct = base64.urlsafe_b64decode(value[len(_ENC_PREFIX):].encode("ascii"))
        pt = _decrypt_bytes(ct, get_data_key())
        return pt.decode("utf-8")
    except Exception as e:
        log.get("security").warning(f"[Security] ошибка расшифровки: {e}")
        return ""


