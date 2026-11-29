"""
schedule_web.py — Серверная выдача расписания ВСГУТУ для веб-версии.

Переиспользует ДЕСКТОПНЫЙ парсер портала (schedule/parser.py, только stdlib+requests,
без Qt) — формулу разбора не дублируем. В отличие от десктопа (там каждый клиент сам
тянет портал), для сайта портал дёргает СЕРВЕР и кэширует снимок в памяти (TTL 3ч) —
чтобы не бомбить portal.esstu.ru на каждый заход браузера. Данные публичные, ПДн не
участвуют (152-ФЗ не задет).

Парсим по ОДНОЙ группе (быстро), а не весь колледж: браузеру нужна только его группа.
Любая сетевая ошибка/оффлайн → пустой снимок (эндпоинт отдаёт 200 с пустыми днями).

Категории (schedule/parser.py::CATEGORIES) — «колледж» была единственной изначально,
теперь портал читается ещё в трёх разделах (бакалавриат/заочное 1/заочное 2). Кэши
ниже ключуются по категории, дефолт везде — «колледж» (DEFAULT_CATEGORY), поэтому
любой существующий вызов без явной категории продолжает вести себя как раньше.
"""
import os
import sys
import time
import math
import threading
from typing import Any
from datetime import date

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from teacher_match import account_key_from_full_name, parse_portal_name, score  # noqa: E402

_lock = threading.Lock()
_disk_lock = threading.Lock()
_TTL = 3 * 3600                      # как автo-обновление в десктопе (кэш старше 3ч → рефреш)
_index: dict = {}                    # category -> {"ts": float, "pairs": [(name, href)]}
_groups: dict = {}                   # category -> {name: {"ts": float, "data": dict}}
_fetching: dict[tuple[str, str], object] = {}  # (категория, группа или пусто для индекса)


def _parser():
    """Ленивый импорт парсера (изолирует возможные сбои импорта от старта сервера)."""
    from schedule import parser  # noqa: E402
    return parser


def default_category() -> str:
    return _parser().DEFAULT_CATEGORY


def categories() -> list:
    """[{key, label, dated}] — реестр категорий для фронта (ОДИН источник правды,
    список меток не дублируется в JS). dated — сессионный формат (Заочное 1/2):
    дни это календарные даты, а не Пн-Сб, и число «недель» не всегда 2 — фронт
    должен рендерить сетку иначе (см. SchedulePage.vue)."""
    p = _parser()
    return [{"key": k, "label": v["label"], "dated": bool(v["dated"])}
           for k, v in p.CATEGORIES.items()]


def _academic_week_start(d: date) -> date:
    """Понедельник первой учебной недели полугодия — дословный перенос
    `getReferenceDate()` из `portal.esstu.ru/menu.htm`. От 1 сентября отсчёт идёт с
    понедельника: 1 сентября в понедельник — оно само; во вторник…пятницу — предыдущий
    понедельник; в субботу — 3 сентября; в воскресенье — 2 сентября. Асимметрия «будни
    назад, выходные вперёд» — правило портала, расходиться с ним нельзя."""
    # Январь–июль — весеннее полугодие, его точка отсчёта в прошлом учебном году.
    ref_year = d.year - 1 if d.month <= 7 else d.year
    first_sep = date(ref_year, 9, 1)
    dow = (first_sep.weekday() + 1) % 7          # JS getDay(): Вс=0, Пн=1 … Сб=6
    if dow == 1:
        return date(ref_year, 9, 1)
    if 2 <= dow <= 5:
        return date(ref_year, 8, 31 - dow + 2)
    if dow == 6:
        return date(ref_year, 9, 3)
    return date(ref_year, 9, 2)


def current_week_parity(d: date | None = None) -> int:
    """1 (I неделя) / 2 (II неделя) — как `getWeekNum()` портала (`menu.htm`).

    Считаем от начала учебного года (`_academic_week_start`), а не «номер недели с
    1 января»: та формула расходилась с порталом на неделю, и студент видел расписание
    чужой недели (исправлено 31.08.2026). diff = (дата − точка) / 7; при diff >= 0
    чётный trunc(diff) — I неделя. Ветка для дат до точки отсчёта у портала своя и
    несимметричная, переносим как есть: выпрямив её, разойдёмся с порталом на первой
    учебной неделе. Зеркало в Java-виджете сверяет контракт
    `docs/contracts/week-parity-cases.json`.
    """
    #Без даты — СЕГОДНЯ В КОЛЛЕДЖЕ, а не на машине: бой живёт по Москве, и с 00:00 до
    #05:00 по Улан-Удэ `date.today()` отдавал вчерашнее число (15.10.2026).
    if d is None:
        import college_clock
        d = college_clock.today()
    ref = _academic_week_start(d)
    diff = (d - ref).days / 7
    if diff >= 0:
        return 1 if math.trunc(diff) % 2 == 0 else 2
    return 2 if math.trunc(diff + 1 / 7) % 2 == 0 else 1


def _load_index(category: str = "", force: bool = False):
    """[(имя, href, курс)] категории — курс разведан вживую (3.5.5, столбец
    таблицы индекса, см. schedule/parser.py::list_category_groups_with_course).
    Один кэш/один поход на портал на всех потребителей курса и без него —
    список_groups/_href_for просто игнорируют 3-й элемент кортежа."""
    category = category or default_category()
    with _lock:
        entry = _index.get(category, {"ts": 0.0, "pairs": []})
        fresh = entry["pairs"] and (time.time() - entry["ts"] < _TTL)
        stale_ok = _restored_ok(entry)
    if fresh and not force:
        return entry["pairs"]
    if stale_ok and not force:
        #Индекс с диска (только программа): отдаём сразу, свежий — в фоне.
        _warm_index_async(category)
        return entry["pairs"]
    with _lock:
        key = (category, "")
        token = _fetching[key] = object()
    try:
        p = _parser()
        html = p.fetch_text(p.category_index_url(category))
        pairs = p.list_category_groups_with_course(html, category)
        with _lock:
            if _fetching.get(key) is not token:
                return _index.get(category, {}).get("pairs", pairs)
            _index[category] = {"ts": time.time(), "pairs": pairs}
        _persist(category, "index")
        return pairs
    finally:
        _finish_fetch(key, token)


def _finish_fetch(key: tuple[str, str], token: object) -> None:
    with _lock:
        if _fetching.get(key) is token:
            del _fetching[key]


def list_groups(category: str = "") -> list:
    """Имена групп категории (для college — только «К»). Пустой список при оффлайне/ошибке."""
    category = category or default_category()
    try:
        return [name for name, _href, _course in _load_index(category)]
    except Exception:
        return []


def groups_by_course(category: str = "") -> dict:
    """{курс(int): [имена групп]} категории — для кнопок «Курс» в «Группах»/
    «Студентах»/«Расписании» (3.5.5). Курс НЕ фиксирован на 4 — реально
    встречается 5-6 на живых данных бакалавриата/заочного. Пусто при
    оффлайне/ошибке (тот же принцип деградации, что у list_groups)."""
    category = category or default_category()
    out: dict[int, list] = {}
    try:
        for name, _href, course in _load_index(category):
            out.setdefault(course, []).append(name)
    except Exception:
        return {}
    return out


def _index_expanded(category: str = "") -> list:
    """[(имя, курс)] — составные записи индекса РАЗВЁРНУТЫ в настоящие имена групп.

    🔥 ЗАЧЕМ. Портал кладёт две группы с общим расписанием в ОДНУ строку индекса:
    «К74/3,75.0», «К14,15.0», «К73/1,74.01» — таких записей 18 из 89, каждая пятая группа
    колледжа. `list_groups` отдаёт их как есть, и для СПИСКА ВЫБОРА это значит, что у
    К75.0 нет своей кнопки вовсе: её студент видит чужое имя и решает, что его группы
    здесь нет. Ровно та жалоба, с которой началась починка `_href_for` 04.09.2026, только
    с другой стороны — тогда чинили ссылку, а список остался прежним.

    ⚠️ Разбор НЕ СВОЙ: зовём `parser.expand_composite_group`, который держат 21 тест
    (`tests/test_schedule_composite_groups.py`). Вторая реализация того же правила
    разошлась бы с первой молча, и выбранная в списке группа перестала бы открываться.
    ⚠️ Сама строка «К74/3,75.0» из списка УБИРАЕТСЯ: группой она не является, и кнопка с
    таким именем — приглашение выбрать то, чего нет. Но только когда разбор реально дал
    части: у категорий без префикса (бакалавриат, заочное) запятая значит другое, и там
    запись остаётся как есть — выдуманное имя хуже неудобного (§«лучше не найти, чем
    найти не то»).
    ⚠️ Порядок сохраняем портальный, дубли убираем: одна и та же группа может значиться
    и отдельной строкой, и частью составной.
    ⚠️ **КАТЕГОРИЮ РЕЗОЛВИМ ЗДЕСЬ, А НЕ ПОЛАГАЕМСЯ НА ВЫЗЫВАЮЩЕГО.** `_load_index("")`
    внутри себя подставит колледж, а `expand_composite_group(name, "")` получит ПУСТОЙ
    префикс и не развернёт НИЧЕГО — то есть вызов с умолчанием молча перестал бы делать
    главное, ради чего функция и написана. Сегодня оба вызывающих передают категорию явно,
    и потому дефект спит; это ровно наш класс «первое забытое место».
    """
    category = category or default_category()
    p = _parser()
    out: list = []
    seen: set = set()
    for name, _href, course in _load_index(category):
        names = p.expand_composite_group(name, category)
        real = names[1:] if len(names) > 1 else [name]
        for r in real:
            if r not in seen:
                seen.add(r)
                out.append((r, course))
    return out


def list_groups_expanded(category: str = "") -> list:
    """Имена групп категории для СПИСКА ВЫБОРА (составные записи развёрнуты).

    ⚠️ Отдельно от `list_groups`, а не вместо неё. `list_groups` кормит кабинет, админку
    и `groups_by_course_cached` (через него — курс студента на ГЛАВНОЙ странице), и молча
    менять там состав списка значит трогать пути, о которых эта задача не просила.
    """
    category = category or default_category()
    try:
        return [name for name, _course in _index_expanded(category)]
    except Exception:
        return []


def groups_by_course_expanded(category: str = "") -> dict:
    """{курс: [группы]} для списка выбора — те же правила, что у `list_groups_expanded`.

    Часть составной записи наследует курс своей строки: он разведан по столбцу индекса, а
    строка у обеих групп одна. Это честнее, чем «курс неизвестен»: расписание у них тоже
    общее.
    """
    category = category or default_category()
    out: dict = {}
    try:
        for name, course in _index_expanded(category):
            out.setdefault(course, []).append(name)
    except Exception:
        return {}
    return out


_warming: set = set()                # категории, для которых прогрев уже идёт


def _warm_index_async(category: str) -> None:
    """Разогреть кэш индекса В ФОНЕ, не задерживая текущий запрос.

    ⚠️ Это НЕ планировщик: поток одноразовый и заводится только на промахе кэша, то есть
    не чаще раза в TTL (3 ч) на категорию. Флаг `_warming` не даёт запустить второй на
    те же данные — иначе тридцать одновременных заходов дали бы тридцать потоков и
    тридцать походов на портал за один и тот же файл.
    """
    with _lock:
        if category in _warming:
            return
        _warming.add(category)

    def _run():
        try:
            #force: прогрев зовут только когда кэш не свежий, и снимок с диска здесь
            #обязан ОБНОВИТЬСЯ, а не вернуться самим собой.
            _load_index(category, force=True)
        except Exception:
            pass                     # оффлайн — обычное состояние, а не сбой
        finally:
            with _lock:
                _warming.discard(category)

    threading.Thread(target=_run, name=f"gb-warm-index-{category}", daemon=True).start()


def groups_by_course_cached(category: str = "") -> dict:
    """{курс: [группы]} ТОЛЬКО из уже прогретого кэша — портал здесь не дёргается НИКОГДА.

    🔥 Зачем отдельная функция, а не просто `groups_by_course`. От этого индекса теперь
    зависит КУРС в профиле студента (`webdata.group_course`), то есть обычная главная
    страница кабинета. `groups_by_course` при промахе кэша идёт в сеть с таймаутом 20 с —
    на боевом сервере это раз в три часа и незаметно, а внутри ДЕСКТОПНОЙ программы
    (тот же `server/app` на 127.0.0.1) кэш в оффлайне не наполняется никогда, и каждая
    загрузка главной ждала бы портал. Продукт offline-first — так нельзя.

    Промах кэша → пустой словарь СЕЙЧАС и прогрев в фоне: вызывающий честно падает на
    свой запасной расчёт, а следующий запрос уже получает настоящий курс.
    """
    category = category or default_category()
    with _lock:
        entry = _index.get(category, {"ts": 0.0, "pairs": []})
        fresh = entry["pairs"] and (time.time() - entry["ts"] < _TTL)
        #Снимок с диска годится сразу (курс группы за неделю не меняется), но свежий
        #всё равно собирается в фоне. На бою таких снимков нет — там всё как было.
        usable = fresh or _restored_ok(entry)
        pairs = list(entry["pairs"]) if usable else []
    if not fresh:
        _warm_index_async(category)
    if not usable:
        return {}
    out: dict[int, list] = {}
    for name, _href, course in pairs:
        out.setdefault(course, []).append(name)
    return out


def _href_for(name: str, category: str) -> str:
    """Ссылка на страницу расписания группы, включая СОСТАВНЫЕ записи индекса.

    🔥 Куплено жалобой Ярослава (04.09.2026). Портал кладёт ДВЕ группы с общим
    расписанием в ОДНУ строку — «К74/3,75.0», причём вторая часть записана без префикса
    «К». Здесь искалось ТОЧНОЕ совпадение имени, поэтому группа К75.0 не находилась
    вовсе: у её студентов расписания не было ни на сайте, ни в приложении, хотя на
    портале оно есть. Таких записей 18 из 89 — каждая пятая группа колледжа.

    ⚠️ Порядок значим: точное совпадение выигрывает ВСЕГДА. Иначе группа, чьё имя стоит
    в составной записи второй, могла бы перехватить ссылку у той, что значится
    отдельной строкой."""
    index = _load_index(category)
    for n, href, _course in index:
        if n == name:
            return href
    p = _parser()
    for n, href, _course in index:
        if "," not in n:
            continue                      # обычные записи уже проверены выше
        if name in p.expand_composite_group(n, category):
            return href
    return ""


def shared_schedule_with(name: str, category: str = "") -> list:
    """С какими группами у этой общее расписание (пусто, если своё).

    Нужно, чтобы подписать расписание честно. Без подписи студент К75.0 видит в
    заголовке «К74/3,75.0» и решает, что ему показали чужое, — ровно та жалоба, с
    которой всё началось."""
    category = category or default_category()
    try:
        index = _load_index(category)
    except Exception:
        return []
    p = _parser()
    for n, _href, _course in index:
        if "," not in n:
            continue
        names = p.expand_composite_group(n, category)
        if name in names and name != n:
            return [x for x in names[1:] if x != name]
    return []


#Расписание ПРЕПОДАВАТЕЛЯ: нужен ПОЛНЫЙ снимок (teacher_index строится инверсией всех
#групповых страниц категории — десятки-сотни GET). Поэтому ЛЕНИВО и в ФОНЕ: первый
#запрос запускает сборку потоком и сразу отвечает {building: true}; готовый снимок
#живёт _TTL. Ключ — категория (college — единственная с реальными аккаунтами
#преподавателей, остальные — просто просмотр «кто ведёт», без привязки к аккаунту).
_full: dict = {}                     # category -> {"ts", "snap", "building"}


def _full_entry(category: str) -> dict:
    return _full.setdefault(category, {"ts": 0.0, "snap": None, "building": False})


def _build_full_bg(category: str, entry: dict):
    try:
        p = _parser()
        snap = p.build_snapshot(category=category)
        with _lock:
            if _full.get(category) is not entry:
                return
            entry["snap"] = snap
            entry["ts"] = time.time()
            entry.pop("restored", None)
        _persist(category, "full")
    except Exception as e:
        print(f"[schedule_web] полный снимок ({category}) не собрался: {e}")
    finally:
        with _lock:
            if _full.get(category) is entry:
                entry["building"] = False


def full_state(category: str = ""):
    """(snapshot | None, building: bool). Устаревший/отсутствующий снимок запускает
    фоновую пересборку; пока она идёт, отдаём прежний снимок (если был)."""
    category = category or default_category()
    with _lock:
        e = _full_entry(category)
        snap = e["snap"]
        fresh = snap is not None and (time.time() - e["ts"] < _TTL)
        if not fresh and not e["building"]:
            e["building"] = True
            threading.Thread(target=_build_full_bg, args=(category, e), daemon=True).start()
        return snap, e["building"]


def warm(category: str = ""):
    """Прогрев снимка расписания при СТАРТЕ сервера: запускаем фоновую сборку заранее,
    чтобы к первому входу преподавателя его расписание по ФИО было уже готово (иначе
    первый заход ждёт десятки секунд/до пары минут сборки полного снимка — на боевых
    данных бакалавриата это ~70с). Ничего не блокирует — full_state() лишь стартует
    фоновый поток на категорию.

    ⚠️ §3.5.5, живой баг: раньше грели ТОЛЬКО колледж (аргумент по умолчанию не
    передавался ни с одного из двух вызовов — старт сервера и вход препода), и первый
    же заход в «Расписание преподавателя» для бакалавриата/заочного стартовал
    холодную сборку РОВНО в момент, когда человек уже смотрит на пустой список — со
    стороны неотличимо от «преподов там вообще нет». Явная категория — греем только
    её (используется по колледжу отдельно, чтобы не тормозить самый частый путь входа
    четырьмя параллельными сборками); БЕЗ категории — теперь греем ВСЕ разом."""
    try:
        if category:
            full_state(category)
        else:
            from schedule import parser as p
            for key in p.CATEGORIES:
                full_state(key)
    except Exception as e:
        print(f"[schedule_web] прогрев не удался: {e}")


def match_teacher(full_name: str, names: list[str]) -> str:
    """Ищет преподавателя портала по ФИО пользователя. На портале — «Иванов И.И.»,
    в аккаунте — «Иванов Иван Иванович»: сравниваем фамилию + инициалы."""
    account = account_key_from_full_name(full_name)
    candidates: dict[tuple[str, str, str], tuple[int, str]] = {}
    for name in names:
        key = parse_portal_name(name)
        value = score(key, account)
        if value:
            candidates.setdefault(key, (value, name))
    best = max((value for value, _ in candidates.values()), default=0)
    winners = [name for value, name in candidates.values() if value == best]
    return winners[0] if len(winners) == 1 else ""


def teacher_weeks(snap, name: str) -> dict | None:
    """Недели преподавателя из teacher_index в JSON-виде: {week: {day: [пары]}};
    в каждую пару добавляем group — преподавателю важно, у кого он ведёт."""
    key = parse_portal_name(name)
    weeks: dict = {}
    for label, label_weeks in (snap.teacher_index or {}).items():
        if label != name and (not key[0] or parse_portal_name(label) != key):
            continue
        # Старый снимок мог хранить разные пробелы и точки как разные записи.
        for week, days in label_weeks.items():
            for day, entries in days.items():
                weeks.setdefault(week, {}).setdefault(day, []).extend(entries)
    if not weeks:
        return None
    out: dict = {}
    for w, days in weeks.items():
        out[str(w)] = {}
        for d, entries in days.items():
            #Сортируем пары дня ПО НОМЕРУ. teacher_index строится инверсией страниц групп,
            #поэтому пары одного дня приходят в произвольном порядке (у разных групп) — без
            #сортировки в расписании препода 5-я пара оказывалась выше 4-й.
            ordered = sorted(entries, key=lambda e: getattr(e["lesson"], "pair_no", 0) or 0)
            out[str(w)][d] = [dict(e["lesson"].to_dict(), group=e["group"])
                              for e in ordered]
    return out


def invalidate_all() -> None:
    """Сбросить ВЕСЬ кэш портала (все категории): индекс групп, снимки групп и полный
    снимок.

    Нужен кнопке «Взять с ВСГУТУ» — форс-обновление основы, поверх которой лежат правки
    администратора. Полный снимок помечаем протухшим (ts=0), но НЕ дёргаем сборку здесь:
    её запустит следующий full_state() в фоне (на одноядерном VPS блокировать нельзя)."""
    # Старая запись на диск должна закончиться до очистки; сеть не держит этот замок.
    with _disk_lock:
        with _lock:
            _index.clear()
            _groups.clear()
            _full.clear()
            _fetching.clear()
        _drop_disk()


def get_group(name: str, category: str = "", force: bool = False,
              cached_only: bool = False) -> dict | None:
    """Снимок расписания одной группы категории (dict как GroupSchedule.to_dict) или None.

    force=True — игнорировать кэш и сходить на портал заново (кнопка «Взять с ВСГУТУ»
    для одной группы). Обычные заходы кэш используют (портал не дёргается на каждый
    просмотр)."""
    category = category or default_category()
    name = (name or "").strip()
    if not name:
        return None
    if not force:
        with _lock:
            c = _groups.get(category, {}).get(name)
            if c and time.time() - c["ts"] < _TTL:
                return c["data"]
            stale = c["data"] if c and _restored_ok(c) else None
        if stale is not None:
            #Снимок группы с диска (программа, в том числе офлайн): сразу, свежий — в фоне.
            _refresh_group_async(name, category)
            return stale
    #⚠️ `cached_only` — для ГОРЯЧИХ путей, которые не имеют права ждать чужой сайт.
    #Ниже идёт `fetch_text` с таймаутом 20 с, и на пути, который опрашивает приложение,
    #это означает занятый поток на каждого первого студента каждой группы после того,
    #как кэш протух (TTL 3 ч) — то есть массово утром. Тот же довод, по которому курс
    #студента на главной читается через `groups_by_course_cached`, а не напрямую.
    if cached_only:
        return None
    return _fetch_group(name, category, force)


def _fetch_group(name: str, category: str, force: bool) -> dict | None:
    """Сходить на портал за одной группой и положить в кэш (и на диск, если подключён)."""
    key = (category, name)
    with _lock:
        token = _fetching[key] = object()
    try:
        if force:
            _load_index(category, force=True)   #индекс групп мог устареть — обновляем и его
        href = _href_for(name, category)
        if not href:
            return None
        p = _parser()
        dated = p.CATEGORIES[category]["dated"]
        page_parser = p.parse_group_page_dated if dated else p.parse_group_page
        html = p.fetch_text(p.category_group_url(category, href))
        data = page_parser(html, name=name, href=href).to_dict()
        with _lock:
            if _fetching.get(key) is not token:
                return _groups.get(category, {}).get(name, {}).get("data", data)
            _groups.setdefault(category, {})[name] = {"ts": time.time(), "data": data}
        _persist(category, "groups")
        return data
    except Exception:
        return None
    finally:
        _finish_fetch(key, token)


def _refresh_group_async(name: str, category: str) -> None:
    """Обновить снимок одной группы в фоне — не чаще одного потока на группу."""
    key = (category, name)
    with _lock:
        if key in _group_refreshing:
            return
        _group_refreshing.add(key)

    def _run():
        try:
            _fetch_group(name, category, False)
        finally:
            with _lock:
                _group_refreshing.discard(key)

    threading.Thread(target=_run, name="gb-refresh-group", daemon=True).start()


#── СНИМКИ НА ДИСКЕ — только в программе (27.09.2026) ──────────────────────────────────
#🔥 Замер: полный снимок колледжа собирается 149 с (89 запросов к порталу, CPU 2.3 с), и
#после КАЖДОГО запуска программы расписание преподавателя столько же отвечало
#«собирается», а портал получал сотни запросов с каждого ПК. На бою процесс живёт
#неделями и этого не замечает, поэтому хранилище ПОДКЛЮЧАЕТ ТОЛЬКО программа
#(`desktop/local_api.install_schedule_cache`, файлы — `desktop/temp_cache.py`, под
#ключом устройства): без вызова `use_disk_cache` модуль ведёт себя буквально как раньше.
#⚠️ Снимок с диска помечен `restored`: им пользуются до недели, НО свежий всегда
#собирается в фоне. Выдать недельное расписание за свежее и не обновить — хуже, чем
#честное «собирается».
_disk = None                         # (load(name), save(name, obj), drop(name))
DISK_MAX_AGE_S = 7 * 24 * 3600
_PARTS = ("index", "groups", "full")
_group_refreshing: set = set()


def _disk_name(category: str, part: str) -> str:
    return f"schedule-{category}-{part}"


def _restored_ok(entry) -> bool:
    """Снимок поднят с диска и не старше недели — им можно пользоваться, пока свежий
    собирается в фоне. У снимков, собранных в этом процессе, признака нет вовсе."""
    return bool(entry) and bool(entry.get("restored")) \
        and time.time() - float(entry.get("ts") or 0) < DISK_MAX_AGE_S


def _persist(category: str, part: str) -> None:
    """Положить часть кэша категории на диск. Сбой диска кэш не роняет."""
    if _disk is None:
        return
    try:
        with _disk_lock:
            with _lock:
                if part == "index":
                    e = _index.get(category)
                    obj = {"ts": e["ts"], "pairs": [list(x) for x in e["pairs"]]} if e else None
                    snap = None
                elif part == "groups":
                    obj = {n: {"ts": g["ts"], "data": g["data"]}
                           for n, g in _groups.get(category, {}).items()}
                    snap = None
                else:
                    e = _full.get(category) or {}
                    snap, ts = e.get("snap"), e.get("ts")
                    obj = None
            if part == "full":
                if snap is None:
                    return
                #to_dict — вне замка: снимок после сборки не меняется, а сериализация двух
                #мегабайт под общим замком задержала бы всех, кто читает расписание.
                obj = {"ts": ts, "snap": snap.to_dict()}
            if obj is not None:
                _disk[1](_disk_name(category, part), {"v": 1, "data": obj})
    except Exception as e:                                          # noqa: BLE001
        print(f"[schedule_web] снимок {category}/{part} на диск не лёг: {e}")


def _drop_disk() -> None:
    if _disk is None:
        return
    try:
        for cat in _parser().CATEGORIES:
            for part in _PARTS:
                _disk[2](_disk_name(cat, part))
    except Exception:                                               # noqa: BLE001
        pass


def use_disk_cache(load, save, drop) -> int:
    """Подключить хранилище снимков и поднять из него то, что не старше недели.

    Зовётся ОДИН раз, до старта сервера (прогрев в `lifespan` уже увидит снимки и
    соберёт свежие в фоне). Возвращает, сколько частей поднято. Чужое, битое и
    устаревшее пропускается молча: кэш — не источник правды."""
    global _disk
    _disk = (load, save, drop)
    now = time.time()
    restored = 0
    for cat in _parser().CATEGORIES:
        for part in _PARTS:
            try:
                d = load(_disk_name(cat, part))
                if not isinstance(d, dict) or d.get("v") != 1:
                    continue
                obj: Any = d.get("data")
                if part == "groups":
                    items = {n: g for n, g in (obj or {}).items()
                             if now - float(g.get("ts") or 0) < DISK_MAX_AGE_S}
                    if not items:
                        continue
                    with _lock:
                        bucket = _groups.setdefault(cat, {})
                        for n, g in items.items():
                            if n not in bucket:
                                bucket[n] = {"ts": float(g["ts"]), "data": g["data"],
                                             "restored": True}
                    restored += 1
                    continue
                ts = float((obj or {}).get("ts") or 0)
                if now - ts >= DISK_MAX_AGE_S:
                    continue
                if part == "index":
                    pairs = [tuple(x) for x in obj.get("pairs") or []]
                    if not pairs:
                        continue
                    with _lock:
                        if not _index.get(cat, {}).get("pairs"):
                            _index[cat] = {"ts": ts, "pairs": pairs, "restored": True}
                else:
                    from schedule.model import Snapshot
                    snap = Snapshot.from_dict(obj["snap"])
                    with _lock:
                        e = _full_entry(cat)
                        if e["snap"] is None:
                            e.update(snap=snap, ts=ts, restored=True)
                restored += 1
            except Exception as e:                                  # noqa: BLE001
                print(f"[schedule_web] снимок {cat}/{part} с диска не поднят: {e}")
    return restored
