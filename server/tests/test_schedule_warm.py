"""
test_schedule_warm.py — schedule_web.warm() (§3.5.5, живой баг).

Раньше warm() без аргумента грел ТОЛЬКО колледж (оба вызывающих места — старт сервера
и вход преподавателя — звали warm() без category) — первый же заход в «Расписание
преподавателя» для бакалавриата/заочного стартовал холодную сборку (~70с на живых
данных) ровно в момент, когда человек уже смотрит на пустой список. Проверяем БЕЗ
сети: подменяем full_state и смотрим, какие категории он реально получил.
"""
from threading import Event, Thread
from types import SimpleNamespace

from app import schedule_web
from schedule import parser as P


def test_warm_without_category_warms_all_categories(monkeypatch):
    seen = []
    monkeypatch.setattr(schedule_web, "full_state", lambda category="": seen.append(category))
    schedule_web.warm()
    assert set(seen) == set(P.CATEGORIES)


def test_warm_with_explicit_category_warms_only_that_one(monkeypatch):
    seen = []
    monkeypatch.setattr(schedule_web, "full_state", lambda category="": seen.append(category))
    schedule_web.warm("bakalavriat")
    assert seen == ["bakalavriat"]


def test_invalidated_full_builder_cannot_publish_into_the_new_entry(monkeypatch):
    old_started, release_old, new_started, release_new = (Event() for _ in range(4))
    workers = []
    new_snapshot = object()

    def build_snapshot(*, category):
        if not old_started.is_set():
            old_started.set()
            release_old.wait(5)
            return object()
        new_started.set()
        release_new.wait(5)
        return new_snapshot

    def start_thread(**kwargs):
        thread = Thread(**kwargs)
        workers.append(thread)
        return thread

    monkeypatch.setattr(schedule_web, "_parser", lambda: SimpleNamespace(build_snapshot=build_snapshot))
    monkeypatch.setattr(schedule_web, "threading", SimpleNamespace(Thread=start_thread))
    for field in ("_index", "_groups", "_full"):
        monkeypatch.setattr(schedule_web, field, {})
    monkeypatch.setattr(schedule_web, "_disk", None)
    try:
        assert schedule_web.full_state("college") == (None, True)
        assert old_started.wait(5)
        schedule_web.invalidate_all()
        assert schedule_web.full_state("college") == (None, True)
        assert new_started.wait(5)
        release_old.set()
        workers[0].join(5)
        assert not workers[0].is_alive()
        assert schedule_web.full_state("college") == (None, True)
        release_new.set()
        workers[1].join(5)
        assert not workers[1].is_alive()
        assert schedule_web.full_state("college") == (new_snapshot, False)
    finally:
        release_old.set()
        release_new.set()
        for worker in workers:
            worker.join(5)


def test_a_slow_group_fetch_cannot_replace_a_newer_forced_refresh(monkeypatch):
    old_started, release_old = Event(), Event()
    calls = []

    def fetch_text(_url):
        calls.append(_url)
        if len(calls) == 1:
            old_started.set()
            release_old.wait(5)
            return "старый снимок"
        return "свежий снимок"

    parser = SimpleNamespace(
        CATEGORIES={"college": {"dated": False}},
        category_group_url=lambda category, href: href,
        fetch_text=fetch_text,
        parse_group_page=lambda html, **kwargs: SimpleNamespace(to_dict=lambda: {"data": html}),
    )
    monkeypatch.setattr(schedule_web, "_parser", lambda: parser)
    monkeypatch.setattr(schedule_web, "_load_index", lambda *args, **kwargs: [])
    monkeypatch.setattr(schedule_web, "_href_for", lambda *args: "fixture")
    monkeypatch.setattr(schedule_web, "_groups", {})
    monkeypatch.setattr(schedule_web, "_disk", None)
    worker = Thread(target=schedule_web.get_group, args=("К01", "college"))
    worker.start()
    try:
        assert old_started.wait(5)
        assert schedule_web.get_group("К01", "college", force=True) == {"data": "свежий снимок"}
    finally:
        release_old.set()
        worker.join(5)
    assert not worker.is_alive()
    assert schedule_web.get_group("К01", "college") == {"data": "свежий снимок"}
