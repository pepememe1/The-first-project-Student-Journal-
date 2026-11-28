"""
desktop_update.py — АВТООБНОВЛЕНИЕ ДЕСКТОПА: общий модуль для клиента и сервера.

Лежит в КОРНЕ репозитория рядом с `grading.py`/`vector_nlu.py`/`study_hours.py` и по той
же причине: правила «какая версия новее», «как называется патч» и «чем проверяется
целостность» обязаны совпадать у того, кто патч СОБИРАЕТ (сервер/деплой-скрипт) и у того,
кто его ПРИМЕНЯЕТ (программа на компьютере преподавателя). Разъедутся — человек скачает
файл, который не подойдёт, и узнает об этом в момент запуска.

Модуль ЧИСТЫЙ (только stdlib): его тянет и десктоп, и FastAPI-сервер. Здесь НЕТ сети и
НЕТ файловых операций над установленной программой — только разбор версий, имена, хеши и
формат манифеста. Скачивание и замена .exe — в `data/updater.py` (клиент), сборка
патчей — в `tools/make_desktop_patch.py`.

── Формат манифеста (`downloads/updates/manifest.json` на сервере) ──────────────────
    {
      "version": "3.5.6",                       # последняя выпущенная версия
      "full": {"file": "GradeBookAI-3.5.6.exe", "sha256": "…", "size": 50395136},
      "patches": [
        {"from": "3.5.5", "to": "3.5.6", "file": "3.5.5-3.5.6.patch",
         "sha256": "…", "size": 2417152, "target_sha256": "…"}
      ]
    }
`target_sha256` — хеш .exe, который ДОЛЖЕН получиться после наложения патча. Без него
битый или подменённый патч выяснился бы только при запуске нерабочей программы.

── ПОДПИСЬ ВЫПУСКА (`sig`), 10.09.2026 ──────────────────────────────────────────────
    "full": {"file": "…", "sha256": "…", "size": …, "sig": "<128 hex>"}
🔒 ЗАЧЕМ, если хеш уже есть. Хеш и файл едут ОДНИМ каналом с одного сервера: он
защищает от битой закачки, но не от подмены. Кто подменил .exe, тот перепишет и хеш в
манифесте — и клиент честно проверит подделку саму на себя. README проекта это признавал
прямо, и пункт висел незакрытым.
Подпись ломает эту симметрию: закрытый ключ у нас, открытый вшит в программу. Подменивший
файл не сможет подписать его нашим ключом, а подменить открытый ключ — значит подменить
уже установленный .exe, то есть иметь доступ, при котором обновления не нужны вовсе.
⚠️ Подписывается ПАРА «версия + хеш итогового .exe», а не файл патча: клиент перед
подменой проверяет именно итоговый файл (у патча это `target_sha256`), и подпись обязана
относиться к тому же, что и последняя проверка. Подписав отдельно патч, мы бы заверили
промежуточный артефакт и оставили незаверенным результат.
⚠️ Версия входит в подписываемое НАМЕРЕННО: без неё подпись старого выпуска годится для
нового манифеста, и откат на прежнюю (уязвимую) версию проходит с настоящей подписью.
"""
import hashlib
import re

# Единственный источник строки версии продукта: модуль корневой и на stdlib, его импортируют
# и программа, и сервер (data/core.py только ре-экспортирует). Держать синхронной с веткой
# релиза: по ней автообновление решает, ставить ли сборку.
APP_VERSION = "Release 4.1.7"

#Выпуски по порядку, последний — APP_VERSION (держит server/tests/test_client_app.py). По этому
#списку сервер считает, на сколько выпусков отстало приложение, и с MAX_RELEASES_BEHIND
#просит обновиться обязательно (server/app/client_app.py). Новый выпуск — новая строка.
#В счёт идут только выпуски не новее выложенной сборки: выпуск без .exe никого не блокирует.
RELEASES = ("3.9.9", "4.0", "4.1", "4.1.1", "4.1.2", "4.1.3", "4.1.4", "4.1.5", "4.1.6",
            "4.1.7")
MAX_RELEASES_BEHIND = 5

# Имя каталога с обновлениями внутри `downloads/` (его сервер и так раздаёт наружу).
UPDATES_DIR_NAME = "updates"
MANIFEST_NAME = "manifest.json"
# Читаем файл кусками: .exe весит ~48 МБ, а на боевом VPS 960 МБ памяти — целиком в RAM
# его тянуть незачем ни при выдаче, ни при проверке на слабой машине пользователя.
_CHUNK = 1 << 20

_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")


def parse_version(text: str) -> tuple:
    """«Release 3.5.6» / «3.5.6» / «v3.5.6-test» → (3, 5, 6). Мусор → ().

    `APP_VERSION` хранится человекочитаемо, а сравнивать надо числами: строкой «3.5.10»
    меньше «3.5.9», и обновление до неё не предложилось бы никогда.
    """
    m = _VERSION_RE.search(text or "")
    if not m:
        return ()
    return tuple(int(p) for p in m.group(1).split("."))


def release_number(text: str = APP_VERSION) -> str:
    """«Release 4.1.5» → «4.1.5»; так версия едет в заголовке X-Gb-App."""
    return ".".join(str(p) for p in parse_version(text))


def releases_behind(version: str, available: str | None = None) -> int:
    """Сколько выпусков из RELEASES новее `version`. Неразобранная версия — 0: не знаем,
    значит не блокируем (человек без журнала хуже человека на старой сборке).

    `available` — до какого выпуска приложение может обновиться на самом деле: выпуски
    новее него в счёт не идут. Сборка выходит не на каждый выпуск, и без этой границы
    человек на последней доступной сборке копил бы отставание, которое нечем закрыть.
    Граница названа, но не разобрана — тоже 0."""
    mine = parse_version(version)
    if not mine:
        return 0
    if available is None:
        return sum(1 for r in RELEASES if parse_version(r) > mine)
    top = parse_version(available)
    return sum(1 for r in RELEASES if mine < parse_version(r) <= top)


def is_newer(candidate: str, current: str) -> bool:
    """Строго новее ли `candidate` относительно `current` (обе — любые формы записи).

    Неразобранная версия НИКОГДА не считается новее: лучше не обновиться и остаться на
    рабочей сборке, чем поставить неизвестно что по неразборчивому манифесту.
    """
    c, cur = parse_version(candidate), parse_version(current)
    if not c or not cur:
        return False
    #Дополняем нулями, чтобы «3.6» и «3.6.0» считались равными, а не разными.
    n = max(len(c), len(cur))
    return c + (0,) * (n - len(c)) > cur + (0,) * (n - len(cur))


def patch_name(from_version: str, to_version: str) -> str:
    """Каноничное имя файла патча. ОДНА точка правды для сборщика и клиента."""
    return f"{normalize(from_version)}-{normalize(to_version)}.patch"


def normalize(text: str) -> str:
    """«Release 3.5.6» → «3.5.6» (для имён файлов и сравнения в манифесте)."""
    v = parse_version(text)
    return ".".join(str(p) for p in v) if v else ""


def sha256_file(path) -> str:
    """SHA-256 файла в нижнем регистре (тот же вид, что кладёт сборщик патчей)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


# Открытые ключи выпуска (Ed25519, 64 hex). Список, чтобы ключ менялся без разрыва
# обновлений: новый заводится рядом, старый убирается следующим релизом. Пустой список —
# проверить нечем, и обновление не ставится. Новый ключ — tools/sign_release.py --gen-key.
# Закрытые половины — ~/.gradebook/release_signing_key.hex на машинах Влада и Ярослава, вне
# репозитория, копии — вне этих машин: потеря ключа — конец обновлений для сборок, которые
# знают только его (как release.keystore для RuStore).
# Порядок значим: сборки 3.9.7 у людей знают только первый ключ, поэтому выкладка
# останавливается, если манифест подписан не им (tools/publish_desktop_update.sh, шаг 2.5).
UPDATE_PUBLIC_KEYS: tuple = (
    "218a84ae14bcd3f879a43f32533b2cffbf6981188f5c73ca4bcd723cc2d9d246",   # Влад, 12.09.2026 — знает боевой парк 3.9.7
    "0c3e34d24ecb66672ad2b2af5adce78b4ca4b2340ab903fe9adeffc6e026db34",   # Ярослав, 10.09.2026
)

#Приставка к подписываемым данным. Без неё подпись, снятая с одного нашего артефакта,
#годилась бы для другого, где случайно совпал формат, — приём называется разделением
#областей и стоит одну строку.
_SIG_DOMAIN = b"GradeBookAI/desktop-update/v1\n"


def signing_payload(version: str, sha256_hex: str) -> bytes:
    """РОВНО ТЕ БАЙТЫ, которые подписываются и проверяются.

    Функция общая для подписывающего и проверяющего НАМЕРЕННО: две копии формата
    разойдутся молча, и выглядеть это будет как «подпись не сходится» — то есть как
    попытка подмены, а не как наша опечатка. Тот же довод, по которому в проекте один
    `grading.py` на десктоп и сервер.
    """
    return (_SIG_DOMAIN
            + normalize(version).encode("ascii", "replace")
            + b"\n"
            + (sha256_hex or "").strip().lower().encode("ascii", "replace"))


def release_signature_ok(version: str, sha256_hex: str, signature_hex: str) -> bool:
    """Можно ли ставить выпуск: подпись сходится с одним из UPDATE_PUBLIC_KEYS.

    Подпись обязательна всегда (аудит 22.09.2026, F-28): прежний режим «ключей нет — ставим
    без подписи» позволял одной правкой кортежа выключить её у всего парка. Вызывающих
    двое (скачивание и подмена файла), и правило живёт здесь, чтобы не разъехаться.
    Импорт cryptography ленивый: модуль корневой, его тянет и сервер, а в шапке обещана
    только stdlib. Нет пакета — False: не смогли проверить — не ставим.
    """
    if not UPDATE_PUBLIC_KEYS:
        return False
    sig = (signature_hex or "").strip()
    if not re.fullmatch(r"[0-9a-fA-F]{128}", sig):
        return False
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except Exception:                                               # noqa: BLE001
        return False
    payload = signing_payload(version, sha256_hex)
    raw_sig = bytes.fromhex(sig)
    for key_hex in UPDATE_PUBLIC_KEYS:
        try:
            pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(key_hex.strip()))
            pub.verify(raw_sig, payload)
            return True
        except (InvalidSignature, ValueError, TypeError):
            continue
    return False


def pick_patch(manifest: dict, current_version: str) -> dict | None:
    """Патч ИМЕННО с текущей версии на последнюю, либо None.

    Цепочки патчей (3.5.4→3.5.5→3.5.6) сознательно НЕ поддерживаем: каждый лишний шаг —
    ещё одна точка отказа на чужом компьютере, а выигрыш по трафику против одной полной
    закачки исчезает уже на втором звене. Нет прямого патча — клиент качает .exe целиком
    (см. `data/updater.py`), это всегда рабочий путь.
    """
    if not isinstance(manifest, dict):
        return None
    cur = normalize(current_version)
    latest = normalize(manifest.get("version") or "")
    if not cur or not latest or not is_newer(latest, cur):
        return None
    for p in manifest.get("patches") or []:
        if normalize(p.get("from") or "") == cur and normalize(p.get("to") or "") == latest:
            #Патч без контрольных сумм не берём: применить его — значит записать на диск
            #байты, которые нечем проверить.
            if p.get("sha256") and p.get("target_sha256") and p.get("file"):
                return p
    return None


def has_update(manifest: dict, current_version: str) -> bool:
    """Есть ли вообще что ставить (патчем или целиком)."""
    if not isinstance(manifest, dict):
        return False
    return is_newer(normalize(manifest.get("version") or ""), current_version)
