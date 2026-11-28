import assert from 'node:assert/strict'
import { test } from 'node:test'
import { detectColumns, gradeProposals, scheduleProposals } from '../src/utils/officeImport.js'

test('arbitrary order and heading offset produce matched pending grades only', () => {
  const rows = [['Ведомость'], ['Балл', 'Студент'], ['5', 'Семёнов Пётр'], ['4', 'Ким Ольга'], ['Н', 'Ли Ирина']]
  const students = [
    { student_id: 'one', surname: 'Семенов', name: 'Пётр', seqs: { lesson: 7 }, grades: {} },
    { student_id: 'two', surname: 'Ким', name: 'Ольга', seqs: { lesson: 12 }, grades: { lesson: '3' } },
    { student_id: 'three', surname: 'Ли', name: 'Ирина' },
    { student_id: 'four', surname: 'Ли', name: 'Ирина' },
  ]
  const found = detectColumns(rows, ['grade', 'fio'])
  assert.deepEqual(found, { header: 1, columns: { grade: 0, fio: 1 }, score: 2 })
  const journal = { students, lessons: [{ id: 'lesson' }], scale_values: ['5', '4'] }
  const results = gradeProposals(rows, found.header, found.columns, journal, 'lesson')
  assert.equal(results[0].value.baseSeq, 7)
  assert.equal(results[0].value.grade, '5')
  assert.equal(results[1].issue, 'occupied')
  assert.equal(results[2].issue, 'ambiguous')
  const repeated = gradeProposals([...rows, rows[2]], found.header, found.columns, journal, 'lesson')
  assert.equal(repeated[0].issue, 'duplicate')
  assert.equal(repeated.at(-1).issue, 'duplicate')
})

test('schedule rows require known subjects and unoccupied, unique slots', () => {
  const rows = [['День', 'Пара', 'Дисциплина'], ['Понедельник', '1', 'Физика'],
    ['Вторник', '1', 'Физика'], ['Втр', '1', 'Физика'], ['Чт', '2', 'Биология']]
  const found = detectColumns(rows, ['day', 'pair', 'subject'])
  assert.deepEqual(scheduleProposals(rows, found.header, found.columns, ['Физика'],
    (_week, day) => day === 'Пнд').map(row => row.issue),
  ['occupied', 'duplicate', 'duplicate', 'unmatched'])
})

test('schedule matrix preserves the week caption and skips stacked lessons', () => {
  const rows = [['Расписание'], ['II неделя (чётная)'], ['Пара', 'Время', 'Пнд', 'Втр'],
    ['1', '09:00', 'Физика (Лекция)\nПетров И.И.\n305', 'Физика\n\nФизика']]
  const found = detectColumns(rows, ['day', 'pair', 'subject'])
  const result = scheduleProposals(rows, found.header, found.columns, ['Физика'], () => false)
  assert.deepEqual(result[0].value, { week: 2, day: 'Пнд', pair: 1, subject: 'Физика', room: '305' })
  assert.equal(result[1].issue, 'ambiguous')
})
