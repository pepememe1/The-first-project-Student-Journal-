"""
teacher.py — Кабинет преподавателя (чтение): назначения, журнал, студенты, средние, сводка.

Часть пакета `routers/web` (разрезан в 3.6: один файл на 4288 строк правили
62 коммита за полгода — он и был главным источником конфликтов при
одновременной работе). Общий роутер и хелперы — в `_common.py`; порядок
регистрации маршрутов задаёт `__init__.py`.
"""
from ._common import *      # noqa: F401,F403 — общий router, модели, хелперы


# ПРЕПОДАВАТЕЛЬ ──────────────────────────────────────────────────────────────────
@router.get("/teacher/overview")
def teacher_overview(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require("teacher", user)
    cfg = W.load_config(db)
    ty, ts = W.current_term(cfg)
    #assignments — ЯВНОЕ назначение (группа,предмет), выставленное админом в «часы по
    #предмету». groups/subjects — плоские уникальные списки для мест, которым пары не
    #нужны (Вектор-подсказки и т.п.). ⚠️ ЭТО НЕ user.subjects: препод может числиться
    #мастером пяти предметов, но видеть только те группы, что ему реально назначили —
    #баг 3.3.1, когда «предмет есть у препода» ошибочно значило «видны все группы предмета».
    pairs = W.teacher_assignments(db, user.id, ty, ts)
    return {"name": W.display_name(user),
            "assignments": [{"group": g, "subject": s} for g, s in pairs],
            "groups": sorted({g for g, _s in pairs}),
            "subjects": sorted({s for _g, s in pairs}),
            "term": {"year": ty, "semester": ts}}


def _teacher_roster(db, user, group, subject, ty, ts):
    studs = W.students_in_group(db, group)

    sh_row = W.subject_hours_row(db, group, subject, ty, ts)
    split_info = None
    sub_map = {}
    if sh_row and sh_row.split:
        owned = W.teacher_owned_subgroups(sh_row, user.id)
        sub_map = W.group_student_subgroups(db, group, subject, ty, ts)
        #🔥 Студент, которого куратор ЕЩЁ НЕ РАСПИСАЛ по подгруппам, выпадал из ростера
        #ВООБЩЕ — включая режим «Совместно». Добавили человека в группу с раздельным
        #обучением, и в журнале он просто не появлялся: ни строки, ни следа, ни причины.
        #Преподаватель не мог даже узнать, что такой студент существует, — а это худший
        #вид дефекта: тихая пропажа человека из журнала.
        #Прежний довод («занятие ему не адресовано») верен только для преподавателя ОДНОЙ
        #подгруппы: показать ему чужого студента значит предложить поставить оценку не
        #своему. Поэтому ему отдаём ЧИСЛО нераспределённых, а ведущему ОБЕ — самих людей
        #(их подгруппа приедет как None, клиент пометит «не распределён»).
        unassigned = [s for s in studs if s.id not in sub_map]
        if owned != {1, 2}:
            only = next(iter(owned)) if owned else 0
            studs = [s for s in studs if sub_map.get(s.id) == only]
        split_info = {"owned_subgroups": sorted(owned), "unassigned": len(unassigned)}
    return studs, split_info, sub_map


@router.get("/teacher/journal")
def teacher_journal(group: str = Query(...), subject: str = Query(...),
                    year: str = Query(""), semester: int = Query(0),
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Журнал группы по одному предмету преподавателя: студенты × занятия × оценки.
    По умолчанию — текущий семестр; year+semester открывают архив.

    Раздельное обучение (§ролей, 3.6.1): если предмет отмечен `split`, и занятия, и
    ростер сужаются до подгрупп, которые РЕАЛЬНО ведёт этот преподаватель — «Совместно»
    (subgroup=0) видно всем, своя подгруппа — только её студентам/занятиям, чужая —
    не видна вовсе."""
    _require("teacher", user)
    cfg = W.load_config(db)
    ty, ts = _resolve_term(cfg, year, semester)
    _teacher_check_assignment(db, user, group, subject, ty, ts)
    tscale = W.teacher_scale(user)
    lessons = W.group_lessons(db, group, subject, year=ty, semester=ts)
    studs, split_info, sub_map = _teacher_roster(db, user, group, subject, ty, ts)
    if split_info:
        owned = split_info["owned_subgroups"]
        lessons = [lesson for lesson in lessons if not lesson.subgroup or lesson.subgroup in owned]
    #Ключи пересдач экзаменов (как в десктопе: <id>_retake, дальше — _retake_N по extra).
    retake_keys = []
    for l in lessons:
        if l.type == "Экзамен" and l.retake_date:
            retake_keys.append(l.id + "_retake")
            for n in range(2, 6):
                if (l.extra or {}).get(f"retake_date_{n}"):
                    retake_keys.append(f"{l.id}_retake_{n}")
    #🔑 Номер изменения КАЖДОЙ клетки, включая снятые оценки (исследование синка
    #W-13б). Телефон, поставивший оценку без сети, досылает её с номером, который видел:
    #иначе ранняя офлайн-правка молча затирала более позднюю — в том числе исправление
    #самого преподавателя с ПК. Снятые оценки тоже нужны: пустая клетка на экране — это
    #и «строки нет» (0), и надгробие со своим номером, и спутать их значит выдать
    #ложный конфликт при повторной простановке. Один запрос на весь журнал, а не на клетку.
    cell_keys = [l.id for l in lessons] + retake_keys
    from ...models import grade_id as _gk
    wanted = [_gk(s.id, k) for s in studs for k in cell_keys]
    seq_of = {}
    for i in range(0, len(wanted), 500):
        seq_of.update(dict(db.query(Grade.id, Grade.change_seq)
                             .filter(Grade.id.in_(wanted[i:i + 500])).all()))
    rows = []
    for s in studs:
        #`student_id` разводит полных тёзок (J08): без него у двух «Ивановых Иванов» в
        #одной группе выборка по ФИО отдавала обоим оценки обоих.
        recs = W.student_records(db, s.surname, s.name, group, student_id=s.id)
        grades = {l.id: recs.get(l.id, "") for l in lessons}
        grades.update({k: recs.get(k, "") for k in retake_keys})
        rows.append({"surname": s.surname, "name": s.name,
                     #Неизменяемый адрес строки: клиент везёт его при записи оценки,
                     #иначе сервер вынужден угадывать по ФИО (J08).
                     "student_id": s.id, "grades": grades,
                     "seqs": {k: int(seq_of.get(_gk(s.id, k)) or 0) for k in cell_keys},
                     "average": W.average(lessons, recs, cfg, scale=tscale),
                     #Своя подгруппа (§ролей, 3.6.1) — None у обычного предмета/студента,
                     #которого куратор ещё не расставил. Клиент по ней гасит ячейки чужой
                     #подгруппы (пары этого столбца этот студент не мог посещать).
                     "subgroup": sub_map.get(s.id) if split_info else None})
    return {
        "group": group, "subject": subject, "term": {"year": ty, "semester": ts},
        #Шкала ЭТОГО преподавателя (§ролей, 3.3.1) — клиент строит из неё варианты
        #ввода оценки (grading.SCALES[scale]["values"] / scale_values(scale)).
        "scale": tscale, "scale_values": list(W.grading.scale_values(tscale)),
        "lessons": [{"id": l.id, "type": l.type, "number": l.number,
                     "topic": l.topic, "date": l.date, "hour": l.hour,
                     "retake_date": l.retake_date, "extra": l.extra or {},
                     "subgroup": l.subgroup or 0}
                    for l in lessons],
        "students": rows,
        #Параметры методики, по которым сложен средний балл. Нужны МОБИЛЬНОМУ клиенту:
        #без сети он пересчитывает средний сам (тем же портом grading.py, закреплённым
        #общим контрактом), иначе преподаватель выставляет оценки, а колонка не шевелится.
        #Без этих трёх чисел пересчёт шёл бы по умолчаниям и разошёлся бы с сервером у
        #любого колледжа, который методику правил. Не ПДн: это правила подсчёта, они и так
        #показываются студенту текстом в его журнале.
        "methodology_cfg": {k: W.grading.avg_config(cfg)[k]
                            for k in ("avg_absence_weight", "avg_count_absence",
                                      "avg_include_exam")},
        #«Пройдено X из Y часов» — считается из тех же занятий, отдельный запрос не нужен.
        "hours": W.hours_progress(db, group, subject, lessons, ty, ts),
        #Раздельное обучение (§ролей, 3.6.1) — None у обычного предмета (клиент не рисует
        #кнопки подгрупп вовсе); owned_subgroups — какие подгруппы реально ведёт ЭТОТ
        #преподаватель ({1}, {2} или [1,2] — «Совместно» доступно только последнему).
        "split": split_info,
    }


@router.get("/teacher/students")
def teacher_students(group: str = Query(...),
                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Студенты группы со средним по предметам преподавателя (в этой группе).

    С 3.6 к каждому студенту прикладывается РИСК ОТЧИСЛЕНИЯ (`dropout_risk.py`) —
    преподаватель обязан видеть в своём списке тех, кто реально на грани. Риск считается
    ТОЛЬКО по предметам этого преподавателя в этой группе: судить по чужим он всё равно
    не вправе, а показать ему цифру, собранную из невидимых для него данных, значит
    показать необъяснимое число. Целостную картину по всем предметам видит куратор
    (`/curator/risk`)."""
    _require("teacher", user)
    cfg = W.load_config(db)
    ty, ts = W.current_term(cfg)
    #Средний считаем только по НАЗНАЧЕННЫМ этому преподу в ЭТОЙ группе предметам —
    #не по всем его предметам вообще (см. teacher_assignments).
    subjects = {s for g, s in W.teacher_assignments(db, user.id, ty, ts) if g == group}
    if not subjects:
        raise HTTPException(status_code=403, detail="Эта группа вам не назначена")
    #Только ТЕКУЩИЙ термин — иначе повторяющийся предмет (напр. «Физическая культура»)
    #тянул бы средний/риск из прошлых курсов той же группы.
    lessons = W.current_term_lessons(
        db, group, [l for l in W.group_lessons(db, group) if l.subject in subjects], cfg)
    tscale = W.teacher_scale(user)
    out = []
    #Общее для всех студентов группы — один раз на проход (см. `webdata.lesson_scale_map`).
    allowed = W.group_lesson_ids(db, group)
    scale_cache: dict = {}
    for s in W.students_in_group(db, group):
        recs = W.student_records(db, s.surname, s.name, group, allowed_lesson_ids=allowed,
                                 student_id=s.id)
        risk = W.dropout_risk_for_student(db, s.surname, s.name, group,
                                          cfg=cfg, lessons=lessons, records=recs,
                                          student_id=s.id, scale_cache=scale_cache)
        out.append({"surname": s.surname, "name": s.name,
                    "average": W.average(lessons, recs, cfg, scale=tscale),
                    #Ниже порога видимости риска нет вовсе — отдаём null, чтобы клиент
                    #не решал этот вопрос второй раз своим порогом.
                    "risk": risk if risk["visible"] else None})
    return {"group": group, "students": out}


@router.get("/teacher/stats")
def teacher_stats(group: str = Query(...), subject: str = Query(...),
                  year: str = Query(""), semester: int = Query(0),
                  user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Средний по группе за предмет преподавателя (по умолчанию — текущий семестр)."""
    _require("teacher", user)
    cfg = W.load_config(db)
    ty, ts = _resolve_term(cfg, year, semester)
    _teacher_check_assignment(db, user, group, subject, ty, ts)
    lessons = W.group_lessons(db, group, subject, year=ty, semester=ts)
    studs = W.students_in_group(db, group)
    tscale = W.teacher_scale(user)
    vals = [W.average(lessons, W.student_records(db, s.surname, s.name, group, student_id=s.id), cfg, scale=tscale)
            for s in studs]
    vals = [v for v in vals if v > 0]
    group_avg = W.grading.group_average(vals)
    return {"group": group, "subject": subject, "term": {"year": ty, "semester": ts},
            "students": len(studs), "group_average": group_avg, "lessons": len(lessons)}


@router.get("/teacher/subjects-overview")
def teacher_subjects_overview(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Диаграммы вкладки «ИИ Помощник» (3.6.1): общая категоризация студентов
    (отличники/хорошисты/успевающие/неуспевающие) по ВСЕЙ нагрузке преподавателя +
    та же категоризация ПО КАЖДОМУ ПРЕДМЕТУ (агрегат по всем его группам). Второй
    уровень (по группам внутри предмета) — GET /teacher/subjects-overview/groups."""
    _require("teacher", user)
    cfg = W.load_config(db)
    ty, ts = W.current_term(cfg)
    return W.teacher_subjects_overview(db, user, ty, ts)


@router.get("/teacher/subjects-overview/groups")
def teacher_subjects_overview_groups(subject: str = Query(...),
                                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Drill-down по предмету: категоризация ОТДЕЛЬНО по каждой группе, где
    преподаватель ведёт этот предмет (§/teacher/subjects-overview)."""
    _require("teacher", user)
    cfg = W.load_config(db)
    ty, ts = W.current_term(cfg)
    return W.teacher_subject_groups(db, user, ty, ts, subject)


@router.get("/teacher/summary")
def teacher_summary(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Сводка преподавателя для вкладки «ИИ Помощник» (3.6): его группы, в каждой —
    его предметы со средним, плюс сколько студентов в зоне риска.

    ОДИН запрос вместо N. Раньше такую картину можно было собрать только перебором
    `/teacher/stats` по каждой паре (группа, предмет) — на пяти группах это полтора
    десятка запросов при открытии страницы, причём каждый заново поднимал бы одни и те
    же занятия и ведомости из базы. Здесь занятия и записи студентов читаются по РАЗУ
    на группу и переиспользуются и для средних, и для риска."""
    _require("teacher", user)
    cfg = W.load_config(db)
    ty, ts = W.current_term(cfg)
    tscale = W.teacher_scale(user)
    pairs = W.teacher_assignments(db, user.id, ty, ts)

    by_group: dict[str, set] = {}
    for g, s in pairs:
        by_group.setdefault(g, set()).add(s)

    groups = []
    scale_cache: dict = {}             #назначения семестра — раз на все группы и студентов
    for group in sorted(by_group):
        subjects = by_group[group]
        #Только ТЕКУЩИЙ термин — иначе повторяющийся предмет (напр. «Физическая культура»)
        #тянул бы средний/риск из прошлых курсов той же группы в «сейчас».
        lessons = W.current_term_lessons(
            db, group, [l for l in W.group_lessons(db, group) if l.subject in subjects], cfg)
        studs = W.students_in_group(db, group)
        allowed = W.group_lesson_ids(db, group)
        recs = {s.id: W.student_records(db, s.surname, s.name, group,
                                        allowed_lesson_ids=allowed, student_id=s.id) for s in studs}

        subj_rows = []
        for subject in sorted(subjects):
            sl = [l for l in lessons if l.subject == subject]
            vals = [v for v in (W.average(sl, recs[s.id], cfg, scale=tscale) for s in studs) if v > 0]
            subj_rows.append({
                "subject": subject,
                "average": W.grading.group_average(vals),
                #«По скольким студентам посчитано» — средний по трём из двадцати пяти и
                #по всем двадцати пяти выглядит одинаково, а значит разное.
                "graded_students": len(vals),
                "lessons": len(sl),
            })

        all_vals = [v for v in (W.average(lessons, recs[s.id], cfg, scale=tscale) for s in studs) if v > 0]
        at_risk = 0
        for s in studs:
            r = W.dropout_risk_for_student(db, s.surname, s.name, group,
                                           cfg=cfg, lessons=lessons, records=recs[s.id],
                                           student_id=s.id, scale_cache=scale_cache)
            if W.counts_as_at_risk(r):
                at_risk += 1
        groups.append({"group": group, "students": len(studs),
                       "average": W.grading.group_average(all_vals),
                       "at_risk": at_risk, "subjects": subj_rows})

    #Куратор (§role — teacher с непустым curated_groups) видит ЕЩЁ и курируемые группы,
    #но СО ВСЕМИ их предметами (не только своими) — живой отзыв: «курируемые группы со
    #всеми предметами» не показывались вовсе, панель знала только про explicit-назначения.
    #Та же форма ответа, что у groups[] выше, — TeacherOverview.vue рисует вторым разделом.
    curator_groups = W.curator_summary_groups(db, user, ty, ts) if user.curated_groups else []

    return {"term": {"year": ty, "semester": ts}, "groups": groups,
            "subjects": sorted({s for _g, s in pairs}), "curator_groups": curator_groups}


# ── Смена шкалы оценивания с переводом оценок (01.10.2026) ─────────────────────────
# Правила перевода — grading.convert_scale_value, что именно переводится и почему —
# шапка server/app/scale_conversion.py. Две ручки, а не одна: человек обязан увидеть, что
# станет с его журналом, ДО того, как оно станет, — и выбрать в спорных случаях.

def _scale_from(payload: dict) -> str:
    scale = str((payload or {}).get("scale") or "").strip()
    if scale not in W.grading.SCALES:
        raise HTTPException(status_code=400, detail="Неизвестная шкала оценивания")
    return scale


@router.post("/teacher/grading-scale/preview")
def teacher_grading_scale_preview(payload: dict = Body(...),
                                  user: User = Depends(get_current_user),
                                  db: Session = Depends(get_db)):
    """Что станет с поставленными оценками при смене шкалы. Ничего не меняет."""
    _require("teacher", user)
    from ... import scale_conversion as SC
    return SC.public(SC.plan(db, user, _scale_from(payload)))


@router.post("/teacher/grading-scale")
def teacher_grading_scale_apply(payload: dict = Body(...),
                                user: User = Depends(get_current_user),
                                db: Session = Depends(get_db)):
    """Сменить шкалу и перевести оценки; `choices` — {id оценки: вариант} для спорных."""
    _require("teacher", user)
    from ... import scale_conversion as SC
    raw = payload.get("choices")
    choices = raw if isinstance(raw, dict) else {}
    return SC.apply(db, user, _scale_from(payload), {str(k): str(v) for k, v in choices.items()})
