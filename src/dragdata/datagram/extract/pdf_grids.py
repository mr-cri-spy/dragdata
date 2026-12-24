"""Grids drawn with lines on a PDF page, and the words in their cells.

Only pdfminer.six is needed. Packages that find tables for us bring an image library along, which DataGram has no use for.
"""
from __future__ import annotations

import io
from bisect import bisect_right
from collections.abc import Iterator
from typing import Any, NamedTuple

NEAR = 3.0  # points: lines this close are one line, and lines that end this close to each other meet
MAX_CROSSINGS = 4000  # of lines on one page: 100 rows of 40 columns


class Grid(NamedTuple):
    rows: list[list[str | None]]
    edges: list[int]  # the left and right sides of its columns


class TooManyLines(Exception):
    pass


Line = tuple[float, float, float]  # where it is, and from where to where it goes


def pages(data: bytes) -> Iterator[Any]:
    from pdfminer.converter import PDFPageAggregator
    from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
    from pdfminer.pdfpage import PDFPage

    fonts = PDFResourceManager()
    for page in PDFPage.get_pages(io.BytesIO(data), caching=False):
        def layout(page=page):
            device = PDFPageAggregator(fonts, laparams=None)
            PDFPageInterpreter(fonts, device).process_page(page)
            return device.get_result()
        yield layout


def drawn(item: Any, across: list[Line], down: list[Line], letters: list[Any]) -> None:
    from pdfminer.layout import LTChar, LTContainer, LTCurve, LTRect

    if isinstance(item, LTChar):
        letters.append(item)
    elif isinstance(item, LTContainer):
        for part in item:
            drawn(part, across, down, letters)
    elif isinstance(item, LTCurve) and (item.stroke or item.fill):
        x0, y0, x1, y1 = item.x0, -item.y1, item.x1, -item.y0  # y grows downwards from here on
        if y1 - y0 <= NEAR < x1 - x0:
            across.append(((y0 + y1) / 2, x0, x1))
        elif x1 - x0 <= NEAR < y1 - y0:
            down.append(((x0 + x1) / 2, y0, y1))
        elif isinstance(item, LTRect):
            across += [(y0, x0, x1), (y1, x0, x1)]
            down += [(x0, y0, y1), (x1, y0, y1)]
        else:
            for (ax, ay), (bx, by) in zip(item.pts, item.pts[1:]):
                if abs(ay - by) <= 1 < abs(ax - bx):
                    across.append((-(ay + by) / 2, min(ax, bx), max(ax, bx)))
                elif abs(ax - bx) <= 1 < abs(ay - by):
                    down.append(((ax + bx) / 2, -max(ay, by), -min(ay, by)))


def _whole(lines: list[Line]) -> list[Line]:
    """Lines drawn in pieces, or twice, as one."""
    lines = sorted(lines)
    out: list[Line] = []
    start = 0
    for i in range(1, len(lines) + 1):
        if i < len(lines) and lines[i][0] - lines[i - 1][0] <= NEAR:
            continue
        same, start = lines[start:i], i
        at = sum(x[0] for x in same) / len(same)
        a, b = None, 0.0
        for _, c, d in sorted(same, key=lambda x: x[1]):
            if a is None:
                a, b = c, d
            elif c - b <= NEAR:
                b = max(b, d)
            else:
                out.append((at, a, b))
                a, b = c, d
        if a is not None:
            out.append((at, a, b))
    return [x for x in out if x[2] - x[1] > NEAR]


def _find(parent: list[int], i: int) -> int:
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def _pieces(letters: list[Any]) -> list[list[Any]]:
    """Letters written one after the other, which belong to one cell also where they run over its side."""
    out: list[list[Any]] = []
    for c in letters:
        last = out[-1][-1] if out else None
        if (last is not None and abs(c.y0 - last.y0) <= 1 and -0.15 * c.height <= c.x0 - last.x1 <= 0.1 * c.height
                and not (c.get_text().isspace() and last.get_text().isspace())):
            out[-1].append(c)
        else:
            out.append([c])
    return out


def by_line(letters: list[Any]) -> list[list[Any]]:
    lines: list[list[Any]] = []
    for c in sorted(letters, key=lambda c: -(c.y0 + c.y1)):
        if lines and (lines[-1][0].y0 + lines[-1][0].y1 - c.y0 - c.y1) / 2 <= max(0.4 * c.height, 1):
            lines[-1].append(c)
        else:
            lines.append([c])
    return lines


def _words(letters: list[Any]) -> str | None:
    said = []
    for line in by_line(letters):
        text, last = "", None
        for c in sorted(line, key=lambda c: c.x0):
            if last is not None and c.get_text() == last.get_text() and c.x0 - last.x0 < 0.1 * c.height:
                continue  # bold, made by writing twice
            if last is not None and c.x0 - last.x1 > 0.2 * c.height:
                text += " "
            text += c.get_text()
            last = c
        said.append(text)
    return "\n".join(said) if any(s.strip() for s in said) else None


def grids(layout: Any) -> list[Grid]:
    across: list[Line] = []
    down: list[Line] = []
    letters: list[Any] = []
    for item in layout:
        drawn(item, across, down, letters)
    if len(across) + len(down) > 5 * MAX_CROSSINGS:
        raise TooManyLines
    across, down = _whole(across), _whole(down)
    if len({a[0] for a in across}) * len({d[0] for d in down}) > MAX_CROSSINGS or len(across) * len(down) > 100 * MAX_CROSSINGS:
        raise TooManyLines
    # Lines that meet belong to one grid.
    parent = list(range(len(across) + len(down)))
    for i, (y, x0, x1) in enumerate(across):
        for j, (x, y0, y1) in enumerate(down, start=len(across)):
            if x0 - NEAR <= x <= x1 + NEAR and y0 - NEAR <= y <= y1 + NEAR:
                parent[_find(parent, j)] = _find(parent, i)
    together: dict[int, tuple[list[Line], list[Line]]] = {}
    for i in range(len(parent)):
        both = together.setdefault(_find(parent, i), ([], []))
        if i < len(across):
            both[0].append(across[i])
        else:
            both[1].append(down[i - len(across)])
    pieces = _pieces(letters)
    found = [f for a, d in together.values() if len(a) > 1 and len(d) > 1 and (f := _grid(a, d, pieces))]
    return [g for _, g in sorted(found, key=lambda f: f[0])]


def _grid(across: list[Line], down: list[Line], pieces: list[list[Any]]) -> tuple[tuple[float, float], Grid] | None:
    xs, ys = sorted({d[0] for d in down}), sorted({a[0] for a in across})
    wide, high = len(xs) - 1, len(ys) - 1
    if wide < 1 or high < 1:
        return None
    left = [[False] * (wide + 1) for _ in range(high)]  # whether a line is drawn on the left of a box
    top = [[False] * wide for _ in range(high + 1)]
    for x, y0, y1 in down:
        c = xs.index(x)
        for r in range(high):
            left[r][c] = left[r][c] or y0 - NEAR <= ys[r] and ys[r + 1] <= y1 + NEAR
    for y, x0, x1 in across:
        r = ys.index(y)
        for c in range(wide):
            top[r][c] = top[r][c] or x0 - NEAR <= xs[c] and xs[c + 1] <= x1 + NEAR
    # Boxes without a line between them are one cell.
    parent = list(range(wide * high))
    for r in range(high):
        for c in range(wide):
            if c and not left[r][c]:
                parent[_find(parent, r * wide + c)] = _find(parent, r * wide + c - 1)
            if r and not top[r][c]:
                parent[_find(parent, r * wide + c)] = _find(parent, (r - 1) * wide + c)
    boxes: dict[int, list[tuple[int, int]]] = {}
    for i in range(wide * high):
        boxes.setdefault(_find(parent, i), []).append(divmod(i, wide))
    cell_of: dict[tuple[int, int], tuple[int, int]] = {}
    sides = set()
    for part in boxes.values():
        r0, r1 = min(r for r, _ in part), max(r for r, _ in part)
        c0, c1 = min(c for _, c in part), max(c for _, c in part)
        closed = (all(left[r][c0] and left[r][c1 + 1] for r in range(r0, r1 + 1))
                  and all(top[r0][c] and top[r1 + 1][c] for c in range(c0, c1 + 1)))
        if closed and len(part) == (r1 - r0 + 1) * (c1 - c0 + 1):
            cell_of.update(dict.fromkeys(part, (r0, c0)))
            sides |= {round(xs[c0]), round(xs[c1 + 1])}
    if not cell_of:
        return None
    inside: dict[tuple[int, int], list[Any]] = {}
    for piece in pieces:
        at = []
        for letter in piece:
            x, y = (letter.x0 + letter.x1) / 2, -(letter.y0 + letter.y1) / 2
            at.append(cell_of.get((bisect_right(ys, y) - 1, bisect_right(xs, x) - 1)))
        first = at[0]
        if first and piece[0].x0 - xs[first[1]] <= piece[0].height:
            cell: tuple[int, int] | None = first  # it starts at the left side of its cell
        else:
            cell = max(at, key=at.count)
        if cell:
            inside.setdefault(cell, []).extend(piece)
    cells = set(cell_of.values())
    if len(cells) < 2:
        return None  # a box
    rows, columns = sorted({r for r, _ in cells}), sorted({c for _, c in cells})
    said = {cell: _words(inside[cell]) for cell in inside}
    return (ys[0], xs[0]), Grid([[said.get((r, c)) for c in columns] for r in rows], sorted(sides))
