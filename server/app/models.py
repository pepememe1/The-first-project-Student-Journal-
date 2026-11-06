"""
models.py — Таблицы БД (SQLAlchemy).

Каждая синхронизируемая сущность несёт служебные поля для offline-first синка:
  • updated_at — ISO-метка последнего изменения (строка, лексикографически
    сортируется как время). По ней работает дельта-синк и разрешение конфликтов
    «последний по времени побеждает».
  • deleted — «надгробие» (tombstone): удаление не стирает строку, а помечает её,
    чтобы удаление доехало до всех ПК (иначе на других ПК запись «воскресала» бы).
"""
from typing import Any

from sqlalchemy import Column, Integer, String, Boolean, JSON, Float
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


class User(Base):
    """Пользователь: администратор / модератор / преподаватель / студент / родитель."""
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #uuid
    #⚠️ РОЛЬ — ПРОСТАЯ СТРОКА, И БАЗА ЕЁ НЕ ОГРАНИЧИВАЕТ. Значит опечатка в ней заводит
    #человека, который не подходит ни под одну проверку: войти он сможет, а не увидит
    #ничего и нигде, причём молча. Единственный список известных ролей —
    #`deps.KNOWN_ROLES`, и новая роль обязана попасть туда же, а не «просто записаться».
    role: Mapped[str] = mapped_column(String, nullable=False)              #admin | moderator | teacher | student | parent
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    password_hash: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Когда пароль выдавали в последний раз (ISO-строка, как updated_at). Нужна админу,
    #чтобы понимать, свежий пароль у человека или выдан полгода назад: САМ пароль
    #показать нельзя — в базе только необратимый хеш. Пусто = пароль не менялся с тех
    #пор, как у учётной записи появилось это поле (задним числом дату не выдумываем).
    password_set_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #День рождения в виде «ДД.ММ», БЕЗ ГОДА. Год здесь не нужен ни для чего: поздравление
    #смотрит только на день и месяц, а полная дата рождения — совсем другой уровень
    #чувствительности и лишний повод объясняться при проверке 152-ФЗ. Задаёт админ;
    #пусто честно значит «не знаем», и тогда никого не поздравляем.
    birthday: Mapped[str] = mapped_column(String, default="", nullable=True)
    full_name: Mapped[str] = mapped_column(String, default="", nullable=True)             #ФИО (у преподавателя — ключ)
    surname: Mapped[str] = mapped_column(String, default="", nullable=True)
    #ВАЖНО: name хранит «Имя Отчество» (полную форму) и служит КЛЮЧОМ оценок
    #(grades.student_n = name) и ключом студента при синке (stud:surname|name|group).
    #Менять его формат нельзя — иначе осиротеют оценки и рассинхронится десктоп.
    name: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Отчество ОТДЕЛЬНЫМ полем (для раздельного показа/ввода). Дублирует хвост name,
    #но name остаётся неизменным ключом. first_name для показа = name без patronymic.
    patronymic: Mapped[str] = mapped_column(String, default="", nullable=True)
    group_name: Mapped[str] = mapped_column(String, default="", nullable=True)            #для студента
    subjects: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)              #для преподавателя
    group_assignments: Mapped[Any] = mapped_column(JSON, default=dict, nullable=True)     #для преподавателя
    #Группы, которые преподаватель КУРИРУЕТ (роль куратора). Непустой список = куратор;
    #отдельная роль не заводится (role остаётся teacher). Куратор ВИДИТ все предметы своих
    #групп (в т.ч. чужие) в режиме ТОЛЬКО ЧТЕНИЕ — см. routers/web.py /web/curator/*.
    curated_groups: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)
    #Личные настройки пользователя (тема оформления и пр.). Меняет ТОЛЬКО сам
    #пользователь через self-эндпоинт POST /me/prefs (роли/пароль не затрагиваются).
    #Уезжает клиентам обычным pull (как и прочие столбцы) — так тема «роумится».
    prefs: Mapped[Any] = mapped_column(JSON, default=dict, nullable=True)
    #🔢 ПУБЛИЧНЫЙ НОМЕР МОДЕРАТОРА (12.09.2026, требование Влада). Людям модератор
    #известен как «Модератор №7», а КТО за номером — видит только администратор на своей
    #странице. Причина не в секретности ради секретности: модератор разбирает конфликты,
    #и человек, получивший мьют, не должен уходить с фамилией того, кто его выдал, —
    #иначе разговор продолжится в коридоре, а не в тикете.
    #⚠️ Номер, а не имя, ещё и потому, что он НЕ МЕНЯЕТСЯ при смене ФИО: ссылка «мне
    #отвечал модератор №7» остаётся проверяемой через полгода.
    #⚠️ 0 = номера нет (все, кто не модератор). Колонка НОВАЯ в СУЩЕСТВУЮЩЕЙ таблице →
    #идемпотентный ALTER в `db._ensure_user_mod_number_column`, иначе на бою её не будет
    #и никто об этом не скажет.
    mod_number: Mapped[int] = mapped_column(Integer, default=0, index=True, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class Group(Base):
    __tablename__ = "groups"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    subjects: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)
    #Специальность (код классификатора СПО, «09.02.07») и год поступления —
    #NULLABLE: заполняются импортом учебного плана ВСГУТУ (parsers/esstu_parser.py,
    #POST /web/admin/groups/import-esstu), у групп без импорта остаются пустыми.
    #Хранятся именно ЗДЕСЬ (не только в параметрах запроса импорта), чтобы курс и
    #семестр группы можно было пересчитать ПОЗЖЕ, в любой момент — по мере того как
    #идёт время, group.enrollment_year не меняется, а «текущий курс» так и остаётся
    #производным от него (см. study_hours.course_and_semester), а не хранимым числом.
    specialty_code: Mapped[str | None] = mapped_column(String, nullable=True)
    enrollment_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #Категория расписания портала (schedule/parser.py::CATEGORIES — "college"/
    #"bakalavriat"/"zo1"/"zo2"), НЕ путать со specialty_code выше (тот — код СПО с
    #ДРУГОГО сайта, esstu.ru/uportal, к порталу расписания отношения не имеет).
    #NULL у всех старых строк — везде по коду трактуется как "college" (единственная
    #категория с реальными аккаунтами/журналом/оценками; остальные заводятся вручную
    #или импортом имени с портала — см. POST /web/admin/groups/import-schedule-category
    #— просто как каталожные записи для просмотра расписания и группировки студентов).
    category: Mapped[str | None] = mapped_column(String, nullable=True)
    #━━ АРХИВ ГРУППЫ (новый учебный год, 03.09.2026) ━━
    #Выпустилась или расформирована — но УДАЛЯТЬ нельзя: за ней живые студенты, оценки и
    #история занятий. `archived` убирает её из рабочих списков, оставляя всё содержимое
    #доступным для просмотра. Это НЕ `deleted`: удаление скрывает данные, архив их
    #показывает.
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    archived_at: Mapped[str] = mapped_column(String, default="", nullable=True)           #серверная метка, как везде
    archived_reason: Mapped[str] = mapped_column(String, default="", nullable=True)       #«не перешла на 4 курс» и т. п.
    #Последний ЗАСВИДЕТЕЛЬСТВОВАННЫЙ курс и учебный год, в котором его видели. По этой
    #паре и вычисляется «новый год начался, а группа не перешла»: без неё сравнивать
    #не с чем — курс приходит с портала и своей истории не имеет.
    #⚠️ Заполняется на переводе периода и при явном пересчёте админом, а НЕ при чтении:
    #список кандидатов обязан быть повторяемым, иначе первый же его показ стирал бы
    #основание, по которому группа в него попала.
    last_course: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_course_year: Mapped[str] = mapped_column(String, default="", nullable=True)
    #━━ ПЕРЕВОД НА НОВЫЙ КУРС (05.09.2026) ━━
    #Учебный период, начиная с которого назначения преподавателей у ЭТОЙ группы обязаны
    #быть ЯВНЫМИ («2026/2027·1»). Пусто — группу не переводили.
    #
    #⚠️ Зачем отдельная метка, а не «фолбэк только по текущему термину». Мост
    #`webdata._assignments_fallback` (поставлен после боевого простоя 30.07.2026) отдаёт
    #преподавателю группы по его ЗАНЯТИЯМ, без фильтра по периоду — поэтому после смены
    #курса он продолжает видеть прошлогодние группы как действующие. Глобально сузить мост
    #до текущего термина нельзя: сразу после перевода текущих занятий нет НИ У КОГО, и все
    #преподаватели разом ушли бы во вторую ветку фолбэка — «все группы, где числится мой
    #предмет», то есть весь колледж. Метка выключает мост ровно у той группы, по которой
    #администратор уже принял решение.
    assignments_reset_term: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class Subject(Base):
    __tablename__ = "subjects"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class Lesson(Base):
    __tablename__ = "lessons"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #uuid (как в десктопе)
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    subject: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    type: Mapped[str] = mapped_column(String, default="", nullable=True)
    number: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    topic: Mapped[str] = mapped_column(String, default="", nullable=True)
    date: Mapped[str] = mapped_column(String, default="", nullable=True)
    retake_date: Mapped[str] = mapped_column(String, default="", nullable=True)
    hour: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    #Измерение УЧЕБНОГО ПЕРИОДА (фундамент долгосрочного журнала): год «2025/2026» и
    #семестр (1..8). Оценки наследуют период от занятия (ключ оценки не трогаем). Новые
    #занятия штампуются ТЕКУЩИМ термином из config; старые бэкфилл-ятся при миграции.
    year: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    semester: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    extra: Mapped[Any] = mapped_column(JSON, default=dict, nullable=True)                 #retake_date_2..5 и пр.
    #Раздельное обучение (§ролей, 3.6.1): 0 — обычное занятие (предмет не разделён, ИЛИ
    #«Совместно» — занятие сразу для обеих подгрупп), 1/2 — только для этой подгруппы.
    #Нумерация («Практика №N») считается ОТДЕЛЬНО в пределах каждого значения — иначе
    #у двух преподавателей одной группы независимые «Практика №1» слились бы в одну
    #серию и сбивали счёт друг другу (см. webdata.next_lesson_number).
    subgroup: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class Grade(Base):
    __tablename__ = "grades"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #f|n|lesson_id
    student_f: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    student_n: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    lesson_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    grade: Mapped[str] = mapped_column(String, default="", nullable=True)
    device: Mapped[str] = mapped_column(String, default="", nullable=True)                #имя ПК — для конфликтов
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    #Неизменяемая привязка к студенту (users.id). ЭТАП 1 миграции с ФИО-ключей: поле
    #ДОБАВОЧНОЕ, первичный ключ пока прежний (f|n|lesson_id). Пусто допустимо — старые
    #строки и клиенты, которые о поле не знают. Смысл: ФИО меняется, id нет.
    student_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)


class TermGrade(Base):
    """Итоговая оценка за семестр по предмету (промежуточная аттестация) — отдельно от
    Grade (та — по конкретным занятиям). Ключ: студент+предмет+год+семестр. Из неё
    строятся ведомости. Входит в SYNC_MODELS: десктоп ведёт аттестацию/ведомости
    наравне с вебом, данные общие (десктопная таблица term_grades ↔ эта)."""
    __tablename__ = "term_grades"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #f|n|subject|year|semester
    student_f: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    student_n: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    subject: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    year: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    semester: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    grade: Mapped[str] = mapped_column(String, default="", nullable=True)                 #5/4/3/2 | Зачтено/Не зачтено
    form: Mapped[str] = mapped_column(String, default="", nullable=True)                  #зачёт | экзамен | диффзачёт
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    #Неизменяемая привязка к студенту (users.id). ЭТАП 1 миграции с ФИО-ключей: поле
    #ДОБАВОЧНОЕ, первичный ключ пока прежний (f|n|subject|year|semester). Пусто допустимо — старые
    #строки и клиенты, которые о поле не знают. Смысл: ФИО меняется, id нет.
    student_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)


class ParentLink(Base):
    """Связь «родитель → студент»: кто из родителей вправе видеть журнал этого студента.

    Привязку создаёт СОТРУДНИК (админ или куратор своей группы), но сама по себе она
    доступа НЕ даёт: пока студент не подтвердил её в своём кабинете, статус `pending` и
    родитель журнала не видит. Причина не техническая, а правовая — в колледже учатся и
    совершеннолетние, и для них доступ родителя без их согласия нарушает 152-ФЗ. Схема с
    подтверждением работает для любого возраста, поэтому дату рождения ради этой проверки
    хранить не нужно вовсе (меньше персональных данных — меньше рисков).

    Связь всегда по НЕИЗМЕНЯЕМЫМ users.id. По ФИО нельзя: фамилия меняется (см. §12
    миграции оценок), и связь бы осиротела ровно тогда, когда она нужнее всего.

    НЕ входит в SYNC_MODELS: кабинет родителя — онлайн-раздел (на десктопе он открывается
    тем же веб-представлением, что мессенджер), и десктопу эта таблица не нужна."""
    __tablename__ = "parent_links"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #plink:{parent_id}|{student_id}
    parent_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    student_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    #pending — ждёт согласия студента; active — согласие дано; revoked — отозвано/отклонено.
    #Отозванную связь НЕ удаляем: должно остаться видно, что доступ был и когда его сняли.
    status: Mapped[str] = mapped_column(String, index=True, default="pending", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="", nullable=True)            #логин сотрудника (для разбора)
    decided_at: Mapped[str] = mapped_column(String, default="", nullable=True)            #когда студент подтвердил/отклонил


def parent_link_id(parent_id: str, student_id: str) -> str:
    """Детерминированный ключ: повторная привязка тех же двоих ЗАМЕНЯЕТ запись, а не
    плодит вторую (иначе отозванная связь соседствовала бы с новой активной)."""
    return f"plink:{parent_id}|{student_id}"


def user_fio(u) -> str:
    """ФИО человека ПОЛНОСТЬЮ — «Фамилия Имя Отчество». Одна дверь на весь сервер.

    🔥 ЗАЧЕМ (05.10.2026, жалоба Ярослава: «серьёзный баг со студентами: видно лишь
    отчество и имя, а фамилию нет; если отчество не указано — видно лишь имя»). Подпись
    человека в мессенджере, активностях и письмах собиралась как `full_name or name` — в
    тридцати с лишним местах. У преподавателя это верно: его ключ и есть `full_name`. У
    студента, заведённого администратором, `full_name` ПУСТ (`admin_create_student`
    пишет туда пустую строку), а `name` — это «Имя Отчество», исторический ключ оценок
    (см. `User.name`). Итог: в переписке и списках студент без фамилии — и понять, кто
    это, нельзя. Заведённые по заявке или приглашению показывались правильно (там
    `full_name` заполнен), поэтому на стенде дефекта не было видно вовсе.

    ⚠️ Правило сборки — по ПОЛЯМ, а не «что первым непусто»:
      • фамилии отдельным полем нет (преподаватель, старые строки) — берём `full_name`,
        а если пуст и он — `name`;
      • фамилия есть — «фамилия + name»; отчество дописываем, только если его нет в
        `name` (строки со старого десктопа держат его лишь в своём поле);
      • `full_name` побеждает, только когда он ПРОДОЛЖАЕТ собранное — начинается с тех
        же слов и добавляет к ним ещё: устаревший `full_name` после смены фамилии, имени
        или отчества не должен перебивать актуальные поля, даже если в нём на слово больше.
    🔥 Три края, найденные аудитом 06.10.2026 — первая версия сравнивала отчество с
    ОДНИМ словом из `name`:
      • составное отчество. Заявка и приглашение пишут `name = «Али Вели оглы»`,
        `patronymic = «Вели оглы»` (`reg_utils`): «Вели оглы» не равно ни одному слову
        по отдельности, и человек показывался как «Мамедов Али Вели оглы Вели оглы».
        Сравниваем ПОСЛЕДОВАТЕЛЬНОСТЬ слов;
      • «ё/е». «Семенович» в `name` и «Семёнович» в своём поле — одно отчество;
      • `full_name` длиннее собранного, но с ПРЕЖНЕЙ фамилией («Петрова Анна Ивановна»
        при `surname = «Сидорова»`) побеждал по числу слов и возвращал девичью фамилию.
    ⚠️ Маска модератора («Модератор №7») — НЕ здесь, а в `moderator_display_name`
    мессенджера: это правило показа конкретной подсистемы, а не состав имени.
    """
    full = (getattr(u, "full_name", "") or "").strip()
    surname = (getattr(u, "surname", "") or "").strip()
    name = (getattr(u, "name", "") or "").strip()
    patronymic = (getattr(u, "patronymic", "") or "").strip()
    if not surname:
        return full or name
    built = f"{surname} {name}".strip()
    if patronymic and not _words_inside(_fio_words(name), _fio_words(patronymic)):
        built = f"{built} {patronymic}"
    #`full_name` побеждает, только когда он ПРОДОЛЖАЕТ собранное: те же слова в начале и
    #что-то ещё после (отчество, которого нет в полях). Правка студента меняет фамилию,
    #имя и отчество, а `full_name` не трогает — и «длиннее, с той же фамилией» возвращало
    #прежнее отчество после его исправления (нашёл аудит 07.10.2026).
    full_words, built_words = _fio_words(full), _fio_words(built)
    if len(full_words) > len(built_words) and full_words[:len(built_words)] == built_words:
        return full
    return built


def _fio_words(s: str) -> list:
    """Слова ФИО для СРАВНЕНИЯ: без регистра и без различия «ё/е» — в документах одного
    человека пишут и так и так. На показ не идёт."""
    return (s or "").lower().replace("ё", "е").split()


def _words_inside(haystack: list, needle: list) -> bool:
    """Идут ли слова `needle` в `haystack` подряд (а не «есть ли такое слово»)."""
    n = len(needle)
    return n > 0 and any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def next_moderator_number(db) -> int:
    """Наименьший свободный публичный номер модератора, начиная с единицы.

    ⚠️ НЕ `max+1`: номер удалённого освобождается, и без переиспользования счётчик рос бы
    вместе с текучкой — «Модератор №137» в колледже на двух модераторов читается как
    ошибка продукта. Дыр в нумерации при этом не возникает.
    ⚠️ Считаем только ЖИВЫХ модераторов: у надгробия (deleted=1) номер остаётся в строке,
    но занимать очередь он не должен.
    """
    used = {int(n or 0) for (n,) in db.query(User.mod_number)
            .filter(User.role == "moderator", User.deleted == False).all()}   # noqa: E712
    i = 1
    while i in used:
        i += 1
    return i


def set_user_password(row: "User", plain: str) -> None:
    """ЕДИНСТВЕННОЕ место, где меняется пароль: хеш и дата выдачи ставятся вместе.

    Раздельно их ставить нельзя — не «некрасиво», а по опыту: правило, расписанное по
    семи местам вместо одного, здесь уже приводило к тому, что в одном из семи его
    забыли (см. историю с `collect_failed` в шапке CLAUDE.md). Мест, где пароль
    меняется, ровно семь: регистрация, восстановление по почте, заведение и правка
    студента/преподавателя/родителя, одобрение заявки. Новое восьмое место обязано
    звать эту функцию, а не присваивать `password_hash` руками.
    """
    from datetime import datetime, timezone
    from .security import hash_password
    row.password_hash = hash_password(plain)
    row.password_set_at = datetime.now(timezone.utc).isoformat()


class ConfigKV(Base):
    """Глобальные настройки (ключ → JSON): API-ключи, методика оценок и т.п."""
    __tablename__ = "config"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[Any] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class ApprovedDevice(Base):
    """Устройство (ПК), которому администратор разрешил подключаться к серверу.

    Барьер подтверждения: пока device_id не лежит здесь, сервер отвергает вход и
    синхронизацию с этого устройства (см. connect.device_allowed). В отличие от
    «ожидающих» запросов (они транзиентны, живут в памяти — connect.py), одобренные
    устройства ДОЛЖНЫ переживать перезапуск сервера, поэтому хранятся в БД.

    Намеренно НЕ входит в SYNC_MODELS: это серверная деталь доступа, клиентам её
    синхронизировать незачем."""
    __tablename__ = "approved_devices"
    device_id: Mapped[str] = mapped_column(String, primary_key=True)       #uuid с клиента (X-Device-Id)
    ip: Mapped[str] = mapped_column(String, default="", nullable=True)                    #IP на момент одобрения
    hostname: Mapped[str] = mapped_column(String, default="", nullable=True)              #имя ПК (для опознания админом)
    approved_at: Mapped[str] = mapped_column(String, default="", nullable=True)           #ISO-метка одобрения (UTC)
    approved_by: Mapped[str] = mapped_column(String, default="", nullable=True)           #логин админа, одобрившего


class AuthSession(Base):
    """Выданный токен (сессия). Нужен для трёх вещей сразу:

      • ЧЁРНЫЙ СПИСОК / отзыв: пока запись не `revoked`, токен с этим `jti` валиден;
        админ (или logout) ставит `revoked=True` — и сервер мгновенно перестаёт пускать
        этот токен, даже если по подписи и `exp` он ещё «живой» (важно для 152-ФЗ:
        экстренная блокировка, безопасный выход, смена ролей на лету);
      • REFRESH: долгоживущий refresh-токен (kind='refresh') обменивается на новый
        access через /auth/refresh — клиент не выкидывает пользователя на логин, когда
        короткий access протух посреди работы;
      • ВИДИМОСТЬ: админ видит список активных сессий (кто, с какого устройства, до когда).

    Серверная деталь доступа — НЕ входит в SYNC_MODELS (клиентам синхронизировать незачем)."""
    __tablename__ = "auth_sessions"
    jti: Mapped[str] = mapped_column(String, primary_key=True)             #уникальный id токена (из payload)
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    role: Mapped[str] = mapped_column(String, default="", nullable=True)
    kind: Mapped[str] = mapped_column(String, default="access", nullable=True)            #access | refresh
    #Каким клиентом выдана сессия: 'android' | 'web' | '' (десктоп). Определяет
    #АБСОЛЮТНЫЙ ПОТОЛОК сессии: телефон личный и под блокировкой экрана, поэтому у него
    #неделя, а у сайта и десктопа — прежние 5 часов (общий ПК колледжа за спиной у
    #человека остаётся открытым). Хранится ИМЕННО ЗДЕСЬ, а не читается из заголовка при
    #каждом refresh: иначе браузер, приславший X-Client: android, растянул бы уже
    #выданную веб-сессию до недели — заголовок стал бы способом обойти потолок.
    client: Mapped[str] = mapped_column(String, default="", nullable=True)
    device_id: Mapped[str] = mapped_column(String, default="", nullable=True)             #X-Device-Id, с которого выдан
    ip: Mapped[str] = mapped_column(String, default="", nullable=True)
    issued_at: Mapped[str] = mapped_column(String, default="", nullable=True)             #ISO UTC
    expires_at: Mapped[int] = mapped_column(Integer, default=0, index=True, nullable=True)  #unix ts (быстрый фильтр/чистка)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    pair_jti: Mapped[str] = mapped_column(String, default="", nullable=True)              #связанный токен (access↔refresh)
    #── 4.0: раздел «Сессии» у самого человека ──
    #⚠️ Три колонки НОВЫЕ в СУЩЕСТВУЮЩЕЙ таблице → идемпотентный ALTER
    #(`db._ensure_auth_session_device_columns`), иначе на бою их не будет и вход упадёт
    #на первой же записи сессии.
    user_agent: Mapped[str] = mapped_column(String, default="", nullable=True)            #браузер/программа при выдаче
    #Приложение и выпуск из X-Gb-App: «apk 4.1.5» (client_app.label); пусто — сборка
    #до 4.1.5 не называлась. Колонку досоздаёт тот же ALTER, что и user_agent.
    app_version: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Последний запрос по этой сессии. Пишется НЕ на каждый запрос, а не чаще раза в
    #несколько минут (`sessions.touch`): узкое место SQLite — запись.
    last_seen_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Сессия выдана доверенному устройству (`TrustedDevice.id`) — у неё нет потолка по
    #возрасту, пока устройство доверенное. Пусто — обычная сессия.
    trusted_device_id: Mapped[str] = mapped_column(String, default="", nullable=True)


class RegistrationRequest(Base):
    """Заявка студента на самостоятельную регистрацию с экрана входа. Ждёт одобрения
    администратора: тот подтверждает → система генерирует логин(=email)+пароль, заводит
    студента и шлёт креды на почту. Серверная деталь доступа — НЕ входит в SYNC_MODELS
    (заявки клиентам синхронизировать незачем)."""
    __tablename__ = "registration_requests"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #uuid
    full_name: Mapped[str] = mapped_column(String, default="", nullable=True)
    group_name: Mapped[str] = mapped_column(String, default="", nullable=True)            #РАЗРЕШЁННАЯ группа (после resolve)
    phone: Mapped[str] = mapped_column(String, default="", nullable=True)
    email: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)     #станет логином
    status: Mapped[str] = mapped_column(String, default="pending", nullable=True)         #pending | approved | rejected
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    note: Mapped[str] = mapped_column(String, default="", nullable=True)                  #причина отклонения и т.п.


class StudentInvite(Base):
    """Приглашение в группу: ссылка, по которой студент заводит себе аккаунт САМ.

    Просьба Ярослава: «фича для приглашения студентов». До этого путей было ровно два, и
    оба плохие для сентября: админ заводит тридцать человек руками, либо каждый студент
    подаёт заявку с экрана входа и ждёт, пока её одобрят по одной.

    🔑 ПРИГЛАШЕНИЕ — ЭТО И ЕСТЬ ОДОБРЕНИЕ. Куратор выдал ссылку своей группе; тот, у кого
    она есть, регистрируется без второго круга согласований. Поэтому у ссылки обязаны
    быть все три ограничителя сразу, и ни один не лишний:
      • `expires_at` — ссылка живёт неделями, а группа набирается за неделю; вечная
        ссылка в чате курса переживёт и выпуск, и смену куратора;
      • `max_uses` — приглашение на группу из 25 человек не должно заводить сто аккаунтов,
        если ссылку переслали наружу;
      • `revoked` — единственный способ закрыть уже утёкшую ссылку, не дожидаясь срока.
    ⚠️ Токен — секрет: он и есть право на регистрацию. Генерируется `secrets`, не uuid4
    (uuid4 в CPython тоже криптостойкий, но это не его назначенная роль, и следующий
    читатель не обязан это знать).

    ⚠️ НЕ в SYNC_MODELS: это серверная деталь доступа, как RegistrationRequest.
    """
    __tablename__ = "student_invites"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #сам токен из ссылки
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="", nullable=True)            #users.id выдавшего
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    expires_at: Mapped[str] = mapped_column(String, default="", nullable=True)            #ISO; пусто = бессрочно (не выдаём)
    max_uses: Mapped[int] = mapped_column(Integer, default=0, nullable=True)              #0 = без ограничения по числу
    uses: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    note: Mapped[str] = mapped_column(String, default="", nullable=True)                  #подпись выдавшего («1 курс, сентябрь»)


class PasswordReset(Base):
    """Одноразовая ссылка на смену пароля.

    🔒 ЗАЧЕМ ОНА ПОЯВИЛАСЬ. Раньше `POST /auth/recover` менял пароль СРАЗУ: знающий
    почту студента (а почта у нас и есть логин, доменов всего три) обнулял ему доступ
    и отзывал все сессии — без единого подтверждения, повторяемо, из любого браузера.
    Захвата аккаунта это не давало (новый пароль уходил владельцу), но выкидывало
    человека из журнала посреди пары, и защититься он не мог никак.

    Теперь письмо несёт ССЫЛКУ, а пароль меняется только по переходу по ней. Тот, кто
    почтой не владеет, не меняет НИЧЕГО: запрос без перехода — это просто письмо.

    Свойства, каждое из которых обязательно:
      • `token` — случайный, из `secrets` (не `random`), и он же первичный ключ:
        предъявить можно только то, что реально пришло на почту;
      • `expires_at` — короткий срок (см. `PASSWORD_RESET_TTL_MIN`): украденное письмо
        полугодовой давности не должно открывать дверь;
      • `used_at` — ОДИН раз. Иначе ссылка из почтового ящика остаётся вечным ключом,
        и увольнение сотрудника/потеря телефона перестают что-либо значить;
      • храним ЛОГИН, а не ссылку на объект: аккаунт могли удалить, и подтверждение
        обязано в этом случае честно отказать, а не упасть.

    Серверная деталь доступа — НЕ входит в SYNC_MODELS."""
    __tablename__ = "password_resets"
    token: Mapped[str] = mapped_column(String, primary_key=True)           #секрет из письма (secrets.token_urlsafe)
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)     #кому меняем пароль
    created_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    expires_at: Mapped[str] = mapped_column(String, default="", nullable=True)            #ISO UTC — после этого не годится
    used_at: Mapped[str] = mapped_column(String, default="", nullable=True)               #когда воспользовались ("" — ещё нет)
    ip: Mapped[str] = mapped_column(String, default="", nullable=True)                    #откуда запросили (для разбора)


class AuditEvent(Base):
    """Журнал значимых действий (ФСТЭК №21, п. регистрации событий безопасности).

    В отличие от `events.py` (кольцевой буфер В ПАМЯТИ, живёт до перезапуска) — это
    ПЕРСИСТЕНТНЫЙ, только-на-добавление журнал в БД: входы/выходы, выдача и отзыв
    доступа, изменения оценок и ПДн, одобрение/отклонение регистраций. Нужен для
    разбора инцидентов и как доказательная база при проверке. Записи НЕ редактируются
    и НЕ удаляются приложением. Серверная деталь — НЕ входит в SYNC_MODELS."""
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_ts: Mapped[int] = mapped_column(Integer, default=0, index=True, nullable=True)   #unix ts — быстрый фильтр/сортировка
    ts: Mapped[str] = mapped_column(String, default="", nullable=True)                       #ISO UTC — человекочитаемо
    actor: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)        #логин инициатора ("" = аноним/система)
    role: Mapped[str] = mapped_column(String, default="", nullable=True)
    ip: Mapped[str] = mapped_column(String, default="", nullable=True)
    device: Mapped[str] = mapped_column(String, default="", nullable=True)                   #X-Device-Id (усечённо)
    action: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)       #короткий код: login.ok, grade.set…
    target: Mapped[str] = mapped_column(String, default="", nullable=True)                   #на кого/что подействовали
    detail: Mapped[str] = mapped_column(String, default="", nullable=True)                   #доп.контекст (без «сырых» ПДн)
    level: Mapped[str] = mapped_column(String, default="info", nullable=True)                #info | warn | error

    #🔒 ЦЕПОЧКА ЦЕЛОСТНОСТИ (01.09.2026, ASVS V16.4.2).
    #Приложение журнал не правит и не удаляет — но у того, кто получил доступ К БАЗЕ
    #(root на VPS), препятствий не было НИКАКИХ: строку можно изменить или убрать, и
    #заметить это было бы нечем. То есть след, ради которого журнал и заведён, не
    #переживал ровно того события, ради которого его читают.
    #Каждая запись несёт хеш предыдущей: правка, удаление из середины, вставка и
    #перестановка перестают сходиться при пересчёте (см. `audit.verify_chain`).
    #⚠️ Цепочка ловит НЕЗАМЕТНУЮ подмену, но не мешает переписать журнал ЦЕЛИКОМ — для
    #этого нужна контрольная точка вне машины (`audit.checkpoint`), и это отдельный шаг.
    prev_hash: Mapped[str] = mapped_column(String, default="", nullable=True)                #entry_hash предыдущей записи
    entry_hash: Mapped[str] = mapped_column(String, default="", nullable=True)               #sha256 полей этой записи + prev_hash


class HoneypotHit(Base):
    """Подробности срабатывания приманки: кто, откуда и чем стучался (04.10.2026).

    🔑 ПОЧЕМУ ОТДЕЛЬНАЯ ТАБЛИЦА, А НЕ ПОЛЯ В `audit_events`. Журнал безопасности не
    чистится НИКОГДА, и сырой IP лёг бы туда бессрочно — это запрещает раздел 4
    `docs/done/PLAN-HONEYPOT.md` и требование Ярослава 05.09.2026. Поэтому в бессрочном
    журнале остаётся только отпечаток (`h:…`), а адрес, заголовки, страна и провайдер
    живут здесь СО СРОКОМ: `retention.purge_honeypot` удаляет строки старше
    `HONEYPOT_DAYS` (90 дней). Связь двух таблиц — по отпечатку.

    ⚠️ Пароль, cookie и `Authorization` сюда не попадают никогда (`honeypot.safe_headers`).
    Серверная деталь — НЕ входит в SYNC_MODELS: на десктоп следы атак не нужны, раздел
    «Приманки» в программе пересылается на бой."""
    __tablename__ = "honeypot_hits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_ts: Mapped[int] = mapped_column(Integer, default=0, index=True, nullable=True)   #unix ts — срок хранения и период
    ts: Mapped[str] = mapped_column(String, default="", nullable=True)                       #ISO UTC — человекочитаемо
    kind: Mapped[str] = mapped_column(String, default="path", nullable=True)                 #path | honeytoken
    ip: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)           #СЫРОЙ адрес — потому и срок
    fingerprint: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)  #h:… — тот же, что в audit_events
    client_fp: Mapped[str] = mapped_column(String, default="", nullable=True)                #c:… — отпечаток инструмента
    method: Mapped[str] = mapped_column(String, default="", nullable=True)
    path: Mapped[str] = mapped_column(String, default="", nullable=True)
    query: Mapped[str] = mapped_column(String, default="", nullable=True)
    host: Mapped[str] = mapped_column(String, default="", nullable=True)                     #IP вместо домена = массовый обход
    user_agent: Mapped[str] = mapped_column(String, default="", nullable=True)
    tool: Mapped[str] = mapped_column(String, default="", nullable=True)                     #curl, sqlmap, браузер Chrome…
    tool_kind: Mapped[str] = mapped_column(String, default="", nullable=True)                #scanner|script|bot|browser|empty|other
    browser: Mapped[str] = mapped_column(String, default="", nullable=True)
    os_name: Mapped[str] = mapped_column(String, default="", nullable=True)
    automated: Mapped[str] = mapped_column(String, default="", nullable=True)                #причины «это не человек», через «; »
    country: Mapped[str] = mapped_column(String, default="", nullable=True)                  #ISO-код по локальной базе ipgeo
    asn: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    as_name: Mapped[str] = mapped_column(String, default="", nullable=True)                  #провайдер / облако
    headers: Mapped[str] = mapped_column(String, default="", nullable=True)                  #JSON безопасных заголовков
    login: Mapped[str] = mapped_column(String, default="", nullable=True)                    #только для honeytoken
    banned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    trusted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)              #белый список: записан, но не забанен


class WebAuthnCredential(Base):
    """Passkey (WebAuthn) — публичный ключ пользователя для входа по биометрии (Face ID/
    отпечаток) БЕЗ пароля. Приватный ключ НИКОГДА не покидает устройство пользователя;
    сервер хранит только публичную часть и проверяет ею подпись при входе. `sign_count`
    растёт при каждом использовании — защита от клонирования ключа. Серверная деталь
    доступа — НЕ входит в SYNC_MODELS."""
    __tablename__ = "webauthn_credentials"
    credential_id: Mapped[str] = mapped_column(String, primary_key=True)   #base64url id ключа (от аутентификатора)
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)     #чей ключ
    public_key: Mapped[str] = mapped_column(String, default="", nullable=True)            #base64url COSE-публичный ключ
    sign_count: Mapped[int] = mapped_column(Integer, default=0, nullable=True)            #счётчик подписей (анти-клон)
    transports: Mapped[str] = mapped_column(String, default="", nullable=True)            #csv: internal,hybrid,usb…
    device_name: Mapped[str] = mapped_column(String, default="", nullable=True)           #как показать пользователю
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    last_used: Mapped[str] = mapped_column(String, default="", nullable=True)


class ScheduleOverride(Base):
    """Правка расписания администратором ПОВЕРХ портала (overlay).

    Расписание тянется с portal.esstu.ru (read-only). Здесь админ точечно правит его для
    группы: `action='set'` — задать/заменить пару в ячейке (неделя, день, номер пары),
    `action='remove'` — скрыть портальную пару в этой ячейке. При выдаче расписания
    группы правки НАКЛАДЫВАЮТСЯ на портальные данные (см. web._apply_overrides). Так
    работает и для колледжей без портала (там просто пустая основа + ручные пары).
    ВХОДИТ в SYNC_MODELS — правки расписания ОБЩИЕ для веб и десктопа: админ правит на любой
    платформе, изменение синхронизируется на другую (и работает офлайн на десктопе)."""
    __tablename__ = "schedule_overrides"
    #Строковый детерминированный id `sovr:{group}|{week}|{day}|{pair}` — как у остальных
    #синкуемых сущностей (grp:/subj:/...). Автоинкремент-int столкнулся бы между ПК.
    id: Mapped[str] = mapped_column(String, primary_key=True)
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    week: Mapped[int] = mapped_column(Integer, default=1, nullable=True)          #1 (I неделя) / 2 (II неделя)
    day: Mapped[str] = mapped_column(String, default="", nullable=True)           #короткое имя: Пнд Втр Срд Чтв Птн Сбт
    pair_no: Mapped[int] = mapped_column(Integer, default=0, nullable=True)        #номер пары в дне
    action: Mapped[str] = mapped_column(String, default="set", nullable=True)      #set | remove
    subject: Mapped[str] = mapped_column(String, default="", nullable=True)
    time: Mapped[str] = mapped_column(String, default="", nullable=True)
    room: Mapped[str] = mapped_column(String, default="", nullable=True)
    teacher: Mapped[str] = mapped_column(String, default="", nullable=True)
    kind: Mapped[str] = mapped_column(String, default="", nullable=True)           #Лекция/Практика и т.п.
    #Подгруппа: 0 — пара для всей группы («Совместно»), 1/2 — только для своей половины.
    #Ровно та же нумерация, что у `Lesson.subgroup` в журнале, — вторая система координат
    #для одного и того же понятия разъехалась бы с первой.
    subgroup: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


def schedule_override_id(group: str, week, day: str, pair_no, subgroup=0) -> str:
    """Детерминированный id ячейки — одинаков на вебе и десктопе (ключ синка).

    🔥 ПОДГРУППА ВХОДИТ В КЛЮЧ, И БЕЗ ЭТОГО БЫЛ ДЕФЕКТ (жалоба Влада 03.09.2026):
    «если выставить у новой пары номер, который уже есть, новая пара ЗАМЕНЯЕТ старую».
    Так и было по построению — в ячейку (неделя, день, номер) помещалась ровно одна
    пара, и вторая затирала первую молча, вместе с чужой работой.

    ⚠️ Для `subgroup == 0` («Совместно») формат СТАРЫЙ, без хвоста. Это не косметика:
    ключ синкуется между десктопом и сервером, и смена формата у существующих строк
    означала бы, что каждая правка расписания приедет на другой ПК как НОВАЯ, рядом со
    старой. Новый хвост появляется только у подгрупп, которых раньше не существовало.
    """
    tail = f"|{int(subgroup)}" if int(subgroup or 0) else ""
    return f"sovr:{group}|{int(week)}|{day}|{int(pair_no)}{tail}"


class SubjectHours(Base):
    """Плановые учебные часы предмета для группы на семестр.

    Задаёт администратор («Группы» → группа → предмет → часов на семестр); преподаватель
    и студент видят «пройдено X из Y часов». ПРОЙДЕННЫЕ часы здесь НЕ хранятся — они
    считаются из занятий (см. webdata.hours_progress). Хранимый счётчик пришлось бы
    править при каждом удалении занятия, и он бы неминуемо разъехался с журналом.

    ВХОДИТ в SYNC_MODELS: журнал на десктопе нативный и работает офлайн, а счётчик часов
    нужен именно там, где преподаватель ведёт занятия. Без синка он был бы пустым на
    единственной платформе, где он по-настоящему нужен.

    ⚠️ Почему ОТДЕЛЬНАЯ таблица, а не колонка в `groups`: часы зависят ещё и от предмета,
    года и семестра, то есть одной строкой на группу не описываются. Плюс урок таблицы
    `muted_users` — `_row_to_dict` синка отдал бы десктопу неизвестную ему колонку."""
    __tablename__ = "subject_hours"
    id: Mapped[str] = mapped_column(String, primary_key=True)      #hrs:{группа}|{предмет}|{год}|{семестр}
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    subject: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    year: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    semester: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    hours_total: Mapped[int] = mapped_column(Integer, default=0, nullable=True)   #сколько часов запланировано на семестр
    #Назначение препода на эту пару (группа,предмет) — та же строка, что и часы, потому
    #что гранулярность идентична (группа+предмет+год+семестр) и именно здесь уже сидит
    #админ-редактор («Группы» → 🕐), где Влад просил заводить выбор преподавателя. Пусто —
    #«не назначено» (обратная совместимость: старые строки без препода работают как раньше,
    #это ЕДИНСТВЕННЫЙ источник правды «кто ведёт какую группу по какому предмету» —
    #заменяет неиспользуемый User.group_assignments, см. routers/webdata.py::teacher_assignments).
    teacher_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    #ЗЕТ (зачётная единица трудоёмкости, ФГОС) предмета на семестр — nullable: NULL значит
    #«администратор не задавал», и интерфейс НЕ показывает строку ЗЕТ вовсе (см.
    #docs/done/PLAN-ZET.md). Задаётся вручную в том же редакторе, что и hours_total — гранулярность
    #та же (группа+предмет+год+семестр), отдельная колонка в существующей таблице проще,
    #чем новая сущность.
    zet: Mapped[float | None] = mapped_column(Float, nullable=True)
    #Раздельное обучение (§ролей, 3.6.1) — куратор ставит галочку в «Курировании», ПОСЛЕ
    #этого админ вправе занять teacher_id_2 (см. ниже). Флаг живёт на самой строке часов,
    #а не отдельной таблицей: гранулярность та же (группа+предмет+год+семестр).
    split: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    #Второй преподаватель — подгруппа 2. Пусто при split=True значит «подгруппа 2 тоже за
    #teacher_id» (случай «маленький класс, один препод ведёт обе подгруппы по очереди» —
    #сознательное решение не заводить для этого отдельный переключатель, см. CLAUDE.md).
    #Бессмысленно, если split=False — writer обязан это проверять (см. admin_read.py).
    teacher_id_2: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


def subject_hours_id(group: str, subject: str, year: str, semester) -> str:
    """Детерминированный ключ (как sovr:/grp:/subj:) — автоинкремент столкнулся бы между
    ПК. Повторное сохранение часов ЗАМЕНЯЕТ строку, а не плодит дубли."""
    return f"hrs:{group}|{subject}|{year}|{int(semester or 0)}"


class StudentSubgroup(Base):
    """Подгруппа (1 или 2) студента ПО ОДНОМУ раздельному предмету на семестр (§ролей,
    3.6.1) — куратор расставляет галочками, ПОСЛЕ того как админ занял teacher_id_2 у
    SubjectHours этого предмета. Один студент может быть в 1-й подгруппе по английскому
    и во 2-й по физре одновременно — поэтому ключ включает предмет, а не только группу.

    ВХОДИТ в SYNC_MODELS: журнал на десктопе нативный (офлайн), и роспись по подгруппам
    должна быть видна там же, где преподаватель ведёт занятия, без похода в сеть."""
    __tablename__ = "student_subgroups"
    id: Mapped[str] = mapped_column(String, primary_key=True)      #sg:{группа}|{предмет}|{год}|{семестр}|{student_id}
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    subject: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    year: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    semester: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    student_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    subgroup: Mapped[int] = mapped_column(Integer, default=1, nullable=True)      #1 или 2
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


def student_subgroup_id(group: str, subject: str, year: str, semester, student_id: str) -> str:
    """Детерминированный ключ — повторная простановка подгруппы ЗАМЕНЯЕТ запись."""
    return f"sg:{group}|{subject}|{year}|{int(semester or 0)}|{student_id}"


class ZetThreshold(Base):
    """Минимальный порог ЗЕТ за семестр для перевода группы на следующий курс
    (docs/done/PLAN-ZET.md). Задаёт куратор или админ.

    ⚠️ ВХОДИТ в SYNC_MODELS с 3.7. Раньше здесь стояло «НЕ входит — серверная политика,
    ровно как ScheduleOverride», и эта формулировка успела устареть дважды: сам
    `ScheduleOverride` в SYNC_MODELS давно добавлен, а без порога внутри программы
    получалось хуже, чем «неизвестно». `/web/student/zet` честно отдавал `min_zet=None`,
    страница молча не рисовала строку порога — и студент, глядя на свой баланс без
    единого ограничения рядом, делал ровно тот вывод, которого быть не должно: «перевод
    возможен при любом балансе». Порог маленький, меняется раз в семестр и студенту
    нужен ТОЛЬКО на чтение — это ровно тот случай, для которого синк и существует.

    Пересылать эти три пути (`/web/student/zet`, `/web/parent/zet`,
    `/web/curator/zet-report`) вместо синка НЕЛЬЗЯ: они лежат внутри корней, обязанных
    читаться офлайн, и пересылка выключила бы офлайн-показ уже работающего баланса ЗЕТ
    (он считается из `SubjectHours.zet`, который синкается) ради одного недостающего
    поля. Сторож `tests/test_proxy_security.py` ловит такую попытку.

    РЕДАКТОР порогов (`/web/admin/zet-thresholds`) — наоборот, пересылается: запись
    внутри программы уходит в read-only зеркало `local_app.db`, обратного пути на бой у
    Phase B-записей нет, и сохранённый порог потерялся бы молча."""
    __tablename__ = "zet_thresholds"
    id: Mapped[str] = mapped_column(String, primary_key=True)      #zth:{группа}|{год}|{семестр}
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    year: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    semester: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    min_zet: Mapped[float] = mapped_column(Float, default=0.0, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    updated_by: Mapped[str] = mapped_column(String, default="", nullable=True)    #login администратора/куратора
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


def zet_threshold_id(group: str, year: str, semester) -> str:
    return f"zth:{group}|{year}|{int(semester or 0)}"


class ScheduleJointMark(Base):
    """Отметка «совместная пара» — законное совпадение, а не накладка.

    Один преподаватель в одно время у ДВУХ групп обычно означает ошибку составителя.
    Но лекция, которую читают сразу двум группам в одной аудитории, — нормальная
    практика, и детектор накладок обязан такие слоты пропускать, иначе админ утонет в
    ложных тревогах и перестанет смотреть в центр проблем вовсе.

    Почему ОТДЕЛЬНАЯ таблица, а не колонка в ScheduleOverride (решение Влада):
      • пометить нужно и ПОРТАЛЬНУЮ пару, которой в overrides нет вообще; иначе ради
        одной галочки пришлось бы создавать override-копию и тем самым подменять данные
        портала своими;
      • ScheduleOverride синхронизируется с десктопом, а это чисто серверная деталь
        админского редактора — в SYNC_MODELS ей делать нечего.

    Ключ — слот + то, что совпало: kind='teacher' → ФИО, kind='room' → аудитория."""
    __tablename__ = "schedule_joint_marks"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, default="teacher", nullable=True)    #teacher | room
    week: Mapped[int] = mapped_column(Integer, default=1, nullable=True)
    day: Mapped[str] = mapped_column(String, default="", nullable=True)
    pair_no: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    value: Mapped[str] = mapped_column(String, default="", nullable=True)          #ФИО преподавателя либо номер аудитории
    note: Mapped[str] = mapped_column(String, default="", nullable=True)           #зачем помечено (для следующего админа)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="", nullable=True)


def joint_mark_id(kind: str, week, day: str, pair_no, value: str) -> str:
    """Детерминированный ключ отметки: повторная пометка того же слота ЗАМЕНЯЕТ прежнюю,
    а не плодит дубли. Значение приводим к нижнему регистру без крайних пробелов —
    «Иванов И.И.» и «иванов и.и. » это один и тот же преподаватель."""
    v = (value or "").strip().lower()
    return f"joint:{kind}|{int(week)}|{day}|{int(pair_no)}|{v}"


#Ключи оценок — ЭТАП 3 миграции. Формат один на обе платформы (§10), считается ТОЛЬКО
#здесь и в десктопном зеркале (core.grade_id / core.term_grade_id): раньше строка
#f"{f}|{n}|{lesson_id}" собиралась в семи местах, и любое расхождение молча плодило
#дубли.
#
#Что изменилось: ключом стал НЕИЗМЕНЯЕМЫЙ student_id вместо написания ФИО. Раньше
#переименование студентки (замужество, исправление опечатки) означало перенос всей
#истории на новые ключи с надгробиями на старых — хрупкая операция, которая при любом
#сбое посреди пути оставляла оценки осиротевшими. Теперь ФИО в таблицах остаётся, но
#только как ДЕНОРМАЛИЗОВАННАЯ КОПИЯ для показа и старых выборок: смена фамилии — это
#обычный UPDATE двух полей, ключи не двигаются вообще.
def grade_id(student_id: str, lesson_id: str) -> str:
    """Ключ оценки за занятие: `{student_id}|{lesson_id}`."""
    return f"{student_id}|{lesson_id}"


def term_grade_id(student_id: str, subject: str, year: str, semester) -> str:
    """Ключ итоговой оценки: `{student_id}|{subject}|{year}|{semester}`."""
    return f"{student_id}|{subject}|{year}|{int(semester or 0)}"


def is_new_style_key(key: str | None) -> bool:
    """Ключ уже в новом формате (начинается с id студента)?

    Нужно на приёме push: старый клиент шлёт `Иванова|Мария|L1`, и без распознавания
    рядом с `stud:ivanova|L1` появился бы ДУБЛЬ той же оценки. Все id пользователей
    имеют префикс роли (`stud:`), поэтому проверка дешёвая и однозначная — ФИО с
    двоеточием в начале не бывает."""
    return (key or "").startswith("stud:")


def row_student_id(student_id: str | None, key: str | None) -> str:
    """Чья строка оценки — по НЕИЗМЕНЯЕМОМУ id студента, '' — если из строки не понять.

    🔥 ЗАЧЕМ (W-04, 26.09.2026). Миграция §12 свела в одно место СБОРКУ ключа, но не
    СРАВНЕНИЕ человека: выдача `/sync/pull` и проверка прав старого push по-прежнему
    узнавали «своё» по фамилии и имени. Полный тёзка из другой группы выкачивал чужие
    оценки, а у итоговых карта «ФИО → группа» при тёзках молча брала последнего.

    ⚠️ Колонки МАЛО, нужен и ключ. Старый клиент колонку не шлёт; push переводит его
    ключ на новый формат (`_normalize_grade_key`), а колонку оставляет пустой — и
    правильно: простановка ради порядка бампнула бы `updated_at` у каждой такой строки
    (§10 запрещает). Значит id такой строки живёт только в префиксе ключа.
    ⚠️ Id студента разделителя «|» не содержит (`stud:{login}`, `stud:u:{uuid}`); если
    однажды содержит — ошибка уйдёт в безопасную сторону: строку не узнает никто, а не
    узнает чужой."""
    sid = (student_id or "").strip()
    if sid:
        return sid
    if is_new_style_key(key):
        return (key or "").split("|", 1)[0]
    return ""


#Карта «имя сущности → модель» для обобщённого синка push/pull.
#term_grades включены: десктоп теперь ведёт итоговые оценки/ведомости (аттестацию)
#наравне с вебом — данные общие через синк (ключ f|n|subject|year|semester).
class PushToken(Base):
    """Токен устройства для пуш-уведомлений (RuStore Push).

    НЕ входит в SYNC_MODELS намеренно: токен привязан к КОНКРЕТНОМУ телефону и на
    другие устройства пользователя ему ехать незачем — это чужая железка. К тому же
    синк выгружает таблицы целиком, и токены чужих устройств оказались бы на каждом ПК.

    Один пользователь = много устройств (телефон + планшет), поэтому ключ — сам токен.
    RuStore выдаёт новый токен при переустановке и иногда обновляет его сам, поэтому
    старые записи протухают: чистим их по last_seen (см. prune_stale)."""
    __tablename__ = "push_tokens"
    token: Mapped[str] = mapped_column(String, primary_key=True)
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)      #кому принадлежит устройство
    platform: Mapped[str] = mapped_column(String, default="android", nullable=True)        #задел: ios/huawei
    #Когда токен последний раз подтверждён приложением. RuStore не сообщает об удалении
    #приложения — единственный признак «устройства больше нет» это молчание.
    last_seen: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Провалы доставки подряд. RuStore отвечает ошибкой на мёртвый токен; после нескольких
    #подряд запись убираем, чтобы не долбить сервис впустую.
    fail_count: Mapped[int] = mapped_column(Integer, default=0, nullable=True)


class NotifyEvent(Base):
    """Событие для уведомления + КУДА по нему открыть экран.

    Зачем отдельная таблица, а не поля прямо в пуше. Тело уведомления идёт через
    серверы RuStore (третья сторона), поэтому предмет и балл туда класть нельзя —
    это данные об успеваемости конкретного студента. В пуш уходит только id события,
    а подробности приложение забирает у нас по защищённому каналу.

    Побочно это решает и «сгоревший токен»: приложение запоминает id, показывает вход,
    и после входа переход всё равно происходит — событие никуда не делось.

    В SYNC_MODELS НЕ входит: это серверная деталь доставки, десктопу она не нужна."""
    __tablename__ = "notify_events"
    id: Mapped[str] = mapped_column(String, primary_key=True)               #uuid, он же уезжает в пуш
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)      #владелец: чужому не отдаём
    #grade — новая оценка, grade_changed — оценку исправили, schedule_changed — правка
    #расписания ЕГО группы (о чужих группах не уведомляем: это и спам, и лишние сведения).
    kind: Mapped[str] = mapped_column(String, default="grade", nullable=True)
    #Куда открыть. Предмет нужен, чтобы попасть сразу на нужную вкладку журнала.
    subject: Mapped[str] = mapped_column(String, default="", nullable=True)
    lesson_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    read_at: Mapped[str] = mapped_column(String, default="", nullable=True)                #когда открыли (для значка)

    #Текст письма для вкладки «Уведомления». Рендерится на СЕРВЕРЕ в момент создания, а
    #не на клиенте при показе. Причин две. Тон зависит от роли (студенту — дружелюбно,
    #преподавателю — официально), и три платформы неизбежно разъехались бы в
    #формулировках. И главное: история должна оставаться правдивой — правка шаблона не
    #имеет права задним числом переписывать то, что человек уже получил.
    #⚠️ В САМ ПУШ это не уходит (см. шапку rustore_push): тело идёт через посредника.
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    body: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Подробности показа: {"old": "3", "new": "5"} у смены оценки, {"group": "К-24"} у
    #расписания. JSON, а не отдельные колонки — набор полей зависит от kind и будет расти.
    payload: Mapped[Any] = mapped_column(JSON, default=dict, nullable=True)

    #КТО отправил и ОДНОЙ ли рассылкой (вкладка «Отправленные» у препода/админа).
    #Письмо лежит строкой на КАЖДОГО получателя, поэтому без метки партии список
    #отправленного пришлось бы собирать по совпадению текста — а два одинаковых
    #объявления в разные дни слиплись бы в одно. batch_id делает группировку точной,
    #а счётчик получателей — настоящим, а не оценочным.
    #Пусто у автоматических писем (оценка, расписание): у них автора-человека нет.
    author_login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    batch_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)


class DropoutRiskNotice(Base):
    """Последний УЖЕ РАЗОСЛАННЫЙ куратору уровень риска отчисления по студенту (3.6).

    Нужна ровно для одного: не слать одно и то же уведомление снова и снова. Риск
    пересчитывается при каждой выставленной оценке, и без памяти о прошлом уровне
    куратор получал бы «у студента высокий риск» после каждой двойки подряд — такие
    уведомления перестают читать через день, и функция превращается в шум.

    Правило простое: пишем письмо, только когда уровень СТАЛ ХУЖЕ отправленного в
    прошлый раз. Когда риск снижается, строка молча обновляется вниз — чтобы повторный
    рост снова считался новостью.

    В SYNC_MODELS НЕ входит: это серверная деталь доставки (как NotifyEvent), десктопу
    она не нужна — он считает риск сам из своей копии данных."""
    __tablename__ = "dropout_risk_notices"
    id: Mapped[str] = mapped_column(String, primary_key=True)          #student_id — одна строка на студента
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    level: Mapped[str] = mapped_column(String, default="none", nullable=True)         #код уровня из dropout_risk.LEVELS
    score: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)


# ── Мессенджер (см. docs/done/MESSENGER-PLAN.md) ─────────────────────────────────────────
# ОТДЕЛЬНАЯ онлайн-подсистема: НЕ входит в SYNC_MODELS (реконсиляция «сервер=истина»
# вычистила бы кэш чатов; сообщения append-only, истина всегда на сервере — конфликтов
# LWW нет). Поэтому здесь НЕТ служебных полей синка (updated_at/deleted) — вместо
# tombstone'ов используем явные deleted_at/скрытие. id сообщений — АВТОИНКРЕМЕНТ: даёт
# бесплатный монотонный порядок и курсорную пагинацию (before/after), а межузловая
# детерминированность ключей тут не нужна (в отличие от синкуемых сущностей).

class Conversation(Base):
    """Беседа: личный чат / группа / канал / чат с модерацией."""
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #conv:{uuid4}; direct — детерминир. ключ пары
    kind: Mapped[str] = mapped_column(String, default="direct", nullable=True)            #direct | group | channel | moderation
    title: Mapped[str] = mapped_column(String, default="", nullable=True)                 #для групп/каналов (у direct имя = собеседник)
    about: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Аватарка группы/канала (02.09.2026, просьба Влада «в группах всё ещё нельзя ставить
    #аватарки»). У direct её нет и быть не может: там лицо беседы — сам собеседник, и своя
    #картинка поверх его аватарки означала бы, что человек выглядит по-разному у разных
    #собеседников. Хранится ТЕМ ЖЕ форматом, что аватарка профиля (`data:image/…` либо
    #ссылка на CDN Klipy), и проверяется ТОЙ ЖЕ функцией — второй копии правила нет.
    #⚠️ Колонка НОВАЯ в СУЩЕСТВУЮЩЕЙ таблице → идемпотентный ALTER в db.py.
    avatar: Mapped[str] = mapped_column(String, default="", nullable=True)
    owner_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)  #создатель (у direct/moderation пусто)
    is_public: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)         #канал виден в каталоге и свободно вступаем
    created_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    #§D12: автоматические системные каналы («Мои оценки», «Объявления группы», «Расписание»).
    #Их нельзя покинуть/переименовать обычными эндпоинтами — см. routers/messenger.py.
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    system_kind: Mapped[str] = mapped_column(String, default="", nullable=True)           #grades | announcements | schedule | ''


class ConversationParticipant(Base):
    """Участник беседы: роль + состояние прочтения/закрепления у этого пользователя."""
    __tablename__ = "conversation_participants"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    role: Mapped[str] = mapped_column(String, default="member", nullable=True)            #owner | admin | writer | member | reader
    joined_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    last_read_at: Mapped[str] = mapped_column(String, default="", nullable=True)          #ISO последней прочитанной метки (непрочитанное)
    muted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)             #без пушей по этой беседе
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)            #закреплён ли сам чат в списке у этого юзера
    #«Удалить переписку У СЕБЯ»: сообщения СТАРШЕ этой метки пользователь больше не видит.
    #Массовый аналог MessageHidden — не плодит по строке на каждое сообщение. У собеседника
    #переписка остаётся (личное состояние, как last_read_at).
    cleared_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Граница очистки по НОМЕРУ сообщения. Метка времени для этого не годится: сообщение,
    #пришедшее в ТОТ ЖЕ тик часов, что и очистка, проваливалось бы под условие «строго
    #позже» и исчезало для пользователя НАВСЕГДА (на Windows тик ~16 мс — ловилось
    #плавающим падением теста). id автоинкрементный и от часов не зависит.
    #0 = очистки не было. Старые строки (очищены до этого поля) продолжают жить на
    #cleared_at — оба фильтра применяются вместе, см. routers/messenger.py.
    cleared_upto_id: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    #Чат убран из списка до первой новой активности (тогда снимаем флаг и он вернётся).
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    #Архив: чат убран из основного списка БЕЗ удаления (в отличие от hidden — не возвращается
    #сам новым сообщением, только явной расархивацией). Личное состояние, как pinned/muted.
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    #Роли и права (§ролей): если задана — переопределяет права, вычисленные из билдовой
    #`role`, см. routers/messenger.py::_permissions_for. Билдовая `role` остаётся (нужна
    #direct/channel-логике и порядку сортировки), custom_role_id — надстройка ТОЛЬКО для
    #групп/каналов. NULL = участник живёт на правах по умолчанию для своей билдовой role.
    custom_role_id: Mapped[str | None] = mapped_column(String, index=True, default=None, nullable=True)
    #«/mute» модератора ЦЕЛИ (НЕ путать с `muted` выше — тот «я не хочу пуши от этого
    #чата», личная настройка САМОГО участника). silenced=True — участник не может писать
    #В ЭТУ беседу (см. send_message), независимо от того, что видит сам заглушённый.
    silenced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class ConversationRole(Base):
    """Кастомная роль ВНУТРИ одной беседы (группы/канала) — Discord-style права.

    Права — фиксированный небольшой набор строк-ключей (kick/manage_roles/cmd_mute/
    cmd_clear), не гранулярная матрица: ровно то, что просили, без раздувания. Билдовые
    роли (owner/admin/writer/member/reader) НЕ переносим сюда — они остаются в
    ConversationParticipant.role как раньше; эта таблица — только для КАСТОМНЫХ ролей,
    которые создатель/обладатель manage_roles заводит сверху (см. _permissions_for)."""
    __tablename__ = "conversation_roles"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #crole:{uuid4}
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    name: Mapped[str] = mapped_column(String, default="", nullable=True)
    permissions: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)            #["kick","manage_roles","cmd_mute","cmd_clear"]
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class ConversationIgnore(Base):
    """«Игнорировать участника» — ЛИЧНОЕ решение зрителя, не модерация: сообщения от
    ignored_user_id в этой беседе клиент прячет за плейсхолдер «Скрыто» (с раскрытием по
    клику), сервер текст всё равно отдаёт как обычно (это удобство, а не приватность —
    как в Discord). Действует и на БУДУЩИЕ сообщения — поэтому не строка на сообщение,
    как MessageHidden (та таблица — для «удалить у себя» уже существующих сообщений)."""
    __tablename__ = "conversation_ignores"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    viewer_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    ignored_user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)


class ConversationInvite(Base):
    """Приглашение сотрудника в СТУДЕНЧЕСКУЮ группу — пока не принято, человек НЕ участник.

    Студенты заводят групповые чаты между собой сами (решение Ярослава), но затащить в
    такой чат преподавателя молча нельзя: это его рабочее время и его имя в переписке,
    в которой он не соглашался участвовать. Поэтому добавление сотрудника студентом даёт
    не участника, а ЗАЯВКУ — принял её человек, стал участником; отклонил, строка ушла.

    🔥 ПОЧЕМУ ОТДЕЛЬНАЯ ТАБЛИЦА, А НЕ ФЛАГ `pending` НА УЧАСТНИКЕ. Флаг пришлось бы не
    забыть в КАЖДОЙ выборке участников — а их два десятка (лента, список чатов, счётчик
    непрочитанного, «кто прочитал», рассылка по сокету, пуши, права, упоминания,
    модерация). Первая забытая выборка — это преподаватель, который получает сообщения
    беседы, куда ещё не согласился войти. Здесь забыть нечего по построению: пока
    приглашение не принято, строки участника не существует, и все существующие запросы
    правы без единой правки. Ровно та же причина, по которой ответ Вектора в общей
    беседе не пишется в БД под флагом видимости.

    ⚠️ НЕ в SYNC_MODELS — как весь мессенджер (§5.4), он живёт только на сервере.
    ⚠️ Пара (беседа, приглашённый) уникальна логикой ручки, а не индексом: повторное
    приглашение того же человека просто не создаёт вторую строку.
    """
    __tablename__ = "conversation_invites"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)     #кого зовут
    invited_by: Mapped[str] = mapped_column(String, default="", nullable=True)              #кто позвал (показываем в заявке)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class Message(Base):
    """Сообщение. created_at ставит СЕРВЕР (UTC). Порядок/курсор — по автоинкрементному id."""
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    sender_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    body: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    edited_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    deleted_at: Mapped[str] = mapped_column(String, default="", nullable=True)            #«удалено у всех» (тумбстоун для всех)
    #⚠️ ИНДЕКС ОБЯЗАТЕЛЕН, и это не «на всякий случай» (09.09.2026, замер).
    #По этому полю считается значок «N ответов» (`_attach_reply_counts`), и делается
    #это при открытии ЛЮБОЙ беседы. Без индекса запрос сканировал таблицу целиком:
    #на 922 500 сообщениях замер дал 139 мс из 143 мс всего ответа — то есть 97 %
    #времени открытия чата уходило на один запрос, а число запросов при этом было
    #маленьким (семь) и потому не вызывало подозрений.
    reply_to_id: Mapped[int] = mapped_column(Integer, default=0, index=True, nullable=True)   #ответ на сообщение (0 = нет)
    #«Ответить с цитатой» (05.09.2026): ВЫДЕЛЕННЫЙ кусок исходного сообщения, а не всё оно.
    #Пусто — обычный ответ (цитируется первая строка оригинала, как было).
    #
    #⚠️ Хранится СНИМКОМ, и это не дубль `reply_to_id`. Оригинал могут отредактировать или
    #удалить, а цитата обязана остаться тем, на что человек отвечал, — иначе ответ «нет,
    #это не так» повисает под изменившимся текстом. Тот же приём, что у пересылки
    #(`fwd_sender_name`) и у напоминаний.
    #
    #🔒 Сервер проверяет, что кусок РЕАЛЬНО есть в оригинале (см. messages.send_message).
    #Без проверки в цитату можно было бы вписать слова, которых собеседник не писал, и
    #выглядели бы они как его собственные — подделка, заметная только тому, кто пойдёт
    #сверять исходное сообщение.
    reply_quote: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Пересылка — снимок источника (оригинал может исчезнуть):
    fwd_from_sender_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    fwd_from_conv_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    fwd_from_created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    fwd_sender_name: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Закрепление:
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=True)
    pinned_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    pinned_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    #§D6: тип сообщения. text — обычное, system — служебное (вступил/вышел/закрепил/…).
    #Тело system-сообщения — шаблон "event:arg1:arg2" (см. routers/messenger._system).
    kind: Mapped[str] = mapped_column(String, default="text", nullable=True)
    #Вложение (см. Attachment). Пусто у обычных сообщений.
    attachment_id: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    #§D1: формат тела. markdown — рендерить Markdown-lite, plain — как есть (старые строки).
    body_format: Mapped[str] = mapped_column(String, default="markdown", nullable=True)
    #§D10: ключ идемпотентности от клиента (UUID). Повторный POST с тем же nonce возвращает
    #уже созданное сообщение — защита от дублей при ретраях/обрыве сети.
    client_nonce: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    #§D8: упоминания в тексте — [{"user_id":.., "silent": bool}, ...]. silent=true — пуш
    #НЕ шлём (только бейдж), обычное @Фамилия — шлём как всегда. Разбирается на отправке
    #(см. routers/messenger._parse_mentions), клиент подсвечивает по этому списку.
    mentions: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)


class MessageReaction(Base):
    """§D3: реакция-эмодзи на сообщение. Ключ — (сообщение, пользователь, эмодзи): один
    пользователь может поставить разные эмодзи, но каждую — один раз. НЕ в SYNC_MODELS."""
    __tablename__ = "message_reactions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    emoji: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class Reminder(Base):
    """§D19: напоминание, созданное пользователем из сообщения переписки.

    Срабатывание СОБЫТИЙНОЕ, без планировщика: при запросе своих уведомлений сервер
    материализует все просроченные напоминания этого пользователя в обычные NotifyEvent
    (см. routers/me.py). Так фича не требует ни cron, ни фонового цикла — а на боевом
    одноядерном VPS лишний вечный поток стоит дороже, чем проверка одной строки по индексу.
    Плата за это — напоминание видно с момента, когда человек откроет приложение, но
    уведомления он и так читает только там.

    Текст храним СНИМКОМ, а не ссылкой на сообщение: автор может его отредактировать или
    удалить, а напоминание должно остаться тем, на что человек рассчитывал.

    НЕ входит в SYNC_MODELS: мессенджер — онлайн-подсистема, десктопу таблица не нужна."""
    __tablename__ = "reminders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)      #чьё напоминание
    conversation_id: Mapped[str] = mapped_column(String, default="", nullable=True)        #куда вернуть по клику
    message_id: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    text: Mapped[str] = mapped_column(String, default="", nullable=True)                   #снимок текста сообщения
    remind_at: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)  #ISO UTC — когда напомнить
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    fired_at: Mapped[str] = mapped_column(String, default="", nullable=True)               #когда материализовано в событие


class Attachment(Base):
    """Вложение мессенджера: ТОЛЬКО метаданные. Самого файла у нас нет.

    Файл лежит в объектном хранилище и ходит туда-обратно МИМО нашего сервера (см.
    app/storage.py и docs/done/MESSENGER-ATTACHMENTS-PLAN.md): на боевой машине одно ядро и
    один процесс uvicorn, раздающий журнал, и прогонять через него файлы нельзя.

    ⚠️ `orphan_at` — когда у вложения не осталось ЖИВЫХ сообщений-ссылок. Удаление
    сообщения файл не стирает: сообщения у нас удаляются тумбстоуном ради модерации
    (жалоба обязана показать оригинал, и автор не должен заметать следы, удалив сообщение
    после жалобы). Файл — часть сообщения, правило то же.
    🔥 УБОРКИ ПО СРОКУ ПОКА НЕТ (сверено с кодом 17.10.2026): поле `orphan_at` никто не
    заполняет, и файлы мессенджера физически не удаляются никогда. Здесь стояло «объект
    стирает уборка по сроку» — обещание без вызывающего. Срок хранения вложений — решение
    по 152-ФЗ, его принимает владелец продукта; до тех пор файлы копятся.

    ⚠️ Ссылок может быть НЕСКОЛЬКО: пересылка ссылается на тот же файл, а не копирует его.
    Поэтому сирота считается по числу живых ссылок, а не по «удалили сообщение».

    НЕ входит в SYNC_MODELS: мессенджер — онлайн-подсистема (§5.4)."""
    __tablename__ = "attachments"
    id: Mapped[str] = mapped_column(String, primary_key=True)                 #att:<uuid4>
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    uploader_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    name: Mapped[str] = mapped_column(String, default="", nullable=True)                     #исходное имя, для скачивания
    size: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    mime: Mapped[str] = mapped_column(String, default="", nullable=True)
    storage_key: Mapped[str] = mapped_column(String, default="", nullable=True)              #путь объекта в хранилище
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    ready: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)                #загрузка подтверждена клиентом
    orphan_at: Mapped[str] = mapped_column(String, default="", nullable=True)                #когда осталось ноль ссылок


class MessageEdit(Base):
    """§D11: история редактирования — текст ДО правки. Нужна модерации: автор мог
    исправить сообщение после жалобы, и тикет должен показывать оригинал. НЕ в SYNC_MODELS."""
    __tablename__ = "message_edits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    body_before: Mapped[str] = mapped_column(String, default="", nullable=True)
    edited_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class MessageTemplate(Base):
    """Шаблон быстрого ответа преподавателя («Работа принята», «Исправьте ошибки») —
    личный набор, вставляется в композер одним кликом. НЕ в SYNC_MODELS (деталь той же
    онлайн-подсистемы мессенджера)."""
    __tablename__ = "message_templates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    body: Mapped[str] = mapped_column(String, default="", nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class CuratorReport(Base):
    """§12 плана: отчёт куратора об успеваемости группы для родителей (команда `/отчет`
    в канале «Отчёты · Группа»). Кнопка «Отчёт №N» — «вечная»: не хранит вычисленные
    цифры (те считаются ЖИВЬЁМ через curator_report.collect_group при каждом открытии),
    а только ГРАНИЦУ снимка — термин + дату создания включительно, чтобы отчёт не «дрейфовал»
    при появлении новых занятий после его выпуска. `archived` ставит rollover семестра
    (см. routers/web.py::admin_term_rollover) — новый /отчет уже не берёт старый термин,
    а старые кнопки в списке помечаются как архивные (не удаляются, см. §12 запрос
    «кнопки должны быть вечными»). НЕ в SYNC_MODELS (та же онлайн-подсистема мессенджера)."""
    __tablename__ = "curator_reports"
    id: Mapped[str] = mapped_column(String, primary_key=True)          #rpt:{group}|{seq}
    group_name: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    seq: Mapped[int] = mapped_column(Integer, default=0, nullable=True)               #номер по порядку от 1, свой на группу
    year: Mapped[str] = mapped_column(String, default="", nullable=True)              #термин НА МОМЕНТ создания отчёта
    semester: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    cutoff_date: Mapped[str] = mapped_column(String, default="", nullable=True)       #"ДД.ММ.ГГГГ" — занятия ПОСЛЕ неё не входят
    conversation_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    message_id: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="", nullable=True)        #id куратора
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class UserStatus(Base):
    """§D7: статус пользователя ПОВЕРХ presence (online/оффлайн уже даёт events.online()).
    kind='' — статуса нет, показываем просто presence; иначе dnd/studying/away — накладка
    поверх неё. custom_text — только у преподавателя (см. routers/messenger.py). НЕ в
    SYNC_MODELS: серверная деталь той же online-подсистемы, что и presence."""
    __tablename__ = "user_statuses"
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, default="", nullable=True)
    custom_text: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class BlockedUser(Base):
    """Блокировка ЧЕЛОВЕК↔ЧЕЛОВЕК (личное решение, НЕ модерация). Заблокированный не может
    написать заблокировавшему в личку и не видит его сообщений; беседа перестаёт создаваться
    заново. НЕ в SYNC_MODELS — как весь мессенджер.

    ⚠️ ОТЛИЧАТЬ ОТ СОСЕДЕЙ, иначе разведётся четвёртая копия одного и того же:
    • `MutedUser` — наказание МОДЕРАЦИЕЙ, действует на весь продукт;
    • `ConversationIgnore` — «скрыть сообщения этого участника У СЕБЯ В ЭТОЙ беседе»,
      текст сервер всё равно отдаёт, прячет клиент, писать человек по-прежнему может;
    • `MessageHidden` — «удалить у себя» одно уже существующее сообщение;
    • здесь — ЗАПРЕТ ПИСАТЬ, и проверяет его СЕРВЕР.

    ⚠️ Блокировка ОДНОСТОРОННЯЯ и МОЛЧАЛИВАЯ: заблокированному не сообщают. Иначе она
    превращается в способ объявить человеку «ты мне неприятен» — то же решение, что у
    Telegram и Discord. Поэтому и отказ при отправке общий («сообщение не доставлено»),
    а не «вас заблокировали».
    ⚠️ Блокировка НЕ действует на общие группы и каналы: там человек пишет всем сразу, и
    запрет означал бы, что один участник вычёркивает другого из учебной беседы. Для этого
    есть модерация, а для «не хочу видеть» — `ConversationIgnore`."""
    __tablename__ = "blocked_users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    blocker_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)   #кто заблокировал
    blocked_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)   #кого заблокировали
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class UserReport(Base):
    """Жалоба на ПРОФИЛЬ человека (не на сообщение) — отдельная очередь модерации.

    🔑 ОТДЕЛЬНАЯ ТАБЛИЦА, А НЕ `target_kind` В `MessageReport`, и причина не в чистоте.
    У жалобы на сообщение есть `message_id`, `conversation_id` и СНИМОК текста — то, ради
    чего её и читают. У жалобы на профиль ничего этого нет и быть не может, зато есть своё:
    на какое поле профиля жалуются (имя, «о себе», аватарка, баннер) и его снимок. Сложив их
    в одну таблицу, мы получили бы строку, где половина колонок всегда пуста, и КАЖДАЯ
    выборка очереди обязана была бы помнить, какая именно половина. Первая забывшая — это
    жалоба, показанная модератору без содержимого.

    ⚠️ Снимок обязателен по той же причине, что у `MessageReport`: пока тикет ждёт разбора,
    человек успевает переписать «о себе», и модератор увидит невинный текст.
    ⚠️ Не в SYNC_MODELS (весь мессенджер и модерация — серверные)."""
    __tablename__ = "user_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reported_user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    reporter_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    reason_code: Mapped[str] = mapped_column(String, default="other", nullable=True)
    description: Mapped[str] = mapped_column(String, default="", nullable=True)
    #На что именно жалуются и как оно выглядело в момент жалобы.
    field: Mapped[str] = mapped_column(String, default="profile", nullable=True)          #profile|name|bio|avatar|banner
    snapshot: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    status: Mapped[str] = mapped_column(String, default="open", index=True, nullable=True)   #open|in_review|resolved|dismissed
    handled_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    handled_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    resolution_note: Mapped[str] = mapped_column(String, default="", nullable=True)


class MessageHidden(Base):
    """«Удалить у себя»: сообщение скрыто у конкретного пользователя (на других не влияет)."""
    __tablename__ = "message_hidden"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)


class MessageReport(Base):
    """Жалоба на сообщение = ТИКЕТ модерации (см. MESSENGER-PLAN.md §6.7, §10). Хранит СНИМОК
    текста, чтобы контекст жил, даже если сообщение потом удалят. НЕ в SYNC_MODELS."""
    __tablename__ = "message_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[int] = mapped_column(Integer, index=True, default=0, nullable=True)
    #На ЧТО жалоба. Появилось с активностями (PLAN-ACTIVITIES §8.3): преподаватель может
    #пожаловаться админу на отзыв среза понимания, и это НЕ сообщение — `message_id` там
    #хранит id строки activity_feedback. Умолчание "message" оставляет все прежние тикеты
    #ровно тем, чем они были. ⚠️ Колонка в СУЩЕСТВУЮЩУЮ таблицу — нужен идемпотентный
    #ALTER в db.py (`create_all` досоздаёт только целые таблицы), см. §10 CLAUDE.md.
    target_kind: Mapped[str] = mapped_column(String, default="message", nullable=True)    #message | activity_feedback
    conversation_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    message_snapshot: Mapped[str] = mapped_column(String, default="", nullable=True)      #текст на момент жалобы
    reporter_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    reported_user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    reason_code: Mapped[str] = mapped_column(String, default="other", nullable=True)      #spam|harassment|threats|fraud|illegal|flood|other
    description: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    status: Mapped[str] = mapped_column(String, default="open", index=True, nullable=True)  #open | in_review | resolved | dismissed
    handled_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    handled_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    resolution_note: Mapped[str] = mapped_column(String, default="", nullable=True)


class SupportTicket(Base):
    """Обращение в модерацию = ТИКЕТ (12.09.2026).

    🔑 ТРЕТЬЯ ТАБЛИЦА, А НЕ ФЛАГ В `MessageReport`, и причина та же, по которой отдельно
    живёт `UserReport`. У жалобы на сообщение есть `message_id` и снимок текста, у жалобы
    на профиль — поле профиля и его снимок, а у обращения нет ни того, ни другого: у него
    есть БЕСЕДА, категория, срочность и тот, кто взял его в работу. Сложив их в одну
    таблицу, мы получили бы строку, где две трети колонок всегда пусты, и каждая выборка
    очереди обязана была бы помнить, какая именно треть. Первая забывшая — это обращение,
    показанное модератору без содержимого.

    ⚠️ Беседа одна на человека (`mod:{user_id}`), а тикетов по ней МНОГО: закрытый тикет
    не удаляет переписку, и следующее обращение заводит новый. Иначе история разбора
    склеивалась бы в один бесконечный тикет, и «когда это закрыли» ответить было бы нечем.
    ⚠️ Не в SYNC_MODELS — весь мессенджер и модерация серверные."""
    __tablename__ = "support_tickets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    #Категория из закрытого списка (`moderation.SUPPORT_CATEGORIES`).
    category: Mapped[str] = mapped_column(String, default="other", nullable=True)
    #🔴 СРОЧНОСТЬ. Поднимают её два случая: человек выбрал «другое» (значит наш список
    #его случай не описывает) и человек прямо попросил живого человека. И то и другое
    #означает, что автоответчик больше не помогает, а мешает.
    urgent: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=True)
    status: Mapped[str] = mapped_column(String, default="open", index=True, nullable=True)   #open | in_review | resolved
    created_at: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    #Кто взял в работу. Номер модератора не дублируем: он живёт у пользователя и меняться
    #не должен — вторая копия разошлась бы молча.
    claimed_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    claimed_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    resolved_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    resolved_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    resolution_note: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Когда человек написал в последний раз — по нему считается «умное» закрытие.
    last_user_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class MutedUser(Base):
    """Глобальный мьют пользователя МОДЕРАЦИЕЙ: он не может отправлять сообщения и создавать
    беседы в мессенджере (см. routers/messenger.py). Отдельная СЕРВЕРНАЯ таблица (НЕ в
    SYNC_MODELS): состояние мьюта не должно уезжать на десктоп обычным pull — мессенджер
    целиком онлайновый, а _row_to_dict синка отдал бы неизвестную десктопу колонку. Наличие
    строки = замьючен; снятие мьюта = удаление строки."""
    __tablename__ = "muted_users"
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    muted_by: Mapped[str] = mapped_column(String, default="", nullable=True)              #логин того, кто наложил мьют
    muted_by_role: Mapped[str] = mapped_column(String, default="", nullable=True)         #admin | moderator — кто именно
    muted_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #🔥 СРОК. Пустая строка = бессрочно (прежнее поведение всех уже наложенных мьютов:
    #у существующих строк колонки нет, ALTER даёт им "" — то есть обновление не
    #освобождает молча никого, кого уже наказали). Иначе ISO UTC, и по его наступлении
    #мьют снимается САМ — см. _common._is_muted, где это единственная точка проверки.
    #⚠️ Планировщика здесь нет и не надо: срок проверяется при ЧТЕНИИ, тем же приёмом,
    #что у напоминаний (_fire_due_reminders). Фоновый поток на одноядерном бою — цена
    #заметно выше пользы, а «снять вовремя» и «снять к моменту, когда человек написал»
    #для мьюта неотличимы: узнать о снятии можно только попыткой отправить сообщение.
    muted_until: Mapped[str] = mapped_column(String, default="", nullable=True)
    reason: Mapped[str] = mapped_column(String, default="", nullable=True)                #видна САМОМУ замьюченному


class UserMFA(Base):
    """Второй фактор входа (одноразовый код из приложения). СЕРВЕРНАЯ таблица.

    ⚠️ НЕ в SYNC_MODELS, и это решение, а не недосмотр. Синхронизация разослала бы
    секрет второго фактора на КАЖДЫЙ компьютер, где человек открывал программу, —
    то есть размножила бы то единственное, что должно существовать в одном месте.
    Побочно: у синка нет понятия «эта колонка не для десктопа», он отдаёт строку
    целиком.

    Следствие названо честно: ОФЛАЙНОВЫЙ вход администратора в программе остаётся
    однофакторным. Его вторым фактором служит сама машина — она проходит барьер
    устройства (§4.11, для десктопа он жёсткий) и держит локальную базу под
    шифрованием ключом этого компьютера. Онлайн-вход, то есть любой вход через
    боевой сервер, второй фактор требует.

    Новая ТАБЛИЦА заводится `create_all` сама — ручной ALTER нужен только для новой
    КОЛОНКИ в существующей таблице (см. db.py).
    """
    __tablename__ = "user_mfa"
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    #Секрет base32. Лежит в базе, которая на бою зашифрована целиком (SQLCipher).
    secret: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Пока не подтверждён кодом — фактор НЕ действует. Иначе человек, начавший
    #настройку и закрывший вкладку, запер бы себя навсегда: секрет в базе есть,
    #а в телефоне его нет.
    confirmed_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Номер последнего использованного шага времени. Защита от повтора: код живёт
    #30 секунд, и подсмотренный через плечо иначе годился бы весь этот срок.
    last_step: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    #Коды восстановления — ТОЛЬКО хеши, json-список. Открытый текст здесь был бы
    #вторым паролем, лежащим рядом с первым.
    recovery_hashes: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)
    recovery_used: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Кто и когда сбрасывал — для журнала аудита и разбора «почему у меня не просит».
    reset_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    reset_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class UserIssuedCredential(Base):
    """Стартовый пароль, выданный человеку колледжем (4.0, «Выкатить данные групп»).

    🔑 ОТДЕЛЬНАЯ ТАБЛИЦА, А НЕ КОЛОНКА В `users`. `users` входит в SYNC_MODELS, и синк
    отдаёт строку ЦЕЛИКОМ: колонка там уехала бы шифротекстом пароля на каждый
    компьютер, где открывали программу, и в каждую резервную копию справочников. Здесь
    её нет ни в синке, ни в `data_transfer` — выгрузка справочников о таблице не знает.

    ⚠️ ГРАНИЦА: здесь лежит ТОЛЬКО пароль, который выдал колледж (сгенерированный или
    набранный администратором). Пароль, придуманный самим человеком, не виден никому
    никогда. Держится это не обещанием, а сверкой: `hash_digest` — отпечаток хеша,
    действовавшего в момент выдачи. Хеш стал другим (человек сменил пароль сам, по ссылке
    из письма, любым путём — даже тем, о котором эта таблица не знает) — `secret`
    стирается при первом же обращении (`issued_credentials.state`).

    ⚠️ Строку при стирании НЕ удаляем: пустой `secret` + `changed_at` значит «студент
    сменил пароль», а отсутствие строки — «стартовый пароль не выдавался». Это разные
    ответы администратору, и склеивать их нельзя.
    """
    __tablename__ = "user_issued_credentials"
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    #Шифротекст «Кузнечика» (`gost.encrypt`) — тот же механизм, что у телефонов в
    #заявках. Пусто — пароль больше не выданный (сменён человеком).
    secret: Mapped[str] = mapped_column(String, default="", nullable=True)
    #sha256 от `users.password_hash` в момент выдачи. Сам хеш сюда не копируем: второй
    #экземпляр хеша пароля — ещё одно место, откуда его можно унести.
    hash_digest: Mapped[str] = mapped_column(String, default="", nullable=True)
    issued_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    issued_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    changed_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class UserContact(Base):
    """Почта и телефон для защиты входа (4.0). СЕРВЕРНАЯ таблица, НЕ в SYNC_MODELS.

    Две пары полей, и путать их нельзя:
      • `admin_*` — то, что человек сообщил колледжу лично (вписывает администратор);
      • `self_*` — то, что человек указал сам в своём профиле.
    Сверка двух пар — повод спросить студента, не угнали ли аккаунт: угнавший меняет
    СВОЮ пару, а до записи в деканате он не дотянется.

    ⚠️ Почему не колонки в `users`: синк разослал бы контакты всех студентов на каждый
    компьютер программы (строка `users` уходит целиком), а это ПДн, которым на чужом ПК
    делать нечего. Поэтому же всё, кроме меток времени, лежит «Кузнечиком».
    ⚠️ Подтверждённой считается только СВОЯ почта, и только кодом из письма: на
    неподтверждённую код входа не пошлёшь — он уйдёт тому, кто её вписал.
    """
    __tablename__ = "user_contacts"
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    self_email: Mapped[str] = mapped_column(String, default="", nullable=True)
    self_email_verified_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    self_phone: Mapped[str] = mapped_column(String, default="", nullable=True)
    admin_email: Mapped[str] = mapped_column(String, default="", nullable=True)
    admin_phone: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Незавершённое подтверждение почты: адрес, HMAC кода и срок. Код в открытом виде
    #не храним — база ходит в резервные копии.
    pending_email: Mapped[str] = mapped_column(String, default="", nullable=True)
    pending_mac: Mapped[str] = mapped_column(String, default="", nullable=True)
    pending_expires_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class TrustedDevice(Base):
    """Устройство, которому человек разрешил «доверять» (галочка на форме входа, 4.0).

    Что это даёт: вход с него не требует кода из письма, а сессия живёт без срока, пока
    человек не вышел. Вышел — устройство остаётся доверенным ещё 15 дней
    (`logged_out_at`), и вход в этот срок снова без кода; не вернулся за 15 дней —
    доверие снимается.

    ⚠️ Опознание — по СЕКРЕТУ, выданному устройству, а не по `X-Device-Id`: тот
    приходит в каждом запросе открытым текстом и подделывается одной строкой. Здесь
    лежит только sha256 секрета — утёкшая база не даёт притвориться чужим устройством.
    Серверная деталь доступа — НЕ в SYNC_MODELS.
    """
    __tablename__ = "trusted_devices"
    id: Mapped[str] = mapped_column(String, primary_key=True)                #случайный публичный id
    login: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    token_hash: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    last_login_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Когда человек ВЫШЕЛ с этого устройства. Пусто — сейчас вошёл (или не выходил).
    logged_out_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    user_agent: Mapped[str] = mapped_column(String, default="", nullable=True)
    ip: Mapped[str] = mapped_column(String, default="", nullable=True)


class UserNote(Base):
    """Личная заметка о человеке (Discord-style «Notes») — видна ТОЛЬКО автору, даже если
    заметка о самом себе (self-note, «памятка себе» на своей же карточке профиля — так
    просил заказчик, отдельно не выпиливаем этот случай). Ключ (author_id, about_user_id):
    один автор — одна заметка про конкретного человека, повторное сохранение перезаписывает.
    НЕ в SYNC_MODELS: та же онлайн-подсистема карточки профиля/мессенджера, что и остальное
    в этом файле ниже User/Group — офлайн-десктопу заметка не нужна."""
    __tablename__ = "user_notes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    author_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    about_user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    text: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class Activity(Base):
    """Активность в беседе — совместное действие участников (docs/done/PLAN-ACTIVITIES.md).

    Живёт в БЕСЕДЕ, а не в учебной группе: у `Conversation` связи с `Group` нет вовсе,
    чат-группа это просто список людей. НЕ в SYNC_MODELS — как весь мессенджер: офлайн-
    десктопу активности не нужны, внутрь программы они приезжают прокси-префиксом
    `/web/messenger` (desktop/local_api.py).

    ⚠️ `id` — uuid, а НЕ составной ключ с именем беседы/группы. Имя группы в пути URL уже
    стоило поломки всех отчётов на группах со слэшем («К74/1» → `%2F` → Starlette
    раскодирует ДО роутинга, и путь распадается на лишний сегмент). В путь идёт только uuid.
    """
    __tablename__ = "activities"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #act:{uuid4().hex}
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    kind: Mapped[str] = mapped_column(String, default="", nullable=True)                  #board|quiz|contest|poll|pulse|timer
    host_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)   #кто запустил
    title: Mapped[str] = mapped_column(String, default="", nullable=True)                 #что показывать в карточке ленты
    params: Mapped[Any] = mapped_column(JSON, default=dict, nullable=True)                #параметры категории
    status: Mapped[str] = mapped_column(String, index=True, default="running", nullable=True)   #running | finished
    started_at: Mapped[str] = mapped_column(String, default="", nullable=True)            #ISO, ставит СЕРВЕР
    finished_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    message_id: Mapped[int] = mapped_column(Integer, default=0, nullable=True)            #карточка-кнопка в ленте


class QuizSet(Base):
    """Викторина — набор вопросов в библиотеке преподавателя. НЕ в SYNC_MODELS."""
    __tablename__ = "quiz_sets"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #quiz:{uuid4().hex}
    author_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    description: Mapped[str] = mapped_column(String, default="", nullable=True)
    tags: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)                  #нормализованные (регистр/пробелы)
    #private — только автору; college — всем преподавателям колледжа; stock — стартовые
    #(ознакомительные, чтобы первый открывший не увидел пустой экран).
    visibility: Mapped[str] = mapped_column(String, index=True, default="private", nullable=True)
    #Цепочка копий: оригинал → копия 1 → копия 2. Чужую викторину нельзя править — её
    #копируют себе, и parent_id хранит, откуда она взялась.
    parent_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    #Ограничение времени на ВЕСЬ тест, секунды. 0 — без ограничения (так было всегда).
    #Счётчик у студента идёт от ОТКРЫТИЯ теста, а не от запуска активности: человек мог
    #зайти в беседу через десять минут после старта, и общий отсчёт съел бы его время.
    time_limit_s: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    #Для какой категории набор: 'quiz' (обычная викторина) или 'contest' (соревнование).
    #Библиотеки РАЗДЕЛЬНЫЕ — у категорий разные допустимые типы заданий и разный смысл,
    #и общий список заставлял преподавателя гадать, что откуда запускается.
    kind: Mapped[str] = mapped_column(String, index=True, default="quiz", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    deleted: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=True)   #мягкое удаление


class QuizQuestion(Base):
    """Вопрос викторины. `type`: single|multi|order|match (см. PLAN-ACTIVITIES §8.4)."""
    __tablename__ = "quiz_questions"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #qq:{uuid4().hex}
    quiz_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    order_no: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    type: Mapped[str] = mapped_column(String, default="single", nullable=True)
    text: Mapped[str] = mapped_column(String, default="", nullable=True)
    points: Mapped[int] = mapped_column(Integer, default=1, nullable=True)


class QuizOption(Base):
    """Вариант ответа.

    🔒 `is_correct` / `correct_position` / `match_key` — КЛЮЧ. Он не покидает сервер для
    студента: эндпоинт выдачи вопросов имеет два режима (см. routers/activities.py
    `_question_out`), и режим студента эти поля не кладёт вовсе. Проверять ответы на
    клиенте нельзя ни при каких условиях — для локальной проверки нужен ключ, а любой
    студент прочитает его в инструментах разработчика до начала."""
    __tablename__ = "quiz_options"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #qo:{uuid4().hex}
    question_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    order_no: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    text: Mapped[str] = mapped_column(String, default="", nullable=True)
    is_correct: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)        #single|multi
    match_key: Mapped[str] = mapped_column(String, default="", nullable=True)             #match: с чем сопоставляется
    correct_position: Mapped[int] = mapped_column(Integer, default=0, nullable=True)      #order: верное место (1..N)


class ActivityResult(Base):
    """Итог участника по активности.

    Уникальность по паре (activity_id, user_id) держит КОД (upsert в
    `activity_grading.save_result`), а не составной первичный ключ: строка нужна с
    автоинкрементным id для единообразия с остальными таблицами мессенджера. Смысл тот
    же — повторная отправка ЗАМЕНЯЕТ результат, а не создаёт второй: дрогнувшая сеть не
    должна сдваивать результат теста."""
    __tablename__ = "activity_results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    activity_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    score: Mapped[float] = mapped_column(Float, default=0.0, nullable=True)
    correct_count: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    total_count: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    answers: Mapped[Any] = mapped_column(JSON, default=dict, nullable=True)               #что именно ответил — для разбора
    finished_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=True)


class ActivityFeedback(Base):
    """Срез понимания (1–10) + «что именно непонятно».

    🔑 `user_id` ХРАНИТСЯ, но преподавателю не отдаётся НИКОГДА (`_feedback_out` не кладёт
    его ни в одно поле). Хранить обязательно: у отзыва есть кнопка жалобы, и жалоба уходит
    АДМИНУ — без автора она никуда не ведёт. Скрывает автора интерфейс преподавателя, а не
    база, поэтому студенту пишем «преподаватель не увидит, кто это написал», а не
    «анонимно»: первое правда, второе нет, и первая же разобранная жалоба это вскроет."""
    __tablename__ = "activity_feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    activity_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    score_1_10: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    reason_code: Mapped[str] = mapped_column(String, default="", nullable=True)
    custom_text: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class BoardArtifact(Base):
    """Сохранённая доска — ШТРИХАМИ, а не картинкой.

    Файлового хранилища в проекте нет вообще (картинки живут data:-строками в JSON), и
    PNG доски — это сотни килобайт base64 в теле сообщения: раздутая таблица и лишний
    трафик при каждой загрузке ленты. Плюс продолжить рисование можно ТОЛЬКО штрихами —
    поверх растра рисуют заново."""
    __tablename__ = "board_artifacts"
    id: Mapped[str] = mapped_column(String, primary_key=True)              #board:{uuid4().hex}
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    activity_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    author_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    sheet: Mapped[str] = mapped_column(String, default="blank", nullable=True)            #blank | grid | lined
    strokes: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


# ── Трекер задач беседы (05.10.2026, просьба Ярослава) ───────────────────────────────
# Владелец группы или канала включает трекер в настройках беседы — у всех участников
# появляется кнопка, открывающая доску. Планка задана прямо: «на уровне Яндекс Трекера».
# Отсюда состав: в беседе несколько «работ» (у Трекера это очереди) со своим КЛЮЧОМ, у
# задачи — номер вида «KURS-12», тип, статус-колонка, приоритет, исполнители, дата начала
# и срок, оценка и затраченное время, метки, чек-лист, подзадачи, связи, комментарии и
# история изменений.
#
# ⚠️ ВСЁ ЭТО — ЧАСТЬ МЕССЕНДЖЕРА, и правила у него те же:
#   • в SYNC_MODELS НЕ входит: мессенджер — онлайн-подсистема (§5.4), внутри программы
#     его запросы пересылаются на бой по префиксу `/web/messenger` — ручки трекера лежат
#     под ним же и покрыты пересылкой без единой правки десктопа;
#   • служебных полей синка (deleted, change_seq) нет: удаление — настоящее, истина всегда
#     на сервере, конфликтов LWW между копиями не бывает.
#
# 🔑 ТАБЛИЦЫ НОВЫЕ, И ЭТО НЕ СЛУЧАЙНОСТЬ. Признак «трекер включён» — строка в
# `tracker_settings`, а НЕ колонка в `conversations`: новая колонка в существующей таблице
# требует ручного идемпотентного ALTER (create_all её не создаст, и на бою это отказ,
# которого не видно в тестах), а новая таблица заводится сама. Заодно ни одна из двух
# десятков выборок бесед не узнала о новом поле — им оно не нужно.


class TrackerSettings(Base):
    """Трекер беседы: включён ли и кто вправе вести задачи. Одна строка на беседу."""
    __tablename__ = "tracker_settings"
    conversation_id: Mapped[str] = mapped_column(String, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    #Ставить и править задачи может КАЖДЫЙ участник (а не только владелец, админы беседы
    #и роли с правом `tracker`). Выключено по умолчанию: в учебной группе на тридцать
    #человек «каждый назначает каждому» — готовый способ завалить людей уведомлениями.
    #Небольшой команде, собравшейся на курсовую, владелец включает одним тумблером.
    open_edit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_by: Mapped[str] = mapped_column(String, default="", nullable=True)


class TrackerProject(Base):
    """«Работа» — проект внутри беседы (очередь в терминах Яндекс Трекера)."""
    __tablename__ = "tracker_projects"
    id: Mapped[str] = mapped_column(String, primary_key=True)               #trkp:{uuid} — выдаёт клиент
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    #Ключ работы: «KURS» → задачи «KURS-1», «KURS-2». Латиница и цифры, уникален в
    #беседе, после создания НЕ меняется — на номер задачи ссылаются в переписке, и
    #переименованный ключ превратил бы все эти ссылки в мёртвые.
    key: Mapped[str] = mapped_column(String, default="", nullable=True)
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    description: Mapped[str] = mapped_column(String, default="", nullable=True)
    color: Mapped[str] = mapped_column(String, default="", nullable=True)                  #id пресета палитры, не CSS-строка
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)
    #Метки работы: [{"id", "title", "color"}]. JSON, а не таблица: меток десяток, живут
    #они только вместе с работой и отдельно нигде не ищутся.
    labels: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)
    #Счётчик номеров задач ЭТОЙ работы. Растёт только вверх: номер удалённой задачи не
    #переиспользуется — «KURS-7» в старом сообщении не должен вдруг начать значить другое.
    task_seq: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class TrackerColumn(Base):
    """Колонка доски = статус задачи. Тип (`kind`) говорит, считать ли задачу сделанной."""
    __tablename__ = "tracker_columns"
    id: Mapped[str] = mapped_column(String, primary_key=True)               #trkc:{uuid}
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    project_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    kind: Mapped[str] = mapped_column(String, default="todo", nullable=True)               #todo | doing | review | done
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=True)


class TrackerTask(Base):
    """Задача. Исполнители — отдельной таблицей (`TrackerAssignee`)."""
    __tablename__ = "tracker_tasks"
    id: Mapped[str] = mapped_column(String, primary_key=True)               #trkt:{uuid}
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    project_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    column_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    number: Mapped[int] = mapped_column(Integer, default=0, nullable=True)                 #«12» из «KURS-12» — сквозной в работе
    kind: Mapped[str] = mapped_column(String, default="task", nullable=True)               #task | bug | improvement | epic | milestone
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    description: Mapped[str] = mapped_column(String, default="", nullable=True)
    priority: Mapped[str] = mapped_column(String, default="normal", nullable=True)         #trivial | minor | normal | critical | blocker
    #Дата начала и срок: «ГГГГ-ММ-ДД» либо «ГГГГ-ММ-ДДTЧЧ:ММ» — МЕСТНОЕ время того, кто
    #ставил. Часовой пояс не храним намеренно: колледж в одном поясе, а «сдать до пятницы
    #18:00» — это 18:00 на стене аудитории, и перевод через UTC сдвигал бы срок у
    #смотрящего из дома.
    start_date: Mapped[str] = mapped_column(String, default="", nullable=True)
    deadline: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Учёт времени, в ЧАСАХ: оценка («сколько займёт») и затрачено («сколько ушло»).
    estimate: Mapped[float] = mapped_column(Float, default=0, nullable=True)
    spent: Mapped[float] = mapped_column(Float, default=0, nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    labels: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)                 #id меток работы
    checklist: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)              #[{"id", "text", "done"}]
    #Подзадача: id родителя из ТОЙ ЖЕ работы ('' — задача верхнего уровня).
    parent_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    #Связи с другими задачами беседы: [{"type": blocks|depends|relates, "task_id"}].
    #Хранятся у одной стороны; обратную сторону («блокируется задачей…») показывает клиент.
    links: Mapped[Any] = mapped_column(JSON, default=list, nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    completed_at: Mapped[str] = mapped_column(String, default="", nullable=True)           #когда попала в колонку «done»


class TrackerAssignee(Base):
    """Исполнитель задачи.

    Отдельная таблица, а не список в задаче: «мои задачи» ищутся по индексу, а кто и
    когда назначил — это и есть содержимое письма исполнителю."""
    __tablename__ = "tracker_assignees"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    task_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    user_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    assigned_by: Mapped[str] = mapped_column(String, default="", nullable=True)
    assigned_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class TrackerComment(Base):
    """Комментарий к задаче. Удаляется по-настоящему: в отличие от сообщения чата, на
    комментарий нельзя пожаловаться, и хранить его «для модерации» незачем."""
    __tablename__ = "tracker_comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    task_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    author_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    #Метка клиента: по ней повтор пачки после обрыва связи не удваивает комментарий
    #(клиент не знает, дошла ли первая попытка, и честно присылает её снова).
    client_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    body: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class TrackerActivity(Base):
    """История изменений задачи: кто, когда и что поменял.

    Пишется сервером при сохранении, руками не правится и не удаляется (кроме как
    вместе с задачей). `data` — подробности события: {"field", "old", "new"} у смены
    поля, {"from", "to"} у перехода между колонками, {"user_id", "name"} у назначения."""
    __tablename__ = "tracker_activity"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    task_id: Mapped[str] = mapped_column(String, index=True, default="", nullable=True)
    actor_id: Mapped[str] = mapped_column(String, default="", nullable=True)
    kind: Mapped[str] = mapped_column(String, default="", nullable=True)                   #created | moved | assigned | unassigned | changed | commented
    data: Mapped[Any] = mapped_column(JSON, default=dict, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


def direct_conversation_id(uid_a: str, uid_b: str) -> str:
    """Детерминированный id личного чата — чтобы пара не плодила дубли (ищем по нему перед
    созданием). Порядок id участников не важен: сортируем."""
    lo, hi = sorted([uid_a or "", uid_b or ""])
    return f"direct:{lo}|{hi}"


# ── КУРСЫ (учебные курсы: структура, материалы, задания; аналог «Курсы» портала) ──────
# 🔒 СЕРВЕРНАЯ подсистема, как мессенджер: НЕ в SYNC_MODELS. Курсы контентные (материалы —
# файлы/ссылки), офлайн-синк им не нужен и файлы по нему возить нельзя; на десктопе-онлайн
# приходят через тот же REST. Все пять — НОВЫЕ таблицы, поэтому create_all заводит их сам
# (ручной идемпотентный ALTER в db.py нужен ТОЛЬКО для новых КОЛОНОК в существующих таблицах,
# см. §10 CLAUDE.md — здесь его заводить не надо).
class Course(Base):
    """Учебный курс по предмету для группы. Автор(ы) — преподаватель(и) (CourseAuthor).
    Виден студентам своей группы, авторам и админу. Архивируется (`archived`), жёстко не
    удаляется: на материалы/задания могут быть ссылки, а история курса — учебный документ."""
    __tablename__ = "courses"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)
    subject: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)      #предмет курса
    group_name: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)   #для какой учебной группы
    description: Mapped[str] = mapped_column(String, default="", nullable=True)
    created_by: Mapped[str] = mapped_column(String, default="", nullable=True)               #user.id создателя
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    updated_at: Mapped[str] = mapped_column(String, default="", nullable=True)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class CourseAuthor(Base):
    """Автор курса (преподаватель). M2M курс↔преподаватель; создатель добавляется первым."""
    __tablename__ = "course_authors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int | None] = mapped_column(Integer, index=True)
    teacher_id: Mapped[str] = mapped_column(String, default="", index=True, nullable=True)   #user.id преподавателя
    added_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class CourseSection(Base):
    """Раздел структуры курса — нумерованный пункт списка «Структура курса»."""
    __tablename__ = "course_sections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int | None] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=True)                 #порядок (№ п/п)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class CourseMaterial(Base):
    """Материал курса: `kind='link'` (url), `kind='text'` (пояснение в title/url) и
    `kind='file'` — файл через инфраструктуру вложений мессенджера (`app/storage.py`);
    в `file_path` тогда лежит id вложения (`att:<hex>`), владелец которого — `course:<id>`
    (аудит F-26, `routers/web/courses.py`)."""
    __tablename__ = "course_materials"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int | None] = mapped_column(Integer, index=True)
    section_id: Mapped[int] = mapped_column(Integer, default=0, nullable=True)               #0 — материал вне раздела
    kind: Mapped[str] = mapped_column(String, default="link", nullable=True)                #link | file | text
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    url: Mapped[str] = mapped_column(String, default="", nullable=True)                     #для link
    file_path: Mapped[str] = mapped_column(String, default="", nullable=True)               #для file: id вложения att:<hex>
    position: Mapped[int] = mapped_column(Integer, default=0, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class CourseAssignment(Base):
    """Задание курса (таблица «Задания»): что сдать и до какого срока, кто выдал."""
    __tablename__ = "course_assignments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    course_id: Mapped[int | None] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String, default="", nullable=True)
    description: Mapped[str] = mapped_column(String, default="", nullable=True)
    due_date: Mapped[str] = mapped_column(String, default="", nullable=True)                #срок ('ДД.ММ.ГГГГ' или ISO)
    teacher_id: Mapped[str] = mapped_column(String, default="", nullable=True)              #кто выдал (user.id)
    url: Mapped[str] = mapped_column(String, default="", nullable=True)                     #прикреплённая ссылка (файл — потом)
    created_at: Mapped[str] = mapped_column(String, default="", nullable=True)


class UserAchievement(Base):
    """Открытая пользователем ачивка (пасхалки, docs/done/PLAN-EASTER-EGGS.md).

    ⚠️ Таблицы-справочника ачивок здесь НЕТ намеренно, хотя план её называл. Название,
    описание, значок и редкость — статика, и держать её в БД значит завести вторую
    копию того, что уже лежит в `web/src/config/achievements.js`, плюс миграцию на
    каждую новую пасхалку и перевод, которого в БД взяться неоткуда. Сервер хранит
    только ФАКТ открытия и сверяет id с белым списком `easter_eggs.ACHIEVEMENT_IDS` —
    иначе в профиль можно было бы протащить произвольную строку и показать её другим.

    ОНЛАЙН-ONLY: не в SYNC_MODELS, как весь мессенджер. Офлайн ачивки не выдаются.

    `showcase` — «показывать в моём профиле». Это ПУБЛИЧНОЕ поле: отмеченные ачивки
    видят другие люди, открывшие карточку. Поэтому список того, что показывать,
    выбирает сам человек, а не мы за него."""
    __tablename__ = "user_achievements"
    user_id: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    achievement_id: Mapped[str] = mapped_column(String, primary_key=True)
    unlocked_at: Mapped[str] = mapped_column(String, default="", nullable=True)             #ISO UTC, ставит сервер
    showcase: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)


class EasterEggLog(Base):
    """След срабатывания пасхалки — против того, чтобы одна и та же лезла каждый день.

    Живёт отдельно от ачивки: ачивка выдаётся ОДИН раз, а пасхалка может сработать
    снова (у неё свой суточный кулдаун). Строк будет много, поэтому уборка старше
    полугода — в `retention.py`, рядом с надгробиями и уведомлениями."""
    __tablename__ = "easter_egg_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String, index=True)
    egg_id: Mapped[str | None] = mapped_column(String, index=True)
    triggered_at: Mapped[str] = mapped_column(String, default="", nullable=True)            #ISO UTC
    created_ts: Mapped[int] = mapped_column(Integer, default=0, index=True, nullable=True)  #unix — быстрый фильтр уборки


#Any, а не type[Base]: синк берёт у модели `__table__.primary_key.columns` и `create()`, а
#SQLAlchemy объявляет `__table__` общим FromClause, хотя во время работы это Table.
SYNC_MODELS: dict[str, Any] = {
    "users": User,
    "groups": Group,
    "subjects": Subject,
    "lessons": Lesson,
    "grades": Grade,
    "term_grades": TermGrade,
    "schedule_overrides": ScheduleOverride,   #правки расписания — общие веб↔десктоп
    "subject_hours": SubjectHours,            #плановые часы — нужны нативному журналу ПК
    "student_subgroups": StudentSubgroup,     #раздельное обучение — нужны нативному журналу ПК
    "zet_thresholds": ZetThreshold,           #порог перевода — без него «ограничений нет»
    "config": ConfigKV,
}


#━━ НОМЕР ИЗМЕНЕНИЯ (`change_seq`) — ПОЗИЦИЯ СТРОКИ В ПОТОКЕ СИНКА (26.09.2026) ━━━━━━━━━
#🔥 «Время — не курсор» (инвариант §4.16, W-02 исследования синка). `updated_at` ставится
#ДО коммита, а читатель видит только закоммиченное, поэтому дельта по времени теряла
#строки. Номер выдаёт БАЗА внутри транзакции записи (триггеры — `app/sync_clock.py`),
#писатель в SQLite один, значит порядок номеров совпадает с порядком коммитов.
#⚠️ Колонка заводится ЦИКЛОМ ровно на `SYNC_MODELS`, а не вписывается в каждый класс:
#одиннадцать ручных копий разошлись бы на первой же новой таблице синка, а здесь новая
#таблица получит номер сама. Индекс и триггеры ставит `sync_clock.ensure` — и на свежей
#базе, и на боевой (`create_all` у существующей таблицы колонку не добавит).
#⚠️ Значение ставит ТОЛЬКО база на бою. Клиент его не пишет: на приёме номер вырезается
#(`SERVER_ONLY_COLUMNS`), а в локальной копии программы триггеров нет вовсе — там номер
#означает «последняя увиденная боевая версия строки» и служит базой правки.
for _model in SYNC_MODELS.values():
    _model.change_seq = Column(Integer, nullable=False, default=0, server_default="0")
del _model

#Поля, которые клиент не вправе задавать: номер ставит сервер (как и метку времени, §4.3).
SERVER_ONLY_COLUMNS = frozenset({"change_seq"})


class SyncClock(Base):
    """Счётчик номеров изменений — ОДНА строка (id=1).

    seq     — последний выданный номер (он же «голова» потока для `/sync/head`);
    horizon — номер, до которого журнал удалений уже вычищен: клиент с курсором ниже
              мог пропустить удаление и обязан пересобрать копию целиком (W-16);
    epoch   — случайная метка ЭТОЙ базы. Меняется при восстановлении из резервной копии
              (`python -m app.sync_clock --new-epoch`): номера после отката пойдут заново,
              и курсор, сохранённый до отката, указывал бы на ЧУЖИЕ изменения."""
    __tablename__ = "sync_clock"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    horizon: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    epoch: Mapped[str] = mapped_column(String, nullable=False, default="")


class SyncDelete(Base):
    """Журнал ЖЁСТКИХ удалений строк синка (пишет триггер, `app/sync_clock.py`).

    Надгробие (`deleted=True`) едет обычной строкой; физически строку удаляет уборка
    через полгода (`retention.purge_tombstones`) и редкие чистки дублей. Без журнала
    копия программы об этом не узнала бы никогда — строка висела бы до полной сверки.
    `scope` — поля области видимости удалённой строки (разделитель \\x1f, порядок —
    `sync_clock.SCOPE_FIELDS`): по ним сервер решает, кому вообще можно сообщить ключ.
    Ключ оценки содержит id студента, и рассылать его всем было бы утечкой."""
    __tablename__ = "sync_deletes"
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    tbl: Mapped[str] = mapped_column(String, nullable=False, default="")
    pk: Mapped[str] = mapped_column(String, nullable=False, default="")
    scope: Mapped[str] = mapped_column(String, nullable=False, default="")
    at: Mapped[str] = mapped_column(String, nullable=False, default="", index=True)
