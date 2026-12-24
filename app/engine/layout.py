"""What a page is made of, for exporting it to other formats: paragraphs of text, the lines
Calamo read on a scan, tables (also drawn by hand on a scan), pictures and the graphics of a
scan cut out on their own. A scanned page is NOT exported as one picture of the page: its
text becomes text, its tables tables, and only its drawings (a stamp, a logo) pictures."""
import io
import re

import numpy as np
import pymupdf as fitz
from PIL import Image

from . import lift as LIFT
from . import looks as LK
from . import pages as PG
from . import writers as WR
from . import zones as ZN

ZOOM = 2.0


def _png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


# --------------------------------------------------------------------------- tables of a scan
class _Line:
    """A ruled line of a scan as a straight line: y = a·x + b for a horizontal one
    (x = a·y + b for a vertical one), between lo and hi along it. Hand-drawn and
    photographed tables slant, so a fixed y or x is not enough."""
    __slots__ = ("a", "b", "lo", "hi")

    def __init__(self, a, b, lo, hi):
        self.a, self.b, self.lo, self.hi = a, b, lo, hi

    def at(self, t):
        return self.a * t + self.b


def _coloured(page, r):
    """Is there a colour, not only black and grey, in this part of the page?"""
    pix = page.get_pixmap(clip=r * page.derotation_matrix, alpha=False)
    seen = np.frombuffer(pix.samples, dtype=np.uint8).reshape(-1, pix.n)[:, :3].astype(int)
    return bool(len(seen)) and float(((seen.max(1) - seen.min(1)) > 50).mean()) > 0.2


def _fit_lines(lab, stats, horizontal, min_len):
    out = []
    for k, (x0, x1, n, y0, y1) in stats.items():
        length, thick = (x1 - x0, y1 - y0) if horizontal else (y1 - y0, x1 - x0)
        if length < min_len or thick > length * 0.3:
            continue
        ys, xs = np.nonzero(lab[y0:y1, x0:x1] == k)
        ys, xs = ys + y0, xs + x0
        t, v = (xs, ys) if horizontal else (ys, xs)
        if len(t) > 4000:
            sel = np.linspace(0, len(t) - 1, 4000).astype(int)
            t, v = t[sel], v[sel]
        a, b = np.polyfit(t.astype(float), v.astype(float), 1) if t.max() > t.min() else (0.0, float(v.mean()))
        out.append(_Line(float(a), float(b), float(t.min()), float(t.max())))
    # pieces of one line broken by a gap (a pen lifted, a fold) become one line
    out.sort(key=lambda l: (l.at((l.lo + l.hi) / 2), l.lo))
    merged = []
    for l in out:
        for m in merged:
            mid = (max(l.lo, m.lo) + min(l.hi, m.hi)) / 2
            if abs(l.at(mid) - m.at(mid)) < 10 and (l.lo <= m.hi + 120 and m.lo <= l.hi + 120):
                lo, hi = min(l.lo, m.lo), max(l.hi, m.hi)
                # keep the longer piece's slope, centred between the two
                main = l if l.hi - l.lo > m.hi - m.lo else m
                m.a, m.b = main.a, (l.at(mid) + m.at(mid)) / 2 - main.a * mid
                m.lo, m.hi = lo, hi
                break
        else:
            merged.append(l)
    return merged


def _thin(g, k, axis):
    """How much darker every pixel is than what is beside it, for lines up to k px thick across axis:
    a coloured cell is not a line, the line at its side is."""
    def spread(a, how):
        out = a.copy()
        for d in range(1, k // 2 + 1):
            fore, back = ([slice(d, None), slice(None, -d)] if axis == 0 else [(slice(None), slice(d, None)), (slice(None), slice(None, -d))])
            how(out[fore], a[back], out=out[fore])
            how(out[back], a[fore], out=out[back])
        return out
    return spread(spread(g, np.maximum), np.minimum) - g


def scan_tables(rgb, zoom=ZOOM, boxes=False):
    """Tables ruled on a scanned page (printed, or drawn by hand and slanting):
    [{'bbox': [x0, y0, x1, y1] (points), 'h': [_Line], 'v': [_Line]}] with the lines in px
    of the image, sorted; R rows have R + 1 horizontal lines, borders included.
    boxes: also a frame around some text, and a single row of cells."""
    from .handwriting import HandwritingLibrary
    from .letters import _gray, paper
    g = _gray(rgb)
    dark = (paper(g, int(10 * zoom)) - g > 35) & (g < 225)     # also light grey borders
    mask = dark & ((_thin(g, int(6 * zoom), 1) > 25) | (_thin(g, int(6 * zoom), 0) > 25))
    band = max(int(10 * zoom), 4)
    # a wavy line (crumpled paper, a hand-drawn border) drifts across rows: thickened
    # across its length, its pieces still fill the strips the line detector looks at
    thick_v, thick_h = mask.copy(), mask.copy()
    for k in (1, 2):
        thick_h[k:] |= mask[:-k]
        thick_h[:-k] |= mask[k:]
        thick_v[:, k:] |= mask[:, :-k]
        thick_v[:, :-k] |= mask[:, k:]
    vert = WR.rules(thick_v, band, chain=3, fill=0.6, axes=(0,)) & mask
    horiz = WR.rules(thick_h, band, chain=3, chain_h=4, fill=0.6, axes=(1,)) & mask
    H, W = dark.shape
    edge = 6 * zoom
    hs = [l for l in _fit_lines(*HandwritingLibrary._strokes(horiz), True, 50 * zoom)
          if edge < l.at((l.lo + l.hi) / 2) < H - edge]
    vs = [l for l in _fit_lines(*HandwritingLibrary._strokes(vert), False, 25 * zoom)
          if edge < l.at((l.lo + l.hi) / 2) < W - edge]           # the edge of a photographed sheet is not a border
    if len(hs) < 2 or len(vs) < 2:
        return []
    tol = 8 * zoom
    # a horizontal and a vertical line belong together when they cross (or nearly)
    parent = list(range(len(hs) + len(vs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, h in enumerate(hs):
        for j, v in enumerate(vs):
            x = v.at(h.at(v.at(h.at((h.lo + h.hi) / 2))))   # where they meet (two steps are enough)
            y = h.at(x)
            if h.lo - tol <= x <= h.hi + tol and v.lo - tol <= y <= v.hi + tol:
                a, b = find(i), find(len(hs) + j)
                if a != b:
                    parent[a] = b
    groups = {}
    for i in range(len(hs) + len(vs)):
        groups.setdefault(find(i), []).append(i)
    tables = []
    for members in groups.values():
        th = [hs[i] for i in members if i < len(hs)]
        tv = [vs[i - len(hs)] for i in members if i >= len(hs)]
        if len(th) < 2 or len(tv) < 2:
            continue
        x0, x1 = min(h.lo for h in th), max(h.hi for h in th)
        y0, y1 = min(v.lo for v in tv), max(v.hi for v in tv)
        if x1 - x0 < 80 * zoom or y1 - y0 < (14 if boxes else 30) * zoom:
            continue
        # rows: the lines across most of the table; columns: the lines down most of it
        th = [h for h in th if h.hi - h.lo >= (x1 - x0) * 0.4]
        tv = [v for v in tv if v.hi - v.lo >= (y1 - y0) * 0.4]
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        th.sort(key=lambda h: h.at(cx))
        tv.sort(key=lambda v: v.at(cy))
        # the outer border, where it was not found, is the edge of the lines
        if not th or th[0].at(cx) - y0 > tol:
            th.insert(0, _Line(0.0, y0, x0, x1))
        if th[-1].at(cx) < y1 - tol:
            th.append(_Line(0.0, y1, x0, x1))
        if not tv or tv[0].at(cy) - x0 > tol:
            tv.insert(0, _Line(0.0, x0, y0, y1))
        if tv[-1].at(cy) < x1 - tol:
            tv.append(_Line(0.0, x1, y0, y1))
        if (len(th) < 3 or len(tv) < 3) and not (boxes and (x1 - x0) * (y1 - y0) < H * W * 0.3):
            continue                          # a box, not a table
        tables.append({"bbox": [x0 / zoom, y0 / zoom, x1 / zoom, y1 / zoom], "h": th, "v": tv, "zoom": zoom})
    return tables


def fill_table(t, pieces):
    """Put text pieces [(bbox in points, text)] into the cells of a scanned table: a piece
    goes to the cell holding its centre (rows and columns follow the slant of the lines);
    pieces of one cell are kept in reading order. Returns the rows (lists of strings) and
    the pieces used."""
    z, hl, vl = t["zoom"], t["h"], t["v"]
    R, C = len(hl) - 1, len(vl) - 1
    cells = [[[] for _ in range(C)] for _ in range(R)]
    used = []
    for bbox, text in pieces:
        cx, cy = (bbox[0] + bbox[2]) / 2 * z, (bbox[1] + bbox[3]) / 2 * z
        ys = [h.at(cx) for h in hl]
        xs = [v.at(cy) for v in vl]
        if not (ys[0] - 2 <= cy <= ys[-1] + 2 and xs[0] - 2 <= cx <= xs[-1] + 2):
            continue
        r = min(max(sum(1 for y in ys if y <= cy) - 1, 0), R - 1)
        c = min(max(sum(1 for x in xs if x <= cx) - 1, 0), C - 1)
        cells[r][c].append((bbox, text))
        used.append(tuple(bbox))
    out = []
    for r in range(R):
        line = []
        for c in range(C):
            parts = PG.by_rows(cells[r][c], lambda p: p[0])
            line.append(" ".join(p[1] for p in parts if p[1]).strip())
        out.append(line)
    # rows and columns empty everywhere (a doubled border) go
    keep_r = [k for k in range(R) if any(out[k])] or list(range(R))
    keep_c = [k for k in range(C) if any(out[r][k] for r in range(R))] or list(range(C))
    return [[out[r][c] for c in keep_c] for r in keep_r], used


# --------------------------------------------------------------------------- the page as items
def page_items(session, index, with_background=False):
    """Everything of a page, in displayed coordinates, sorted top to bottom:
    {'kind': 'text', 'bbox', 'block'}  digital text (a get_text block, upright)
    {'kind': 'ink', 'bbox', 'line'}    a line Calamo read on the scan
    {'kind': 'table', 'bbox', 'rows'}  a table (list of rows of strings)
    {'kind': 'rule', 'bbox', 'width', 'color'}   a line across the page
    {'kind': 'image', 'bbox', 'png'}   a picture or a graphic of the scan
    Also returns the page info: {'scan': bool, 'background': png or None} where the
    background (only if asked) is the page with its text taken away, for formats that lay
    text boxes over the page (PowerPoint, web page)."""
    from .document import _shown
    from .graphics import image_role
    from .export import _tables
    s = session
    with s.lock:
        page = s.doc[index]
        R = page.rect
        scan = s._is_scan(page)
        ink = [l for l in s.ink.get(index, []) if (l.get("text") or "").strip() and l.get("source") != "unread"]
        items = []
        # digital tables (ruled with lines) and their text
        dtables = _tables(page)
        dots = [] if scan else LK.drawn_bullets(page)
        trects = [fitz.Rect(t.bbox) for t in dtables]
        written = LK.page_lines(page)
        spaces = [] if scan else LK.combs(page, written)          # (for the letters of a tax code)
        for t, tr in zip(dtables, trects):
            cells = LK.cells_of(LK.with_signs(written, dots) + spaces, [row.cells for row in t.rows])
            for c in (c for r in cells for c in r if c and not c["text"]):
                r, c["text"] = next(((r, sign) for r, sign in dots if sign in "☐☑○●" and fitz.Rect(c["bbox"]).contains(r)), (None, ""))     # a box to tick
                c["drawn"] = (r.width, getattr(r, "tint", 0)) if r else None
                c["middle"] = bool(r) and abs(r.x0 + r.x1 - c["bbox"][0] - c["bbox"][2]) < 6
            LK.cell_lines(page, cells)
            items.append({"kind": "table", "bbox": list(tr), "cells": cells, "line": LK.table_line(page, tr), "rows": [[c["text"] if c else "" for c in r] for r in cells]})
        gaps = [] if scan else LK.blanks(page, written, trects)
        if not scan:
            dashed = [_shown(page, d["rect"]) for d in PG.seen(page) if re.search(r"\[\s*[\d.]", d.get("dashes") or "")]
            pieces = [_shown(page, d["rect"]) for d in PG.seen(page) if d.get("fill") and not d.get("color") and d["rect"].height < 3 and len(d.get("items", ())) > 24]       # (as the browsers draw them)
            for r, t, color in LK.rules_apart(page, written, trects):
                if any(r.x0 < g[0].x1 and g[0].x0 < r.x1 and g[0].y0 < r.y0 <= g[0].y1 + 1 or r == g[1]["rule"] for g in gaps):
                    continue
                items.append({"kind": "rule", "bbox": list(r), "width": t, "color": color})
                if any(abs(q.x0 - r.x0) < 2 and abs(q.x1 - r.x1) < 2 and abs(q.y0 - r.y0) < 1.5 for q in dashed):
                    items[-1]["dots"] = True
                elif any(abs(q.x0 - r.x0) < 2 and abs(q.x1 - r.x1) < 2 and abs(q.y0 - r.y0) < 1.5 for q in pieces):
                    items[-1]["dots"] = "dashed"
            items += [{"kind": "rule", "bbox": list(r), "width": t, "color": color, "dots": True} for r, t, color in LK.dotted(page, written, trects)]
        boxes = [] if scan else ZN.panels(page, trects)
        boxes += [] if scan else ZN.label_columns(page, trects, boxes)
        leads = [] if scan else [(r, c) for r, _, c in LK.rows_of_dots(page, 7)]         # (between a dish and its price)
        looks = {tuple(round(v, 1) for v in l["bbox"]): l["chars"] for l in written}
        # (a strip that is a box of its own is written as one)
        strips = {tuple(round(v, 1) for v in l["bbox"]): l["strip"] for l in written if l.get("strip")
                  and not any(max(abs(a - b) for a, b in zip(l["strip"], p["bbox"])) < 3 for p in boxes)}
        blocks, turn = [], fitz.Matrix(page.rotation)            # (which way a line goes on the page as it is seen)
        for b in s._text_blocks(page, LK.FLAGS, comments=True):
            if b.get("type") != 0:
                continue
            lines = []
            for l in b["lines"]:
                spans = [sp for sp in l["spans"] if sp["text"]]
                if ink:                          # the scanner's own OCR: Calamo's reading replaces it
                    spans = [sp for sp in spans if sp.get("alpha", 255) > 0]
                if "".join(sp["text"] for sp in spans).strip():
                    lb = _shown(page, fitz.Rect(l["bbox"]))
                    # line by line: what is right under a table comes in the same block as its rows
                    if not any(LK.in_table(lb, tr) for tr in trects):
                        chars = looks.get(tuple(round(v, 1) for v in lb)) or _piece(written, lb, spans)
                        if chars and l.get("initial"):
                            c = chars[0]
                            chars = [(l["initial"], fitz.Rect(l["from"], c[1].y0, c[1].x0, c[1].y1), *c[2:])] + chars
                        lines.append(dict(l, spans=spans, bbox=(l.get("from", lb.x0), *tuple(lb)[1:]), dir=tuple(fitz.Point(l["dir"]) * turn), chars=chars))
                        if tuple(round(v, 1) for v in lb) in strips:
                            lines[-1]["strip"] = strips[tuple(round(v, 1) for v in lb)]
            if not lines:
                continue
            if all(l["dir"][0] > 0.99 for l in lines):
                lines = LK.stretched(lines, lambda l: l["bbox"], LK.one_line)
            lines, dots = LK.out_of_boxes(lines, dots)
            lines = LK.with_bullets(lines, dots)
            for l in lines if leads and all(l["dir"][0] > 0.99 for l in lines) else ():
                q = l["bbox"]
                l["led"] = next((c for r, c in leads if -1 < q[0] - r.x1 < 12 and q[1] + (q[3] - q[1]) * 0.4 < r.y0 < q[3] + 1), None)
            for part in LK.big_beside(LK.divided(LK.apart(lines), [it["bbox"] for it in items if it["kind"] == "rule"])) if all(l["dir"][0] > 0.99 for l in lines) else [lines]:
                r = fitz.Rect(part[0]["bbox"])
                for l in part:
                    r |= l["bbox"]
                blocks.append((r, dict(b, lines=part)))
        for r, sign in dots:                        # the circles to tick in a row, one after the other
            high = r.height
            row = [l for _, b in blocks for l in b["lines"] if l["bbox"][1] < (r.y0 + r.y1) / 2 < l["bbox"][3] and l["dir"][0] > 0.99]
            if sign in "☐☑○●" and row and not any(t.intersects(r) for t in trects) and not any(l["bbox"][0] < r.x1 and l["bbox"][2] > r.x0 for l in row) \
                    and sum(q != r and abs(q.y0 - r.y0) < 1 for q, _ in dots) and min(max(r.x0 - l["bbox"][2], l["bbox"][0] - r.x1) for l in row) > high * 0.7:
                like = next((sp for sp in row[0]["spans"] if sp["text"].strip()), row[0]["spans"][0])
                box = (r.x0, row[0]["bbox"][1], r.x1, row[0]["bbox"][3])
                blocks.append((fitz.Rect(box), {"type": 0, "bbox": box, "lines": [{"bbox": box, "dir": (1.0, 0.0), "chars": None, "spans": [
                    dict({k: v for k, v in like.items() if k != "chars"}, text=sign, font="Arial", flags=0)]}]}))
        for l in spaces:
            if not any(LK.in_table(l["bbox"], tr) for tr in trects):
                box = tuple(l["bbox"])
                blocks.append((l["bbox"], {"type": 0, "bbox": box, "lines": [{"bbox": box, "dir": (1.0, 0.0), "chars": l["chars"], "spans": [l["chars"][0][2]]}]}))
        blocks = LK.question_apart(blocks, page.rect.width, lambda b: b["lines"], lambda l: l["bbox"], lambda l: "".join(sp["text"] for sp in l["spans"]), lambda b, some: dict(b, lines=some))
        for r, span in gaps:
            if not span["text"]:
                continue
            line = {"bbox": tuple(r), "spans": [span], "dir": (1.0, 0.0), "chars": None}
            end = lambda l: max((c[1].x1 for c in l["chars"] or () if c[0].strip()), default=l["bbox"][2])           # (without the space after it)     # noqa: E731
            off = lambda b: min((max(r.x0 - l["bbox"][2], l["bbox"][0] - r.x1, 0) for l in b["lines"] if abs(l["bbox"][3] - r.y1) < r.height * 0.4), default=999)       # noqa: E731,B023
            for n, (q, b) in sorted(enumerate(blocks), key=lambda x: round(off(x[1][1]))):         # (the nearest: "via ____ n. __ tel. ___")
                at = [k for k, l in enumerate(b["lines"]) if abs(l["bbox"][3] - r.y1) < r.height * 0.4]
                if at and at[-1] - at[0] == len(at) - 1 and all(l["dir"][0] > 0.99 for l in b["lines"]) and min(max(r.x0 - b["lines"][k]["bbox"][2], b["lines"][k]["bbox"][0] - r.x1) for k in at) < 26:
                    if any(r.x0 < end(b["lines"][k]) - 3 and r.x1 > b["lines"][k]["bbox"][0] + 3 for k in at):
                        break                       # (between two words of one line)
                    row = sorted([b["lines"][k] for k in at] + [line], key=lambda l: l["bbox"][0])
                    blocks[n] = (q | r, dict(b, lines=b["lines"][:at[0]] + row + b["lines"][at[-1] + 1:]))
                    # what goes on after it on the same row, up to its end: one row
                    flat = lambda b: all(abs(l["bbox"][3] - r.y1) < r.height * 0.4 and l["dir"][0] > 0.99 for l in b["lines"])         # noqa: E731,B023
                    near = next((o for o in blocks if o is not blocks[n] and flat(o[1]) and -1 < o[0].x0 - r.x1 < 3), None) if flat(blocks[n][1]) and row[-1] is line else \
                        next((o for o in blocks if o is not blocks[n] and flat(o[1]) and -1 < r.x0 - o[0].x1 < 3), None) if flat(blocks[n][1]) and row[0] is line else None
                    if near:
                        both = sorted(blocks[n][1]["lines"] + near[1]["lines"], key=lambda l: l["bbox"][0])
                        blocks[n] = (blocks[n][0] | near[0], dict(blocks[n][1], lines=both))
                        blocks = [o for o in blocks if o is not near]
                    break
            else:
                blocks.append((r, {"type": 0, "bbox": tuple(r), "lines": [line]}))
        blocks = LK.after_blanks(blocks) if any(g[1]["text"] for g in gaps) else blocks
        mono = lambda b: all(LK.even(sp) for l in b["lines"] for sp in l["spans"] if sp["text"].strip())        # noqa: E731
        if sum(len(b["lines"]) for _, b in blocks if mono(b)) * 5 < 3 * sum(len(b["lines"]) for _, b in blocks):
            for _, b in blocks:                     # some code in a manual: every line is one (not so in a letter all typed)
                if len(b["lines"]) > 1 and mono(b):
                    b["loose"] = True
        # pictures of the page content (not the scan itself, not what Calamo put there)
        pictures = []
        area = abs(R)
        for im in LIFT.images(page):
            x = im.get("xref")
            r = _shown(page, fitz.Rect(im["bbox"])) & R
            if not x or r.is_empty or r.width < 8 or r.height < 8:
                continue
            if image_role(s.doc, x) in ("Cover", "Ink"):
                continue
            if abs(r) > area * 0.5:
                continue                      # the scan behind the page: its content is exported instead
            try:
                pictures.append((r, s._image_png(x)))
            except Exception:
                continue
        # drawings made of lines (a logo, a chart, a stamp) that hold no text: they become pictures too
        drawings = []
        fades = [r for r in PG.shades(page) if r.width > 12 and r.height > 12 and abs(r) < area * 0.5 and sum(abs(r & b) for b, _ in blocks) < abs(r) * 0.2
                 and not any(LK.in_table(r, t) for t in trects)]
        if not scan:
            fades += LK.fractions(page, written, trects) + (schemes := _schemes(s, page, index, [fitz.Rect(l["bbox"]) for _, b in blocks for l in b["lines"]], trects, _row_ends(blocks)))
        pictures += [(r, _shot(page, r)) for r in fades]
        if not scan:
            low = LK.gauges(page, [b for b, _ in blocks] + trects)              # (each with the part of it that is full)
            low += [r for r in LK.bars(page, [fitz.Rect(l["bbox"]) for _, b in blocks for l in b["lines"]] + trects) if not any((g + (-1, -1, 1, 1)).contains(r) for g in low)]
            pictures += [(r, _shot(page, r)) for r in low]
        said = [_shown(page, sp["bbox"]) for _, b in blocks for l in b["lines"] for sp in l["spans"] if sp["text"].strip()]
        codes = [] if scan else _codes(page, trects, said)
        if not scan:
            drawings += [(r + (-0.7, -0.7, 0.7, 0.7)) & R for r in codes if not any(r.intersects(t) for t in trects)]
            for r in [r for g in s.graphics(index) if g["kind"] == "vector" for r in [fitz.Rect(g["bbox"]) & R, *_held(page, fitz.Rect(g["bbox"]) & R, said)]]:
                if (r.width >= 12 and r.height >= 12 and abs(r) < area * 0.5
                        and not any((r & tr).is_valid and not (r & tr).is_empty for tr in trects)
                        and not any((q + (-1, -1, 1, 1)).contains(r) for q in low)              # (a bar already taken)
                        and not any((r & b).is_valid and (abs(r & b) > abs(b) * 0.4 or abs(r & b) > abs(r) * 0.6) for b in said)):      # (a caption may touch it)
                    drawings.append((r + (-0.7, -0.7, 0.7, 0.7)) & R)          # (its outline is drawn half outside)
            drawings = [r for r in drawings if not any((q + (-1, -1, 1, 1)).contains(r) for q in schemes)]
            k = 0
            while k < len(drawings):                 # the line of a chart and its axes, one over the other
                j = next((j for j in range(k + 1, len(drawings)) if (drawings[j] & drawings[k]).is_valid and not (drawings[j] & drawings[k]).is_empty), None)
                if j is None:
                    k += 1
                else:
                    drawings[k] |= drawings.pop(j)
                    k = 0
        if not scan:
            pictures, drawings, blocks = _as_seen(page, pictures, drawings, blocks, [it["bbox"] for it in items if it["kind"] == "table"], fades)
            seen = drawings + [r for r, _ in pictures]           # (the grid of a chart is in its picture)
            items = [it for it in items if it["kind"] != "rule" or not any(
                r.contains(fitz.Point((it["bbox"][0] + it["bbox"][2]) / 2, (it["bbox"][1] + it["bbox"][3]) / 2)) for r in seen)]
        # the photograph of an article, the drawing of a tool: in their cell of the table
        cells = [c for it in items if it["kind"] == "table" for row in it["cells"] for c in row if c]
        for r, png in list(pictures):
            c = next((c for c in cells if (fitz.Rect(c["bbox"]) + (-1.5, -1.5, 1.5, 1.5)).contains(r)), None)
            if c:
                c.setdefault("pictures", []).append((r, png))
                pictures = [p for p in pictures if p[0] is not r]
        for r in [] if scan else [fitz.Rect(g["bbox"]) for g in s.graphics(index) if g["kind"] == "vector"]:
            c = next((c for c in cells if (fitz.Rect(c["bbox"]) + (0.4, 0.4, -0.4, -0.4)).contains(r)), None) if min(r.width, r.height) > 8 else None
            if c and c["text"]:                     # beside its words: a road sign, a coloured mark (not a box to tick, nor what is behind the words)
                mark = lambda ch: ch[0] in "■▪•" and abs(ch[1].x0 + ch[1].x1 - r.x0 - r.x1) < 3 and abs(ch[1].x1 - ch[1].x0 - r.width) < 3                  # noqa: E731
                if any(sign in "☐☑○●" and q.intersects(r) for q, sign in dots) or any(ch[1].intersects(r + (1, 1, -1, -1)) and not ch[0].isspace() and not mark(ch) for l in c["lines"] for ch in l):
                    continue
                shot = _shot(page, r)
                if any(mark(ch) for l in c["lines"] for ch in l):
                    if not _coloured(page, r):
                        continue
                    kept = [[ch for ch in l if not mark(ch)] for l in c["lines"]]
                    c["joins"] = [j for j, l in zip(c["joins"], kept) if l]
                    c["lines"] = [l for l in kept if l]
                    c["text"] = re.sub(r"[■▪•]\s*", "", c["text"], count=1)
                    for it in items:
                        if it["kind"] == "table":
                            it["rows"] = [[own["text"] if own is c else said for own, said in zip(*r)] for r in zip(it["cells"], it["rows"])]
            if c and abs(r) < abs(fitz.Rect(c["bbox"])) * 0.85 and not any(r.intersects(q) for q, _ in c.get("pictures", [])):
                c.setdefault("pictures", []).append((r, _shot(page, r)))
        for r in codes:
            c = next((c for c in cells if (fitz.Rect(c["bbox"]) + (0.4, 0.4, -0.4, -0.4)).contains(r)), None)
            if c and not any(r.intersects(q) for q, _ in c.get("pictures", [])):
                c.setdefault("pictures", []).append((r, _shot(page, r)))
        pix = None
        if scan or with_background or drawings:
            pix = page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM), alpha=False, annots=False)
    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy() if pix else None
    stables = []
    if scan and rgb is not None:
        try:
            stables = scan_tables(rgb, boxes=True)
        except Exception:
            stables = []
        # text inside a scanned table: Calamo's lines, else the scanner's words
        pieces = [(l["bbox"], l["text"]) for l in ink]
        if not ink:
            pieces = [(list(r), "".join(sp["text"] for l in b["lines"] for sp in l["spans"]).strip()) for r, b in blocks]
        for t in stables:
            rows, used = fill_table(t, pieces)
            if any(any(c for c in row) for row in rows):
                items.append({"kind": "table", "bbox": t["bbox"], "rows": rows})
                t["used"] = used
    bare = [t for t in stables if "used" not in t]              # (nothing written in it, or nobody read it: a picture)
    stables = [t for t in stables if "used" in t]
    used_boxes = [tuple(b) for t in stables for b in t.get("used", [])]
    for r, b in blocks:
        if tuple(r) not in used_boxes:
            items.append({"kind": "text", "bbox": list(r), "block": b})
    for g in LK.gather([l for l in ink if tuple(l["bbox"]) not in used_boxes]):       # (in order also where there are columns)
        q = [l["bbox"] for l in g]
        items.append({"kind": "read", "bbox": [min(b[0] for b in q), min(b[1] for b in q), max(b[2] for b in q), max(b[3] for b in q)], "lines": g})
    if rgb is not None:
        with s.lock:                                # (one with a colour of its own behind is no drawing on the paper)
            full = [] if scan else [_shown(page, d["rect"]) for d in PG.seen(page) if d.get("fill") and min(d["fill"]) < 0.985 and LK._solid(d)] if drawings else []
            shots = [(r, _shot(page, r) if any(abs(r & f) > abs(r) * 0.95 for f in full) else _cut(rgb, r)) for r in drawings]
        pictures += [(r, png) for r, png in shots if png is not None]
    for r, png in pictures:
        items.append({"kind": "image", "bbox": list(r), "png": png})
    recognised = bool(ink or blocks or stables)
    if scan and rgb is not None:
        if recognised:
            for t in bare:
                b = fitz.Rect(t["bbox"]) & R
                img = _cut(rgb, b + (-1, -1, 1, 1))
                if img is not None:
                    items.append({"kind": "image", "bbox": list(b), "png": img, "cut": True})
            # the drawings of the scan (stamps, logos, boxes) as pictures of their own
            for g in s.graphics(index):
                if g["kind"] != "scan":
                    continue
                b = fitz.Rect(g["bbox"])
                if any(abs(b & fitz.Rect(t["bbox"])) > abs(b) * 0.5 for t in stables + bare):
                    continue
                if sum(abs(q & b) for q in (fitz.Rect(l["bbox"]) + (-1, -1, 1, 1) for l in ink if l["text"].strip()) if q.intersects(b)) > abs(b) * 0.6:
                    continue                        # words, that are there as text
                img = _cut(rgb, b)
                if img is not None:
                    items.append({"kind": "image", "bbox": list(b), "png": img, "cut": True})
        else:
            # nothing to read (a photo): the page stays a picture
            items.append({"kind": "image", "bbox": list(R), "png": _png(Image.fromarray(rgb))})
    background = None
    if with_background and rgb is not None:
        text_boxes = [it["bbox"] for it in items if it["kind"] in ("ink", "text")]
        text_boxes += [list(b) for b in used_boxes]           # the text of the scanned tables too
        background = _without_text(rgb, text_boxes)
    if not scan:
        LK.side_bars(page, items, boxes)
    items = LK.reading_order(items, lambda it: it["bbox"], lambda it: it["kind"] == "text" and LK.tall(LK.said(it["block"]["lines"]))
                             or it["kind"] == "read" and LK.tall([(l["bbox"], l["text"]) for l in it["lines"]]))
    items = [p for it in items for p in ([it] if it["kind"] != "read" else
             [{"kind": "ink", "bbox": list(l["bbox"]), "line": l, "row": (id(it), n)} for n, row in enumerate(LK.whole_rows(it["lines"])) for l in row])]
    return items, {"scan": scan, "background": background, "size": (R.width, R.height), "panels": boxes, "uprights": [] if scan else ZN.uprights(page, trects, boxes), "paper": None if scan else LK.paper(page)}


def _piece(written, box, spans):
    """The characters of a line that is a piece of one of the page (a label, and the words after it), or None."""
    want = "".join("".join(sp["text"] for sp in spans).split())
    for l in written:
        if abs(l["bbox"].y0 - box.y0) < 6 and abs(l["bbox"].y1 - box.y1) < 6 and l["bbox"].x0 - 1 < box.x0 and box.x1 < l["bbox"].x1 + 1:
            chars = [c for c in l["chars"] if box.x0 - 0.5 < (c[1].x0 + c[1].x1) / 2 < box.x1 + 0.5]
            if "".join("".join(c[0] for c in chars).split()) == want:
                return chars
    return None


def _codes(page, tables, said):
    """The bar codes drawn piece by piece, and the square ones in the cells of the tables: boxes."""
    from .document import _shown
    out = []
    for d in PG.seen(page):
        r, ink = _shown(page, d["rect"]), d.get("fill")
        if not ink and d.get("color") and len(d["items"]) == 1 and d["items"][0][0] == "l" and r.width < 0.1:       # (a bar can be a thick line)
            thick = min(d.get("width") or 1, 5) / 2
            r, ink = r + (-thick, 0, thick, 0), d["color"]
        held = any(t.contains(r) and abs(r) < abs(t) * 0.2 for t in tables)
        if not ink or max(ink) > 0.4 or not held and not (r.height > 12 and r.width < r.height * 0.4):
            continue
        near, own = r + (-max(6, min(r.height * 0.2, 12)), -1, max(6, min(r.height * 0.2, 12)), 1), [r, len(d["items"]), abs(r), held]
        if len(out) > 300:
            return []
        for q in [q for q in out if q[0].intersects(near) and (held or abs(q[0].y0 - r.y0) < 1 and (abs(q[0].y1 - r.y1) < 1 or abs(q[0].y1 - r.y1) < min(q[0].height, r.height) * 0.35))]:
            out.remove(q)
            own = [own[0] | q[0], own[1] + q[1], own[2] + q[2], held]
        out.append(own)
    for one in out:                                 # (some bars go down between the figures under the others: these stay text)
        under = [b.y0 for b in said if one[0].intersects(b)]
        if under and one[1] > 14 and not one[3] and min(under) > one[0].y0 + one[0].height * 0.6:
            one[0] = fitz.Rect(one[0].x0, one[0].y0, one[0].x1, min(under))
    return [r for r, n, ink, _ in out if n > 14 and min(r.width, r.height) >= 12 and ink > abs(r) * 0.15 and not any(r.intersects(b) for b in said)]


def _held(page, box, said):
    """The drawings in a frame that holds words too (the square code of a ticket, a little logo): their
    boxes, without the frame itself, the lines and the plain coloured parts. said: the boxes of the words."""
    from .document import _shown
    if not any(abs(b & box) > abs(b) * 0.4 for b in said):
        return []
    out = []
    for d in PG.seen(page):
        r = _shown(page, d["rect"])
        if not box.contains(r) or r.width < 3 or r.height < 3 or abs(r) > abs(box) * 0.6 or any(abs(b & r) > abs(b) * 0.4 for b in said):
            continue
        near, own = r + (-4, -4, 4, 4), [r, len(d["items"]), {d.get("fill")}]
        for q in [q for q in out if q[0].intersects(near)]:
            out.remove(q)
            own = [own[0] | q[0], own[1] + q[1], own[2] | q[2]]
        out.append(own)
    # (a few plain shapes of some colours, one on the other, are a picture too: the table of a catalogue)
    return [r for r, n, fills in out if (n > 4 and min(r.width, r.height) >= 12 or n > 2 and len(fills) > 1 and min(r.width, r.height) >= 30) and not any(r.intersects(b) for b in said)]


def _row_ends(blocks):
    """The amounts at the end of a row of words ("Used   37 m3"): of the words, not of the chart beside them."""
    return [fitz.Rect(l["bbox"]) for _, b in blocks for l in b["lines"] if any(
        m["bbox"][2] < l["bbox"][0] and abs(m["bbox"][3] - l["bbox"][3]) < 2 and re.search(r"[^\W\d_]{3}", "".join(sp["text"] for sp in m["spans"])) for m in b["lines"])]


def _schemes(s, page, index, lines, tables, ends=()):
    """The drawings with words in them (a flow of steps with arrows, a figure with its letters), with the
    short words around them: boxes. ends: _row_ends()."""
    out = []
    all_ = [fitz.Rect(g["bbox"]) for g in s.graphics(index) if g["kind"] == "vector" and g["bbox"][2] - g["bbox"][0] > 40 and g["bbox"][3] - g["bbox"][1] > 30]
    for g in s.graphics(index):
        r = fitz.Rect(g["bbox"]) & page.rect
        if g["kind"] != "vector" or r.width < 40 or r.height < 30 or abs(r) > abs(page.rect) * 0.8 or any(r.intersects(t) for t in tables):
            continue
        if any(q.intersects(r) for q in lines) and LK.is_pie(page, r):      # with what each slice is, written around it
            box = r + (-1, -1, 1, 1)
            for q in lines:
                box |= q if q.width < r.width * 0.6 and q.intersects(r + (-q.height, -q.height, q.height, q.height)) else r
            out.append(box)
            continue
        inside = [q for q in lines if abs(q & r) > abs(q) * 0.4]
        if inside and len(inside) < 12 and _measured(page, r, inside):
            out.append(r + (-1, -1, 1, 1))
            continue
        if not inside or sum(map(abs, inside)) > abs(r) * 0.35 or any(q.width > r.width * 0.75 and q.width > 200 for q in inside) or not LK.is_diagram(page, r):
            continue
        box, along = r + (-1, -1, 1, 1), 0
        for q in lines:
            near = r + (-q.height * 1.2, -q.height * 1.2, q.height * 1.2, q.height * 1.2)
            mid = fitz.Point((q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2)
            if q.x1 < r.x0 + 2 and q in ends:
                continue
            axis = q.width < 40 and (0 <= r.x0 - q.x1 + 2 < q.height * 2.2 and r.y0 - q.height < mid.y < r.y1 + q.height        # the numbers along a chart
                                     or 0 <= q.y0 - r.y1 + q.height * 0.4 < q.height * 1.5 and r.x0 - q.height < mid.x < r.x1 + q.height)
            if (near.contains(q) or axis) and q.width < r.width * 0.2 and not any(_away(o, q) < _away(r, q) for o in all_):      # (not of the chart beside)
                box |= q
                along = max(along, q.height)
        for q in lines:                             # what the numbers are, under them ("Time (h)")
            if along and abs(q.height - along) < along * 0.12 and q.width < r.width * 0.4 and abs(q.x0 + q.x1 - r.x0 - r.x1) < r.width * 0.3 \
                    and -q.height * 0.5 < q.y0 - box.y1 < q.height * 0.6:
                box |= q
                break
        out.append(box)
    return out


def _measured(page, r, inside):
    """Is this the drawing of a thing with its measures, a number beside a thin line as long as it?"""
    held = _held(page, r, inside)
    if not held or any(q.width > r.width * 0.5 for q in inside):
        return False
    said = [(q, page.get_text("text", clip=q * page.derotation_matrix if page.rotation else q).strip()) for q in inside]
    thin = [q for q in (_shown_rect(page, d) for d in PG.seen(page, True) if d.get("color") and len(d["items"]) == 1 and d["items"][0][0] == "l") if r.contains(q)]
    return all(len(t) < 16 for _, t in said) and any(
        re.match(r"[^\W\d]?\s?[=:]?\s?\d[\d.,]*\s?(mm|cm|m|\"|\u2033)?$", t) and any(
            q.width < 2 and abs(q.height - h.height) < h.height * 0.2 and h.y0 - 9 < q.y0 and q.y0 < b.y0 and b.y1 < q.y1 and min(abs(b.x0 - q.x1), abs(b.x1 - q.x0)) < 14
            or q.height < 2 and abs(q.width - h.width) < h.width * 0.2 and h.x0 - 9 < q.x0 and q.x0 < b.x0 and b.x1 < q.x1 and min(abs(b.y0 - q.y1), abs(b.y1 - q.y0)) < 14
            for q in thin for h in held) for b, t in said)


def _shown_rect(page, d):
    from .document import _shown
    return _shown(page, d["rect"])


def _shot(page, r):
    return page.get_pixmap(clip=r * page.derotation_matrix if page.rotation else r, dpi=200, alpha=False, annots=False).tobytes("png")


def _away(r, q):
    """How far is one box from the other, sideways and up or down?"""
    return max(r.x0 - q.x1, q.x0 - r.x1, 0) + max(r.y0 - q.y1, q.y0 - r.y1, 0)


def _as_seen(page, pictures, drawings, blocks, tables, fades=()):
    """The pictures and the drawings of a digital page that say something only with what is on or
    around them become a picture of that part of the page, and their words are in it: a chart with
    its numbers, a picture under a drawing (the shadow of a shape of PowerPoint, else a black spot).
    -> (pictures, drawings, blocks)."""
    shot = lambda r: _shot(page, r)                                             # noqa: E731
    lines = [(fitz.Rect(l["bbox"]), "".join(sp["text"] for sp in l["spans"]).strip()) for _, b in blocks for l in b["lines"]]
    ends = _row_ends(blocks)
    whole, taken = [], list(fades)                  # (a badge on a shade is in its picture)
    charts = [r for r in drawings if r.width > 60 and r.height > 40]
    for r in drawings:
        box, found = fitz.Rect(r), []
        for q, text in lines:
            mid = fitz.Point((q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2)
            high = q.height
            side = r.y0 - high < mid.y < r.y1 + high and (0 <= r.x0 - q.x1 + 2 < high * 2.2 or 0 <= q.x0 - r.x1 + 2 < high * 2.2)
            foot = r.x0 - high < mid.x < r.x1 + high and 0 <= q.y0 - r.y1 + high * 0.4 < high * 1.5
            if len(text) < 16 and (side and not (q.x1 < r.x0 + 2 and q in ends) or foot) and not any(_away(o, q) < _away(r, q) for o in charts):       # (not of the chart beside)
                found.append(text)
                box |= q
        if len(found) > 3 and sum(any(c.isdigit() for c in t) for t in found) > 2 and r.width > 60 and r.height > 40 and not any(box.intersects(t) for t in tables):
            taken.append(box)
            pictures = pictures + [(box, shot(box))]
        else:
            whole.append(r)
    out = []
    for r, png in pictures:
        if any(r == t for t in taken):
            out.append((r, png))
            continue
        if any(t.contains(r) for t in taken):
            continue
        try:
            own = Image.open(io.BytesIO(png)).convert("RGBA").resize((48, 48))
            flat = Image.new("RGBA", own.size, "white")
            flat.alpha_composite(own)
            there = Image.open(io.BytesIO(shot(r))).convert("RGB").resize((48, 48))
            far = np.abs(np.asarray(flat.convert("RGB"), np.int16) - np.asarray(there, np.int16)).mean()
        except Exception:
            far = 0
        if far > 60:
            taken.append(r)
            png = shot(r)
        out.append((r, png))
    # shapes in a row, each over the edge of the next (boxes with arrows between them, and their shadows): one picture
    rows = []
    for r in sorted((r for r, _ in out), key=lambda r: r.x0):
        row = next((g for g in rows if any(r.intersects(q) and min(r.y1, q.y1) - max(r.y0, q.y0) > min(r.height, q.height) * 0.6
                                           and min(r.x1, q.x1) - max(r.x0, q.x0) < min(r.width, q.width) * 0.4 for q in g)), None)
        if row:
            row.append(r)
        else:
            rows.append([r])
    for row in rows:
        if len(row) > 2 and any(r == t for r in row for t in taken):
            box = fitz.Rect(row[0])
            for r in row:
                box |= r
            out = [(r, png) for r, png in out if not any(r == q for q in row)] + [(box, shot(box))]
            whole = [r for r in whole if not box.contains(r)]
            taken.append(box)
    if taken:
        kept = []
        for r, b in blocks:
            rest = [l for l in b["lines"] if not any(t.contains(fitz.Point((l["bbox"][0] + l["bbox"][2]) / 2, (l["bbox"][1] + l["bbox"][3]) / 2)) for t in taken)]
            if len(rest) < len(b["lines"]) and rest:
                r = fitz.Rect(rest[0]["bbox"])
                for l in rest:
                    r |= l["bbox"]
            if rest:
                kept.append((r, dict(b, lines=rest)))
        blocks = kept
    return out, whole, blocks


def _cut(rgb, box, zoom=ZOOM):
    """A graphic of the scan on a transparent background (the paper taken away)."""
    from .graphics import lift, paper_under
    H, W = rgb.shape[:2]
    x0, y0 = max(int(box.x0 * zoom), 0), max(int(box.y0 * zoom), 0)
    x1, y1 = min(int(round(box.x1 * zoom)), W), min(int(round(box.y1 * zoom)), H)
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    paper = paper_under(rgb, (x0, y0, x1, y1), band=4)
    rgba, mask = lift(rgb, (x0, y0, x1, y1), paper)
    if not mask.any():
        return None
    return _png(Image.fromarray(rgba, "RGBA"))


def _without_text(rgb, boxes, zoom=ZOOM):
    """The page with the letters of its text lines taken away (tables, drawings, the
    paper stay), as a PNG: the background of a slide or of a web page."""
    from .letters import erase_letters
    img = rgb.copy()
    H, W = img.shape[:2]
    for b in boxes:
        x0, y0 = max(int(b[0] * zoom) - 1, 0), max(int(b[1] * zoom) - 1, 0)
        x1, y1 = min(int(round(b[2] * zoom)) + 1, W), min(int(round(b[3] * zoom)) + 1, H)
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        # only the surroundings of the line: the paper is rebuilt from them
        h = y1 - y0
        cx0, cy0 = max(x0 - 2 * h, 0), max(y0 - h, 0)
        cx1, cy1 = min(x1 + 2 * h, W), min(y1 + h, H)
        ctx = img[cy0:cy1, cx0:cx1]
        try:
            patch, n, (a0, b0, a1, b1) = erase_letters(ctx, (x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0),
                                                       max((b[3] - b[1]) / 1.28, 6.0) * zoom)
        except Exception:
            patch = None
        if patch is not None:
            ctx[b0:b1, a0:a1] = patch
    return _png(Image.fromarray(img))


def text_size(line, lines, scale=1.0):
    """Font size (points) for a read line laid over its page (a slide, a web page): as tall
    as its letters, but never more than the usual line of the page (a box the OCR drew over
    two lines would come out huge) and never wider than its box."""
    x0, y0, x1, y1 = line["bbox"]
    hs = sorted(l["bbox"][3] - l["bbox"][1] for l in lines) or [y1 - y0]
    med = hs[len(hs) // 2]
    t = (line.get("text") or "").strip()
    size = min((y1 - y0) * 0.72, med * 0.85)
    if t:
        size = min(size, (x1 - x0) / (0.5 * len(t)))
    return max(5.0, size) * scale
