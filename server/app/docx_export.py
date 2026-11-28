"""
docx_export.py — сборка журнала и ведомости в Word (.docx).

Единый стиль с xlsx и десктопом: Times New Roman 14, БЕЗ цветов (чёрный текст),
таблицы с рамками (Table Grid). Журнал — АЛЬБОМНАЯ ориентация (много колонок),
ведомость — книжная. Word подгоняет ширину сам — текст не обрезается.
"""
import io

import college_clock  # «Выгружено …» — по часам колледжа, а не машины
import grading  # средний группы — один расчёт на продукт (§4.8)

from docx import Document
from docx.shared import Pt, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_ORIENT

FNT = "Times New Roman"
SZ = 14
_ALIGN = {"center": WD_ALIGN_PARAGRAPH.CENTER, "left": WD_ALIGN_PARAGRAPH.LEFT,
          "right": WD_ALIGN_PARAGRAPH.RIGHT}


def _save_office(doc, compact: bool) -> bytes:
    if compact:
        paragraphs = list(doc.paragraphs)
        for table in doc.tables:
            paragraphs.extend(paragraph for row in table.rows for cell in row.cells
                              for paragraph in cell.paragraphs)
        for paragraph in paragraphs:
            for run in paragraph.runs:
                if run.font.size:
                    run.font.size = Pt(max(8, run.font.size.pt - 3))
    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()


def _cell(cell, text, bold=False, size=SZ, align="center"):
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = _ALIGN[align]
    run = p.add_run("" if text is None else str(text))
    run.font.name = FNT
    run.font.size = Pt(size)
    run.bold = bold


def _title(doc, text, size, bold=False, italic=False):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run(text)
    run.font.name = FNT
    run.font.size = Pt(size)
    run.bold = bold
    run.italic = italic


def _landscape(doc):
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, m, Cm(1.0))


def build_journal_docx(group: str, subject: str, lessons, rows, *, compact: bool = False) -> bytes:
    """rows — [{surname, name, records: {lesson_id→оценка}, average}]. Как в xlsx-версии."""
    doc = Document()
    _landscape(doc)
    _title(doc, "Журнал успеваемости", 16, bold=True)
    _title(doc, f"Группа {group}  ·  {subject}", SZ, bold=True)
    _title(doc, f"Выгружено {college_clock.stamp('%d.%m.%Y %H:%M')}  ·  "
                f"Технологический колледж ВСГУТУ", 12, italic=True)

    headers = ["Фамилия", "Имя"]
    keys = []
    for l in lessons:
        if l.type == "Экзамен":
            headers.append(f"Экзамен №{l.number} ({l.date}) {l.topic or ''}".strip())
            keys.append(l.id)
            if l.retake_date:
                headers.append(f"Пересдача ({l.retake_date})")
                keys.append(l.id + "_retake")
        else:
            headers.append(f"{l.type} №{l.number} ({l.date})")
            keys.append(l.id)
    headers.append("Средний балл")
    ncols = len(headers)

    table = doc.add_table(rows=1, cols=ncols)
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        _cell(hdr[i], h, bold=True)

    for s in rows:
        recs = s.get("records") or {}
        cells = table.add_row().cells
        _cell(cells[0], s.get("surname", ""), align="left")
        _cell(cells[1], s.get("name", ""), align="left")
        for j, k in enumerate(keys):
            val = recs.get(k, "")
            if not val and k.endswith("_retake"):
                base = (recs.get(k[: -len("_retake")], "") or "").strip()
                failed = base.startswith(("2", "Н")) or "Не зачтено" in base
                val = "" if failed else "—"
            _cell(cells[2 + j], val or "·")
        avg = round(float(s.get("average") or 0), 2)
        _cell(cells[ncols - 1], avg if avg > 0 else "—", bold=True)

    #Тот же расчёт, что в xlsx и на экране (`grading.group_average`); прежде здесь каждый
    #средний округлялся ДО сложения, и docx мог разойтись с xlsx в сотых.
    gavg = grading.group_average(float(s.get("average") or 0) for s in rows)
    p = doc.add_paragraph()
    r = p.add_run(f"Средний по группе: {gavg if gavg else '—'}")
    r.font.name = FNT
    r.bold = True
    r.font.size = Pt(SZ)

    return _save_office(doc, compact)


def build_vedomost_docx(group: str, subject: str, term: dict, form: str, rows,
                        teacher: str = "", *, compact: bool = False) -> bytes:
    """rows — [{surname, name, patronymic, grade}]. term — {year, semester}."""
    year = (term or {}).get("year", "")
    sem = (term or {}).get("semester", "")
    sem_txt = "осенний" if sem == 1 else ("весенний" if sem == 2 else str(sem))

    doc = Document()
    for m in ("left_margin", "right_margin"):
        setattr(doc.sections[0], m, Cm(1.8))
    _title(doc, "Технологический колледж ВСГУТУ", 12)
    _title(doc, "Экзаменационная ведомость" if (form or "").lower().startswith("экз")
           else "Зачётно-экзаменационная ведомость", 16, bold=True)
    _title(doc, f"Группа {group}  ·  {subject}", SZ, bold=True)
    _title(doc, f"{year}, {sem_txt} семестр" + (f"  ·  форма контроля: {form}" if form else ""),
           12, italic=True)
    doc.add_paragraph()

    headers = ["№", "Фамилия Имя Отчество", "Итоговая оценка", "Подпись"]
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        _cell(hdr[i], h, bold=True)

    for i, s in enumerate(rows):
        fio = " ".join(x for x in (s.get("surname", ""), s.get("name", ""),
                                   s.get("patronymic", "")) if x).strip()
        if s.get("patronymic") and s.get("name", "").endswith(s.get("patronymic", "")):
            fio = f"{s.get('surname','')} {s.get('name','')}".strip()
        cells = table.add_row().cells
        _cell(cells[0], i + 1)
        _cell(cells[1], fio, align="left")
        _cell(cells[2], (s.get("grade") or "").strip())
        _cell(cells[3], "")

    doc.add_paragraph()
    foot = doc.add_paragraph()
    run = foot.add_run(f"Дата: {college_clock.stamp('%d.%m.%Y')}"
                       f"          Преподаватель: {teacher or '____________'}")
    run.font.name = FNT
    run.font.size = Pt(SZ)

    return _save_office(doc, compact)


def build_schedule_docx(group: str, weeks: dict, pair_times=None, *, compact: bool = False) -> bytes:
    """Расписание группы в Word: по таблице на неделю, строки — пары, колонки — дни.

    Ориентация АЛЬБОМНАЯ: шесть дней плюс номер и время в книжную страницу не влезают
    без нечитаемого сжатия. Текст клетки собирается общей с xlsx функцией, чтобы две
    выгрузки одного расписания не отличались вёрсткой."""
    from .xlsx_export import schedule_cell_text, _week_pairs, _pair_time, _export_days, _WEEK_NAME

    doc = Document()
    _landscape(doc)
    _title(doc, f"Расписание занятий — {group}", SZ + 2, bold=True)
    _title(doc, f"Сформировано {college_clock.stamp('%d.%m.%Y')}", SZ - 2, italic=True)

    for wk in sorted((weeks or {}).keys(), key=lambda x: str(x)):
        days = (weeks or {}).get(wk) or {}
        export_days = _export_days(days)
        pairs = _week_pairs(days)
        if not pairs:
            continue
        try:
            wk_int = int(wk)
        except (TypeError, ValueError):
            wk_int = 0
        _title(doc, _WEEK_NAME.get(wk_int, f"Неделя {wk}"), SZ, bold=True)

        table = doc.add_table(rows=1, cols=2 + len(export_days))
        table.style = "Table Grid"
        for i, name in enumerate(["Пара", "Время"] + export_days):
            _cell(table.rows[0].cells[i], name, bold=True)

        for pair_no in pairs:
            time_text = _pair_time(days, pair_no, pair_times)

            cells = table.add_row().cells
            _cell(cells[0], str(pair_no))
            _cell(cells[1], time_text)
            for i, day in enumerate(export_days, start=2):
                found = [ls for ls in (days.get(day) or [])
                         if int(ls.get("pair_no") or 0) == pair_no]
                _cell(cells[i], "\n\n".join(schedule_cell_text(ls) for ls in found),
                      align="center")

        doc.add_paragraph("")

    return _save_office(doc, compact)
