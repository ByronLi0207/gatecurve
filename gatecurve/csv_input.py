"""Read a job timing worksheet into the existing workflow model."""

import csv
import re
from pathlib import Path
from typing import Optional

from .core import Job, Workflow, _DependencyCycle, _JOB_ID, _MAX_DURATION_MS


_COLUMNS = ("id", "duration_s", "needs", "target")
_QUEUE_ALIASES = ("wait_s", "queue_seconds", "wait_seconds", "queue time (s)", "wait time (s)")
_NON_UTF8 = re.compile(r"[\udc80-\udcff]")
_SECONDS = re.compile(r"([+-]?)([0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.([0-9]+))?")
_DECIMAL_COMMA = str.maketrans(",.", ".,")
_TARGET = {"true": True, "false": False, "1": True, "0": False}


def _error(path, line, column, message):
    label = "unknown" if column is None else repr(column)
    return ValueError(f"{path}: line {line}, column {label}: {message}")


def _rows(stream, path, *, delimiter=","):
    reader = csv.reader(stream, delimiter=delimiter, strict=True, skipinitialspace=True)
    while True:
        line = reader.line_num + 1
        try:
            cells = next(reader)
        except StopIteration:
            return
        except csv.Error as exc:
            separators = "semicolons" if delimiter == ";" else "commas"
            raise _error(
                path, line, None,
                f"malformed CSV record ({exc}). Close quoted fields and put {separators} immediately after closing quotes.",
            ) from exc
        cells = [cell.strip() for cell in cells]
        if cells and cells != [""]:
            yield line, cells


def _check_encoding(path, line, cells, header=()):
    for index, cell in enumerate(cells):
        if not cell.isascii() and _NON_UTF8.search(cell):
            column = header[index] if index < len(header) else index + 1
            raise _error(path, line, column, "invalid UTF-8. Save the file as UTF-8 CSV.")


def _export_rows(path, rows, header, *, unnamed_tail=0):
    named_count = len(header)
    field_count = named_count + unnamed_tail
    for line, cells in rows:
        if not any(cells):
            continue
        _check_encoding(path, line, cells, header)
        if len(cells) < named_count:
            raise _error(path, line, header[len(cells)], "missing field. Include a field for each header.")
        if len(cells) > field_count:
            raise _error(path, line, field_count + 1, "unexpected field. Quote values containing commas.")
        for index, cell in enumerate(cells[named_count:], named_count + 1):
            if cell:
                raise _error(path, line, index, "this column has data but no header. Give it a name or clear its cells.")
        yield line, dict(zip(header, cells))


def _milliseconds(seconds, *, quantity="duration", decimal_comma=False):
    if not seconds:
        example = "1,250" if decimal_comma else "1.250"
        raise ValueError(f"missing {quantity}. Enter nonnegative seconds, for example {example}.")
    match = _SECONDS.fullmatch(seconds.translate(_DECIMAL_COMMA) if decimal_comma else seconds)
    if match is None:
        if decimal_comma:
            raise ValueError(
                f"invalid {quantity} {seconds!r}. Use a decimal comma and optional periods in groups of three "
                "for thousands, for example 1.250,5."
            )
        if "," in seconds:
            raise ValueError(
                f"invalid {quantity} {seconds!r}. Use a decimal point for decimals. "
                "For thousands, remove the commas or use one to three digits with no leading zero "
                "in the first group and three digits in each later group."
            )
        raise ValueError(
            "expected nonnegative decimal seconds with optional comma grouping. Enter a value such as 0.001."
        )
    sign, whole, fraction = match.groups()
    whole = whole.replace(",", "").lstrip("0")
    fraction = (fraction or "").rstrip("0")
    if len(fraction) > 3:
        example = "0,001" if decimal_comma else "0.001"
        raise ValueError(f"Round to whole milliseconds, for example {example} seconds.")
    # Check length before converting an out-of-range integer.
    max_seconds = _MAX_DURATION_MS // 1000
    displayed_max = f"{max_seconds:,}"
    if decimal_comma:
        displayed_max = displayed_max.translate(_DECIMAL_COMMA)
    limit = f"seconds must be between 0 and {displayed_max}"
    if len(whole) > len(str(max_seconds)):
        raise ValueError(limit)
    milliseconds = int(whole or "0") * 1000 + int(fraction.ljust(3, "0"))
    if sign == "-":
        milliseconds = -milliseconds
    if not 0 <= milliseconds <= _MAX_DURATION_MS:
        raise ValueError(limit)
    return milliseconds


def read_workflow_csv(
    path: Path, *, selected_columns: Optional[dict[str, str]] = None, decimal_comma: bool = False,
) -> Workflow:
    """Read job timings and optionally identify the header used for fixed wait time."""
    # Preserve invalid bytes until the CSV parser has located their fields.
    with path.open(encoding="utf-8-sig", errors="surrogateescape", newline="") as stream:
        rows = _rows(stream, path, delimiter=";" if decimal_comma else ",")
        header_line, original_header = next(rows, (1, []))
        _check_encoding(path, header_line, original_header)
        header = [cell.casefold() for cell in original_header]
        columns = {}
        for index, column in enumerate(header):
            if not column:
                raise _error(path, header_line, index + 1, "missing header name")
            if column in columns:
                raise _error(
                    path, header_line, original_header[index],
                    f"duplicate header at column {index + 1}. Rename or remove the duplicate header.",
                )
            columns[column] = index
        for column in _COLUMNS:
            if column not in columns:
                raise _error(path, header_line, column, "missing required header")
        queue_column = "queue_s" if "queue_s" in columns else ""
        if not queue_column:
            matches = [index for column, index in columns.items() if column in _QUEUE_ALIASES]
            if len(matches) > 1:
                locations = ", ".join(f"column {index + 1} ({original_header[index]!r})" for index in matches)
                raise _error(
                    path, header_line, original_header[matches[1]],
                    f"ambiguous queue headers at {locations}. "
                    "Keep one queue header or name the intended column 'queue_s'.",
                )
            if matches:
                queue_column = header[matches[0]]
        queue_header = original_header[columns[queue_column]] if queue_column else ""
        if selected_columns is not None and queue_column:
            selected_columns["queue_s"] = queue_header

        jobs = []
        lines_by_id = {}
        for line, cells in rows:
            if not any(cells):
                continue
            _check_encoding(path, line, cells, header)
            if len(cells) < len(header):
                missing = header[len(cells)]
                if missing == queue_column:
                    raise _error(path, line, queue_header, "missing field. Include an empty field for zero wait.")
                raise _error(path, line, missing, "missing field. Include a field for each header.")
            if len(cells) > len(header):
                separators = "semicolons" if decimal_comma else "commas"
                raise _error(path, line, len(header) + 1, f"unexpected field. Quote values containing {separators}.")
            row = dict(zip(header, cells))
            job_id = row["id"]
            if not _JOB_ID.fullmatch(job_id):
                raise _error(path, line, "id", f"invalid job ID {job_id!r}")
            if job_id in lines_by_id:
                raise _error(path, line, "id", f"duplicate job ID {job_id!r} (first on line {lines_by_id[job_id]})")
            try:
                duration_ms = _milliseconds(row["duration_s"], decimal_comma=decimal_comma)
            except ValueError as exc:
                raise _error(path, line, "duration_s", str(exc)) from exc
            queue_ms = 0
            if row.get(queue_column):
                try:
                    queue_ms = _milliseconds(row[queue_column], quantity="queue time", decimal_comma=decimal_comma)
                except ValueError as exc:
                    raise _error(path, line, queue_header, str(exc)) from exc
            needs = tuple(need.strip() for need in row["needs"].split(";")) if row["needs"] else ()
            if "" in needs:
                raise _error(path, line, "needs", "empty job ID between semicolons")
            if len(set(needs)) != len(needs):
                raise _error(path, line, "needs", "duplicate dependency")
            target = row["target"].casefold()
            if target not in _TARGET:
                raise _error(path, line, "target", "expected true, false, 1 or 0")
            jobs.append(Job(job_id, duration_ms, needs, _TARGET[target], queue_ms=queue_ms))
            lines_by_id[job_id] = line

    if not jobs:
        raise _error(path, header_line, "id", "expected at least one job after the header")
    for job in jobs:
        for need in job.needs:
            if need not in lines_by_id:
                raise _error(
                    path, lines_by_id[job.id], "needs",
                    f"job {job.id!r} lists unknown job ID {need!r}. Replace it with an existing ID, "
                    f"add a job row with ID {need!r}, or remove it from 'needs'.",
                )
    try:
        return Workflow(tuple(jobs))
    except _DependencyCycle as exc:
        raise _error(path, lines_by_id[exc.job_id], "needs", str(exc)) from exc
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
