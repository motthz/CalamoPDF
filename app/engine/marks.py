"""What goes with the words of a page without being text: the line under or through them (Word,
the browsers and LibreOffice draw it as a thin rectangle) and the area of a link. When the
words are moved, written again or deleted, these follow them."""
import difflib
import re
from types import SimpleNamespace

import pymupdf as fitz

from . import pages as PG

NO_TEXT = dict(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
               text=fitz.PDF_REDACT_TEXT_NONE)


def _shown(page, r):
    return fitz.Rect(r) * page.rotation_matrix if page.rotation else fitz.Rect(r)


def _chars(page, flags):
    """{box of a line: [(x0, x1, origin) of its characters]}, displayed coordinates."""
    out, m = {}, page.rotation_matrix
    for b in PG.text(page, "rawdict", flags)["blocks"]:
        for l in b.get("lines", []):
            boxes = [(fitz.Rect(c["bbox"]) * m, (fitz.Point(c["origin"]) * m).x) for s in l["spans"] if s.get("alpha", 255) > 0 for c in s["chars"]]
            out[tuple(round(v, 1) for v in _shown(page, l["bbox"]))] = [(r.x0, r.x1, x) for r, x in boxes]
    return out


def places(page, lines, flags):
    """For every line (Session._line_list) the (x0, x1, origin) of its characters, None when unknown."""
    chars, out = _chars(page, flags), []
    for l in lines:
        if "at" in l:
            out.append(l["at"])
            continue
        xs = []
        for part in l["parts"]:                     # a justified row: its words, with a space between
            if xs and len(xs) < len(l["text"]) and l["text"][len(xs)] == " ":
                xs.append((xs[-1][1], part.x0, xs[-1][1]))
            xs += chars.get(tuple(round(v, 1) for v in part), [])
        out.append(xs if len(xs) == len(l["text"]) else None)
    return out


def _annots(page):
    """The annotations of the page as a list of references, and where the list is kept."""
    doc = page.parent
    kind, val = doc.xref_get_key(page.xref, "Annots")
    if kind == "xref":
        at = int(val.split()[0])
        return re.findall(r"\d+ 0 R", doc.xref_object(at)), at
    return (re.findall(r"\d+ 0 R", val), None) if kind == "array" else ([], None)


def _plain(page):
    """Is the list made of references only? (An annotation written inside it is left alone.)"""
    kind, val = page.parent.xref_get_key(page.xref, "Annots")
    return "<<" not in (page.parent.xref_object(int(val.split()[0])) if kind == "xref" else val)


def _set_annots(page, refs, at):
    val = "[" + " ".join(refs) + "]"
    if at:
        page.parent.update_object(at, val)
    else:
        page.parent.xref_set_key(page.xref, "Annots", val)


def hide_links(page):
    """Take the links off the page for a while: what show_links needs to put them back."""
    if not _plain(page):
        return []
    refs, at = _annots(page)
    links = [r for r in refs if page.parent.xref_get_key(int(r.split()[0]), "Subtype")[1] == "/Link"]
    if links:
        _set_annots(page, [r for r in refs if r not in links], at)
    return links


def show_links(page, links):
    refs, at = _annots(page)
    _set_annots(page, refs + [r for r in links if r not in refs], at)


def links_in(page, box):
    """The links wholly inside a box (displayed coordinates), as marks for place()."""
    box = fitz.Rect(box) + (-2, -2, 2, 2)
    return [{"kind": "link", "rect": fitz.Rect(l["from"]), "d": l} for l in page.get_links()
            if l.get("xref") and fitz.Rect(l["from"]) in box]


def _steps(a, b):
    """How the words a became b, as difflib says it: keeping the most words, spaces count little."""
    n, m = len(a), len(b)
    if n * m > 4e5:
        return difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if n * m < 4e6 else [("replace", 0, n, 0, m)]
    worth = [len(w) + 9 if w[0].isalnum() else 1 if w.isspace() else 5 for w in a]
    best = [[0] * (m + 1) for _ in range(n + 1)]                 # of what follows
    for i in range(n - 1, -1, -1):
        w, v, row, below = a[i], worth[i], best[i], best[i + 1]
        for j in range(m - 1, -1, -1):
            row[j] = max(row[j + 1], below[j], below[j + 1] + v if w == b[j] else 0)
    same, i, j = [], 0, 0
    while i < n and j < m:
        if a[i] == b[j] and best[i][j] == best[i + 1][j + 1] + worth[i]:
            same.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    out, i, j = [], 0, 0
    for x, y in same + [(n, m)]:
        if x > i or y > j:
            out.append(("replace", i, x, j, y))
        if x < n:
            if out and out[-1][0] == "equal" and out[-1][2] == x:
                out[-1] = ("equal", out[-1][1], x + 1, out[-1][3], y + 1)
            else:
                out.append(("equal", x, x + 1, y, y + 1))
        i, j = x + 1, y + 1
    return out


class Trace:
    """What became of each character of a text when it was changed, also in several places at
    once. styles(old): the look of the new ones. at(a, b): where that stretch is now."""

    def __init__(self, old, new):
        self.old, self.new = old, new
        p = 0
        while p < min(len(old), len(new)) and old[p] == new[p]:
            p += 1
        q = 0
        while q < min(len(old), len(new)) - p and old[-1 - q] == new[-1 - q]:
            q += 1
        self.head, self.tail = p, q
        cut = lambda t: re.findall(r"\w+|\s|[^\w\s]", t)     # noqa: E731
        # whole words: from the start of the one where the change begins
        while p and old[p - 1].isalnum():
            p -= 1
        while q and old[len(old) - q].isalnum():
            q -= 1
        a, b = cut(old[p:len(old) - q]), cut(new[p:len(new) - q])
        self.origin, self.swaps = list(range(p)), []
        i = p
        for kind, a0, a1, b0, b1 in _steps(a, b):
            was, now = "".join(a[a0:a1]), "".join(b[b0:b1])
            if kind == "equal":
                self.origin += range(i, i + len(was))
            else:
                h = 0
                while h < min(len(was), len(now)) and was[h] == now[h]:
                    h += 1
                t = 0
                while t < min(len(was), len(now)) - h and was[-1 - t] == now[-1 - t]:
                    t += 1
                self.origin += range(i, i + h)
                self.swaps.append((i + h, i + len(was) - t, len(self.origin), len(self.origin) + len(now) - h - t))
                self.origin += [None] * (len(now) - h - t)
                self.origin += range(i + len(was) - t, i + len(was))
            i += len(was)
        self.origin += range(i, len(old))
        for k, (i0, i1, j0, j1) in enumerate(self.swaps):
            # " word" added after a bold one is "word " before the next: it is not bold too
            if i0 == i1 and j1 > j0 and new[j0] == " " and j1 < len(new) and new[j1] == " " and i0 < len(old) and old[i0] == " ":
                self.origin[j0], self.origin[j1] = i0, None
                self.swaps[k] = (i0 + 1, i0 + 1, j0 + 1, j1 + 1)

    def styles(self, looks):
        out = [None if o is None else looks[o] for o in self.origin]
        alike = lambda x, y: x is y or all(x.get(k) == y.get(k) for k in ("font", "size", "color", "flags"))      # noqa: E731
        for i0, i1, j0, j1 in self.swaps:
            if i0 == 0 or i0 < len(looks) and (self.old[i0 - 1] == "\n" or self.old[i0 - 1] == " " and i1 > i0):
                near = looks[i0]                        # a word in place of another, or the start of a line
            elif i0 == i1 and 1 < i0 < len(looks) and self.old[i0 - 1] == " " and self.old[i0 - 2] != " " and self.old[i0] != " ":
                # a word added between two that look different: as most of the text
                u, v = looks[i0 - 2], looks[i0]
                near = u if alike(u, v) else max(looks, key=lambda x: sum(alike(x, y) for y in looks))
            else:
                near = looks[i0 - 1]
            out[j0:j1] = [near] * (j1 - j0)
        return out

    def at(self, a, b):
        now = [j for j, o in enumerate(self.origin) if o is not None and a <= o < b]
        now += [j for i0, i1, j0, j1 in self.swaps if i0 < i1 and i0 < b and a < i1 and (a <= i0 or i1 <= b) for j in (j0, j1 - 1) if j1 > j0]
        if not now:
            return 0, 0
        # a word made longer is still all of the stretch
        lo, hi, old, new = min(now), max(now) + 1, self.old, self.new
        while (b >= len(old) or not old[b].isalnum()) and hi < len(new) and new[hi - 1].isalnum() and new[hi].isalnum():
            hi += 1
        while (a == 0 or not old[a - 1].isalnum()) and lo > 0 and new[lo].isalnum() and new[lo - 1].isalnum():
            lo -= 1
        return lo, hi


def _painted(page):
    """The strips of the highlights, underlines and strikes put as comments: (xref, place in the
    comment, box on the screen)."""
    out, m = [], PG.ctm(page)
    for x, kind, _ in page.annot_xrefs():
        if kind in (fitz.PDF_ANNOT_HIGHLIGHT, fitz.PDF_ANNOT_UNDERLINE, fitz.PDF_ANNOT_SQUIGGLY, fitz.PDF_ANNOT_STRIKE_OUT):
            v = [float(n) for n in re.findall(r"-?\d*\.?\d+", page.parent.xref_get_key(x, "QuadPoints")[1])]
            for k in range(len(v) // 8):
                pts = [fitz.Point(v[i], v[i + 1]) * m for i in range(k * 8, k * 8 + 8, 2)]
                out.append((x, k, fitz.Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))))
    return out


def _paint(page, todo):
    """The highlights that follow their words; one left with none goes, if it says nothing."""
    doc, m = page.parent, ~PG.ctm(page)
    strips = _painted(page)
    for x in dict.fromkeys(q["x"] for q, _ in todo):
        old = [(k, r) for y, k, r in strips if y == x]
        goes = {q["q"]: to for q, to in todo if q["x"] == x}
        new = [r for k, was in old for r in goes.get(k, [was])]
        a = next(a for a in page.annots() if a.xref == x)
        if not new:
            if not (a.info.get("content") or "").strip():
                page.delete_annot(a)
            continue
        step = {(round(n.x0 - o.x0, 1), round(n.y0 - o.y0, 1), round(n.width - o.width, 1), round(n.height - o.height, 1)) for n, (_, o) in zip(new, old)}
        if len(new) == len(old) and len(step) == 1 and next(iter(step))[2:] == (0, 0):
            PG.shift(page, [x], new[0].x0 - old[0][1].x0, new[0].y0 - old[0][1].y0)     # its look too
            continue
        pts = [fitz.Point(p) * m for r in new for p in (r.tl, r.tr, r.bl, r.br)]
        doc.xref_set_key(x, "QuadPoints", "[" + " ".join("%.3f %.3f" % (p.x, p.y) for p in pts) + "]")
        whole = fitz.Rect(new[0])
        for r in new:
            whole |= r
        doc.xref_set_key(x, "Rect", _pdf_rect(page, whole))
        a.update()


def _strokes(page, d):
    """The flat lines a drawing is made of, on the screen, the ones that go on in each other as
    one: the line under "the site" may be three, one for each piece of the text. None when there
    is something else in it."""
    if not (d.get("fill") or d.get("color")) or len(d["items"]) > 300:
        return None
    if len(d["items"]) == 4 and d.get("fill") and all(i[0] == "l" for i in d["items"]):
        return [_shown(page, d["rect"])]              # on a turned page a rectangle comes as its four sides
    out = []
    for i in d["items"]:
        if i[0] not in ("l", "re", "qu"):
            return None
        r = _shown(page, fitz.Rect(i[1], i[2]).normalize() if i[0] == "l" else i[1] if i[0] == "re" else i[1].rect)
        if r.height > 4:
            return None
        if out and abs(out[-1].y0 - r.y0) < 0.3 and abs(out[-1].y1 - r.y1) < 0.3 and -0.6 < r.x0 - out[-1].x1 < 0.6:
            out[-1] |= r
            out[-1].x1 = max(out[-1].x1, r.x1)
        else:
            out.append(fitz.Rect(r))
    return out


def _bands(page):
    """The coloured strips drawn on the page (Word and the browsers draw a highlighter so),
    the ones of one colour that touch as one: [(box on the screen, their boxes, colour)]."""
    out = []
    for d in PG.drawings(page):
        its, fill = d["items"], d.get("fill")
        if not fill or min(fill) > 0.98 or (d.get("fill_opacity") or 1) < 0.05 or len(its) > 40:
            continue
        if len(its) == 4 and all(i[0] == "l" for i in its):
            boxes = [d["rect"]]
        elif all(i[0] in ("re", "qu") for i in its):
            boxes = [i[1] if i[0] == "re" else i[1].rect for i in its]
        else:
            continue
        for b in boxes:
            r = _shown(page, b)
            if not 3 < r.height < 80:
                continue
            near = next((o for o in out if o[2] == fill and abs(o[0].y0 - r.y0) < 1 and abs(o[0].y1 - r.y1) < 1
                         and r.x0 < o[0].x1 + 1 and r.x1 > o[0].x0 - 1), None)
            if near:
                near[0].include_rect(r)
                near[1].append(r)
            else:
                out.append((fitz.Rect(r), [r], fill))
    return out


def _barcodes(drawn):
    """The bars of a barcode (which of the drawings they are): not the sides of the cells around it."""
    bars, out = {}, set()
    for k, d in enumerate(drawn):
        r, items = d["rect"], d["items"]
        if d.get("fill") and 8 < r.height < 150 and (r.width < 9 or len(items) > 19 and all(
                i[0] == "re" and i[1].width < 9 and abs(i[1].y0 - r.y0) < 0.5 and abs(i[1].y1 - r.y1) < 0.5 for i in items)):
            bars.setdefault((round(r.y0), round(r.y1)), []).append((r.x0, r.x1, k, len(items) if r.width >= 9 else 1))
    for row in bars.values():
        row.sort()
        run = []
        for b in [*row, None]:
            if run and (b is None or b[0] - run[-1][1] > 9):
                if sum(q[3] for q in run) > 19:
                    out |= {q[2] for q in run}
                run = []
            run.append(b)
    return out


def tables(page):
    """The tables of a page (pages.table_page) as find_tables() gives them. The colour behind
    single words is no cell, and cells with a border each, close to each other (as browsers draw
    them), are one table."""
    drawn = list(page.get_drawings())
    fills = [(k, fitz.Rect(d["rect"]), d["fill"]) for k, d in enumerate(drawn) if d.get("type") == "f" and d.get("fill")
             and d["rect"].width > 3 and d["rect"].height > 3 and (len(d["items"]) == 1 or len(d["items"]) == 4)]
    # the colour of the paper of a web page, laid first: its sides are not those of a table
    less = {k for k, r, _ in fills[:1] if k < 2 and abs(r) > abs(page.rect) * 0.6}
    if 1 < len(fills) < 800:
        words = [fitz.Rect(w[:4]) for w in page.get_text("words")]
        hugs = []
        for k, r, fill in fills:
            on = [w for w in words if w.y0 < (r.y0 + r.y1) / 2 < w.y1 and w.x1 > r.x0 + 0.5 and w.x0 < r.x1 - 0.5]
            high = max((w.height for w in on), default=0)
            hugs.append(bool(on) and r.height < high * 1.4 and abs(min(w.x0 for w in on) - r.x0) < high * 0.35 and abs(max(w.x1 for w in on) - r.x1) < high * 0.35)
        for (k, r, fill), hug in zip(fills, hugs):
            if any(q[0] != k and q[2] == fill and abs(q[1]) > abs(r) * 1.05 and r in q[1] + (-0.5, -0.5, 0.5, 0.5) for q in fills):
                less.add(k)
            elif hug and not any(not h and q[2] == fill and abs(q[1].y0 - r.y0) < 1 and abs(q[1].y1 - r.y1) < 1 for q, h in zip(fills, hugs)):
                less.add(k)
    less |= _barcodes(drawn)
    # nor the boxes to tick in the cells: their sides are not the ones of the cells
    small = [(k, d["rect"]) for k, d in enumerate(drawn) if 4 < d["rect"].width < 15 and abs(d["rect"].width - d["rect"].height) < 1]
    if len(small) < 400:
        less |= {k for k, r in small if any(i[0] == "c" for i in drawn[k]["items"])
                 or not any(q != r and abs(q.width - r.width) < 1 and q.intersects(r + (-2, -2, 2, 2)) and not (abs(q.x0 - r.x0) < 2 and abs(q.y0 - r.y0) < 2) for _, q in small)}
    more = _stripes(page, [q for q in fills if q[0] not in less], drawn)
    feet, dots = _dotted_feet(drawn)
    if len(dots) > 200:                             # (hundreds of little squares: seconds for find_tables)
        less |= dots
        more += feet
    kw = {"paths": [d for k, d in enumerate(drawn) if k not in less] + more} if less or more else {}

    def odd(found):
        """Slivers for cells, or tables one beside the other as cells are?"""
        if any(c and (c[2] - c[0] < 5 or c[3] - c[1] < 5) for t in found for row in t.rows for c in row.cells):
            return True
        boxes = [fitz.Rect(t.bbox) for t in found]
        return any(a.x0 - 5 < b.x1 and b.x0 - 5 < a.x1 and a.y0 - 5 < b.y1 and b.y0 - 5 < a.y1 for k, a in enumerate(boxes) for b in boxes[k + 1:])
    found = page.find_tables(**kw).tables
    if odd(found):
        for snap in (4.5, 6):
            again = page.find_tables(snap_tolerance=snap, **kw).tables
            if again and not odd(again):
                found = again
                break
    drawn += feet
    known = [_total_under(page, _notes_across(page, _entries(page, _columns_again(page, _heads_over(page, _rows_whole(page, _true_sides(page, _outer_sides(page, _rows_under(page, _cells_of_lines(page, t, drawn), drawn, found)))))))), found)
             for t in map(_without_tab, found) if _closed(t, drawn + more) and not _apart(t) and not _plotted(page, t, drawn) and not _stuck_on(page, t, drawn) and not _framed(page, t)]
    more_ = [_names_in_boxes(page, t) for t in _ruled(page, drawn, known)]
    if known and more:                              # (a table with a line under each row, of which only some coloured rows were found)
        for t in _ruled(page, drawn, []):
            box = fitz.Rect(t.bbox) + (-3, -3, 3, 3)
            part = [q for q in known if box.contains(fitz.Rect(q.bbox))]
            if part and t.col_count > 2 and all(q.col_count == t.col_count for q in part) and sum(q.row_count for q in part) < t.row_count - 1 \
                    and not any(fitz.Rect(q.bbox).intersects(box) and not any(q is p for p in part) for q in known):
                known = [q for q in known if not any(q is p for p in part)]
                more_ = [q for q in more_ if not box.intersects(q.bbox)] + [_names_in_boxes(page, t)]
    return sorted(known + more_, key=lambda t: (t.bbox[1], t.bbox[0])) if more_ else known


def _without_tab(t):
    """A box that touches the table from above or from below (the points of an exercise), its sides at no column, is no row of it."""
    rows = list(t.rows)
    for k in (0, -1):
        if len(rows) < 3:
            break
        own = [c for c in rows[k].cells if c]
        edges = [x for row in rows if row is not rows[k] for c in row.cells if c for x in (c[0], c[2])]
        if len(own) == 1 and edges and any(all(abs(x - e) > 2 for e in edges) for x in (own[0][0], own[0][2])):
            rows.remove(rows[k])
    if len(rows) == len(t.rows):
        return t
    used = [n for n in range(max(len(r.cells) for r in rows)) if any(len(r.cells) > n and r.cells[n] for r in rows)]
    rows = [SimpleNamespace(cells=[r.cells[n] if n < len(r.cells) else None for n in used]) for r in rows]
    cells = [c for r in rows for c in r.cells if c]
    return SimpleNamespace(bbox=(min(c[0] for c in cells), min(c[1] for c in cells), max(c[2] for c in cells), max(c[3] for c in cells)),
                           rows=rows, row_count=len(rows), col_count=len(used))


def _dotted_feet(drawn):
    """The dotted lines under the cells, many little squares each, as one drawing a cell: where two cells meet two squares touch.
    Gives them, and which drawings (their numbers) are those squares."""
    rows, out, used = {}, [], set()
    for k, d in enumerate(drawn):
        r = d["rect"]
        if d.get("fill") and 0.3 < r.height < 2.4 and -0.4 < r.width - r.height < max(0.4, r.height * 1.1):
            rows.setdefault((round(r.y0, 1), d["fill"]), []).append((r, k))
    for (_, color), dots in rows.items():
        dots.sort(key=lambda q: q[0].x0)
        run = []
        for r, k in dots + [(None, None)]:
            if r and (not run or r.height * 0.3 < r.x0 - run[-1][0].x1 < r.height * 3):
                run.append((r, k))
                continue
            if len(run) > 6:
                used |= {n for _, n in run}
                box = fitz.Rect(run[0][0].x0, run[0][0].y0, run[-1][0].x1, run[0][0].y1)
                out.append({"type": "f", "fill": color, "color": None, "rect": box, "items": [("re", box, 1)], "closePath": True, "width": None})
            run = [(r, k)] if r else []
    return out, used


def _plotted(page, t, drawn):
    """Is this the grid of a chart, with its line or its points drawn on it?"""
    box = fitz.Rect(t.bbox)
    inside = [d for d in drawn if d["rect"] in box + (-1, -1, 1, 1)]
    for d in inside:
        ends = [(i[1], i[-1]) for i in d["items"] if i[0] in ("l", "c")]
        if d["type"] == "s" and len(ends) == len(d["items"]) > 1 and d["rect"].width > box.width * 0.4 and all(abs(a[1] - b[0]) < 0.5 for a, b in zip(ends, ends[1:])) \
                and sum(min(abs(a.x - b.x), abs(a.y - b.y)) > 0.7 for a, b in ends) > len(ends) * 0.6:
            return True
    points = [d for d in inside if d.get("fill") and 1.5 < d["rect"].width < 12 and 1.5 < d["rect"].height < 12]
    return len(points) > 2 and len({(round(d["rect"].x0), round(d["rect"].y0)) for d in points}) > 2 and not page.get_text("text", clip=box + (2, 2, -2, -2)).strip()


def _framed(page, t):
    """Are these the cards of a catalogue, one under the other, each with the ground of its picture set in from the side: one
    column of texts, and only slivers without a word at its two sides?"""
    rows = [[c for c in r.cells if c] for r in t.rows]
    if t.col_count != 3 or len(rows) < 3:
        return False
    slim = [c for r in rows for c in r if c[2] - c[0] < 14]
    if len(slim) < 2 or any(sum(c[2] - c[0] >= 14 for c in r) != 1 for r in rows) or sum(len(r) > 1 for r in rows) > len(rows) * 0.5:
        return False
    return not any(c[0] < (w[0] + w[2]) / 2 < c[2] and c[1] < (w[1] + w[3]) / 2 < c[3] for w in page.get_text("words") for c in slim)


def _stuck_on(page, t, drawn):
    """Is this only a coloured label over the corner of the ground of a picture (the discount in a leaflet)?"""
    box = fitz.Rect(t.bbox) + (-3, -3, 3, 3)
    near = [d for d in drawn if d["rect"].intersects(box) and max(d["rect"].width, d["rect"].height) > 5]
    grounds = [d["rect"] for d in near if d.get("fill") and d["type"] == "f" and len(d["items"]) == 1 and d["items"][0][0] == "re" and d["rect"] in box and min(d["rect"].width, d["rect"].height) > 5]
    big = max(grounds, key=abs, default=None)
    if not big or any(d["type"] != "f" and d["rect"] in box and abs(d["rect"]) > abs(big) * 0.3 for d in near):
        return False
    out = [r for r in grounds if r.intersects(big) and r not in big + (-0.5, -0.5, 0.5, 0.5) and abs(r) < abs(big) * 0.35]
    words = [fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for w in page.get_text("words") if fitz.Rect(w[:4]).intersects(t.bbox)]
    return len(out) == 1 and all(p in out[0] for p in words)


def _apart(t):
    """Is it not a table, but some pictures and coloured boxes in rows, with white between them (the goods of a price list)?"""
    pairs = [q[0] - p[2] for row in t.rows for p, q in zip(row.cells, row.cells[1:]) if p and q]
    return len(pairs) > 1 and sum(gap > 9 for gap in pairs) > len(pairs) / 2


def _closed(t, drawn):
    """Is something drawn along the sides of this table? The corner between a picture and a coloured
    notice under it looks like a cell, but nothing is there on two of its sides."""
    x0, y0, x1, y1 = t.bbox
    along = {"top": [], "foot": [], "left": [], "right": []}
    for d in drawn:
        r = d["rect"]
        if r.x1 < x0 - 4 or r.x0 > x1 + 4 or r.y1 < y0 - 4 or r.y0 > y1 + 4:
            continue
        parts = [fitz.Rect(i[1], i[2]).normalize() if i[0] == "l" else r for i in d["items"] if i[0] in ("l", "re", "qu")] if len(d["items"]) < 60 else [r]
        for q in parts or [r]:
            for side, v in (("top", y0), ("foot", y1)):
                if min(abs(q.y0 - v), abs(q.y1 - v)) < 4:
                    along[side].append((q.x0, q.x1))
            for side, v in (("left", x0), ("right", x1)):
                if min(abs(q.x0 - v), abs(q.x1 - v)) < 4:
                    along[side].append((q.y0, q.y1))

    def share(side, a, b):
        done, at = 0.0, a
        for p, q in sorted(along[side]):
            p, q = max(p, at), min(q, b)
            if q > p:
                done, at = done + q - p, q
        return done / max(b - a, 1)
    return not (min(share("top", x0, x1), share("foot", x0, x1)) < 0.6 and min(share("left", y0, y1), share("right", y0, y1)) < 0.6)


def _stripes(page, fills, drawn):
    """The rows left white in a table with a coloured row and one without: drawings like those of the
    rows beside them, for find_tables(). (No lines there: only the coloured rows would be found, each alone.)"""
    rows = {}
    for k, r, fill in fills:
        if r.height > 9 and r.width > 14:
            rows.setdefault((round(r.y0), round(r.y1)), []).append((k, r, fill))
    rows = sorted((v for v in rows.values() if len(v) > 1), key=lambda v: v[0][1].y0)
    same = lambda a, b, any_ink=False: len(a) == len(b) and all((any_ink or p[2] == q[2]) and abs(p[1].x0 - q[1].x0) < 1 and abs(p[1].x1 - q[1].x1) < 1        # noqa: E731
                                                 for p, q in zip(sorted(a, key=lambda c: c[1].x0), sorted(b, key=lambda c: c[1].x0)))
    out, words = [], None
    thin = [d["rect"] for d in drawn if d["rect"].height < 3 and d["rect"].width > 14]

    def lined(a, y):
        """Is there a line drawn at this height, as long as the row a?"""
        x0, x1 = min(c[1].x0 for c in a), max(c[1].x1 for c in a)
        on = sorted((r for r in thin if abs((r.y0 + r.y1) / 2 - y) < 1.5 and r.x0 > x0 - 2 and r.x1 < x1 + 2), key=lambda r: r.x0)
        return bool(on) and on[0].x0 < x0 + 2 and max(r.x1 for r in on) > x1 - 2 and all(q.x0 - p.x1 < 2 for p, q in zip(on, on[1:]))
    # (rows of more colours, each with a meaning, among white ones, all with a line under them: of one table)
    kin = lambda a, b: same(a, b) or len(a) > 2 and same(a, b, True) and all(lined(a, y) for y in (a[0][1].y1, b[0][1].y0, b[0][1].y1))        # noqa: E731
    for n, (a, b) in enumerate(zip(rows, rows[1:])):
        top, low, high = a[0][1].y1, b[0][1].y0, a[0][1].height
        words = words or [fitz.Rect(w[:4]) for w in page.get_text("words")]
        if not kin(a, b):                           # the first row, white, between the header and the first coloured one
            tall = len(b) > 3                       # (some lines in one of its cells: only where the columns are sure)
            if n or not same(a, b, True) or not 0.7 < (low - top) / b[0][1].height < (2.6 if tall else 1.4) or sum(
                    any(c[1].x0 - 1 < w.x0 and w.x1 < c[1].x1 + 1 and top - 1 < w.y0 and w.y1 < low + 1 for w in words) for c in b) < 2:
                continue
            a = b
        elif not high * 0.5 < low - top < max(high * 3.2, 60):
            continue
        between, step = [(top, low)], low - top if a is not b else min(low - top, b[0][1].height * 1.4)
        # (more white rows, each with its line: the last one is as high as one of them)
        step = min([step] + [r.y1 - top for r in thin if top + 6 < r.y0 < low - 6 and lined(a, (r.y0 + r.y1) / 2)])
        after = rows[n + 2] if n + 2 < len(rows) else None
        if not (after and kin(b, after)):           # the last row, if it is white
            end = b[0][1].y1
            foot = [w for w in words if end - 1 < w.y0 and w.y1 < end + step * 1.1 and a[0][1].x0 < w.x1 and w.x0 < max(c[1].x1 for c in a)]
            line = sorted((w for w in foot if w.y0 < min(q.y0 for q in foot) + 3), key=lambda w: w.x0)
            steps = [v.x0 - w.x1 for w, v in zip(line, line[1:]) if any(w.x1 - 1 < c[1].x0 < v.x0 + 1 for c in b)]
            # (the words of a sentence under the table are near to each other)
            if sum(any(c[1].x0 - 1 < w.x0 and w.x1 < c[1].x1 + 1 for w in foot) for c in b) > 1 and max(steps, default=0) > line[0].height * 0.6:
                # down to the line drawn under it, if there is one
                line = min((d["rect"].y1 for d in drawn if d["rect"].height < 3 and end + 6 < d["rect"].y1 < end + step * 1.1 + 2
                            and (d["rect"].width > (max(c[1].x1 for c in a) - a[0][1].x0) * 0.9 or lined(a, (d["rect"].y0 + d["rect"].y1) / 2))), default=None)
                between.append((end, line or end + step))
        for y0, y1 in between:
            if any(abs(r.y0 - y0) < 1.5 and abs(r.y1 - y1) < 1.5 and any(abs(r.x0 - c[1].x0) < 1 for c in a) for _, r, _ in fills):
                continue                            # (a row with a colour of its own: a form, with the name beside one wide cell)
            row = []
            for k, r, _ in sorted(a, key=lambda c: c[1].x0):
                box = fitz.Rect(r.x0, y0, r.x1, y1)
                if row and any(y0 < (w.y0 + w.y1) / 2 < y1 and w.x0 < r.x0 - 2 and w.x1 > r.x0 + 2 for w in words):
                    row[-1][1].x1 = r.x1            # (a word across two cells: they are one)
                else:
                    row.append((k, box))
            for k, box in row:
                out.append(dict(drawn[k], rect=box, items=[("re", box, 1)]))
    # bands of some rows each (a risk and, under it, what is done about it): the white ones between them, and the last
    bands = []
    for row in rows:
        if bands and abs(row[0][1].y0 - bands[-1][-1][0][1].y1) < 1.5 and row[0][2] == bands[-1][-1][0][2] and all(c[2] == row[0][2] for c in row):
            bands[-1].append(row)
        else:
            bands.append([row])
    alike = lambda a, b: len(a) == len(b) > 1 and len({len(r) for r in a}) > 1 and all(same(p, q) for p, q in zip(a, b))       # noqa: E731
    for n, a in enumerate(bands):
        after = bands[n + 1] if n + 1 < len(bands) else None
        before = bands[n - 1] if n else None
        top, tall = a[-1][0][1].y1, a[-1][0][1].y1 - a[0][0][1].y0
        if after and alike(a, after):
            low = after[0][0][1].y0
        elif before and alike(before, a):
            low = top + tall
        else:
            continue
        if not tall * 0.6 < low - top < tall * 2:
            continue
        words = words or [fitz.Rect(w[:4]) for w in page.get_text("words")]
        own = [w for w in words if top < (w.y0 + w.y1) / 2 < low and a[0][0][1].x0 - 1 < w.x0 and w.x1 < max(c[1].x1 for c in a[0]) + 1]
        feet = [top + (r[0][1].y1 - a[0][0][1].y0) for r in a[:-1]] + [low]
        if any(w.y0 + w.height * 0.3 < y < w.y1 - w.height * 0.3 for w in own for y in feet) or not all(any(p < (w.y0 + w.y1) / 2 < q for w in own) for p, q in zip([top, *feet], feet)) \
                or sum(any(c[1].x0 - 1 < w.x0 and w.x1 < c[1].x1 + 1 and w.y1 < feet[0] + 1 for w in own) for c in a[0]) < 2:
            continue
        for row, p, q in zip(a, [top, *feet], feet):
            for k, r, _ in row:
                box = fitz.Rect(r.x0, p, r.x1, q)
                out.append(dict(drawn[k], rect=box, items=[("re", box, 1)]))
    # the first row, if it is white and the names of the columns over it have only a line under them
    if len(rows) > 1 and kin(rows[0], rows[1]):
        first = sorted(rows[0], key=lambda c: c[1].x0)
        x0, top, x1, high = first[0][1].x0, first[0][1].y0, first[-1][1].x1, first[0][1].height
        lines = {}
        for d in drawn:
            r = d["rect"]
            if r.height < 3 and x0 - 1.5 < r.x0 and r.x1 < x1 + 1.5 and high * 0.7 < top - r.y1 < high * 1.4:
                lines.setdefault(round(r.y1), []).append(r)
        y = max((min(r.y1 for r in rs) for rs in lines.values() if sum(r.width for r in rs) > (x1 - x0) * 0.95
                 and all(q.x0 - p.x1 < 2 for p, q in zip(sorted(rs, key=lambda r: r.x0), sorted(rs, key=lambda r: r.x0)[1:]))), default=None)       # (not the feet of some cards over the table)
        words = words or [fitz.Rect(w[:4]) for w in page.get_text("words")]
        if y and sum(any(c[1].x0 - 1 < w.x0 and w.x1 < c[1].x1 + 1 and y - 1 < w.y0 and w.y1 < top + 1 for w in words) for c in first) > 1:
            for k, r, _ in first:
                box = fitz.Rect(r.x0, y, r.x1, top)
                out.append(dict(drawn[k], rect=box, items=[("re", box, 1)]))
    return out


def _with_wide(cols, words, top, low):
    """The cells of a row of a table with these columns: where words go on from a column to the next they are one cell."""
    out = []
    for k, (a, b) in enumerate(cols):
        on = k and (any(w[0] < a - 2 and w[2] > a + 2 for w in words) or any(
            w[2] <= a + 2 and v[0] >= a - 2 and abs(w[3] - v[3]) < 1 and 0 < v[0] - w[2] < (w[3] - w[1]) * 0.27 for w in words for v in words))
        if on:
            first = max(n for n, c in enumerate(out) if c)
            out[first] = (*out[first][:2], b, low)
        out.append(None if on else (a, top, b, low))
    return out


def _rows_under(page, t, drawn, found=()):
    """A table where only the header has its cells coloured, and each row under it just a line at its foot
    (as style sheets draw them, a piece for each cell): those rows are of the table too. So are the
    coloured ones all of one cell (the name of a group of rows). found: all the tables of the page."""
    x0, _, x1, y = t.bbox
    head = list(t.rows)
    # (the first of a ranking have a colour in one column alone, and the rest of their row is written beside it)
    while len(head) > 1 and sum(map(bool, head[-1].cells)) * 2 < len(head[-1].cells) and not all(c is None or abs(c[2] - c[0] - x1 + x0) < 2 for c in head[-1].cells):
        top, low = min(c[1] for c in head[-1].cells if c), max(c[3] for c in head[-1].cells if c)
        if any(c and c[3] > top + 2 for row in head[:-1] for c in row.cells) or not any(
                top < (w[1] + w[3]) / 2 < low and x0 < w[0] < x1 and not any(c and c[0] < (w[0] + w[2]) / 2 < c[2] for c in head[-1].cells) for w in page.get_text("words")):
            break
        head.pop()
    known = head[:]
    y = max(c[3] for row in known for c in row.cells if c)
    whole = lambda c: c and abs(c[0] - x0) < 1.5 and abs(c[2] - x1) < 1.5       # noqa: E731
    while len(head) > 1 and any(whole(c) for c in head[-1].cells):
        head.pop()
    last, end = head[-1].cells, max(c[3] for c in head[-1].cells if c)
    # the columns: of the last row of the header, with what goes down to it from above
    cols = sorted({(round(c[0], 1), round(c[2], 1)) for row in head for c in row.cells if c and abs(c[3] - end) < 1.5})
    if len(cols) < 2 or abs(cols[0][0] - x0) > 1.5 or abs(cols[-1][1] - x1) > 1.5 or any(abs(a[1] - b[0]) > 1.5 for a, b in zip(cols, cols[1:])) or len(last) != len(cols):
        return t
    feet = {}
    for d in drawn:
        r = d["rect"]
        if r.y0 > y + 6 and r.height < 1.6 and x0 - 1.5 < r.x0 and r.x1 < x1 + 1.5 and r.width > 5:
            feet.setdefault(round(r.y0 * 2), []).append(r)
    steps = []
    for _, rs in sorted(feet.items()):
        if all(any(abs(r.x0 - a) < 1.5 and abs(r.x1 - b) < 1.5 for r in rs) for a, b in cols):
            steps.append(min(r.y0 for r in rs))
    words = [w for w in page.get_text("words") if w[4].strip()]
    rows, top = known[:], y
    groups = [d["rect"] for d in drawn if d.get("fill") and whole(d["rect"]) and d["rect"].height > 6]
    inked = [d["rect"] for d in drawn if d.get("fill") and d["rect"].height > 6]
    others = [o.bbox[1] for o in found if o is not t and len(o.rows) > 1 and o.bbox[0] < x1 and o.bbox[2] > x0]
    for low in steps:
        if any(top - 2 < v < low + 2 for v in others):      # (the line is the upper side of the next table, or beyond it)
            break
        for r in groups:                            # (the name of a group, without a line of its own under it)
            if abs(r.y0 - top) < 2 and top + 8 < r.y1 < low - 8 and any(top < (w[1] + w[3]) / 2 < r.y1 for w in words):
                rows.append(SimpleNamespace(cells=[(x0, top, x1, r.y1)] + [None] * (len(cols) - 1)))
                top = r.y1
                break
        own = [w for w in words if top < (w[1] + w[3]) / 2 < low and x0 < (w[0] + w[2]) / 2 < x1]
        one = any(abs(r.y0 - top) < 2 and abs(r.y1 - low) < 2 for r in groups)
        cells = [(x0, top, x1, low)] + [None] * (len(cols) - 1) if one else _with_wide(cols, own, top, low)
        if sum(any(top + 6 < r.y0 < low - 6 and abs(r.x0 - a) < 1.5 and abs(r.x1 - b) < 1.5 for r in inked) for a, b in cols) > 1:
            break                                   # (the header of another table, made like this one)
        if not own or low - top > max(90, 8 * (own[0][3] - own[0][1])) or not one and sum(map(bool, cells)) < 2 \
                or min(w[1] for w in own) - top > 3 * (own[0][3] - own[0][1]):
            break
        rows.append(SimpleNamespace(cells=cells))
        top = low
    if len(rows) > len(known):                      # the totals, often without a line under them
        tall = max(c[3] - c[1] for c in rows[-1].cells if c)
        own = [w for w in words if top < (w[1] + w[3]) / 2 < top + tall * 1.2 and x0 - 1 < (w[0] + w[2]) / 2 < x1 + 1]
        own = [w for w in own if w[1] < min(q[3] for q in own) - 1]
        on = [[w for w in own if a - 1 < w[0] and w[2] < b + 1] for a, b in cols]
        foot = max((w[3] for w in own), default=top) + max(min(min((w[1] for w in own), default=top) - top, 5), 1)
        if on[0] and on[-1] and _TOTAL.match(on[0][0][4]) and sum(map(len, on)) == len(own) and _set_alike(on, rows[len(known):], words) and not any(top + 2 < v < foot for v in others):
            rows.append(SimpleNamespace(cells=[(a, top, b, foot) for a, b in cols]))
            top = foot
    if len(rows) == len(known) or len(rows) < len(t.rows):
        return t
    return SimpleNamespace(bbox=(x0, t.bbox[1], x1, top), rows=rows, row_count=len(rows), col_count=t.col_count)


def _set_alike(on, rows, words):
    """Are these words (a list for each column) set as those in the rows of a table: from the same side, or in the middle?"""
    alike, ends = 0, lambda some: (min(w[0] for w in some), max(w[2] for w in some))      # noqa: E731
    for k, some in enumerate(on):
        cells = [row.cells[k] for row in rows if row.cells[k]]
        under = [u for u in ([w for w in words if c[0] - 1 < w[0] and w[2] < c[2] + 1 and c[1] < (w[1] + w[3]) / 2 < c[3]] for c in cells) if u]
        if some:
            a, b = ends(some)
            under = under or [[c] for c in cells]   # (circles to tick)
            alike += sum(min(abs(p - a), abs(q - b), abs(p + q - a - b) / 2) < 3.5 for p, q in map(ends, under)) >= len(under) * 0.5
    return alike >= sum(map(bool, on)) * 0.7


_TOTAL = re.compile(r"(?i)(sub-?)?total[ei]?\b|saldo|somma|importo")


def _lines_apart(words, each):
    """Where the rows written between two lines of a table end, the lines being only under its head and at its foot: a
    line of words is a row when most of the columns have something on it."""
    rows = []
    for w in sorted(words, key=lambda w: w[3]):
        if rows and w[3] - rows[-1][0][3] < (w[3] - w[1]) * 0.4:
            rows[-1].append(w)
        else:
            rows.append([w])
    if len(rows) < 2:
        return []
    many = [sum(map(bool, each(row))) for row in rows]
    first = [bool(each(row)[0]) for row in rows]
    total = [n > 1 and f and each(row)[-1] and _TOTAL.match(each(row)[0][0][4]) for n, f, row in zip(many, first, rows)]          # (its name and its amount only)
    full = [f and (n >= max(2, max(many) * 0.6) or bool(t)) for n, f, t in zip(many, first, total)]
    if sum(full) < 2 or not full[0] and many[0] > 1:
        return []
    out = []
    for k, (p, q) in enumerate(zip(rows, rows[1:]), start=1):
        high = q[0][3] - q[0][1]
        if full[k] or many[k] == 1 and first[k] and q[0][3] - p[0][3] > high * 1.5:      # (the name of a group of rows)
            out.append((max(w[3] for w in p) + min(w[1] for w in q)) / 2)
        elif many[k] > 1 and not first[k]:
            return []
    return out


def _full_between(words, cuts, top, low):
    """Are there only rows of cells between two far lines of a table (a balance sheet, with a line just over its totals)?"""
    rows = {}
    for w in words:
        if top < (w[1] + w[3]) / 2 < low and w[2] > cuts[0] and w[0] < cuts[-1]:
            rows.setdefault(round(w[3]), []).append(w)
    if len(rows) < 3 or low - top > 600:
        return False
    ends = [top, *sorted(rows), low]
    full = [{k for k, (a, b) in enumerate(zip(cuts, cuts[1:])) for w in row if a - 1 < w[0] and w[2] < b + 1} for row in rows.values()]
    return max(b - a for a, b in zip(ends, ends[1:])) < 30 and all(all(any(a - 1 < w[0] and w[2] < b + 1 for a, b in zip(cuts, cuts[1:])) for w in row) for row in rows.values()) \
        and sum(len(f) > 1 for f in full) > len(full) * 0.7


def _ruled(page, drawn, found):
    """The tables that have only a line under each row, as many style sheets draw them: a piece for each cell, that says
    where the columns are. found: the tables that are known already."""
    pieces = []
    turn = page.rotation_matrix
    for r, d in ((r, d) for d in drawn
                 for r in ([(fitz.Rect(i[1]) * turn).normalize() for i in d["items"]] if len(d["items"]) > 1 and all(i[0] == "re" for i in d["items"]) else [d["rect"]])):
        color = d.get("fill") or d.get("color")
        if color and min(color) < 0.97 and r.height < 3 and r.width > 5 and not any(r.x0 < t.bbox[2] + 3 and r.x1 > t.bbox[0] - 3 and t.bbox[1] - 4 < r.y0 < t.bbox[3] + 4 for t in found):
            pieces.append((r.y1, r.x0, r.x1))
    if not 6 <= len(pieces) < 3000:
        return []
    pieces.sort(key=lambda p: (round(p[0] * 2), p[1]))
    lines = []                                      # [foot, where the pieces begin and end]
    for y, a, b in pieces:
        last = lines[-1] if lines else None
        if last and abs(last[0] - y) < 0.8 and abs(last[1][-1] - a) < 0.8:
            last[1].append(b)
        elif not last or abs(last[0] - y) >= 0.8 or a > last[1][-1]:
            lines.append([y, [a, b]])
    alike = lambda l: sum(len(q[1]) == len(l[1]) and max(abs(a - b) for a, b in zip(q[1], l[1])) < 1.5 for q in lines)        # noqa: E731
    begins = set()                                  # (where another table begins)
    for l in [l for l in lines if len(l[1]) == 3 and sum(l[0] < q[0] < l[0] + 120 and len(q[1]) == 3 and max(abs(a - b) for a, b in zip(q[1], l[1])) < 1.5 for q in lines) > 1]:
        # (three rows of a name and its value, under a coloured strip with their title: the first begins at the foot of it)
        roof = [d["rect"].y1 for d in drawn if d.get("fill") and len(d["items"]) == 1 and 12 < d["rect"].height < 40 and abs(d["rect"].x0 - l[1][0]) < 1.5 and abs(d["rect"].x1 - l[1][-1]) < 1.5
                and 10 < l[0] - d["rect"].y1 < 60]
        if roof and not any(max(roof) - 2 < q[0] < l[0] - 1 for q in lines):
            lines.append([max(roof), list(l[1])])
            begins.add(max(roof))
            lines.sort(key=lambda q: q[0])
    lines = [l for l in lines if len(l[1]) > 3 or len(l[1]) == 3 and alike(l) > 3]      # (two columns: only where the lines are many)
    words = [w for w in page.get_text("words") if w[4].strip()]
    if lines:                                       # (the circles and the boxes to tick, drawn, are what is in their cells)
        from .looks import drawn_bullets
        words += [(*(r * page.derotation_matrix), sign, -1 - k, 0, 0) for k, (r, sign) in enumerate(drawn_bullets(page)) if sign in "○●☐☑" and r.width > 6]
    shades = [d["rect"] for d in drawn if d.get("fill") and len(d["items"]) == 1 and min(d["fill"]) < 0.99 and 8 < d["rect"].height < 40]
    out = []
    while lines:
        first = lines.pop(0)
        cuts, levels = first[1], [first[0]]
        for l in list(lines):
            if len(l[1]) == len(cuts) and max(abs(p - q) for p, q in zip(l[1], cuts)) < 1.5:
                if l[0] in begins or l[0] - levels[-1] > 130 and not _full_between(words, cuts, levels[-1], l[0]) or l[0] - levels[-1] < 5:
                    break
                levels.append(l[0])
                lines.remove(l)
        cols, x0, x1 = list(zip(cuts, cuts[1:])), cuts[0], cuts[-1]
        inside = lambda top, low: [w for w in words if top < (w[1] + w[3]) / 2 < low and x0 - 1 < (w[0] + w[2]) / 2 < x1 + 1]       # noqa: E731
        each = lambda own: [[w for w in own if a - 1 < w[0] and w[2] < b + 1] for a, b in cols]           # noqa: E731
        rows, alone = [], []                        # (alone: the notes under the last row, that count if a whole row follows)
        for top, low in zip(levels, levels[1:]):
            own = inside(top, low)
            if not own and rows and low - top > 9:  # (a row still to be written)
                rows.append(SimpleNamespace(cells=[(a, top, b, low) for a, b in cols]))
                continue
            cells = _with_wide(cols, own, top, low) if own else []
            if sum(any(c and c[0] - 1 < (w[0] + w[2]) / 2 < c[2] + 1 for w in own) for c in cells) < (2 if len(cols) > 1 else 1):
                # (or the name of the first part, on its colour, before all the rows)
                named = own and not rows and len(cols) > 2 and any(r.x0 < x0 + 2 and r.x1 > x1 - 2 and abs(r.y0 - top) < 2 and abs(r.y1 - low) < 2 for r in shades)
                if (rows or named) and not alone and len({w[5:7] for w in own}) == 1 and low - top < 3 * (own[0][3] - own[0][1]):
                    alone.append(SimpleNamespace(cells=cells))
                    continue
                break
            rows, alone = rows + alone, []
            steps = _lines_apart(own, each)
            # (the coloured strip with the name of a group of rows, over the first of them, without a line between them)
            strips = [y for r in shades if r.x0 < x0 + 2 and r.x1 > x1 - 2 and top - 2 < r.y0 and r.y1 < low + 2 for y in (r.y0, r.y1) if top + 7 < y < low - 7]
            for y in strips:
                if all(abs(y - s) > 6 for s in steps) and not any(w[1] + 1 < y < w[3] - 1 for w in own):
                    steps = sorted([*steps, y])
            rows += [SimpleNamespace(cells=_with_wide(cols, [w for w in own if a < (w[1] + w[3]) / 2 < b], a, b)) for a, b in zip([top, *steps], [*steps, low])]
        if not rows or len(cols) == 2 and len(rows) < 3:
            continue
        tall = max(min(levels[1] - levels[0], 60), 14)
        roof = [d["rect"].y1 for d in drawn if d["rect"].height < 6 and d["rect"].x0 < x0 + 3 and d["rect"].x1 > x1 - 3 and d["rect"].y1 < levels[0] - 5]      # (a line between them and a title)
        near = [w for w in inside(max([levels[0] - max(tall * 1.5, 30), *roof]), levels[0])]
        head = []                                   # the names over the columns: the rows of words nearest to the first line
        for w in sorted(near, key=lambda w: -w[3]):
            if head and min(q[1] for q in head) - w[3] > (w[3] - w[1]) * 0.35:
                break
            level = sorted(q for q in near if abs(q[3] - w[3]) < 1)
            if head and w[3] < min(q[1] for q in head) + max((w[3] - w[1]) * 0.35, 1) and sum(map(bool, each(head))) > 1:
                phrase = all(q[0] - p[2] < (w[3] - w[1]) * 0.5 for p, q in zip(level, level[1:]))
                across = phrase and sum(map(len, each(level))) < len(level) and sum(map(len, each(head))) == len(head)
                if across or w[3] - w[1] > max(q[3] - q[1] for q in head) * 1.1 and (phrase or sum(map(bool, each(level))) < 2):
                    break                           # (the title of the table, close to its first row)
            head.append(w)
        on = each(head)
        if head and levels[0] - max(w[3] for w in head) < tall * 0.7 and sum(map(len, on)) == len(head) and sum(map(bool, on)) > max(len(cols) * 0.5, 1) and _set_alike(on, rows, words):
            top = min(w[1] for w in head) - max(min(levels[0] - max(w[3] for w in head), 5), 1)
            rows.insert(0, SimpleNamespace(cells=[(a, top, b, levels[0]) for a, b in cols]))
            if any(w[5] < 0 for w in head):         # (that was a row of circles to tick: over it, what each of them says)
                over = [w for w in inside(top - 24, top) if not any(w[0] < q[2] and w[2] > q[0] and q[1] < (w[1] + w[3]) / 2 < q[3] for q in head)]
                over = [w for w in over if w[3] > max(q[3] for q in over) - 2]
                on = each(over)
                if over and sum(map(len, on)) == len(over) and sum(map(bool, on)) > max(len(cols) * 0.5, 1):
                    rows.insert(0, SimpleNamespace(cells=[(a, min(w[1] for w in over) - 1, b, top) for a, b in cols]))
        low = max(c[3] for c in rows[-1].cells if c)
        if low == levels[-1]:                       # the last row, often without a line
            walls = [y for d in drawn for y in (d["rect"].y0, d["rect"].y1) if low + 5 < y < low + tall and d["rect"].x0 < x0 + 3 and d["rect"].x1 > x1 - 3]
            end = min(walls, default=low + tall)    # (the frame around it, or a line across the page)
            own = [w for w in inside(low, end) if w[3] < end + 2]
            on = each(own)
            total = len(cols) > 1 and on[0] and on[-1] and _TOTAL.match(on[0][0][4])
            if sum(map(len, on)) == len(own) and (total or sum(map(bool, on)) > max(len(cols) * 0.6, 1)) and _set_alike(on, rows, words):
                foot = max(w[3] for w in own) + max(min(min(w[1] for w in own) - low, 5), 1)
                rows.append(SimpleNamespace(cells=[(a, low, b, foot) for a, b in cols]))
                low = foot
        if len(rows) > 1:
            out.append(SimpleNamespace(bbox=(x0, rows[0].cells[0][1], x1, low), rows=rows, row_count=len(rows), col_count=len(cols), ruled=True))
    return out


def _cells_of_lines(page, t, drawn):
    """A table whose coloured rows (the names of its parts) have fewer cells than the others: these have a line under them,
    drawn cell by cell, and where its pieces meet there is a side of a cell."""
    box = fitz.Rect(t.bbox)
    lines = {}
    for r in (d["rect"] for d in drawn if d["type"] == "f" and d["rect"].height < 2 and d["rect"].width > 14):
        if r.x0 > box.x0 - 2 and r.x1 < box.x1 + 2 and box.y0 - 2 < r.y0 < box.y1 + 2:
            lines.setdefault(round(r.y0), []).append(r)
    ends = lambda y: sorted({round(q.x0, 1) for k in (-1, 0, 1) for q in lines.get(round(y) + k, [])})        # noqa: E731
    own = sorted({round(c[0], 1) for row in t.rows for c in row.cells if c})
    counts = {}
    for rs in lines.values():
        rs.sort(key=lambda r: r.x0)
        if len(rs) > 2 and abs(rs[0].x0 - box.x0) < 2 and abs(rs[-1].x1 - box.x1) < 2 and all(abs(q.x0 - p.x1) < 1 for p, q in zip(rs, rs[1:])):
            at = tuple(round(r.x0, 1) for r in rs)
            counts[at] = counts.get(at, 0) + 1
    grid = max(counts, key=lambda k: (counts[k], len(k)), default=())
    if len(grid) <= len(own) or counts[grid] < 3 or any(min(abs(x - q) for q in grid) > 1.5 for x in own) or len(t.rows) < 4:
        return t
    words = page.get_text("words")
    fills = [d["rect"] for d in drawn if d["type"] == "f" and d["rect"].height > 6 and d["rect"].width > 6]
    rows, much = [], 0
    for row in t.rows:
        cells = [None] * len(grid)
        for c in row.cells:
            if not c:
                continue
            first = min(range(len(grid)), key=lambda k: abs(grid[k] - c[0]))
            inner = [k for k in range(first + 1, len(grid)) if grid[k] < c[2] - 3]
            sides = [c[0], *(grid[k] for k in inner), c[2]]
            on = [w for w in words if c[0] - 1 < (w[0] + w[2]) / 2 < c[2] + 1 and c[1] < (w[1] + w[3]) / 2 < c[3]]
            said = [any(a <= (w[0] + w[2]) / 2 < b for w in on) for a, b in zip(sides, sides[1:])]
            edges = [ends(c[1]), ends(c[3])]
            broken = [all(any(abs(x - grid[k]) < 1 for x in e) for k in inner) for e in edges]
            if inner and (all(broken) and sum(said) > 1 or any(broken) and all(said)) and not any(w[0] < grid[k] - 0.5 and w[2] > grid[k] + 0.5 for w in on for k in inner) \
                    and not any(r.x0 < grid[k] - 3 and r.x1 > grid[k] + 3 and c[1] < (r.y0 + r.y1) / 2 < c[3] and r.width < box.width - 3 for r in fills for k in inner):
                much += 1
                for k, a, b in zip([first, *inner], sides, sides[1:]):
                    cells[k] = (a, c[1], b, c[3])
            else:
                cells[first] = c
        rows.append(SimpleNamespace(cells=cells))
    return SimpleNamespace(bbox=t.bbox, rows=rows, row_count=t.row_count, col_count=len(grid)) if much > 2 else t


def _total_under(page, t, found):
    """The total of a table, in the row under its last line, with no line under it: "Total to pay" over some columns, and the
    sum under those of the last one."""
    rows = [[c for c in row.cells if c] for row in t.rows]
    n = max((len(row.cells) for row in t.rows), default=0)
    if len(rows) < 3 or n < 3 or not rows[-1] or len(t.rows[-1].cells) != n or not t.rows[-1].cells[0] or not t.rows[-1].cells[-1]:
        return t
    x0, _, x1, top = t.bbox
    side = t.rows[-1].cells[-1][0]
    words = sorted((w for w in page.get_text("words") if w[4].strip()), key=lambda w: w[0])
    tall = max(c[3] - c[1] for c in rows[-1])
    own = [w for w in words if top < (w[1] + w[3]) / 2 < top + tall * 1.1 and x0 - 1 < w[0] and w[2] < x1 + 1]
    name, much = [w for w in own if w[2] < side + 1], [w for w in own if w[0] > side - 1]
    if not name or not much or len(name) + len(much) != len(own) or not _TOTAL.match(name[0][4]) or not re.search(r"\d", much[-1][4]) or max(w[1] for w in own) > min(w[3] for w in own) - 2 \
            or any(q[0] - p[2] > (p[3] - p[1]) * 1.2 for p, q in zip(name, name[1:])):
        return t
    foot = max(w[3] for w in own) + max(min(min(w[1] for w in own) - top, 5), 1)
    ends = [max((w[2] for w in words if c[0] - 1 < w[0] and w[2] < c[2] + 1 and c[1] < (w[1] + w[3]) / 2 < c[3]), default=None) for c in (row.cells[-1] for row in t.rows if row.cells[-1])]
    if sum(e is not None and abs(e - much[-1][2]) < 2 for e in ends) < 2 or any(o is not t and o.bbox[1] < foot and o.bbox[3] > top + 2 and o.bbox[0] < x1 and o.bbox[2] > x0 for o in found):
        return t
    cells = [(x0, top, side, foot)] + [None] * (n - 2) + [(side, top, x1, foot)]
    return SimpleNamespace(bbox=(x0, t.bbox[1], x1, foot), rows=[*t.rows, SimpleNamespace(cells=cells)], row_count=len(t.rows) + 1, col_count=n)


def _names_in_boxes(page, t):
    """A table with a coloured box over every column, or over all but the first, and its name in it (a price list):
    that row is of the table too."""
    first = t.rows[0].cells
    if len(first) < 3 or not all(first):
        return t
    fills = [d["rect"] for d in page.get_drawings() if d.get("fill") and 12 < d["rect"].height < 90 and abs(d["rect"].y1 - t.bbox[1]) < 2.5]
    boxes = [next((r for r in fills if abs(r.x0 - c[0]) < 1.6 and abs(r.x1 - c[2]) < 1.6), None) for c in first]
    tops = [r.y0 for r in boxes if r]
    if not all(boxes[1:]) or max(tops) - min(tops) > 1:
        return t
    y, top = t.bbox[1], min(tops)
    words = [w for w in page.get_text("words") if w[4].strip() and top < (w[1] + w[3]) / 2 < y and t.bbox[0] < (w[0] + w[2]) / 2 < t.bbox[2]]
    if not all(any(r.x0 - 1 < w[0] and w[2] < r.x1 + 1 for w in words) for r in boxes if r):
        return t
    head = SimpleNamespace(cells=[(c[0], top, c[2], y) for c in first])
    return SimpleNamespace(bbox=(t.bbox[0], top, *t.bbox[2:]), rows=[head, *t.rows], row_count=len(t.rows) + 1, col_count=t.col_count, ruled=getattr(t, "ruled", False))


def _heads_over(page, t):
    """A table whose rows are coloured or divided by lines, but not the row of the names over the columns, that has only
    a line under it (a timetable): that row is of the table too."""
    x0, y, x1, _ = t.bbox
    first = [c for c in t.rows[0].cells if c]
    if 1 < len(first) < t.col_count:                # (the name of its first part)
        first = next(([c for c in row.cells if c] for row in t.rows if all(row.cells) and len(row.cells) == t.col_count), first)
    if len(first) != t.col_count or t.col_count < 3 or len(t.rows) < 3:
        return t
    high = t.rows[0].cells[0][3] - t.rows[0].cells[0][1] if t.rows[0].cells[0] else first[0][3] - first[0][1]
    every = [w for w in page.get_text("words") if w[4].strip() and x0 - 2 < (w[0] + w[2]) / 2 < x1 + 2]
    words = [w for w in every if y - high * 1.6 < w[1] and w[3] < y + 2]
    low = max((w[3] for w in words), default=0)
    words = [w for w in words if w[3] > low - 2]
    if not words or y - low > high * 0.6 or not any(abs((d["rect"].y0 + d["rect"].y1) / 2 - y) < 2.5 and d["rect"].height < 3 and d["rect"].width > (x1 - x0) * 0.05
                                                  and d["rect"].x0 > x0 - 3 and d["rect"].x1 < x1 + 3 for d in page.get_drawings()):
        return t
    on = [[w for w in words if c[0] - 1 < w[0] and w[2] < c[2] + 1] for c in first]
    said = {" ".join(w[4] for w in some) for some in on if some}
    # (a name over nearly every column, each one within its own, and not one more row of amounts)
    if sum(map(len, on)) != len(words) or sum(map(bool, on)) < len(first) - 1 or sum(bool(re.search(r"\d[.,]?\d", s)) for s in said) > len(said) / 2:
        return t
    if not _set_alike(on, t.rows, every):
        return t
    top = min(w[1] for w in words) - max(min(y - low, 4), 0.5)
    head = SimpleNamespace(cells=[(c[0], top, c[2], y) for c in first])
    return SimpleNamespace(bbox=(x0, top, *t.bbox[2:]), rows=[head, *t.rows], row_count=len(t.rows) + 1, col_count=t.col_count)


def _outer_sides(page, t):
    """The two sides of a table where they are drawn: find_tables() puts them where those of another table of the page are,
    if these are only some points further, and then the table has no line there."""
    high, to = t.bbox[3] - t.bbox[1], {}
    whole = [x for x, y0, y1 in PG.bars(page) if min(y1, t.bbox[3]) - max(y0, t.bbox[1]) > high * 0.95 and y1 - y0 < high * 1.1 + 4]
    for x in (t.bbox[0], t.bbox[2]):
        near = [q for q in whole if abs(q - x) < 4]
        if near and min(abs(q - x) for q in near) > 0.8 and max(near) - min(near) < 0.8:
            to[x] = near[0]
    if not to:
        return t
    new = lambda v: next((q for x, q in to.items() if abs(x - v) < 0.5), v)         # noqa: E731
    out = SimpleNamespace(bbox=(new(t.bbox[0]), t.bbox[1], new(t.bbox[2]), t.bbox[3]), row_count=t.row_count, col_count=t.col_count,
                          rows=[SimpleNamespace(cells=[c and (new(c[0]), c[1], new(c[2]), c[3]) for c in r.cells]) for r in t.rows])
    if hasattr(t, "extract"):
        out.extract = t.extract
    return out


def _true_sides(page, t):
    """In a form made of tables with other columns each, one under the other, find_tables() puts the lines that are
    near to each other at one place: here every side between two cells goes back where its line is drawn."""
    if len(t.rows) == 1 and all(t.rows[0].cells):    # some boxes in a row (from 1 to 10): the sides are half way between two
        cells, bars = [tuple(c) for c in t.rows[0].cells], PG.bars(page)
        for k, (a, b) in enumerate(zip(cells, cells[1:])):
            near = [x for x, y0, y1 in bars if abs(x - a[2]) < 5.5 and min(y1, a[3]) - max(y0, a[1]) > (a[3] - a[1]) * 0.7]
            if near and max(near) - min(near) > 1:
                x = (min(near) + max(near)) / 2
                cells[k], cells[k + 1] = (*cells[k][:2], x, a[3]), (x, *b[1:])
        return SimpleNamespace(bbox=t.bbox, rows=[SimpleNamespace(cells=cells)], row_count=1, col_count=len(cells), extract=t.extract)
    if len({tuple(k for k, c in enumerate(row.cells) if c) for row in t.rows}) < 3:
        return t
    bars, rows, moved = PG.bars(page), [list(row.cells) for row in t.rows], False
    for r in rows:
        at = [j for j, c in enumerate(r) if c]
        for i, j in zip(at, at[1:]):
            a, b = r[i], r[j]
            if abs(a[2] - b[0]) > 0.5 or abs(a[1] - b[1]) > 1 or abs(a[3] - b[3]) > 1:
                continue
            high = a[3] - a[1]
            here = {round(x, 1) for x, y0, y1 in bars if a[0] + 3 < x < b[2] - 3 and min(y1, a[3]) - max(y0, a[1]) > high * 0.7}
            near = [x for x in here if abs(x - a[2]) < 8]
            if near and min(abs(x - a[2]) for x in near) > 1.5 and max(near) - min(near) < 1.5:
                x, moved = min(near), True
                r[i], r[j] = (a[0], a[1], x, a[3]), (x, b[1], b[2], b[3])
    if not moved:
        return t
    xs = []                                         # the columns again
    for x in sorted(c[0] for r in rows for c in r if c):
        if not xs or x - xs[-1] > 1.5:
            xs.append(x)
    out = []
    for r in rows:
        new = [None] * len(xs)
        for c in r:
            if c:
                k = min(range(len(xs)), key=lambda n: abs(xs[n] - c[0]))
                if new[k]:
                    return t
                new[k] = c
        out.append(SimpleNamespace(cells=new))
    return SimpleNamespace(bbox=t.bbox, rows=out, row_count=len(out), col_count=len(xs))


def _rows_whole(page, t):
    """The table with every row made of cells that are such: the boxes for one letter each (a tax code) are one
    cell, if no other row has them; what is written beside the only cell drawn in a row has a cell too."""
    rows, words, changed = [list(row.cells) for row in t.rows], None, False
    n = max(map(len, rows))
    if n < 2 or not any(None in r for r in rows):
        return t
    small = lambda c: c and c[2] - c[0] < 1.6 * (c[3] - c[1]) and c[2] - c[0] < 30          # noqa: E731
    sides = [{round(v) for c in r if c for v in (c[0], c[2])} for r in rows]
    for k, r in enumerate(rows):
        at = [j for j, c in enumerate(r) if c]
        for i in range(len(at)):
            e = i
            while e < len(at) and small(r[at[e]]):
                e += 1
            if e - i < 6 or i and small(r[at[i - 1]]):
                continue
            words = words if words is not None else [w for w in page.get_text("words") if w[4].strip()]
            said = lambda c: "".join(w[4] for w in words if c[0] < (w[0] + w[2]) / 2 < c[2] and c[1] < (w[1] + w[3]) / 2 < c[3])      # noqa: E731
            inner = {round(r[j][2]) for j in at[i:e - 1]}
            if any(len(inner & s) > max(1, len(inner) * 0.4) for m, s in enumerate(sides) if m != k):
                continue
            if e < len(at) and len(said(r[at[e]])) < 2:        # (the last box, with the blank after it)
                e += 1
            a, b = r[at[i]], r[at[e - 1]]
            r[at[i]] = (a[0], a[1], b[2], b[3])
            for j in at[i + 1:e]:
                r[j] = None
            changed = True
            break
    x0, _, x1, _ = t.bbox
    every = [c for r in rows for c in r if c]
    for r in rows:
        own = sorted((c for c in r if c), key=lambda c: c[0])
        if not own or r[0] or own[0][0] - x0 < 12 or any(c[0] < own[0][0] - 1 and c[1] < own[0][1] + 2 and c[3] > own[0][3] - 2 for c in every):
            continue
        words = words if words is not None else [w for w in page.get_text("words") if w[4].strip()]
        y0, y1 = own[0][1], own[0][3]
        if any(x0 < w[0] and w[2] < own[0][0] + 1 and y0 < (w[1] + w[3]) / 2 < y1 for w in words):
            r[0], changed = (x0, y0, own[0][0], y1), True
    if not changed:
        return t
    keep = [j for j in range(n) if any(j < len(r) and r[j] for r in rows)]
    return SimpleNamespace(bbox=t.bbox, rows=[SimpleNamespace(cells=[r[j] for j in keep]) for r in rows], row_count=len(rows), col_count=len(keep))


def _notes_across(page, t):
    """The table with the note alone in its row, that goes on across the columns of the others (a detail under an
    article), in one cell: no line is drawn between them there. So is the name of a part of the table, on its colour laid
    cell by cell, if a space of it falls just where the columns meet and the other names are in one cell."""
    if len(t.rows) < 3:
        return t
    words, changed, rows, turned = None, False, [], page.rotation
    fills = [(fitz.Rect(d["rect"]), d["fill"]) for d in page.get_drawings() if d["type"] == "f" and d.get("fill") and d["rect"].width > 3 and d["rect"].height > 6]
    tint = lambda c: next((f for r, f in reversed(fills) if r.x0 < c[0] + 6 < r.x1 and r.y0 < (c[1] + c[3]) / 2 < r.y1), None)          # noqa: E731
    whole = {tint(c) for row in t.rows for c in row.cells if c and c[0] < t.bbox[0] + 2 and c[2] > t.bbox[2] - 2} - {None}
    for row in t.rows:
        cells = list(row.cells)
        own = [k for k, c in enumerate(cells) if c]
        rows.append(row)
        name = len(own) > 1 and bool(whole) and {tint(cells[k]) for k in own} <= whole
        if turned or len(own) < 3 and not name or any(abs(cells[k][1] - cells[own[0]][1]) > 1 or abs(cells[k][3] - cells[own[0]][3]) > 1 for k in own):
            continue
        words = words if words is not None else [w for w in page.get_text("words") if w[4].strip()]
        top, low = cells[own[0]][1], cells[own[0]][3]
        inside = sorted((w for w in words if top < (w[1] + w[3]) / 2 < low and t.bbox[0] - 1 < (w[0] + w[2]) / 2 < t.bbox[2] + 1), key=lambda w: w[0])
        if len(inside) < (2 if name else 4) or len({w[5:7] for w in inside}) > 1 or low - top > 3 * (inside[0][3] - inside[0][1]) \
                or max(b[0] - a[2] for a, b in zip(inside, inside[1:])) > (inside[0][3] - inside[0][1]) * (0.3 if name else 0.6):
            continue                                # (one sentence, on a line, and nothing else)
        on = [k for k in own if cells[k][0] < inside[-1][2] - 1 and cells[k][2] > inside[0][0] + 1]
        mid = (top + low) / 2
        if len(on) < 2 or any(cells[on[0]][2] - 1 < x < cells[on[-1]][0] + 1 and a < mid < b for x, a, b in PG.bars(page)
                              if not (name and any(min(abs(x - r.x0), abs(x - r.x1)) < 0.3 and abs(a - r.y0) < 1 and abs(b - r.y1) < 1 for r, _ in fills))):
            continue
        cells[on[0]] = (*cells[on[0]][:2], cells[on[-1]][2], low)
        for k in on[1:]:
            cells[k] = None
        rows[-1], changed = SimpleNamespace(cells=cells), True
    return SimpleNamespace(bbox=t.bbox, rows=rows, row_count=len(rows), col_count=t.col_count) if changed else t


def _columns_again(page, t):
    """A table drawn without the lines between the cells of some rows (as the styles of Word do on
    alternate rows): such a row has its cells too, if what is written in it is lined up with the
    columns of the others, or in the middle of its cells."""
    n = t.col_count
    full = [row.cells for row in t.rows if all(row.cells)]
    if n < 2 or len(full) < 2 or len(full) == len(t.rows):
        return t
    words = [w for w in page.get_text("words") if w[4].strip()]

    def ends(cell):
        """Where the text of a cell begins and ends, if it does not cross its sides."""
        own = [w for w in words if cell[0] < (w[0] + w[2]) / 2 < cell[2] and cell[1] < (w[1] + w[3]) / 2 < cell[3]]
        if any(w[0] < cell[0] - 1 or w[2] > cell[2] + 1 for w in own):
            return None
        return (min(w[0] for w in own), max(w[2] for w in own)) if own else ()
    known = [[e for e in (ends(row[k]) for row in full) if e] for k in range(n)]
    rows = []
    for row in t.rows:
        cells = list(row.cells)
        for k, c in enumerate(row.cells):
            last = k
            while c and last + 1 < n and cells[last + 1] is None and full[0][last + 1][0] < c[2] - 3:
                last += 1
            if not c or last == k or abs(full[0][k][0] - c[0]) > 2 or abs(full[0][last][2] - c[2]) > 2:
                continue
            new = [(full[0][j][0], c[1], full[0][j][2], c[3]) for j in range(k, last + 1)]
            said = [ends(q) for q in new]
            row_ = sorted(w for w in words if c[0] < (w[0] + w[2]) / 2 < c[2] and c[1] < (w[1] + w[3]) / 2 < c[3])
            if any(p[2] - 1 < x < q[0] + 1 and q[0] - p[2] < (q[3] - q[1]) * 0.35 and abs(p[3] - q[3]) < 2 for x in (r[0] for r in new[1:]) for p in row_ for q in row_):
                continue                            # (the space between two words of a wide cell, where a line of the others is by chance)
            if None not in said and all(said) and all(
                    abs(e[0] + e[1] - new[j][0] - new[j][2]) < 4 or any(abs(e[0] - o[0]) < 2 or abs(e[1] - o[1]) < 2 for o in known[k + j]) for j, e in enumerate(said)):
                cells[k:last + 1] = new
        rows.append(SimpleNamespace(cells=cells))
    return SimpleNamespace(bbox=t.bbox, rows=rows, row_count=t.row_count, col_count=n)


def _entries(page, t):
    """A table with lines between its columns only (an invoice, a delivery note): the many goods in its one
    tall row are a row each. A column of quantities or prices tells where each begins."""
    n, out, words = t.col_count, [], None
    for row in t.rows:
        cells = [c for c in row.cells if c]         # (all from one side to the other: none from the row above, nor down to the next)
        if len(cells) < 3 or cells[0][3] - cells[0][1] < 24 or any(abs(c[1] - cells[0][1]) > 1.5 or abs(c[3] - cells[0][3]) > 1.5 for c in cells) \
                or sum(c[2] - c[0] for c in cells) < (t.bbox[2] - t.bbox[0]) * 0.98:
            out.append(row)
            continue
        words = words or [w for w in page.get_text("words") if w[4].strip()]
        cols = []                                   # for each column its lines: [top, bottom, text]
        for c in cells:
            lines = []
            for w in sorted((w for w in words if c[0] < (w[0] + w[2]) / 2 < c[2] and c[1] < (w[1] + w[3]) / 2 < c[3]), key=lambda w: (w[1], w[0])):
                if lines and w[1] < (lines[-1][0] + lines[-1][1]) / 2:
                    lines[-1] = [lines[-1][0], max(lines[-1][1], w[3]), lines[-1][2] + " " + w[4]]
                else:
                    lines.append([w[1], w[3], w[4]])
            cols.append(lines)
        tell = [ls for ls in cols if len(ls) > 1 and all(re.fullmatch(r"[\u20ac+-]?\s*\d[\d.,]*\s*(?:[%\u20ac]|[a-zA-Z]{1,3}\.?)?", q[2]) for q in ls)]
        first = lambda ls: all(sum(any(abs(o[1] - q[1]) < 2.5 for o in other) for other in cols if other is not ls) > 0 for q in ls)       # noqa: E731
        key = max((ls for ls in tell if first(ls)), key=len, default=None)
        # what is written above the first of them, or is not beside any (a header, two amounts for one thing), is something else
        if not key or min(q[0] for ls in cols for q in ls) < key[0][0] - 3 or any(q[0] - p[0] < (p[1] - p[0]) * 0.9 for p, q in zip(key, key[1:])) \
                or sum(len(ls) >= len(key) and all(any(abs(o[1] - q[1]) < 2.5 for o in ls) for q in key) for ls in cols) < 2:
            out.append(row)
            continue
        tops = [cells[0][1]] + [q[0] - 1 for q in key[1:]] + [cells[0][3]]
        for a, b in zip(tops, tops[1:]):
            out.append(SimpleNamespace(cells=[c and (c[0], a, c[2], b) for c in row.cells]))
    return t if len(out) == len(t.rows) else SimpleNamespace(bbox=t.bbox, rows=out, row_count=len(out), col_count=n)


def find(page, lines, flags):
    """The marks of these lines (Session._line_list): each with the line it is on and the
    characters of the line it goes with, first and one past the last."""
    if not lines:
        return []
    area = fitz.Rect(lines[0]["bbox"])
    for l in lines:
        area |= l["bbox"]
    area = fitz.Rect(area.x0 - 3, area.y0 - 3, area.x1 + 3, area.y1 + 6)
    found = []
    for d in PG.drawings(page):
        r = _shown(page, d["rect"])
        if r.y0 > area.y1 or r.y1 < area.y0 or r.x1 < area.x0 or r.x0 > area.x1:
            continue
        rows = _strokes(page, d) or []
        if 7 < r.height < 60 and r.width < area.width and (any(i[0] == "c" for i in d["items"]) or d["type"] == "s" and len(d["items"]) in (1, 4)):
            found.append({"kind": "key", "rect": r})        # a frame around a word (a key to press)
            continue
        for r in rows:
            if r.y0 > area.y1 or r.y1 < area.y0 or r.x0 < area.x0 or r.x1 > area.x1 or r.width < 3:
                continue
            found.append({"kind": "rule", "rect": r, "d": d, "others": [q for q in rows if q is not r],
                          "thick": max(r.height, (d.get("width") or 0) if d.get("color") else 0)})
    from .looks import rows_of_dots
    for r, thick, color in rows_of_dots(page, 5):          # (a dotted underline, as the browsers draw it)
        if area.y0 < r.y0 < area.y1 and r.x0 > area.x0 and r.x1 < area.x1:
            found.append({"kind": "rule", "rect": r + (0, 0, 0, thick), "d": {"fill": color}, "others": [], "thick": thick, "dots": True})
    for l in page.get_links():
        r = fitz.Rect(l["from"])
        if l.get("xref") and (r & area).is_valid and not (r & area).is_empty:
            found.append({"kind": "link", "rect": r, "d": l})
    for x, k, r in _painted(page):
        if (r & area).is_valid and not (r & area).is_empty:
            found.append({"kind": "note", "rect": r, "x": x, "q": k})
    bands = _bands(page)
    for r, boxes, fill in bands:
        if (r & area).is_valid and not (r & area).is_empty:
            found.append({"kind": "band", "rect": r, "boxes": boxes, "fill": fill})
    if not found:
        return []
    chars = places(page, lines, flags)
    out = []
    for m in found:
        r = m["rect"]
        for j, l in enumerate(lines):
            s = max(l["spans"], key=lambda x: x["size"])            # not the small number a line may start with
            size, base = s["size"], s["origin"][1]
            mid = (r.y0 + r.y1) / 2
            if m["kind"] == "rule":
                if m["thick"] > max(1.6, size * 0.13) or not base - size * 0.45 < mid < base + size * 0.35:
                    continue
            elif not l["bbox"].y0 < mid < l["bbox"].y1 or r.height > size * (1.9 if m["kind"] == "band" else 2.2):
                continue
            xs = chars[j]
            if not xs:
                continue
            on = [k for k, (a, b, _) in enumerate(xs) if r.x0 - 0.5 <= (a + b) / 2 <= r.x1 + 0.5]
            blank = m["kind"] == "link" and on and not "".join(l["text"][k] for k in on).strip()      # the link of a space alone
            while on and not blank and l["text"][on[-1]] == " ":
                on.pop()
            while on and not blank and l["text"][on[0]] == " ":
                on.pop(0)
            if not on:
                continue
            a, b = on[0], on[-1] + 1
            left, right = r.x0 - xs[a][0], r.x1 - xs[b - 1][1]
            if m["kind"] == "key" and (not (l["text"][:a] + l["text"][b:]).strip() or left > 0 or right < 0):
                continue                            # (a label in a pill, that stays; a round border that cuts the words)
            loose = size * (2 if m["kind"] == "note" else 0.8 if m["kind"] == "key" else 0.4) + 1
            if m["kind"] == "rule" and max(abs(left), abs(right)) > loose:      # (the browsers leave room at its ends: from the word before to the one after)
                brim = [x for q in xs[max(a - 2, 0):a] + xs[b:b + 2] for x in q[:2]]
                if -left < size * 0.9 and right < size * 0.9 and left < 1 and right > -1 and all(any(abs(e - x) < 0.8 for x in brim) for e in (r.x0, r.x1)):
                    loose = size
            if abs(left) > loose or abs(right) > loose:
                continue                            # a line of its own (a table, a rule), not of these words
            m.update(line=j, first=a, last=b, left=left, right=right, base=base, size=size,
                     ink=next((x["color"] for x in l["spans"]), 0))
            out.append(m)
            break
    # one beside strips of the same colour that are not of these words is the shade of a cell
    own = [m["rect"] for m in out if m["kind"] == "band"]
    row = lambda r, q: abs(r.y0 - q.y0) < 1 and abs(r.y1 - q.y1) < 1 and r.x0 < q.x1 + 8 and q.x0 < r.x1 + 8        # noqa: E731
    while own:
        shades = [m for m in out if m["kind"] == "band" and any(m["fill"] == f and not any(q is o for o in own) and row(m["rect"], q) for q, _, f in bands)]
        if not shades:
            break
        out = [m for m in out if not any(m is x for x in shades)]
        own = [m["rect"] for m in out if m["kind"] == "band"]
    return out


def _pdf_rect(page, r):
    r = (fitz.Rect(r) * ~PG.ctm(page)).normalize()
    return "[%.3f %.3f %.3f %.3f]" % tuple(r)


def _lay_bands(page, todo):
    """The coloured strips behind the words go with them, under the text as they were."""
    if not todo:
        return
    from . import lift as LIFT
    area = fitz.Rect(todo[0][0]["rect"])
    for m, _ in todo:
        area |= m["rect"]
    same = lambda a, b: max(abs(u - v) for u, v in zip(a, b)) < 0.5         # noqa: E731

    def how(pts):
        r = fitz.Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))
        for m, to in todo:
            if same(r, m["rect"]) or any(same(r, b) for b in m["boxes"]):
                o = m["rect"]
                return [[fitz.Point(t.x0 + (p.x - o.x0) * t.width / o.width, t.y0 + (p.y - o.y0) * t.height / o.height) for p in pts] for t in to]
        return [pts]

    def mine():
        out = []
        for k, d in enumerate(PG.drawings(page)):
            boxes = [_shown(page, d["rect"])] + [_shown(page, i[1] if i[0] == "re" else i[1].rect) for i in d["items"] if i[0] in ("re", "qu")]
            if any(d.get("fill") == m["fill"] and any(same(b, q) for b in boxes for q in m["boxes"]) for m, _ in todo):
                out.append(k)
        return out
    area = area + (-1, -1, 1, 1)
    if not LIFT.bend(page, mine(), area, how) and LIFT.unfold(page):
        LIFT.bend(page, mine(), area, how)


def _move_keys(page, todo):
    """The frames around single words go where their words are now, or away with them: [(box, where to or None, how large)]."""
    from . import lift as LIFT
    steps = {}
    for r, t, k in todo:
        by = (k, round(t.x0 - r.x0 * k, 2), round(t.y0 - r.y0 * k, 2)) if t else None
        if by is None or max(abs(t.x0 - r.x0), abs(t.y0 - r.y0)) > 0.2 or abs(k - 1) > 0.01:
            steps.setdefault(by, []).append(r)
    if not steps:
        return
    drawn = [_shown(page, d["rect"]) for d in PG.drawings(page)]
    where = {by: [k for k, q in enumerate(drawn) if any(max(abs(u - v) for u, v in zip(q, r)) < 0.1 for r in rs)] for by, rs in steps.items()}
    for by, mine in sorted(where.items(), key=lambda t: t[0] is None):          # (all found before any is moved: they keep their numbers)
        LIFT.drawings(page, mine, by and fitz.Matrix(by[0], 0, 0, by[0], by[1], by[2]))


def place(page, marks, where, color=None):
    """where(mark): the boxes (displayed) it goes to, none to take it away, None to leave it
    where it is. color: the new colour of the words, for the lines that had their colour."""
    from .document import _unrot
    todo = [(m, where(m)) for m in marks]
    todo = [(m, [fitz.Rect(r) for r in to]) for m, to in todo if to is not None]
    _lay_bands(page, [t for t in todo if t[0]["kind"] == "band"])
    _move_keys(page, [(m["rect"], to[0] if to else None, m.get("k", 1.0)) for m, to in todo if m["kind"] == "key" and len(to) < 2])
    rules = [(m, to) for m, to in todo if m["kind"] == "rule"]
    if rules:
        from .document import _redact, _to_text
        from . import lift as LIFT
        if any(m["others"] for m, _ in rules):          # the drawing goes whole: its other lines are laid again
            mine = []
            for m, _ in rules:
                if any(m["d"] is d for d in mine):
                    continue
                mine.append(m["d"])
                for r in m["others"]:
                    if not any(x["d"] is m["d"] and x["rect"] is r for x, _ in rules):
                        rules.append((dict(m, rect=r, k=1.0, ink=-1), [r]))
            same = lambda a, b: a["items"] == b["items"] and a["rect"] == b["rect"]     # noqa: E731
            gone = LIFT.drawings(page, [k for k, d in enumerate(PG.drawings(page)) if any(same(d, x) for x in mine)])
        else:
            gone = False
        for m, _ in rules if not gone else ():
            r, t = m["rect"], m["thick"] / 2 + 0.4
            mid = (r.y0 + r.y1) / 2
            by = t + (m["thick"] if m.get("dots") else 0)            # (the last dot may be cut)
            page.add_redact_annot(_to_text(page, fitz.Rect(r.x0 - by, mid - t, r.x1 + by, mid + t)), fill=False)
        if not gone:
            _redact(page, **NO_TEXT)
        for m, to in rules:
            d = m["d"]
            shade = tuple(d.get("fill") or d.get("color"))
            ink = tuple(((m["ink"] >> k) & 255) / 255 for k in (16, 8, 0))
            if color and m["ink"] >= 0 and max(abs(a - b) for a, b in zip(shade, ink)) < 0.02:
                shade = color
            for r in to:
                t = m["thick"] * m.get("k", 1.0)
                mid = (r.y0 + r.y1) / 2
                if m.get("dots"):
                    pen, step = page.new_shape(), max(t * 2, 0.4)
                    for n in range(max(round((r.width + t) / step), 1)):
                        pen.draw_rect(_unrot(page, fitz.Rect(r.x0 + n * step, mid - t / 2, r.x0 + n * step + t, mid + t / 2)))
                        pen.finish(color=None, fill=shade, width=0)
                    pen.commit()
                    continue
                page.draw_rect(_unrot(page, fitz.Rect(r.x0, mid - t / 2, r.x1, mid + t / 2)), color=None, fill=shade,
                               fill_opacity=d.get("fill_opacity") or d.get("stroke_opacity") or 1)
    if any(m["kind"] == "note" for m, _ in todo):
        _paint(page, [t for t in todo if t[0]["kind"] == "note"])
    for m, to in todo:
        if m["kind"] != "link":
            continue
        doc, xref = page.parent, m["d"]["xref"]
        if not to:
            page.delete_link(m["d"])
            continue
        doc.xref_set_key(xref, "Rect", _pdf_rect(page, to[0]))
        if doc.xref_get_key(xref, "QuadPoints")[0] != "null":
            doc.xref_set_key(xref, "QuadPoints", "null")
        for r in to[1:] if _plain(page) else []:                            # the words are now on two lines
            new = doc.get_new_xref()
            doc.update_object(new, doc.xref_object(xref))
            doc.xref_set_key(new, "Rect", _pdf_rect(page, r))
            for key in ("NM", "StructParent"):
                if doc.xref_get_key(new, key)[0] != "null":
                    doc.xref_set_key(new, key, "null")
            show_links(page, [f"{new} 0 R"])
