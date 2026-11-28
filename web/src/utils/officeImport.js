const aliases = {
  fio: ['фио', 'фамилия имя отчество', 'студент', 'обучающийся', 'full name', '姓名'],
  surname: ['фамилия', 'surname', 'last name', '姓'],
  name: ['имя', 'имя отчество', 'given name', 'first name', '名'],
  patronymic: ['отчество', 'patronymic'],
  grade: ['оценка', 'оценки', 'балл', 'баллы', 'отметка', 'результат', 'grade', 'mark', '成绩'],
  week: ['неделя', 'номер недели', 'week', '周'],
  day: ['день', 'день недели', 'day', '星期'],
  pair: ['пара', 'номер пары', 'урок', 'period', 'pair', '节次'],
  subject: ['дисциплина', 'предмет', 'наименование дисциплины', 'subject', '课程'],
  room: ['ауд', 'аудитория', 'кабинет', 'room', '教室'],
}

function normalized(value) {
  return String(value ?? '').normalize('NFC').toLowerCase().replaceAll('ё', 'е')
    .replace(/[.\s]+/gu, ' ').trim()
}

export function detectColumns(rows, fields) {
  let best = { header: -1, columns: {}, score: 0 }
  rows.slice(0, 35).forEach((row, header) => {
    const columns = {}
    for (const field of fields) {
      const matches = row.map((value, index) => aliases[field].includes(normalized(value)) ? index : -1)
        .filter(index => index >= 0)
      if (matches.length === 1) columns[field] = matches[0]
    }
    const score = Object.keys(columns).length
    if (score > best.score) best = { header, columns, score }
  })
  return best
}

function preview(rows, header, columns, resolve) {
  const proposals = rows.slice(header + 1).flatMap((row, index) => {
    const source = index + header + 2
    const mapped = Object.fromEntries(Object.entries(columns)
      .filter(([, column]) => Number.isInteger(column) && column >= 0)
      .map(([field, column]) => [field, String(row[column] ?? '').trim()]))
    if (!Object.values(mapped).some(Boolean)) return []
    return [{ source, ...resolve(mapped) }]
  })
  const counts = new Map()
  for (const row of proposals) if (row.key) counts.set(row.key, (counts.get(row.key) || 0) + 1)
  for (const row of proposals) if (counts.get(row.key) > 1) row.issue = 'duplicate'
  return proposals
}

export function gradeProposals(rows, header, columns, journal, lessonId) {
  if (!lessonId || columns.grade < 0 || !Number.isInteger(columns.grade)
      || !(columns.fio >= 0 || (columns.surname >= 0 && columns.name >= 0))) return []
  const lesson = journal.lessons.find(item => item.id === lessonId)
  if (!lesson) return []
  const scale = new Map([...(journal.scale_values || []), 'Н', 'Б', 'О', '✓']
    .map(value => [normalized(value), value]))
  return preview(rows, header, columns, input => {
    const name = input.fio || [input.surname, input.name, input.patronymic].filter(Boolean).join(' ')
    const matches = name ? journal.students.filter(student =>
      normalized([student.surname, student.name].join(' ')) === normalized(name)) : []
    const details = [name, input.grade].filter(Boolean).join(' · ')
    if (matches.length !== 1) return { details, issue: matches.length ? 'ambiguous' : 'unmatched' }
    const student = matches[0]
    const key = student.student_id
    const baseSeq = student.seqs?.[lessonId]
    const grade = scale.get(normalized(input.grade))
    if (!grade || !key || !Number.isInteger(baseSeq)) return { key, details, issue: 'invalid' }
    if (lesson.subgroup && student.subgroup !== lesson.subgroup) return { key, details, issue: 'unmatched' }
    if (student.grades?.[lessonId]) return { key, details, issue: 'occupied' }
    return { key, details, value: { student, lessonId, grade, baseSeq } }
  })
}

const weekdays = [
  ['Пнд', 'пн', 'понедельник', 'mon', 'monday', '星期一'],
  ['Втр', 'вт', 'вторник', 'tue', 'tuesday', '星期二'],
  ['Срд', 'ср', 'среда', 'wed', 'wednesday', '星期三'],
  ['Чтв', 'чт', 'четверг', 'thu', 'thursday', '星期四'],
  ['Птн', 'пт', 'пятница', 'fri', 'friday', '星期五'],
  ['Сбт', 'сб', 'суббота', 'sat', 'saturday', '星期六'],
]

const dayKey = value => weekdays.find(names => names.some(name => normalized(name) === normalized(value)))?.[0]

function scheduleMatrix(rows, header, pairColumn, selectedWeek) {
  if (header < 0 || pairColumn < 0) return []
  let week = selectedWeek
  let days = []
  const result = []
  for (const [index, row] of rows.entries()) {
    const caption = normalized(row.find(Boolean))
    const weekMark = /^(ii|i|2|1) неделя(?:\s|$)/u.exec(caption)
    if (weekMark) {
      week = ['ii', '2'].includes(weekMark[1]) ? 2 : 1
      days = []
    }
    if (index < header) continue
    const possibleDays = row.map(dayKey)
    if (possibleDays.some(Boolean) && aliases.pair.includes(normalized(row[pairColumn]))) {
      days = possibleDays
      continue
    }
    if (!/^[1-8]$/.test(row[pairColumn] || '')) continue
    days.forEach((day, column) => {
      const cell = row[column]?.trim()
      if (day && cell) result.push([String(week), day, row[pairColumn], cell, '', String(index + 1)])
    })
  }
  return result
}

export function scheduleProposals(rows, header, columns, subjects, occupied, selectedWeek = 1) {
  const linear = ['day', 'pair', 'subject'].every(field => columns[field] >= 0)
  const inputRows = linear ? rows : scheduleMatrix(rows, header, columns.pair ?? -1, selectedWeek)
  const fields = linear ? columns : { week: 0, day: 1, pair: 2, subject: 3, room: 4, source: 5 }
  return preview(inputRows, linear ? header : -1, fields, input => {
    const week = ({ i: 1, ii: 2, '1': 1, '2': 2 })[normalized(input.week ?? String(selectedWeek))]
    const day = dayKey(input.day)
    const pair = /^[1-8]$/.test(input.pair || '') ? Number(input.pair) : 0
    const details = [input.week, input.day, input.pair, input.subject, input.room].filter(Boolean).join(' · ')
    if (!week || !day || !pair) return { details, issue: 'invalid' }
    const key = `${week}|${day}|${pair}`
    const source = linear ? {} : { source: `${input.source} · ${day}` }
    if (!linear && /\n\s*\n/u.test(input.subject)) return { ...source, key, details, issue: 'ambiguous' }
    const parts = (input.subject || '').split('\n')
    const heading = (parts[0] || '').trim()
    const subjectKey = normalized(heading)
    let matches = subjects.filter(subject => normalized(subject) === subjectKey)
    if (!linear && !matches.length) {
      const label = heading.replace(/\s+\((лекция|практика|лабораторная|консультация|лек|пр|лаб|сем|экз|экзамен|зачёт|зачет)\)$/iu, '')
      matches = subjects.filter(subject => normalized(subject) === normalized(label))
    }
    if (matches.length !== 1) return { ...source, key, details, issue: matches.length ? 'ambiguous' : 'unmatched' }
    if (occupied(week, day, pair)) return { ...source, key, details, issue: 'occupied' }
    const last = parts.at(-1)?.trim() || ''
    const fromCell = !linear && parts.length > 1 && /^(?:а\.?\s*)?\d[\p{L}\d/-]*$/iu.test(last) ? last : ''
    return { ...source, key, details, value: { week, day, pair, subject: matches[0], room: input.room || fromCell } }
  })
}
