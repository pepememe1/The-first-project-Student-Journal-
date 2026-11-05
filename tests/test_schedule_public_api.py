"""
test_schedule_public_api.py — пакет schedule отдаёт всё, что обещает.

Функция может лежать в модуле, но не быть реэкспортирована в schedule/__init__.py — и
вызов вида `sched.build_snapshot(...)` падает AttributeError только в рантайме. Так и
случилось однажды: экран валился на входе при зелёных юнит-тестах, потому что они
импортировали функции из модуля напрямую, а вызывающий шёл через пакет.
"""
import schedule as sched


def test_all_matches_reality():
    """__all__ не должен обещать того, чего нет: он документация для читателя."""
    missing = [n for n in sched.__all__ if not hasattr(sched, n)]
    assert missing == [], f"в __all__ перечислено, но отсутствует: {missing}"
