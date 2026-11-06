"""
messages.py — Сами сообщения: чтение ленты, ветка ответов, поиск (обычный и по смыслу),
сводка, отправка, отметка прочтения, правка, реакции, удаление, закреп, пересылка,
жалоба.

Часть пакета `routers/messenger` (разрез 3.7.7). Общий роутер, проверки прав и
сборка ответов — в `_common.py`; порядок регистрации маршрутов задаёт `__init__.py`.
"""
from ._common import *      # noqa: F401,F403 — роутеры, модели, хелперы


def _route_moderation(db: Session, conv_or_id, user: User, body: str) -> str:
    """Маршрут обращения ДО коммита сообщения (F-14): тикет и сообщение — одним коммитом.
    Ошибка НЕ глотается: пусть упадёт вся отправка, человек повторит. Возвращает текст
    системного ответа для `_hook_moderation` после коммита."""
    conv = conv_or_id if not isinstance(conv_or_id, str) else _conversation(db, conv_or_id)
    if conv is None or getattr(conv, "kind", "") != "moderation":
        return ""
    from .moderation import route_moderation_message
    return route_moderation_message(db, conv, user, body)


def _hook_moderation(db: Session, conv_or_id, reply: str) -> None:
    """Очередь обращений: автоответчик с темами и заведение тикета.

    🔑 ОДНА ДВЕРЬ НА ВСЕ ТОЧКИ, КОТОРЫЕ КЛАДУТ СООБЩЕНИЕ ЧЕЛОВЕКА В ЧАТ МОДЕРАЦИИ.
    Хук стоял прямо в `send_message`, и пересылка (`forward_messages`) проходила мимо:
    студент пересылал в ⚙ оскорбление и не писал ни слова — сообщение в чате есть, тикета
    НЕТ, очередь про обращение не знает. Это тот же класс, что `_guard_direct_write`:
    правило живёт в одной функции, и новая точка обязана позвать ЕЁ, а не повторить
    условие рядом.

    ⚠️ Best-effort ПОСЛЕ commit: сбой очереди модерации не имеет права уронить уже
    отправленное человеком сообщение (то же правило, что у системных каналов оценок и
    расписания).
    ⚠️ **`rollback` в `except` обязателен.** Внутри хука есть свои `commit`, и упавший
    коммит оставляет сессию в состоянии «нужен откат» — следующее же обращение к объекту
    сообщения в этой же ручке упало бы `PendingRollbackError`, то есть человек получил бы
    500 на сообщение, которое НА САМОМ ДЕЛЕ сохранено и разослано. Тихо проглотить
    исключение мало: сессию надо ещё и вернуть в рабочее состояние.

    ⚠️ Принимает и УЖЕ ЗАГРУЖЕННУЮ беседу, и её id. Отправка сообщения — самый горячий
    путь продукта, и лишний SELECT на каждое сообщение ради проверки `kind` здесь не
    нужен: вызывающий беседу уже держит.
    """
    #🔥 С 26.09.2026 (F-14) здесь ТОЛЬКО системный ответ после коммита — автоответ с
    #темами или «зову человека». Сам тикет и срочность заводит `_route_moderation` ДО
    #коммита, в одной транзакции с сообщением: раньше они жили здесь и молча пропадали
    #при сбое, а сообщение при этом считалось отправленным.
    if not reply:
        return
    conv_id = conv_or_id if isinstance(conv_or_id, str) else conv_or_id.id
    try:
        from .moderation import _post_system
        _post_system(db, conv_id, reply)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass


# ── История и новые сообщения ────────────────────────────────────────────────────────
@router.get("/chats/{conv_id}/messages")
def messages(conv_id: str, before: int = Query(0), after: int = Query(0),
             limit: int = Query(_DEFAULT_PAGE),
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Сообщения беседы. `before=<id>` — история вверх (старее указанного), `after=<id>` —
    новые (для опроса). Без параметров — последние `limit`. Скрытые «у себя» не отдаём;
    удалённые у всех — тумбстоуном. Всегда в хронологическом порядке (старые→новые)."""
    part = _require_participant(db, conv_id, user)
    limit = max(1, min(int(limit or _DEFAULT_PAGE), _MAX_PAGE))

    #«Удалённая у себя» переписка и скрытые сообщения — одной дверью (`_personal_view`).
    q = _personal_view(db, db.query(Message).filter(Message.conversation_id == conv_id),
                       conv_id, part, user.id)

    if after:
        rows = q.filter(Message.id > after).order_by(Message.id.asc()).limit(limit).all()
    elif before:
        rows = (q.filter(Message.id < before)
                .order_by(Message.id.desc()).limit(limit).all())
        rows.reverse()                       #отдаём в хронологии
    else:
        rows = q.order_by(Message.id.desc()).limit(limit).all()
        rows.reverse()
    names = _names_for(db, [m.sender_id for m in rows])
    out = _msgs_out(db, rows, user.id, names)
    _attach_reactions(db, out, user.id)      #§D3: реакции пачкой
    _attach_reply_counts(db, out)            #Треды: бейдж «N ответов»
    _attach_rich_meta(db, out, user.id)               #кнопки: отчёт куратора, активность, доска
    return {"messages": out}


@router.get("/chats/{conv_id}/messages/thread/{message_id}")
def message_thread(conv_id: str, message_id: int,
                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Треды: ответы на КОНКРЕТНОЕ сообщение этой беседы (см. `_attach_reply_counts`).
    Своей сущности «ветки» не заводим — фильтр по уже существующему `reply_to_id`."""
    part = _require_participant(db, conv_id, user)
    q = (db.query(Message)
         .filter(Message.conversation_id == conv_id, Message.reply_to_id == message_id))
    #Очищенное у себя не возвращается и веткой ответов — те же границы, что у ленты.
    rows = _personal_view(db, q, conv_id, part, user.id).order_by(Message.id.asc()).all()
    names = _names_for(db, [m.sender_id for m in rows])
    out = _msgs_out(db, rows, user.id, names)
    _attach_reactions(db, out, user.id)
    _attach_rich_meta(db, out, user.id)               #иначе в ветке ответов вместо кнопки сырой id
    return {"messages": out}


@router.get("/chats/{conv_id}/messages/search")
def search_messages(conv_id: str, q: str = Query(""), limit: int = Query(50),
                    user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Поиск по тексту ВНУТРИ одной беседы.

    С 20.10.2026 — полнотекстовый индекс FTS5 с ранжированием BM25 (`app/message_search.py`):
    ищется ВСЯ история беседы, словоформы находятся по основе («оценки» найдёт «оценкой»),
    лучшие совпадения — первыми. До этого брались последние 2000 сообщений и подстрока в
    Python: старое сообщение не находилось вовсе, и человек об этом не знал.
    Видимость решает прежняя дверь `_visible_messages_query` — индекс лишь предлагает
    кандидатов. Индекса нет (сборка SQLite без FTS5) — прежний путь, без изменений."""
    from ... import message_search
    part = _require_participant(db, conv_id, user)
    needle = (q or "").strip().lower()
    if not needle:
        return {"messages": []}
    limit = max(1, min(int(limit or 50), 100))
    qq = _visible_messages_query(db, conv_id, part, user.id)
    from sqlalchemy import func
    floor = qq.with_entities(func.min(Message.id)).scalar() or 0
    ids = message_search.candidate_ids(db, conv_id, needle, min_id=floor)
    if ids is not None:
        rank = {mid: i for i, mid in enumerate(ids)}
        rows = qq.filter(Message.id.in_(ids)).all() if ids else []
        matched = sorted(rows, key=lambda m: rank[m.id])[:limit]
    else:
        rows = qq.order_by(Message.id.desc()).limit(2000).all()   #верхняя граница выборки
        matched = [m for m in rows if needle in (m.body or "").lower()][:limit]
    names = _names_for(db, [m.sender_id for m in matched])
    out = _msgs_out(db, matched, user.id, names)
    _attach_rich_meta(db, out, user.id)
    return {"messages": out}


@router.get("/chats/{conv_id}/messages/ai-search")
def ai_search_messages(conv_id: str, q: str = Query(""), limit: int = Query(30),
                       user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """§17: поиск по СМЫСЛУ внутри беседы.

    Как это устроено и почему именно так: модель получает ТОЛЬКО поисковый запрос и
    придумывает к нему словоформы и синонимы («домашка» → «дз», «задание», «задали»), а
    сопоставление с сообщениями делаем мы сами. Переписка модели не показывается вовсе.

    Настоящий семантический поиск (эмбеддинги + векторный индекс) потребовал бы
    проиндексировать всю переписку и держать индекс в памяти — на боевом одноядерном VPS
    с 960 МБ это не поедет, а отправлять чужие сообщения в облако ради поиска тем более
    нельзя. Расширение запроса даёт основную пользу без обеих этих цен.

    Модель недоступна → `expanded` пуст и результат совпадает с обычным поиском."""
    part = _require_participant(db, conv_id, user)
    needle = (q or "").strip().lower()
    if not needle:
        return {"messages": [], "expanded": []}

    from ...webdata import load_config
    from ... import messenger_ai, message_search
    from sqlalchemy import func
    extra = messenger_ai.expand_query(load_config(db), needle)

    #🔍 ВСЯ ИСТОРИЯ, А НЕ ПОСЛЕДНИЕ 2000 (21.10.2026). Обычный поиск перешёл на индекс
    #ещё 20.10, а этот смотрел хвост беседы, и старое сообщение не находилось молча —
    #ровно тот дефект, который исследование «Математика проекта» и называло. Кандидатов
    #даёт индекс по каждому термину; видимость решает прежняя дверь. Индекса нет — хвост.
    qq = _visible_messages_query(db, conv_id, part, user.id)
    floor = qq.with_entities(func.min(Message.id)).scalar() or 0
    by_term: dict[str, set] = {}       #термин → id сообщений, найденных по нему индексом
    indexed = True
    for term in [needle, *extra]:
        ids = message_search.candidate_ids(db, conv_id, term, min_id=floor)
        if ids is None:
            indexed = False
            break
        by_term[term] = set(ids)
    hits = by_term if indexed else None
    if hits is not None:
        pool = set().union(*hits.values()) if hits else set()
        rows = qq.filter(Message.id.in_(pool)).all() if pool else []
    else:
        rows = qq.order_by(Message.id.desc()).limit(2000).all()
    scored = []
    for m in rows:
        found = {t for t, ids in (hits or {}).items() if m.id in ids}
        score = messenger_ai.match_score(m.body, needle, extra, found)
        if score:
            scored.append((score, m))
    #Сортировка: сначала релевантность, при равной — свежие выше (id убывает).
    scored.sort(key=lambda p: (p[0], p[1].id), reverse=True)
    limit = max(1, min(int(limit or 30), 100))
    matched = [m for _s, m in scored[:limit]]
    names = _names_for(db, [m.sender_id for m in matched])
    out = _msgs_out(db, matched, user.id, names)
    _attach_rich_meta(db, out, user.id)
    return {"messages": out,
            "expanded": extra}


@router.get("/chats/{conv_id}/summary")
def chat_summary(conv_id: str, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    """§18: краткая сводка переписки.

    Запускается ТОЛЬКО кнопкой. Автоматическая сводка при открытии чата означала бы запрос
    к модели на каждый вход в диалог — на одноядерном VPS это заметная нагрузка и лишние
    деньги за токены ради текста, который чаще всего никто не прочтёт.

    ФИО реальных людей маскируются ДО отправки (messenger_ai.mask_names): сообщения здесь
    модели действительно нужны, но персональные данные в облако уезжать не должны.

    Результат кэшируется по (беседа, id последнего сообщения) — пока в чат никто не
    написал, повторное нажатие отдаёт готовое и ничего не стоит."""
    part = _require_participant(db, conv_id, user)
    rows = (_visible_messages_query(db, conv_id, part, user.id)
            .order_by(Message.id.asc()).all())
    if len(rows) < 3:
        return {"summary": "", "reason": "too_short", "messages": len(rows)}

    #В ключ входит и МЕТКА последнего сообщения, не только его id. Причина не
    #теоретическая: id — автоинкремент внутри базы, и после восстановления сервера из
    #бэкапа они начинают выдаваться заново. Кэш в памяти процесса это переживёт и отдал бы
    #сводку ЧУЖОГО (уже несуществующего) разговора. Метка времени такой коллизии не даёт.
    cache_key = (conv_id, rows[-1].id, rows[-1].created_at)
    cached = _SUMMARY_CACHE.get(cache_key)
    if cached is not None:
        return {"summary": cached, "cached": True, "messages": len(rows)}

    from ...webdata import load_config
    from ... import messenger_ai
    names = _names_for(db, [m.sender_id for m in rows])
    transcript = messenger_ai.build_transcript(db, rows, names)
    summary = messenger_ai.summarize(load_config(db), transcript)
    if not summary:
        #Честно говорим, что не получилось, вместо выдуманного текста.
        return {"summary": "", "reason": "no_model", "messages": len(rows)}
    #Кэш маленький и в памяти: переживать перезапуск ему незачем, а место на VPS дорого.
    if len(_SUMMARY_CACHE) > 200:
        _SUMMARY_CACHE.clear()
    _SUMMARY_CACHE[cache_key] = summary
    return {"summary": summary, "cached": False, "messages": len(rows)}


@router.get("/messages/{mid}/read_by")
def message_read_by(mid: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Кто прочитал сообщение — переиспользует УЖЕ существующий per-участнику
    `last_read_at` (без новой таблицы «строка на каждое прочтение каждым»): читатель —
    участник, чья метка прочтения НЕ РАНЬШЕ момента отправки этого сообщения."""
    m = db.query(Message).filter(Message.id == mid).first()
    if m is None:
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    _require_participant(db, m.conversation_id, user)
    rows = (db.query(ConversationParticipant)
            .filter(ConversationParticipant.conversation_id == m.conversation_id,
                    ConversationParticipant.user_id != m.sender_id,
                    ConversationParticipant.last_read_at >= m.created_at).all())
    ids = [r.user_id for r in rows]
    if not ids:
        return {"users": []}
    #⚠️ (живой отзыв Влада, панель «Реакции» в контекстном меню) Точки «когда именно
    #прочитали ИМЕННО ЭТО сообщение» у нас нет и заводить её не будем (см. докстринг
    #выше — сознательно без новой таблицы «строка на каждое прочтение каждым»). Честная
    #замена — last_read_at участника: раз он ≥ момента отправки, значит человек дошёл
    #этим чтением как минимум досюда, и last_read_at — самая точная метка, какая у нас
    #есть. Как в Telegram — не «увидел именно эту секунду», а «где он сейчас в ленте».
    read_at_by_id = {r.user_id: (r.last_read_at or "") for r in rows}
    onl = _online_logins()
    users = db.query(User).filter(User.id.in_(ids)).all()
    return {"users": [dict(_safe_user(u, onl, viewer=user), last_read_at=read_at_by_id.get(u.id, ""))
                      for u in users]}


#Сколько символов выделения храним у цитаты. Цитата — указатель на кусок разговора, а не
#его копия: длинную клиент всё равно обрезает многоточием, а в базе она лежала бы вторым
#экземпляром чужого сообщения.
_MAX_QUOTE_CHARS = 300


def _clean_quote(raw, original: Message) -> str:
    """Проверить и подрезать выделенный фрагмент цитаты. Пусто — обычный ответ.

    🔒 ГЛАВНОЕ ЗДЕСЬ — ПРОВЕРКА ПРИНАДЛЕЖНОСТИ. Фрагмент обязан реально встречаться в
    теле оригинала. Без неё в цитату вписывались бы слова, которых собеседник не писал, и
    выглядели бы они как его собственные: подделка, заметная только тому, кто пойдёт
    сверять исходное сообщение — а к нему-то цитата и ведёт, то есть проверять её пошли
    бы по ссылке, которую поставил подделыватель.

    ⚠️ Сравниваем по НОРМАЛИЗОВАННЫМ пробелам: выделение мышью в браузере переносы строк
    внутри абзаца отдаёт пробелами, и точное вхождение не совпало бы у совершенно
    честного выделения через две строки.

    ⚠️ Цитата у СИСТЕМНОГО сообщения не имеет смысла (его тело — шаблон «событиеаргу-
    менты», человек такого не писал), поэтому там её просто нет.
    """
    text = (raw or "")
    if not isinstance(text, str) or not text.strip():
        return ""
    #🔥 ОРИГИНАЛ, УЖЕ УДАЛЁННЫЙ «У ВСЕХ», ЦИТИРОВАТЬ НЕЛЬЗЯ (нашёл аудит 06.09.2026).
    #Тумбстоун тело НЕ стирает — оно остаётся в строке ради модерации, — поэтому проверка
    #принадлежности фрагмента проходила успешно, и цитата удалённого сообщения ложилась в
    #базу. Гашение при выдаче (`_blank_quotes_of_deleted`) её потом убирало из ленты, но
    #строка уже существовала и уезжала в пути, идущие мимо: превью последнего сообщения в
    #списке чатов и очередь модерации. Правило прежнее: не пускать, а не подчищать.
    if getattr(original, "deleted_at", ""):
        return ""
    if (getattr(original, "kind", "") or "text") == "system":
        return ""
    text = text.strip()[:_MAX_QUOTE_CHARS]
    def _flat(v: str) -> str:
        return " ".join((v or "").split())
    if _flat(text) not in _flat(original.body or ""):
        return ""
    return text


def _ensure_may_write(db: Session, conv, part, user: User, *, new_message: bool = True) -> None:
    """Вправе ли человек СЕЙЧАС писать в эту беседу. Одна дверь для отправки и правки.

    `new_message=False` — правка: запреты те же, но счётчики флуда не трогаются (правка
    опечатки — не второе сообщение, см. `_guard_not_muted`).

    🔥 Правка — тоже запись (нашёл аудит 02.10.2026). Запреты стояли только в
    `send_message`, и с появлением пункта «Изменить» заглушённый модератором участник
    (`/mute`), читатель, лишённый права писать в канал, заблокированный собеседник и
    человек под глобальным мьютом переписывали свои СТАРЫЕ сообщения — правка сохранялась
    и рассылалась всем. Две копии правила разошлись бы снова, поэтому функция одна."""
    if conv.kind == "channel" and part.role not in _WRITER_ROLES:
        raise HTTPException(status_code=403, detail="В канал могут писать только авторы")
    if part.silenced:                        #«/mute»-заглушка модератора — не глобальный мьют
        raise HTTPException(status_code=403, detail="Вы заглушены в этой беседе")
    #Блокировка проверяется и ЗДЕСЬ, а не только при открытии лички: беседа могла быть
    #создана ДО блокировки и остаётся открытой у обоих. Проверка на входе в чат защитила
    #бы только новые пары — то есть не защитила бы никого из тех, кто уже переписывался.
    _guard_direct_write(db, conv, user)
    #`conv` передаётся НЕ для удобства: по виду беседы барьер решает, идёт ли речь
    #о чате с модерацией — единственном, который остаётся открытым под мьютом.
    if new_message:
        _guard_can_write(db, user, conv)      #глобальный мьют (403) + анти-флуд (429)
    else:
        _guard_not_muted(db, user, conv)      #только мьют: правка — не новое сообщение


# ── Отправка ─────────────────────────────────────────────────────────────────────────
@router.post("/chats/{conv_id}/messages")
def send_message(conv_id: str, payload: dict = Body(...),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Отправить сообщение. Сервер ставит created_at (UTC). reply_to_id — необязательный
    ответ на сообщение этой же беседы. В канал пишут только авторы (writer/admin/owner)."""
    part = _require_participant(db, conv_id, user)
    conv = _conversation(db, conv_id)
    _ensure_may_write(db, conv, part, user)
    body = (payload.get("body") or "").strip()
    #⚠️ ФАЙЛ САМ ПО СЕБЕ — ЗАКОННОЕ СООБЩЕНИЕ. Гейт пустого текста стоял РАНЬШЕ разбора
    #вложения, поэтому «выбрал файл, ничего не написал, отправил» отвечало 400 — но уже
    #ПОСЛЕ того, как файл лёг в хранилище: объект оставался сиротой и оплаченным
    #трафиком, а человек видел ошибку на ровном месте. Найдено аудитом.
    if not body and not str(payload.get("attachment_id") or ""):
        raise HTTPException(status_code=400, detail="Пустое сообщение")
    #GIF-пикер (Klipy, §messenger_gifs): тело — прямая ссылка на CDN, а не текст, набранный
    #человеком. Слэш-команды/упоминания/цензура ниже пропускаются целиком для этого вида —
    #прогонять URL через censor() рискованно: случайное совпадение с корнем матерного слова
    #испортило бы саму ссылку (censor меняет символы НА МЕСТЕ, длина та же).
    is_gif = (payload.get("kind") or "").strip() == "gif"
    #Изображение (27.10.2026): «поделиться» аватаркой беседы в другой чат. Тело —
    #data:URL растровой картинки; проверка та же, что у аватарки (`media_refs.decode`,
    #без SVG), плюс потолок размера. Как и у гифки, команды, упоминания и цензура мимо.
    is_image = (payload.get("kind") or "").strip() == "image"
    if is_image:
        from ... import media_refs
        if len(body) > _MAX_IMAGE_CHARS or media_refs.decode(body) is None:
            raise HTTPException(status_code=400, detail="Недопустимое изображение")
    if is_gif:
        from ... import gif_service
        if not gif_service.is_allowed_url(body):
            raise HTTPException(status_code=400, detail="Недопустимая ссылка на GIF")
    elif not is_image and len(body) > _MAX_MSG_CHARS:
        body = body[:_MAX_MSG_CHARS]
    reply_to = int(payload.get("reply_to_id") or 0)
    reply_quote = ""
    if reply_to:
        ok = (db.query(Message)
              .filter(Message.id == reply_to, Message.conversation_id == conv_id).first())
        if ok is None:
            reply_to = 0                     #ответ на чужое/несуществующее — игнорируем связь
        else:
            reply_quote = _clean_quote(payload.get("reply_quote"), ok)

    #§D10: идемпотентность. Повторный POST с тем же client_nonce (ретрай при обрыве сети)
    #возвращает уже созданное сообщение, а не плодит дубль.
    nonce = str(payload.get("client_nonce") or "").strip()[:64]
    if nonce:
        #⚠️ И ПО ОТПРАВИТЕЛЮ ТОЖЕ. Метка уникальна только в пределах ОДНОГО клиента: она
        #его собственная, а не общая на беседу. Без sender_id участник, взявший чужую
        #метку из ленты, получал бы в ответ ЧУЖОЕ сообщение — и его собственный черновик
        #подменялся бы чужим текстом. Прав это не даёт и ПДн не раскрывает (вредит только
        #себе), но поведение бессмысленное, и стоило оно одной строки.
        dup = (db.query(Message)
               .filter(Message.conversation_id == conv_id,
                       Message.sender_id == user.id,
                       Message.client_nonce == nonce).first())
        if dup is not None:
            out = _msg_out(dup, user.id, user_fio(user) or user.login or "")
            _attach_rich_meta(db, [out], user.id)
            return out

    mentions = []
    if not is_gif and not is_image:
        #§12: «/отчет [группа]» — команда, а не сообщение: разбираем ДО сохранения и отдаём
        #созданную кнопку отчёта. Иначе текст команды оставался бы в ленте мусором (особенно
        #заметным в чате родителей), а ошибка («не та группа», «нет прав») тонула молча.
        #⚠️ ПОСЛЕ проверки nonce: отчёт — это запись в БД, и повтор запроса (ретрай сети,
        #двойное нажатие) не должен плодить второй такой же. Тот же nonce уезжает и в
        #сообщение-кнопку, поэтому ретрай находит её выше и возвращает как есть.
        rep_msg = _handle_report_command(db, conv_id, body, user, nonce)
        if rep_msg is not None:
            out = _msg_out(rep_msg, user.id, user_fio(user) or user.login or "")
            _attach_rich_meta(db, [out], user.id)     #иначе клиент получит сырой id вместо кнопки
            return out

        #/mute, /clear — тоже команды, не сообщения: разбираем ДО сохранения текста (как
        #/отчет выше), иначе литеральная строка команды осела бы в ленте мусором.
        mute_msg = _handle_mute_command(db, conv_id, body, user, part)
        if mute_msg is not None:
            return _msg_out(mute_msg, user.id, "")
        clear_msg = _handle_clear_command(db, conv_id, body, user, part)
        if clear_msg is not None:
            return _msg_out(clear_msg, user.id, "")

        #§D8: упоминания — среди участников ЭТОЙ беседы (иначе @Фамилия постороннего человека
        #молча ни на что бы не сработала, но и не должна давать доступ к чужим данным).
        mentions = _parse_mentions(db, body, _participant_ids(db, conv_id))

        #Цензура мата — маскируем звёздочками (НЕ блокируем отправку, как автомодерация
        #Twitch/Discord). После всех slash-команд (иначе испортили бы их разбор) и ПОСЛЕ
        #упоминаний (плейсхолдер @Фамилия матом не считается), но ДО сохранения — что легло
        #в БД, то и видят все читатели постфактум. `body` переиспользуется ниже в
        #_handle_vector_command — так что и вопрос Вектору уходит уже очищенным.
        import profanity_filter
        body = profanity_filter.censor(body, mask=profanity_filter.MESSENGER_SAFE_MASK)

    #Вложение: пришло `attachment_id` — проверяем, что оно НАШЕ, ГОТОВО и из ЭТОЙ беседы.
    #⚠️ Все три проверки обязательны. Без первой чужим вложением можно подписаться, без
    #второй в ленту попадёт файл, которого в хранилище нет, без третьей — файл «переедет»
    #в беседу, участником которой отправитель может и не быть.
    att_id = str(payload.get("attachment_id") or "")
    kind = "gif" if is_gif else ("image" if is_image else "text")
    if att_id:
        att = db.query(Attachment).filter(Attachment.id == att_id).first()
        if (att is None or not att.ready
                or att.uploader_id != user.id or att.conversation_id != conv_id):
            raise HTTPException(status_code=400, detail="Вложение недоступно")
        kind = "file"
        att.orphan_at = ""          #ссылка появилась — сиротой больше не считается

    m = Message(conversation_id=conv_id, sender_id=user.id, body=body,
                created_at=_now(), reply_to_id=reply_to, reply_quote=reply_quote,
                mentions=mentions,
                kind=kind, attachment_id=att_id,
                body_format="plain" if (is_gif or is_image) else "markdown",
                client_nonce=nonce)
    db.add(m)
    #Маршрут обращения — в ЭТОЙ ЖЕ транзакции (F-14), см. `_route_moderation`.
    mod_reply = _route_moderation(db, conv, user, body)
    db.commit()
    db.refresh(m)
    #Отправитель прочитал свою же беседу вплоть до этого сообщения.
    _mark_read(db, conv_id, user.id, m.created_at)
    _unhide_participants(db, conv_id)        #«удалённый» чат возвращается с новым сообщением
    _broadcast(db, conv_id)                  #живой сигнал участникам (WS)
    silent_ids = {mm["user_id"] for mm in mentions if mm.get("silent")}
    _notify_recipients(db, conv, user, skip_ids=silent_ids)   #пуш офлайн — минус тихие упоминания
    #Громкая отметка (`/@!Фамилия`) — звук у получателя (его включает клиент по флагу
    #`loud` в mentions) + письмо в «Систему». Ставим ПОСЛЕ обычной рассылки: обычный пуш
    #о сообщении и «вас отметили» — разные события, и второе не должно съесть первое.
    _notify_loud_mentions(db, conv, user, mentions)
    if is_gif:
        #Best-effort, ПОСЛЕ commit — статистика показов Klipy не имеет права мешать уже
        #созданному сообщению, даже если их API прямо сейчас недоступен.
        from ... import gif_service
        gif_service.mark_shared((payload.get("gif_slug") or "").strip())
    else:
        _handle_vector_command(db, conv_id, body, user, reply_to=reply_to)
    #Очередь обращений: тикет уже заведён вместе с сообщением, здесь — ответ с темами.
    _hook_moderation(db, conv, mod_reply)
    #Вложение отдаём сразу: клиент рисует сообщение до ответа сервера, и без
    #метаданных карточка файла мигнула бы пустой.
    return _msg_out(m, user.id, user_fio(user) or user.login or "",
                    _att_map(db, [m]).get(att_id or ""))


@router.post("/chats/{conv_id}/read")
def mark_read(conv_id: str, payload: dict = Body(default={}),
              user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Отметить беседу прочитанной до указанного сообщения (или до последнего)."""
    _require_participant(db, conv_id, user)
    upto = ""
    mid = int(payload.get("last_message_id") or 0)
    if mid:
        m = db.query(Message).filter(Message.id == mid,
                                     Message.conversation_id == conv_id).first()
        upto = m.created_at if m else ""
    if not upto:
        last = (db.query(Message).filter(Message.conversation_id == conv_id)
                .order_by(Message.id.desc()).first())
        upto = last.created_at if last else _now()
    _mark_read(db, conv_id, user.id, upto)
    return {"ok": True, "last_read_at": upto}


@router.patch("/messages/{mid}")
def edit_message(mid: int, payload: dict = Body(...),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Редактировать СВОЁ сообщение (ставит edited_at)."""
    m = _message_in_conv(db, mid)
    part = _require_participant(db, m.conversation_id, user)
    if m.sender_id != user.id:
        raise HTTPException(status_code=403, detail="Можно править только свои сообщения")
    if m.deleted_at:
        raise HTTPException(status_code=400, detail="Сообщение удалено")
    _ensure_may_write(db, _conversation(db, m.conversation_id), part, user, new_message=False)
    #🔒 ПРАВИТСЯ ТОЛЬКО ТЕКСТ, НАБРАННЫЙ ЧЕЛОВЕКОМ (02.10.2026). Ручка жила без вызывающего
    #в интерфейсе с первого коммита мессенджера, и две двери в ней стояли открытыми:
    #  • GIF: тело — ссылка на CDN, и белый список (`gif_service.is_allowed_url`) сверяется
    #    только при ОТПРАВКЕ. Правкой ссылка менялась на любую — картинка с чужого сервера
    #    у всех участников беседы (тот же довод, что у аватарки: чужой `<img src>` — слежка);
    #  • пересланное: тело — копия чужих слов под подписью «Переслано от …». Правка
    #    вкладывала автору то, чего он не писал.
    if (m.kind or "text") not in ("text", "file"):
        raise HTTPException(status_code=400, detail="Такое сообщение не правится")
    if m.fwd_from_sender_id:
        raise HTTPException(status_code=400, detail="Пересланное сообщение не правится")
    body = (payload.get("body") or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="Пустое сообщение")
    #Цензура — ДО обрезки по длине (не после): если резать сначала, граница могла бы
    #попасть внутрь найденного слова и оставить необработанный обрубок незацензуренным
    #(см. тот же порядок в send_message).
    import profanity_filter
    body = profanity_filter.censor(body, mask=profanity_filter.MESSENGER_SAFE_MASK)
    #§D11: сохраняем текст ДО правки — модерация должна видеть оригинал (автор мог исправить
    #сообщение после жалобы). Пустых снимков не плодим.
    if (m.body or "") and m.body != body[:_MAX_MSG_CHARS]:
        db.add(MessageEdit(message_id=m.id, body_before=m.body, edited_at=_now()))
    m.body = body[:_MAX_MSG_CHARS]
    m.edited_at = _now()
    db.commit()
    db.refresh(m)
    _broadcast(db, m.conversation_id)
    return _msg_out(m, user.id)


@router.get("/messages/{mid}/history")
def message_history(mid: int, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """§D11: история редактирования сообщения (участникам беседы). Показывает версии ДО
    правок + текущий текст — чтобы было видно, что менялось.

    🔒 Удалённое у всех и скрытое лично («удалить у себя», очистка истории) — 404
    (проверка конфликтов 28.10.2026). Ручка брала сообщение мимо границ ленты, и любой
    участник по номеру читал текст, удалённый у всех, вместе со всеми прежними правками, —
    а с 4.1.6 ещё и data:URL удалённой картинки. Удалённое видит только модерация
    (`mod_conversation_messages`, со следом в журнале). Границы — та же `_personal_view`,
    что у ленты (§4.40)."""
    m = _message_in_conv(db, mid)
    part = _require_participant(db, m.conversation_id, user)
    visible = _personal_view(db, db.query(Message).filter(Message.id == mid),
                             m.conversation_id, part, user.id).first()
    if m.deleted_at or visible is None:
        raise HTTPException(status_code=404, detail="Сообщение не найдено")
    edits = (db.query(MessageEdit).filter(MessageEdit.message_id == mid)
             .order_by(MessageEdit.id.asc()).all())
    versions: list[dict] = [{"body": e.body_before, "at": e.edited_at} for e in edits]
    #Изображение не правится, и текущая версия у него одна — ссылкой, как в ленте.
    current = (media_refs.ref_url("m", str(m.id), m.body or "")
               if (m.kind or "") == "image" else (m.body or ""))
    versions.append({"body": current, "at": m.edited_at or m.created_at, "current": True})
    return {"versions": versions}


# ── Реакции (§D3) ────────────────────────────────────────────────────────────────────
@router.post("/messages/{mid}/reactions")
def add_reaction(mid: int, payload: dict = Body(...),
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Поставить реакцию-эмодзи (из белого списка). Идемпотентно: та же реакция от того же
    пользователя не дублируется."""
    emoji = str(payload.get("emoji") or "")
    if emoji not in _REACTIONS:
        raise HTTPException(status_code=400, detail="Недопустимая реакция")
    m = _message_in_conv(db, mid)
    _require_participant(db, m.conversation_id, user)
    #Реакция — не сообщение, но у собеседника она появляется под его же строкой, то есть
    #это способ дотянуться до человека, который этого не хочет. Блокировка обязана её
    #закрывать, иначе она дырява ровно в ту сторону, ради которой её ставят.
    _guard_direct_write(db, _conversation(db, m.conversation_id), user)
    if m.deleted_at:
        raise HTTPException(status_code=400, detail="Сообщение удалено")
    exists = (db.query(MessageReaction)
              .filter(MessageReaction.message_id == mid, MessageReaction.user_id == user.id,
                      MessageReaction.emoji == emoji).first())
    if exists is None:
        db.add(MessageReaction(message_id=mid, user_id=user.id, emoji=emoji, created_at=_now()))
        db.commit()
        _broadcast(db, m.conversation_id)
    return {"ok": True}


@router.delete("/messages/{mid}/reactions/{emoji}")
def remove_reaction(mid: int, emoji: str, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Снять СВОЮ реакцию."""
    m = _message_in_conv(db, mid)
    _require_participant(db, m.conversation_id, user)
    row = (db.query(MessageReaction)
           .filter(MessageReaction.message_id == mid, MessageReaction.user_id == user.id,
                   MessageReaction.emoji == emoji).first())
    if row is not None:
        db.delete(row)
        db.commit()
        _broadcast(db, m.conversation_id)
    return {"ok": True}


@router.get("/messages/{mid}/reactions")
def list_reactions(mid: int, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """Кто какие реакции поставил (для попапа «кто поставил»)."""
    m = _message_in_conv(db, mid)
    _require_participant(db, m.conversation_id, user)
    rows = db.query(MessageReaction).filter(MessageReaction.message_id == mid).all()
    names = _names_for(db, [r.user_id for r in rows])
    out: dict[str, list] = {}
    for r in rows:
        out.setdefault(r.emoji, []).append(names.get(r.user_id, r.user_id))
    return {"reactions": [{"emoji": e, "users": u, "count": len(u)} for e, u in out.items()]}


@router.delete("/messages/{mid}")
def delete_message(mid: int, scope: str = Query("self"),
                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Удалить сообщение. scope=self — скрыть у себя (MessageHidden, у других остаётся);
    scope=all — тумбстоун у всех (автор, либо admin/owner в группе/канале)."""
    m = _message_in_conv(db, mid)
    part = _require_participant(db, m.conversation_id, user)
    if scope == "all":
        if not _can_delete_for_all(part, m, user.id):
            raise HTTPException(status_code=403, detail="Нельзя удалить это сообщение у всех")
        if not m.deleted_at:
            m.deleted_at = _now()
            m.pinned = False               #удалённое не остаётся закреплённым
            db.commit()
            _broadcast(db, m.conversation_id)
        return {"ok": True, "scope": "all", "id": mid}
    #scope=self — скрыть только у себя (идемпотентно).
    exists = (db.query(MessageHidden)
              .filter(MessageHidden.message_id == mid, MessageHidden.user_id == user.id).first())
    if exists is None:
        db.add(MessageHidden(message_id=mid, user_id=user.id))
        db.commit()
    return {"ok": True, "scope": "self", "id": mid}


@router.post("/messages/{mid}/pin")
def pin_message(mid: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = _message_in_conv(db, mid)
    part = _require_participant(db, m.conversation_id, user)
    conv = _conversation(db, m.conversation_id)
    if not _can_pin(part, conv):
        raise HTTPException(status_code=403, detail="Недостаточно прав для закрепления")
    #Закрепление меняет ОБЩЕЕ состояние беседы и добавляет системную строку — у
    #заблокировавшего это появляется на экране так же, как сообщение.
    _guard_direct_write(db, conv, user)
    if m.deleted_at:
        raise HTTPException(status_code=400, detail="Сообщение удалено")
    m.pinned = True
    m.pinned_at = _now()
    m.pinned_by = user.id
    db.commit()
    db.refresh(m)
    _system(db, m.conversation_id, "pin_added", str(mid))     #§D6
    _broadcast(db, m.conversation_id)
    return _msg_out(m, user.id)


@router.delete("/messages/{mid}/pin")
def unpin_message(mid: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = _message_in_conv(db, mid)
    part = _require_participant(db, m.conversation_id, user)
    conv = _conversation(db, m.conversation_id)
    if not _can_pin(part, conv):
        raise HTTPException(status_code=403, detail="Недостаточно прав")
    m.pinned = False
    db.commit()
    _system(db, m.conversation_id, "pin_removed", str(mid))   #§D6
    _broadcast(db, m.conversation_id)
    return {"ok": True, "id": mid}


@router.get("/chats/{conv_id}/pinned")
def pinned_messages(conv_id: str, user: User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    """Закреплённые сообщения беседы (для плашки сверху)."""
    part = _require_participant(db, conv_id, user)
    q = (db.query(Message)
         .filter(Message.conversation_id == conv_id, Message.pinned == True,  # noqa: E712
                 Message.deleted_at == ""))
    #Закреп — общий для беседы, но очищенная у себя история им не возвращается: иначе
    #плашка сверху показывала бы ровно то, что человек только что стёр.
    rows = _personal_view(db, q, conv_id, part, user.id).order_by(Message.id.desc()).all()
    #⚠️ Вложение отдаём и здесь. Оно терялось на трёх путях сразу (находка аудита
    #25.08.2026): в ленте карточка файла была, а в закреплённых и в списке чатов —
    #нет. Расхождение между сериализациями ОДНОГО объекта замечают в последнюю
    #очередь: каждая по отдельности выглядит рабочей.
    out = _msgs_out(db, rows, user.id, {})
    _attach_rich_meta(db, out, user.id)               #закреплённая карточка активности — не сырой id
    return {"pinned": out}


#Пределы ОДНОЙ пересылки (аудит 17.10.2026). Обработчик создаёт «источники × адресаты»
#строк в одной транзакции под единственным писателем SQLite, а счётчик флуда видит запрос
#одним сообщением: без пределов один запрос заводил сколько угодно сообщений (50 повторов
#одного id на два одинаковых адресата давали 100 строк). Сто источников — выделение
#«как в Telegram»; двадцать адресатов — объявление по всем группам потока.
_FORWARD_MAX_SOURCES = 100
_FORWARD_MAX_TARGETS = 20
_FORWARD_MAX_TOTAL = 200


def _unique(values) -> list:
    """Без повторов, порядок — как прислал клиент (порядок пересылки виден в ленте)."""
    seen, out = set(), []
    for v in values:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


@router.post("/messages/forward")
def forward_messages(payload: dict = Body(...),
                     user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Переслать сообщения в другие беседы. Пропускаем адресатов, где пользователь не
    участник, и источники, которых он не видит/удалённые. Копия несёт снимок источника.

    🔒 ПЕРЕСЫЛКА — ТОЖЕ ЗАПИСЬ (аудит 17.10.2026). Здесь проверялись только участие и
    блокировка лички, а запреты обычной отправки — нет: читатель канала публиковал в него
    пересылкой, а заглушённый в группе (`/mute`) продолжал писать ею же. Теперь по КАЖДОМУ
    адресату — та же дверь, что у отправки и правки (`_ensure_may_write`, §4.27), без
    счётчика флуда: его запрос проходит один раз, а объём пачки считается отдельно.

    ⚠️ Отказ по ЛЮБОМУ адресату отменяет всю пересылку: половина пачки в одних чатах и
    тишина в других хуже честного отказа, после которого человек уберёт лишний чат."""
    try:
        mids = _unique(int(x) for x in (payload.get("message_ids") or []))
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail="Неверный список сообщений") from e
    targets = _unique(str(x) for x in (payload.get("to_conversation_ids") or []))
    if not mids or not targets:
        raise HTTPException(status_code=400, detail="Нужны message_ids и to_conversation_ids")
    if len(mids) > _FORWARD_MAX_SOURCES:
        raise HTTPException(status_code=400,
                            detail=f"За раз можно переслать не больше {_FORWARD_MAX_SOURCES} сообщений")
    if len(targets) > _FORWARD_MAX_TARGETS:
        raise HTTPException(status_code=400,
                            detail=f"За раз можно выбрать не больше {_FORWARD_MAX_TARGETS} чатов")

    #Источники отбираются один раз: что можно переслать, от адресата не зависит.
    sources = []
    for mid in mids:
        src = db.query(Message).filter(Message.id == mid).first()
        if src is None or src.deleted_at:
            continue
        if _participant(db, src.conversation_id, user.id) is None:
            continue                       #нельзя переслать то, что не видишь
        #§12: отчёт по группе — это оценки ВСЕЙ группы. Куда он поедет дальше, решает
        #куратор/администрация; родитель или студент, получивший кнопку, переслать её
        #уже не может (иначе успеваемость группы разошлась бы по чужим чатам).
        if (src.kind or "") == "report" and user.role not in ("teacher", "admin"):
            continue
        #🔒 Карточки активности и доски НЕ пересылаются вовсе. Они привязаны к своей
        #беседе: открыть их снаружи нельзя (403 в `_require_activity_participant`), то
        #есть в чужой ленте повисла бы кнопка, которая ни у кого не работает, — а
        #вместе с ней уехали бы заголовок и статус (заголовок пишет преподаватель, там
        #бывает тема контрольной). Возражение аудита, 15.08.2026.
        if (src.kind or "") in ("activity", "board"):
            continue
        sources.append(src)

    #Адресаты: в чужую беседу переслать нельзя (пропуск, как и раньше), а в свою — только
    #если в неё сейчас можно писать. Блокировку лички эта дверь проверяет тоже, и отказ
    #у неё ОБЩИЙ: он не имеет права раскрывать блокировку.
    allowed: list[str] = []
    for conv_id in targets:
        part = _participant(db, conv_id, user.id)
        if part is None:
            continue
        _ensure_may_write(db, _conversation(db, conv_id), part, user, new_message=False)
        allowed.append(conv_id)

    total = len(sources) * len(allowed)
    if total > _FORWARD_MAX_TOTAL:
        raise HTTPException(status_code=400,
                            detail=f"За раз можно переслать не больше {_FORWARD_MAX_TOTAL} "
                                   f"сообщений с учётом всех чатов — выберите меньше")
    if total:
        _guard_flood(db, user)               #одно действие человека — одна отметка
        wait = msg_limit.bucket_take("forward", user.id, total)
        if wait:
            raise HTTPException(status_code=429, headers={"Retry-After": str(wait)},
                                detail=f"Слишком много пересылок подряд. Подождите {wait} с.")
    made = 0
    #🔥 РАССЫЛКА И ХУК — ТОЛЬКО ТУДА, КУДА РЕАЛЬНО ЛЕГЛО СООБЩЕНИЕ (20.09.2026, находка
    #ревью M05). Ниже стоял второй проход ПО ИСХОДНОМУ СПИСКУ `targets`, то есть по
    #тому, что прислал клиент, — а первый проход часть адресатов пропускает: чужая
    #беседа (не участник), карточка активности, отчёт не от преподавателя, удалённый
    #источник. Для пропущенных всё равно звался `_broadcast` и `_hook_moderation`.
    #
    #Цена была настоящей и обходила границу доступа: достаточно подставить id ЧУЖОГО
    #чата поддержки, и пересылка «не удалась» (`forwarded: 0`), а тикет в нём завёлся
    #или обновился — с системной репликой автоответчика и сдвинутой меткой «человек
    #написал». То есть посторонний двигал чужое обращение в очереди модерации, ничего
    #в него не отправив.
    #
    #⚠️ Дубли схлопнуты ещё на входе (`_unique`): повтор адресата давал вторую рассылку и
    #второй проход хука, а повтор источника — вторую копию того же сообщения.
    senders = {u.id: u for u in db.query(User).filter(
        User.id.in_({s.sender_id for s in sources if s.sender_id})).all()} if sources else {}
    #Ни одно сообщение не прошло отбор — ни для одной беседы не случилось НИЧЕГО, и
    #сообщать о ней некому.
    delivered: list[str] = allowed if sources else []
    for conv_id in delivered:
        for src in sources:
            sender = senders.get(src.sender_id)
            #Источник пересылки — исходный автор оригинала (а не тот, кто раньше переслал).
            db.add(Message(
                conversation_id=conv_id, sender_id=user.id, body=src.body, created_at=_now(),
                #Тип и формат обязаны переехать вместе с телом: без них пересланная кнопка
                #отчёта превращалась в текстовое сообщение с сырым id («rpt:К75/1|3»).
                kind=(src.kind or "text"), body_format=(src.body_format or "markdown"),
                #🔥 И ФАЙЛ ТОЖЕ (аудит 17.10.2026). Копия получала `kind="file"` без
                #`attachment_id`: отправителю «переслано», а у получателя карточка без
                #файла — при пустой подписи сообщение не несло вообще ничего. Пересылка
                #ссылается на ТОТ ЖЕ файл (models.Attachment), а скачать его участник
                #беседы-адресата может через это видимое сообщение (`attachment_url`).
                attachment_id=(src.attachment_id or ""),
                fwd_from_sender_id=(src.fwd_from_sender_id or src.sender_id),
                fwd_from_conv_id=(src.fwd_from_conv_id or src.conversation_id),
                fwd_from_created_at=(src.fwd_from_created_at or src.created_at),
                #Снимок подписи живёт в сообщении НАВСЕГДА и виден всем в беседе-адресате,
                #поэтому модератор попадает в него номером (аудит 21.10.2026).
                fwd_sender_name=(src.fwd_sender_name or (
                    (moderator_display_name(sender) if _masked_for(sender) else sender.full_name)
                    if sender else "")),
            ))
            made += 1
    #Пересылка в ⚙ — тоже обращение, и маршрут у неё тот же: в одной транзакции (F-14).
    mod_replies = {cid: _route_moderation(db, cid, user, "") for cid in delivered}
    db.commit()
    for conv_id in delivered:
        _broadcast(db, conv_id)
        #🔥 ПЕРЕСЫЛКА В ЧАТ МОДЕРАЦИИ — ТОЖЕ ОБРАЩЕНИЕ (нашёл аудит 12.09.2026).
        #Студент видит оскорбление, открывает ⚙ «Модерация», пересылает туда сообщение
        #(«вот, разберитесь») и НЕ пишет ни слова. Пока хук стоял только в `send_message`,
        #тикета не заводилось: сообщение в чате есть, в очереди обращения нет, метка
        #«человек написал» не двигается — ровно тот тихий отказ, против которого очередь
        #и заведена.
        _hook_moderation(db, conv_id, mod_replies.get(conv_id, ""))
    return {"forwarded": made}


@router.post("/reports")
def report_message(payload: dict = Body(...),
                   user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Пожаловаться на сообщение → создаётся тикет модерации со СНИМКОМ текста (контекст
    сохранится, даже если сообщение потом удалят). На своё сообщение жаловаться нельзя."""
    mid = int(payload.get("message_id") or 0)
    m = _message_in_conv(db, mid)
    _require_participant(db, m.conversation_id, user)   #жаловаться может только участник
    if m.sender_id == user.id:
        raise HTTPException(status_code=400, detail="Нельзя пожаловаться на своё сообщение")
    #Повтор открытой жалобы на то же сообщение — прежний тикет, не новый (F-13).
    same = (db.query(MessageReport)
            .filter(MessageReport.reporter_id == user.id, MessageReport.message_id == mid,
                    MessageReport.status.in_(("open", "in_review"))).first())
    if same is not None:
        return {"ok": True, "report_id": same.id, "duplicate": True}
    _require_report_quota(db, user.id)
    reason = payload.get("reason_code")
    reason = reason if reason in _REASONS else "other"
    desc = (payload.get("description") or "").strip()[:2000]
    rep = MessageReport(
        message_id=mid, conversation_id=m.conversation_id,
        message_snapshot=_body_snapshot(m), reporter_id=user.id, reported_user_id=m.sender_id,
        reason_code=reason, description=desc, created_at=_now(), status="open",
    )
    db.add(rep)
    db.commit()
    db.refresh(rep)
    return {"ok": True, "report_id": rep.id}
