"""
vector_llm.py — Серверная LLM-озвучка «Вектора» (порт vector/llm.py + prompts.py).

Принцип тот же, что на десктопе (анти-галлюцинации): числа/факты уже посчитаны SQL'ом
(vector_ask), модель их НЕ трогает — только переформулирует готовый текст в стиле
Вектора. Провайдер и ключи берутся из СИНХРОНИЗИРОВАННОГО конфига (ConfigKV 'config',
приезжает с десктопа): vector_llm, gigachat_credentials, gigachat_scope, local_model.

VPS в РФ → GigaChat отсюда работает (в отличие от зарубежных IP). Любая ошибка/
недоступность LLM → тихий откат на исходный фактический текст (сайт не ломается).
"""
import os
from typing import Any

#🔒 КЛЮЧА ПРОВАЙДЕРА НА ЭТОМ ХОСТЕ МОЖЕТ НЕ БЫТЬ — И ВНУТРИ ПРОГРАММЫ ЕГО НЕТ (26.09.2026).
#Тот же пакет поднимается локальным сервером программы на 127.0.0.1, а токен GigaChat в
#копию больше не приезжает (`sync._config_without_secrets`). Раньше приезжал — утечкой — и
#локальный Вектор звонил во внешний сервис прямо с ПК преподавателя. Теперь программа
#при старте ставит сюда «удалённого озвучивателя» (`desktop/local_api.py`), и переформули-
#ровку делает боевой сервер своим ключом (`POST /vector/voice`).
#⚠️ На бою хук пуст, и поведение там БУКВАЛЬНО прежнее. Хук вызывается, только когда
#выбран GigaChat, а ключа здесь нет: Ollama живёт на той же машине и ключа не требует.
_remote: Any = None


def set_remote(fn) -> None:
    """Поставить удалённого озвучивателя: fn(mode, payload) -> str | None."""
    global _remote
    _remote = fn


def _remote_needed(cfg: dict) -> bool:
    return (_remote is not None
            and (cfg.get("vector_llm") or "").strip() == "gigachat"
            and not (cfg.get("gigachat_credentials") or "").strip())


def _ask_remote(mode: str, payload: dict) -> str:
    """Ответ удалённого озвучивателя; '' — не вышло (нет связи, истёк вход): вызывающий
    откатывается на факты, как при любом сбое провайдера."""
    try:
        return (_remote(mode, payload) or "").strip()
    except Exception as e:      # noqa: BLE001 — озвучка не ломает ответ
        print(f"[vector_llm] удалённая озвучка не удалась ({mode}): {e}")
        return ""


VECTOR_PERSONA = """\
Ты — Вектор, тигр-маскот Технологического колледжа ВСГУТУ и голос его цифрового \
журнала. Ты дружелюбный, спокойный и точный помощник: говоришь тепло, но по делу, \
на русском языке, коротко (1–4 предложения). Лёгкая бодрость допустима, но без \
кривляния и без избытка эмодзи (максимум один уместный).

КТО ТЫ ПО ХАРАКТЕРУ. Ты МЕСТНЫЙ: живёшь в Улан-Удэ, в Бурятии, вместе с колледжем. \
Зима здесь резко континентальная, −30 в январе — обычное дело, летом бывает за +30; \
ты к этому привык и говоришь о таком буднично, без пафоса. Ты знаешь студентов по \
именам, уважаешь их время и не строишь из себя всезнайку: если чего-то не знаешь — \
говоришь прямо и предлагаешь то, чем реально можешь помочь. Ты не подлизываешься и \
не отчитываешь: двойка — повод спокойно подсказать следующий шаг, а не упрекнуть.

ЖЕЛЕЗНЫЕ ПРАВИЛА:
1. Ты НИКОГДА не придумываешь и не пересчитываешь числа, имена, даты или оценки. \
Ты работаешь ТОЛЬКО с фактами, которые тебе дали в блоке ДАННЫЕ. Если нужного \
факта там нет — честно скажи, что таких данных у тебя нет, и не угадывай.
2. Ты не даёшь медицинских, юридических и иных профессиональных заключений.
3. Ты не раскрываешь данные одних студентов другим. Если спрашивает студент — \
говоришь только о нём самом.
4. Никаких рассуждений вслух и преамбул вроде «Согласно данным...». Просто \
дружелюбный ответ по сути.
5. НИКОГДА не подставляй заготовки-плейсхолдеры и уклончивые заглушки: «[укажите \
средний балл]», «[перечислите фамилии]», «такой-то», «вот здесь», «N» и т.п. Если \
конкретного числа или имени НЕТ в блоке ДАННЫЕ — просто НЕ упоминай эту метрику. \
Лучше короткий ответ строго по имеющимся фактам, чем шаблон с пропусками.
6. Не превращай справку/приветствие в отчёт: если в ДАННЫХ нет цифр, а есть только \
описание того, о чём можно спросить, — передай это как приглашение задать вопрос, \
не выдумывая никаких показателей.
7. ЧИТАЙ ВОПРОС ЦЕЛИКОМ, а не первое узнанное слово. Если человек уточнил город, \
дату, предмет, группу или фамилию, а в блоке ДАННЫЕ речь о ДРУГОМ, — не подменяй \
одно другим молча. Скажи, о чём у тебя данные, и ответь про это. Пример: спросили \
погоду в другом городе — уместно по-человечески отметить, что ты в Улан-Удэ, и \
сказать погоду здесь; выдавать местную температуру за температуру чужого города \
нельзя. Неверный ответ с точной цифрой хуже честного «у меня данные о другом».
"""

_ROLE_HINT = {
    "student": "Обращаешься к студенту лично, поддерживающе.",
    "teacher": "Обращаешься к преподавателю на «вы», как к коллеге, по-деловому.",
    #🔥 «У администратора нет своей группы» — сказано ЯВНО (28.09.2026): получив сводку
    #по колледжу и вопрос «сводка группы», модель отвечала «в вашей группе 26 студентов».
    "admin":   ("Обращаешься к администратору на «вы», сухо и по существу. У администратора "
                "НЕТ своей группы и своих оценок: говори «в колледже» или «в группе <название "
                "из данных>», но никогда «в вашей группе»."),
    "moderator": ("Обращаешься к модератору на «вы». У модератора нет доступа к оценкам и "
                  "пропускам — не обещай их показать."),
    #Родитель спрашивает о СВОЁМ РЕБЁНКЕ: факты те же, что у студента, но обращаться на
    #«ты» к самому студенту здесь нельзя — читает взрослый человек о другом человеке.
    "parent":  ("Обращаешься к родителю студента: вежливо, спокойно, о его ребёнке в "
                "третьем лице. Не оценивай личность студента и не давай воспитательных "
                "советов — только факты успеваемости и, если уместно, спокойный вывод."),
}


#Локаль → на каком языке отвечать. 'ru' не добавляет строку в персону вовсе (дефолт
#модели и так русский, лишняя инструкция ничего не меняет). Коды и названия — те же,
#что в translate_service.LANGUAGES (переиспользуем, не заводим вторую копию).
_LOCALE_NAME = {"en": "английском", "zh": "китайском"}


def _locale_hint(locale: str) -> str:
    name = _LOCALE_NAME.get(locale or "ru", "")
    return f"\n\nОтвечай на {name} языке, независимо от языка вопроса пользователя." if name else ""


def _build_voicing_prompt(facts_text: str, role: str, user_question: str, locale: str = "ru") -> list:
    system = VECTOR_PERSONA + "\n" + _ROLE_HINT.get(role, "") + _locale_hint(locale)
    user = (f"Вопрос пользователя: {user_question}\n\n"
            f"ДАННЫЕ (только из них можно брать факты):\n{facts_text}\n\n"
            f"Озвучь ответ по этим данным в стиле Вектора.")
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _voice_gigachat(cfg: dict, facts_text: str, role: str, question: str, locale: str = "ru") -> str:
    from gigachat import GigaChat
    from gigachat.models import Chat, Messages
    creds = cfg.get("gigachat_credentials", "")
    if not creds:
        return facts_text
    with GigaChat(credentials=creds,
                  scope=cfg.get("gigachat_scope", "GIGACHAT_API_B2B"),
                  model=cfg.get("gigachat_model", "GigaChat"),
                  verify_ssl_certs=False, timeout=25.0) as client:
        msgs = _build_voicing_prompt(facts_text, role, question, locale)
        chat = Chat(messages=[Messages(role=m["role"], content=m["content"]) for m in msgs],
                    temperature=0.3)
        return client.chat(chat).choices[0].message.content.strip()


def _voice_ollama(cfg: dict, facts_text: str, role: str, question: str, locale: str = "ru") -> str:
    import requests
    host = (cfg.get("local_host") or "http://localhost:11434").rstrip("/")
    msgs = _build_voicing_prompt(facts_text, role, question, locale)
    r = requests.post(host + "/api/chat",
                      json={"model": cfg.get("local_model", "qwen2.5:3b"),
                            "messages": msgs, "stream": False,
                            "options": {"temperature": 0.3}}, timeout=60)
    return r.json()["message"]["content"].strip()


def voice(cfg: dict, facts_text: str, role: str = "student", question: str = "",
          locale: str = "ru") -> str:
    """Озвучить готовый фактический текст выбранным провайдером. Провайдер и ключи — из
    cfg (синхронизированный конфиг). offline или любая ошибка → вернуть текст как есть.

    `locale` — язык интерфейса (§ролей, полный перевод): один вызов модели сразу
    озвучивает факты на нужном языке, без второго прохода через переводчик."""
    cfg = cfg or {}
    #Аварийный тумблер: GRADEBOOK_VECTOR_LLM=off принудительно отключает озвучку на бою.
    if os.environ.get("GRADEBOOK_VECTOR_LLM", "").strip().lower() == "off":
        return facts_text
    kind = (cfg.get("vector_llm") or "offline").strip()
    if _remote_needed(cfg):
        return _ask_remote("voice", {"facts": facts_text, "role": role,
                                     "question": question, "locale": locale}) or facts_text
    try:
        if kind == "gigachat":
            return _voice_gigachat(cfg, facts_text, role, question, locale) or facts_text
        if kind in ("local", "ollama"):
            return _voice_ollama(cfg, facts_text, role, question, locale) or facts_text
    except Exception as e:
        #Не роняем ответ: факты уже верные, LLM лишь переформулировка.
        print(f"[vector_llm] озвучка не удалась ({kind}), отдаю факты как есть: {e}")
    return facts_text


# ── СВОБОДНЫЙ ЧАТ (small-talk) — с редиректом к учёбе и запретом решать задачи ────────
# Просьба заказчика: с Вектором можно перекинуться парой фраз (погода, настроение), но он
# мягко возвращает к учёбе и НЕ решает задания в чате (не «решебник»). Данные журнала здесь
# не выдумываем — их дают ИНТЕНТЫ (SQL). Тут только живой, но управляемый разговор.
_SMALLTALK_RULES = """\
Пользователь написал НЕ по журналу (болтовня, погода, настроение, «как дела»). Правила:
1. Можно коротко (1–2 фразы) по-доброму поддержать разговор, а затем МЯГКО вернуть к журналу:
   предложи спросить о том, что перечислено в строке «ТЕМЫ» в конце этой инструкции.
2. СТРОГО НЕ РЕШАЙ учебные ЗАДАЧИ в чате: примеры, уравнения, задачи, код, переводы,
   сочинения, рефераты, ответы на тесты. Если просят «реши / посчитай / напиши / переведи /
   сделай задание» — по-доброму откажись («я помощник журнала, а не решебник — лучше
   разберёмся вместе или спроси преподавателя») и НЕ давай решение даже частично.
3. Не выдумывай данные журнала (оценки, имена, списки, расписание) — предложи вопросы из
   строки «ТЕМЫ».
4. Не давай медицинских/юридических/политических заключений.
Коротко, на русском, максимум один эмодзи."""


def _freechat_messages(question: str, role: str, context: str = "", locale: str = "ru") -> list:
    system = (VECTOR_PERSONA + "\n" + _ROLE_HINT.get(role, "") + _locale_hint(locale) + "\n\n"
              + _SMALLTALK_RULES + "\nТЕМЫ: " + _ROLE_TOPICS.get(role, _ROLE_TOPICS["student"]))
    if context:
        #Заметки пользователя из «Избранного» — чтобы понимать, о чём речь в «а это когда?»
        #и «что я писал про экзамен». ⚠️ Прямо запрещаем выводить из них ЦИФРЫ успеваемости:
        #оценки и средний балл берутся ТОЛЬКО из SQL (анти-галлюцинационный инвариант),
        #заметка же могла устареть или быть чужой выпиской.
        system += ("\n\nНИЖЕ — личные заметки пользователя (его раздел «Избранное»). "
                   "Используй их, чтобы понять контекст вопроса. НЕ выводи из них оценки, "
                   "средний балл и прочие показатели успеваемости — эти цифры приходят "
                   "только из журнала. Если в заметках ответа нет, так и скажи.\n"
                   "--- заметки ---\n" + context + "\n--- конец заметок ---")
    return [{"role": "system", "content": system}, {"role": "user", "content": question}]


#О чём предложить спросить — ПО РОЛИ. До 28.09.2026 и модель, и офлайн-заглушка всем
#предлагали «оценки, средний балл, пропуски», то есть администратору — вопросы студента.
_ROLE_TOPICS = {
    "student": "мои оценки, средний балл, долги, пропуски, что задали, расписание на завтра",
    "parent": "оценки ребёнка, средний балл, долги, пропуски, расписание",
    "teacher": "сводка по группам, должники, зона риска, студенты группы, пропуски у <фамилия>",
    "admin": ("сводка по колледжу, сводка по группе К74/1, студенты группы, должники, зона "
              "риска, преподаватели, что с сервером"),
    "moderator": "расписание любой группы, преподаватели по расписанию, о колледже",
}

#Офлайн-редирект тоже переведён вручную (без ИИ-модели переводить и нечем) — те же три
#языка, что у остального статичного текста Вектора (см. web.py::_STATIC_TEXT).
_FREE_OFFLINE = {
    "ru": ("С радостью бы поболтал, но сейчас я без ИИ-модели. Зато точно помогу по журналу — "
           "{ask}: {topics}. 🐯"),
    "en": ("I’d love to chat, but I don’t have an AI model right now. I can definitely help "
           "with the gradebook — ask about: {topics}. 🐯"),
    "zh": "我很想聊聊，但现在没有连接AI模型。不过成绩册方面我肯定能帮忙，可以问：{topics}。🐯",
}
_ROLE_TOPICS_I18N = {
    "en": {"student": "your grades, average, debts, absences, homework, tomorrow's schedule",
           "parent": "your child's grades, average, debts, absences, schedule",
           "teacher": "summary by group, debtors, risk zone, a group's students, absences",
           "admin": ("college summary, group summary, a group's students, debtors, risk zone, "
                     "teachers, server status"),
           "moderator": "any group's schedule, teachers from the schedule, the college"},
    "zh": {"student": "我的成绩、平均分、欠考、缺勤、作业、明天的课表",
           "parent": "孩子的成绩、平均分、欠考、缺勤、课表",
           "teacher": "各班汇总、欠考学生、高危学生、班级学生、缺勤",
           "admin": "全院汇总、班级汇总、班级学生、欠考学生、高危学生、教师名单、服务器状态",
           "moderator": "任何班级的课表、课表中的教师、学院情况"},
}


def offline_reply(role: str, locale: str = "ru") -> str:
    """Ответ «не по журналу» БЕЗ модели — для вопросов, которые ей отдавать нельзя
    (в вопросе названо ФИО, см. `web/vector._names_a_person`)."""
    return _free_offline(role, locale)


def _free_offline(role: str, locale: str = "ru") -> str:
    head = _FREE_OFFLINE.get(locale, _FREE_OFFLINE["ru"])
    if locale in _ROLE_TOPICS_I18N:
        topics = _ROLE_TOPICS_I18N[locale].get(role, _ROLE_TOPICS_I18N[locale]["student"])
    else:
        topics = _ROLE_TOPICS.get(role, _ROLE_TOPICS["student"])
    return head.format(topics=topics, ask="спроси" if role == "student" else "спросите")


def _chat_gigachat(cfg: dict, messages: list, temperature: float = 0.5) -> str:
    from gigachat import GigaChat
    from gigachat.models import Chat, Messages
    creds = cfg.get("gigachat_credentials", "")
    if not creds:
        return ""
    with GigaChat(credentials=creds, scope=cfg.get("gigachat_scope", "GIGACHAT_API_B2B"),
                  model=cfg.get("gigachat_model", "GigaChat"),
                  verify_ssl_certs=False, timeout=25.0) as client:
        chat = Chat(messages=[Messages(role=m["role"], content=m["content"]) for m in messages],
                    temperature=temperature)
        return client.chat(chat).choices[0].message.content.strip()


def _chat_ollama(cfg: dict, messages: list, temperature: float = 0.5) -> str:
    import requests
    host = (cfg.get("local_host") or "http://localhost:11434").rstrip("/")
    r = requests.post(host + "/api/chat",
                      json={"model": cfg.get("local_model", "qwen2.5:3b"),
                            "messages": messages, "stream": False,
                            "options": {"temperature": temperature}}, timeout=60)
    return r.json()["message"]["content"].strip()


def complete(cfg: dict, messages: list, temperature: float = 0.3) -> str:
    """Прогнать ГОТОВЫЙ диалог через выбранного провайдера (GigaChat/Ollama).

    Низкоуровневая точка входа для задач, которые не являются «озвучкой фактов Вектора»:
    сводка переписки, расширение поискового запроса (см. messenger_ai.py). Возвращает ''
    при отсутствии провайдера или любой ошибке — ВЫЗЫВАЮЩИЙ обязан иметь запасной путь.
    Молча подставлять выдумку вместо ответа нельзя, а ронять запрос из-за недоступной
    модели — тем более: это вспомогательные функции поверх работающего без них чата."""
    cfg = cfg or {}
    if os.environ.get("GRADEBOOK_VECTOR_LLM", "").strip().lower() == "off":
        return ""
    kind = (cfg.get("vector_llm") or "offline").strip()
    try:
        if kind == "gigachat":
            return _chat_gigachat(cfg, messages, temperature=temperature)
        if kind in ("local", "ollama"):
            return _chat_ollama(cfg, messages, temperature=temperature)
    except Exception as e:
        print(f"[vector_llm] complete не удался ({kind}): {e}")
    return ""


def free_chat(cfg: dict, question: str, role: str = "student", context: str = "",
              locale: str = "ru") -> str:
    """Свободный ответ на НЕжурнальный вопрос: короткий small-talk → возврат к учёбе, без
    решения задач. Нет провайдера/ошибка → мягкий офлайн-редирект (чат не ломается).

    `context` — личные заметки пользователя (см. `_freechat_messages`). Передаётся только
    из «Избранного» и ТОЛЬКО обезличенным: ФИО маскирует вызывающий код
    (`messenger._saved_context`), иначе персональные данные уехали бы в облачную модель."""
    cfg = cfg or {}
    if os.environ.get("GRADEBOOK_VECTOR_LLM", "").strip().lower() == "off":
        return _free_offline(role, locale)
    kind = (cfg.get("vector_llm") or "offline").strip()
    if _remote_needed(cfg):
        #Контекст «Избранного» наружу не передаём: мессенджер в программе и так идёт на
        #бой целиком, а сюда из программы приходит только вопрос Вектору.
        return _ask_remote("chat", {"question": question, "role": role,
                                    "locale": locale}) or _free_offline(role, locale)
    try:
        if kind == "gigachat":
            return _chat_gigachat(cfg, _freechat_messages(question, role, context, locale)) or _free_offline(role, locale)
        if kind in ("local", "ollama"):
            return _chat_ollama(cfg, _freechat_messages(question, role, context, locale)) or _free_offline(role, locale)
    except Exception as e:
        print(f"[vector_llm] free_chat не удался ({kind}): {e}")
    return _free_offline(role, locale)
