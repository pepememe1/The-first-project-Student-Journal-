"""
test_schedule_parser.py — парсер расписания на СОХРАНЁННОЙ странице (без сети).

Фикстура tests/fixtures/group_K15_1.htm — реальная страница группы К15/1 с портала,
декодированная в UTF-8. Юнит-тесты от сети не зависят: проверяем разбор ячеек, дни,
обе недели и времена пар.
"""
import os

import pytest

from schedule import parse_group_page, parse_cell
from schedule.parser import list_college_groups
from schedule.model import WEEKDAYS

_FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "group_K15_1.htm")


def _load_fixture() -> str:
    with open(_FIXTURE, encoding="utf-8") as f:
        return f.read()


def test_parse_cell_full():
    """Полная ячейка: тип, предмет, преподаватель, аудитория."""
    ls = parse_cell("лек.Физика ШАГДУРОВА А.И.  а.0310", pair_no=2, time="10:45-12:20")
    assert ls is not None
    assert ls.kind == "лек"
    assert ls.subject == "Физика"
    assert ls.teacher == "ШАГДУРОВА А.И."
    assert ls.room == "0310"
    assert ls.pair_no == 2
    assert ls.raw == "лек.Физика ШАГДУРОВА А.И.  а.0310"


def test_parse_cell_empty():
    """Пустая клетка («_» или пробелы) → None (окно в расписании)."""
    assert parse_cell("_") is None
    assert parse_cell("   ") is None
    assert parse_cell("") is None


def test_parse_cell_subgroups():
    """Подгруппы: первый преподаватель/аудитория в основных полях, второй — в extra."""
    ls = parse_cell("пр.Иностранный язык РАДНАТАРОВА Н.В.  а.712и/д   КИМ С.В. - а.718а")
    assert ls is not None
    assert ls.subject == "Иностранный язык"
    assert ls.teacher == "РАДНАТАРОВА Н.В."
    assert ls.room == "712и/д"
    assert "КИМ" in ls.extra        # вторая подгруппа сохранена


def test_parse_cell_no_kind():
    """Физкультура идёт без префикса типа — разбор не должен падать, raw сохранён."""
    ls = parse_cell("Физическая культура ФКС 14  а.9-Спорт2")
    assert ls is not None
    assert "Физическая культура" in ls.raw
    assert ls.room == "9-Спорт2"


def test_parse_group_page_structure():
    """Страница группы: обе недели, дни недели, времена пар."""
    gs = parse_group_page(_load_fixture(), name="К15/1")
    assert gs.name == "К15/1"
    #обе недели присутствуют
    assert 1 in gs.weeks and 2 in gs.weeks
    #в каждой неделе есть дни из WEEKDAYS
    for wk in (1, 2):
        assert set(gs.weeks[wk].keys()).issubset(set(WEEKDAYS))
        assert gs.weeks[wk]                       # непусто
    #времена пар прочитаны (6 интервалов, начинаются с 09:00)
    assert len(gs.pair_times) == 6
    assert gs.pair_times[0].startswith("09:00")


def test_parse_group_page_known_lesson():
    """В понедельник недели I 2-я пара — лекция по физике (Шагдурова)."""
    gs = parse_group_page(_load_fixture(), name="К15/1")
    mon = gs.weeks[1].get("Пнд", [])
    phys = [l for l in mon if l.subject == "Физика"]
    assert phys, "Физика в понедельник не найдена"
    assert phys[0].teacher == "ШАГДУРОВА А.И."


def test_discipline_abbreviation_is_preserved_on_real_portal_page():
    group = parse_group_page(_load_fixture(), name="К15/1")
    lessons = [lesson for _, _, lesson in group.all_lessons() if "ОБЗР" in lesson.raw]
    assert len(lessons) == 2
    assert {(lesson.subject, lesson.teacher) for lesson in lessons} == {
        ("ОБЗР", "РИНЧИНОВА С.Б."),
    }


@pytest.mark.parametrize(("raw", "subject", "teacher", "room"), [
    ("лек.АФХД ИВАНОВА-ПЕТРОВА Л. Ф. а.101", "АФХД", "ИВАНОВА-ПЕТРОВА Л.Ф.", "101"),
    ("лек.Физика Е\u0308ЛКИН\u200bА.И. а.101", "Физика", "ЁЛКИН А.И.", "101"),
    ("лек.Физика Е\u00ad\u0308ЛКИН а.и. а.101", "Физика", "ЁЛКИН А.И.", "101"),
    ("лек.Физика КИМ С.В.- а.101", "Физика", "КИМ С.В.", "101"),
    ("пр.Физика им. ЛАНДАУ Л.Д. а.101", "Физика им. ЛАНДАУ Л.Д.", "", "101"),
    ("пр.Физика ИВАНОВ И.И., ПЕТРОВ П.П. а.101", "Физика", "", "101"),
    ("пр.Основы права. ИВАНОВ И.И. а. 101", "Основы права", "ИВАНОВ И.И.", "101"),
    ("пр.Физика а.101 КИМ С.В.", "Физика", "", "101"),
    ("лек.Технология разработки ПО а.101", "Технология разработки ПО", "", "101"),
])
def test_teacher_requires_a_complete_name_in_the_lesson_field(raw, subject, teacher, room):
    lesson = parse_cell(raw)
    assert lesson is not None
    assert (lesson.subject, lesson.teacher, lesson.room) == (subject, teacher, room)
    assert lesson.raw == raw


def test_group_subjects_collected():
    """Список предметов группы непустой и без мусорных пустых строк."""
    gs = parse_group_page(_load_fixture(), name="К15/1")
    subs = gs.subjects()
    assert "Физика" in subs
    assert "Математика" in subs
    assert all(s.strip() for s in subs)


def test_group_subjects_exclude_subgroup_tagged_rows():
    """§правка (живой баг родителя): фикстура реально содержит «Информатика- 1 п/г»/
    «Информатика- 2 п/г» (лабораторные, разбитые на подгруппы) — это не отдельные
    предметы, каталог не должен ими засоряться (метка снимается — strip_subgroup_tag).
    Сама «Информатика» без метки — из лекционных занятий той же фикстуры — остаётся
    в списке как обычно, и ни одна «- N п/г»-строка отдельным пунктом не всплывает."""
    gs = parse_group_page(_load_fixture(), name="К15/1")
    subs = gs.subjects()
    assert not any("п/г" in s for s in subs), subs
    assert "Информатика" in subs
    #А в самом расписании (не в каталоге предметов) пара с меткой подгруппы видна как
    #есть — нормализация только для агрегата subjects(), не для просмотра пар по дням.
    tagged = [ls for _, _, ls in gs.all_lessons() if "п/г" in (ls.subject or "")]
    assert tagged, "фикстура должна содержать хотя бы одну помеченную пару"


def test_group_subjects_keeps_subject_with_no_untagged_variant():
    """Живой баг на К74/1: «Иностр. язык в проф. коммуникации» на портале ведётся
    ТОЛЬКО парами по подгруппам — немеченой строки для него нет вовсе. Простое
    отбрасывание «- N п/г»-строк (первая версия фикса) убрало бы предмет из
    каталога целиком — ровно жалоба «не всех предметов хватает». Нормализация
    (снятие суффикса) обязана оставить канонический предмет в списке."""
    from schedule.model import GroupSchedule, Lesson

    gs = GroupSchedule(name="К74/1")
    gs.weeks[1] = {"Пнд": [
        Lesson(pair_no=1, kind="пр", subject="Иностр. язык в проф. коммуникации- 1 п/г",
               teacher="ИВАНОВА И.И.", room="101", raw="raw1"),
        Lesson(pair_no=2, kind="пр", subject="Иностр. язык в проф. коммуникации- 2 п/г",
               teacher="ПЕТРОВА П.П.", room="102", raw="raw2"),
    ]}
    subs = gs.subjects()
    assert "Иностр. язык в проф. коммуникации" in subs, subs
    assert not any("п/г" in s for s in subs), subs


def test_list_college_groups_filters_K():
    """Из индекса берём только группы на «К» (магистратура «М…» отброшена)."""
    html = (
        '<table><tr>'
        '<td><a href="1.htm">К15/1</a></td>'
        '<td><a href="69.htm">М215</a></td>'
        '<td><a href="2.htm">К25</a></td>'
        '</tr></table>'
    )
    groups = list_college_groups(html)
    names = [n for n, _ in groups]
    assert "К15/1" in names
    assert "К25" in names
    assert "М215" not in names


def test_build_snapshot_offline():
    """build_snapshot с подменённым fetch (без сети): группы, предметы, инверсия
    преподавателей и round-trip сериализации снимка."""
    from schedule.parser import build_snapshot
    from schedule.model import Snapshot

    index_html = '<table><tr><td><a href="1.htm">К15/1</a></td><td><a href="69.htm">М215</a></td></tr></table>'
    group_html = _load_fixture()

    def fake_fetch(url, timeout=20):
        return index_html if url.endswith("raspisan.htm") else group_html

    snap = build_snapshot(fetch=fake_fetch)
    assert "К15/1" in snap.groups            # колледж попал
    assert "М215" not in snap.groups         # магистратура отброшена
    assert "Физика" in snap.subjects
    #инверсия преподавателей: у Шагдуровой есть пара в К15/1
    assert any("ШАГДУРОВА" in t for t in snap.teachers())

    #сериализация туда-обратно не теряет структуру
    restored = Snapshot.from_dict(snap.to_dict())
    assert sorted(restored.groups) == sorted(snap.groups)
    assert restored.subjects == snap.subjects
    assert restored.teachers() == snap.teachers()
