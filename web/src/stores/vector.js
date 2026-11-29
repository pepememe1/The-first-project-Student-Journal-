/**
 * vector.js — ОБЩЕЕ состояние чата с Вектором (одна переписка на приложение).
 *
 * Как в десктопе «одна история для шторки и вкладки»: и боковой док (VectorDock), и
 * вкладка «ИИ Помощник» (VectorPage) работают с ЭТИМ store — сообщения, состояние
 * маскота и эмоции общие. Цифры считает сервер (/web/vector/ask) из реальных данных.
 */
import { defineStore } from 'pinia'
import { ref, computed, watch } from 'vue'
import { vectorApi, parentApi } from '@/api/endpoints'
import { isStaleSession } from '@/api/responseOwner'
import { isJournalKeyboardQuestion } from '@/utils/gradeKeys'
import { answerOffline } from '@/utils/vectorOffline'
import { chatEmote } from '@/config/mascot'
import { QUICK_COMMANDS } from '@/config/vectorCommands'
import { useAuthStore } from './auth'
import { useTtsStore } from './tts'
import { useEasterStore } from './easterEggs'
import { useLocaleStore } from './locale'

import { greetingKey, greetingName, namePart } from '@/utils/vectorGreeting'

export const useVectorStore = defineStore('vector', () => {
  const auth = useAuthStore()
  const tts = useTtsStore()
  const locale = useLocaleStore()

  // Первое сообщение — по РОЛИ и по ИМЕНИ (28.09.2026): «Здравствуйте, Анна Петровна!»
  // преподавателю, «Привет, Арюна!» студенту. Раньше строка была одна на всех, и
  // администратору предлагались вопросы студента (см. utils/vectorGreeting.js).
  function greetingText() {
    const u = auth.user
    return locale.t(greetingKey(u?.role), { name: namePart(greetingName(u), locale.active) })
  }
  const messages = ref([
    { role: 'vector', text: greetingText() },
  ])
  // Приветствие — заглушка ДО первого реального ответа сервера (тот уже приходит на
  // нужном языке через locale_on/prefs.locale). Пока пользователь ничего не спросил,
  // смена языка И смена вошедшего обязаны переписать и её: иначе «выбрал English, а
  // текст тот же», а вошедший вторым видит имя первого.
  watch(() => [locale.active, auth.user?.login, auth.user?.role], () => {
    if (messages.value.length === 1 && messages.value[0].role === 'vector') {
      messages.value[0].text = greetingText()
    }
  })
  const input = ref('')
  //Вопрос, заданный, пока Вектор отвечал на прежний: уходит сразу после ответа. Раньше
  //Enter в это время молча ничего не делал, а быстрая команда стирала набранное (28.10.2026).
  const queued = ref(null)
  const state = ref('greeting')      // greeting | idle | thinking | speaking
  const lastMood = ref('neutral')
  const lastIntent = ref('help')
  // Свёрнут ли боковой док (пользователь может спрятать панель). Запоминаем в localStorage,
  // чтобы состояние держалось между страницами и перезапусками.
  // ⚠️ ПО УМОЛЧАНИЮ СВЁРНУТ (с 3.5.6). Раньше умолчанием было «раскрыт», и это было
  // допустимо, пока шторка РАЗДВИГАЛА страницу: контент сужался, но был виден весь.
  // Теперь она НАКЛАДЫВАЕТСЯ поверх (см. AppShell.vue) — при раскрытом умолчании человек
  // на первом же входе видел бы дашборд с закрытой правой третью: карточки статистики и
  // список предметов уходили под панель. Проверено вживую скриншотом, а не в уме.
  // Раскрыл сам — запомним и будем открывать (значение 'shown').
  const collapsed = ref(localStorage.getItem('gb.vectorDock') !== 'shown')
  function setCollapsed(v) {
    collapsed.value = !!v
    try { localStorage.setItem('gb.vectorDock', v ? 'hidden' : 'shown') } catch { /* приватный режим */ }
  }
  // Счётчик отправленных — компоненты по нему скроллят свой чат вниз (у каждого свой контейнер).
  const tick = ref(0)

  const sprite = computed(() => chatEmote(state.value, lastMood.value, lastIntent.value))
  // Анимация чата = само состояние (greeting|idle|thinking|speaking) — имена совпадают
  // с файлами /mascot/anim/*.webp. Это «действие» Вектора (гибрид: анимации в чате,
  // а статичные эмоции по успеваемости — на дашборде, см. §5).
  const anim = computed(() => state.value)
  const label = computed(() => ({
    greeting: locale.t('vectorPage.labelGreeting', 'Привет!'),
    thinking: locale.t('vectorPage.labelThinking', 'Думаю…'),
    speaking: locale.t('vectorPage.labelSpeaking', 'Отвечаю'),
    idle: locale.t('vectorPage.labelIdle', 'Готов помочь'),
  }[state.value] || locale.t('vectorPage.labelIdle', 'Готов помочь')))
  const cmds = computed(() => QUICK_COMMANDS[auth.role] || QUICK_COMMANDS.student)

  // Анимация «печати» ответа по символам — потребляется И VectorPage.vue (вкладка «ИИ
  // Помощник»), И VectorDock.vue (боковая шторка): состояние общее на весь мессенджер
  // Вектора. typingReveal ничего в самих messages не меняет, это отдельная надстройка
  // поверх общего списка сообщений — каждый потребитель сам решает, как её показывать.
  // index — какое сообщение сейчас «печатается», text — уже открытая часть, done — конец.
  const typingReveal = ref({ index: -1, text: '', done: true })
  let typingTimer = null
  function _stopTypingTimer() {
    clearInterval(typingTimer)
    typingTimer = null
  }
  // Скорость подстраивается под РЕАЛЬНУЮ длительность озвучки (durationMs из tts.speak —
  // «поспевать за бубнежом»); нет длительности (TTS выключен/фолбэк) — запасной темп по
  // числу символов, чтобы анимация всё равно была, просто не идеально в такт звуку.
  const _FALLBACK_MS_PER_CHAR = 45
  const _MAX_TYPING_MS = 3500
  /**
   * 🔥 ПУЗЫРЬ ОБЪЯВЛЯЕМ ПЕЧАТАЮЩИМСЯ В ТОТ ЖЕ ТИК, ЧТО И ДОБАВЛЯЕМ СООБЩЕНИЕ
   * (15.09.2026, живая жалоба: «сначала показывается полностью, потом пропадает и
   * печатается побуквенно»).
   *
   * Причина была ровно в разрыве между двумя событиями: ответ клали в `messages`
   * сразу, а печать начиналась позже — со СТАРТА ОЗВУЧКИ (`onStart`) или по
   * запасному таймеру через 1.8 с. Всё это время `typingReveal` указывал на
   * ПРЕДЫДУЩЕЕ сообщение с `done: true`, поэтому `displayText(i)` честно отдавал
   * полный текст нового. Потом печать стартовала, обрезала его до нуля — и это
   * читается как «моргнуло».
   *
   * Поэтому `_armTyping` ставит метку «этот пузырь пуст и ещё печатается» БЕЗ
   * таймера, а `_startTyping` только задаёт темп. Ждать `durationMs` в самом
   * `_armTyping` нельзя: длительность приходит вместе со звуком, а пузырь должен
   * быть пуст с первого кадра.
   */
  function _armTyping(index) {
    _stopTypingTimer()
    typingReveal.value = { index, text: '', done: false }
  }
  function _startTyping(index, fullText, durationMs) {
    _stopTypingTimer()
    const total = fullText.length
    if (!total) { typingReveal.value = { index, text: '', done: true }; return }
    //🔥 ПОТОЛОК ДЛИТЕЛЬНОСТИ ПЕЧАТИ (01.10.2026, живой прогон: карточка студента в 600
    //символов печаталась 31 секунду — ровно столько, сколько её читает голос). Со стороны
    //это «Вектор молчит», а цифры, ради которых спрашивали, видны через полминуты. Текст
    //имеет право обогнать голос — читают быстрее, чем слушают; отставать на десятки
    //секунд не имеет. Короткие ответы идут в прежнем темпе. Жёсткий верх — 3.5 с: потолок
    //«2.5 с + 4 мс на символ» длинный список должников (2.6 тыс. символов) печатал 13 с
    //(живой прогон 27.10.2026).
    const dur = Math.min(Math.max(300, durationMs || total * _FALLBACK_MS_PER_CHAR),
                         2500 + total * 4, _MAX_TYPING_MS)
    const startedAt = performance.now()
    typingReveal.value = { index, text: '', done: false }
    typingTimer = setInterval(() => {
      const elapsed = performance.now() - startedAt
      const n = Math.min(total, Math.floor((elapsed / dur) * total))
      typingReveal.value = { index, text: fullText.slice(0, n), done: n >= total }
      if (n >= total) _stopTypingTimer()
    }, 40)
  }
  // Ответ ещё печатался, а уже пришёл новый вопрос — договаривать нечего, показываем
  // прежнее сообщение целиком (иначе оно навсегда осталось бы недопечатанным).
  function _completeTyping() {
    if (typingReveal.value.done) return
    const idx = typingReveal.value.index
    const full = messages.value[idx]?.text ?? typingReveal.value.text
    _stopTypingTimer()
    typingReveal.value = { index: idx, text: full, done: true }
  }
  // Двойной клик по печатающемуся сообщению — сразу показать целиком (см. VectorPage.vue).
  function skipTyping() { _completeTyping() }

  let answerGeneration = 0
  let settleTimer = null
  let speakSafety = null      // бэкстоп: если событие конца звука не придёт — не «говорим» вечно
  function settle() {
    clearTimeout(settleTimer)
    settleTimer = setTimeout(() => { if (state.value === 'speaking') state.value = 'idle' }, 3000)
  }
  // Приветствие уходит в покой (вызывается один раз при первом монтировании).
  function greetSettle() {
    clearTimeout(settleTimer)
    settleTimer = setTimeout(() => { if (state.value === 'greeting') state.value = 'idle' }, 2500)
  }

  // Автоплей нужно «разбудить» жестом. На ПЕРВЫЙ любой жест — МОЛЧА разблокируем звук
  // (без озвучки), чтобы к первому ответу он уже был готов. Здесь ничего не проговариваем
  // (раньше тут срабатывало приветствие — и оно «выстреливало» на бургер-меню; см. greetOnce).
  if (typeof window !== 'undefined') {
    const primeAudio = () => {
      window.removeEventListener('pointerdown', primeAudio)
      window.removeEventListener('keydown', primeAudio)
      tts.unlock()
    }
    window.addEventListener('pointerdown', primeAudio, { passive: true })
    window.addEventListener('keydown', primeAudio)
  }

  // Приветствие голосом — вызывается ТОЛЬКО при открытии вкладки «ИИ Помощник» (VectorPage),
  // один раз за сессию и только если пользователь ещё ничего не спрашивал.
  let greeted = false
  function greetOnce() {
    if (greeted) return
    greeted = true
    tts.unlock()
    if (tts.enabled && !messages.value.some(m => m.role === 'user')) {
      const g = messages.value.find(m => m.role === 'vector')
      if (g) tts.speak(g.text)
    }
  }

  // displayText — что показать в СВОЁМ пузыре (может быть переводом кнопки быстрой
  // команды); t — что реально уйдёт в /web/vector/ask. Раздельно потому, что серверный
  // классификатор (vector_nlu.py) понимает только русские ключевые слова (см.
  // config/vectorCommands.js) — нельзя ни переводить запрос (сломает распознавание),
  // ни показывать пользователю русский текст под английской кнопкой (путает).
  async function send(text, displayText) {
    //Разблокируем автоплей ПРЯМО в жесте (клик/Enter): дальше будет сетевой запрос, и
    //без этого браузер зарежет воспроизведение WAV после паузы (см. tts.unlock).
    tts.unlock()
    const fromInput = text === undefined || text === null
    const t = (fromInput ? input.value : text).trim()
    if (!t) return
    if (state.value === 'thinking') {
      queued.value = { text: t, displayText }
      if (fromInput) input.value = ''
      return
    }
    // 🔥 НОЧНАЯ СМЕНА FNAF. Если Вектора «нет на месте», заданный вопрос его возвращает.
    // Хук стоит ЗДЕСЬ, а не в двух компонентах: спросить можно и со вкладки «ИИ
    // Помощник», и из боковой шторки, и одно из двух мест однажды забыли бы — это наш
    // самый частый класс дефекта. Когда игра не идёт, вызов ничего не стоит.
    useEasterStore().fnafLure()
    //Новый вопрос — сразу глушим прежнюю озвучку (barge-in), не дожидаясь нового ответа:
    //Вектор не должен договаривать старое, пока пользователь уже спросил другое.
    const generation = ++answerGeneration
    const isCurrent = () => generation === answerGeneration
    clearTimeout(settleTimer)
    clearTimeout(speakSafety)
    tts.stop()
    //Прошлый ответ ещё «печатался» — договаривать нечего, раз уже спросили новое.
    _completeTyping()
    messages.value.push({ role: 'user', text: (displayText || '').trim() || t })
    //Поле чистим, только если вопрос из него: быстрая команда и голос набранное не стирают.
    if (fromInput) input.value = ''
    state.value = 'thinking'
    tick.value++
    let answer = null
    let msgIndex = -1
    try {
      // У родителя свой эндпоинт: факты собираются в скоупе его ребёнка, а обычный
      // /web/vector/ask роль parent не обслуживает (и не должен — там нет его данных).
      const { data } = auth.role === 'parent'
        ? await parentApi.vectorAsk(t)
        : await vectorApi.ask(t)
      if (!isCurrent()) return
      lastMood.value = data.mood || 'neutral'
      lastIntent.value = data.intent || 'help'
      answer = data.text || locale.t('vectorPage.done', 'Готово.')
      msgIndex = messages.value.length
      messages.value.push({ role: 'vector', text: answer })
      //Метку ставим В ТОМ ЖЕ тике, что и сообщение, иначе пузырь успеет показать текст
      //целиком до старта печати (см. _armTyping).
      _armTyping(msgIndex)
    } catch (e) {
      // ⚠️ Ответа нет ВООБЩЕ — значит связи нет, и это не ошибка, а рабочий режим:
      // отвечает офлайн-помощник по сохранённым данным (см. utils/vectorOffline.js).
      // Различать обязательно: ответ с кодом (даже 500) означает, что сервер на связи,
      // и подменять его локальным разбором нельзя — там ответ полнее и он авторитетнее.
      // Запоздавший отказ не может менять очередь следующего аккаунта.
      if (!isCurrent() || isStaleSession(e)) return
      if (!e.response) {
        const local = isJournalKeyboardQuestion(t)
          ? { text: locale.t('teacherJournal.legendKeys'), intent: 'journal_keyboard', mood: 'happy' }
          : answerOffline(t)
        lastIntent.value = local.intent
        lastMood.value = local.mood
        //Тайм-аут при ЖИВОЙ сети — не «без интернета»: сервер на связи, но долго ждёт
        //(например, портал расписания). Живой прогон 01.10.2026: «расписание на завтра» →
        //20 с → «Работаю без интернета» у человека с исправным интернетом.
        const slow = e?.code === 'ECONNABORTED'
          && (typeof navigator === 'undefined' || navigator.onLine !== false)
        const head = slow
          ? locale.t('vectorPage.slowMode', 'Сервер долго не отвечает — отвечаю по сохранённым данным.')
          : locale.t('vectorPage.offlineMode', 'Работаю без интернета, по сохранённым данным.')
        answer = `${head}\n\n${local.text}`
        msgIndex = messages.value.length
        messages.value.push({ role: 'vector', text: answer, offline: true })
        _armTyping(msgIndex)
      } else {
        const notReady = e.response?.status === 404
        //Отказ ПО ПРАВАМ (403) несёт причину от сервера — например, родителю «привязка ещё
        //не подтверждена студентом». «Не удалось получить ответ, попробуйте снова» здесь
        //неправда: повтор даст тот же отказ, и человек будет жать до бесконечности.
        const detail = e.response?.status === 403 && typeof e.response?.data?.detail === 'string'
          ? e.response.data.detail : ''
        messages.value.push({
          role: 'vector',
          text: detail || (notReady
            ? locale.t('vectorPage.offline', 'Серверный «Вектор» ещё подключается.')
            : locale.t('vectorPage.failed', 'Не удалось получить ответ. Попробуйте снова.')),
        })
        lastMood.value = 'neutral'
      }
    }
    tick.value++
    // Переход к анимации речи. На ПРИВЕТСТВИЕ (hello) Вектор сначала МАШЕТ (greeting),
    // потом «говорит». hold=true — анимация речи ДЕРЖИТСЯ, пока играет звук (её погасит
    // onEnd); hold=false — обычная выдержка ~3с (когда озвучки нет).
    const startSpeaking = (hold) => {
      if (!isCurrent()) return
      if (lastIntent.value === 'hello') {
        state.value = 'greeting'
        clearTimeout(settleTimer)
        settleTimer = setTimeout(() => {
          if (!isCurrent() || state.value !== 'greeting') return
          state.value = 'speaking'
          if (!hold) settle()
        }, 1400)
      } else {
        state.value = 'speaking'
        if (!hold) settle()
      }
      // Пока TTS готовит звук, состояние остаётся thinking. Вопрос из очереди
      // можно отправить только после перехода, иначе send положит его назад.
      const next = queued.value
      queued.value = null
      if (next) queueMicrotask(() => {
        if (isCurrent()) send(next.text, next.displayText)
      })
    }
    // Есть ответ и озвучка включена → маскот ДЕРЖИТ «думает», пока синтез едет, начинает
    // говорить РОВНО со стартом звука (onStart) и держит анимацию речи, ПОКА звук не
    // кончится (onEnd). Если звук не пришёл (медленный/сбой) — обычная выдержка через таймаут.
    if (answer && tts.enabled) {
      let triggered = false
      const startFrom = (hold, durationMs) => {
        if (triggered || !isCurrent()) return
        triggered = true
        startSpeaking(hold)
        _startTyping(msgIndex, answer, durationMs)
      }
      clearTimeout(speakSafety)
      tts.speak(answer, {
        onStart: (durationMs) => {
          if (!isCurrent()) return
          startFrom(true, durationMs)
          //Бэкстоп на случай, если onEnd не придёт (редкий сбой аудио).
          clearTimeout(speakSafety)
          speakSafety = setTimeout(() => {
            if (state.value === 'speaking' || state.value === 'greeting') state.value = 'idle'
          }, 20000)
        },
        onEnd: () => {
          if (!isCurrent()) return
          clearTimeout(speakSafety); clearTimeout(settleTimer)
          if (state.value === 'speaking' || state.value === 'greeting') state.value = 'idle'
        },
      })
      setTimeout(() => startFrom(false), 1800)   // звук не пришёл → обычная выдержка
    } else {
      startSpeaking(false)
      //Озвучки нет (выключена/ошибка) — печатаем всё равно, запасным темпом по символам.
      if (answer) _startTyping(msgIndex, answer, null)
    }
  }
  function ask(q, displayText) { send(q, displayText) }

  // 🔒 СБРОС ПРИ ВЫХОДЕ ИЗ АККАУНТА. Живой отзыв 3.6: преподаватель, войдя после
  // студента на той же машине, увидел в переписке ЧУЖОЙ вопрос про оценки. Причина не
  // в сервере — ответы Вектора нигде не сохраняются; переписка лежит в памяти этого
  // store, а SPA при выходе НЕ перезагружается (клиентский роутинг), поэтому состояние
  // просто переживало смену пользователя. «После перезагрузки пропало» — тот же признак.
  // Ровно эта дыра однажды уже была у мессенджера, и лечится она так же — явным reset()
  // из auth.logout(). Чистим ВСЁ, что несёт следы человека: саму переписку, поле ввода,
  // настроение/интент последнего ответа и флаг «уже поздоровались».
  // ⚠️ `collapsed` НЕ трогаем: это настройка устройства («я не хочу видеть шторку»),
  // а не данные пользователя, и сбрасывать её при каждом выходе было бы навязчиво.
  function reset() {
    answerGeneration++
    clearTimeout(settleTimer)
    clearTimeout(speakSafety)
    _stopTypingTimer()
    tts.stop()
    messages.value = [{ role: 'vector', text: greetingText() }]
    input.value = ''
    queued.value = null
    state.value = 'greeting'
    lastMood.value = 'neutral'
    lastIntent.value = 'help'
    typingReveal.value = { index: -1, text: '', done: true }
    tick.value = 0
    greeted = false
  }

  return { messages, input, queued, state, lastMood, lastIntent, tick, collapsed, setCollapsed,
           sprite, anim, label, cmds, send, ask, greetSettle, greetOnce,
           typingReveal, skipTyping, reset }
})
