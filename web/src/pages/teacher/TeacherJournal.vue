<script setup>
// TeacherJournal — журнал преподавателя, порт десктопного teacher_dashboard._update_table:
//  • компактная таблица, выровнена ВЛЕВО (не расползается при 1–2 занятиях);
//  • значения ячеек — селекты по типу (Лекция ✓/Н/Б/О; Практика 2–5/Н; Экзамен 2–5/Н с
//    «(Зачтено)/(Не зачтено)» и назначением пересдачи, как на ПК);
//  • заголовок занятия читаемый: тип №, дата, тема (2 строки + полная в тултипе);
//  • ПКМ по заголовку — меню «Изменить / Пересдача / Удалить»; двойной клик — правка
//    (в модалке видна полная тема); ✎/✕ прямо в шапке;
//  • зебра, цветные оценки/средний, строка «средний по группе»;
//  • дата нового занятия — автоматически сегодняшняя.
// Всё пишется в те же таблицы, что синк десктопа → изменения доезжают до ПК pull'ом.
import { ref, computed, watch, nextTick, onMounted, onBeforeUnmount } from 'vue'
import StickyXScroll from '@/components/ui/StickyXScroll.vue'
import OfficeImportDialog from '@/components/ui/OfficeImportDialog.vue'
import { gradeProposals } from '@/utils/officeImport'
// Положение ПКМ-меню считает общий модуль — тот же, что у меню сообщения в мессенджере.
// Своя копия правила разошлась бы с ним на первой же правке (и уже разошлась: здесь
// клампилась только горизонталь).
import { menuMaxHeight, placeMenu } from '@/utils/menuPlacement'
import { useRoute } from 'vue-router'
import { teacherApi, termsApi } from '@/api/endpoints'
import { isStaleSession } from '@/api/responseOwner'
import {
  enqueueGrade, enqueueLessonCreate, enqueueLessonDelete, enqueueLessonUpdate, newLessonId,
  enqueueTermGrade, isTempId, pendingGrade, pendingLessons, storageFailed,
} from '@/api/outbox'
import EmptyState from '@/components/ui/EmptyState.vue'
import AppButton from '@/components/ui/AppButton.vue'
import { attemptKey, needsRetake as needsRetakeShared } from '@/utils/grades'   //контракт с Python
import { BUFFER_TIMEOUT_MS, journalCommand, resolveKey } from '@/utils/gradeKeys'
import { isHandheld } from '@/utils/device'
import { practiceAverage, scaleValues, toFivePoint, groupAverage as groupAverageOf, markOfAverage } from '@/utils/grading'  //кастомная шкала препода (§ролей, 3.3.1) + офлайн-пересчёт среднего
import { markTextClass } from '@/utils/markTone'
import { useDelayedFlag } from '@/composables/useDelayedFlag'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import MicButton from '@/components/vector/MicButton.vue'
import GradePicker from '@/components/teacher/GradePicker.vue'
import VoiceCommandDialog from '@/components/vector/VoiceCommandDialog.vue'
import { useLocaleStore } from '@/stores/locale'
import haptics from '@/utils/haptics'
import { useAuthStore } from '@/stores/auth'
import { recallChoice, rememberChoice, pickRemembered } from '@/utils/lastChoice'
import { addDays, collegeDdmmyyyy, collegeHhmm } from '@/utils/collegeTime'
import GbIcon from '@/components/ui/GbIcon.vue'
import OfficeExportDialog from '@/components/ui/OfficeExportDialog.vue'
import { parseRuDate, lessonDateIssue, lessonMarkCount, duplicateLesson, lessonNumberOk }
  from '@/utils/lessonChecks'

const toast = useToast()
const { confirm, prompt } = useConfirm()
const locale = useLocaleStore()
const route = useRoute()
const auth = useAuthStore()

const groups = ref([])
const subjects = ref([])
const group = ref('')
const subject = ref('')
const data = ref(null)
const gradeImport = ref(false)
const importLesson = ref('')
const importFields = ['fio', 'surname', 'name', 'patronymic', 'grade']
const importContext = computed(() => JSON.stringify([group.value, subject.value, importLesson.value]))

function analyzeGradeImport(rows, header, columns) {
  if (data.value?.group !== group.value || data.value?.subject !== subject.value) return []
  return gradeProposals(rows, header, columns, data.value, importLesson.value)
}

async function applyGradeImport(rows) {
  const failed = []
  const context = importContext.value
  for (const row of rows) {
    const { student, lessonId, grade, baseSeq } = row.value
    if (context !== importContext.value) {
      failed.push(row)
      continue
    }
    try {
      await teacherApi.setGrade(student.surname, student.name, lessonId, grade, student.student_id, baseSeq)
    } catch {
      failed.push(row)
    }
  }
  if (context === importContext.value) await load()
  return failed
}
const loading = ref(false)
const saving = ref(false)

// ── Учебный период: преподаватель работает ИСКЛЮЧИТЕЛЬНО с ТЕКУЩИМ термином ──────
// Ручного переключателя семестра здесь больше нет (убран по живому отзыву — путал
// «какой семестр сейчас редактируется» с архивным просмотром, а термин и так
// считается сервером исключительно по дате, см. CLAUDE.md). currentTerm остаётся
// только ради подписи в аттестации.
const currentTerm = ref(null)
function termLabel(t) {
  if (!t) return ''
  const sem = t.semester === 1
    ? locale.t('teacherJournal.termAutumn', 'осенний')
    : locale.t('teacherJournal.termSpring', 'весенний')
  return locale.t('teacherJournal.termLabelFormat', { year: t.year, semester: sem })
}
async function loadTerm() {
  try { currentTerm.value = (await termsApi.list()).data.current } catch { /* */ }
}

onMounted(async () => {
  try {
    const o = (await teacherApi.overview()).data
    groups.value = o.groups || []
    subjects.value = o.subjects || []
    // Deep-link из статистики (§ИИ Помощник → диаграммы → «Открыть журнал»): группа/
    // предмет пришли в query. Подставляем, ТОЛЬКО если они реально есть в списках
    // этого преподавателя — иначе чужой/опечатанный параметр молча выбрал бы то,
    // что сервер потом всё равно откажется отдавать.
    const qGroup = String(route.query.group || '')
    const qSubject = String(route.query.subject || '')
    //Нет ссылки — открываем то, с чем человек работал в прошлый раз, а не первую группу
    //списка (`utils/lastChoice.js`): выбирать её заново на каждой странице — лишний шаг,
    //на котором ещё и ошибаются группой.
    const last = recallChoice(auth.user?.login)
    group.value = pickRemembered(groups.value, qGroup, last.group)
    subject.value = pickRemembered(subjects.value, qSubject, last.subject)
  } catch { /* */ }
  workloadReady.value = true
  await loadTerm()
  document.addEventListener('click', closeCtx)
})
onBeforeUnmount(() => document.removeEventListener('click', closeCtx))

// 🔥 ПЕРЕЗАГРУЗКА ТОГО ЖЕ ЖУРНАЛА НЕ УБИРАЕТ ТАБЛИЦУ С ЭКРАНА (01.10.2026, жалоба
// Ярослава: «ставим оценку — автосохранение, а потом отматывает в верх списка»). После
// каждой оценки журнал перечитывается (средний считает сервер), а шаблон на время загрузки
// показывал вместо ТАБЛИЦЫ строку «Загрузка…»: страница схлопывалась, прокрутка вставала
// наверх, фокус уходил с ячейки, потом таблица рисовалась заново. Теперь надпись — только
// когда на экране журнал ДРУГОЙ пары «группа|предмет» (первое открытие, смена выбора);
// перечитывание того же журнала идёт под живой таблицей.
// ⚠️ Номер запроса: две оценки подряд — два перечитывания, и ответ на ПЕРВЫЙ мог прийти
// последним, откатив на экране вторую оценку; при смене группы — положить старый журнал
// под заголовок новой. Применяется только ответ на последний запрос.
const shownKey = ref('')
const journalKey = computed(() => `${group.value}|${subject.value}`)
//«Журнал ещё не пришёл»: нагрузка не загружена или на экране не та пара. Пока так —
//скелет таблицы, а не плашки «Нет нагрузки» / «Нет студентов»: до 28.10.2026 они мелькали
//у каждого преподавателя перед таблицей, пока шёл первый ответ (замер на стенде).
const workloadReady = ref(false)
const journalPending = computed(() => !workloadReady.value
  || (!!group.value && !!subject.value && shownKey.value !== journalKey.value))
const showJournalSkeleton = useDelayedFlag(journalPending)
let loadSeq = 0
async function load() {
  if (!group.value || !subject.value) { data.value = null; shownKey.value = ''; return }
  const key = journalKey.value
  const seq = ++loadSeq
  loading.value = true
  try {
    const fresh = (await teacherApi.journal(group.value, subject.value)).data
    if (seq !== loadSeq) return
    data.value = fresh
    shownKey.value = key
  } catch {
    // ⚠️ НЕ обнуляем то, что уже показано. Прежде здесь стояло `data.value = null`, и
    // один неудачный запрос стирал журнал целиком — а без сети он неудачен постоянно.
    // Пустой экран вместо последних известных данных это ровно то, чего офлайн-режим
    // должен не допускать. Но журнал ДРУГОЙ группы под заголовком новой — это не
    // «последние известные данные», а чужие: тогда честно пусто.
    if (seq !== loadSeq) return
    if (shownKey.value !== key) { data.value = null; shownKey.value = key }
  } finally { if (seq === loadSeq) loading.value = false }
}

/**
 * Занятия журнала: пришедшие с сервера ПЛЮС созданные без сети и ещё не уехавшие.
 *
 * 🔥 Это ВЫЧИСЛЯЕМОЕ значение, а не дописывание в `data.value`, и разница
 * принципиальная. Первая версия дописывала локальные занятия внутрь загруженного
 * ответа прямо в `load()` — то есть результат зависел от порядка выполнения, и любое
 * следующее присваивание `data.value` его затирало. На телефоне это выглядело так:
 * создаёшь занятие без сети — и СТАРЫЕ занятия пропадают, остаётся одно новое (живой
 * отзыв). Вычисляемый союз потерять нельзя в принципе: он пересобирается из двух
 * источников на каждое обращение.
 *
 * Без локальных занятий в списке созданная офлайн домашка не появлялась бы в таблице
 * вовсе (сервер о ней пока не знает), и преподаватель решил бы, что кнопка не сработала.
 * Ставить по такой колонке оценки можно сразу: очередь перепривяжет их к настоящему id,
 * как только занятие уедет.
 */
const allLessons = computed(() => {
  const fromServer = data.value?.lessons || []
  const known = new Set(fromServer.map((l) => l.id))
  const local = pendingLessons(group.value, subject.value)
    .filter((l) => !known.has(l.id))
    .map((l) => ({ number: 0, topic: '', date: '', hour: '', extra: {}, ...l, pending: true }))
  return local.length ? [...fromServer, ...local] : fromServer
})
watch([group, subject], load)

// ━━ «СОХРАНЕНО» НА ВИДУ (13.10.2026) ━━
// Оценка сохраняется сама, без кнопки, и раньше об этом не говорило НИЧЕГО: менялся
// только средний балл в конце строки. Человек, привыкший к кнопке «Сохранить», не знал,
// записалось ли, и ставил оценку второй раз. Теперь клетка на пару секунд обводится, а
// рядом со счётчиком стоит время последней записи.
// ⚠️ Знак ставится ПОСЛЕ ответа сервера: до него это было бы обещание, а не факт. Оценка
// без сети идёт другим путём — жёлтая пунктирная рамка «ещё не отправлено».
const lastSavedAt = ref('')
const flashKey = ref('')
let flashTimer = null
function cellKey(s, key) { return `${s.student_id || `${s.surname}|${s.name}`}::${key}` }
function markSaved(s, key) {
  lastSavedAt.value = collegeHhmm()
  flashKey.value = cellKey(s, key)
  clearTimeout(flashTimer)
  flashTimer = setTimeout(() => { flashKey.value = '' }, 1800)
}
onBeforeUnmount(() => clearTimeout(flashTimer))
watch([group, subject], ([g, s]) => {
  rememberChoice(auth.user?.login, { group: g, subject: s })
  lastSavedAt.value = ''          //«сохранено в 12:03» относилось к прежнему журналу
})

// ── Раздельное обучение (§ролей, 3.6.1) ──────────────────────────────────────────
// owned_subgroups: [1] или [2] — препод ведёт только свою (кнопок нет, всё неявно под
// неё); [1,2] — ведёт ОБЕ (маленький класс либо единственный назначенный) — тогда
// показываем 1ПГ/2ПГ/Совместно, и переключение фильтрует И ростер, И колонки занятий —
// иначе таблица выбранной подгруппы всё равно показывала бы чужих студентов сплошными
// прочерками (живой отзыв: «должны показываться студенты ЭТИХ подгрупп»).
const splitOwned = computed(() => data.value?.split?.owned_subgroups || [])
const hasSubgroupButtons = computed(() => splitOwned.value.length === 2)
// Подгруппа нового занятия/текущего вида: если кнопок нет, но предмет разделён —
// единственная своя; если кнопок нет и предмет не разделён — 0 (обычное занятие,
// сервер её всё равно проигнорирует, но не подставлять произвольное число чище).
const activeSubgroup = ref(0)
// 🔥 ВЫБОР ЧЕЛОВЕКА ПЕРЕЖИВАЕТ ПЕРЕЗАГРУЗКУ ЖУРНАЛА. `splitOwned` — computed поверх
// `data`, и он отдаёт НОВЫЙ массив при каждой загрузке, даже когда состав подгрупп не
// менялся. Vue сравнивает ссылки, поэтому watch срабатывал после КАЖДОГО обновления
// журнала — а простановка оценки как раз перезагружает его. Со стороны: выбрал 1ПГ,
// поставил оценку, и тебя выбросило в «Совместно», и так каждый раз.
// Сбрасываем только тогда, когда прежний выбор стал НЕВОЗМОЖЕН.
watch(splitOwned, (owned) => {
  if (!owned.length) { activeSubgroup.value = 0; return }         //предмет не разделён
  if (owned.length === 1) { activeSubgroup.value = owned[0]; return } //своя единственная
  if (activeSubgroup.value && !owned.includes(activeSubgroup.value)) activeSubgroup.value = 0
}, { immediate: true })
// Сколько студентов группы куратор ещё не расписал по подгруппам этого предмета.
// Молчать об этом нельзя: такой студент не попадает ни в одну подгруппу, и без явного
// предупреждения преподаватель не узнает, что человека в журнале не хватает.
const unassignedCount = computed(() => data.value?.split?.unassigned || 0)

function subgroupLabel(n) {
  return n === 1 ? locale.t('teacherJournal.subgroup1', '1ПГ')
       : n === 2 ? locale.t('teacherJournal.subgroup2', '2ПГ') : ''
}
async function pickSubgroup(n) {
  if (n === 0) {
    const ok = await confirm({
      title: locale.t('teacherJournal.combinedConfirmTitle', 'Совместное занятие'),
      message: locale.t('teacherJournal.combinedConfirmMessage',
        'Занятие будет создано СРАЗУ для обеих подгрупп (общая лекция/задание). Продолжить?'),
      okText: locale.t('teacherJournal.combinedConfirmOk', 'Да, совместное'),
    })
    if (!ok) return
  }
  activeSubgroup.value = n
}
// Ячейка НЕ применима к студенту, если занятие — чужой подгруппы (студент её не посещал).
// Актуально только для «Совместно» (activeSubgroup=0, видно всех сразу) — при выбранной
// конкретной подгруппе и ростер, и колонки уже сужены, чужих строк/столбцов там нет.
function cellApplies(s, col) {
  return !col.l.subgroup || !s.subgroup || col.l.subgroup === s.subgroup
}
// Ростер: при выбранной конкретной подгруппе — только её студенты; «Совместно» (0)
// или предмет не разделён — все, как раньше.
const visibleStudents = computed(() => {
  const all = data.value?.students || []
  if (!hasSubgroupButtons.value || activeSubgroup.value === 0) return all
  return all.filter((s) => s.subgroup === activeSubgroup.value)
})
// Занятия: та же логика, что у ростера — конкретная подгруппа сужает список до своих
// занятий + «Совместно» (subgroup=0 видно всем); «Совместно» выбрано или предмет не
// разделён — вообще всё, без сужения.
const visibleLessons = computed(() => {
  const all = allLessons.value        //с сервера + созданные без сети, см. allLessons
  const onlySubgroup = hasSubgroupButtons.value && activeSubgroup.value !== 0 ? activeSubgroup.value : 0
  if (!onlySubgroup) return all
  return all.filter((l) => !l.subgroup || l.subgroup === onlySubgroup)
})

// ── Колонки: занятие + его пересдачи (как col_defs в десктопе) ──────────────────
function retakeKey(l, ri) { return attemptKey(l.id, ri) }   //единый формат ключа (контракт)
function retakeDate(l, ri) { return ri === 1 ? l.retake_date : (l.extra || {})[`retake_date_${ri}`] || '' }
const colDefs = computed(() => {
  const out = []
  for (const l of visibleLessons.value) {
    out.push({ l, ri: 0, key: l.id })
    if (l.type === 'Экзамен') {
      for (let ri = 1; ri <= 5; ri++) {
        if (retakeDate(l, ri)) out.push({ l, ri, key: retakeKey(l, ri) })
      }
    }
  }
  return out
})

// ── Значения ячеек (селекты, как комбобоксы десктопа) ───────────────────────────
// Практика/ДЗ — варианты берутся из ШКАЛЫ преподавателя (data.scale_values, §ролей
// 3.3.1): «5» даёт как раньше 2-5, другая шкала — свои значения (100-балльная/буквенная/
// зачёт-незачёт). Экзамен намеренно вне кастомных шкал (см. grading.py) — там литеральная
// 2-5, как и было. «Н» у практики — не часть шкалы, отдельный маркер непредоставления.
const PRACTICE_TYPES = ['Практика', 'ДЗ']
const OPTIONS = {
  'Лекция': ['', '✓', 'Н', 'Б', 'О'],
  'default': ['', '2', '3', '4', '5', 'Н'],
}
// ⚠️ «Б»/«О» есть у ПРАКТИКИ, но не у ДЗ, и это не мелочь (01.09.2026).
// Практика — аудиторное занятие: студент может на ней болеть и опаздывать ровно так же,
// как на лекции. До этой правки поставить ему «Б» рукой было НЕЛЬЗЯ — вариантов в списке
// не было, — при том что сервер обе метки принимает (`grading.is_allowed_value`), а
// голосовая команда («Иванов болел», `voice_command._ABSENCE_B`) ставит их на любом типе
// занятия. То есть одно и то же действие было доступно голосом и недоступно рукой, а
// поставленные голосом отметки до 31.08.2026 ещё и молча терялись в подсчёте пропусков.
// ДЗ намеренно оставлено без них: домашняя работа делается ВНЕ аудитории, «Н» там значит
// «не сдал», а не «не был» — по той же причине ДЗ не идёт в посещаемость (`webdata.absences`).
const ATTENDANCE_MARKS = ['Н', 'Б', 'О']
function cellOptions(l) {
  if (l.type === 'Лекция') return OPTIONS['Лекция']
  if (l.type === 'Практика') return ['', ...scaleValues(data.value?.scale), ...ATTENDANCE_MARKS]
  if (PRACTICE_TYPES.includes(l.type)) return ['', ...scaleValues(data.value?.scale), 'Н']
  return OPTIONS.default
}
function rawValue(v) { return (v || '').split(' ')[0] }   // «5 (Зачтено)» → «5» в селекте

// ── Ввод оценки С КЛАВИАТУРЫ (просьба тестеров, 20.09.2026) ──────────────────────────
//
// Выпадающий список остаётся как был — клавиатура его не заменяет, а дополняет: мышью
// ставят одну оценку, клавиатурой — тридцать подряд, и ради второго случая всё и делалось.
//
// ⚠️ ЧТО ИМЕННО ЗНАЧИТ КЛАВИША, решает `utils/gradeKeys.js`, а не этот файл: правило
// зависит от ШКАЛЫ (в сотенной «8» это начало «85», а в пятибалльной — ничто) и от
// РАСКЛАДКИ, и проверить его внутри компонента нечем.
//
// ⚠️ Собственная клавиатурная навигация `<select>` нам мешает: она ищет ПОДПИСЬ пункта,
// то есть латинская «j» у неё не значит ничего, а цифра выбирает первый попавшийся
// пункт, начинающийся с неё. Поэтому у распознанных нажатий отменяем стандартное
// поведение. Tab сохраняет обычный порядок фокуса, в том числе выход из таблицы.
const keyBuffer = ref('')          //набранное в многозначной шкале («8» → ждём «5»)
// Ссылка на строку нужна как запасной идентификатор у старых записей без student_id.
// Совпадение по student_id переживает фоновое обновление журнала во время набора.
//🔥 ВЛАДЕЛЕЦ НАБОРА — СТУДЕНТ, А НЕ СТРОКА С ЕГО ФАМИЛИЕЙ (починено
//21.09.2026). Здесь стоял ключ `${s.student_id || s.surname}|${col.key}`, и у ДВУХ
//ПОЛНЫХ ТЁЗОК без `student_id` (записи до миграции, ревью J08) он совпадал: переход
//между их строками в одном занятии набор не сбрасывал, и цифра, начатая у первого,
//доклеивалась к цифре второго — «85» уезжало НЕ ТОМУ человеку. Ссылка на объект
//различает их всегда, а занятие сверяем по паре (key, ri): пересоздание колонок при
//перерисовке не должно считаться сменой ячейки.
let keyBufferOwner = null          //{ s, col, key, ri } — кто начал набор
let keyBufferTimer = null          //пауза, после которой набранное применяется само

function sameCell(owner, s, col) {
  if (!owner || owner.key !== col.key || owner.ri !== col.ri) return false
  return owner.s === s || (!!s.student_id && owner.s.student_id === s.student_id)
}

function clearKeyBuffer() {
  if (keyBufferTimer) { clearTimeout(keyBufferTimer); keyBufferTimer = null }
  keyBuffer.value = ''
  keyBufferOwner = null
}

function flushKeyBuffer() {
  const pending = keyBuffer.value
  const owner = keyBufferOwner
  clearKeyBuffer()
  if (!pending || !owner) return
  //Применяем накопленное, только если оно допустимо ЗДЕСЬ: за время паузы человек мог
  //уйти в ячейку другого занятия, где своя шкала.
  if (cellOptions(owner.col.l).map(String).includes(pending)) return onCell(owner.s, owner.col, pending)
}

// ⚠️ ТОЛЬКО КОМПЬЮТЕР (уточнение тестеров, 20.09.2026). На телефоне ввода с клавиатуры
// нет: экранная клавиатура поверх журнала занимает половину экрана, а `<select>` там
// открывается системным барабаном — перехват нажатий отнял бы у человека привычный
// способ и не дал бы взамен ничего. Признак берём общий (`utils/device.js`), тот же,
// что у вибрации и QR: второй ответ на вопрос «телефон или компьютер» разошёлся бы с
// первым молча.
const keyboardInput = isHandheld() ? false : true

// ── Выбор оценки пальцем (23.10.2026) ─────────────────────────────────────────────
// На телефоне ячейка — кнопка, открывающая свой лист (GradePicker.vue), а не `<select>`:
// Android рисует его белым системным списком без подсказок, чужим приложению (Ярослав).
// Признак тот же, что у клавиатурного ввода выше: где ввода с клавиатуры нет, там лист.
const touchPicker = !keyboardInput
const picker = ref(null)          //{ s, col } — чья ячейка открыта
function openPicker(s, col) { picker.value = { s, col } }
function pickerSubtitle(col) {
  if (col.ri > 0) return `${locale.t('teacherJournal.retakeNumber', { n: col.ri })} · ${retakeDate(col.l, col.ri)}`
  return `${col.l.type} №${col.l.number}${col.l.date ? ' · ' + col.l.date : ''}`
}
function onPick(value) {
  const { s, col } = picker.value || {}
  picker.value = null
  if (s && col) onCell(s, col, value)
}

function cellLabel(s, col) {
  return `${s.surname} ${s.name} · ${pickerSubtitle(col)} · ${rawValue(s.grades[col.key]) || '—'}`
}

function onSelectGrade(s, col, value) {
  clearKeyBuffer()
  onCell(s, col, value)
}

// Стрелки ходят по клеткам, как в таблице, а не листают значения списка: у `<select>`
// стрелка вверх-вниз сразу меняла и сохраняла оценку соседнего значения (живой прогон
// 27.10.2026) — одно неловкое нажатие правило журнал. Оценку ставит цифра или Alt+↓.
const ARROWS = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }
function moveCell(target, [dr, dc]) {
  const cell = target.closest('td')
  const row = cell?.parentElement
  if (!row) return
  if (dc) {
    const cells = [...row.querySelectorAll('select')].filter((x) => !x.disabled)
    cells[cells.indexOf(target) + dc]?.focus()
    return
  }
  const idx = Array.prototype.indexOf.call(row.children, cell)
  for (let r = dr > 0 ? row.nextElementSibling : row.previousElementSibling; r;
    r = dr > 0 ? r.nextElementSibling : r.previousElementSibling) {
    const next = r.children[idx]?.querySelector('select')
    if (next && !next.disabled) { next.focus(); return }
  }
}

async function onCellKey(s, col, e) {
  if (!keyboardInput || e.isComposing) return
  const command = journalCommand(e)
  if (!command && (e.ctrlKey || e.altKey || e.metaKey)) return
  if (keyBufferOwner && !sameCell(keyBufferOwner, s, col)) flushKeyBuffer()
  if (command) {
    flushKeyBuffer()
    if (command === 'tab') return
    e.preventDefault()
    if (command === 'next-row' || command === 'previous-row') {
      moveCell(e.target, [command === 'next-row' ? 1 : -1, 0])
    } else if (command === 'print' && !e.repeat) {
      const { target } = e
      const printGroup = group.value
      const printSubject = subject.value
      // Цифра могла записаться сразу, без буфера. Предпросмотр читает серверные данные.
      await Promise.allSettled(gradeWrites)
      if (target.isConnected && group.value === printGroup && subject.value === printSubject) {
        openFmt('journal')
      }
    }
    return
  }
  if (ARROWS[e.key]) {
    e.preventDefault()
    if (keyBufferOwner) flushKeyBuffer()
    moveCell(e.target, ARROWS[e.key])
    return
  }
  //🔥 ПЕРЕХОД В ДРУГУЮ ЯЧЕЙКУ ПРИМЕНЯЕТ НАБРАННОЕ, А НЕ ВЫБРАСЫВАЕТ ЕГО (починено
  //21.09.2026). Раньше буфер здесь просто обнулялся, а таймер оставался жить — то есть
  //набранная «8» пропадала МОЛЧА, стоило нажать клавишу в соседней строке. Для
  //преподавателя, который идёт по списку группы сверху вниз, это рабочий темп: оценка
  //просто не появлялась, и понять почему было нечем.
  const decision = resolveKey(e.key, {
    allowed: cellOptions(col.l).map(String),
    buffer: keyBuffer.value,
  })
  if (decision.kind === 'ignore') return
  e.preventDefault()
  if (keyBufferTimer) { clearTimeout(keyBufferTimer); keyBufferTimer = null }

  if (decision.kind === 'buffer') {
    keyBuffer.value = decision.buffer
    keyBufferOwner = decision.buffer ? { s, col, key: col.key, ri: col.ri } : null
    if (decision.buffer) keyBufferTimer = setTimeout(flushKeyBuffer, BUFFER_TIMEOUT_MS)
    return
  }
  keyBuffer.value = ''
  keyBufferOwner = null
  //«clear» — это пустая строка, то есть СНЯТИЕ оценки: тот же путь, что выбор «·» в
  //списке, включая офлайн-очередь и откат при отказе сервера.
  onCell(s, col, decision.kind === 'clear' ? '' : decision.value)
}

watch([group, subject], clearKeyBuffer, { flush: 'sync' })
onBeforeUnmount(clearKeyBuffer)
function needsRetake(s, col) { return needsRetakeShared(s.grades, col.l.id, col.ri) }

// Короткое ФИО для мобилки: «Иванчиков Егор Андреевич» → «Иванчиков Е.А.». Полная
// колонка ФИО с whitespace-nowrap на телефоне съедала почти всю ширину, и занятия не
// влезали. На десктопе (sm:) по-прежнему показываем полное ФИО.
function shortName(s) {
  const initials = (s.name || '').trim().split(/\s+/).filter(Boolean)
    .map((w) => w[0].toUpperCase() + '.').join('')
  return `${s.surname || ''} ${initials}`.trim()
}

function gradeClass(v, l) {
  const raw = rawValue(v)
  if (raw === '✓') return 'text-accent font-bold'
  if (raw === 'Б' || raw === 'О') return 'text-text3 font-semibold'
  if (raw === 'Н') return 'text-red font-bold'
  if (!raw) return 'text-text2'
  // Практика/ДЗ на кастомной шкале — цвет по КОНВЕРТИРОВАННОМУ 5-балльному значению
  // (100-балльная «85» тоже должна подсвечиваться как «хорошо»). Экзамен — как раньше,
  // литеральная 2-5 (шкалы туда намеренно не распространяются, см. grading.py).
  if (l && PRACTICE_TYPES.includes(l.type)) {
    const n = toFivePoint(raw, data.value?.scale)
    if (n === null) return 'text-text2'
    if (n >= 5) return 'text-accent font-bold'
    if (n >= 4) return 'text-blue font-bold'
    if (n >= 3) return 'text-orange font-bold'
    return 'text-red font-bold'
  }
  if (raw === '5') return 'text-accent font-bold'
  if (raw === '4') return 'text-blue font-bold'
  if (raw === '3') return 'text-orange font-bold'
  if (raw === '2') return 'text-red font-bold'
  return 'text-text2'
}
//Цвет среднего — одна лесенка на интерфейс (utils/markTone.js, границы grading.MARK_EDGES).
const avgClass = markTextClass
// Средний группы — `groupAverage` из grading.js, зеркало `grading.group_average` (контракт
// docs/contracts/grade-cases.json). До 20.10.2026 он считался здесь своей формулой через
// `toFixed(2)`: 3.625 давало 3.63, а отчёт куратора и выгрузки — 3.62 (инвариант §4.8).
// Список студентов — ВИДИМЫЕ (фильтр подгруппы и поиска), поэтому считаем на клиенте.
const groupAverage = computed(() => {
  const avg = groupAverageOf(visibleStudents.value.map((s) => Number(averageOf(s)) || 0))
  return avg ? avg.toFixed(2) : '—'
})

// ── Голосовые команды преподавателя («Иванову пять», «всей группе четыре») ─────────
// Разбор делает СЕРВЕР (общий модуль `voice_command.py`, тот же, что на десктопе), запись —
// обычный `setGrade` ниже. Отдельного «голосового» пути записи НЕТ намеренно: он означал
// бы вторую проверку прав и второй формат ключа оценки.
//
// ⚠️ Между «расслышал» и «записал» ВСЕГДА стоит подтверждение человеком. Распознавание
// ошибается тихо, и неверная оценка в журнале может остаться незамеченной надолго.
const voiceResult = ref(null)      // разобранная команда (открывает диалог)
const voiceWriting = ref(false)

async function onVoiceText(text) {
  if (!group.value || !subject.value) {
    toast.error(locale.t('teacherJournal.selectGroupSubjectFirst', 'Сначала выберите группу и предмет'))
    return
  }
  try {
    const { data } = await teacherApi.voiceCommand(text, group.value, subject.value)
    // Вопрос — не команда журнала: отправляем человека к «Вектору», а не пишем оценки.
    if (data.kind === 'question') {
      toast.info(locale.t('teacherJournal.voiceQuestionHint', 'Это вопрос — задайте его «Вектору» на вкладке помощника'))
      return
    }
    // Создание занятия голосом на сайте пока не поддержано: занятие заводится своей
    // формой (там тема, дата, номер и тип), и дублировать её в диалоге подтверждения
    // значило бы делать вторую форму создания. Показываем, что расслышали, честно.
    if (data.kind === 'lesson') {
      toast.info(locale.t('teacherJournal.voiceLessonHint', 'Создание занятия голосом пока только в программе — заведите его кнопкой «+»'))
      return
    }
    voiceResult.value = data
  } catch (e) {
    toast.error(e?.response?.data?.detail || locale.t('teacherJournal.voiceParseFailed', 'Не удалось разобрать команду'))
  }
}

async function writeVoiceItems(items) {
  const lessonId = voiceResult.value?.lesson_id
  if (!lessonId) return
  voiceWriting.value = true
  let ok = 0
  const failed = []
  try {
    // По одной записи, тем же эндпоинтом, что и ручная простановка. Последовательно, а не
    // пачкой: при сбое на середине важно знать, что именно записалось.
    for (const it of items) {
      try {
        await teacherApi.setGrade(it.surname, it.name, lessonId, it.grade)
        ok += 1
      } catch { failed.push(it.who) }
    }
    await load()
    if (failed.length) toast.error(locale.t('teacherJournal.voiceWritePartial', { ok, failed: failed.join(', ') }))
    else toast.success(locale.t('teacherJournal.voiceWriteSuccess', { ok }))
  } finally {
    voiceWriting.value = false
    voiceResult.value = null
  }
}

/** Стоит ли в этой клетке значение, которое ещё НЕ доехало до сервера. */
function isPending(s, col) {
  return pendingGrade(col.key, s.surname, s.name, s.student_id || '') !== undefined
}

/**
 * Средний балл студента с учётом оценок, которые ещё ждут отправки.
 *
 * Живой отзыв: «оценки ставит препод и нифига не видит, что как». Средний считает
 * сервер, и без сети он остаётся тем же, каким был до ввода, — преподаватель выставляет
 * восемь оценок, а колонка не шевелится. Пересчитываем на месте.
 *
 * ⚠️ Считаем ТЕМ ЖЕ `practiceAverage`, что и сервер: это построчный порт `grading.py`,
 * закреплённый общим контрактом (docs/contracts/grade-cases.json). Своей формулы здесь
 * нет и быть не может — у продукта нетривиальные пересдачи, шкалы преподавателей и
 * подгруппы, и вторая реализация разошлась бы с первой на первом же нестандартном
 * журнале. Пока сеть есть, показываем ровно то, что прислал сервер: он видит и то,
 * чего нет на экране (архив, другие подгруппы).
 */
function averageOf(s) {
  const overrides = {}
  for (const l of allLessons.value) {
    const p = pendingGrade(l.id, s.surname, s.name, s.student_id || '')
    if (p !== undefined) overrides[l.id] = p
  }
  if (!Object.keys(overrides).length) return s.average
  const items = allLessons.value.map((l) => [l.id, l.type])
  const records = { ...s.grades, ...overrides }
  return practiceAverage(items, records, data.value?.methodology_cfg || null,
                         data.value?.scale || '5')
}

// ── Запись оценки (селект → сервер → перезагрузка: средний считает сервер) ──────
async function setGrade(s, key, value) {
  const prev = s.grades[key] || ''
  if (value === rawValue(prev) && value !== '') return
  s.grades[key] = value
  saving.value = true
  try {
    //`s.student_id` приходит из журнала (J08): у полных тёзок в группе ФИО не
    //различает адресата, и сервер выбирал первого найденного.
    await teacherApi.setGrade(s.surname, s.name, key, value, s.student_id || '')
    //Оценка ЗАПИСАНА. Второй случай из haptics.js — «действие значимо»: преподаватель в
    //этот момент смотрит на студента и на журнал, а не на всплывающие подтверждения, и
    //«получилось» должен узнать рукой. Отдача ПОСЛЕ ответа сервера, а не по нажатию:
    //иначе она подтверждала бы намерение, а не результат.
    haptics.success()
    markSaved(s, key)
    await load()
  } catch (e) {
    // ⚠️ Различаем «сервер отказал» и «сервер не ответил» — это противоположные случаи.
    // Отказ (есть response) означает, что запись неверна: предмет не ваш, занятие
    // удалено — оценку надо вернуть как была, иначе экран покажет то, чего в базе нет.
    // Отсутствие ответа означает лишь, что нет сети. Откатывать здесь нельзя: работа
    // преподавателя пропала бы ровно в тот момент, когда он физически не может её
    // повторить. Такую оценку кладём в очередь — она уедет сама (см. api/outbox.js).
    if (isStaleSession(e)) return   //Отказ прежней сессии (вышли и вошли другим) — продолжение чужой сессии молчит.
    if (!e?.response) {
      //Номер клетки, который человек ВИДЕЛ (W-13б): сервер по нему отличит правку на
      //свежей версии от затирания чужой — и отдаст конфликт на выбор человеку.
      enqueueGrade({ surname: s.surname, name: s.name, lesson_id: key, grade: value,
        student_id: s.student_id || '', base_seq: s.seqs ? s.seqs[key] : undefined })
      //Оценка не потеряна, но и не уехала — это НЕ успех и не отказ. Отдельного узора
      //заводить не стали: важнее, что ощущение отличается от «записано», а подробность
      //человек прочитает в подсказке.
      haptics.tap()
      //🔒 «Сохранено» говорим, только если оно ПРАВДА сохранено (находка ревью O01).
      //localStorage отказывает молча — переполнена квота, приватный режим, запрет
      //сайту, — и прежний текст подтверждал сохранение, которого не было: правка жила
      //до первой же перезагрузки очереди. Обещание, которое нельзя выполнить, здесь
      //хуже отказа: человек уходит с урока спокойным.
      if (storageFailed.value) {
        toast.error(locale.t('teacherJournal.queuedNotStored',
          'Нет сети, и сохранить на устройстве не удалось — не закрывайте вкладку'))
        return
      }
      toast.info(locale.t('teacherJournal.queuedOffline',
        'Нет сети — оценка сохранена и уйдёт, когда появится связь'))
      return
    }
    s.grades[key] = prev
    //Отказ сервера: оценка ОТКАТИЛАСЬ, и это надо почувствовать иначе, чем успех, —
    //две коротких с паузой против одной (см. haptics.js).
    haptics.error()
    toast.error(locale.t('teacherJournal.saveFailedPrefix', 'Не удалось сохранить: ') + (e?.response?.data?.detail || e.message))
  } finally { saving.value = false }
}

// Дата занятия — по календарю КОЛЛЕДЖА (Улан-Удэ), а не устройства: преподаватель с
// ноутбуком в другом поясе около полуночи заводил бы занятие вчерашним числом, и оно
// разъезжалось бы с голосовой командой и расписанием, которые считает сервер.
function plusDays(days) {
  return collegeDdmmyyyy(addDays(new Date(), days))
}

// Экзамен — та же логика, что _set_exam_val на ПК.
async function setExamGrade(s, col, value) {
  if (value === '') { await setGrade(s, col.key, ''); return }
  let full = value
  let scheduleRetake = false
  if (value === '4' || value === '5') full = `${value} (Зачтено)`
  else if (value === '3') {
    const ok = await confirm({
      title: locale.t('teacherJournal.grade3Title', { surname: s.surname }),
      message: locale.t('teacherJournal.grade3Message', 'Засчитать или отправить на пересдачу?'),
      okText: locale.t('teacherJournal.credit', 'Зачесть'), cancelText: locale.t('teacherJournal.sendToRetake', 'На пересдачу'),
    })
    if (ok) full = '3 (Зачтено)'
    else { full = '3 (Не зачтено)'; scheduleRetake = true }
  } else if (value === '2' || value === 'Н') { full = `${value} (Не зачтено)`; scheduleRetake = true }
  await setGrade(s, col.key, full)
  if (scheduleRetake) {
    const nextRi = col.ri + 1
    if (nextRi <= 5 && !retakeDate(col.l, nextRi)) {
      const rd = await prompt({ title: locale.t('teacherJournal.retakeDateTitle', 'Дата пересдачи'), placeholder: locale.t('teacherJournal.datePlaceholder', 'дд.мм.гггг'), defaultValue: plusDays(7) })
      if (rd) {
        const payload = nextRi === 1 ? { retake_date: rd } : { [`retake_date_${nextRi}`]: rd }
        try { await teacherApi.updateLesson(col.l.id, payload); await load() }
        catch { toast.error(locale.t('teacherJournal.retakeAssignFailed', 'Не удалось назначить пересдачу')) }
      }
    }
  }
}
const gradeWrites = new Set()
function onCell(s, col, value) {
  const result = col.l.type === 'Экзамен' || col.ri > 0
    ? setExamGrade(s, col, value)
    : setGrade(s, col.key, value)
  const write = result.finally(() => gradeWrites.delete(write))
  gradeWrites.add(write)
  return write
}

// ── ПКМ-меню на заголовке занятия (изменить / пересдача / удалить) ──────────────
// 🔥 ТОТ ЖЕ ДЕФЕКТ, ЧТО В МЕССЕНДЖЕРЕ (найден при разборе жалобы 05.09.2026: «меню
// уезжает за край окна»). Здесь клампилась только ГОРИЗОНТАЛЬ, причём числом 200, а
// вертикаль бралась как есть — у занятия в нижней части журнала меню уходило под
// нижнюю кромку вместе с пунктом «Удалить занятие». Теперь положение считает общий
// `utils/menuPlacement.js` по ИЗМЕРЕННОМУ размеру: своя копия правила разошлась бы с
// мессенджерской на первой же правке.
const ctx = ref({ show: false, x: 0, y: 0, lesson: null })
const ctxBox = ref(null)
const ctxPos = ref(null)          // null — ещё не измерили
function placeCtx() {
  const el = ctxBox.value
  if (!el) return
  const r = el.getBoundingClientRect()
  ctxPos.value = placeMenu({
    x: ctx.value.x, y: ctx.value.y, w: r.width, h: r.height,
    vw: window.innerWidth, vh: window.innerHeight,
  })
}
function openCtx(e, l) {
  ctxPos.value = null              //первый кадр невидим: пока размер неизвестен, меню прыгнуло бы
  ctx.value = { show: true, x: e.clientX, y: e.clientY, lesson: l }
  nextTick(placeCtx)
}
function closeCtx() { if (ctx.value.show) ctx.value.show = false }
function ctxEdit() { openEditLesson(ctx.value.lesson); closeCtx() }
function ctxDelete() { const l = ctx.value.lesson; closeCtx(); delLesson(l) }
async function ctxRetake() {
  const l = ctx.value.lesson; closeCtx()
  const rd = await prompt({ title: locale.t('teacherJournal.retakeDateTitle', 'Дата пересдачи'), placeholder: locale.t('teacherJournal.datePlaceholder', 'дд.мм.гггг'), defaultValue: plusDays(7) })
  if (rd) { try { await teacherApi.updateLesson(l.id, { retake_date: rd }); await load() } catch { toast.error(locale.t('teacherJournal.retakeAssignFailed', 'Не удалось назначить пересдачу')) } }
}

// ── Занятия: создание и правка (дата — сегодня по умолчанию) ────────────────────
const LESSON_TYPES = ['Практика', 'Лекция', 'ДЗ', 'Экзамен', 'Семинар', 'Лабораторная', 'Зачёт']
// У ДЗ «тема» — это текст самого задания, он же уходит студенту в уведомление.
const topicLabel = computed(() => (lessonForm.value.type === 'ДЗ' ? locale.t('teacherJournal.topicHomework', 'Домашнее задание') : locale.t('teacherJournal.topicFull', 'Тема (полностью)')))
const topicPlaceholder = computed(() => (lessonForm.value.type === 'ДЗ' ? locale.t('teacherJournal.topicPlaceholderHomework', 'создать базу данных') : locale.t('teacherJournal.topicPlaceholderDefault', 'Тема занятия')))

// Следующий номер — МАКСИМУМ+1 внутри типа, как считают сервер и десктоп.
// Не количество строк: лекция лежит в базе двумя строками (по академическому часу),
// и счётчик выдавал бы каждой следующей лекции номер вдвое больше настоящего.
// При раздельном обучении — ОТДЕЛЬНО в пределах ТЕКУЩЕЙ подгруппы (activeSubgroup),
// иначе у двух преподавателей одной группы независимые «Практика №1» сливались бы в
// одну серию и сбивали счёт друг другу (тот же принцип, что и на сервере).
function nextNumber(t) {
  const nums = allLessons.value
    .filter((l) => l.type === t && (l.subgroup || 0) === activeSubgroup.value)
    .map((l) => l.number || 0)
  return nums.length ? Math.max(...nums) + 1 : 1
}
const showLesson = ref(false)
const editingLesson = ref(null)   // null — создание, иначе id занятия
const lessonForm = ref({ type: 'Практика', number: 1, topic: '', date: '', hour: 0, retake_date: '' })
const savingLesson = ref(false)
const lessonError = ref('')

//Что было в форме при открытии — по этому решаем, есть ли что терять при закрытии и
//менял ли человек дату и номер (переспрашиваем только про изменённое).
let lessonAtOpen = { topic: '', date: '', retake: '', number: 0, subgroup: 0 }
function openLesson() {
  editingLesson.value = null
  lessonForm.value = { type: 'Практика', number: nextNumber('Практика'), topic: '', date: plusDays(0), hour: 0, retake_date: '' }
  lessonAtOpen = { topic: '', date: '', retake: '', number: 0, subgroup: activeSubgroup.value }
  lessonError.value = ''
  showLesson.value = true
}
function openEditLesson(l) {
  editingLesson.value = l.id
  lessonForm.value = { type: l.type, number: l.number, topic: l.topic || '', date: l.date || '', hour: l.hour || 0, retake_date: l.retake_date || '' }
  lessonAtOpen = { topic: l.topic || '', date: l.date || '', retake: l.retake_date || '', number: Number(l.number || 0), subgroup: Number(l.subgroup || 0) }
  lessonError.value = ''
  showLesson.value = true
}
/**
 * Закрыть окно занятия без сохранения.
 *
 * Щелчок мимо окна и Esc стирали набранную тему без вопроса — а у домашней работы «тема»
 * это сам текст задания, иногда на несколько строк. Спрашиваем только когда есть что
 * терять: пустую или нетронутую форму закрываем сразу.
 */
async function closeLesson() {
  if (savingLesson.value) return
  if ((lessonForm.value.topic || '').trim() !== (lessonAtOpen.topic || '').trim()) {
    const ok = await confirm({
      title: locale.t('teacherJournal.closeUnsavedTitle', 'Закрыть без сохранения?'),
      message: locale.t('teacherJournal.closeUnsavedLesson', 'Набранный текст пропадёт.'),
      okText: locale.t('teacherJournal.closeWithoutSaving', 'Закрыть без сохранения'),
      cancelText: locale.t('teacherJournal.backToEditing', 'Вернуться'), danger: true,
    })
    if (!ok) return
  }
  showLesson.value = false
}

/**
 * Проверка формы занятия до отправки. `false` — отправлять не надо (ошибка показана
 * либо человек передумал).
 *
 * 🔥 Живой обход 13.10.2026: занятие создавалось с датой 01.01.2099, с номером, который
 * уже есть, и домашняя работа — без текста (студенты получали пустое уведомление).
 * Запрещаем только бессмыслицу (не дата, не номер, пустая домашка); дату «далеко от
 * сегодня» и повтор номера ПЕРЕСПРАШИВАЕМ — занятие задним числом бывает законным.
 * ⚠️ Переспрашиваем только про то, что человек изменил САМ: правка темы у старого
 * занятия не должна каждый раз спрашивать про его прошлогоднюю дату.
 */
async function lessonFormOk() {
  const f = lessonForm.value
  const creating = !editingLesson.value
  if (!lessonNumberOk(f.number)) {
    lessonError.value = locale.t('teacherJournal.numberInvalid', 'Номер занятия — целое число от 1 до 999.')
    return false
  }
  const issue = lessonDateIssue(f.date)
  //Формат сверяем только у даты, которую человек ввёл или изменил: правка темы у
  //давнего занятия со старой записью даты не должна упираться в чужую опечатку.
  const dateTouched = creating || (f.date || '').trim() !== lessonAtOpen.date
  const retakeTouched = (f.retake_date || '').trim() !== lessonAtOpen.retake
  if ((issue === 'format' && dateTouched)
      || (retakeTouched && f.retake_date && !parseRuDate(f.retake_date))) {
    lessonError.value = locale.t('teacherJournal.dateInvalid', { example: plusDays(0) })
    return false
  }
  if (creating && f.type === 'ДЗ' && !(f.topic || '').trim()) {
    lessonError.value = locale.t('teacherJournal.homeworkEmpty', 'Напишите, что задано: этот текст получат студенты.')
    return false
  }
  // Тема в журнале колледжа записывается у каждого занятия; без неё занятие уходило в
  // журнал и ведомость пустой строкой (живой прогон 27.10.2026). Старые занятия без темы
  // править по-прежнему можно — проверка только при создании.
  if (creating && !(f.topic || '').trim()) {
    lessonError.value = locale.t('teacherJournal.topicEmpty', 'Впишите тему занятия: она попадёт в журнал и ведомость.')
    return false
  }
  if (issue === 'far' && (f.date || '').trim() !== lessonAtOpen.date) {
    const ok = await confirm({
      title: locale.t('teacherJournal.farDateTitle', 'Проверьте дату'),
      message: locale.t('teacherJournal.farDateMessage', { date: f.date.trim(), today: plusDays(0) }),
      okText: locale.t('teacherJournal.farDateOk', 'Дата верная'),
      cancelText: locale.t('teacherJournal.fixIt', 'Исправить'),
    })
    if (!ok) return false
  }
  if (creating || Number(f.number) !== lessonAtOpen.number) {
    const twin = duplicateLesson(allLessons.value, {
      type: f.type, number: f.number, subgroup: lessonAtOpen.subgroup, exceptId: editingLesson.value || '',
    })
    //Лекция двумя строками (первый и второй час) — старая законная раскладка, не дубль.
    const secondHour = twin && f.type === 'Лекция' && Number(f.hour) > 0
      && Number(twin.hour) > 0 && Number(twin.hour) !== Number(f.hour)
    if (twin && !secondHour) {
      const ok = await confirm({
        title: locale.t('teacherJournal.duplicateTitle', 'Такой номер уже есть'),
        message: locale.t('teacherJournal.duplicateMessage', {
          type: f.type, number: f.number, date: twin.date || '—', next: nextNumber(f.type) }),
        okText: locale.t('teacherJournal.duplicateOk', 'Оставить этот номер'),
        cancelText: locale.t('teacherJournal.fixIt', 'Исправить'),
      })
      if (!ok) return false
    }
  }
  return true
}
watch(() => lessonForm.value.type, (t) => {
  if (editingLesson.value) return
  lessonForm.value.number = nextNumber(t)
})
async function saveLesson() {
  if (!group.value || !subject.value) { lessonError.value = locale.t('teacherJournal.selectGroupSubject', 'Выберите группу и предмет'); return }
  lessonError.value = ''
  if (!(await lessonFormOk())) return
  savingLesson.value = true
  //🔑 id занятия — ДО попытки онлайн (аудит F-05). Запрос мог дойти до сервера, а ответ
  //потеряться; тогда очередь ниже повторит создание С ТЕМ ЖЕ id, и сервер вернёт уже
  //созданное занятие вместо второго.
  const lessonId = editingLesson.value ? '' : newLessonId()
  try {
    if (editingLesson.value) {
      const f = lessonForm.value
      await teacherApi.updateLesson(editingLesson.value, {
        topic: f.topic, date: f.date, number: f.number, hour: f.hour, retake_date: f.retake_date,
      })
    } else {
      await teacherApi.createLesson({
        group: group.value, subject: subject.value, subgroup: activeSubgroup.value, ...lessonForm.value,
        ...(lessonId ? { id: lessonId } : {}),
      })
    }
    showLesson.value = false
    await load()
  } catch (e) {
    // Нет ответа — нет сети. Занятие (в том числе домашку) кладём в очередь: она
    // выдаст ему временный id, журнал сразу покажет колонку, и по ней уже можно
    // ставить оценки — очередь перепривяжет их к настоящему id после отправки.
    if (isStaleSession(e)) return   //Отказ прежней сессии (вышли и вошли другим) — продолжение чужой сессии молчит.
    if (!e?.response) {
      const f = lessonForm.value
      if (editingLesson.value) {
        enqueueLessonUpdate(editingLesson.value, {
          topic: f.topic, date: f.date, number: f.number, hour: f.hour, retake_date: f.retake_date,
        })
      } else {
        enqueueLessonCreate({
          group: group.value, subject: subject.value, subgroup: activeSubgroup.value, ...f,
          //Тот же J10: занятие, созданное без сети в конце семестра, иначе появится в
          //журнале СЛЕДУЮЩЕГО — там, где его никто не создавал.
          year: currentTerm.value?.year || '', semester: currentTerm.value?.semester || 0,
        }, lessonId)
      }
      showLesson.value = false
      toast.info(locale.t('teacherJournal.queuedOffline',
        'Нет сети — сохранено и уйдёт, когда появится связь'))
      await load()
      return
    }
    lessonError.value = e?.response?.data?.detail || locale.t('teacherJournal.saveLessonFailed', 'Не удалось сохранить занятие')
  } finally { savingLesson.value = false }
}
/**
 * Что написать в окне удаления занятия.
 *
 * 🔥 Было «Оценки этой пары перестанут учитываться» — без числа и без даты, при том что в
 * журнале бывают два занятия с одним названием (живой обход 13.10.2026: две «Практика
 * №6»). Человек не видел, ТО ли он удаляет и СКОЛЬКО за этим стоит. Называем дату, тему
 * и число отметок: это единственное действие в журнале, которое нельзя отменить самому.
 */
function deleteLessonText(l) {
  const marks = lessonMarkCount(l.id, data.value?.students)
  const lines = []
  if (l.date) lines.push(locale.t('teacherJournal.deleteLessonDate', { date: l.date }))
  if (l.topic) lines.push(locale.t('teacherJournal.deleteLessonTopic', { topic: l.topic }))
  lines.push(marks
    ? locale.t('teacherJournal.deleteLessonMarks', { n: marks })
    : locale.t('teacherJournal.deleteLessonNoMarks', 'Отметок в этом занятии нет.'))
  lines.push(locale.t('teacherJournal.deleteLessonFinal', 'Отменить удаление нельзя.'))
  return lines.join('\n')
}
async function delLesson(l) {
  const ok = await confirm({
    title: locale.t('teacherJournal.deleteLessonTitle', { type: l.type, number: l.number }),
    message: deleteLessonText(l),
    okText: locale.t('teacherJournal.deleteLessonOk', 'Удалить занятие'), danger: true,
  })
  if (!ok) return
  // Занятие, которое само ещё не уехало на сервер, удаляется прямо из очереди —
  // создавать его на сервере, чтобы тут же удалить, незачем (а создание ДЗ ещё и
  // рассылает письма студентам).
  if (isTempId(l.id)) { enqueueLessonDelete(l.id); await load(); return }
  try {
    await teacherApi.deleteLesson(l.id)
    //Колонка просто исчезает — без этой строки непонятно, удалилось занятие или экран
    //«моргнул».
    toast.success(locale.t('teacherJournal.lessonDeleted', { type: l.type, number: l.number }))
    await load()
  }
  catch (e) {
    if (isStaleSession(e)) return   //Отказ прежней сессии (вышли и вошли другим) — продолжение чужой сессии молчит.
    if (!e?.response) {
      enqueueLessonDelete(l.id)
      toast.info(locale.t('teacherJournal.queuedOffline',
        'Нет сети — сохранено и уйдёт, когда появится связь'))
      await load()
      return
    }
    toast.error(e?.response?.data?.detail || locale.t('teacherJournal.deleteLessonFailed', 'Не удалось удалить'))
  }
}

// ── Экспорт журнала/ведомости с выбором формата (Excel / Word) ──────────────────
const officeExport = ref(null)
function openFmt(kind) {
  officeExport.value = { kind, group: group.value, subject: subject.value, form: attForm.value }
}

// ── Аттестация: итоговые оценки за семестр + ведомость ──────────────────────────
const showAtt = ref(false)
const attRows = ref([])
const attForm = ref('экзамен')
const attSaving = ref(false)
const ATT_FORMS = ['экзамен', 'зачёт', 'диффзачёт']
const ATT_GRADES = ['', '5', '4', '3', '2', 'Зачтено', 'Не зачтено']

// ⚠️ ВТОРОГО ИСТОЧНИКА ДАННЫХ ЗДЕСЬ НЕТ. Средний балл и оценки берём из УЖЕ
// загруженного журнала (`data.value`), а не отдельной ручкой: два расчёта среднего
// разошлись бы, и преподаватель увидел бы в журнале одно число, а в аттестации другое —
// причём заметил бы это в тот момент, когда решает судьбу семестра.
const examLessons = computed(() =>
  (data.value?.lessons || []).filter((l) => l.type === 'Экзамен'))
// Предмет БЕЗ экзамена аттестуется как раньше (зачёт/диффзачёт): требовать экзаменационную
// оценку там, где экзамена нет, значило бы закрыть аттестацию таким предметам совсем.
const subjectHasExam = computed(() => examLessons.value.length > 0)

// Все оценки студента по этому предмету — для колонки «оценки» в аттестации: по ним
// человек и решает, дотягивает ли средний. Пропуски (Н/Б/О) сюда не идут — это не баллы.
function studentMarks(s) {
  const out = []
  for (const l of (data.value?.lessons || [])) {
    const v = (s.grades || {})[l.id]
    if (v && !['Н', 'Б', 'О'].includes(v)) out.push({ v, type: l.type, date: l.date })
  }
  return out
}
// Экзаменационная оценка — включая пересдачи (ключи <id>_retake[_N], как в десктопе):
// решает ПОСЛЕДНЯЯ, иначе допуск считался бы по заваленной первой попытке.
function examMark(s) {
  let last = ''
  for (const l of examLessons.value) {
    for (const key of [l.id, `${l.id}_retake`, `${l.id}_retake_2`, `${l.id}_retake_3`,
                       `${l.id}_retake_4`, `${l.id}_retake_5`]) {
      const v = (s.grades || {})[key]
      if (v && !['Н', 'Б', 'О'].includes(v)) last = v
    }
  }
  return last
}

// Сколько итоговых оценок человек изменил и ещё не сохранил.
const attChanged = computed(() =>
  attRows.value.filter((r) => (r.grade || '') !== (r.was || '')).length)
/**
 * Закрыть окно итоговых оценок.
 *
 * 🔥 «Закрыть», щелчок мимо и Esc молча выбрасывали выбранные оценки (живой обход
 * 13.10.2026): в журнале всё сохраняется само, и человек ждал того же здесь — а в этом
 * окне, единственном, нужна кнопка «Сохранить». Цена ошибки высокая: преподаватель
 * уходит в уверенности, что аттестация выставлена.
 */
async function closeAtt() {
  if (attSaving.value) return
  if (attChanged.value) {
    const ok = await confirm({
      title: locale.t('teacherJournal.attUnsavedTitle', 'Итоговые оценки не сохранены'),
      message: locale.t('teacherJournal.attUnsavedMessage', { n: attChanged.value }),
      okText: locale.t('teacherJournal.closeWithoutSaving', 'Закрыть без сохранения'),
      cancelText: locale.t('teacherJournal.backToEditing', 'Вернуться'), danger: true,
    })
    if (!ok) return
  }
  showAtt.value = false
}
/** Ведомость из окна аттестации: в неё попадает только сохранённое — говорим об этом. */
function vedomostFromAtt() {
  if (attChanged.value) {
    toast.info(locale.t('teacherJournal.attSaveFirst', 'Сначала нажмите «Сохранить»: в ведомость попадают только сохранённые оценки.'))
    return
  }
  openFmt('vedomost')
}
async function openAtt() {
  try {
    const resp = (await teacherApi.termGrades(group.value, subject.value)).data
    const tg = resp.grades || {}
    //Ключ по ФИО у полных тёзок в группе ОДИН НА ДВОИХ — сервер отдаёт ещё и по
    //неизменяемому id, его и предпочитаем (J08). Старый ключ остаётся запасным: у
    //записей, заведённых до миграции, id пуст.
    const byId = resp.grades_by_id || {}
    const cell = (s) => byId[s.student_id] || tg[`${s.surname}|${s.name}`]
    attRows.value = (data.value?.students || []).map((s) => ({
      surname: s.surname, name: s.name, student_id: s.student_id || '',
      grade: cell(s)?.grade || '',
      //Снимок исходного значения: по нему видно, у кого семестр УЖЕ закрыт (и, значит,
      //текущие оценки заперты), а кому итоговую только предстоит выставить.
      was: cell(s)?.grade || '',
      average: s.average,
      marks: studentMarks(s),
      exam: examMark(s),
    }))
    showAtt.value = true
  } catch { toast.error(locale.t('teacherJournal.loadFinalGradesFailed', 'Не удалось загрузить итоговые оценки')) }
}
async function saveAtt() {
  attSaving.value = true
  try {
    for (const r of attRows.value) {
      const row = {
        group: group.value, subject: subject.value,
        surname: r.surname, name: r.name, grade: r.grade, form: attForm.value,
        student_id: r.student_id || '',      //адресат по id, а не по ФИО (J08)
      }
      try {
        await teacherApi.setTermGrade(row)
      } catch (e) {
        // Связи нет — дальше по списку идти незачем, она не появится к следующему
        // студенту. Кладём В ОЧЕРЕДЬ ВСЮ ведомость, включая ещё не пройденных: иначе
        // половина группы уехала бы, а половина потерялась, и разобраться, где
        // остановились, было бы нельзя.
        if (isStaleSession(e)) return   //Отказ прежней сессии (вышли и вошли другим) — продолжение чужой сессии молчит.
        if (!e?.response) {
          //Период кладём В ЗАПИСЬ (J10): доставка может случиться после rollover, и
          //без него сервер закроет итоговой НЕ ТОТ семестр — тот, который идёт в день
          //доставки. Что делать с записью для уже закрытого периода, решает человек:
          //сервер её отклонит, и она попадёт в список отклонённых на виду.
          attRows.value.slice(attRows.value.indexOf(r)).forEach((rest) => enqueueTermGrade({
            group: group.value, subject: subject.value,
            surname: rest.surname, name: rest.name, grade: rest.grade, form: attForm.value,
            student_id: rest.student_id || '',

            year: currentTerm.value?.year || '', semester: currentTerm.value?.semester || 0,
          }))
          showAtt.value = false
          toast.info(locale.t('teacherJournal.queuedOffline',
            'Нет сети — сохранено и уйдёт, когда появится связь'))
          return
        }
        throw e
      }
    }
    showAtt.value = false
    //Журнал перечитываем: у кого итоговая теперь стоит, тому ячейки заперты (сервер
    //ответит 409), и человек должен видеть актуальное состояние, а не то, что было до
    //сохранения. Без этого он попробует поставить балл и получит отказ «из ниоткуда».
    await load()
    toast.success(locale.t('teacherJournal.finalGradesSaved', 'Итоговые оценки сохранены'))
  } catch (e) { toast.error(locale.t('teacherJournal.saveFailedPrefix', 'Не удалось сохранить: ') + (e?.response?.data?.detail || e.message)) }
  finally { attSaving.value = false }
}
async function requestOffice(options) {
  const source = officeExport.value
  const request = source.kind === 'journal' ? teacherApi.journalExport : teacherApi.vedomost
  const response = await request(source.group, source.subject, { ...options, form: source.form })
  if (options.preview) return response.data
  const label = source.kind === 'journal' ? 'Журнал' : 'Ведомость'
  return { blob: response.data, filename: [label, source.group, source.subject].join('_').replaceAll('/', '-') + '.' + options.fmt }
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-end gap-2 sm:gap-3">
      <!-- Подписи над списками и прятать их при пустой нагрузке (живой прогон 23.10.2026):
           два пустых списка без слов не говорили, что в них выбирать, а рядом стояла
           кнопка микрофона без подписи. -->
      <template v-if="groups.length && subjects.length">
      <!-- На телефоне «Группа» и «Предмет» — в один ряд: две строки на всю ширину съедали
           верх экрана, и до первого студента оставалось меньше половины (27.10.2026). -->
      <label class="flex min-w-0 basis-[calc(50%-0.25rem)] grow flex-col gap-1 sm:basis-auto sm:grow-0">
        <span class="text-xs font-medium text-text3">{{ locale.t('teacherJournal.groupLabel', 'Группа') }}</span>
        <select v-model="group" class="h-10 w-full rounded-sm border border-border2 bg-card2 px-3 text-sm text-text outline-none focus:border-accent sm:w-auto pointer-coarse:h-11">
          <option v-for="g in groups" :key="g" :value="g">{{ g }}</option>
        </select>
      </label>
      <label class="flex min-w-0 basis-[calc(50%-0.25rem)] grow flex-col gap-1 sm:basis-auto sm:grow-0">
        <span class="text-xs font-medium text-text3">{{ locale.t('teacherJournal.subjectLabel', 'Предмет') }}</span>
        <select v-model="subject" :title="subject"
                class="h-10 w-full rounded-sm border border-border2 bg-card2 px-3 text-sm text-text outline-none focus:border-accent sm:w-auto sm:min-w-52 sm:max-w-md pointer-coarse:h-11">
          <option v-for="s in subjects" :key="s" :value="s">{{ s }}</option>
        </select>
      </label>
      <!-- Голосом можно ставить оценки и отмечать пропуски. Кнопка здесь, а не у
           «Вектора»: команде нужны группа и предмет, а они выбраны именно на этой
           странице. Тумблер и выбор микрофона — в настройках. -->
      <MicButton :label="locale.t('teacherJournal.micLabel', 'Голосом')" @text="onVoiceText" @error="(m) => toast.error(m)" />
      </template>
      <!-- Строка статуса — одна строка всегда: «сохранено» раньше переносилось на вторую и
           сдвигало таблицу под пальцем на ~40 px. Отметка о сохранении идёт первой — она
           важнее счётчиков, а длинный хвост обрезается многоточием. -->
      <span v-if="saving" class="block w-full truncate text-xs font-medium text-accent sm:w-auto sm:self-center">{{ locale.t('teacherJournal.saving', 'Сохранение…') }}</span>
      <span v-else-if="data" class="block w-full truncate text-xs text-text3 sm:w-auto sm:self-center">
        <span v-if="lastSavedAt" class="font-medium text-accent" role="status">
          <GbIcon name="save" class="inline-block size-3.5 align-[-2px]" /> {{ locale.t('teacherJournal.savedAt', { time: lastSavedAt }) }} ·
        </span>
        {{ locale.t('teacherJournal.countsLine', { students: visibleStudents.length, lessons: visibleLessons.length }) }}
        <!-- План часов задаёт админ. Не задан (total=0) — строку не показываем вовсе -->
        <span v-if="data.hours?.total" class="text-accent"
              :title="locale.t('teacherJournal.hoursHint', 'Одно занятие (пара) — 2 академических часа. План часов задаёт администратор.')">
          · {{ locale.t('teacherJournal.hoursProgress', { done: data.hours.done, total: data.hours.total }) }}
        </span>
      </span>
      <!-- ⚠️ НА ТЕЛЕФОНЕ 2x2, а не одна строка. Четыре кнопки в ряд делят ~312 px (360
           минус поля и три промежутка) — по 78 px на «Аттестацию», и последняя не
           влезала (живой отзыв). Уменьшать текст бессмысленно: он и так короткий, а
           подписи нужны — иконки без слов на редких действиях не читаются. С `sm`
           места хватает, и кнопки возвращаются в одну строку, как были. -->
      <div v-if="group && subject" class="grid w-full grid-cols-2 gap-2 sm:ml-auto sm:flex sm:w-auto">
        <AppButton variant="ghost" size="sm" :disabled="!data?.lessons?.length"
                   @click="importLesson = ''; gradeImport = true">{{ locale.t('office.import') }}</AppButton>
        <AppButton variant="ghost" size="sm" class="sm:flex-none" :disabled="!data?.students?.length" @click="openAtt"><GbIcon name="attestation" class="size-4 shrink-0" />{{ locale.t('teacherJournal.attButton', 'Аттестация') }}</AppButton>
        <AppButton variant="ghost" size="sm" class="sm:flex-none" :disabled="!data?.students?.length"
                   :title="locale.t('teacherJournal.vedomostHint', 'Итоговые оценки за семестр — документ для учебной части.')"
                   @click="openFmt('vedomost')"><GbIcon name="document" class="size-4 shrink-0" />{{ locale.t('teacherJournal.vedomostButton', 'Ведомость') }}</AppButton>
        <AppButton variant="ghost" size="sm" class="sm:flex-none" :disabled="!data?.students?.length"
                   :title="locale.t('teacherJournal.journalHint', 'Все занятия и отметки группы по этому предмету одной таблицей.')"
                   @click="openFmt('journal')">
          <GbIcon name="journal" class="size-4 shrink-0" />{{ locale.t('teacherJournal.journalButton', 'Выгрузить') }}
        </AppButton>
        <AppButton variant="green" size="sm" class="sm:flex-none" @click="openLesson">+ {{ locale.t('teacherJournal.addLessonButton', 'Занятие') }}</AppButton>
      </div>
    </div>

    <OfficeImportDialog v-if="gradeImport" :context="importContext" :fields="importFields"
                        :analyze="analyzeGradeImport" :apply="applyGradeImport" @close="gradeImport = false">
      <label class="block text-sm">{{ locale.t('office.targetLesson') }} · {{ group }} · {{ subject }}
        <select v-model="importLesson" class="block w-full rounded border border-border2 bg-card p-1">
          <option value="">—</option>
          <option v-for="lesson in data?.lessons || []" :key="lesson.id" :value="lesson.id">
            {{ lesson.date }} · {{ lesson.type }} №{{ lesson.number }} · {{ lesson.topic }}
          </option>
        </select>
      </label>
    </OfficeImportDialog>

    <!-- Раздельное обучение (§ролей, 3.6.1): показываются, только если ЭТОТ преподаватель
         ведёт ОБЕ подгруппы — выбор определяет, для кого создастся следующее занятие. -->
    <div v-if="hasSubgroupButtons" class="flex items-center gap-1.5">
      <span class="text-xs text-text3">{{ locale.t('teacherJournal.subgroupPickerLabel', 'Занятие для:') }}</span>
      <div class="flex overflow-hidden rounded-sm border border-border2">
        <button type="button" class="px-3 py-1.5 text-xs font-medium transition-colors"
                :class="activeSubgroup === 1 ? 'bg-accent text-white' : 'bg-card2 text-text2 hover:bg-bg2'"
                @click="pickSubgroup(1)">{{ locale.t('teacherJournal.subgroup1', '1ПГ') }}</button>
        <button type="button" class="border-l border-border2 px-3 py-1.5 text-xs font-medium transition-colors"
                :class="activeSubgroup === 2 ? 'bg-accent text-white' : 'bg-card2 text-text2 hover:bg-bg2'"
                @click="pickSubgroup(2)">{{ locale.t('teacherJournal.subgroup2', '2ПГ') }}</button>
        <button type="button" class="border-l border-border2 px-3 py-1.5 text-xs font-medium transition-colors"
                :class="activeSubgroup === 0 ? 'bg-accent text-white' : 'bg-card2 text-text2 hover:bg-bg2'"
                @click="pickSubgroup(0)">{{ locale.t('teacherJournal.subgroupCombined', 'Совместно') }}</button>
      </div>
    </div>

    <!-- Нераспределённые студенты. Раньше такой человек просто не появлялся в журнале —
         ни строки, ни причины: добавили студента в группу с раздельным обучением, и он
         исчез. Тихая пропажа человека из журнала хуже любой неудобной надписи, поэтому
         говорим о ней прямо и называем, кто это чинит. -->
    <div v-if="unassignedCount" class="flex items-start gap-2 rounded-sm border border-yellow-500/40 bg-yellow-500/10 px-3 py-2 text-xs text-text2">
      <GbIcon name="warn" class="size-4 shrink-0" />
      <span>{{ locale.t('teacherJournal.unassignedWarning', { n: unassignedCount }) }}</span>
    </div>

    <!-- Скелет — только если ответ задержался дольше 150 мс; быстрый ответ показывает
         таблицу сразу, без мелькания заглушки. -->
    <div v-if="journalPending" aria-busy="true">
      <div v-if="showJournalSkeleton" class="rounded-lg border border-border bg-card p-3 shadow-card">
        <div class="gb-skeleton mb-2 h-9 rounded" />
        <div v-for="i in 6" :key="i" class="gb-skeleton mb-2 h-8 rounded last:mb-0" />
      </div>
    </div>
    <EmptyState v-else-if="!groups.length || !subjects.length" :title="locale.t('teacherJournal.noWorkloadTitle', 'Нет нагрузки')"
                :message="locale.t('teacherJournal.noWorkloadMessage', 'За вами не закреплены группы или предметы.')" />
    <EmptyState v-else-if="!data?.students?.length" :title="locale.t('teacherJournal.noStudentsTitle', 'Нет студентов')" :message="locale.t('teacherJournal.noStudentsMessage', { group })" />
    <EmptyState v-else-if="!visibleStudents.length" :title="locale.t('teacherJournal.emptySubgroupTitle', 'Подгруппа пуста')"
                :message="locale.t('teacherJournal.emptySubgroupMessage', 'Куратор ещё не распределил сюда студентов.')" />
    <EmptyState v-else-if="!colDefs.length" :title="locale.t('teacherJournal.emptyJournalTitle', 'Журнал пуст')"
                :message="locale.t('teacherJournal.emptyJournalMessage', 'Добавьте первое занятие кнопкой «+ Занятие» — колонки появятся здесь.')" />

    <!-- Таблица компактная и выровнена влево: обёртка не растягивает table (w-max). -->
    <StickyXScroll v-else class="gb-reveal rounded-lg border border-border bg-card shadow-card">
      <!-- w-max (без min-w-full): таблица ровно по содержимому и прижата ВЛЕВО, не
           расползается к центру при 1–2 занятиях. -->
      <table class="w-max text-sm">
        <thead>
          <tr class="border-b-2 border-accent bg-bg2 text-text2">
            <th class="sticky left-0 z-10 bg-bg2 px-2 py-3 text-left text-tiny font-semibold uppercase tracking-wide sm:px-4">{{ locale.t('teacherJournal.colStudent', 'Студент') }}</th>
            <th v-for="col in colDefs" :key="col.key"
                class="w-24 border-l border-border align-top px-2 py-2 sm:w-32"
                :class="col.ri === 0 ? 'cursor-context-menu' : ''"
                :title="col.ri === 0 ? locale.t('teacherJournal.editHint', 'ПКМ или двойной клик — изменить занятие') : ''"
                @contextmenu.prevent="col.ri === 0 && openCtx($event, col.l)"
                @dblclick="col.ri === 0 && openEditLesson(col.l)">
              <template v-if="col.ri > 0">
                <div class="text-xs font-bold text-orange">{{ locale.t('teacherJournal.retakeNumber', { n: col.ri }) }}</div>
                <div class="text-[11px] font-normal normal-case text-text3">{{ retakeDate(col.l, col.ri) }}</div>
              </template>
              <template v-else>
                <div class="text-xs font-bold text-text">
                  {{ col.l.type }} №{{ col.l.number }}<span v-if="col.l.type === 'Лекция' && col.l.hour" class="font-normal text-text3"> ({{ col.l.hour }}ч)</span>
                  <span v-if="col.l.subgroup" class="ml-1 rounded bg-accent/15 px-1 py-0.5 text-[10px] font-bold normal-case text-accent">{{ subgroupLabel(col.l.subgroup) }}</span>
                </div>
                <div class="text-[11px] font-normal normal-case text-text3">{{ col.l.date || '—' }}</div>
                <div v-if="col.l.topic" class="mt-0.5 line-clamp-2 text-[11px] font-normal normal-case leading-snug text-text2" :title="col.l.topic">
                  {{ col.l.topic }}
                </div>
                <!-- Кнопки — квадраты 28 px с промежутком, а не два значка вплотную: «изменить»
                     и «удалить» стояли в 12 пикселях друг от друга, и промах мимо карандаша
                     открывал окно удаления. -->
                <div class="mt-1 flex items-center justify-center gap-4 text-text3 pointer-coarse:gap-1">
                  <button type="button" class="grid size-8 place-items-center rounded-md hover:bg-accent-glow hover:text-accent pointer-coarse:size-11"
                          :title="locale.t('teacherJournal.edit', 'Изменить')" :aria-label="locale.t('teacherJournal.edit', 'Изменить')"
                          @click.stop="openEditLesson(col.l)"><GbIcon name="edit" class="size-3.5" /></button>
                  <button type="button" class="grid size-8 place-items-center rounded-md hover:bg-red/10 hover:text-red pointer-coarse:size-11"
                          :title="locale.t('teacherJournal.ctxDeleteLesson', 'Удалить занятие')" :aria-label="locale.t('teacherJournal.ctxDeleteLesson', 'Удалить занятие')"
                          @click.stop="delLesson(col.l)"><GbIcon name="delete" class="size-3.5" /></button>
                </div>
              </template>
            </th>
            <th class="border-l-2 border-accent/40 px-4 py-3 text-right text-tiny font-semibold uppercase tracking-wide">{{ locale.t('teacherJournal.colAverage', 'Средн.') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(s, i) in visibleStudents" :key="i"
              class="border-b border-border last:border-0 hover:bg-accent-glow/40" :class="i % 2 ? 'bg-bg2/50' : ''">
            <td class="sticky left-0 z-10 max-w-[7.5rem] truncate px-2 py-2 text-left font-medium text-text sm:max-w-none sm:whitespace-nowrap sm:px-4"
                :class="i % 2 ? 'bg-bg2' : 'bg-card'" :title="`${s.surname} ${s.name}`">
              <!-- Мобилка: «Фамилия И.О.» (полное — в подсказке). Десктоп: полное ФИО. -->
              <span class="sm:hidden">{{ shortName(s) }}</span>
              <span class="hidden sm:inline">{{ s.surname }} {{ s.name }}</span>
            </td>
            <td v-for="col in colDefs" :key="col.key" class="border-l border-border px-1.5 py-1.5 text-center">
              <span v-if="!cellApplies(s, col)" class="text-text3" :title="locale.t('teacherJournal.otherSubgroupHint', 'Другая подгруппа')">·</span>
              <span v-else-if="col.ri > 0 && !needsRetake(s, col)" class="text-text3">—</span>
              <!-- Пунктирная жёлтая рамка = оценка ещё НЕ на сервере (нет сети). Без
                   пометки офлайн-клетка выглядит точно так же, как сохранённая, и
                   преподаватель закрыл бы журнал в уверенности, что всё уехало. -->
              <button v-else-if="touchPicker" type="button"
                      :class="[gradeClass(s.grades[col.key], col.l),
                               isPending(s, col) ? 'border-dashed border-yellow' : 'border-border2',
                               flashKey === cellKey(s, col.key) ? 'ring-2 ring-accent' : '']"
                      :aria-label="cellLabel(s, col)"
                      class="h-11 w-14 rounded-sm border bg-card2 text-center text-base outline-none transition-colors active:border-accent"
                      @click="openPicker(s, col)">{{ rawValue(s.grades[col.key]) || '·' }}</button>
              <select v-else :value="rawValue(s.grades[col.key])"
                      :aria-label="cellLabel(s, col)"
                      aria-keyshortcuts="Enter Shift+Enter Control+s Meta+s Control+p Meta+p Delete Backspace"
                      :class="[gradeClass(s.grades[col.key], col.l),
                               isPending(s, col) ? 'border-dashed border-yellow' : 'border-border2',
                               flashKey === cellKey(s, col.key) ? 'ring-2 ring-accent' : '']"
                      :title="isPending(s, col)
                        ? locale.t('teacherJournal.cellPending', 'Ещё не отправлено на сервер')
                        : (s.grades[col.key] || '')"
                      class="h-9 w-14 cursor-pointer rounded-sm border bg-card2 text-center text-sm outline-none transition-colors hover:border-accent focus:border-accent disabled:cursor-default disabled:opacity-70"
                      @change="onSelectGrade(s, col, $event.target.value)"
                      @keydown="onCellKey(s, col, $event)">
                <!-- Пустой пункт — это «убрать отметку». Точка без подписи этого не говорила:
                     снять ошибочную оценку было нечем, если не знать заранее. В пустой клетке
                     остаётся точка — там убирать нечего. -->
                <option v-for="o in cellOptions(col.l)" :key="o" :value="o">{{ o || (rawValue(s.grades[col.key]) ? locale.t('teacherJournal.clearMark', 'убрать') : '·') }}</option>
              </select>
            </td>
            <td class="border-l-2 border-accent/20 px-4 py-2 text-right font-title text-base font-bold" :class="avgClass(averageOf(s))">
              {{ averageOf(s) || '—' }}
            </td>
          </tr>
          <tr class="border-t-2 border-accent/40 bg-bg2/70">
            <td class="sticky left-0 z-10 max-w-[7.5rem] truncate bg-bg2 px-2 py-2.5 text-right text-xs font-semibold uppercase text-text3 sm:max-w-none sm:px-4">{{ locale.t('teacherJournal.groupAverageRow', 'Средний по группе') }}</td>
            <td :colspan="colDefs.length" class="px-2 py-2.5"></td>
            <td class="border-l-2 border-accent/40 px-4 py-2.5 text-right font-title text-base font-extrabold" :class="avgClass(groupAverage)">{{ groupAverage }}</td>
          </tr>
        </tbody>
      </table>
    </StickyXScroll>

    <GradePicker v-if="picker" :options="cellOptions(picker.col.l)"
                 :current="rawValue(picker.s.grades[picker.col.key])"
                 :title="`${picker.s.surname} ${picker.s.name}`" :subtitle="pickerSubtitle(picker.col)"
                 :tone-of="(v) => gradeClass(v, picker.col.l)"
                 @pick="onPick" @close="picker = null" />

    <!-- ЛЕГЕНДА МЕТОК. Заведена в 3.7.6 вместе с переназначением «О» (было «уважительная
         причина», стало «опоздал»). Раньше смысл букв не был написан НИГДЕ в журнале —
         преподаватель выбирал их из списка по догадке, и именно так «О» и разъехалось
         с тем, что считал сервер. Подпись стоит там, где метку ставят. -->
    <!-- text-xs, а не text-tiny: tiny задан в пикселях, и режим слабовидящих легенду
         не увеличивал (живой прогон 23.10.2026). -->
    <div class="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-text3">
      <span><b class="text-accent">✓</b> {{ locale.t('teacherJournal.legendPresent', 'был на занятии') }}</span>
      <span><b class="text-red">Н</b> {{ locale.t('teacherJournal.legendN', 'неявка — идёт в пропуски') }}</span>
      <span><b>Б</b> {{ locale.t('teacherJournal.legendB', 'болезнь — идёт в пропуски') }}</span>
      <span><b>О</b> {{ locale.t('teacherJournal.legendO', 'опоздал — в пропуски НЕ идёт') }}</span>
      <span v-if="keyboardInput" class="inline-flex items-center gap-1">
        <GbIcon name="keyboard" class="size-3.5 shrink-0" />
        {{ locale.t('teacherJournal.legendKeys') }}
      </span>
    </div>

    <!-- Контекстное меню (ПКМ) -->
    <div v-if="ctx.show" v-back-close="closeCtx" ref="ctxBox"
         class="fixed z-50 min-w-48 overflow-y-auto rounded-lg border border-border2 bg-card py-1 shadow-card transition-opacity"
         :class="ctxPos ? 'opacity-100' : 'opacity-0'"
         :style="{ left: (ctxPos ? ctxPos.left : ctx.x) + 'px', top: (ctxPos ? ctxPos.top : ctx.y) + 'px',
                   maxHeight: menuMaxHeight(typeof window === 'undefined' ? 800 : window.innerHeight) + 'px' }"
         @click.stop>
      <button class="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-text hover:bg-bg2" @click="ctxEdit"><GbIcon name="edit" class="size-4 shrink-0" />{{ locale.t('teacherJournal.ctxEditTopic', 'Изменить тему / дату') }}</button>
      <button v-if="ctx.lesson?.type === 'Экзамен'" class="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-text hover:bg-bg2" @click="ctxRetake"><GbIcon name="calendar" class="size-4 shrink-0" />{{ locale.t('teacherJournal.ctxAssignRetake', 'Назначить пересдачу') }}</button>
      <div class="my-1 border-t border-border" />
      <button class="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-red hover:bg-red/10" @click="ctxDelete"><GbIcon name="delete" class="size-4 shrink-0" />{{ locale.t('teacherJournal.ctxDeleteLesson', 'Удалить занятие') }}</button>
    </div>

    <!-- Модалка занятия: создание и правка (дата — сегодня по умолчанию) -->
    <div v-dialog v-if="showLesson" data-dialog-guard="self" class="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" @click.self="closeLesson">
      <div class="w-full max-w-sm rounded-lg border border-border bg-card p-5 shadow-card">
        <h3 class="mb-4 font-title text-lg font-bold text-text">
          {{ editingLesson ? locale.t('teacherJournal.editLessonTitle', 'Изменить занятие') : locale.t('teacherJournal.newLessonTitle', 'Новое занятие') }} · {{ group }}
        </h3>
        <div class="space-y-3">
          <div class="grid grid-cols-2 gap-3">
            <label class="block"><span class="mb-1 block text-tiny uppercase text-text3">{{ locale.t('teacherJournal.typeLabel', 'Тип') }}</span>
              <select v-model="lessonForm.type" :disabled="!!editingLesson"
                      class="h-10 w-full rounded-sm border border-border2 bg-card2 px-2 text-sm text-text outline-none focus:border-accent disabled:opacity-60">
                <option v-for="t in LESSON_TYPES" :key="t" :value="t">{{ t }}</option>
              </select></label>
            <label class="block"><span class="mb-1 block text-tiny uppercase text-text3">{{ locale.t('teacherJournal.numberLabel', '№') }}</span>
              <input v-model.number="lessonForm.number" type="number" min="1" max="999" step="1" inputmode="numeric"
                     class="h-10 w-full rounded-sm border border-border2 bg-card2 px-3 text-sm text-text outline-none focus:border-accent" /></label>
          </div>
          <label class="block"><span class="mb-1 block text-tiny uppercase text-text3">{{ topicLabel }}</span>
            <textarea v-model="lessonForm.topic" rows="2" :placeholder="topicPlaceholder" maxlength="2000"
                      class="w-full resize-none rounded-sm border border-border2 bg-card2 px-3 py-2 text-sm text-text outline-none focus:border-accent"></textarea></label>
          <div class="grid grid-cols-2 gap-3">
            <label class="block"><span class="mb-1 block text-tiny uppercase text-text3">{{ locale.t('teacherJournal.dateLabel', 'Дата') }}</span>
              <input v-model="lessonForm.date" :placeholder="locale.t('teacherJournal.datePlaceholder', 'дд.мм.гггг')"
                     inputmode="numeric" maxlength="10" autocomplete="off"
                     class="h-10 w-full rounded-sm border border-border2 bg-card2 px-3 text-sm text-text outline-none focus:border-accent" /></label>
            <label v-if="lessonForm.type === 'Лекция'" class="block"><span class="mb-1 block text-tiny uppercase text-text3">{{ locale.t('teacherJournal.hoursLabel', 'Часы') }}</span>
              <input v-model.number="lessonForm.hour" type="number" min="0"
                     class="h-10 w-full rounded-sm border border-border2 bg-card2 px-3 text-sm text-text outline-none focus:border-accent" /></label>
            <label v-if="lessonForm.type === 'Экзамен'" class="block"><span class="mb-1 block text-tiny uppercase text-text3">{{ locale.t('teacherJournal.retakeLabel', 'Пересдача') }}</span>
              <input v-model="lessonForm.retake_date" :placeholder="locale.t('teacherJournal.datePlaceholder', 'дд.мм.гггг')"
                     class="h-10 w-full rounded-sm border border-border2 bg-card2 px-3 text-sm text-text outline-none focus:border-accent" /></label>
          </div>
          <p v-if="lessonError" class="text-sm text-red">{{ lessonError }}</p>
        </div>
        <div class="mt-5 flex justify-end gap-2">
          <AppButton variant="ghost" size="sm" @click="closeLesson">{{ locale.t('common.cancel') }}</AppButton>
          <AppButton variant="green" size="sm" :disabled="savingLesson" @click="saveLesson">
            {{ savingLesson ? locale.t('teacherJournal.saving', 'Сохранение…') : (editingLesson ? locale.t('common.save') : locale.t('teacherJournal.add', 'Добавить')) }}
          </AppButton>
        </div>
      </div>
    </div>

    <!-- Модалка аттестации: итоговые оценки за семестр + форма контроля + ведомость -->
    <div v-dialog v-if="showAtt" data-dialog-guard="self" class="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" @click.self="closeAtt">
      <div class="flex max-h-[85vh] w-full max-w-lg flex-col rounded-lg border border-border bg-card p-5 shadow-card">
        <h3 class="mb-1 flex items-center gap-2 font-title text-lg font-bold text-text"><GbIcon name="attestation" class="size-5 shrink-0 text-accent" />{{ locale.t('teacherJournal.attTitle', 'Итоговые оценки за семестр') }}</h3>
        <p class="mb-3 text-xs text-text3">{{ group }} · {{ subject }} · {{ termLabel(currentTerm) }}</p>
        <label class="mb-3 block"><span class="mb-1 block text-tiny uppercase text-text3">{{ locale.t('teacherJournal.controlFormLabel', 'Форма контроля') }}</span>
          <select v-model="attForm" class="h-9 w-full rounded-sm border border-border2 bg-card2 px-2 text-sm text-text outline-none focus:border-accent">
            <option v-for="f in ATT_FORMS" :key="f" :value="f">{{ f }}</option>
          </select>
        </label>
        <!-- 🔒 Замок зачётки: выставленная итоговая закрывает семестр по предмету, и
             текущие оценки этому студенту больше не пишутся (сервер отвечает 409).
             Говорим об этом ДО сохранения, а не после отказа в журнале. -->
        <p class="mb-2 rounded-sm border border-border2 bg-bg2 px-2.5 py-2 text-[11px] leading-snug text-text3">
          {{ locale.t('teacherJournal.attLockHint', 'Выставленная итоговая закрывает семестр: новые текущие оценки и посещаемость по этому предмету записать будет нельзя. Чтобы снова открыть — снимите итоговую («—»).') }}
        </p>

        <div class="min-h-0 flex-1 space-y-1 overflow-y-auto pr-1">
          <div v-for="(r, i) in attRows" :key="i"
               class="rounded-sm border border-border2/60 px-2 py-1.5"
               :class="r.was ? 'bg-bg2/60' : ''">
            <div class="flex items-center gap-2">
              <span class="min-w-0 flex-1 truncate text-sm text-text">{{ r.surname }} {{ r.name }}</span>
              <!-- Средний балл рядом с полем — ровно то, ради чего диалог и открывают:
                   «дотягивает ли до пятёрки». Держать его на другом экране значит
                   заставить человека помнить число, пока он выбирает оценку. -->
              <span class="shrink-0 text-xs font-semibold"
                    :class="markOfAverage(r.average) === 5 ? 'text-green' : markOfAverage(r.average) === 4 ? 'text-accent' : 'text-text3'">
                <!-- 0 — «оценок нет» (practice_average), а не «средний ноль»: в журнале там «—». -->
                {{ locale.t('teacherJournal.attAvg', 'ср.') }} {{ Number(r.average) > 0 ? Number(r.average).toFixed(2) : '—' }}
              </span>
              <select v-model="r.grade"
                      :disabled="subjectHasExam && !r.exam && !r.was"
                      :title="subjectHasExam && !r.exam && !r.was ? locale.t('teacherJournal.attNeedsExam', 'Сначала выставьте оценку за экзамен') : ''"
                      class="h-9 w-28 shrink-0 rounded-sm border border-border2 bg-card2 px-2 text-sm text-text outline-none focus:border-accent disabled:opacity-40">
                <option v-for="g in ATT_GRADES" :key="g" :value="g">{{ g || '—' }}</option>
              </select>
            </div>
            <div class="mt-1 flex flex-wrap items-center gap-1 pl-0.5">
              <span v-if="r.exam" class="rounded-sm bg-accent-glow px-1.5 py-0.5 text-[11px] font-semibold text-accent">
                {{ locale.t('teacherJournal.attExam', 'экзамен') }}: {{ r.exam }}
              </span>
              <span v-else-if="subjectHasExam" class="rounded-sm bg-bg2 px-1.5 py-0.5 text-[11px] text-text3">
                {{ locale.t('teacherJournal.attNoExam', 'экзамен не сдан') }}
              </span>
              <!-- Сами оценки: по ним видно, из чего сложился средний, — одна «5» при
                   среднем 4.4 читается иначе, чем ровный ряд четвёрок. -->
              <span v-for="(mk, j) in r.marks" :key="j"
                    class="rounded-sm bg-bg2 px-1.5 py-0.5 text-[11px] text-text2" :title="`${mk.type} · ${mk.date}`">{{ mk.v }}</span>
              <span v-if="!r.marks.length" class="text-[11px] text-text3">{{ locale.t('teacherJournal.attNoMarks', 'оценок нет') }}</span>
            </div>
          </div>
        </div>
        <!-- В этом окне, в отличие от журнала, само ничего не сохраняется — говорим об этом,
             пока человек ещё здесь, а не после того, как он закрыл окно. -->
        <p v-if="attChanged" role="status" class="mt-3 rounded-sm border border-orange/40 bg-orange/10 px-2.5 py-1.5 text-xs text-text2">
          {{ locale.t('teacherJournal.attChangedLine', { n: attChanged }) }}
        </p>
        <div class="mt-4 flex flex-wrap justify-end gap-2">
          <AppButton variant="ghost" size="sm" @click="closeAtt">{{ locale.t('common.close') }}</AppButton>
          <AppButton variant="ghost" size="sm" @click="vedomostFromAtt"><GbIcon name="document" class="size-4 shrink-0" />{{ locale.t('teacherJournal.vedomostButton', 'Ведомость') }}</AppButton>
          <AppButton variant="green" size="sm" :disabled="attSaving" @click="saveAtt">{{ attSaving ? locale.t('teacherJournal.saving', 'Сохранение…') : locale.t('common.save') }}</AppButton>
        </div>
      </div>
    </div>

    <OfficeExportDialog v-if="officeExport" :open="true"
                        :title="[officeExport.kind === 'journal' ? locale.t('teacherJournal.journalWord') : locale.t('teacherJournal.vedomostButton'), officeExport.group, officeExport.subject].join(' · ')"
                        :request-preview="requestOffice" :request-file="requestOffice"
                        @close="officeExport = null" />

    <!-- Подтверждение голосовой команды: между «расслышал» и «записал». -->
    <VoiceCommandDialog v-if="voiceResult" :result="voiceResult" :busy="voiceWriting"
                        @confirm="writeVoiceItems" @cancel="voiceResult = null" />
  </div>
</template>
