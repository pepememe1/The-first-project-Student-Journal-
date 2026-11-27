"""Часы колледжа — ЕДИНСТВЕННАЯ дверь к вопросам «который час» и «какое сегодня число».

Колледж — в Улан-Удэ, это UTC+8 круглый год (летнего времени в России нет с 2014 года).
Машина же живёт там, где её поставили: боевой VPS — по Москве (UTC+3, проверено
15.10.2026), CI — по UTC, ПК разработчика и компьютеры колледжа — по Иркутску.
`date.today()` и `datetime.now()` отвечают по поясу МАШИНЫ.

Звать часы машины ради ДАТЫ или ВРЕМЕНИ СУТОК нельзя: пока «время колледжа» было задано
шестью способами (до 15.10.2026), с 00:00 до 05:00 по Улан-Удэ сервер жил во «вчера» при
зелёных тестах. Держит `tests/test_college_clock.py` (свойство по всему серверу и общим
модулям).

⚠️ Смещение ФИКСИРОВАННОЕ, а не `zoneinfo`: на Windows базы поясов нет без пакета
`tzdata`, а программа колледжа работает именно там. Перехода на летнее время у Иркутска
нет, поэтому фиксированное смещение точно, а не приблизительно.

⚠️ Настройки пояса НЕТ намеренно. Клиент (`web/src/utils/collegeTime.js`) держит то же
число, и настройка, которой следует только сервер, развела бы сайт и сервер молча. Обе
половины сверяет `web/tests/collegeTime.test.mjs`, читая число прямо из этого файла.

⚠️ ХРАНИТЬ — по-прежнему UTC. Метки `created_at`/`updated_at`, LWW, курсоры синка, сроки
токенов — всё это моменты времени, а не «день колледжа», и сравниваются они строками ISO
в UTC. Этот модуль — про КАЛЕНДАРЬ и ЦИФЕРБЛАТ: какое сегодня число, какой день недели,
сколько на часах у людей в колледже.

Модуль — чистый stdlib: его импортируют и сервер, и десктоп (как `grading.py`).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

#Улан-Удэ. Число повторено в `web/src/utils/collegeTime.js` — сверяет тест.
UTC_OFFSET_H = 8

#Имя пояса для внешних служб, которые его спрашивают (метеосервис). Смещение выше —
#правда для расчётов; имя — только подпись для чужого API.
TZ_NAME = "Asia/Irkutsk"

TZ = timezone(timedelta(hours=UTC_OFFSET_H), TZ_NAME)


def _utcnow() -> datetime:
    """Настоящее «сейчас». Отдельной функцией — чтобы тест мог подставить момент
    (`monkeypatch.setattr(college_clock, "_utcnow", …)`) и проверить смену суток в
    полночь по Улан-Удэ, не дожидаясь её."""
    return datetime.now(timezone.utc)


def now() -> datetime:
    """Сейчас на часах колледжа (aware, UTC+8)."""
    return _utcnow().astimezone(TZ)


def today() -> date:
    """Сегодняшнее число в колледже — не на машине, где крутится код."""
    return now().date()


def in_class_hours(at: datetime | None = None) -> bool:
    """Пары с понедельника по субботу, с 08:30 до 18:30 по часам колледжа."""
    current = now() if at is None else at
    if current.tzinfo is not None:
        current = current.astimezone(TZ)
    return current.weekday() < 6 and (8, 30) <= (current.hour, current.minute) < (18, 30)


def can_start_maintenance(at: datetime | None = None) -> bool:
    """Не начинать обслуживающую операцию, когда до начала пар меньше часа."""
    current = now() if at is None else at
    return not (in_class_hours(current) or in_class_hours(current + timedelta(hours=1)))


def local(moment: datetime) -> datetime:
    """Момент времени — на часах колледжа. Наивное значение считается UTC: так в базе
    хранятся все метки, а угадывать пояс машины — ровно то, от чего модуль лечит."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(TZ)


def local_from_iso(iso: str) -> datetime | None:
    """Метка ISO из базы → время колледжа. Неразборчивое — None, а не «сейчас»: битая
    дата это «не знаем», и подставлять сегодняшнюю значило бы выдумать факт."""
    try:
        return local(datetime.fromisoformat((iso or "").strip().replace("Z", "+00:00")))
    except (ValueError, TypeError):
        return None


def ddmmyyyy(day: date | None = None) -> str:
    """Дата в формате журнала «ДД.ММ.ГГГГ» (так хранятся даты занятий)."""
    return (day or today()).strftime("%d.%m.%Y")


def stamp(fmt: str = "%d.%m.%Y %H:%M") -> str:
    """«Сейчас» строкой для людей — подписи «Выгружено …» в документах и подобное."""
    return now().strftime(fmt)


if __name__ == "__main__":
    #ExecCondition и скрипт CI используют один и тот же календарь.
    raise SystemExit(0 if can_start_maintenance() else 1)
