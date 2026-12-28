"""Reads the teacher's PDF and Excel files, and writes the results. Student names stay in this file and never go anywhere else."""
import datetime
import re
import zipfile
from fractions import Fraction
from pathlib import Path

import openpyxl
import pypdfium2
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

GREEN, RED, AMBER = (PatternFill("solid", fgColor=colour) for colour in ("D9F2E3", "FADBD8", "FDEBC8"))
HEADING = PatternFill("solid", fgColor="E8EEFC")
QUESTION = re.compile(r"\s*(?:q|que|question|ans|answer)?\s*[.:]?\s*(\d{1,2})\s*[.:]?\s*", re.I)


class BadFile(Exception):
    """A file cannot be used, with a reason the teacher can act on."""


def read_pdf(path: Path) -> str:
    if not path.is_file():
        raise BadFile(f"there is no file {path}")
    try:
        with pypdfium2.PdfDocument(path.read_bytes()) as pdf:
            text = "\n".join(page.get_textpage().get_text_bounded() for page in pdf)
    except (OSError, pypdfium2.PdfiumError):
        raise BadFile(f"{path} cannot be read as a PDF. It may be damaged or need a password") from None
    if len(text.strip()) < 20:
        raise BadFile(f"{path} has no text in it. It is probably a scan or a photo, and I can only read typed PDFs")
    return text


def read_answers(path: Path) -> tuple[list[str], dict[int, list[str]]]:
    """Returns the names, and for each question number the students' answers in the same order."""
    try:
        sheet = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    except FileNotFoundError:
        raise BadFile(f"there is no file {path}") from None
    except (OSError, InvalidFileException, zipfile.BadZipFile, KeyError, ValueError):
        raise BadFile(f"{path} cannot be read. Save it as an Excel workbook (.xlsx)") from None
    rows = list(sheet.iter_rows())
    for top, row in enumerate(rows[:10]):
        name_at = next((at for at, cell in enumerate(row) if re.search(r"\bname\b", str(cell.value or ""), re.I)), None)
        columns = [(int(found[1]), at) for at, cell in enumerate(row) if cell.value is not None and (found := QUESTION.fullmatch(str(cell.value)))]
        if name_at is not None and columns:
            break
    else:
        raise BadFile(f"{path} needs a heading row with Name, Q1, Q2 and so on")
    if len({no for no, _ in columns}) != len(columns):
        raise BadFile(f"{path} has two columns for the same question")
    names, answers, dates = [], {no: [] for no, _ in columns}, []
    for row in rows[top + 1:]:
        name = str(row[name_at].value or "").strip()
        cells = [(no, row[at]) for no, at in columns]
        if not name:
            if any(cell.value is not None for _, cell in cells):
                raise BadFile(f"row {row[0].row} of {path} has answers but no name")
            continue
        names.append(name)
        for no, cell in cells:
            if isinstance(cell.value, (datetime.date, datetime.time)):
                dates.append(cell.coordinate)
            answers[no].append(_as_written(cell))
    if dates:
        raise BadFile(f"Excel turned these answers into dates: {', '.join(dates[:8])}. It does that when you type 1/8."
                      " Format the answer columns as Text, then type those answers again")
    if not names:
        raise BadFile(f"{path} has no students")
    return names, answers


def _as_written(cell) -> str:
    value = cell.value
    if value is None:
        return ""
    if isinstance(value, float):
        if "%" in cell.number_format:
            return f"{value * 100:g}%"
        if value.is_integer():
            return str(int(value))
        simple = Fraction(value).limit_denominator(1000)  # =1/3 arrives as 0.3333333333333333
        return str(simple) if len(repr(value)) > 10 and abs(float(simple) - value) < 1e-9 else repr(value)
    return " ".join(str(value).split())


def write_results(path: Path, names: list[str], task: dict) -> Path:
    """Four sheets. Colours are never the only sign, so it also works in black and white."""
    questions, sheets = task["questions"], task["sheets"]
    book = openpyxl.Workbook()
    marks = [sheet["total"] for sheet in sheets]
    results = [[name, s["total"], len(questions), s["total"] / len(questions), s["comment"]] for name, s in zip(names, sheets)]
    average = sum(marks) / len(marks)
    _fill(book.active, "Results", ["Name", "Marks", "Out of", "Percent", "Comment"],
          results + [["Class average", round(average, 1), len(questions), average / len(questions), ""]], [24, 10, 10, 10, 80], percent=4)

    marked = _fill(book.create_sheet(), "Marked answers", ["Name", *(f"Q{q['no']}" for q in questions)],
                   [[name, *(_shown(written, mark) for written, mark in zip(s["answers"], s["marks"]))] for name, s in zip(names, sheets)],
                   [24] + [18] * len(questions))
    for row, s in enumerate(sheets, 2):
        for column, mark in enumerate(s["marks"], 2):
            marked.cell(row, column).fill = {"right": GREEN, "wrong": RED}.get(mark, AMBER)

    right = [sum(s["right"][at] for s in sheets) for at in range(len(questions))]
    _fill(book.create_sheet(), "Questions", ["No", "Question", "Topic", "Answer", "Students right", "Percent", "Revise?"],
          [[q["no"], q["text"], q["topic"], q["final_answer"], n, n / len(sheets), "Yes" if n * 2 < len(sheets) else ""] for q, n in zip(questions, right)],
          [6, 70, 24, 12, 16, 10, 10], percent=6)

    _fill(book.create_sheet(), "Answer key check", ["No", "Your key", "Solved again", "Used for marking", "Result"],
          [[q["no"], q["teacher_key"], q["solved"], q["final_answer"], "The same" if _plain(q["teacher_key"]) == _plain(q["solved"]) else "Different, please look at this one"] for q in questions],
          [6, 14, 14, 18, 44])
    for attempt in range(1, 20):
        target = path if attempt == 1 else path.with_stem(f"{path.stem}-{attempt}")
        try:
            book.save(target)
            return target
        except PermissionError:  # Probably open in Excel. The results must not be lost for that.
            continue
    raise BadFile(f"I cannot write to {path}")


def _shown(written: str, mark: str) -> str:
    if not written.strip():
        return "no answer ✗"
    return written + {"right": " ✓", "wrong": " ✗"}.get(mark, " ✗ (please check, not readable)")


def _plain(answer: str) -> str:
    return re.sub(r"\s+", "", str(answer)).lower()


def _fill(sheet, title: str, heading: list[str], rows: list[list], widths: list[int], percent: int = 0):
    sheet.title = title
    for at, row in enumerate([heading, *rows], 1):
        for column, value in enumerate(row, 1):
            cell = sheet.cell(at, column, value)
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if isinstance(value, str):
                cell.data_type = "s"  # An answer such as =1+1 must stay text and never run as a formula.
            if at == 1:
                cell.font, cell.fill = Font(bold=True), HEADING
            elif column == percent:
                cell.number_format = "0%"
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = "B2"
    return sheet
