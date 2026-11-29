from datetime import date
from types import SimpleNamespace

import pytest

from app.routers.web import vector
from schedule.model import Lesson, Snapshot


def test_personal_teacher_schedule_uses_own_lessons_and_target_week(monkeypatch):
    teacher = SimpleNamespace(full_name="Михайлов Сергей Андреевич", surname="", name="")
    snapshot = Snapshot(teacher_index={
        "МИХАЙЛОВ С.А.": {
            1: {"Пнд": [{"group": "К55", "lesson": Lesson(pair_no=1, subject="Другое")}]},
            2: {"Пнд": [{"group": "К99/1", "lesson": Lesson(pair_no=2, subject="Математика")}]},
        },
    })
    def full_state(category):
        assert category == "college"
        return snapshot, False

    monkeypatch.setattr(vector.schedule_web, "full_state", full_state)
    monkeypatch.setattr(vector, "_today", lambda: date(2026, 11, 28))

    def parity(target):
        assert target == date(2026, 11, 30)
        return 2

    monkeypatch.setattr(vector.schedule_web, "current_week_parity", parity)
    result = vector._teacher_facts(
        "Какие у меня пары в понедельник?",
        {"intent": "schedule", "group": "", "surname": "", "subject": "", "day": 0},
        teacher, None, {}, "",
    )

    assert result["facts"]["count"] == 1
    assert "К99/1" in result["text"]
    assert "Математика" in result["text"]
    assert "К55" not in result["text"]
    assert "портальному расписанию колледжа" in result["text"]


def test_group_schedule_question_keeps_the_named_group(monkeypatch):
    monkeypatch.setattr(vector, "_schedule_answer", lambda db, group, msg, day: (group, {}))
    result = vector._teacher_facts(
        "Какие пары у группы К55 завтра?",
        {"intent": "schedule", "group": "К55", "surname": "", "subject": "", "day": "tomorrow"},
        SimpleNamespace(), None, {}, "",
    )
    assert result["text"] == "К55"


@pytest.mark.parametrize("question", [
    "Как вводить оценки с клавиатуры в журнале?",
    "Какими клавишами перейти по клеткам?",
    "Что делает Ctrl+P в журнале?",
    "What keyboard shortcuts work in the gradebook?",
    "成绩单有哪些键盘快捷键？",
])
def test_vector_explains_journal_keyboard_without_llm(question):
    result = vector._vector_facts(question, SimpleNamespace(role="teacher"), None, {})
    assert result["intent"] == "journal_keyboard"
    assert result["no_voice"]
    assert "Shift+Enter" in result["text"]
    assert "Ctrl+P" in result["text"]
