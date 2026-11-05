"""
schedule/ — разбор расписания колледжа ВСГУТУ с публичного portal.esstu.ru.

Пакет держит модель (model.py) и парсер (parser.py) на чистом stdlib; их переиспользует
сервер (`server/app/schedule_web.py` — кэш снимка, чётность недели, правки администратора).
Категории (CATEGORIES) — четыре раздела портала; журнал и оценки есть только у «Колледжа»
(DEFAULT_CATEGORY).

Клиентский слой прежнего Qt-экрана (локальный кэш, правки, напоминания, сверка накладок)
перенесён в archive/schedule/ 30.10.2026: программа берёт расписание у своего локального
сервера, вызывающих у слоя не было.
"""
from .model import Lesson, GroupSchedule, Snapshot, WEEKDAYS, DEFAULT_PAIR_TIMES
from .parser import (
    build_snapshot, parse_group_page, parse_group_page_dated, parse_cell,
    list_college_groups, list_category_groups, fetch_text,
    CATEGORIES, DEFAULT_CATEGORY,
)

__all__ = [
    "Lesson", "GroupSchedule", "Snapshot", "WEEKDAYS", "DEFAULT_PAIR_TIMES",
    "build_snapshot", "parse_group_page", "parse_group_page_dated", "parse_cell",
    "list_college_groups", "list_category_groups", "fetch_text",
    "CATEGORIES", "DEFAULT_CATEGORY",
]
