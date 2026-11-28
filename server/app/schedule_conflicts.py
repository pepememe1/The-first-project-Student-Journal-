"""
schedule_conflicts.py — сверка расписаний: поиск накладок.

Накладка — это когда у разных групп занятия одного преподавателя или аудитории
пересекаются по времени. Если время не разобрано, сравниваем номер пары.

⚠️ Слово «разными» здесь несущее, и это выяснилось на живых данных портала. Наивное
правило «несколько групп в одном слоте = накладка» дало на реальном расписании ВСГУТУ
638 «проблем», из которых 622 (97%) оказались обычными общими парами: совместные лекции
и подгруппы одного курса (К65/1 и К65/2 сидят на одной химии). Такой список админ
открыл бы один раз.

Поэтому сравниваются САМИ ЗАНЯТИЯ: для преподавателя — пара (предмет, аудитория), для
аудитории — (предмет, преподаватель). Совпали у всех групп → это одна пара, на которую
пришло несколько групп, и тревожить некого. Различаются → преподаватель физически не
может вести два разных предмета одновременно, а в одной аудитории не могут идти два
разных занятия: вот это и есть накладка.

Отдельно остаётся ручная отметка `schedule_joint_marks` — для случаев, которые правилом
не покрываются (например, одна аудитория намеренно делится между двумя занятиями).

⚠️ ИСТОЧНИК ДАННЫХ — УЖЕ СОБРАННЫЙ снимок портала (`schedule_web.full_state`). Своей
сборки мы не запускаем никогда: она стоит ~68 GET и десятки секунд, а боевой VPS
одноядерный — детектор, дёргающий сборку на каждое открытие админки, просто повесил бы
сервер. Снимок ещё не готов → честно сообщаем `building=True` и пустой список. Это
важно различать на клиенте: «накладок нет» и «мы ещё не смотрели» — разные вещи, и
выдавать второе за первое значит усыплять составителя расписания ложным спокойствием.

Наложение админ-правок делается ТЕМ ЖЕ кодом, что и выдача расписания студенту
(`routers.web._apply_overrides`). Дублировать его здесь нельзя: разъехавшись, проверка
начнёт искать накладки в расписании, которого никто не видит.
"""
import re
from dataclasses import dataclass
from itertools import combinations

from . import schedule_web
from .models import ScheduleJointMark, ScheduleOverride, joint_mark_id

#Порядок дней для сортировки выдачи: админу удобнее читать проблемы по расписанию, а
#не в случайном порядке словаря.
_DAY_ORDER = {d: i for i, d in enumerate(["Пнд", "Втр", "Срд", "Чтв", "Птн", "Сбт"])}
_TIME_RANGE = re.compile(r"\s*([0-9]{1,2}):([0-9]{2})\s*[-–—]\s*([0-9]{1,2}):([0-9]{2})\s*")


def _interval(value: str) -> tuple[int, int] | None:
    match = _TIME_RANGE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    h1, m1, h2, m2 = map(int, match.groups())
    start, end = h1 * 60 + m1, h2 * 60 + m2
    if h1 >= 24 or h2 >= 24 or m1 >= 60 or m2 >= 60 or start >= end:
        return None
    return start, end


@dataclass(frozen=True)
class _Slot:
    number: int
    interval: tuple[int, int] | None

    def overlaps(self, other: "_Slot") -> bool:
        if self.interval is None or other.interval is None:
            return self.number == other.number
        return max(self.interval[0], other.interval[0]) < min(self.interval[1], other.interval[1])

    def same_time(self, other: "_Slot") -> bool:
        if self.interval is None or other.interval is None:
            return self.number == other.number
        return self.interval == other.interval


@dataclass(frozen=True)
class _Booking:
    slot: _Slot
    group: str
    subject: str
    signature: tuple[str, str]


def _overlapping(bookings: list[_Booking]):
    """Сортировка по началу и перебор только занятий, которые ещё идут."""
    known = []
    slots: dict[int, list[_Booking]] = {}
    for booking in bookings:
        interval = booking.slot.interval
        if interval is not None:
            known.append((interval[0], interval[1], booking))
        slots.setdefault(booking.slot.number, []).append(booking)

    active: list[tuple[int, _Booking]] = []
    for start, end, current in sorted(known, key=lambda item: item[:2]):
        active = [(stop, other) for stop, other in active if stop > start]
        for _, other in active:
            yield other, current
        active.append((end, current))

    for same_slot in slots.values():
        if any(item.slot.interval is None for item in same_slot):
            for first, second in combinations(same_slot, 2):
                if first.slot.interval is None or second.slot.interval is None:
                    yield first, second


def _norm(value: str) -> str:
    """Приведение для СРАВНЕНИЯ: «Иванов И.И.», «иванов и.и.» и «Иванов  И.И. » —
    один и тот же человек. Для показа берём исходное написание, а не это."""
    return " ".join((value or "").strip().lower().split())


def _iter_slots(merged: dict):
    """(week:int, day:str, pair_no:int, lesson:dict) по слитому расписанию группы."""
    for wk, days in (merged.get("weeks") or {}).items():
        try:
            week = int(wk)
        except (TypeError, ValueError):
            continue                      #мусорный ключ недели пропускаем молча
        for day, lessons in (days or {}).items():
            for lesson in (lessons or []):
                try:
                    pair_no = int(lesson.get("pair_no") or 0)
                except (TypeError, ValueError):
                    continue
                yield week, day, _Slot(pair_no, _interval(lesson.get("time", ""))), lesson


def merged_schedules(db) -> tuple:
    """({группа: слитое расписание}, building). Портальная основа — из готового снимка."""
    #Ленивый импорт: routers.web импортирует этот модуль, прямой импорт дал бы цикл.
    from .routers.web import _apply_overrides

    snap, building = schedule_web.full_state()
    names = set(snap.groups.keys()) if snap is not None else set()
    #Группы, существующие ТОЛЬКО в правках: колледж без страницы на портале.
    rows = (db.query(ScheduleOverride.group_name)
            .filter(ScheduleOverride.deleted == False)  # noqa: E712
            .distinct().all())
    names |= {r[0] for r in rows if r[0]}

    out = {}
    for name in sorted(names):
        gs = snap.groups.get(name) if snap is not None else None
        merged = _apply_overrides(db, name, gs.to_dict() if gs is not None else None)
        if merged:
            out[name] = merged
    return out, building


def _joint_ids(db) -> set:
    return {row.id for row in db.query(ScheduleJointMark).all()}


def find_conflicts(db) -> dict:
    """{"building": bool, "count": int, "items": [...]}.

    Пустой список при building=True означает «ещё не проверяли», а не «всё чисто»."""
    schedules, building = merged_schedules(db)
    joint = _joint_ids(db)

    # Сначала собираем занятия по ресурсу внутри одного дня.
    buckets: dict[tuple[str, int, str, str], list[_Booking]] = {}
    labels: dict = {}                 #исходное написание значения — для показа админу
    for group, sched in schedules.items():
        for week, day, slot, lesson in _iter_slots(sched):
            subject = _norm(lesson.get("subject"))
            teacher = _norm(lesson.get("teacher"))
            room = _norm(lesson.get("room"))
            #Подпись занятия. Для преподавателя важно, ЧТО и ГДЕ он ведёт; для
            #аудитории — ЧТО и КТО в ней. Совпадение подписи означает, что это одна и
            #та же пара, просто на неё пришло несколько групп.
            for kind, value, raw, sig in (("teacher", teacher, lesson.get("teacher"), (subject, room)),
                                          ("room", room, lesson.get("room"), (subject, teacher))):
                if not value:
                    continue          #пустое поле ни с чем конфликтовать не может
                key = (kind, week, day, value)
                labels.setdefault(key, (raw or "").strip())
                buckets.setdefault(key, []).append(
                    _Booking(slot, group, (lesson.get("subject") or "").strip(), sig))

    items = []
    for key, bookings in buckets.items():
        kind, week, day, value = key
        conflicts: dict[int, set[_Booking]] = {}
        for first, second in _overlapping(bookings):
            if first.group == second.group:
                continue
            # Совместная пара имеет ту же подпись и то же время.
            if first.signature == second.signature and first.slot.same_time(second.slot):
                continue
            anchor = min(first.slot.number, second.slot.number)
            conflicts.setdefault(anchor, set()).update((first, second))
        for pair_no, affected in conflicts.items():
            mark_id = joint_mark_id(kind, week, day, pair_no, value)
            if mark_id not in joint:
                items.append({
                    "id": mark_id, "kind": kind, "value": labels[key],
                    "week": week, "day": day, "pair_no": pair_no,
                    "pair_numbers": sorted({entry.slot.number for entry in affected}),
                    "groups": sorted({entry.group for entry in affected}),
                    "subjects": sorted({entry.subject for entry in affected if entry.subject}),
                })

    items.sort(key=lambda c: (c["week"], _DAY_ORDER.get(c["day"], 9),
                              c["pair_no"], c["kind"], c["value"]))
    return {"building": building, "count": len(items), "items": items}


def slot_conflicts(db, editing_group: str, week, day: str, pair_no,
                   room: str = "", teacher: str = "", subject: str = "",
                   lesson_time: str = "") -> dict:
    """Накладки ОДНОГО слота против ДРУГИХ групп — для живой проверки при переносе пары.

    Редактор дёргает это сразу после drag-drop: черновик ещё не сохранён, поэтому
    проверяем ПРЕДЛОЖЕННЫЕ room/teacher/subject в целевом слоте против того, что у
    других групп уже стоит в это же время. Правило совпадает с find_conflicts: занятость
    аудитории/преподавателя считается накладкой, только если занятие РАЗНОЕ (иначе это
    общая пара — норма). Помеченные «совместными» слоты не считаем.

    building=True → полный снимок портала ещё собирается, проверка НЕполна (клиент
    обязан показать это иначе, чем «накладок нет»)."""
    schedules, building = merged_schedules(db)
    joint = _joint_ids(db)
    try:
        week, pair_no = int(week), int(pair_no)
    except (TypeError, ValueError):
        return {"building": building, "room": [], "teacher": []}

    room_n, teacher_n, subject_n = _norm(room), _norm(teacher), _norm(subject)
    proposed = _Slot(pair_no, _interval(lesson_time))
    room_hits, teacher_hits = [], []
    for g, sched in schedules.items():
        if g == editing_group:
            continue                          #сам с собой не конфликтует
        for w, d, slot, lesson in _iter_slots(sched):
            if w != week or d != day or not proposed.overlaps(slot):
                continue
            o_room, o_teacher = _norm(lesson.get("room")), _norm(lesson.get("teacher"))
            o_subject = _norm(lesson.get("subject"))
            same_lesson = o_subject == subject_n and proposed.same_time(slot)
            anchor = min(pair_no, slot.number)
            info = {"group": g, "subject": lesson.get("subject") or "",
                    "teacher": lesson.get("teacher") or "", "room": lesson.get("room") or ""}
            #Аудитория занята другим занятием: тот же кабинет, но пара не та же.
            if room_n and o_room == room_n and not (same_lesson and o_teacher == teacher_n):
                if joint_mark_id("room", week, day, anchor, room) not in joint:
                    room_hits.append(info)
            #Преподаватель ведёт в это же время другое занятие.
            if teacher_n and o_teacher == teacher_n and not (same_lesson and o_room == room_n):
                if joint_mark_id("teacher", week, day, anchor, teacher) not in joint:
                    teacher_hits.append(info)
    return {"building": building, "room": room_hits, "teacher": teacher_hits}


def free_rooms(db, editing_group: str, week, day: str, pair_no, lesson_time: str = "") -> dict:
    """Аудитории, свободные в этот слот, — подсказка при замене пары (21.10.2026).

    Предложение «оптимизатор замен» (паросочетания, CP-SAT) упирается в данные: у нас нет
    ни вместимости аудиторий, ни их оснащения, а преподаватель в редакторе ставится сам
    из назначения. Без этих ограничений задача сводится к разности множеств:
    свободные = все аудитории, встречающиеся в расписании колледжа, минус занятые в этот
    слот ДРУГИМИ группами (своя пара на этом месте аудиторию не занимает — её и правят).
    Совместные пары аудиторию тоже занимают: физически она не свободна.
    `building` — снимок портала ещё собирается, список неполон."""
    schedules, building = merged_schedules(db)
    try:
        week, pair_no = int(week), int(pair_no)
    except (TypeError, ValueError):
        return {"building": building, "rooms": []}
    seen: dict = {}
    busy: set = set()
    proposed = _Slot(pair_no, _interval(lesson_time))
    for g, sched in schedules.items():
        for w, d, slot, lesson in _iter_slots(sched):
            room = (lesson.get("room") or "").strip()
            if not room:
                continue
            seen.setdefault(_norm(room), room)
            if g != editing_group and w == week and d == day and proposed.overlaps(slot):
                busy.add(_norm(room))
    rooms = sorted((shown for n, shown in seen.items() if n not in busy), key=str.lower)
    return {"building": building, "rooms": rooms}

