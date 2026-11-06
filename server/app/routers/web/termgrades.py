"""
termgrades.py — Итоговые оценки за семестр и ведомости промежуточной аттестации.

Часть пакета `routers/web` (разрезан в 3.6: один файл на 4288 строк правили
62 коммита за полгода — он и был главным источником конфликтов при
одновременной работе). Общий роутер и хелперы — в `_common.py`; порядок
регистрации маршрутов задаёт `__init__.py`.
"""
from ._common import *      # noqa: F401,F403 — общий router, модели, хелперы


# ИТОГОВЫЕ ОЦЕНКИ ЗА СЕМЕСТР + ВЕДОМОСТИ (промежуточная аттестация) ────────────────
def _term_grade_id(student_id, subject, year, semester):
    """ЭТАП 3: ключ считает models.term_grade_id — единый на обе платформы. Раньше
    формат собирался тут строкой из ФИО, и любое расхождение с десктопом плодило дубли."""
    from ...models import term_grade_id
    return term_grade_id(student_id, subject, year, semester)


@router.post("/teacher/term-grade")
def teacher_set_term_grade(payload: dict = Body(...),
                           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Преподаватель выставляет ИТОГОВУЮ оценку за семестр по СВОЕМУ предмету (текущий
    термин). Пустая = снять. Форма контроля (зачёт/экзамен/диффзачёт) — опционально."""
    _require("teacher", user)
    surname = (payload.get("surname") or "").strip()
    name = (payload.get("name") or "").strip()
    subject = (payload.get("subject") or "").strip()
    group = (payload.get("group") or "").strip()
    grade = (payload.get("grade") or "").strip()
    form = (payload.get("form") or "").strip()
    if not (surname and name and subject and group):
        raise HTTPException(status_code=400, detail="Нужны surname, name, subject, group")
    #🔒 ИТОГОВАЯ ПРОВЕРЯЕТСЯ ТЕМ ЖЕ ПРАВИЛОМ, ЧТО И ОБЫЧНАЯ ОЦЕНКА (находка J09).
    #Здесь стоял только `strip()`, то есть прямой запрос записывал в зачётку любую
    #непустую строку — и она не просто отображалась: наличие итоговой ЗАПИРАЕТ текущие
    #оценки по предмету (`_ensure_term_open`). Строкой-мусором закрывался семестр.
    #Выпадающий список на экране проверкой не является: тот же запрос уходит из
    #десктопа, из офлайн-очереди и голосом. Правило одно на продукт — `grading.py`.
    #⚠️ Пустая строка допустима намеренно: это СНЯТИЕ итоговой, то есть та самая дверь
    #наружу, без которой опечатка в оценке стала бы неисправимой.
    if not W.grading.is_allowed_value(grade):
        raise HTTPException(status_code=400, detail="Недопустимое значение итоговой оценки")
    #⚠️ Тот же J10, и здесь цена выше, чем у занятия: итоговая ЗАПИРАЕТ текущие оценки
    #по предмету. Уехав из первого семестра во второй, она закрывает период, который
    #человек и не думал закрывать, — а снять замок сможет только тот, кто догадается,
    #что дело в итоговой.
    cfg = W.load_config(db)
    _require_intended_term(cfg, payload)
    ty, ts = W.current_term(cfg)
    _teacher_check_assignment(db, user, group, subject, ty, ts)
    #Тот же адресат, что у текущей оценки (J08): по id, а при полных тёзках без id —
    #честный отказ вместо «первого найденного».
    stud = _resolve_student(db, group, surname, name, payload)
    gid = _term_grade_id(stud.id, subject, ty, ts)
    now = _now_iso()
    row = db.get(TermGrade, gid)
    base_version = "" if row is None else (row.updated_at or "")
    base_seq = _seq_of(row)
    row = _ensure_base_version(
        db, payload, TermGrade, gid, row,
        differs=lambda r: ((r.grade or "") != grade or bool(r.deleted) != (grade == "")
                           or (bool(form) and (r.form or "") != form)),
        kind="term_grade",
        server_view=lambda r: {"grade": "" if r.deleted else (r.grade or ""),
                               "form": r.form or "", "deleted": bool(r.deleted)})
    if row is None:
        row = TermGrade(id=gid, student_f=surname, student_n=name, subject=subject,
                        year=ty, semester=ts)
        db.add(row)
    row.grade = grade
    if form:
        row.form = form
    row.updated_at = now
    row.deleted = (grade == "")
    row.student_id = stud.id        #этап 1 миграции — см. /web/teacher/grade
    db.commit()
    #change_seq моделям синка добавляет цикл в models.py — в объявлении класса его не видно.
    #Обращение прямое, а не getattr с умолчанием: пропавшая колонка должна падать, а не давать 0.
    new_seq = int(row.change_seq or 0)  # type: ignore[union-attr]
    audit.log(db, actor=user.login, role=user.role, action="term_grade.set",
              target=f"{surname} {name}", detail=f"{subject} · {ty}·{ts} = {grade}")
    #Период — в ответе (W-08, как у создания занятия): очередь программы досылает его
    #на бой, и `_require_intended_term` там отличит «поставлено в декабре» от «сейчас».
    return {"ok": True, "id": gid, "grade": grade, "updated_at": now,
            "year": ty, "semester": ts, "base_updated_at": base_version,
            "change_seq": new_seq, "base_seq": base_seq}


@router.get("/teacher/term-grades")
def teacher_term_grades(group: str = Query(...), subject: str = Query(...),
                        year: str = Query(""), semester: int = Query(0),
                        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Итоговые оценки группы по предмету за термин: {«surname|name»: {grade, form}}."""
    _require("teacher", user)
    ty, ts = _resolve_term(W.load_config(db), year, semester)
    _teacher_check_assignment(db, user, group, subject, ty, ts)
    rows = db.query(TermGrade).filter(
        TermGrade.subject == subject, TermGrade.year == ty,
        TermGrade.semester == ts, TermGrade.deleted == False).all()  # noqa: E712
    out = {f"{r.student_f}|{r.student_n}": {"grade": r.grade, "form": r.form} for r in rows}
    #🔑 ВТОРОЙ ключ — по неизменяемому id (J08). Ключ по ФИО у полных тёзок в группе
    #один на двоих: в ведомости обоим показывалась итоговая одного из них. Старый ключ
    #ОСТАВЛЕН намеренно — по нему читают прежние сборки, и молча сменить форму ответа
    #значило бы сломать их ради правки, которая их не касается.
    by_id = {(r.student_id or ""): {"grade": r.grade, "form": r.form}
             for r in rows if (r.student_id or "")}
    return {"group": group, "subject": subject, "term": {"year": ty, "semester": ts},
            "grades": out, "grades_by_id": by_id}


#Единый ответ-файл для xlsx/docx (Content-Disposition + правильный media-type).


@router.get("/teacher/vedomost")
def teacher_vedomost(group: str = Query(...), subject: str = Query(...),
                     form: str = Query(""), fmt: str = Query("xlsx"),
                     year: str = Query(""), semester: int = Query(0),
                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Экзаменационно-зачётная ведомость (fmt=xlsx|docx): студенты + итоговая оценка +
    форма + дата + строка подписи. Единый стиль TNR 14, ч/б. Итоговые — из TermGrade."""
    _require("teacher", user)
    ty, ts = _resolve_term(W.load_config(db), year, semester)
    _teacher_check_assignment(db, user, group, subject, ty, ts)
    tg = {f"{r.student_f}|{r.student_n}": r for r in db.query(TermGrade).filter(
        TermGrade.subject == subject, TermGrade.year == ty,
        TermGrade.semester == ts, TermGrade.deleted == False).all()}  # noqa: E712
    rows = []
    for s in W.students_in_group(db, group):
        r = tg.get(f"{s.surname}|{s.name}")
        rows.append({"surname": s.surname, "name": s.name,
                     "patronymic": W.patronymic_of(s), "grade": (r.grade if r else "")})
    term = {"year": ty, "semester": ts}
    teacher = W.display_name(user)
    if fmt == "docx":
        from ... import docx_export
        data = docx_export.build_vedomost_docx(group, subject, term, form, rows, teacher=teacher)
    else:
        from ... import xlsx_export
        data = xlsx_export.build_vedomost_xlsx(group, subject, term, form, rows, teacher=teacher)
    return _file_response(data, f"Ведомость_{group}_{subject}_{ty}_{ts}", fmt)
