"""Tables on a PDF page that are lined up under their names, without drawn lines, as in many bank statements.

Nothing on the page says that this is a table, so a guess has to hold for every row: each value stands under one name, and at
least one column holds only numbers, or only dates. Otherwise nothing is read, and the caller can say so.
"""
from __future__ import annotations

from typing import Any, NamedTuple

from ..profiling import parse_date, parse_number, read_number
from .pdf_grids import Grid, by_line, drawn


class Part(NamedTuple):
    x0: float
    x1: float
    text: str


class Row(NamedTuple):
    y: float
    height: float
    parts: list[Part]


class Found(NamedTuple):
    grids: list[Grid]
    doubtful: int  # places that look like a table but do not hold for every row


def _is_number(text: str) -> bool:
    return any(n is not None for n in (parse_number(text), read_number(text, "dr_cr"), read_number(text, "percent")))


def _is_value(text: str) -> bool:
    return _is_number(text) or parse_date(text) is not None


def _rows(layout: Any) -> list[Row]:
    letters: list[Any] = []
    for item in layout:
        drawn(item, [], [], letters)
    out = []
    spaced = {id(b) for a, b in zip(letters, letters[1:]) if a.get_text().isspace()}  # letters after a written space
    for line in by_line([c for c in letters if not c.get_text().isspace()]):
        parts: list[Part] = []
        last = None
        for c in sorted(line, key=lambda c: c.x0):
            if last is not None and c.get_text() == last.get_text() and c.x0 - last.x0 < 0.1 * c.height:
                continue  # bold, made by writing twice
            gap = c.x0 - last.x1 if last is not None else 0
            if last is None or gap > (0.65 if id(c) in spaced else 0.4) * c.height:
                parts.append(Part(c.x0, c.x1, c.get_text()))
            else:
                p = parts[-1]
                parts[-1] = Part(p.x0, max(p.x1, c.x1), p.text + (" " if gap > 0.2 * c.height else "") + c.get_text())
            last = c
        out.append(Row(-(line[0].y0 + line[0].y1) / 2, max(c.height for c in line), parts))
    return out


def _place(parts: list[Part], columns: list[tuple[float, float]]) -> list[int] | None:
    """The column of each part, or None if one stands under two names, or two under one."""
    at = []
    for p in parts:
        under = [i for i, (a, b) in enumerate(columns) if p.x0 < b and a < p.x1]
        if not under:  # a number at the right side of a wide column whose name is at the left
            away = sorted((max(a - p.x1, p.x0 - b), i) for i, (a, b) in enumerate(columns))
            under = [away[0][1]] if len(away) == 1 or away[0][0] * 2 <= away[1][0] else []
        if len(under) != 1:
            return None
        at.append(under[0])
    return at if len(set(at)) == len(at) else None


def columns(layout: Any, known: list[int] | None = None, known_names: list[str] | None = None) -> Found:
    """``known`` holds the sides of the columns of a table that may go on from the page before, with or without its names."""
    lines = _rows(layout)
    found: list[Grid] = []
    doubtful = 0
    i = 0
    while i < len(lines):
        if len(lines[i].parts) < 2 or not any(_is_value(p.text) for p in lines[i].parts):
            i += 1
            continue
        # The first line with values. Its names are above it, on one line or more.
        top = i - 1
        while top >= 0 and len(lines[top].parts) < 3 and i - top < 4:
            top -= 1
        named = (top >= 0 and len(lines[top].parts) >= 3 and i - top < 4
                 and lines[i].y - lines[top].y <= 4 * (i - top) * lines[i].height
                 and not any(_is_value(p.text) for row in lines[top:i] for p in row.parts))
        if named:
            sides = [(p.x0, p.x1) for p in lines[top].parts]
            start = top + 1
        elif known and not found:
            sides = list(zip([float(x) for x in known[::2]], [float(x) for x in known[1::2]]))
            start = i
            while start and lines[start].y - lines[start - 1].y <= (
                    2.5 if all(any(abs(p.x0 - a) <= 2 for a, _ in sides[1:]) for p in lines[start - 1].parts) else 1.5
                    ) * lines[start].height:
                start -= 1  # the first line of a row, or the rest of the last one, may hold words only
        else:
            i += 1
            continue
        grid, end, ok = _read(lines, start, i, sides,
                               [p.text for p in lines[top].parts] if named else None, known_names if not found else None)
        if grid:
            found.append(grid)
        elif not ok:
            doubtful += 1
        i = max(end, i + 1)
    return Found(found, doubtful)


def _read(lines: list[Row], start: int, first: int, sides: list[tuple[float, float]],
          names: list[str] | None, same: list[str] | None) -> tuple[Grid | None, int, bool]:
    """The table whose values begin at line ``first``, the line after it, and False if it is likely a table that is not clear."""
    wide, known = len(sides), sides
    rows: list[list[str | None]] = []
    above = lines[start - 1].y if names else None
    widest = 0.0  # the most room between two lines so far
    n = start
    waiting: list[tuple[Row, list[int]]] = []  # lines of words only, which belong to the row before or after them
    last = 0.0
    clear = True

    def add(row: list[str | None], parts: list[Part], at: list[int], before: bool = False) -> None:
        for p, c in zip(parts, at):
            row[c] = p.text if not row[c] else f"{p.text} {row[c]}" if before else f"{row[c]} {p.text}"

    while n < len(lines):
        line = lines[n]
        room = line.y - above if above is not None else 0.0
        if n > first and room > max(1.6 * widest, 2.5 * line.height):
            break
        at = _place(line.parts, sides)
        if at and any(" " in p.text and all(map(_is_number, p.text.split())) for p in line.parts):
            at = None  # two amounts in one, so the columns are closer than they look
        if at is None:
            # A line over several columns ends the table, unless it is made like a row.
            clear = len(line.parts) < 2
            break
        grown = [(min(a, p.x0), max(b, p.x1)) if (p := next((p for p, c in zip(line.parts, at) if c == i), None)) else (a, b)
                 for i, (a, b) in enumerate(sides)]
        if any(a[1] >= b[0] for a, b in zip(grown, grown[1:])):
            clear = len(line.parts) < 3
            break
        values = any(_is_value(p.text) for p in line.parts)
        if values and n > first and rows and 0 not in at and all(rows[-1][c] and not _is_value(rows[-1][c] or "") for c in at):
            values = False  # the end of a text that was cut before a number, as in "BILL 26-27" and "1044"
        if n < first and names and names != same and room <= lines[n + 1].y - line.y:
            for p, c in zip(line.parts, at):
                names[c] += f" {p.text}"
        elif values or (n > first and len(line.parts) * 2 > wide):
            row: list[str | None] = [None] * wide
            add(row, line.parts, at)
            # Such lines go to the row before, unless they are clearly nearer to this one.
            if not rows and names in (None, same) and waiting and line.y - waiting[-1][0].y > 0.9 * line.height:
                rows.append([None] * wide)  # the rest of a row that began on the page before
                last = waiting[-1][0].y
            late = [w for w in waiting if not rows or w[0].y - last > 1.3 * (line.y - w[0].y)]
            for other, places in waiting[:len(waiting) - len(late)]:
                add(rows[-1], other.parts, places)
            for other, places in reversed(late):
                add(row, other.parts, places, before=True)
            waiting = []
            rows.append(row)
            last = line.y
        elif 0 in at and n >= first:
            clear = False  # a name broken over two lines, or a heading between the rows
            break
        else:
            waiting.append((line, at))
        sides = grown
        widest = max(widest, room)
        above = line.y
        n += 1
    for other, places in waiting:
        if rows:
            add(rows[-1], other.parts, places)
    full = [r for r in rows if sum(c is not None for c in r) * 2 >= wide]
    figures = any((said := [r[c] for r in rows if r[c]]) and len(said) * 4 >= len(rows) and all(_is_value(x) for x in said)
                  for c in range(wide))
    if not clear and _looks_like_rows(lines[n:n + 2]):
        return None, n, False
    if len(full) * 2 < len(rows) or not rows:
        return None, n, True
    if names and names != same and (len(rows) < 2 or not figures):
        return None, n, True
    if not clear:
        return None, n, False
    return Grid(([list(names)] if names else []) + rows, [round(x) for side in (sides if names else known) for x in side]), n, True


def _looks_like_rows(lines: list[Row]) -> bool:
    return len(lines) == 2 and all(len(x.parts) > 1 and any(_is_value(p.text) for p in x.parts) for x in lines)
