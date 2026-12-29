"""The text of a page with what it looks like, for the exports: every character with its font
and colour, the line under or through it and the colour behind it (which in a PDF are drawings),
the cells of the tables, the order in which the page is read."""
import copy
import itertools
import math
import re
from collections import Counter

import numpy as np
import pymupdf as fitz

from . import pages as PG
from .marks import _shown

FLAGS = fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_MEDIABOX_CLIP
LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st", "\xa0": " "}
# the bullets of Word and LibreOffice are signs of the fonts Symbol and Wingdings
SIGNS = {"\uf0b7": "•", "\uf0a7": "▪", "\uf0d8": "➢", "\uf0fc": "✓", "\uf0a8": "□", "\uf06f": "□", "\uf071": "□",
         "\uf076": "❖", "\uf0e0": "→", "\uf0e8": "➔", "\uf06e": "■", "\uf06c": "●", "\uf02d": "−", "\uf0fe": "☑", "\uf0fb": "✗"}
BLANK = re.compile(r"[^\W_].*_{6,}\s*$")          # a line that ends with a blank to fill in
LED = re.compile(r"[^\s.]\s*(\.{6,}|(\. ){5,})[\s\u2060\u200b]*(\w{1,5}|[€$]?\s*-?\d[\d.,]*\s*[€$%]?)\s*$")           # a line of an index, or of a price list: dots, and a number at the end
MARK = re.compile(r"^\s*(?!P\.\s?IVA|C\.\s?F\.|[npv]\.\s+[A-Z]{0,3}\d)([☐☑•◦▪■●○‣▷▶▸►➤✔∙·*–—➢✓❖□→➔-]|\(?\d{1,3}[.)]|\[\d{1,3}\]|[a-zA-Z][.)])(\s|$)")           # of an item of a list
_nothing = re.compile("[\u2060\u200b\ufeff]")           # signs without a shape (Typst puts one before the number of a page)
_control = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def plain(text):
    """The text as it is written: no joined letters, signs that every font has."""
    text = _control.sub("", text)
    text = "".join(LIGATURES.get(c) or SIGNS.get(c) or c for c in text)
    return shown(text[:-1]) + text[-1:]


_UP = str.maketrans("0123456789-\u2212", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b\u207b")


def with_powers(spans):
    """The text of a line, the small number above one written so: 10\u2076 is not 106, 2028\u00b9 (a note) not 20281."""
    text = ""
    for s in spans:
        up = s["text"].strip()
        if s["flags"] & 1 and re.fullmatch(r"[-\u2212]?\d{1,2}", up) and (len(up) == 1 or re.search(r"(?<!\d)10$", text)) and text[-1:].isdigit():
            text += s["text"].translate(_UP)
        else:
            text += s["text"]
    return text


def powers(page):
    """The words of a page with such a number: {as PyMuPDF gives it: as it is}. (Not where the same is written plainly too.)"""
    out, flat = {}, set()
    for b in page.get_text("dict", flags=FLAGS)["blocks"]:
        for l in b.get("lines", []):
            a, z = "".join(s["text"] for s in l["spans"]).split(), with_powers(l["spans"]).split()
            for p, q in zip(a, z) if len(a) == len(z) else ():
                if p != q:
                    out[p] = q
                else:
                    flat.add(p)
    return {p: q for p, q in out.items() if p not in flat}


def shown(text):
    """A hyphen for the one that some programs write at the end of a line, or inside a word: it is seen on
    the page, but as a letter it would not be (join puts the word together)."""
    return _nothing.sub("", text).replace("\xad", "-")


def _drawn(page):
    """(thin lines, coloured areas) of the page, in displayed coordinates."""
    rules, areas = [], []
    limit = abs(page.rect) * 0.6
    for d in PG.seen(page, True):
        r = _shown(page, d["rect"])
        color = d.get("fill") or d.get("color")
        if not color or r.width < 1:
            continue
        thick = max(r.height, (d.get("width") or 0) if d.get("color") else 0)
        if thick < 3 and r.width > 3:
            rules.append((r, thick, color))
        elif d.get("fill") and r.height > 4 and abs(r) < limit and _solid(d) and (d.get("fill_opacity") or 1) > 0.05:
            a = min(d.get("fill_opacity") or 1, 1)
            areas.append((r, tuple(1 - (1 - v) * a for v in d["fill"])))
    return rules, areas


def gauges(page, taken):
    """The little bars that say how much of something there is (the skills of a curriculum): a strip
    with another colour on a part of it, and no words on it (taken: where they are)."""
    strips, out = [], []
    for d in PG.seen(page, True):
        r = _shown(page, d["rect"])
        if d.get("fill") and 2 < r.height < 16 and r.width > r.height * 2 and _solid(d):
            strips.append((r, d["fill"]))
    for k, (r, color) in enumerate(strips):
        if r.width >= 40 and any(o != color and q.width < r.width - 1 and abs(q.x0 - r.x0) < 1 and abs(q.y0 - r.y0) < 1.5 and abs(q.y1 - r.y1) < 1.5 for q, o in strips[k + 1:]) \
                and not any(r.intersects(t) for t in taken):
            out.append(r)
    return out


def bars(page, taken):
    """The low bars of a chart, one under the other from the same side, of one colour (the high ones are drawings)."""
    some = {}
    for d in PG.seen(page, True):
        r = _shown(page, d["rect"])
        if d.get("fill") and 5 < r.height < 13 and r.width > 5 and min(d["fill"]) < 0.9 and _solid(d) and not any(r.intersects(t) for t in taken):
            some.setdefault((round(r.x0), round(r.height), tuple(d["fill"])), []).append(r)
    return [r for rs in some.values() if len(rs) > 2 and len({round(r.width) for r in rs}) > 2 and all(a.y1 + 1 < b.y0 < a.y1 + 30 for a, b in zip(rs, rs[1:])) for r in rs]


def _behind(seen, r, colors):
    """Which of these colours is behind a character (box r)? None for the white of the paper."""
    x0, y0 = max(int(r.x0 * 1.5), 0), max(int(r.y0 * 1.5), 0)
    part = seen[y0:max(int(r.y1 * 1.5) + 1, y0 + 1), x0:max(int(r.x1 * 1.5) + 1, x0 + 1)].reshape(-1, 3).astype(int)
    if not len(part):
        return None
    count = lambda c: int((np.abs(part - np.array([round(v * 255) for v in c])).max(1) < 14).sum())
    best = max(set(colors), key=count)
    return best if min(best) < 0.98 and count(best) > count((1, 1, 1)) else None


def _solid(d):
    """Does a drawing fill its box? (A border on one side, a frame, an arrow do not.)"""
    pts = []
    for it in d["items"]:
        if it[0] == "re":
            return True
        q = fitz.Quad(it[1]) if it[0] == "qu" else None
        pts += [q.ul, q.ur, q.lr, q.ll] if q else [fitz.Point(p) for p in it[1:]]
    area = abs(sum(a.x * b.y - b.x * a.y for a, b in zip(pts, pts[1:] + pts[:1]))) / 2
    return area > abs(fitz.Rect(d["rect"])) * 0.7


def _under_words(page, lines):
    """The rows of little squares the browsers draw under some words, dotted: [(box, thickness, colour)]. Not a longer
    one, to write on (dotted)."""
    out = []
    for box, thick, color in rows_of_dots(page):
        for l in lines:
            b = _shown(page, l["bbox"])
            if b.x0 - 1 < box.x0 and box.x1 < b.x1 + 1 and b.y1 - b.height * 0.35 < box.y0 < b.y1 + 2:
                out.append((box, thick, color))
                break
    return out


def _joined(rules):
    """A line drawn cell by cell is one."""
    out = []
    for r, t, color in sorted(rules, key=lambda q: (round(q[0].y0), q[0].x0)):
        last = out[-1] if out else None
        if last and last[2] == color and abs(last[0].y0 - r.y0) < 0.7 and abs(last[1] - t) < 0.5 and -1 < r.x0 - last[0].x1 < 1.5:
            last[0].x1 = max(last[0].x1, r.x1)
        else:
            out.append([fitz.Rect(r), t, color])
    return out


def rules_apart(page, lines, taken):
    """The lines drawn across the page that divide its parts (not those under a word, nor those
    of a table: taken = the boxes of the tables): [(box, thickness, colour)]."""
    out = []
    # (a line is an empty rectangle: intersects() is always false)
    meet = lambda r, q, by: r.x0 < q[2] + by and r.x1 > q[0] - by and r.y0 < q[3] + by and r.y1 > q[1] - by
    joined = _joined(_drawn(page)[0])
    thick = [[r, r.height, c] for r, c in _drawn(page)[1] if 3 <= r.height < 9 and r.width > max(60, r.height * 14) and not any(r.intersects(g) for g in gauges(page, []))]
    # (from 3 to 4 points: only between a title and its table, else it may be the upper side of a box)
    slim = [(_shown(page, d["rect"]), d["fill"]) for d in PG.seen(page, True) if d.get("fill") and 3 <= _shown(page, d["rect"]).height <= 4] if taken else []
    boxes = [_shown(page, d["rect"]) for d in PG.seen(page, True)]
    # (or alone: no side of a box from its ends, nor a ground beside it; well inside a frame it divides what is there)
    frames = [_shown(page, d["rect"]) for d in PG.seen(page, True) if d["type"] == "s" and not d.get("fill")]
    boxed = lambda r, q: any(f == q for f in frames) and q.x0 < r.x0 - 3 and q.x1 > r.x1 + 3 and q.y0 < r.y0 - 9 and q.y1 > r.y1 + 9        # noqa: E731
    thick += [[r, r.height, c] for r, c in [(_shown(page, d["rect"]), d["fill"]) for d in PG.seen(page, True) if d.get("fill") and 3 <= _shown(page, d["rect"]).height <= 4 and _solid(d)]
              if r.width > 60 and not any(q.height > 6 and q.y0 < r.y1 + 1.5 and q.y1 > r.y0 - 1.5 and q.x0 < r.x1 + 1.5 and q.x1 > r.x0 - 1.5 and not boxed(r, q) for q in boxes)
              and not any(r.intersects(g) for g in gauges(page, []))]
    thick += [[r, r.height, c] for r, c in slim if r.width > 60 and any(r.y0 < q[1] - 1 and abs(r.y1 - q[1]) < 2.5 and abs(r.x0 - q[0]) < 3 and abs(r.x1 - q[2]) < 3 for q in taken)]
    # (a short one in the middle of the page, alone, is an ornament between two parts)
    alone = lambda r: r.width > 28 and abs(r.x0 + r.x1 - page.rect.width) < 3 and r.y0 > 20 and not any(l["bbox"].y0 - 3 < r.y0 < l["bbox"].y1 + 3 for l in lines) \
        and not any(q.height > 6 and q.width < page.rect.width * 0.5 and q.x0 < r.x1 + 1.5 and q.x1 > r.x0 - 1.5 and q.y0 < r.y1 + 1.5 and q.y1 > r.y0 - 1.5 for q in boxes)        # noqa: E731
    for r, t, color in joined + thick:
        if r.width < 60 and not alone(r) or any(meet(r, q, 3) and not (t >= 3 and r.y0 < q[1] - 1 and r.y1 < q[1] + 2.5) for q in taken):        # (a thick one between a title and its table)
            continue
        # the one over the notes of a page touches the top of the first: it is before it
        top = min((l["bbox"].y0 for l in lines if l["bbox"].y0 <= r.y0 < l["bbox"].y0 + l["bbox"].height * 0.2 and l["bbox"].x0 < r.x1 and l["bbox"].x1 > r.x0), default=None)
        if top is not None:
            r = fitz.Rect(r.x0, top - 0.6 - r.height, r.x1, top - 0.6)
        if any(l["bbox"].y0 < r.y0 < l["bbox"].y1 + 3 and l["bbox"].x0 - 8 < r.x0 and r.x1 < l["bbox"].x1 + 8 for l in lines):
            continue
        # (a stronger piece of it is over a total)
        if not any(meet(r, q, 2.5) and not (t > w * 1.8 and r.width < q.width - 30 and r.x0 > q.x0 + 30) for q, w, _ in out):
            out.append((r, t, color))
    return out


def lined(page):
    """Every line drawn across the page, whole or made of dots, longer than 60 points."""
    return [r for r, _, _ in _joined(_drawn(page)[0]) + rows_of_dots(page) if r.width > 60]


def dotted(page, lines, taken):
    """The lines across the page made of dots, each a little square of its own (as the browsers draw them), to write
    on or between two parts: [(box, thickness, colour)]. Not those between a dish and its price."""
    out = []
    for box, thick, color in rows_of_dots(page):
        if box.width > 60 and not any(box.x0 < q[2] + 3 and box.x1 > q[0] - 3 and box.y0 < q[3] + 3 and box.y1 > q[1] - 3 for q in taken) \
                and (any(box.x0 - 3 < l["bbox"].x0 and l["bbox"].x1 < box.x1 + 3 and l["bbox"].y1 - l["bbox"].height * 0.3 < box.y0 < l["bbox"].y1 + 3 and l["bbox"].width < box.width - 6 for l in lines)    # (under what is written on it)
                     or not any(l["bbox"].y0 < box.y0 < l["bbox"].y1 + 2 and l["bbox"].x0 < box.x1 + 20 and l["bbox"].x1 > box.x0 - 20 for l in lines)):
            out.append((box, thick, color))
    return out


def rows_of_dots(page, least=15):
    """Little squares in a row, more than so many: [(box, thickness, colour)]."""
    rows, out = {}, []
    for d in PG.seen(page, True):
        r = _shown(page, d["rect"])
        if d.get("fill") and 0.3 < r.height < 2.4 and r.width < 2.4 and -0.4 < r.width - r.height < max(0.4, r.height * 1.1):
            rows.setdefault((round(r.y0, 1), d["fill"]), []).append(r)
    for (_, color), dots in rows.items():
        dots.sort(key=lambda r: r.x0)
        run = []
        for r in dots + [None]:
            if r and (not run or r.x0 - run[-1].x1 < max(r.width * 3, 3)):
                run.append(r)
                continue
            if len(run) > least:
                out.append((fitz.Rect(run[0].x0, run[0].y0, run[-1].x1, run[0].y1), run[0].height, color))
            run = [r] if r else []
    return out


def page_lines(page):
    """The lines of the page: {"bbox", "chars": [(character, box, span, look)]}, displayed
    coordinates; look = (underlined, struck, colour behind or None). "strip": the box of the colour
    behind a line, if it is wider than the line."""
    rules, areas = _drawn(page)
    text = PG.as_seen(PG.together(page.get_text("rawdict", flags=FLAGS)), page)["blocks"]
    rules, out, seen = _joined(rules + _under_words(page, [l for b in text for l in b.get("lines", [])])), [], None
    pale = lambda s: min(s["color"] >> 16, s["color"] >> 8 & 255, s["color"] & 255) > 200      # noqa: E731
    if areas or any(pale(s) for b in text for l in b.get("lines", []) for s in l["spans"]):      # what is really seen: an area may be cut or covered
        pix = page.get_pixmap(dpi=108, alpha=False, colorspace=fitz.csRGB)
        seen = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    night = seen is not None and all(max(seen[y, x]) < 130 for y in (2, -3) for x in (2, -3))        # (a sheet coloured dark)
    for b in text:
        for l in b.get("lines", []):
            box = _shown(page, l["bbox"])
            chars = [(c["c"], _shown(page, c["bbox"]), s, (fitz.Point(c["origin"]) * page.rotation_matrix).y)
                     for s in (dict(s, origin=tuple(fitz.Point(s["origin"]) * page.rotation_matrix)) for s in l["spans"])
                     if s.get("alpha", 255) > 0 for c in s["chars"]]
            if not chars:
                continue
            if l["dir"][0] > 0.9999 and not page.rotation:
                _spread(chars)
            size = max(s["size"] for _, _, s, _ in chars)
            near = [(r, t) for r, t, _ in rules if r.y1 > box.y0 and r.y0 < box.y1 + size and t < max(1.6, size * 0.13)
                    and r.x0 > box.x0 - size * 0.6 and r.x1 < box.x1 + size * 0.6]
            behind = [(r, c) for r, c in areas if r.intersects(box)]
            done, dark = [], None
            if any(pale(s) for _, _, s, _ in chars):
                # white words on a photograph: the colour of the photograph there, or they would not be seen on the paper
                part = seen[max(int(box.y0 * 1.5), 0):int(box.y1 * 1.5) + 1, max(int(box.x0 * 1.5), 0):int(box.x1 * 1.5) + 1].reshape(-1, 3)
                dark = tuple(float(round(v / 255, 2)) for v in np.median(part, 0)) if len(part) else None
                dark = dark if dark and max(dark) < 0.8 or dark and min(dark) < 0.5 else None
            elif night and max(max(s["color"] >> 16, s["color"] >> 8 & 255, s["color"] & 255) for _, _, s, _ in chars) < 130:
                # dark words in a light box of a dark sheet: without the light they would not be seen
                part = seen[max(int(box.y0 * 1.5), 0):int(box.y1 * 1.5) + 1, max(int(box.x0 * 1.5), 0):int(box.x1 * 1.5) + 1].reshape(-1, 3)
                light = tuple(float(round(v / 255, 2)) for v in np.median(part, 0)) if len(part) else (0,)
                dark = light if min(light) > 0.6 else None
            for c, r, s, base in chars:
                x, k = (r.x0 + r.x1) / 2, s["size"]
                on = [(q.y0 + q.y1) / 2 - base for q, _ in near if q.x0 - 0.5 <= x <= q.x1 + 0.5]
                under = [color for q, color in behind if q.x0 <= x <= q.x1 and q.y0 <= base - k * 0.3 <= q.y1]
                shade = _behind(seen, r, under) if under else None
                shade = dark if shade is None and dark and (pale(s) or min(dark) > 0.6) else shade
                done.append((c, r, s, (any(-0.02 * k < y < 0.33 * k for y in on), any(-0.45 * k < y < -0.12 * k for y in on), shade)))
            out.append({"bbox": box, "chars": done})
            shade = done[0][3][2]
            if shade is not None and l["dir"][0] > 0.9999 and all(q[3][2] == shade for q in done):       # alone on a strip, wider than its words
                strip = min((r for r, _ in behind if r.x0 < box.x0 - 3 and r.x1 > box.x1 + 3 and r.y0 < box.y0 + 1.5 and r.y1 > box.y1 - 1.5), key=abs, default=None)
                if strip and strip.width - box.width > 12 and strip.height < box.height * 2.2:
                    out[-1]["strip"] = strip
    for l in out:
        if l.get("strip") and any(o is not l and fitz.Point((o["bbox"].x0 + o["bbox"].x1) / 2, (o["bbox"].y0 + o["bbox"].y1) / 2) in l["strip"] for o in out):
            del l["strip"]
    return out


def _spread(chars):
    """Letters set wide, or tight, on purpose (a title): how much more there is after each, noted in their span as "spread"."""
    far = {}
    for a, b in zip(chars, chars[1:]):
        if a[2] is b[2] and not a[0].isspace() and not b[0].isspace():
            far.setdefault(id(a[2]), (a[2], [], a[1].height))[1].append(b[1].x0 - a[1].x1)
    for s, gaps, high in far.values():
        mid = sorted(gaps)[len(gaps) // 2]
        if len(gaps) > 2 and -0.3 < mid / max(high, 1) < -0.17 and sum(abs(g - mid) < high * 0.04 for g in gaps) > len(gaps) * 0.8:
            s["flags"] |= 2                         # upright letters made to slant by the browser: each box covers the next
        if len(gaps) > 2 and s["font"][:5] != "Type3" and s["size"] * 0.04 < abs(mid) and mid > s["size"] * -0.09 and sum(abs(g - mid) < max(s["size"] * 0.05, mid * 0.35) for g in gaps) > len(gaps) * (0.6 if mid > s["size"] * 0.1 else 0.8):
            s["spread"] = mid


def runs(chars):
    """Characters in a row put together: [(text, span, look)]; the spaces at the end go."""
    chars = list(chars)
    while chars and chars[-1][0].isspace():
        chars.pop()
    out = []
    # (a font whose letters are drawings comes in pieces, some letters each)
    alike = lambda p, q: p is q or p["font"][:5] == q["font"][:5] == "Type3" and abs(p["origin"][1] - q["origin"][1]) < 0.1 \
        and all(p[k] == q[k] for k in ("size", "color", "flags"))               # noqa: E731
    for c, _, s, look in chars:
        if out and alike(out[-1][1], s) and out[-1][2] == look:
            out[-1][0] += c
        else:
            out.append([c, s, look])
    return [(plain(t), dict(s, font="Arial") if any(c in SIGNS for c in t) else s, look) for t, s, look in out]


def script(pieces):
    """For each (text, span, look) of a line: ("super" | "sub" | "", the size it would have in the line)."""
    main = max((sp["size"] for t, sp, _ in pieces if t.strip()), default=0)
    full = [(n, sp["origin"][1]) for n, (t, sp, _) in enumerate(pieces) if t.strip() and sp["size"] == main]
    out = []
    for n, (said, sp, _) in enumerate(pieces):
        kind = ""
        if not any(q[0] < n for q in full) and len(re.sub(r"[\W\d_]", "", said)) > 2:
            out.append((kind, sp["size"]))          # (a small label before a name in large letters)
            continue
        # (against the letters beside it: those over the line of a fraction are higher than the rest)
        base = max((q for q in full if q[0] < n), default=min(full, default=None))
        base = base and base[1]
        # (some makers leave it nearly as large as the rest: well over or under the line it is one all the same)
        if base is not None and len(pieces) > 1 and (sp["size"] < main * 0.9 or sp["size"] < main and main * 0.2 < abs(sp["origin"][1] - base) < main * 0.6):
            if sp["flags"] & 1 and sp["origin"][1] < base + main * 0.02 or sp["origin"][1] < base - main * 0.12:
                kind = "super"
            elif base + main * 0.05 < sp["origin"][1] < base + main * (0.4 if sp["size"] < main * 0.9 else 0.6):
                kind = "sub"
        out.append((kind, main if kind else sp["size"]))
    return out


def blanks(page, lines, taken):
    """The lines drawn after a word of a form, to write on ("Data ______"), as signs of underlining:
    [(box, span)]. taken: the boxes of the tables."""
    out = []
    signs = lambda l, x0, x1: (fitz.Rect(x0, l["bbox"].y0, x1, l["bbox"].y1), {k: v for k, v in dict(               # noqa: E731
        l["chars"][0][2], text="_" * max(int((x1 - x0) / (l["chars"][0][2]["size"] * 0.556)), 1), rule=fitz.Rect(r), font="Arial", flags=0).items() if k != "chars"})
    rules = _drawn(page)[0]
    twin = lambda r: any(max(abs(q.x0 - r.x0), abs(q.x1 - r.x1)) < 1 and 8 < abs(q.y0 - r.y0) < 40 for q, _, _ in rules)       # noqa: E731
    label = lambda r, reach: any(0 < r.x0 - c[1].x1 < reach and c[0].strip() for l in lines if l["bbox"].y0 + l["bbox"].height * 0.6 < r.y0 < l["bbox"].y1 + l["bbox"].height * 0.3 for c in l["chars"])       # noqa: E731
    # (the lines of a form in rows and columns, each after its label: these may be far from it)
    lots = [r for r, t, _ in rules if r.width > 40 and t < 1.6 and twin(r) and label(r, 90)] if len(rules) < 400 else []
    grid = lambda r: any(q is r for q in lots) and any(q is not r and abs(q.y0 - r.y0) < 1 and min(abs(q.x0 - r.x1), abs(q.x1 - r.x0)) > 20 for q in lots)        # noqa: E731
    # the two lines over and under a sentence taken from the article, larger than the rest and in the middle
    usual = sorted(l["chars"][0][2]["size"] for l in lines if l["chars"])
    quoted = lambda r, color: r.width > 60 and any(max(abs(q.x0 - r.x0), abs(q.x1 - r.x1)) < 1 and 16 < abs(q.y0 - r.y0) < 160 and c == color and (some := [    # noqa: E731
        l for l in lines if min(q.y0, r.y0) < l["bbox"].y0 + 3 and l["bbox"].y1 - 3 < max(q.y0, r.y0) and l["bbox"].x0 > r.x0 - 1 and l["bbox"].x1 < r.x1 + 1])
        and all(l["chars"][0][2]["size"] > usual[len(usual) // 2] + 1 for l in some) for q, _, c in rules)
    for r, t, color in rules:
        if quoted(r, color):
            continue
        if r.width < 14 or t > 1.6 or any(r.x0 < q.x1 + 3 and r.x1 > q.x0 - 3 and r.y0 < q.y1 + 3 and r.y1 > q.y0 - 3 for q in taken):
            continue
        # under a word: a blank that has been filled in, if it comes after the words that ask for it and goes on empty
        row = [l for l in lines if l["bbox"].y0 + l["bbox"].height * 0.6 < r.y0 < l["bbox"].y1 + l["bbox"].height * 0.3]
        on = [(l, k) for l in row for k, c in enumerate(l["chars"]) if c[0].strip() and r.x0 - 1 < (c[1].x0 + c[1].x1) / 2 < r.x1 + 1]
        # (one of some under each other: a shorter word may be further from it)
        far = 90 if grid(r) else 30 if twin(r) else 12
        asks = any(-1 < r.x0 - c[1].x1 < far and c[0].strip() for l in row for c in l["chars"])
        # (the line under a row of a table comes cell by cell, each piece touching the next)
        cell = any(q is not r and abs(q.y0 - r.y0) < 1 and min(abs(q.x0 - r.x1), abs(q.x1 - r.x0)) < 2 for q, _, _ in rules)
        if on and asks and not cell:
            size = max(l["chars"][k][2]["size"] for l, k in on)
            a, b = min(l["chars"][k][1].x0 for l, k in on), max(l["chars"][k][1].x1 for l, k in on)
            at = sorted((l["chars"][k][1] for l, k in on), key=lambda q: q.x0)
            # (two amounts far from each other: the line over their total)
            if b - r.x1 < 2 and a - r.x0 > -2 and all(q.x0 - p.x1 < size * 3 for p, q in zip(at, at[1:])):
                for l in {id(l): l for l, _ in on}.values():
                    own = [k for q, k in on if q is l]
                    for k in range(min(own), max(own) + 1):
                        c = l["chars"][k]
                        l["chars"][k] = (*c[:3], (True, *c[3][1:]), *c[4:])
                if a - r.x0 > size * 1.1:
                    out.append(signs(on[0][0], r.x0, a))
                if r.x1 - b > size * 1.1:
                    out.append(signs(on[-1][0], b, r.x1))
                if a - r.x0 <= size * 1.1 >= r.x1 - b:      # (all of it is under the words)
                    out.append((fitz.Rect(r), {"text": "", "rule": fitz.Rect(r)}))
                continue
        # (nor is it one after the words of the panel beside)
        row = [l for l in lines if not (cell and r.x0 - l["bbox"].x1 > 14) and l["bbox"].y0 + l["bbox"].height * 0.6 < r.y0 < l["bbox"].y1 + 2 and any(c[0].strip() for c in l["chars"])]
        words = [[c[1] for c in l["chars"] if not c[0].isspace()] for l in row]
        if any(q.x0 < r.x1 - 1 and q.x1 > r.x0 + 1 for some in words for q in some):
            continue
        near = [(min(max(r.x0 - q.x1, q.x0 - r.x1) for q in some), l) for some, l in zip(words, row) if some]
        # (a word a little further away, if it is a label alone and not the line of a text beside it)
        after = any(0 < r.x0 - some[-1].x1 < some[-1].height * 2.2 and len(some) < 45 and not any(
            q is not l and abs(q["bbox"].x0 - l["bbox"].x0) < 3 and min(abs(q["bbox"].y0 - l["bbox"].y1), abs(l["bbox"].y0 - q["bbox"].y1)) < l["bbox"].height * 0.4
            for q in lines) for some, l in zip(words, row) if some)
        if not near or min(near, key=lambda n: n[0])[0] > (90 if grid(r) else 26 if after else 12):
            continue
        l = min(near, key=lambda n: n[0])[1]
        if r.width / (l["chars"][0][2]["size"] * 0.556) >= 2:
            out.append(signs(l, r.x0, r.x1))
    return out


def highlights(page, lines):
    """The coloured strips behind some words of a line (a highlighter), displayed coordinates."""
    out = []
    for r, color in _drawn(page)[1]:
        for l in lines:
            b = l["bbox"]
            if r.height < b.height * 1.6 and b.y0 < (r.y0 + r.y1) / 2 < b.y1 and r.x0 > b.x0 - 3 and r.x1 < b.x1 + 3 \
                    and any(c[3][2] == color for c in l["chars"]):
                out.append(r)
                break
    return out


def in_table(box, table):
    """Does this line belong to the table? One that begins in it does, also when it sticks out."""
    y = (box[1] + box[3]) / 2
    return any(table.contains(fitz.Point(x, y)) for x in ((box[0] + box[2]) / 2, box[0] + 2))


def join(before, after):
    """(the text before, what joins it to the text after) for two lines of one paragraph: a word cut
    at the end of a line is put together, Emilia-Romagna keeps its hyphen."""
    before = before.rstrip()
    if re.search(r"[^\W\d_][-\u00ad\u2010]$", before) and after[:1].isalpha():
        return (before[:-1] if after[0].islower() or before[-1] in "\u00ad\u2010" else before), ""      # (\u2010: put there by a browser)
    if re.search(r"\w[-\u2010]$|\d\u2013$", before) and after[:1].isdigit():
        return before, ""                           # a code, some years, from an hour to another
    return before, " "


def cut_word(before, after):
    """Does the line before end in the middle of a word?"""
    return bool(re.search(r"[^\W\d_]{2}[-\u00ad\u2010]\s*$", before)) and after[:1].islower()


def _cell_joins(lines, box):
    """What joins each line of a cell to the one before: "\\n" where the line before was ended by
    hand (an address), the next word would have fit."""
    if not lines:
        return []
    ends = [(l[0][1].x0, l[-1][1].x1, l[0][1].y0, l[0][1].y1) for l in lines]
    edge = max(min(min(e[0] for e in ends) - box.x0, box.x1 - max(e[1] for e in ends)), 0)
    if len({round(e[0]) for e in ends}) > 1 or edge > box.width * 0.2:      # lines in the middle: the room beside them is no margin
        edge = min(edge, 8)
    # lines that begin together, the longest as wide as the cell: it was made for them
    left, right = min(e[0] for e in ends) - box.x0, box.x1 - max(e[1] for e in ends)
    made = len(ends) > 2 and max(e[0] for e in ends) - min(e[0] for e in ends) < 0.5 and abs(left - right) < 0.5 and all(any(c[0].isspace() for c in l) for l in lines) \
        and max(e[1] for e in ends) - min(e[1] for e in ends) > 6 and box.width < 150
    out = [""]
    for k, l, p, q in zip(lines, lines[1:], ends, ends[1:]):
        text, high = "".join(c[0] for c in l), min(p[3] - p[2], q[3] - q[2])
        word = (text.split() or [""])[0]
        same = min(p[3], q[3]) - max(p[2], q[2]) >= high * 0.5
        fits = (q[1] - q[0]) * (len(word) + 1) / max(len(text), 1) < box.width - 2 * edge - (p[1] - p[0]) - high * 0.5
        big, other = (max((c[2]["size"] for c in t if c[0].strip()), default=1) for t in (k, l))
        if not same and (made or max(big, other) > min(big, other) * 1.15):
            out.append("\n")                        # a name and what is written small under it
            continue
        said = "".join(c[0] for c in k).strip()
        closed = len(lines) < 4 and re.search(r"(\)|\d\s?(k?g|m?l|cl|hg|%|\u20ac|pz|cm|mm))$", said) and said.count("(") == said.count(")") and said[:1].isupper() and (word[:1].isupper() or word.isdigit()) and max(len(said.split()), len(text.split())) < 7     # ("Frittata (2 uova)", "Bieta 200 g")
        # (the town of an address, the hours of another day)
        closed = closed or len(lines) < 5 and (NEW_LINE.match(text) or OWN_LINE.match(text) or FIRM.search(said) and word[:1].isupper())
        goes_on = re.search(r"\d[-\u2010]$", said) and word[:1].isdigit() or said.count("(") > said.count(")") and re.match(r"[^\s()]+\)", text) and not fits        # ("(codice 88-" and "410)", no item of a list)
        out.append(" " if same or goes_on or cut_word("".join(c[0] for c in k), text) or not (fits or closed or MARK.match(text)) else "\n")
    return out


def _cell_text(lines, joins):
    out = ""
    for l, j in zip(lines, joins):
        text = "".join(t for t, _, _ in runs(l))
        if j == " ":
            out, j = join(out, text)
        out += j + text
    return out


def cells_of(lines, rows):
    """What is written in each cell of a table: rows = [[box or None]] in displayed coordinates.
    Gives [[None or {"bbox", "lines": [characters], "joins": [what is before each line], "text"}]]. A line that runs over two cells
    (narrow columns) is divided between them; letters over a border or outside the table go with
    the ones before them."""
    out, boxes = [], [fitz.Rect(b) for row in rows for b in row if b]
    whole = fitz.Rect(boxes[0]) if boxes else fitz.Rect()
    for b in boxes:
        whole |= b
    places = []                                     # (line, {cell: its letters})
    for l in lines:
        if not in_table(l["bbox"], whole):
            continue
        at = []
        for c in l["chars"]:
            x, y = (c[1].x0 + c[1].x1) / 2, (c[1].y0 + c[1].y1) / 2
            at.append(next((k for k, b in enumerate(boxes) if b.x0 <= x < b.x1 and b.y0 <= y < b.y1), None))
        first = next((k for k in at if k is not None), None)
        if first is None:
            mid = fitz.Point((l["bbox"].x0 + l["bbox"].x1) / 2, (l["bbox"].y0 + l["bbox"].y1) / 2)
            first = min(range(len(boxes)), key=lambda k: max(boxes[k].x0 - mid.x, mid.x - boxes[k].x1, 0) + max(boxes[k].y0 - mid.y, mid.y - boxes[k].y1, 0))
        got = {}
        for c, k in zip(l["chars"], at):
            first = first if k is None else k
            got.setdefault(first, []).append(c)
        places.append(got)
    n = -1
    for row in rows:
        cells = []
        for box in row:
            if box is None:
                cells.append(None)
                continue
            box, n = fitz.Rect(box), n + 1
            got = []
            for place in places:
                inside = list(place.get(n, ()))
                while inside and inside[0][0].isspace():
                    inside.pop(0)
                while inside and inside[-1][0].isspace():
                    inside.pop()
                if inside:
                    got.append(inside)
            got = PG.by_rows(got, lambda c: c[0][1])
            joins = _cell_joins(got, box)
            cells.append({"bbox": box, "lines": got, "joins": joins, "text": _cell_text(got, joins)})
        # the names of the days with their number under them ("Lun / 2"): if one cell says that the number goes to a line of its own, all do
        two = [c for c in cells if c and len(c["lines"]) == 2 and re.fullmatch(r"[^\W\d_]{1,12}\.?\s\d{1,4}", " ".join(c["text"].split()))]
        if len(two) > 2 and len({c["joins"][1] for c in two}) > 1:
            for c in two:
                c["joins"] = ["", "\n"]
                c["text"] = _cell_text(c["lines"], c["joins"])
        out.append(cells)
    return out


def table_line(page, box):
    """(thickness, colour) of most of the lines a table is drawn with, or None."""
    found = {}
    for d in PG.seen(page):
        r = _shown(page, d["rect"])
        if r.x0 < box.x0 - 4 or r.y0 < box.y0 - 4 or r.x1 > box.x1 + 4 or r.y1 > box.y1 + 4 or 3 < min(r.width, r.height) and max(r.width, r.height) < 15:       # (a box to tick)
            continue
        if d.get("color") and d["type"] != "f":
            key, much = (round(d.get("width") or 0.5, 1), tuple(d["color"])), sum(abs(i[2].x - i[1].x) + abs(i[2].y - i[1].y) if i[0] == "l" else r.width + r.height for i in d["items"])
        elif d.get("fill") and min(r.width, r.height) < 3:
            key, much = (round(min(r.width, r.height), 1), tuple(d["fill"])), r.width + r.height
        else:
            continue
        found[key] = found.get(key, 0) + much
    return max(found, key=found.get) if found else None


def side_bars(page, items, panels):
    """The coloured bar down the left of a title or of a quotation: "bar" of the block of each text beside it,
    (thickness, colour, how far). panels: the boxes that have their own (zones.panels)."""
    bars = []
    for d in PG.seen(page):
        r = _shown(page, d["rect"])
        wide, color = (r.width, d["fill"]) if d.get("fill") and r.width > 0.9 else (d.get("width") or 0, d.get("color")) if d.get("color") and r.width < 0.5 else (0, None)
        if color and 0.9 < wide < 9 and 9 < r.height < abs(page.rect.height) * 0.7 and min(color) < 0.95 and not any(
                (p["bbox"] + (-2, -2, 2, 2)).contains(r) for p in panels) and not any(it["kind"] == "table" and fitz.Rect(it["bbox"]).intersects(r + (-3, 0, 3, 0)) for it in items):
            bars.append((r, wide, color))
    if len(bars) > 40:
        return
    # (the two sides of a frame are no bars: the outline of a table without lines between its columns)
    bars = [b for b in bars if not any(q is not b and q[2] == b[2] and abs(q[0].y0 - b[0].y0) < 1.5 and abs(q[0].y1 - b[0].y1) < 1.5 and abs(q[1] - b[1]) < 0.5
                                       and any(it["kind"] == "rule" and it["bbox"][0] < min(q[0].x0, b[0].x0) + 3 and it["bbox"][2] > max(q[0].x1, b[0].x1) - 3 and b[0].y0 - 3 < it["bbox"][1] < b[0].y1 + 3 for it in items) for q in bars)]
    for r, wide, color in sorted(bars, key=lambda b: b[0].x0):
        own = [it for it in items if it["kind"] == "text" and all(l["dir"][0] > 0.99 for l in it["block"]["lines"]) and 0 < it["bbox"][0] - r.x1 < 24
               and min(it["bbox"][3], r.y1) - max(it["bbox"][1], r.y0) > (it["bbox"][3] - it["bbox"][1]) * 0.8]
        # (it is of these texts only: not a line between two columns. A note beside another, that has the same bar, is)
        if own and max(it["bbox"][3] for it in own) - min(it["bbox"][1] for it in own) > r.height * 0.45 and not any(
                it["kind"] in ("text", "image") and 0 <= r.x0 - it["bbox"][2] < 24 and it["bbox"][1] < r.y1 and it["bbox"][3] > r.y0
                and (it.get("block") or {}).get("bar", (0, 0))[:2] != (wide, color) for it in items):
            for it in own:
                it["block"] = dict(it["block"], bar=(wide, color, it["bbox"][0] - r.x1))


def paper(page):
    """The colour the whole page is painted with, or None."""
    out = None
    for d in PG.seen(page):
        if d.get("fill") and _solid(d) and (d.get("fill_opacity") or 1) > 0.98 and abs(_shown(page, d["rect"]) & page.rect) > abs(page.rect) * 0.97:
            out = tuple(d["fill"])
    return out if out and min(out) < 0.985 else None


def cell_lines(page, cells):
    """The sides of the cells of a table (cells_of) that are drawn: "sides" of each cell, {side: (thickness,
    colour) or (thickness, colour, "dashed" or "dotted")}, and the colour behind each ("fill"). Many tables have lines under the rows only, or a thicker one above the totals."""
    flat, tall = [], []                             # (where, from, to, thickness, colour)
    side = min((c["bbox"].x0 for row in cells for c in row if c), default=0)
    for d in PG.seen(page):
        ink, wide = d.get("color") if d["type"] != "f" else None, d.get("width") or 0.5
        m, boxes = page.rotation_matrix, []
        for i in d["items"]:
            if i[0] == "l" and ink:
                boxes.append((fitz.Rect(i[1] * m, i[2] * m).normalize(), wide, ink))
            elif i[0] in ("re", "qu"):
                r = fitz.Rect(i[1] if i[0] == "re" else i[1].rect) * m
                if ink:
                    boxes += [(fitz.Rect(*q), wide, ink) for q in ((r.x0, r.y0, r.x1, r.y0), (r.x0, r.y1, r.x1, r.y1), (r.x0, r.y0, r.x0, r.y1), (r.x1, r.y0, r.x1, r.y1))]
                elif d.get("fill") and min(r.width, r.height) < 3:
                    boxes.append((r, min(r.width, r.height), d["fill"]))
        if not boxes and d.get("fill") and not ink:
            r = _shown(page, d["rect"])
            if min(r.width, r.height) < 3:
                boxes = [(r, min(r.width, r.height), d["fill"])]
            elif r.width < 7 and r.height > r.width * 2 and abs(r.x0 - side) < 2.5:
                tall.append((side, r.y0, r.y1, (round(r.width, 1), tuple(d["fill"]))))         # (a coloured mark at the left of some rows)
        broken = ink and re.search(r"\[\s*[\d.]", d.get("dashes") or "") or not ink and len(boxes) == 1 and len(d["items"]) > 24       # (the browsers draw the dashes one by one)
        for r, w, color in boxes:
            how = (round(w, 1), tuple(color), *(("dashed",) if broken else ()))
            if r.height < 3 and r.width > r.height + 0.3:
                flat.append(((r.y0 + r.y1) / 2, r.x0, r.x1, how))
            elif r.width < 3 and r.height > r.width + 0.3:
                tall.append(((r.x0 + r.x1) / 2, r.y0, r.y1, how))
            elif not ink and 0.3 < r.width < 2.4 and abs(r.width - r.height) <= 0.3:           # (a dot, and the space after it)
                how = (*how[:2], "dotted")
                flat.append(((r.y0 + r.y1) / 2, r.x0, r.x0 + r.width * 2, how))
                tall.append(((r.x0 + r.x1) / 2, r.y0, r.y0 + r.height * 2, how))

    def drawn(lines, v, a, b):
        found = {}
        for at, p, q, how in lines:
            if abs(at - v) < 2.5 and min(q, b) > max(p, a):
                found[how] = found.get(how, 0) + min(q, b) - max(p, a)
        return max(found, key=lambda k: (found[k] > (b - a) * 0.6, k[0], -sum(k[1]))) if sum(found.values()) > (b - a) * 0.6 else None
    areas = _drawn(page)[1]
    for c in (c for row in cells for c in row if c):
        q = c["bbox"]
        behind = [color for r, color in areas if abs(r & q) > abs(q) * 0.85]
        if behind and min(behind[-1]) < 0.985:
            c["fill"] = behind[-1]
        elif c.get("lines"):                        # a coloured label around the words, not the colour of the cell
            c["pill"] = any(abs(r) < abs(q) * 0.7 and r.width < q.width * 0.9 and q.contains(r) and any(fitz.Point((ch[1].x0 + ch[1].x1) / 2, (ch[1].y0 + ch[1].y1) / 2) in r for ch in c["lines"][0][:1]) for r, _ in areas)
        c["sides"] = {"top": drawn(flat, q.y0, q.x0, q.x1), "left": drawn(tall, q.x0, q.y0, q.y1),
                      "bottom": drawn(flat, q.y1, q.x0, q.x1), "right": drawn(tall, q.x1, q.y0, q.y1)}


def odd(a, b):
    """Are two lines written in another way: one in italics and smaller, a note under a name?"""
    p, q = ([sp for sp in l["spans"] if sp["text"].strip()] for l in (a, b))
    if not p or not q:
        return False
    if {sp["color"] for sp in p}.isdisjoint(sp["color"] for sp in q) and [{bool(sp["flags"] & 16 or "bold" in sp["font"].lower()) for sp in x} for x in (p, q)] in ([{True}, {False}], [{False}, {True}]):
        return True                                 # (the chords over the words of a song)
    if len(p) > 1 and len(p[0]["text"].strip()) == 1 and p[0]["text"].strip().isupper() and p[0]["size"] > max(sp["size"] for sp in p[1:]) * 1.6:
        p = p[1:]                                   # (the big first letter of an article)
    big, other = max(sp["size"] for sp in p), max(sp["size"] for sp in q)
    italic = [{bool(sp["flags"] & 2) for sp in x} for x in (p, q)]
    heavy = lambda x: {bool(sp["flags"] & 16 or "bold" in sp["font"].lower()) for sp in x}         # noqa: E731
    apart = {sp["color"] for sp in p}.isdisjoint(sp["color"] for sp in q) or heavy(p).isdisjoint(heavy(q))
    return max(big, other) > min(big, other) * (1.08 if italic in ([{True}, {False}], [{False}, {True}]) else 1.12 if apart else 1.25)


def voices(lines):
    """The lines (by id) that begin a voice of a list of definitions: one name after the other in bold,
    each with its explanation beside it, after the end of what is before."""
    heavy = lambda s: bool(s["flags"] & 16 or "bold" in s["font"].lower())          # noqa: E731
    out = []
    for p, l in zip([None, *lines], lines):
        spans = [s for s in l["spans"] if s["text"].strip()]
        n = next((k for k, s in enumerate(spans) if not heavy(s)), 0)
        before = "".join(s["text"] for s in p["spans"]).rstrip()[-1:] if p else "."
        if n and sum(len(s["text"]) for s in spans[:n]) < 40 and before in list(".:;!?") and spans[0]["text"].strip()[:1].isupper():
            out.append(l)
    # or the key of a timetable: a sign in bold and what it means, line after line
    keys = [[s for s in l["spans"] if s["text"].strip()] for l in lines]
    if len(lines) > 1 and all(len(k) > 1 and heavy(k[0]) and len(k[0]["text"].strip()) < 5 and not any(map(heavy, k[1:])) for k in keys):
        out = list(lines)
    # or a name and its value ("Comune: Tito"), line after line
    named = [l for l in lines if re.match(r"\s*[A-ZÀ-Ý][\w'’/. ]{1,40}(\([\w ]+\))?:\s*\S", "".join(s["text"] for s in l["spans"]))]
    if len(named) > 2 and len(named) >= len(lines) * 0.6:
        out += named
    lefts = [l["bbox"][0] for l in out]
    return {id(l) for l in out} if len(out) > 1 and max(lefts) - min(lefts) < 2 else set()


# a line that is an address and nothing else, and one that is the name of somebody with a title
_STREET = re.compile(r"\s*(?i:via|viale|v\.le|piazza|p\.zza|piazzale|corso|c\.so|largo|vico|contrada|c\.da)\s+(?:(?:del|dello|della|dei|degli|delle|di)\s+|(?:dell|d)['\u2019]\s?)?[A-Z\u00c0-\u00dd][^,;:]{2,40},?\s+(?:n\.\s?)?\d+(?:/?\w)?(?:\s?[,\u2013-]\s?(?:\d{5}\s+)?[A-Z\u00c0-\u00dd][\w'\u2019 ]+(?:\([A-Z]{2}\))?)?\s*")
_TITLED = re.compile(r"\s*(?i:prof|dott|dr|avv|ing|arch|geom|rag|sig)\.?(?:ssa|ra)?\.?\s+[A-Z\u00c0-\u00dd][\w'\u2019.]+(?:\s+[A-Z\u00c0-\u00dd][\w'\u2019.]+)+\s*")

# somebody in a list of who was there: "Guida Marta (genitore)"
_PRESENT = re.compile(r"(?:[A-Z\u00c0-\u00dd][\w'\u2019]+ ){1,3}[A-Z\u00c0-\u00dd][\w'\u2019]+ \([^()]{2,40}\)")
# "ridotto € 4,00"; who gave the degree in bold over it
_PRICED = re.compile(r"[^\W\d_][\w' \u2019/-]{2,24} (?:[€$£] ?\d[\d.]*(?:,\d\d)?|\d[\d.]*,\d\d ?[€$£])")
_SCHOOL = re.compile(r"(?:Universit[àa]|Istituto|Politecnico|Liceo|Accademia|Conservatorio|Scuola)\b")
# what a sign of a timetable stands for
_LEGEND = re.compile(r"(?:[\u2460-\u2473\u2776-\u277f\u24ea]|[|\u2020\u2021]) \s*[^\W\d_]{2}")


def aside(line, then):
    """Is one of these lines a note in brackets that stands by itself, and begins elsewhere (how something is said, in a script)?
    Or the second one an address under what somebody does, or the name of who signs, or are they two names of a list?"""
    said = ["".join(s["text"] for s in l["spans"]).strip() for l in (line, then)]
    if _LEGEND.match(said[1]) or all(re.match(r"[<>\u2264\u2265]\s?\d", t) for t in said):
        return True
    if all(_PRESENT.match(t) for t in said) or all(_PRICED.fullmatch(t) for t in said) or re.fullmatch(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", said[0]) or re.search(r"\S@[\w-]+(?:\.[\w-]+)+$", said[0]) and re.match(r"[A-Z\u00c0-\u00dd]\w", said[1]):
        return True
    bold = [[bool(s["flags"] & 16 or "bold" in s["font"].lower()) for s in l["spans"] if s["text"].strip()] for l in (line, then)]
    size, colour = ([[s[k] for s in l["spans"] if s["text"].strip()] for l in (line, then)] for k in ("size", "color"))
    if re.search(r"[^\W\d_]{3}[.!?]$", said[0]) and all(size) and max(size[1]) < min(size[0]) * 0.95 and set(colour[0]).isdisjoint(colour[1]):
        return True                                 # (when and where, small and grey under what is said of it)
    if all(size) and len(set(size[0])) == len(set(colour[0])) == 1 and size[0][0] < min(size[1]) * 0.95 and set(colour[0]).isdisjoint(colour[1]) and not set(bold[0]) - set(bold[1]) \
            and re.match(r"[^\Wa-z\d_]", said[1]) and not re.search(r"[,;:\-\u2010]$", said[0]):
        return True                                 # (who made a film, small and grey, and what it is about)
    if all(bold[0]) and bold[1] and not any(bold[1]) and re.match(r"\d{1,2}[.)]\s", said[0]) and re.search(r"[.?!)]$", said[0]) and re.match(r"[^\Wa-z\d_]", said[1]):
        return True                                 # (a question of a test, and what is to be filled in)
    if bold[0] and all(bold[0]) and bold[1] and not any(bold[1]) and said[0].isupper() and len(said[0].split()) > 1 and re.search(r"[^\W\d_]{4}$", said[0]) and re.match(r"[^\Wa-z\d_][a-z]+ [a-z]", said[1]) \
            and line["bbox"][2] - line["bbox"][0] < 24 * (line["bbox"][3] - line["bbox"][1]):
        return True                                 # (an office, and under it what it does)
    if bold[0][:1] == [True] and not any(bold[1]) and _SCHOOL.match(said[1]):
        return True
    if said[0][:1].isupper() and line["bbox"][2] - line["bbox"][0] < 24 * (line["bbox"][3] - line["bbox"][1]) and re.search(r"[^\W\d_]{4}$", said[0]):
        slant = [{bool(s["flags"] & 2) for s in l["spans"] if s["text"].strip()} for l in (line, then)]
        if _STREET.fullmatch(said[1]) or _TITLED.fullmatch(said[1]) and (slant in ([{True}, {False}], [{False}, {True}]) or all(bold[1]) and not any(bold[0])
                                                                         or re.fullmatch(r"(?:(?:Il|La|Lo)\s|L['\u2019]\s?)[A-Z\u00c0-\u00dd][\w'\u2019.]+(?:\s[\w'\u2019.]+){0,4}", said[0])):
            return True
    return abs(line["bbox"][0] - then["bbox"][0]) > line["bbox"][3] - line["bbox"][1] and any(t[:1] == "(" and t[-1:] == ")" and t.count("(") == 1 for t in said)


def with_initials(blocks):
    """The blocks of get_text "dict" with the big first letter of an article, many lines high, in
    the word it begins. The lines beside it know where it stands ("from")."""
    lines = [(k, l) for k, b in enumerate(blocks) for l in b.get("lines", []) if l["dir"][0] > 0.99 and l["spans"]]
    size = lambda l: max(s["size"] for s in l["spans"])      # noqa: E731
    say = lambda l: "".join(s["text"] for s in l["spans"]).strip()      # noqa: E731
    gone, new = set(), {}
    for _, big in lines:
        if not re.fullmatch(r"[^\W\d_]['\u2019]?", say(big)) or not say(big)[0].isupper():
            continue
        r, high = big["bbox"], size(big)
        beside = [(k, l) for k, l in lines if l is not big and 1.8 < high / size(l) < 9 and -1 < l["bbox"][0] - r[2] < high * 0.35
                  and r[1] - high * 0.2 < (l["bbox"][1] + l["bbox"][3]) / 2 < r[3]]
        first = min(beside, key=lambda t: t[1]["bbox"][1], default=None)
        # (the lines far from each other are a block each)
        rows = [l for k, l in lines if first and l is not big and l["bbox"][1] > first[1]["bbox"][1] - 1 and size(l) < high / 1.8 and abs(l["bbox"][0] - first[1]["bbox"][0]) < 2
                and (l["bbox"][1] + l["bbox"][3]) / 2 < r[3] + size(l)]
        if len(rows) < 2 or not re.match(r"['\u2019]?[^\W\d_]", say(first[1])):
            continue
        gone.add(id(big))
        for l in rows:
            new[id(l)] = dict(l, **{"from": r[0]})
        l = first[1]
        new[id(l)].update(initial=say(big), spans=[dict(l["spans"][0], text=say(big) + l["spans"][0]["text"].lstrip())] + l["spans"][1:])
    if not gone:
        return blocks
    out = []
    for b in blocks:
        if b.get("lines"):
            b = dict(b, lines=[new.get(id(l), l) for l in b["lines"] if id(l) not in gone])
            if not b["lines"]:
                continue
            box = fitz.Rect(b["lines"][0]["bbox"])
            for l in b["lines"]:
                box |= l["bbox"]
            b["bbox"] = tuple(box)
        out.append(b)
    return out


def one_line(row):
    """The line made by these pieces of a row (get_text "dict", with their "chars" or None)."""
    spans, chars = [], []
    for l in row:
        if spans and not spans[-1]["text"].endswith(" ") and not l["spans"][0]["text"].startswith(" "):
            spans[-1] = dict(spans[-1], text=spans[-1]["text"] + " ")
            if chars:
                c = chars[-1]
                chars.append((" ", fitz.Rect(c[1].x1, c[1].y0, c[1].x1, c[1].y1), *c[2:]))
        spans += l["spans"]
        chars += l.get("chars") or ()
    a, b = row[0]["bbox"], row[-1]["bbox"]
    return dict(row[0], spans=spans, bbox=(a[0], min(l["bbox"][1] for l in row), b[2], max(l["bbox"][3] for l in row)),
                chars=chars if all(l.get("chars") for l in row) else None)


def drawn_bullets(page):
    """The dots and little squares that a browser draws before the items of a list, and the empty
    boxes to tick of a form (they are not letters)."""
    out, cells, full = [], {}, []
    for d in PG.seen(page, True):                   # (the coloured cells of a table, some of them square, touch each other)
        if d.get("fill") and d["items"] and d["items"][0][0] == "re" and 5.5 < d["rect"].height < 40 and d["rect"].width > 5.5:
            r = _shown(page, d["rect"])
            cells.setdefault((round(r.y0), round(r.y1)), []).append(r)
    in_a_row = lambda r: any(abs(q.x0 - r.x1) < 0.3 for q in cells.get((round(r.y0), round(r.y1)), ())) + any(abs(q.x1 - r.x0) < 0.3 for q in cells.get((round(r.y0), round(r.y1)), ()))      # noqa: E731
    for d in PG.seen(page, True):
        r = _shown(page, d["rect"])
        if d.get("fill") and len(d["fill"]) == 3:   # (the colours of a legend)
            r.paint = sum(round(v * 255) << k for v, k in zip(d["fill"], (16, 8, 0)))
        tint = d.get("color") or d.get("fill")
        if tint and len(tint) == 3:
            r.tint = sum(round(v * 255) << k for v, k in zip(tint, (16, 8, 0)))
        square = abs(r.width - r.height) < 1 and d["items"] and d["items"][0][0] in ("re", "l")
        if d["type"] != "s" and 5.5 < r.width < 15 and square and d.get("fill"):
            if d["items"][0][0] == "re" and in_a_row(r) > 1:
                continue
            if min(d["fill"]) < 0.9:
                out.insert(0, (r, "■"))             # (before its border: the first is the one that counts)
            elif d.get("color"):
                out.append((r, "☐"))
        elif d["type"] == "s" and 5.5 < r.width < 8 and square:
            out.append((r, "☐"))
        elif 1.5 < r.width < 8 and abs(r.width - r.height) < 0.6 and all(i[0] in ("c", "re", "l") for i in d["items"]):
            out.append((r, "•" if d["items"][0][0] == "c" and d.get("fill") else "◦" if d["items"][0][0] == "c" else "▪"))
        elif d["type"] == "s" and 7 < r.width < 15 and abs(r.width - r.height) < 1 and d["items"]:
            out.append((r, "○" if all(i[0] == "c" for i in d["items"]) else "☐"))
        elif d.get("fill") and 7 < r.width < 15 and abs(r.width - r.height) < 1 and d["items"] and all(i[0] == "c" for i in d["items"]) and sum(d["fill"]) < 2 * len(d["fill"]):
            full.append(r)
    # (small circles on a row, each with its words after it, are to choose from too)
    if 1 < sum(sign == "◦" and r.width > 5.8 for r, sign in out) and len(out) < 400:
        said = [_shown(page, w[:4]) for w in page.get_text("words")]
        ring = [r for r, sign in out if sign == "◦" and r.width > 5.8 and any(1 < w.x0 - r.x1 < 9 and w.y0 < (r.y0 + r.y1) / 2 < w.y1 for w in said)]
        # (or one under the other, too large for the sign of a list)
        large = lambda r: any(1 < w.x0 - r.x1 < 9 and w.y0 < (r.y0 + r.y1) / 2 < w.y1 and r.width > w.height * 0.42 for w in said)       # noqa: E731
        out = [(r, "○" if sign == "◦" and any(r is q for q in ring) and any(q is not r and abs(q.width - r.width) < 0.5 and (abs(q.y0 - r.y0) < 1 or abs(q.x0 - r.x0) < 1 and large(r)) for q in ring) else sign) for r, sign in out]
    # (so are those in the columns of a table, each under the words that it stands for: some on a row, and some rows)
    small = [r for r, sign in out if sign == "◦" and r.width > 5.8] if len(out) < 400 else []
    if len(small) > 3:
        on = lambda r, test: sum(q is not r and abs(q.width - r.width) < 0.5 and test(q) for q in small)     # noqa: E731
        grid = {id(r) for r in small if on(r, lambda q: abs(q.y0 - r.y0) < 1 and abs(q.x0 - r.x0) > 20) and on(r, lambda q: abs(q.x0 - r.x0) < 1 and abs(q.y0 - r.y0) > 8)}       # noqa: B023
        out = [(r, "○" if id(r) in grid else sign) for r, sign in out]
    # (the one chosen, in a row or a column of circles to choose from)
    out += [(r, "●") for r in full if len(out) < 400 and any(s == "○" and abs(q.width - r.width) < 1.2 and (abs(q.y0 + q.y1 - r.y0 - r.y1) < 2 or abs(q.x0 + q.x1 - r.x0 - r.x1) < 2) for q, s in out)
            and not any(s in "○☑●" and q.contains(fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)) for q, s in out)]
    if any(sign == "○" for _, sign in out) and len(out) < 400:       # (a number in a circle is no circle to tick)
        said = [((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for w in page.get_text("words") if w[4].isalnum() and len(w[4]) < 3 and w[4] not in "xXvV"]
        said = [fitz.Point(q) * page.rotation_matrix for q in said]
        out = [(r, sign) for r, sign in out if sign not in "○●" or not any(r.contains(q) for q in said)]
    if any(sign == "■" for _, sign in out) and len(out) < 400:       # (nor is a coloured square with a sign in it, a warning, the one of a legend)
        said = [fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) * page.rotation_matrix for w in page.get_text("words") if len(w[4]) < 3 and w[4] not in "xXvV✓✔✗✘☑☒"]
        out = [(r, sign) for r, sign in out if sign != "■" or not any(r.contains(q) for q in said)]
    dark = [r for r, sign in out if sign in "■▪"] if len(out) < 400 else []
    if len(dark) > 5:                               # (nor are the squares of a code to scan, that touch each other)
        touch = lambda a, b, far=0.6: a is not b and abs(a.width - b.width) < 0.6 and max(a.x0 - b.x1, b.x0 - a.x1, a.y0 - b.y1, b.y0 - a.y1) < far     # noqa: E731
        code = [r for r in dark if any(touch(r, q) for q in dark)]
        if len(code) > 5:
            gone = {id(r) for r in dark if any(r is q or touch(r, q, r.width * 2.5) for q in code)}
            out = [(r, sign) for r, sign in out if id(r) not in gone]
    return _ticked(page, out) + _legend(page) if len(out) < 400 else []


def _legend(page):
    """The little coloured bars, wider than high, before the words of a legend: some on a row (or one under the other), each
    of a colour of its own and with its words right after it."""
    bars = []
    for d in PG.seen(page, True):
        r = _shown(page, d["rect"])
        if d.get("fill") and len(d["fill"]) == 3 and min(d["fill"]) < 0.9 and 10 < r.width < 40 and 4 < r.height < 13 and r.width > r.height + 3 and len(d["items"]) == 1 and d["items"][0][0] == "re":
            r.paint = sum(round(v * 255) << k for v, k in zip(d["fill"], (16, 8, 0)))
            bars.append(r)
    if not 1 < len(bars) < 60:
        return []
    words = [_shown(page, w[:4]) for w in page.get_text("words")]
    bars = [r for r in bars if any(1 < w.x0 - r.x1 < 12 and w.y0 < (r.y0 + r.y1) / 2 < w.y1 for w in words) and not any(w.intersects(r + (0.5, 0.5, -0.5, -0.5)) and (w & r).width > 2 for w in words)]
    return [(r, "■") for r in bars if any(q.paint != r.paint and abs(q.width - r.width) < 1 and abs(q.height - r.height) < 1 and (abs(q.y0 - r.y0) < 1 or abs(q.x0 - r.x0) < 1 and abs(q.y0 - r.y0) < 40) for q in bars)]


def _ticked(page, dots):
    """The dots of drawn_bullets, where a box or a circle with something drawn inside is one already ticked (☑, ●)."""
    boxes = [(r, sign) for r, sign in dots if sign in "☐○■" and r.width > 6.5]
    if not boxes:
        return dots
    light = lambda c: 1.0 if not c else sum(k * v for k, v in zip((0.3, 0.59, 0.11), c)) if len(c) == 3 else c[0]
    drawn = [(d, _shown(page, d["rect"])) for d in PG.seen(page, True)]
    drawn = [(d, q) for d, q in drawn if 2 < q.width < 18 and 2 < q.height < 18]
    out, gone = [], []
    for r, sign in sorted(boxes, key=lambda b: -b[0].width):
        if any(g.contains(r) for g in gone):
            continue
        near = r + (-1, -1, 1, 1)
        ground = next((light(d["fill"]) for d, q in drawn[::-1] if d.get("fill") and q.width > r.width * 0.92 and near.contains(q) and q.contains(r + (1.2, 1.2, -1.2, -1.2))), 1.0)
        marks = []
        for d, q in drawn:
            plain = d["items"][0][0] == "re" or all(i[0] == "l" and (abs(i[1].x - i[2].x) < 0.3 or abs(i[1].y - i[2].y) < 0.3) for i in d["items"])
            if not r.width * 0.25 < q.width < r.width * 1.1 or not (r + (-1.5, -2.5, 2.5, 1.5)).contains(q) or not r.contains(fitz.Point((q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2)):
                continue
            if q.width > r.width * 0.85 and (plain or sum(i[0] == "c" for i in d["items"]) > 3 and abs(q.width - q.height) < 0.5):
                continue                            # (the box itself, its border)
            if abs(light(d.get("fill") or d.get("color")) - ground) > 0.35:
                marks.append(q)
        bordered = any(d["type"] == "s" and near.contains(q) and q.width > r.width * 0.85 for d, q in drawn)
        if marks:
            out.append((r, "●" if sign == "○" else "☑"))
            gone.append(near)
        elif sign == "■" and any(q is not r and abs(q.y0 - r.y0) < 1 and abs(q.height - r.height) < 1 and s == "■" and getattr(q, "paint", None) != getattr(r, "paint", None) for q, s in boxes):
            out.append((r, "■"))                   # (the squares of a legend, each of a colour of its own, not to tick)
            gone.append(near)
        elif sign == "■" and ground > 0.6 and bordered:
            out.append((r, "☐"))                   # (an empty one, slightly coloured)
            gone.append(near)
    return out + [(r, sign) for r, sign in dots if not any(g.contains(r) for g in gone)]


def combs(page, lines):
    """The little boxes in a row, one for each letter of a tax code, still empty: a line (page_lines) of squares each."""
    boxes = {}
    for d in PG.seen(page):
        for i in d["items"] if d.get("color") and d["type"] != "f" else ():
            r = _shown(page, i[1] if i[0] == "re" else d["rect"])
            if 7 < r.width < 28 and 9 < r.height < 32 and r.height > r.width * 0.6 and (i[0] == "re" or len(d["items"]) == 4 and i is d["items"][0]):
                boxes.setdefault(round(r.y0), []).append(r)
    out = []
    like = next((l["chars"][0][2] for l in lines), None)
    for row in boxes.values() if like else ():
        run = []
        for r in sorted(row, key=lambda r: r.x0) + [None]:
            if run and r and abs(r.x0 - run[-1].x1) < 2.5 and abs(r.width - run[-1].width) < 1.5 and abs(r.y1 - run[-1].y1) < 1.5:
                run.append(r)
                continue
            if len(run) > 3:
                box = fitz.Rect(run[0].x0, run[0].y0, run[-1].x1, run[0].y1)
                if not any((q := l["bbox"]).x0 < box.x1 and q.x1 > box.x0 and box.y0 < (q.y0 + q.y1) / 2 < box.y1 for l in lines):
                    base = box.y1 - box.height * 0.2
                    span = dict({k: v for k, v in like.items() if k not in ("chars", "spread")}, text="☐" * len(run), size=min(round(run[0].width * 1.12 * 2) / 2, 20.0),
                                font="Arial", flags=0, color=0, origin=(box.x0, base), bbox=tuple(box))
                    out.append({"bbox": box, "chars": [("☐", fitz.Rect(q), span, (False, False, None)) + ((base,) if len(lines[0]["chars"][0]) > 4 else ()) for q in run]})
            run = [r] if r else []
    return out


def _painted(span, r, sign):
    """A sign drawn before some words, in the colour it has on the page and as large (a box to tick is often smaller than the letters)."""
    paint = getattr(r, "paint", None)
    if sign in "☐☑○●" and 4 < r.width < span["size"] * 0.75:
        span = dict(span, size=max(round(r.width * 1.3 * 2) / 2, span["size"] * 0.7))
    if sign == "■" and paint is not None and r.width > r.height + 3:
        return dict(span, color=paint, bar=r.width)         # (the bar of a legend)
    return span if paint is None or sign not in "■•▪" or paint == span.get("color") else dict(span, color=paint)


def with_bullets(lines, dots):
    """The lines of a block, each one with a dot drawn before it after a line that is that dot."""
    out = []
    for l in lines:
        q = l["bbox"]
        high = q[3] - q[1]
        dot = next(((r, c) for r, c in dots if (0 if c in "•◦▪" else -0.6) < q[0] - r.x1 < high * 1.6 and q[1] + high * 0.2 < (r.y0 + r.y1) / 2 < q[3] - high * 0.1), None)
        if dot and l["dir"][0] > 0.99 and not MARK.match("".join(s["text"] for s in l["spans"])):
            out.append(dict(l, spans=[_painted(dict(l["spans"][0], text=dot[1]), *dot)], bbox=(dot[0].x0, q[1], dot[0].x1, q[3]), chars=None))
        out.append(l)
    return out


def out_of_boxes(lines, dots):
    """(lines, dots) where what a browser writes inside a box to tick, a space or the letter that ticks it ("X"), is no
    longer at the head of the line: the box is an empty or a ticked one."""
    out, dots = [], list(dots)
    for l in lines:
        n, box = 0, next((k for k, (r, sign) in enumerate(dots) if sign in "☐○" and l["dir"][0] > 0.99 and r.width > 5.5 and r.x0 - 1 < l["bbox"][0] < r.x1
                          and l["bbox"][1] < (r.y0 + r.y1) / 2 < l["bbox"][3]), None)
        if box is not None and l.get("chars"):
            r, sign = dots[box]
            while n < len(l["chars"]) and (l["chars"][n][0].isspace() or (l["chars"][n][1].x0 + l["chars"][n][1].x1) / 2 < r.x1):
                n += 1
            mark = "".join(c[0] for c in l["chars"][:n]).strip()
            if mark in ("", "X", "x", "✓", "✔", "✗", "✘"):
                if mark:
                    dots[box] = (r, "●" if sign == "○" else "☑")
                if n == len(l["chars"]):
                    continue
                spans, left = [], n
                for sp in l["spans"]:
                    text, left = sp["text"][left:], max(left - len(sp["text"]), 0)
                    if text:
                        spans.append(dict(sp, text=text))
                l = dict(l, chars=l["chars"][n:], spans=spans, bbox=(l["chars"][n][1].x0, *tuple(l["bbox"])[1:]))
        out.append(l)
    return out, dots


def with_signs(lines, dots):
    """The lines of page_lines with the boxes to tick and the dots of a list drawn before their words as letters (in a table)."""
    dots = [(r, sign) for r, sign in dots if sign in "☐☑○●■•◦▪"]
    out = []
    for l in lines if dots else ():
        chars = []
        for c in l["chars"]:
            q, last = c[1], next((k[1].x1 for k in chars[::-1] if not k[0].isspace()), l["bbox"].x0 - 40)
            dot = None if c[0].isspace() else next((d for d in dots if q.y0 < (d[0].y0 + d[0].y1) / 2 < q.y1 and 0 <= q.x0 - d[0].x1 + 1 < q.height
                                                    and d[0].x1 > last), None)
            if dot:
                r = fitz.Rect(dot[0].x0, q.y0, dot[0].x1, q.y1)
                chars += [(dot[1], r, _painted(c[2], *dot), *c[3:]), (" ", fitz.Rect(r.x1, q.y0, q.x0, q.y1), *c[2:])]
            chars.append(c)
        out.append(dict(l, chars=chars, bbox=l["bbox"] | chars[0][1]))
    return out if dots else lines


def said(lines):
    """[(box, text)] of the lines of a block (get_text "dict")."""
    return [(l["bbox"], plain("".join(s["text"] for s in l["spans"])).strip()) for l in lines]


def apart(lines, box=lambda l: l["bbox"], text=lambda l: "".join(s["text"] for s in l["spans"])):
    """The lines of a block, divided where they are not one text: MuPDF puts in one block things
    that only follow each other in the file (the number of an invoice and the address on the
    other side, the cells of a row)."""
    out = []
    for l in lines:
        if out:
            p, q = box(out[-1][-1]), box(l)
            high, row = min(p[3] - p[1], q[3] - q[1]), _same_row(p, q)
            sign = MARK.fullmatch(text(out[-1][-1]).strip() + " ")
            if not (row and not sign and max(q[0] - p[2], p[0] - q[2]) > high * 1.5 or not row and (q[0] > p[2] + 1 or p[0] > q[2] + 1)):
                out[-1].append(l)
                continue
        out.append([l])
    rows = []                                       # (but the pieces of one row stay together)
    for part in out:
        if rows and len(part) == 1 and all(_same_row(box(l), box(part[0])) for l in rows[-1]):
            rows[-1].append(part[0])
        else:
            rows.append(part)
    # (from the left, also where a price on the right is the first in the file)
    return [sorted(part, key=lambda l: box(l)[0]) if all(_same_row(box(a), box(b)) and (box(a)[2] <= box(b)[0] + 1 or box(b)[2] <= box(a)[0] + 1)
                                                         for a, b in zip(part, part[1:])) else part for part in rows]


def big_beside(parts):
    """These parts of a text, with a price in large letters written far from some small lines, in the middle of their height, on its own."""
    out = []
    for part in parts:
        big = max(part, key=lambda l: l["spans"][0]["size"])
        rest = [l for l in part if l is not big]
        if 1 < len(rest) < 5 and big["spans"][0]["size"] > max(l["spans"][0]["size"] for l in rest) * 1.4 \
                and abs(big["bbox"][1] + big["bbox"][3] - min(l["bbox"][1] for l in rest) - max(l["bbox"][3] for l in rest)) < 5 \
                and max(big["bbox"][0] - max(l["bbox"][2] for l in rest), min(l["bbox"][0] for l in rest) - big["bbox"][2]) > 40:
            out += [[dict(l, item=True) if k else l for k, l in enumerate(rest)], [big]]
        else:
            out.append(part)
    return out


def question_apart(blocks, width, lines=lambda b: b, box=lambda l: l[0], text=lambda l: l[1], made=lambda b, some: some):
    """[(box, block)] with a question divided from its answers under it, when on its row, far on the right, there is
    something about it ("punti 2"): the two are a row then. lines(block), box(line), text(line), made(block, some of its lines)."""
    out = []
    for r, b in blocks:
        ls = lines(b)
        if len(ls) > 1 and not any(_same_row(box(ls[0]), box(l)) for l in ls[1:]):
            p, q = fitz.Rect(box(ls[0])), box(ls[1])
            high = p.height
            level = [o for o, c in blocks if c is not b and o.y0 < r.y1 - 1 and o.y1 > r.y0 + 1 and o.x0 > r.x1 + high]
            if high < q[3] - q[1] + 6 and q[0] - p.x0 > 6 and re.search(r"[?:.]\s*$", text(ls[0])) and len(level) == 1 and level[0].height < high * 1.4 and _same_row(p, level[0]) \
                    and level[0].width < high * 9 and level[0].x0 > width * 0.6:
                rest = fitz.Rect(box(ls[1]))
                for l in ls[2:]:
                    rest |= fitz.Rect(box(l))
                out += [(p, made(b, ls[:1])), (rest, made(b, ls[1:]))]
                continue
        out.append((r, b))
    return out


def after_blanks(blocks):
    """[(box, block)] with a full row that has some blanks to fill in ("Il giorno ____, in Potenza, ... incontrati il")
    and the lines it goes on with, that stand a little further down, as one text."""
    out = list(blocks)
    for a in blocks:
        row = a[1]["lines"]
        if len(row) < 2 or any(l["dir"][0] < 0.99 or not _same_row(row[0]["bbox"], l["bbox"]) for l in row) or not any(re.fullmatch("_+", s["text"].strip()) for l in row for s in l["spans"]):
            continue
        said, size = "".join(s["text"] for s in row[-1]["spans"]).strip(), row[0]["spans"][0]["size"]
        for b in blocks:
            text = "".join(s["text"] for s in b[1]["lines"][0]["spans"]).strip()
            if b is not a and a[0].width > size * 30 and said and said[-1] not in ".:;!?_" and text[:1].islower() and -size * 0.3 < b[0].y0 - a[0].y1 < size * 0.8 \
                    and abs(a[0].x0 - b[0].x0) < 1.5 and abs(a[0].x1 - b[0].x1) < size * 6 and abs(b[1]["lines"][0]["spans"][0]["size"] - size) < 0.3 and all(l["dir"][0] > 0.99 for l in b[1]["lines"]):
                k = next(k for k, o in enumerate(out) if o is a)
                out[k] = (a[0] | b[0], dict(a[1], lines=row[:-1] + [dict(row[-1], flows=True)] + b[1]["lines"]))
                out = [o for o in out if o is not b]
                break
    return out


def divided(parts, rules):
    """The parts of a block (apart) cut also where a line is drawn between two of their rows. rules: its boxes."""
    out = []
    for part in parts:
        out.append(part[:1])
        for a, b in zip(part, part[1:]):
            p, q = a["bbox"], b["bbox"]
            mid = [(r[1] + r[3]) / 2 for r in rules if r[0] < min(p[0], q[0]) + 3 and r[2] > max(p[2], q[2]) - 3]
            if any((p[1] + p[3]) / 2 < y < (q[1] + q[3]) / 2 and p[3] - (p[3] - p[1]) * 0.25 < y < q[1] + (q[3] - q[1]) * 0.25 for y in mid):
                out.append([b])
            else:
                out[-1].append(b)
    return out


def stretched(lines, box, one):
    """The lines of a block with the words of a justified row, that MuPDF gives as a line each where
    the spaces are wide, put together again. one([lines of a row]) -> the line they make."""
    rows = []
    for l in lines:
        if rows and _same_row(box(rows[-1][-1]), box(l)) and box(l)[0] > box(rows[-1][-1])[2]:
            rows[-1].append(l)
        else:
            rows.append([l])
    if len(rows) < 2 or len(rows) == len(lines):
        return lines
    out = []
    for k, row in enumerate(rows):
        high = box(row[0])[3] - box(row[0])[1]
        gaps = [box(b)[0] - box(a)[2] for a, b in zip(row, row[1:])]
        x0, x1 = box(row[0])[0], box(row[-1])[2]
        near = [(box(r[0])[0], box(r[-1])[2]) for r in rows[max(k - 1, 0):k + 2] if r is not row and len(r) == 1]
        if gaps and max(gaps) - min(gaps) < high * 0.35 and max(gaps) < high * (4 if len(gaps) > 1 else 2.5) \
                and any(abs(x1 - b) < 1.5 and -1.5 < x0 - a < high * 4 or
                        len(gaps) > 1 and max(gaps) - min(gaps) < 0.5 and abs(x0 - a) < 1 and b < x1 for a, b in near):
            out.append(one(row))
        else:
            out += row
    return out


def _same_row(p, q):
    return min(p[3], q[3]) - max(p[1], q[1]) >= min(p[3] - p[1], q[3] - q[1]) * 0.5


def raised_number(spans):
    """Does this line begin with a small raised number, as a note at the foot of a page?"""
    some = [s for s in spans if s["text"].strip()]
    return len(some) > 1 and re.fullmatch(r"\s*(\d{1,3}|[*†‡]{1,3})\s*", some[0]["text"]) is not None and some[0]["size"] < some[1]["size"] * 0.9 \
        and some[0]["origin"][1] < some[1]["origin"][1] - some[1]["size"] * 0.12


def set_right(rows):
    """The name and the address of who writes, some short lines [(box, text)] against the right margin."""
    ends, begins = ([q[k] for q, _ in rows] for k in (2, 0))
    return len(rows) > 2 and all(re.match(r"\s*[^\Wa-zà-ÿ_]", t) for _, t in rows) and max(ends) - min(ends) < 0.8 and len({round(x / 2) for x in begins}) > 2 and max(ends) - min(begins) < 260


def ended_by_hand(rows):
    """Do these centred lines, or set at the right, [(box, text)], end where who wrote them wanted? One of
    them says so for all: the first word of the next line would have fit in it."""
    wide = max(q[2] - q[0] for q, _ in rows)
    if any(re.fullmatch(r"[\s._\u2026]{6,}", t) for _, t in rows):
        return True                                 # who signs, over the dots
    if set_right(rows):
        return True
    for (p, _), (q, t) in zip(rows, rows[1:]):
        word = (t.split() or [""])[0]
        if word and p[2] - p[0] + (q[2] - q[0]) * (len(word) + 1) / len(t.strip()) <= wide + 0.5:
            return True
    return False


def fractions(page, lines, taken=()):
    """The formulas with a fraction: a short line with something centred above and below, on the row
    of what comes before or after it. The boxes of the whole formulas. taken: the boxes of the tables."""
    out = []
    for r, t, _ in _drawn(page)[0]:
        if not 3.5 < r.width < 220 or t > 1.6 or any((q + (-3, -3, 3, 3)).contains(r) for q in taken):
            continue
        mid = (r.x0 + r.x1) / 2
        ink = [(l, [c[1] for c in l["chars"] if not c[0].isspace()]) for l in lines if l["bbox"].y1 > r.y0 - 40 and l["bbox"].y0 < r.y0 + 40]
        within = lambda some: [q for q in some if q.x0 > r.x0 - 3 and q.x1 < r.x1 + 3]                 # noqa: E731,B023
        over = [q for _, some in ink for q in within(some) if q.y1 < r.y0 + q.height * 0.35 and q.y1 > r.y0 - q.height]
        under = [q for _, some in ink for q in within(some) if q.y0 > r.y0 - q.height * 0.35 and q.y0 < r.y0 + q.height]
        root = next((c[1] for l in lines for c in l["chars"] if c[0] == "\u221a" and abs(c[1].x1 - r.x0) < 1.5 and c[1].y0 - max(3, c[1].height * 1.2) < r.y0 < c[1].y1), None)
        if root and any(abs(q.x0 - root.x1) < 1.5 and k < 1.6 and 3 < r.y0 - q.y0 < 30 for q, k, _ in _drawn(page)[0]):
            root = None                             # (the line of a fraction under that of the root)
        if root and under:                          # (a root, whose sign and whose number are not on one line)
            own = [l["bbox"] for l, some in ink if any(q is o for q in some for o in under)]
            near = [l["bbox"] for l, some in ink if some and any(min(l["bbox"].y1, b.y1) - max(l["bbox"].y0, b.y0) > l["bbox"].height * 0.6 and max(l["bbox"].x0 - b.x1, root.x0 - l["bbox"].x1) < root.height * 1.2 for b in own)]
            box = fitz.Rect(root.x0, r.y0, r.x1, r.y1)
            for bar, thick, _ in _drawn(page)[0]:       # (a fraction in it: what is under its line too)
                if thick <= 1.6 and bar.width > 3.5 and r.x0 - 1 < bar.x0 and bar.x1 < r.x1 + 1 and 3 < bar.y0 - r.y0 < 30:
                    own += [l["bbox"] for l, some in ink if some and all(bar.x0 - 3 < q.x0 and q.x1 < bar.x1 + 3 and -q.height * 0.35 < q.y0 - bar.y0 < q.height for q in some)]
            for q in own + near:
                box |= fitz.Rect(q.x0, max(q.y0, r.y0), q.x1, q.y1)
            out.append(box + (-1, -0.5, 1, 1))
            continue
        # (not under a word, whose line is that of the words beside it)
        high = max((q.y1 for q in over), default=0)
        beside = [l for l, some in ink if any(q.y0 < r.y0 < q.y1 and high < q.y1 - q.height * 0.2 and (0 <= r.x0 - q.x1 + 1 < 12 or 0 <= q.x0 - r.x1 + 1 < 12) for q in some)]
        if not over or not under or not beside or any(abs((min(q.x0 for q in s) + max(q.x1 for q in s)) / 2 - mid) > 4 for s in (over, under)):
            continue
        if any(b.x0 - a.x1 > a.height * 1.6 for s in (over, under) for q in [sorted(s, key=lambda c: c.x0)] for a, b in zip(q, q[1:])):
            continue                                # (a thing and, far from it, how much of it: a row of a list over its line)
        letters = [c[1] for l, _ in ink for c in l["chars"] if c[0].isalnum() and (c[1].x0 > r.x1 - 1 or c[1].x1 < r.x0 + 1)]
        if any(abs(q.y1 - (max if s is over else min)(o.y1 for o in s)) < 1 and -1 < max(q.x0 - max(o.x1 for o in s), min(o.x0 for o in s) - q.x1) < q.height * 0.4 for s in (over, under) for q in letters):
            continue                                # (some letters of the text over the line of a root)
        box = fitz.Rect(r)
        for l, some in ink:
            if any(l is o for o in beside) or any(q is o for q in some for o in over + under):
                box |= l["bbox"]
        out.append(box + (-1, -1, 1, 1))
    k = 0
    while k < len(out):                             # (two in the same formula)
        j = next((j for j in range(k + 1, len(out)) if out[k].intersects(out[j])), None)
        if j is None:
            k += 1
        else:
            out[k] |= out.pop(j)
            k = 0
    return out


def is_diagram(page, box):
    """Is this drawing with words in it a scheme, that says something only as it is seen? One with
    arrows or slanted lines (not a box, a table, a chart with its axes)."""
    bars = []
    for d in PG.seen(page, True):
        r = _shown(page, d["rect"])
        if not (box + (-2, -2, 2, 2)).contains(r):
            continue
        if d["type"] == "s" and min(r.width, r.height) > 4 and max(r.width, r.height) > 40:       # the line of a chart
            ends = [(i[1], i[-1]) for i in d["items"] if i[0] in ("l", "c")]
            steps = sum(min(abs(a.x - b.x), abs(a.y - b.y)) > 0.7 for a, b in ends)
            if len(ends) == len(d["items"]) and abs(ends[0][0] - ends[-1][1]) > 40 and all(abs(a[1] - b[0]) < 0.5 for a, b in zip(ends, ends[1:])) and steps > len(ends) * 0.6:
                return True
        if len(d["items"]) > 6:
            continue
        if d.get("fill") and min(d["fill"]) < 0.95 and _solid(d) and min(r.width, r.height) > 3:
            bars.append(r)
        lines = [i for i in d["items"] if i[0] == "l"]
        slanted = [i for i in lines if abs(i[1].x - i[2].x) > 1.2 and abs(i[1].y - i[2].y) > 1.2]
        if d["type"] == "s" and len(lines) == len(d["items"]) < 3 and any(abs(i[1] - i[2]) > 25 for i in slanted):
            return True
        if d.get("fill") and len(lines) == len(d["items"]) in (3, 4) and slanted and 3 < max(r.width, r.height) < 14:
            return True
    # the bars of a chart: as wide as each other, on one line, each with its height (or the same lying down)
    for flat, wide, high in ((lambda r: r.y1, lambda r: r.width, lambda r: r.height), (lambda r: r.x0, lambda r: r.height, lambda r: r.width)):
        for one in bars:
            row = [r for r in bars if abs(flat(r) - flat(one)) < 1 and abs(wide(r) - wide(one)) < 1.5]
            if len(row) > 2 and len({round(high(r) / 2) for r in row}) > 2 and len({(round(r.x0), round(r.y1)) for r in row}) == len(row):
                room = box
                if flat(fitz.Rect(0, 0, 1, 2)) == 2:                    # (the line they stand on may be much longer than them)
                    room = fitz.Rect(min(r.x0 for r in row), min(r.y0 for r in row), max(r.x1 for r in row), row[0].y1)
                return sum(map(abs, row)) > abs(room) * 0.3             # (not the skills of a curriculum in its strip)
    return False


def is_pie(page, box):
    """Is this drawing a pie chart: slices of more colours around one point?"""
    tips = {}
    for d in PG.seen(page, True):
        lines = [i for i in d["items"] if i[0] == "l"]
        if not d.get("fill") or not 0 < len(lines) < 4 or not any(i[0] == "c" for i in d["items"]) or len(lines) + sum(i[0] == "c" for i in d["items"]) < len(d["items"]) \
                or not (box + (-2, -2, 2, 2)).contains(_shown(page, d["rect"])):
            continue
        for x, y in {(round(p.x), round(p.y)) for i in lines for p in i[1:3]}:
            tips.setdefault((x, y), set()).add(tuple(round(v, 2) for v in d["fill"]))
    return any(len(c) > 2 for c in tips.values())


def even(span):
    """Is it written with letters all as wide (Courier)?"""
    return bool(span["flags"] & 8) or bool(re.search(r"courier|consol|mono|menlo", span["font"], re.I))


def against_right(boxes):
    """Do these lines, more than two, end at the same place on the right and begin where they like? (The full
    stop or the hyphen at the end of a line may stick out a little: Typst, InDesign.)"""
    if len(boxes) < 3:
        return False
    x0, x1, high = [q[0] for q in boxes], [q[2] for q in boxes], boxes[0][3] - boxes[0][1]
    mid = sorted(x1)[len(x1) // 2]
    middles = [a + b for a, b in zip(x0, x1)]
    return max(x0) - min(x0) > high and max(middles) - min(middles) > 5 and all(abs(v - mid) < 1.6 or 0 < v - mid < high * 0.3 for v in x1)


PHONE = re.compile(r"\s*\+\d{1,3}[ \d./-]{6,}")         # (never the rest of a sentence, where the line before ends)


def verse(rows):
    """Are these lines, [(box, text)], a stanza? Short ones, most of which end with a comma or a stop."""
    if not 2 < len(rows) < 15 or max(len(t) for _, t in rows) > 60 or any(re.search(r"[-\u00ad\u2010]$", t.strip()) for _, t in rows):
        return False
    stops = sum(bool(re.search(r"[.,;:!?\u2026\u00bb\u201d]$", t.strip())) for _, t in rows[:-1])
    # (or some lines that go on in the next, and one that ends with a semicolon before the last: hardly ever in four short lines of prose)
    some = len(rows) > 3 and max(len(t) for _, t in rows) < 42 and any(t.rstrip().endswith(";") for _, t in rows[:-1]) and re.search(r"[.!?\u2026\u00bb\u201d]$", rows[-1][1].strip()) \
        and not any(re.search(r"[.:]\s", t) for _, t in rows)
    return (some or stops > 1 and stops >= (len(rows) - 1) * 0.6) and max(b[2] - b[0] for b, _ in rows) > 9 * (rows[0][0][3] - rows[0][0][1])


# what begins a line of its own: the postcode and the town of an address, the days of some opening hours
NEW_LINE = re.compile(r"\s*(?:\d{5}\s+[A-Z\u00c0-\u00dd][\w'\u2019]+(?:\s+[\w'\u2019]+){0,3}(?:\s+\(?[A-Z]{2}\)?)?\s*$"
                      r"|(?i:lun|mar|mer|gio|ven|sab|dom)(?:edi|edì|coledi|coledì|ato|enica|erdi|erdì|tedi|tedì|vedi|vedì|\.)?(?:\s*(?:[-\u2013,/ae]|e)\s*(?i:lun|mar|mer|gio|ven|sab|dom)\w*\.?)*[:,]?\s+(?:\d{1,2}[:.]\d\d|chius))")

# how to take a medicine ("S: ..."), or where and when something was written
OWN_LINE = re.compile(r"\s*(?:[A-Z]:\s+\S|[A-Z\u00c0-\u00dd][\w'\u2019]+,?\s(?:l[i\u00ec]\s|il\s)?\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\s*$)")

# a telephone number, or the day of a letter, and nothing else on the line
BY_ITSELF = re.compile(r"\s*(?:(?:\+|00)?\d{2,4}(?:[ ./-]\d{2,7}){1,4}|\d{1,2}[\u00b0\u00ba]? (?i:gen|feb|mar|apr|mag|giu|lug|ago|set|ott|nov|dic)[a-z]* \d{4})\s*$")

# the name of a firm, whole: what is under it is its address
FIRM = re.compile(r"\w.*\s(?:s\.?n\.?c|s\.?r\.?l\.?s?|s\.?p\.?a|s\.?a\.?s|s\.?s\.?d|a\.?s\.?d|a\.?p\.?s|onlus|soc\. coop|scarl|ltd|gmbh)\.?\s*$", re.I)

# the day of an appointment, at the beginning of its line: "19 dicembre, ore 18: ..."
_DAY = re.compile(r"\s*(?:\d{1,2}[\u00b0\u00ba]?\s+(?i:gen|feb|mar|apr|mag|giu|lug|ago|set|ott|nov|dic|jan|may|jun|jul|aug|sep|oct|dec)[a-z]*(?:\s+\d{4})?|\d{1,2}[/.]\d{1,2}(?:[/.]\d{2,4})?)\s*(?:[,:\u2013-]|ore\b)")


def dated(texts):
    """Which of these lines begin with the day of an appointment, each a line of its own? None, if only one does."""
    days = {k for k, t in enumerate(texts) if _DAY.match(t)}
    return days if len(days) > 1 and (min(days) == 0 or len(days) > 2) else set()


def by_hand(rows):
    """Is every one of these few lines, [(box, text)], a line of its own (an address, a number and
    its date), not a sentence that goes on? The next word would have fit, or they all begin as names
    and numbers do."""
    if verse(rows):
        return True
    if not 0 < len(rows) < 7:
        return False
    right, wide = max(r[2] for r, _ in rows), max(r[2] for r, _ in rows) - min(r[0] for r, _ in rows)
    if len(rows) > 1 and wide < max(230, 17 * (rows[0][0][3] - rows[0][0][1])) and all(re.match(r"\s*([^\Wa-zà-ÿ_]|\+\d|[*\u2022]{4}|(?:dal?|al?|dalle|alle|il|ogni) (?:\d|(?:lun|mar|mer|gio|ven|sab|dom)[a-zì]+\b)|(?:del|dal|al|n\.|nr\.|pag\.|rev\.|vers?\.) ?\d|(?:via|viale|vico|vicolo|corso|piazza|piazzale|largo|contrada|c\.da|strada|località|loc\.|fraz\.|c/o) [A-Z\d]|\S+@|www\.|http|[\w-]+(\.[\w-]+)*\.[a-z]{2,}(/\S*)?\s*$)", t) for _, t in rows):
        return True
    for (p, a), (q, b) in zip(rows, rows[1:]):
        word = (b.split() or [""])[0]
        if not (MARK.match(b) or PHONE.match(b) or (q[2] - q[0]) * (len(word) + 1) / max(len(b), 1) < right - p[2] - (p[3] - p[1]) * 0.5) or cut_word(a, b):
            return False
    return True


def gather(lines):
    """The lines read on a scan (dictionaries with "bbox", "text", "kind", "feat") put together by
    what they are part of, a paragraph or a column: [[line]], each in the order it is read. Two
    columns stay apart where the white strip between them goes on for some rows."""
    mid = lambda q: (q[1] + q[3]) / 2                                           # noqa: E731
    lines = sorted(lines, key=lambda l: mid(l["bbox"]))
    strips = []                                     # [x0, x1, y0, y1, rows]: white between two pieces of a row
    for k, l in enumerate(lines):
        a = l["bbox"]
        beside = [m["bbox"] for m in lines[max(k - 10, 0):k + 11] if m is not l and _same_row(a, m["bbox"]) and m["bbox"][0] > a[2] - 1]
        if not beside or len(l["text"].strip()) < 4:        # (the number of an item is no column)
            continue
        b = min(beside, key=lambda q: q[0])
        high = min(a[3] - a[1], b[3] - b[1])
        for s in strips:
            x0, x1 = max(s[0], a[2]), min(s[1], b[0])
            if x1 - x0 > high * 0.6 and a[1] - s[3] < high * 2.2:
                s[:] = [x0, x1, s[2], max(a[3], b[3]), s[4] + 1]
                break
        else:
            if b[0] - a[2] > high * 0.6:
                strips.append([a[2], b[0], min(a[1], b[1]), max(a[3], b[3]), 1])
    strips = [s for s in strips if s[4] > 3]
    groups = []                                     # [[x0, y0, x1, y1], lines]

    def fits(g, l):
        """Is this line the next one of the paragraph, or one more piece of its last row?"""
        (x0, _, x1, _), q, last = g[0], l["bbox"], g[1][-1]
        p = last["bbox"]
        high, was = q[3] - q[1], p[3] - p[1]
        if l.get("kind") != last.get("kind") or not 0.5 < high / max(was, 0.1) < 2:
            return False
        row = [m["bbox"] for m in g[1][-12:] if _same_row(m["bbox"], q)]
        if row:
            if any(max(q[0], r[0]) < min(q[2], r[2]) - 1 for r in row) or max(q[0] - x1, x0 - q[2]) > high * 4:
                return False
        elif not 0 < mid(q) - mid(p) < max(high, was) * 1.9 or q[0] < x0 - high * 3 or q[0] > x1 - high * 0.5 or q[2] > x1 + high * (40 if len(g[1]) == 1 else 4):
            return False
        a, b = (m.get("feat", {}).get("ink") for m in (l, last))
        if a is not None and b is not None and sum((float(v) - float(w)) ** 2 for v, w in zip(a, b)) ** 0.5 > 60:
            return False
        return not any(s[2] - 2 < mid(q) < s[3] + 2 and min(x0, q[0]) < (s[0] + s[1]) / 2 < max(x1, q[2]) for s in strips)
    for l in lines:
        q = l["bbox"]
        g = next((g for g in groups[:-13:-1] if fits(g, l)), None)
        if g:
            g[1].append(l)
            g[0] = [min(g[0][0], q[0]), min(g[0][1], q[1]), max(g[0][2], q[2]), max(g[0][3], q[3])]
        else:
            groups.append([list(q), [l]])
    out = []
    for _, group in groups:
        rows = []
        for l in group:
            if rows and _same_row(rows[-1][-1]["bbox"], l["bbox"]):
                rows[-1].append(l)
            else:
                rows.append([l])
        out.append([l for row in rows for l in sorted(row, key=lambda l: l["bbox"][0])])
    return out


def whole_rows(group):
    """The rows of a paragraph read on a scan, [[line]]: the pieces of a row (a justified one, with
    wide spaces) are together if they go from side to side of the paragraph."""
    x0, x1 = min(l["bbox"][0] for l in group), max(l["bbox"][2] for l in group)
    rows = []
    for l in group:
        if rows and _same_row(rows[-1][-1]["bbox"], l["bbox"]) and l["bbox"][0] > rows[-1][-1]["bbox"][2] - 1:
            rows[-1].append(l)
        else:
            rows.append([l])
    out = []
    for row in rows:
        high = row[0]["bbox"][3] - row[0]["bbox"][1]
        if len(row) > 1 and len(rows) > 2 and row[0]["bbox"][0] < x0 + high * 3 and row[-1]["bbox"][2] > x1 - high * 1.2 \
                and max(b["bbox"][0] - a["bbox"][2] for a, b in zip(row, row[1:])) < high * 6 and len(row[0]["text"].strip()) > 2:
            out.append(row)
        else:
            out += [[l] for l in row]
    return out


def tall(rows):
    """Is this text, [(box, line)], a paragraph? (Where there are some side by side the page has columns.)"""
    return sum(1 for (p, _), (q, _) in zip(rows, rows[1:]) if not _same_row(p, q)) > 1 and not by_hand(rows)


def _by_turns(left, right):
    """Are these two groups of boxes one lower than the other, by turns? The head of a letter: who writes
    on the left, below on the right who it is for, then the subject on the left again."""
    def spans(boxes):
        out = []
        for q in sorted(boxes, key=lambda q: q[1]):
            if out and q[1] <= out[-1][1]:
                out[-1][1] = max(out[-1][1], q[3])
            else:
                out.append([q[1], q[3]])
        return out
    a, b = spans(left), spans(right)
    both = sum(max(min(p[1], q[1]) - max(p[0], q[0]), 0) for p in a for q in b)
    rows = sorted(a + b)
    if max((q[0] - p[1] for p, q in zip(rows, rows[1:])), default=0) > 100:
        return False                                # (the foot of a column, and the head of the next)
    return both < 0.2 * min(sum(p[1] - p[0] for p in a), sum(q[1] - q[0] for q in b))


def reading_order(items, box, tall):
    """Items in the order they are read: from the top down, and one column after the other
    where the page has columns. box(item): its rectangle; tall(item): is it a paragraph of
    three lines or more? (The words of a form side by side are not columns.)"""
    items = PG.by_rows(items, box)

    def numbered(band):
        """The big number of a step, on the left of its title and of what it says, is read before them."""
        if len(band) == 2:
            p, q = box(band[1]), box(band[0])
            if p[2] - p[0] < 30 and p[2] < q[0] and q[1] < p[1] and p[3] < q[3] + 1:
                return band[::-1]
        return band

    def split(group):
        two = columns(group)
        if two and len(two[1]) > 1 and two[1][0] is group[0] and not tall(group[0]):
            # the total of a table over two boxes that begin together: it is set neither as the texts of the right one nor in its middle
            first, tops = box(group[0]), [min(box(i)[1] for i in side) for side in (two[0], two[1][1:])]
            x0, x1 = min(box(i)[0] for i in two[1][1:]), max(box(i)[2] for i in two[1][1:])
            if abs(tops[0] - tops[1]) < 3 and first[3] < tops[0] and first[0] > x0 + 12 and abs(first[0] + first[2] - x0 - x1) > 24:
                return None
        if two and len(group) > 3:
            # a line above or below both, that sticks into the strip, is of neither (a caption)
            strip = lambda a, b: min(box(i)[0] for i in b) - max(box(i)[2] for i in a)       # noqa: E731
            # (one of the first column, just a little longer than the others, and still far from the second)
            near = lambda it, two: strip([it], two[1]) > 12 and box(it)[0] < min(box(i)[0] for i in two[0]) + 12 and box(it)[2] < max(box(i)[2] for i in two[0]) + 16 and len(two[0]) > 4        # noqa: E731
            for it in (group[0], max(group, key=lambda i: box(i)[1])):
                rest = [i for i in group if i is not it]
                if all(box(i)[1] >= box(it)[3] - 1 for i in rest) or all(box(i)[3] <= box(it)[1] + 1 for i in rest):
                    other = [[i for i in side if i is not it] for side in two]
                    if all(other) and strip(*other) > strip(*two) + 6 and not near(it, other):
                        return None
                    # nor is one that goes across the strip between two of the other columns
                    more = columns(rest)
                    if more and box(it)[0] < max(box(i)[2] for i in more[0]) - 9 and box(it)[2] > min(box(i)[0] for i in more[1]) + 9:
                        return None
        if two and len(group) > 5:
            # what stands one over the other in the middle, over all the columns, comes before them (who directs, in a chart)
            first, last = min(box(i)[0] for i in group), max(box(i)[2] for i in group)
            foot = min(min(box(i)[1] for i in side) for side in sorted(two, key=lambda s: min(box(i)[1] for i in s))[1:])
            over = [i for i in group if box(i)[3] <= foot + 1]
            low = max((box(i)[3] for i in over), default=foot)
            if over and all(abs(box(i)[0] + box(i)[2] - first - last) < max(12, (last - first) * 0.06) for i in over) and all(box(i)[1] >= low - 1 for i in group if not any(i is o for o in over)):
                return None
        return two

    def columns(group):
        """(left, right) if a white strip divides the group and there are paragraphs on both sides."""
        if len(group) < 3:
            return None
        # three columns or more, as wide as each other, whose texts begin at different heights (a menu that goes on from one to the next)
        sides = {}
        for it in group:
            sides.setdefault(next((x for x in sides if abs(x - box(it)[0]) < 1), box(it)[0]), []).append(it)
        at = sorted(sides)
        step = [b - a for a, b in zip(at, at[1:])]
        if len(at) > 2 and min(map(len, sides.values())) > 2 and max(step) - min(step) < 2 and all(box(i)[2] < b for a, b in zip(at, at[1:]) for i in sides[a]):
            level = sum(any(abs(box(i)[1] - box(j)[1]) < 3 for x in at if x != a for j in sides[x]) for a in at for i in sides[a])
            line = min(box(i)[3] - box(i)[1] for i in group)
            if level < len(group) * 0.5 and sum(box(i)[3] - box(i)[1] > line * 1.6 for i in group) > len(group) * 0.4:
                return sides[at[0]], [i for a in at[1:] for i in sides[a]]
        # some names on a row, and under each what it is the name of, in some lines (what is fine, and what is not)
        heads = [i for i in group if abs(box(i)[1] - box(group[0])[1]) < 2]
        if 1 < len(heads) < 5 and len(group) == 2 * len(heads):
            line, heads = min(box(i)[3] - box(i)[1] for i in group), sorted(heads, key=lambda i: box(i)[0])
            under = sorted((i for i in group if not any(i is h for h in heads)), key=lambda i: box(i)[0])
            right = [box(h)[0] for h in heads[1:]] + [math.inf]
            if all(-2 < box(u)[0] - box(h)[0] < 20 and max(box(u)[2], box(h)[2]) < x - 4 and box(h)[3] - box(h)[1] < line * 1.6 and box(u)[3] - box(u)[1] > line * 1.55
                   and abs(box(u)[1] - box(under[0])[1]) < 2 and box(u)[1] > box(h)[3] - 2 for h, u, x in zip(heads, under, right)):
                return [heads[0], under[0]], heads[1:] + under[1:]
        reach = None
        for it in sorted(group, key=lambda it: box(it)[0]):
            x0, x1 = box(it)[0], box(it)[2]
            if reach is not None and x0 > reach + 4:
                left = [i for i in group if box(i)[2] <= reach]
                right = [i for i in group if box(i)[2] > reach]
                if _by_turns([box(i) for i in left], [box(i) for i in right]):
                    reach = max(reach, x1)
                    continue
                a, b = any(tall(i) for i in left), any(tall(i) for i in right)
                if a and b:
                    return left, right
                if a or b:
                    # short paragraphs beside long ones: columns if their rows are not those of the others
                    few, many = (right, left) if a else (left, right)
                    at = lambda i: (box(i)[1], (box(i)[1] + box(i)[3]) / 2, box(i)[3])       # noqa: E731
                    # (nor the years of a curriculum, each on the row where what was done then begins)
                    line = min(box(j)[3] - box(j)[1] for j in group)
                    starts = sum(any(abs(box(i)[1] - box(j)[1]) < 3 for j in many) for i in few)
                    if few is left and starts > 2 and starts > len(few) * 0.35 and all(box(i)[3] - box(i)[1] < line * 1.9 for i in few) and max(box(i)[2] - box(i)[0] for i in few) < 0.45 * max(box(j)[2] - box(j)[0] for j in many):
                        reach = max(reach, x1)
                        continue
                    if sum(all(abs(v - w) > 3 for j in many for v, w in zip(at(i), at(j))) for i in few) > 1:
                        return left, right
                    # or one of more lines, as wide as the long ones, that begins and ends where none of those does
                    wide, line = max(box(j)[2] - box(j)[0] for j in many), min(box(j)[3] - box(j)[1] for j in group)
                    if wide > 150 and any(box(i)[3] - box(i)[1] > line * 1.7 and abs(box(i)[2] - box(i)[0] - wide) < wide * 0.08 and all(abs(v - w) > 3 for j in many for v, w in zip(at(i), at(j))) for i in few):
                        return left, right
                elif min(len(left), len(right)) > 3:
                    # lines with wide spaces between them, each a paragraph of its own: two lists
                    # side by side, if hardly any row of one is a row of the other
                    few, many = sorted((left, right), key=len)
                    # (the round portrait or the big title of a card beside them is no row)
                    usual = sorted(box(i)[3] - box(i)[1] for i in group)[len(group) // 2]
                    row = [i for i in many if box(i)[3] - box(i)[1] < usual * 1.8]
                    more, many = len(few) < len(many), row if len(row) > 2 and len(group) < 11 else many
                    off = [min(((box(i)[1] + box(i)[3] - box(j)[1] - box(j)[3]) / 2 for j in many), key=abs) for i in few]
                    apart = sum(all(abs(box(i)[1] - box(j)[1]) > 3 and abs(box(i)[3] - box(j)[3]) > 3 for j in many) for i in few)
                    # (names with their address under them, in columns: one begins beside the middle of another)
                    line = min(box(i)[3] - box(i)[1] for i in group)
                    long = [[i for i in side if box(i)[3] - box(i)[1] > line * 1.9] for side in (left, right)]
                    straddle = [i for i in long[0] if any(box(j)[1] < box(i)[1] - 4 and box(j)[3] > box(i)[1] + 4 for j in long[1])]
                    if min(map(len, long)) > 2 and straddle and all(len(q) * 2 >= len(side) for q, side in zip(long, (left, right))) and not any(
                            abs(box(i)[1] - box(j)[1]) < 2 for i in straddle for j in right):
                        return left, right
                    if (apart > 0.7 * len(few) or sum(abs(v) > 1.8 for v in off) > max(5, 0.6 * len(few)) and max(off) - min(off) > 8) \
                            and (more or max(off) - min(off) > 2):         # (else small names beside large values)
                        return left, right
            reach = x1 if reach is None else max(reach, x1)
        return None

    def order(group):
        two = split(group)
        if two:
            return order(PG.by_rows(two[0], box)) + order(PG.by_rows(two[1], box))        # (without the rows of the other side)
        # bands: what a white line across the page divides
        bands, low = [], None
        for it in group:
            b = box(it)
            if low is None or b[1] >= low - 1:
                bands.append([it])
            else:
                bands[-1].append(it)
            low = b[3] if low is None else max(low, b[3])
        if len(bands) < 2:
            return numbered(group)
        out, i = [], 0
        while i < len(bands):
            for j in range(len(bands), i, -1):
                part = [it for b in bands[i:j] for it in b]
                if j - i < len(bands) and split(part):
                    # (a short line under two columns that end together, and then what is as wide as the page: the title of this)
                    if j < len(bands) and j - i > 1 and len(bands[j - 1]) == 1 and not tall(bands[j - 1][0]):
                        above, it = [q for b in bands[i:j - 1] for q in b], bands[j - 1][0]
                        two, high = split(above), box(it)[3] - box(it)[1]
                        if two and box(it)[1] - max(box(q)[3] for q in above) > high * 0.6 and abs(max(box(q)[3] for q in two[0]) - max(box(q)[3] for q in two[1])) < high * 1.7 and any(tall(q) for q in two[0]) and any(tall(q) for q in two[1]):
                            j, part = j - 1, above
                    out += order(part)
                    i = j
                    break
            else:
                out += numbered(bands[i])
                i += 1
        return out
    return order(items)


def by_cards(page, items, box, tall, sides=None):
    """reading_order(), but what is in a box drawn on the page (the cards of a catalogue, side by
    side) is read before the next box. Not the cells of a table, that touch each other, nor a
    coloured column of it, whose rows go on outside. sides: where the text of the page begins and ends."""
    from .zones import panels
    if page.rotation or len(items) < 3:
        return reading_order(items, box, tall)
    # a box with round corners on a slide, with some texts in it, beside the others (no panel, for its many curves): one side after the other
    for r in (d["rect"] for d in PG.seen(page) if d.get("fill") and min(d["fill"]) < 0.95 and len(d["items"]) > 7 and any(i[0] == "c" for i in d["items"])):
        if r.width < 60 or r.height < 40 or abs(r) > abs(page.rect) * 0.5:
            continue
        own = [it for it in items if (r + (-1, -1, 1, 1)).contains(fitz.Rect(box(it)))]
        near = [it for it in items if not any(it is q for q in own) and box(it)[3] > r.y0 + 2 and box(it)[1] < r.y1 - 2]
        over, under = [it for it in items if box(it)[3] <= r.y0 + 2], [it for it in items if box(it)[1] >= r.y1 - 2]
        left, right = all(box(it)[2] < r.x0 for it in near), all(box(it)[0] > r.x1 for it in near)
        column = not any(box(a)[2] <= box(b)[0] and min(box(a)[3], box(b)[3]) > max(box(a)[1], box(b)[1]) for a in near for b in near)        # (nothing beside each other in it)
        if len(own) > 1 and near and column and (left or right) and len(own) + len(near) + len(over) + len(under) == len(items) \
                and not any(max(abs(box(a)[1] - box(b)[1]), abs(box(a)[3] - box(b)[3])) < 1.5 for a in own for b in near):
            return [it for part in ((over, near, own, under) if left else (over, own, near, under)) if part for it in (reading_order(part, box, tall) if part is own else by_cards(page, part, box, tall, sides))]
    if len(items) < 4:
        return reading_order(items, box, tall)
    # the name and the menu of a site, a row over a line from side to side: of no column
    x0, x1 = min(box(it)[0] for it in items), max(box(it)[2] for it in items)
    for r in sorted((d["rect"] for d in PG.seen(page) if d["rect"].height < 3 and d["rect"].width > (x1 - x0) * 0.9), key=lambda r: r.y0)[:1]:
        head = [it for it in items if box(it)[3] < r.y1 + 1]
        rest = [it for it in items if box(it)[1] > r.y0 - 1]
        if len(head) > 1 and len(head) + len(rest) == len(items) and max(box(it)[1] for it in head) < min(box(it)[3] for it in head):
            return sorted(head, key=lambda it: box(it)[0]) + by_cards(page, rest, box, tall)
    # what is over a line from side to side is read before what is under it (the slip at the foot of a bill)
    sides = sides or (x0, x1)
    for r in sorted((d["rect"] for d in PG.seen(page) if d["rect"].height < 3 and d["rect"].x0 < sides[0] + 6 and d["rect"].x1 > sides[1] - 6), key=lambda r: r.y0):
        head, rest = [it for it in items if box(it)[3] < r.y1 + 1], [it for it in items if box(it)[1] > r.y0 - 1]
        if len(head) > 1 and len(rest) > 1 and len(head) + len(rest) == len(items):
            name = max(head, key=lambda it: box(it)[1])         # (a title with its line goes with what is under it)
            if len(head) > 2 and r.y0 - box(name)[3] < 6 and abs(box(name)[0] - sides[0]) < 3 and all(it is name or box(it)[3] < box(name)[1] + 1 for it in head):
                head, rest = [it for it in head if it is not name], [name, *rest]
            return by_cards(page, head, box, tall, sides) + by_cards(page, rest, box, tall, sides)
    # two columns whose parts have a line under their name, as wide as the column, not all at the same heights (a menu)
    lines = [r for r in (d["rect"] for d in PG.seen(page) if d["rect"].height < 3) if (x1 - x0) * 0.3 < r.width < (x1 - x0) * 0.52]
    one, two = [r for r in lines if abs(r.x0 - x0) < 4], [r for r in lines if abs(r.x1 - x1) < 4]
    if min(len(one), len(two)) < 2:                 # (the text of the second one never comes to its side: two columns as wide)
        lines = [r for r in (d["rect"] for d in PG.seen(page) if d["rect"].height < 3) if (x1 - x0) * 0.3 < r.width < (x1 - x0) * 0.62] or [fitz.Rect()]
        first = min(lines, key=lambda r: r.x0)
        one, two = [r for r in lines if abs(r.x0 - first.x0) < 1], [r for r in lines if 4 < r.x0 - first.x1 < 60 and abs(r.width - first.width) < 3]
        one, two = (one, two) if len(one) + len(two) == len(lines) else ([], [])
    if min(len(one), len(two)) > 1 and max(r.x1 for r in one) < min(r.x0 for r in two) - 4 and max(r.x1 for r in one) - min(r.x1 for r in one) < 2 and max(r.x0 for r in two) - min(r.x0 for r in two) < 2 \
            and any(all(abs(r.y0 - q.y0) > 3 for q in other) for some, other in ((one, two), (two, one)) for r in some):
        top, a, b = min(r.y0 for r in one + two), one[0].x1, two[0].x0
        cross = [it for it in items if box(it)[0] < a - 5 and box(it)[2] > b + 5]
        low = min((box(it)[1] for it in cross if box(it)[1] > top), default=math.inf)
        over = [it for it in items if box(it)[3] < top - 6]
        start = min((box(it)[1] for it in items if box(it)[2] < b - 2 and not any(it is q for q in over)), default=0)
        over = [it for it in over if box(it)[0] < a + 2 or box(it)[3] < start + 0.5]        # (the end of what is said at the foot of the first column)
        under = [it for it in items if box(it)[1] >= low - 1]
        sides_ = [[it for it in items if test(it) and not any(it is q for q in over + under)] for test in (lambda it: box(it)[2] < b - 2, lambda it: box(it)[0] > a + 2)]
        if all(len(s) > 3 for s in sides_) and len(over) + len(under) + sum(map(len, sides_)) == len(items):
            return [it for part, f in ((over, by_cards), (sides_[0], None), (sides_[1], None), (under, by_cards)) if part
                    for it in (f(page, part, box, tall, sides) if f else reading_order(part, box, tall))]
    # two columns with a line between them
    seen = [d["rect"] for d in PG.seen(page)]
    for r in (r for r in seen if r.width < 3 and r.height > 60 and x0 + 40 < r.x0 < x1 - 40):
        over, under = [it for it in items if box(it)[3] < r.y0 + 2], [it for it in items if box(it)[1] > r.y1 - 2]
        one, two = ([it for it in items if test(it) and box(it)[3] >= r.y0 + 2 and box(it)[1] <= r.y1 - 2] for test in (lambda it: box(it)[2] < r.x0 + 1, lambda it: box(it)[0] > r.x1 - 1))      # noqa: B023
        # (the stub of a ticket, of another colour, has fewer texts)
        stub = any(q.width > 60 and abs(q.y0 - r.y0) < 2 and abs(q.y1 - r.y1) < 2 and min(abs(q.x0 - r.x0), abs(q.x1 - r.x1)) < 2 for q in seen)
        if min(len(one), len(two)) < (2 if stub else 3) or len(over) + len(under) + len(one) + len(two) != len(items) or any(q.height < 3 and q.x0 < r.x0 - 5 and q.x1 > r.x1 + 5 and r.y0 - 1 < q.y0 < r.y1 + 1 for q in seen) \
                or all(any(abs(box(it)[1] - box(q)[1]) < 3 for q in one) for it in two):           # (the rows of a table, a word and what it means)
            continue
        return [it for part in (over, one, two, under) if part for it in by_cards(page, part, box, tall, sides)]
    mid = lambda it: fitz.Point((box(it)[0] + box(it)[2]) / 2, (box(it)[1] + box(it)[3]) / 2)       # noqa: E731
    boxes = panels(page, [])
    # some boxes one under the other and, beside them but at other heights, more of them (who plays with whom, up to the final): column by column
    outer, stacks = [p["bbox"] for p in boxes if not any(q is not p and (q["bbox"] + (-1.5, -1.5, 1.5, 1.5)).contains(p["bbox"]) for q in boxes)], []
    for r in sorted(outer, key=lambda r: r.y0):
        own = next((c for c in stacks if max(abs(c[0].x0 - r.x0), abs(c[0].x1 - r.x1)) < 2), None)
        own.append(r) if own else stacks.append([r])
    if 1 < len(stacks) < 9 and all(len(c) > 1 for c in stacks):
        stacks.sort(key=lambda c: c[0].x0)
        top, low = min(c[0].y0 for c in stacks), max(c[-1].y1 for c in stacks)
        over, band, under = [it for it in items if mid(it).y < top], [it for it in items if top <= mid(it).y <= low], [it for it in items if mid(it).y > low]
        each = [[it for it in band if c[0].y0 - 2 < mid(it).y < c[-1].y1 + 2 and c[0].x0 - 2 < box(it)[0] and box(it)[2] < c[0].x1 + 2] for c in stacks]
        if all(a[0].x1 < b[0].x0 and max(a[0].y0, b[0].y0) < min(a[-1].y1, b[-1].y1) for a, b in zip(stacks, stacks[1:])) and all(each) and sum(map(len, each)) == len(band) \
                and not any(abs(r.y0 - q.y0) < 2 for a, b in itertools.combinations(stacks, 2) for r in a for q in b):
            return (reading_order(over, box, tall) if over else []) + [it for some in each for it in reading_order(some, box, tall)] + (by_cards(page, under, box, tall, sides) if under else [])
    cards = []
    for p in boxes:
        r = p["bbox"]
        if r.height > 24 and not any(q["bbox"] is not r and (r + (-2, -2, 2, 2)).intersects(q["bbox"]) and not r.contains(q["bbox"]) for q in boxes) \
                and not any(c.contains(r) for c, _ in cards):
            own = [it for it in items if mid(it) in r]
            if own:
                cards.append((r, own))
    held = {id(it) for _, own in cards for it in own}
    rows = [box(it) for it in items if id(it) not in held]
    # the coloured strip down one side of a curriculum: all it says, and then what is beside it, though some lines of the two are level by chance
    for r, own in cards:
        level = sum(any(abs(box(it)[3] - q[3]) < 1.5 for q in rows) for it in own)
        over, under = [it for it in items if box(it)[3] < r.y0 + 2], [it for it in items if box(it)[1] > r.y1 - 2]
        beside = [it for it in items if id(it) not in held and box(it)[3] >= r.y0 + 2 and box(it)[1] <= r.y1 - 2]
        line = min(box(it)[3] - box(it)[1] for it in own)
        whole = sum(box(it)[3] - box(it)[1] > line * 1.7 for it in own) > 2 or len(own) > 2 and min(box(it)[3] - box(it)[1] for it in own) > 1.7 * min(box(it)[3] - box(it)[1] for it in items)
        begin = sum(any(abs(box(it)[1] - q[1]) < 1.5 for q in rows) for it in own)          # (as the rows of a table do)
        if (len(own) > 5 and 1 < level < len(own) * 0.4 or whole and level > 1 and begin <= len(own) * 0.3) and r.width < (x1 - x0) * 0.45 and len(over) + len(under) + len(beside) + len(own) == len(items) and len(beside) > max(3, 4 * len(under)) \
                and (all(box(it)[0] > r.x1 for it in beside) or all(box(it)[2] < r.x0 for it in beside)):
            two = (own, beside) if box(beside[0])[0] > r.x1 else (beside, own)
            return [it for part in (over, *two, under) if part for it in (reading_order(part, box, tall) if part is own else by_cards(page, part, box, tall, sides))]
    cards = [(r, own) for r, own in cards if sum(any(abs(box(it)[3] - q[3]) < 1.5 for q in rows) for it in own) < 2]
    held = {id(it) for _, own in cards for it in own}
    # a row of boxes, with nothing else on it (the days of a week): one after the other, and then what is under them
    row = max(([(r, own) for r, own in cards if abs(r.y0 - q.y0) < 2 and abs(r.y1 - q.y1) < 2] for q, _ in cards), key=len, default=[])
    if len(row) > 2 and any(len(own) > 1 for _, own in row):
        within, top, low = {id(it) for _, own in row for it in own}, row[0][0].y0, row[0][0].y1
        over, under = [it for it in items if id(it) not in within and box(it)[3] < top + 2], [it for it in items if id(it) not in within and box(it)[1] > low - 2]
        if len(over) + len(under) + len(within) == len(items) and over + under:
            return by_cards(page, over, box, tall, sides) + [it for _, own in sorted(row, key=lambda q: q[0].x0) for it in reading_order(own, box, tall)] + by_cards(page, under, box, tall, sides)
    for r, own in cards:                            # a notice at the right of a table: after its rows, and not between them
        near = [it for it in items if not any(it is q for q in own) and box(it)[3] > r.y0 and box(it)[1] < r.y1]
        if any(id(it) in held for it in near):
            continue
        beside = [box(it) for it in near]
        low = min((b[3] - b[1] for b in beside), default=0)
        if (len(own) > 1 or box(own[0])[3] - box(own[0])[1] > low * 2.5) and len(near) > 3 and all(b[2] < r.x0 for b in beside) \
                and max(sum(abs(b[0] - q[0]) < 1 for b in beside) for q in beside) > 2 and r.x0 > x0 + (x1 - x0) * 0.5:
            over = [it for it in items if box(it)[3] <= r.y0]
            under = [it for it in items if not any(it is q for q in over + near + own)]
            if not over or max(box(it)[3] for it in over) < min(b[1] for b in beside) + 1:
                return [it for part in (over, near, own, under) if part for it in (reading_order(part, box, tall) if part is own else by_cards(page, part, box, tall, sides))]
    if not any(len(own) > 1 for _, own in cards):   # (the texts in a row of boxes are not columns)
        # (a few words in a strip under all the columns are as wide as the strip)
        strips = {id(own[0]): tuple(r) for r, own in cards if r.width > (x1 - x0) * 0.8}
        inner, box = box, lambda it: strips.get(id(it)) or inner(it)
        return reading_order(items, box, (lambda it: id(it) not in held and tall(it)) if len(cards) > 2 else tall)
    if len(cards) == 1:                             # one beside the text: its words, not its side, are on a row with the others
        r, own = cards[0]
        under = [it for it in items if box(it)[1] > r.y1 - 1]
        if len(own) > 2 and len(under) > 1 and any(box(it)[0] < r.x1 and box(it)[2] > r.x0 for it in under) and any(box(it)[3] > r.y0 and box(it)[1] < r.y1 for it in items if id(it) not in held):
            return by_cards(page, [it for it in items if box(it)[1] <= r.y1 - 1], box, tall, sides) + by_cards(page, under, box, tall, sides)
        near = [it for it in items if id(it) not in held and box(it)[3] > r.y0 and box(it)[1] < r.y1]
        beside = [box(it) for it in near]
        first = len(own) > 1 and all(b[0] > r.x1 and b[1] > r.y0 - 1 for b in beside)       # (the date of an evening, on its colour before what there is)
        cards = [(fitz.Rect(r.x0, r.y0 if first else min(box(it)[1] for it in own), r.x1, r.y1), own)]
    whole = [(tuple(r), own) for r, own in cards] + [(tuple(box(it)), [it]) for it in items if id(it) not in held]
    out = reading_order(whole, lambda w: w[0], lambda w: len(w[1]) == 1 and tall(w[1][0]) and not (len(cards) > 2 and id(w[1][0]) in held) or len(cards) == 1 and len(w[1]) > 2)

    def inside(r, own):
        """What is in a card: first what is on a colour of its own down its left side (the number of the day)."""
        side = next((p["bbox"] for p in boxes if p["fill"] and p["bbox"].width < (r[2] - r[0]) * 0.5 and abs(p["bbox"].x0 - r[0]) < 2.5 and p["bbox"].height > (r[3] - r[1]) * 0.9
                     and p["bbox"].y0 > r[1] - 3 and p["bbox"].y1 < r[3] + 3), None)
        first = [it for it in own if side and mid(it) in side]
        rest = [it for it in own if not any(it is q for q in first)]
        return [it for part in (first, rest) if part for it in reading_order(part, box, tall)]
    return [it for r, own in out for it in (inside(r, own) if len(own) > 1 else own)]


def reading_turn(page, box=None):
    """How far the page (or what is in box, as displayed) must be turned for its text to read
    straight: 0 unless nearly all of it goes another way. (A line or two may just be a title
    written upwards.)"""
    m, ways, lines = page.rotation_matrix, Counter(), 0
    for b in PG.text(page, "dict", 0)["blocks"]:
        for l in b.get("lines", []):
            r, n = _shown(page, l["bbox"]), sum(len(s["text"].strip()) for s in l["spans"])
            if n and (box is None or fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) in box):
                x, y = l["dir"]
                lines += 1
                ways[round(x * m.a + y * m.c), round(x * m.b + y * m.d)] += n
    way, n = ways.most_common(1)[0] if ways else ((1, 0), 0)
    return {(0, 1): 270, (0, -1): 90, (-1, 0): 180}.get(way, 0) if n > 0.8 * ways.total() and (box is not None or lines > 2) else 0


def as_read(session, pages=None):
    """The document with the pages whose text lies on its side turned to read straight: a copy,
    if there are any. pages: only these."""
    turns = {i: reading_turn(session.doc[i]) for i in (range(len(session.doc)) if pages is None else pages) if not session.ink.get(i)}
    if not any(turns.values()):
        return session
    other = copy.copy(session)
    if pages is None:
        other.doc = fitz.open(stream=session.doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE), filetype="pdf")
    else:
        other.doc = PG.take(session.doc, list(pages))
        turns, other.ink = {k: turns[i] for k, i in enumerate(pages)}, {}
    other.resolver = type(session.resolver)(other.doc)
    other.__dict__.pop("_gfx_cache", None)
    for i, turn in turns.items():
        if turn:
            other.doc[i].set_rotation((other.doc[i].rotation + turn) % 360)
    return other


def _grids(page):
    """[(box, [(box of the row, its text, True)])] of the ruled tables with cells of more lines (a timetable)."""
    if page.rotation:
        return []
    rules = {}
    for r, _, _ in _joined(_drawn(page)[0]):
        rules.setdefault((round(r.x0), round(r.x1)), []).append(r.y0)
    beside = [(k, min(ys), max(ys)) for k, ys in rules.items() if len(ys) > 2]
    beside = any(a[1] < b[0] and min(d, f) - max(c, e) > min(d - c, f - e) * 0.5 for a, c, d in beside for b, e, f in beside)       # two tables side by side?
    dashed = lambda: {round(d["rect"].x0) for d in PG.drawings(page) if d["rect"].width < 3 and d["rect"].height > 30 and len(d["items"]) > 24}       # noqa: E731
    if len({round(x) for x, y0, y1 in PG.bars(page)}) < 3 and not beside and len(dashed()) < 3:
        return []
    from .export import _tables
    out, written, tables = [], None, _tables(page)
    boxes = [(r, sign) for r, sign in drawn_bullets(page) if sign in "☐☑○●" and r.width > 5.5] if tables else []

    def say(c):
        """What is written in a cell, with the circle or the box to tick drawn in it."""
        text = " ".join(c["text"].split())
        on = [(r, sign) for r, sign in boxes if fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) in c["bbox"]]
        if len(on) == 1 and text not in ("x", "X", "✓", "✔") and (not text or on[0][0].x1 < c["lines"][0][0][1].x0 + 2):
            return (on[0][1] + " " + text).strip()
        return text

    def uneven(own):
        """True if the words of a row are not all at one height (beside a road sign, in the middle of a tall cell)."""
        ones = [c["lines"][0][0][1] for c in own if len(c["lines"]) == 1]
        return any(min(p.y1, q.y1) - max(p.y0, q.y0) < min(p.height, q.height) * 0.5 for p in ones for q in ones)
    for t in tables:
        written = page_lines(page) if written is None else written
        cells = cells_of(written, [row.cells for row in t.rows])
        most = max((len(c["lines"]) for r in cells for c in r if c), default=0)
        a, few = fitz.Rect(t.bbox), 3
        if any(b.x0 > a.x1 - 1 or b.x1 < a.x0 + 1 for b in (fitz.Rect(o.bbox) for o in tables) if min(a.y1, b.y1) - max(a.y0, b.y0) > min(a.height, b.height) * 0.5):
            most, few = max(most, 2), 2             # (else its rows and those of the other would be one)
        titled = few == 2 and len(cells) > 2 and cells[0][0] and len(cells[0]) > 1 and not any(cells[0][1:]) and all(all(r) for r in cells[1:])       # (its name over all its columns)
        if len(cells) > 2 and len(cells[0]) > 2 and None in cells[0] and not titled:       # a form: its rows of three cells or more, with one of some lines
            for r in cells:
                own = [c for c in r if c]
                low = min((c["bbox"].y1 for c in own), default=0)
                flat_ = [c for c in own if c["bbox"].y1 < low + 3]
                own = flat_ if len(flat_) > 2 else own              # (what goes down over more rows is read by itself)
                if sum(bool(c["text"]) for c in own) > 2 and not any("\n" in c["joins"] and len({round(l[0][1].x0) for l in c["lines"]}) < 2 for c in own) and (1 < max(len(c["lines"]) for c in own) < 5 or uneven(own)) and max(c["bbox"].y1 for c in own) - min(c["bbox"].y1 for c in own) < 2:
                    box = fitz.Rect(own[0]["bbox"])
                    for c in own:
                        box |= c["bbox"]
                    out.append((box, [(box, "\t".join(say(c) for c in own).rstrip("\t"), True)]))
            continue
        some = [c for r in cells for c in r if c and c["text"]]
        if len(cells) > 1 and len(cells[0]) > 1 and most > 4 and len(some) > 3 and min(c["text"].count("\n") for c in some) > 1:       # labels, cards: one after the other
            for c in some:
                lines, at = c["text"].split("\n"), []
                for l, j in zip(c["lines"], c["joins"]):
                    box = fitz.Rect(l[0][1])
                    for ch in l:
                        box |= ch[1]
                    if at and j != "\n":
                        at[-1] |= box
                    else:
                        at.append(box)
                out.append((fitz.Rect(c["bbox"]), [(b, x, True) for b, x in zip(at, lines)] if len(at) == len(lines) else [(fitz.Rect(c["bbox"]), x, False) for x in lines]))
            continue
        if len(cells) < 3 or len(cells[0]) < few or None in cells[0] and not titled or not (1 < most < 5 or most < 10 and sum(len(c["lines"]) == 1 for c in some) > len(some) * 0.6 and most > 1 or most == 1 and any(uneven([c for c in r if c]) for r in cells)):
            continue
        rows = []
        for r in cells:
            own = [c for c in r if c]
            if any(c["text"] for c in own):
                box = fitz.Rect(t.bbox)
                box.y0, box.y1 = min(c["bbox"].y0 for c in own), min(c["bbox"].y1 for c in own)
                rows.append((box, "\t".join(say(c) if c else "" for c in r).rstrip("\t"), True))
        if rows:
            out.append((fitz.Rect(t.bbox), rows))
    return out


def ticks(page):
    """The boxes and circles to tick drawn on the page, each with the word right after it (or None)."""
    boxes = [(r, sign) for r, sign in drawn_bullets(page) if sign in "☐☑○●" and r.width > 5.5]
    words = [(_shown(page, w[:4]), w[4]) for w in page.get_text("words")] if boxes else []
    out = []
    for r, sign in boxes:
        y = (r.y0 + r.y1) / 2
        if any(r.contains(fitz.Point((q.x0 + q.x1) / 2, (q.y0 + q.y1) / 2)) for q, _ in words):
            continue                                # (ticked with a letter, "X")
        after = [q for q, _ in words if q.y0 < y < q.y1 and -1 < q.x0 - r.x1 < max(r.width, q.height) * 1.6]
        out.append((r, sign, min(after, key=lambda q: q.x0) if after else None))
    return out


def _numbered_down(blocks):
    """The texts, [(box, [(box, line, straight)])], that begin with a number, where the numbers go on from the foot
    of a column to the head of the next (the questions of a quiz): they are read down, not across."""
    found = [(int(m[1]), b) for b in blocks for m in [re.match(r"\s*(\d{1,3})[.)]\s", b[1][0][1])] if m]
    found.sort(key=lambda f: (f[0], f[1][0].y0))
    sides = []                                      # one after the other, each lower than the one before
    for n, b in found:
        if sides and n == sides[-1][-1][0] + 1 and abs(b[0].x0 - sides[-1][0][1][0].x0) < 8 and b[0].y0 > sides[-1][-1][1][0].y0:
            sides[-1].append((n, b))
        else:
            sides.append([(n, b)])
    for one, two in zip(sides, sides[1:]):
        if min(len(one), len(two)) > 1 and two[0][0] == one[-1][0] + 1 and two[0][1][0].x0 > max(b[0].x1 for _, b in one) and two[0][1][0].y0 < one[1][1][0].y0:
            return [b for _, b in one + two]
    return []


def _side_by_side(blocks):
    """The blocks [(box, lines)] of page_text(): two short texts side by side in the middle of their columns (where the
    ceremony is, and the party), cut in the same places, are one block each and not read a piece in turn."""
    lines = [l[0] for b in blocks for l in b[1] if l[2]]
    middle = lambda p, q: abs(p.x0 + p.x1 - q.x0 - q.x1) < 2                    # noqa: E731

    def under(one):
        """The line that goes on under this block, in the middle of it as its lines are, if something does so beside it."""
        last = one[1][-1][0]
        low = next((b for b in blocks if len(b[1]) == 1 and b[1][0][2] and b is not one and 0 <= b[0].y0 - last.y1 + 2 < last.height * 0.8 and abs(b[0].height - last.height) < 1
                    and middle(b[0], last)), None)
        if not low:
            return None
        far = [q for q in lines if q.x0 > one[0].x1 + 9 or q.x1 < one[0].x0 - 9]
        for p in (q for q in far if abs(q.y1 - last.y1) < 1):
            for q in far:                           # (one of the two may be as long by chance)
                if abs(q.y1 - low[0].y1) < 1 and middle(p, q) and max(abs(p.x0 - q.x0), abs(low[0].x0 - last.x0)) >= 1:
                    return low
        return None
    going = len(blocks) < 300
    while going:
        going = False
        for one in blocks:
            low = under(one) if len(one[1]) > 1 and all(l[2] for l in one[1]) else None
            if low:
                blocks = [(b[0] | low[0], b[1] + low[1]) if b is one else b for b in blocks if b is not low]
                going = True
                break
    return blocks


_SIGNED = re.compile(r"[\u2022\u25aa\u25cf\u25cb\u25e6\u25a0\u2023\u2013\u27a2\u2713*-]\s+\S")


def _two_lists(blocks):
    """The blocks [(box, lines)] of page_text(): two lists side by side (a slide), each cut in more texts where a line is
    set a hair lower, are one block each and not read a piece in turn."""
    signs = lambda b: sum(bool(_SIGNED.match(l[1])) for l in b[1])               # noqa: E731
    fine = [b for b in blocks if all(l[2] and "\t" not in l[1] for l in b[1])]
    tops = [b for b in fine if _SIGNED.match(b[1][0][1])]
    for p in tops[:40]:
        q = next((q for q in tops if q[0].x0 > p[0].x1 + 9 and abs(q[1][0][0].y0 - p[1][0][0].y0) < 2 and abs(q[1][0][0].height - p[1][0][0].height) < 1), None)
        if not q or not any(b is p for b in blocks) or not any(b is q for b in blocks):
            continue
        groups = []
        for one, x0, x1 in ((p, p[0].x0 - 2, q[0].x0 - 6), (q, q[0].x0 - 2, 1e9)):
            group, low = [one], one[0].y1
            for b in sorted(fine, key=lambda b: b[0].y0):
                if b is not one and b[0].y0 > one[0].y0 and b[0].x0 > x0 and b[0].x1 < x1 and -b[1][0][0].height * 0.3 < b[0].y0 - low < b[1][0][0].height * 0.5 \
                        and b[1][0][0].height < one[1][0][0].height + 1:
                    group.append(b)
                    low = b[0].y1
            groups.append(group)
        area = fitz.Rect(p[0].x0, p[0].y0, max(b[0].x1 for b in groups[1]), max(b[0].y1 for g in groups for b in g))
        own = [b for g in groups for b in g]
        if len(own) < 3 or any(sum(map(signs, g)) < 2 for g in groups) or any(b[0].intersects(area) and not any(b is o for o in own) for b in blocks):
            continue
        for g in groups:
            box = fitz.Rect(g[0][0])
            for b in g:
                box |= b[0]
            one = (box, [l for b in g for l in b[1]])
            blocks = [one if b is g[0] else b for b in blocks if not any(b is o for o in g[1:])]
    return blocks


def _centred(rects):
    """Are some lines one under the other centred on one line, and not of one width?"""
    return max(r.x0 + r.x1 for r in rects) - min(r.x0 + r.x1 for r in rects) < 3 and max(r.x0 for r in rects) - min(r.x0 for r in rects) > 0.8


_MONTH = {n: k for names in ("gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre dicembre",
                             "january february march april may june july august september october november december") for k, n in enumerate(names.split())}


def _day_after_day(blocks):
    """The texts of a page, [(box, [(box, line, straight)])] as they would be read, with the evenings of a programme set in
    rows and columns ("3 luglio", "10 luglio" and, under them, "17 luglio", "24 luglio") one day after the other."""
    def day(b):
        m = re.match(r"(?:[^\W\d_]+,?\s+)?(\d{1,2})[°º]?\s+([^\W\d_]+)", b[1][0][1])
        return (_MONTH[m[2].lower()], int(m[1])) if m and m[2].lower() in _MONTH else None
    heads = [(k, d) for k, b in enumerate(blocks) if (d := day(b))]
    if len(heads) < 4 or all(a[1] < b[1] for a, b in zip(heads, heads[1:])):
        return blocks
    rows = sorted(heads, key=lambda h: (round(blocks[h[0]][0].y0), blocks[h[0]][0].x0))
    if not all(a[1] < b[1] for a, b in zip(rows, rows[1:])) or not all(any(k != n and abs(blocks[n][0].y0 - blocks[k][0].y0) < 1 for n, _ in heads) for k, _ in heads[:-1]) \
            or not all(any(k != n and abs(blocks[n][0].x0 - blocks[k][0].x0) < 1 for n, _ in heads) for k, _ in heads[:-1]):
        return blocks
    own = {}
    for (k, _), end in zip(heads, [k for k, _ in heads[1:]] + [len(blocks)]):        # each with what is written under it
        own[k] = [blocks[k]]
        for b in blocks[k + 1:end]:
            if abs(b[0].x0 - blocks[k][0].x0) > 24 or not -2 < b[0].y0 - own[k][-1][0].y1 < 30:
                break
            own[k].append(b)
    taken = {id(b) for some in own.values() for b in some}
    first = heads[0][0]
    if any(id(b) not in taken for b in blocks[first:heads[-1][0]]):
        return blocks
    return blocks[:first] + [b for k, _ in rows for b in own[k]] + [b for b in blocks[first:] if id(b) not in taken]


def page_text(page):
    """The text of a page in the order it is read, a row of the page on a line: what is far
    apart on the row (the cells of a table, the sign of a list and its item) after a tab."""
    blocks, turn, signs, edges = [], fitz.Matrix(page.rotation), ticks(page), PG.bars(page)
    def two_cards(p, q):
        """Does a box end and another begin between two texts of a row? (Cells of a table touch.)"""
        if q.x0 < p.x1 or min(p.y1, q.y1) - max(p.y0, q.y0) < 0.5 * min(p.height, q.height):
            return False
        mid = (max(p.y0, q.y0) + min(p.y1, q.y1)) / 2
        at = [x for x, y0, y1 in edges if p.x1 - 1 < x < q.x0 + 1 and y0 < mid < y1 and y1 - y0 > 2.5 * max(p.height, q.height)]
        return len(at) > 1 and 3 < max(at) - min(at) < 24
    for b in with_initials(PG.close_cells(page, PG.as_seen(PG.together(page.get_text("dict", flags=FLAGS), page, FLAGS), page)["blocks"], FLAGS)):      # (get_text(sort=True) is 16 times slower)
        lines = []
        for l in b.get("lines", []):
            text = plain(with_powers(l["spans"])).strip()
            code = l["spans"][0]["flags"] & 8 and re.match(" {2,}(?=\\S)", "".join(s["text"] for s in l["spans"]))
            if text:
                text = (code.group() if code and l["dir"][0] > 0.99 else "") + text             # (a program is not the same without)
                box = _shown(page, l["bbox"])
                text = shown(text)
                own = [s for s in signs if s[2] and fitz.Point((s[2].x0 + s[2].x1) / 2, (s[2].y0 + s[2].y1) / 2) in box]
                if own:                             # ("☑ yes ☐ no")
                    at = sorted(_shown(page, w[:4]).x0 for w in page.get_text("words", clip=l["bbox"]))
                    each = text.split(" ")
                    for _, sign, q in sorted(own, key=lambda s: -s[2].x0):
                        each.insert(min(sum(x < q.x0 - 0.5 for x in at), len(each)), sign)
                    text = " ".join(each)
                lines.append((box, text, (fitz.Point(l["dir"]) * turn).x > 0.99))
        if all(l[2] for l in lines):
            lines = stretched(lines, lambda l: l[0], lambda row: (row[0][0] | row[-1][0], " ".join(l[1] for l in row), True))
        for part in apart(lines, lambda l: l[0], lambda l: l[1]) if all(l[2] for l in lines) else [lines]:
            if len(part) > 1 and all(l[2] for l in part) and any(two_cards(a[0], b[0]) for a, b in zip(part, part[1:])):
                each = []
                for l in part:
                    own = next((g for g in each if g[-1][0].x0 < l[0].x1 and g[-1][0].x1 > l[0].x0), None)
                    if own is None:
                        each.append([l])
                    else:
                        own.append(l)
                for g in each:
                    box = fitz.Rect(g[0][0])
                    for l in g:
                        box |= l[0]
                    blocks.append((box, g))
                continue
            box = fitz.Rect(part[0][0])
            for r, _, _ in part:
                box |= r
            blocks.append((box, part))
    blocks += [(r, [(r, sign, True)]) for r, sign, q in signs if not q]
    for box, part in list(blocks):                  # a big title and, far from it on its row, one of some small lines: that goes with the others
        a, b = part[0], part[-1]
        if len(part) == 2 and a[2] and b[2] and b[0].x0 - a[0].x1 > box.width * 0.3 and a[0].height > b[0].height * 1.4 and any(
                q is not part and q[0][0].intersects(box) and abs(q[0][0].x1 - b[0].x1) < 2 and q[-1][0].y1 < b[0].y0 + 2 for _, q in blocks):
            blocks[next(k for k, q in enumerate(blocks) if q[1] is part)] = (a[0], [a])
            blocks.append((b[0], [b]))
    for box, part in list(blocks):                  # the title of a letterhead, and beside it some small lines against the right side: one text
        if len(part) == 1 and part[0][2]:
            some = sorted((b for b in blocks if b[0].x0 > box.x1 + 6 and b[0].y1 > box.y0 - box.height * 1.5 and b[0].y0 < box.y1 + box.height * 1.5
                           and all(l[2] and l[0].height < box.height * 0.75 for l in b[1])), key=lambda b: b[0].y0)
            if 1 < len(some) < 6 and some[0][0].y0 < box.y0 and some[-1][0].y1 > box.y1 and all(abs(a[0].x1 - b[0].x1) < 1 and abs(b[0].y0 - a[0].y1) < 2.5 for a, b in zip(some, some[1:])):
                one = (fitz.Rect(min(b[0].x0 for b in some), some[0][0].y0, some[0][0].x1, some[-1][0].y1), [l for b in some for l in b[1]])
                blocks = [one if b is some[0] else b for b in blocks if not any(b is o for o in some[1:])]
    for box, rows in _grids(page):                  # cells of some lines each: a row of the table on a line all the same
        inside = lambda r: fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) in box      # noqa: E731,B023
        blocks = [(b, [l for l in part if not inside(l[0])]) for b, part in blocks]
        blocks = [(b, part) for b, part in blocks if part] + [(box, rows)]
    blocks = question_apart(_two_lists(_side_by_side(blocks)), page.rect.width)
    for one in list(blocks):                        # some labels, and beside them their values: row by row
        labels = one[1]
        if 2 < len(labels) < 15 and all(b[0].y0 > a[0].y0 + a[0].height * 0.6 for a, b in zip(labels, labels[1:])) and all(s and len(t) < 28 and not re.search(r"\d", t) for _, t, s in labels):
            for two in blocks:
                if two is not one and len(two[1]) == len(labels) and len([x for x, y0, y1 in edges if one[0].x1 - 1 < x < two[0].x0 + 1 and y0 < labels[0][0].y1 and y1 > labels[-1][0].y0]) < 2 and 0 < two[0].x0 - one[0].x1 < one[0].width * 2 and any(re.search(r"\d", t) for _, t, _ in two[1]) \
                        and all(s and abs(p.y0 - q.y0) < 1.2 for (p, _, _), (q, _, s) in zip(labels, two[1])):
                    blocks = [(b[0] | two[0], [l for pair in zip(labels, two[1]) for l in pair]) if b is one else b for b in blocks if b is not two]
                    break
    heads = []                                      # two or more names on a row, each over a list of its own: each goes with its list
    for one in blocks:
        r, first = one[0], one[1][0]
        if len(one[1]) == 1 and first[2] and any(b is not one and len(b[1]) == 1 and abs(b[0].y0 - r.y0) < 1 and abs(b[0].y1 - r.y1) < 1 for b in blocks):
            low = next((b for b in blocks if len(b[1]) > 1 and all(l[2] for l in b[1]) and 0 <= b[0].y0 - r.y1 < r.height and -2 < b[0].x0 - r.x0 < 16 and abs(b[1][0][0].height - r.height) < 2), None)
            if low and not any(b is not one and b is not low and b[0].intersects(r | low[0]) for b in blocks):
                heads.append((one, low))
    rows = [(one, low) for one, low in heads if any(two is not one and abs(two[0].y0 - one[0].y0) < 1 and abs(under[0].y0 - low[0].y0) < 1 for two, under in heads)]
    for one, low in rows:
        blocks = [(b[0] | one[0], one[1] + b[1]) if b is low else b for b in blocks if b is not one]
    for one in list(blocks):                        # the last of some amounts under their names, in one text with its name: a row of names, a row of amounts
        alone = [b for b in blocks if b is not one and len(b[1]) == 1 and b[1][0][2]]
        if 1 < len(one[1]) < 4 and all(l[2] and sum(abs(b[0].y0 - l[0].y0) < 1 and abs(b[0].y1 - l[0].y1) < 1 for b in alone) > 1 for l in one[1]):
            blocks = [b for b in blocks if b is not one] + [(l[0], [l]) for l in one[1]]
    for one in list(blocks):                        # who signs, centred under their office, in one text; beside it the same in two texts: these are one too
        ls = one[1]
        if not 1 < len(ls) < 5 or not _centred([l[0] for l in ls]) or not all(l[2] for l in ls):
            continue
        for top in [b for b in blocks if b is not one and len(b[1]) == 1 and b[1][0][2] and abs(b[0].y0 - ls[0][0].y0) < 1 and (b[0].x0 > one[0].x1 + 12 or b[0].x1 < one[0].x0 - 12)]:
            pile = [top]
            for l in ls[1:]:
                pile += [b for b in blocks if len(b[1]) == 1 and b[1][0][2] and abs(b[0].y0 - l[0].y0) < 1 and abs(b[0].x0 + b[0].x1 - top[0].x0 - top[0].x1) < 3][:1]
            if len(pile) == len(ls) and _centred([b[0] for b in pile]) and all(any(b is p for b in blocks) for p in pile):
                whole = fitz.Rect(min(b[0].x0 for b in pile), pile[0][0].y0, max(b[0].x1 for b in pile), pile[-1][0].y1)
                blocks = [(whole, [b[1][0] for b in pile]) if b is top else b for b in blocks if b is top or not any(b is p for p in pile)]
    for one in list(blocks):                        # a value on two lines, and its name half way between them on the left
        r, ls = one
        if not 1 < len(ls) < 6 or not all(s and len(t) < 40 for _, t, s in ls) or not all(b[0].y0 > a[0].y1 - a[0].height * 0.5 for a, b in zip(ls, ls[1:])):
            continue
        # (some words, not a value: only where the rows of a table have a cell of theirs at the same place, and its name a value too)
        cell = not (len(ls) < 4 and all(len(t) < 28 and re.match(r"[\d€$£<>\u2264\u2265]", t) for _, t, _ in ls))
        if cell and sum(b is not one and len(b[1]) > 2 and any(abs(l[0].x0 - r.x0) < 1 for l in b[1]) and abs(b[1][0][0].y0 - b[1][-1][0].y0) < 0.5 for b in blocks) < 2:
            continue
        beside = [b for b in blocks if b is not one and b[0].y0 < (r.y0 + r.y1) / 2 < b[0].y1 and b[0].x1 < r.x0]
        name = max(beside, key=lambda b: b[0].x1, default=None)
        if name and (len(name[1]) > 1 or not cell) and all(l[2] and abs(l[0].y0 - name[0].y0) < 0.5 for l in name[1]) and name[0].y0 > r.y0 + 3 and abs(name[0].y0 + name[0].y1 - r.y0 - r.y1) < 3 and abs(name[0].height - ls[0][0].height) < 2:
            first = (fitz.Rect(name[0].x0, ls[0][0].y0, ls[0][0].x1, ls[0][0].y1), "\t".join(l[1] for l in name[1]) + "\t" + ls[0][1], True)
            blocks = [(r | name[0], [first, *ls[1:]]) if b is one else b for b in blocks if b is not name]
    # three texts or more side by side, each cut in two by a line set a hair lower: whole again, or their second parts would be a row
    for one in [b for b in blocks if len(b[1]) > 1]:
        row = [b for b in blocks if len(b[1]) > 1 and all("\t" not in m[1] and m[0].y0 > l[0].y0 + l[0].height * 0.6 for l, m in zip(b[1], b[1][1:])) and abs(b[0].y0 - one[0].y0) < 1]
        if len(row) > 2 and any(b is one for b in row) and all(p[0].x1 < q[0].x0 - 6 for p, q in itertools.pairwise(sorted(row, key=lambda b: b[0].x0))):
            step = lambda b, q: q[1][0][0].y0 - 2 * b[1][-1][0].y0 + b[1][-2][0].y0          # noqa: E731 (how much further than its lines are)
            unders = [next((q for q in blocks if q is not b and abs(q[0].x0 - b[0].x0) < 0.6 and -1.2 < step(b, q) < 1.2 and abs(q[1][0][0].height - b[1][-1][0].height) < 0.6
                            and q[0].x1 < min([r[0].x0 for r in row if r[0].x0 > b[0].x1], default=q[0].x1 + 1)), None) for b in row]
            if len({len(b[1]) + (len(u[1]) if u else 0) for b, u in zip(row, unders)}) < 2:
                continue                            # (names with their values, one row of them under the other)
            for b, under in zip(row, unders):
                if under:
                    blocks = [(b[0] | under[0], [*b[1], *under[1]]) if q is b else q for q in blocks if q is not under]
    down = _numbered_down(blocks)
    blocks = by_cards(page, blocks, lambda b: b[0], lambda b: tall([l[:2] for l in b[1]]) or any(b is o for o in down))
    k = 0
    while k < len(blocks) - 3:                      # some titles on a row, and what is under the first read before what is under the next: each title with its own
        one, n = blocks[k][0], k
        while n < len(blocks) and len(blocks[n][1]) == 1 and blocks[n][1][0][2] and abs(blocks[n][0].y0 - one.y0) < 1 and abs(blocks[n][0].y1 - one.y1) < 1 and (n == k or blocks[n][0].x0 > blocks[n - 1][0].x1 + 12):
            n += 1
        titles, under = blocks[k:n], []
        at = n
        for j in range(len(titles) if len(titles) > 1 else 0):
            to = titles[j + 1][0].x0 if j + 1 < len(titles) else None
            under.append([])
            while at < len(blocks) and blocks[at][0].y0 > one.y1 - 1 and blocks[at][0].x0 > titles[j][0].x0 - 4 and (blocks[at][0].x1 < to - 4 if to else not under[-1] and blocks[at][0].y0 < under[-2][-1][0].y0 if under[-2:-1] and under[-2] else False):
                under[-1].append(blocks[at])
                at += 1
            if not under[-1]:
                break
        if len(under) == len(titles) > 1 and all(under) and sum(map(len, under[:-1])) > len(titles):
            blocks[k:at] = [b for t, u in zip(titles, under) for b in [t, *u]]
        k = max(n, k + 1)
    for one in list(blocks):                        # a title under some columns, read with the first of them: it goes before its own text
        r, k = one[0], next(k for k, b in enumerate(blocks) if b is one)
        n = next((j for j in range(k + 1, len(blocks)) if blocks[j][0].y1 > r.y0), None)
        if n is None or n == k + 1 or len(one[1]) > 1 or not one[1][0][2] or len(one[1][0][1]) > 60 or re.search(r"[.,;:]$|\t", one[1][0][1]):
            continue
        over = min((r.y0 - b[0].y1 for b in blocks if b is not one and b[0].y1 < r.y0 + 1 and b[0].x0 < r.x1 and b[0].x1 > r.x0), default=0)
        if 0 <= blocks[n][0].y0 - r.y1 < r.height * 2 and r.height < over and -4 < blocks[n][0].x0 - r.x0 < 40 and not any(b[0].y1 > r.y0 and b[0].y0 < r.y1 for b in blocks if b is not one):
            blocks.insert(n - 1, blocks.pop(k))
    blocks = _day_after_day(blocks)
    out, last, bars, met, over = [], None, None, [], None       # (over: the line above the last one, in the same text)
    def parted(a, b):
        """True if a line of a table is drawn between two texts of a row."""
        nonlocal bars
        bars = PG.bars(page) if bars is None else bars
        mid = (max(a.y0, b.y0) + min(a.y1, b.y1)) / 2
        return any(a.x1 - 1 < x < b.x0 + 1 and y0 < mid < y1 for x, y0, y1 in bars)
    aslant = lambda b: not page.rotation and all(not l[2] and l[0].height < page.rect.height * 0.3 and l[0].width > l[0].height for l in b[1])      # noqa: E731
    for _, lines in sorted(blocks, key=aslant):      # (what a stamp says, after the text it is on)
        for r, text, straight in lines:
            if last is not None and straight and r.x0 >= last.x1 - 2 and \
                    min(r.y1, last.y1) - max(r.y0, last.y0) >= 0.5 * min(r.height, last.height) \
                    and not (over and not any(c.isalnum() for c in text) and r.x0 >= over.x1 - 2 and min(r.y1, over.y1) - max(r.y0, over.y0) >= 0.5 * min(r.height, over.height)):     # (a tall sign beside two lines)
                far = r.x0 - last.x1 > r.height * 0.7 or not any(c.isalnum() for c in out[-1]) or (r.x0 - last.x1 > 1 and parted(last, r))
                met.append((len(out) - 1, len(out[-1]), r, far))
                out[-1] += ("\t" if far else " ") + text
            else:
                out.append(text)
                over = last if last is not None and straight and any(q is last for q, _, _ in lines) and r.y0 > last.y0 + 2 else None
            last = r if straight else None
    for k, at, r, far in met:                       # the cell after "10", as near to it as a word, begins where the one after "9" does
        if not far and any(q[3] and abs(q[2].x0 - r.x0) < 0.7 and 0 < abs(q[2].y0 - r.y0) < r.height * 6 for q in met):
            out[k] = out[k][:at] + "\t" + out[k][at + 1:]
    return "\n".join(out)
