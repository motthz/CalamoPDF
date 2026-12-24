"""The parts of a page that stand side by side, and the boxes drawn around some text, for exporting
it to Word: there each becomes a table without lines, that keeps every part in its place (the side
column of a curriculum, a chart with a table beside it, the cards of a catalogue, a framed notice)."""
import re
from collections import Counter
import numpy as np
import pymupdf as fitz

from . import looks as LK
from . import pages as PG


_DASHES = re.compile(r"\[\s*[\d.]")                   # (a pattern, not "[] 0")


def panels(page, tables):
    """The coloured or framed boxes of a page: [{"bbox", "fill": colour or None, "line": (thickness, colour)
    or None}], in displayed coordinates, the largest first. tables: their boxes, that are not panels."""
    from .document import _shown
    out, area = [], abs(page.rect)
    inks = [_shown(page, d["rect"]) & page.rect for d in PG.seen(page) if d.get("fill")]
    # (the larger of two colours that fill the page side by side; alone it would be the colour of the paper)
    half = lambda r: abs(r) < area * 0.85 and any(q.width > 60 and min(abs(q.x1 - r.x0), abs(q.x0 - r.x1)) < 1.5 and abs(q.y0 - r.y0) < 2 and abs(q.y1 - r.y1) < 2 for q in inks)    # noqa: E731
    words = None

    def stub(r):
        """A colour over the most of a page, with a white part beside it that has its own words (a ticket)."""
        nonlocal words
        if abs(r) > area * 0.85 or r.width > page.rect.width * 0.88 or r.height < page.rect.height * 0.85:
            return False
        words = [_shown(page, w[:4]) for w in page.get_text("words")] if words is None else words
        return sum(w.x0 > r.x1 or w.x1 < r.x0 for w in words) > 2 and not any(w.x0 < r.x1 - 2 and w.x1 > r.x1 + 2 for w in words)

    def badge(r):
        """A little coloured square with two or more lines in it (the number of a day), alone in it."""
        nonlocal words
        if min(r.width, r.height) < 28 or max(r.width, r.height) > min(r.width, r.height) * 1.6:
            return False
        words = [_shown(page, w[:4]) for w in page.get_text("words")] if words is None else words
        some = [w for w in words if w.intersects(r)]
        return all((r + (-2, -2, 2, 2)).contains(w) for w in some) and len({round((w.y0 + w.y1) / 6) for w in some}) > 1

    def button(r):
        """A coloured strip with a line of words in the middle of it, and nothing else on its row, or far from it."""
        nonlocal words
        if not 36 < r.width < 260 or not 14 < r.height < 40:
            return False
        words = [_shown(page, w[:4]) for w in page.get_text("words")] if words is None else words
        some = [w for w in words if w.y0 < r.y1 and w.y1 > r.y0 and w.x1 > r.x0 - 60 and w.x0 < r.x1 + 60]
        beside = [q for q in inks if abs(q.y0 - r.y0) < 1 and abs(q.y1 - r.y1) < 1 and 36 < q.width < 260 and (q.x0 > r.x1 + 3 or q.x1 < r.x0 - 3)]
        within = beside and any((q + (-1, -1, 1, 1)).contains(r) and q.height > r.height * 1.5 and abs(q) < area * 0.5 for q in (_shown(page, d["rect"]) for d in PG.seen(page)))
        some = [w for w in some if within or not any((q + (-1, -1, 1, 1)).contains(w) for q in beside)]        # (what another button says)
        return bool(some) and all((r + (-2, -2, 2, 2)).contains(w) for w in some) and r.width - (max(w.x1 for w in some) - min(w.x0 for w in some)) > 12 \
            and abs(min(w.x0 for w in some) - r.x0 - r.x1 + max(w.x1 for w in some)) < 4

    def heading(r):
        """A low coloured strip, wider than the line of words in it: the name of what is under it."""
        nonlocal words
        if r.width < 150 or not 10 < r.height < 14:
            return False
        words = [_shown(page, w[:4]) for w in page.get_text("words")] if words is None else words
        some = [w for w in words if w.x0 < r.x1 and w.x1 > r.x0 and r.y0 < (w.y0 + w.y1) / 2 < r.y1]
        return bool(some) and all(w.x0 > r.x0 + 1 and w.x1 < r.x1 - 1 for w in some) and r.width - (max(w.x1 for w in some) - min(w.x0 for w in some)) > 12
    for d in PG.seen(page) + _four_sides(page) + _faded(page):
        r = _shown(page, d["rect"]) & page.rect
        if r.is_empty or r.width < 30 or r.height < 14 and not (d.get("fill") and heading(r)) or r.height < 24 and r.width < 150 and not (d.get("fill") and button(r)) or r.width < 60 and not d.get("color") and not badge(r) and not button(r) or abs(r) > area * 0.6 and not half(r) and not stub(r):
            continue
        # (the frame around a table and its title is one, that of a table alone is a side of its cells)
        if any(abs(r & t) > abs(r) * 0.5 and not (r.x0 < t[0] - 2 and r.x1 > t[2] + 2 and r.y0 < t[1] - 12 and r.y1 > t[3] + 2) or min((r & t).width, (r & t).height) > 1.2 and not (r + (-1, -1, 1, 1)).contains(t) for t in tables):
            continue
        fill, line = (d["mean"], None) if "mean" in d else (None, d["side"]) if "side" in d else _box(d)
        thick = _one_thicker(d)
        if thick:
            line = thick[2]
        if fill is None and line is None:
            continue
        same = next((p for p in out if max(abs(a - b) for a, b in zip(p["bbox"], r)) < 3), None)
        if same:
            same["fill"], same["line"], same["cap"] = fill or same["fill"], line or same["line"], same["cap"] or d.get("cap")
        else:
            out.append({"bbox": r, "fill": fill, "line": line, "faded": "mean" in d, "cap": d.get("cap")})
        if line and _DASHES.search(d.get("dashes") or ""):
            (same or out[-1])["dash"] = True
        if thick:
            (same or out[-1])[thick[0]] = thick[1]
    whole = frame(page)
    for p, rest in _in_two(whole, out):             # (a ticket: a coloured part and its stub)
        p["line"] = p["line"] or whole[1:3]
        out.append({"bbox": rest, "fill": None, "line": whole[1:3], "faded": False, "cap": None})
    # (the lines of two boxes, one under the other, are not a third across both)
    across = lambda a, b: min((a & b).width, (a & b).height) > 6 and not (a + (-2, -2, 2, 2)).contains(b) and not (b + (-2, -2, 2, 2)).contains(a)       # noqa: E731
    out += [p for p in _between_lines(page) if not any(p["bbox"].intersects(t) for t in tables) and not any(q["line"] and across(p["bbox"], q["bbox"]) for q in out) and not any(max(abs(a - b) for a, b in zip(p["bbox"], q["bbox"])) < 3 for q in out)]
    for p in out:                                   # a coloured bar down its left side
        for d in PG.seen(page):
            r = _shown(page, d["rect"])
            if d.get("fill") and 1.5 <= r.width <= 9 and abs(r.x0 - p["bbox"].x0) < 1.5 and abs(r.y0 - p["bbox"].y0) < 1.5 and abs(r.y1 - p["bbox"].y1) < 1.5 and d["fill"] != p["fill"]:
                p["bar"] = (r.width, d["fill"])
            # (or along its top)
            elif d.get("fill") and 1.5 <= r.height <= 9 and abs(r.y0 - p["bbox"].y0) < 1.5 and abs(r.x0 - p["bbox"].x0) < 1.5 and abs(r.x1 - p["bbox"].x1) < 1.5 and d["fill"] != p["fill"]:
                p["cap"] = p.get("cap") or (r.height, d["fill"])
    return sorted((p for p in out if p["line"] or p["fill"] and min(p["fill"]) < 0.985), key=lambda p: -abs(p["bbox"]))


def label_columns(page, tables, boxes):
    """The names of some data one under the other, each on the same colour ("Cliente", "Veicolo"), with what they are beside
    them: the ground of these names as one box, as panels() gives them."""
    from .document import _shown
    pieces = {}
    for d in PG.seen(page):
        r = _shown(page, d["rect"])
        if d.get("fill") and not d.get("color") and len(d["items"]) == 1 and d["items"][0][0] == "re" and 40 < r.width < 150 and 10 < r.height < 24 and min(d["fill"]) < 0.985:
            pieces.setdefault((round(r.x0), round(r.x1), tuple(d["fill"])), []).append(r)
    if not pieces:
        return []
    words, out = [_shown(page, w[:4]) for w in page.get_text("words")], []
    for (_, _, fill), some in pieces.items():
        some.sort(key=lambda r: r.y0)
        runs = [[some[0]]]
        for r in some[1:]:
            runs[-1].append(r) if abs(r.y0 - runs[-1][-1].y1) < 1.2 else runs.append([r])
        for run in runs:
            box = fitz.Rect(run[0].x0, run[0].y0, run[0].x1, run[-1].y1)
            on = lambda r, w: r.y0 < (w.y0 + w.y1) / 2 < r.y1                                                   # noqa: E731
            if len(run) > 1 and all(any(on(r, w) and w.x0 > r.x0 and w.x1 < r.x1 for w in words) and any(on(r, w) and 0 < w.x0 - r.x1 < 20 for w in words) for r in run) \
                    and not any(box.intersects(t) for t in tables) and not any(box.intersects(p["bbox"]) and not p["bbox"].contains(box) for p in boxes):
                out.append({"bbox": box, "fill": fill, "line": None, "faded": False, "cap": None})
    return out


def _faded(page):
    """The boxes filled with a colour that fades into another (get_drawings() does not tell of them; they
    come as pictures without data): [{"rect", "mean": their colour, on the whole}]."""
    from .document import _shown
    out = []
    for i in page.get_image_info() if any(kind == "fill-shade" for kind, _ in page.get_bboxlog()) else []:
        r = _shown(page, i["bbox"]) & page.rect
        if i.get("size") or r.is_empty or r.width < 60 or r.height < 14:
            continue
        pix = page.get_pixmap(dpi=36, clip=r, alpha=False, colorspace=fitz.csRGB, annots=False)
        seen = np.frombuffer(pix.samples, np.uint8).reshape(-1, 3)
        out.append({"rect": r * page.derotation_matrix, "mean": tuple(round(float(v) / 255, 3) for v in np.median(seen, 0))})
    return out


def _four_sides(page):
    """The boxes drawn as four lines, one a side (dashed ones, a coupon): [{"rect", "side": (thickness, colour)}]."""
    flat, up, heads, dashed = [], [], [], set()
    for d in PG.seen(page):
        r, color = d["rect"], d.get("fill") or d.get("color")
        if color and r.height < 7 and r.width > 30:
            flat.append((r, color, max(r.height, (d.get("width") or 0) if d.get("color") else 0)))
            dashed |= {r.y0} if len(d["items"]) > 24 and d.get("fill") or _DASHES.search(d.get("dashes") or "") else set()
        elif color and r.width < 3 and r.height > 14:
            up.append(r)
        elif d.get("fill") and r.height > 14 and r.width > 150:
            heads.append(r)
    # (a coloured strip with the name of the box is the side at its top)
    flat += [(fitz.Rect(h.x0, h.y1, h.x1, h.y1), None, 0) for h in heads[:40] if sum(abs(u.y0 - h.y1) < 2 and min(abs(u.x0 - h.x0), abs(u.x1 - h.x1)) < 1 for u in up) > 1]
    out = []
    if len(flat) < 2 or len(up) < 2 or len(flat) > 400:
        return out
    flat.sort(key=lambda f: f[0].y0)
    for n, (a, color, t) in enumerate(flat):
        for b, *low in flat[n + 1:]:
            if low[0] is None:
                continue
            if abs(a.x0 - b.x0) < 2 and abs(a.x1 - b.x1) < 2 and b.y0 - a.y1 > 10:
                if all(any(abs(u.x0 - x) < 2.5 and abs(u.y0 - a.y0) < 3 and abs(u.y1 - b.y1) < 3 for u in up) for x in (a.x0, a.x1)):
                    if color is None:
                        t, color = low[1], low[0]
                    side = {"rect": fitz.Rect(a.x0, a.y0, b.x1, b.y1), "side": (t or 0.5, color), "dashes": "[3] 0" if a.y0 in dashed else ""}
                    if t > 1.5 * (low[1] or 0.5):           # (thicker at the top, in a colour)
                        side.update(side=(low[1] or 0.5, low[0]), cap=(t, color))
                    if min(t, low[1]) < 3:
                        out.append(side)
                break
    return out


def _between_lines(page, most=260):
    """A word or two between a line over them and one under them, just as long (the day in an invitation): panels()
    with these two sides only, "open". Not the rows of a table: there the lines are more. most: how wide they may be."""
    from .document import _shown
    flat = [(_shown(page, d["rect"]), d) for d in PG.seen(page, True)]
    flat = [(r, max(r.height, (d.get("width") or 0) if d.get("color") else 0), d.get("fill") or d.get("color")) for r, d in flat if r.height < 3 and r.width > 40 and (d.get("fill") or d.get("color"))]
    out, words = [], None
    if not 1 < len(flat) < 400:
        return out
    for r, thick, color in flat:
        same = [q for q in flat if abs(q[0].x0 - r.x0) < 1 and abs(q[0].x1 - r.x1) < 1]
        if len(same) != 2 or r.width > most or same[0][2] != same[1][2] or not 14 < same[1][0].y0 - r.y1 < 45 or same[0][0] != r:
            continue
        box = fitz.Rect(r.x0, r.y0, r.x1, same[1][0].y1)
        words = [_shown(page, w[:4]) for w in page.get_text("words")] if words is None else words
        on = [w for w in words if w.intersects(box + (0, 2, 0, -2))]
        if on and all(box.x0 < w.x0 and w.x1 < box.x1 and box.y0 < (w.y0 + w.y1) / 2 < box.y1 for w in on) \
                and abs(min(w.x0 for w in on) + max(w.x1 for w in on) - box.x0 - box.x1) < 6 and abs(min(w.y0 for w in on) + max(w.y1 for w in on) - box.y0 - box.y1) < 6:
            out.append({"bbox": box, "fill": None, "line": (thick, color), "faded": False, "cap": None, "open": True})
    return out


def _in_two(whole, boxes):
    """[(box, the rest of the frame)] of a coloured box (one of panels()) that fills the frame of the page (frame()) but
    for a part on its left or on its right."""
    if not whole or whole[3]:
        return []
    r, out = whole[0], []
    for p in boxes:
        q = p["bbox"]
        if not p["fill"] or abs(q.y0 - r.y0) > 2 or abs(q.y1 - r.y1) > 2 or not r.width * 0.15 < r.width - q.width < r.width * 0.6:
            continue
        if abs(q.x0 - r.x0) < 2:
            out.append((p, fitz.Rect(q.x1, r.y0, r.x1, r.y1)))
        elif abs(q.x1 - r.x1) < 2:
            out.append((p, fitz.Rect(r.x0, r.y0, q.x0, r.y1)))
    return out[:1]


def in_two(page):
    """Is the frame of the page that of a ticket, a coloured part and a stub? Then it is the border of the two."""
    return bool(_in_two(frame(page), panels(page, [])))


def frame(page):
    """The frame drawn around the whole page (a certificate): (box, thickness, colour, is it double?) or None. Double: True, or
    "thin" when the line inside is much thinner than the one outside, "thick" when it is much thicker."""
    from .document import _shown
    found = []
    for d in PG.seen(page):
        r = _shown(page, d["rect"])
        if abs(r & page.rect) > abs(page.rect) * 0.6 and page.rect.contains(r):
            line = _box(d)[1]
            if line and line[0] < 12:
                found.append((r, *line))
    if not found:
        return None
    found.sort(key=lambda f: -abs(f[0]))
    out, wide = found[0][0], found[0][1]
    inner = next((f[1] for f in found[1:] if out.contains(f[0]) and 0.5 < f[0].x0 - out.x0 < 8 + max(wide - 1, 0)), None)
    return (*found[0], bool(inner) and ("thin" if inner < wide * 0.4 else "thick" if inner > wide * 2.5 else True))


def _one_thicker(d):
    """("bar" or "cap", (thickness, colour), (thickness, colour) of the other sides) of a frame thicker on the left or at
    the top (a warning), that the browsers draw as the space between two boxes. None if it is not one."""
    pts = [p for it in d.get("items", ()) if it[0] == "l" for p in it[1:]]
    if not d.get("fill") or d.get("color") or len(d["items"]) != 8 or len(pts) != 16:
        return None
    r, q = (fitz.Rect(min(p.x for p in some), min(p.y for p in some), max(p.x for p in some), max(p.y for p in some)) for some in (pts[:8], pts[8:]))
    far = [q.x0 - r.x0, q.y0 - r.y0, r.x1 - q.x1, r.y1 - q.y1]
    for name, k in (("bar", 0), ("cap", 1)):
        rest = far[:k] + far[k + 1:]
        if 1.5 < far[k] < 10 and 0.2 < min(rest) and max(rest) < min(far[k] * 0.7, 3) and max(rest) - min(rest) < 0.5:
            return name, (far[k], d["fill"]), (max(rest), d["fill"])
    return None


def _box(d):
    """(colour inside, (thickness, colour) of the border) of a drawing that is a box, with round corners or not."""
    r, pts = fitz.Rect(d["rect"]), []
    for it in d["items"]:
        q = fitz.Rect(it[1]).quad if it[0] == "re" else fitz.Quad(it[1]) if it[0] == "qu" else None
        pts += [q.ul, q.ur, q.lr, q.ll] if q else [fitz.Point(p) for p in it[1:]]
    wide = d.get("width") or 0
    r = r + (wide / 2, wide / 2, -wide / 2, -wide / 2) if d.get("color") and any(abs(p.x - d["rect"].x0) > 0.2 for p in pts) and wide > 1 else r
    far = [min(abs(p.x - r.x0), abs(p.x - r.x1), abs(p.y - r.y0), abs(p.y - r.y1)) for p in pts]
    # (a button, as round as it is high at its two ends)
    pill = len(pts) > 40 and 14 < r.height < 40 and r.width > r.height * 2 and all(it[0] in ("c", "l") for it in d["items"]) and all(
        min(p.x - r.x0, r.x1 - p.x) < r.height * 0.52 or min(p.y - r.y0, r.y1 - p.y) < 0.6 for p in pts)
    if pill and d.get("fill"):
        return d["fill"], ((wide, d["color"]) if d.get("color") and wide else None)
    if len(pts) < 4 or max(far) > 3.5:
        return None, None
    # every side is there, not only a corner or two lines
    if not all(sum(abs(v(p) - e) < 3.5 for p in pts) > 1 for v, e in ((lambda p: p.x, r.x0), (lambda p: p.x, r.x1), (lambda p: p.y, r.y0), (lambda p: p.y, r.y1))):
        return None, None
    if not d.get("fill") and all(it[0] == "l" for it in d["items"]) and not (
            any(abs(it[1].x - it[2].x) < 1 < abs(it[1].y - it[2].y) for it in d["items"]) and any(abs(it[1].y - it[2].y) < 1 < abs(it[1].x - it[2].x) for it in d["items"])):
        return None, None                           # (the lines behind a chart, all going the same way)
    a = min(d.get("fill_opacity") or 1, 1)
    fill = d.get("fill") and tuple(1 - (1 - v) * a for v in d["fill"])
    ends = [(it[1].quad.ul, it[1].quad.ul) if it[0] == "re" else (it[1].ul, it[1].ul) if it[0] == "qu" else (it[1], it[-1]) for it in d["items"]]
    if fill and not d.get("color") and max(far) > 0.3 and any(abs(a[1] - b[0]) > 0.1 for a, b in zip(ends, ends[1:])):      # a border drawn as the space between two boxes
        return None, (max(far), fill)
    return fill, ((wide, d["color"]) if d.get("color") and wide else None)


def _bands(items):
    """Items divided by the white lines across: [[item]], from the top."""
    out, low = [], None
    for it in sorted(items, key=lambda it: it["bbox"][1]):
        b = it["bbox"]
        if low is None or b[1] >= low - 1 and b[1] > out[-1][0]["bbox"][1] + 1:         # (two lines drawn side by side are together)
            out.append([it])
        else:
            out[-1].append(it)
        low = b[3] if low is None else max(low, b[3])
    return out


def _with_names(bands):
    """The lines drawn side by side to sign on, together with who signs there, written above or below."""
    out = []
    for band in bands:                              # (words so near the lines that they touch them)
        lines, words = [it for it in band if it["kind"] == "rule"], [it for it in band if it["kind"] == "text"]
        near = len(lines) > 1 and words and len(lines) + len(words) == len(band) and min(it["bbox"][1] for it in words) > min(it["bbox"][1] for it in lines) \
            and max(it["bbox"][3] for it in lines) - min(it["bbox"][1] for it in words) < 1.5
        out += [lines, words] if near else [band]
    k = 0
    while k < len(out):
        if len(out[k]) > 1 and all(it["kind"] == "rule" for it in out[k]):
            for n, reach in ((k + 1, 20), (k - 1, 60)):
                if not 0 <= n < len(out) or any(it["kind"] != "text" for it in out[n]):
                    continue
                if len(out[n]) == 1 and len(out[n][0]["block"]["lines"]) == len(out[k]) == len(_rows(out[n][0]["block"]["lines"])[0]):
                    it = out[n][0]                  # the names, read as the words of one row
                    alone = [dict(it, of=it, bbox=list(l["bbox"]), block=dict(it["block"], lines=[l])) for l in it["block"]["lines"]]
                    if len(_columns(out[k] + alone)) == len(out[k]):
                        out[n] = alone
                far = min(it["bbox"][1] for it in out[max(n, k)]) - max(it["bbox"][3] for it in out[min(n, k)])
                if far < reach and 1 < len(out[n]) and len(_columns(out[k] + out[n])) == len(out[k]) == len(_columns(out[n])):
                    out[min(n, k):max(n, k) + 1] = [out[min(n, k)] + out[max(n, k)]]
                    k = min(n, k)
                    break
        k += 1
    return out


def _signed(band):
    """The lines to sign on side by side, each one with who signs there."""
    rules, said = [it for it in band if it["kind"] == "rule"], [it for it in band if it["kind"] == "text"]
    return len(rules) > 1 and len(rules) + len(said) == len(band) and len(said) == len(rules) == len(_columns(band)) and all(len(it["block"]["lines"]) < 3 for it in said)


def _columns(items):
    """Items divided by the white strips down: [[item]], from the left."""
    out, reach, line = [], None, False              # (line: is it a line that goes so far? What is after it may be nearer)
    big = lambda it: it["kind"] == "zone" or it["kind"] == "image" and it["bbox"][3] - it["bbox"][1] > 200         # noqa: E731
    for it in sorted(items, key=lambda it: it["bbox"][0]):
        b = it["bbox"]
        if reach is None or b[0] > reach + (3 if line else 6) or b[0] > reach - 1.5 and (big(it) or any(big(o) and o["bbox"][2] > reach - 1 for o in out[-1])):    # (coloured parts touch)
            out.append([it])
        else:
            out[-1].append(it)
        if reach is None or b[2] > reach:
            reach, line = b[2], it["kind"] == "rule"
    return out


def _siblings(cols):
    """Boxes as high as each other in a row are together, also when what is over them is over some only."""
    out = list(cols)
    for k in range(len(out) - 1, 0, -1):
        a, b = out[k - 1], out[k]
        if len(out) > 2 and all(it["kind"] == "zone" for it in b) and any(it["kind"] != "zone" for it in a) and all(
                any(o["kind"] == "zone" and max(abs(o["bbox"][1] - it["bbox"][1]), abs(o["bbox"][3] - it["bbox"][3])) < 1.5 for o in a) for it in b):
            out[k - 1:k + 1] = [a + b]
    return out


def _lines(items):
    return [l for it in items for l in it["block"]["lines"]] if all(it["kind"] == "text" for it in items) else None


def _facing(cols):
    """A text and its translation beside it (a contract in two languages): each paragraph begins on the row of
    its own, on the other side."""
    if len(cols) != 2:
        return False
    tops = [[it["block"]["lines"][0]["bbox"][3] for it in c if it["kind"] == "text" and len(it["block"]["lines"]) > 1] for c in cols]
    few, many = sorted(tops, key=len)
    rows = [[l["bbox"][3] for it in c for l in it["block"]["lines"]] if all(it["kind"] == "text" for it in c) else [] for c in cols]
    if len(rows[0]) == len(rows[1]) > 5 and all(abs(a - b) < 1.2 for a, b in zip(*rows)) and all(LK.by_hand(LK.said(it["block"]["lines"])) for c in cols for it in c if len(it["block"]["lines"]) > 1):
        return True                                 # (a poem, verse by verse)
    return len(few) > 2 and len(many) - len(few) < 2 and sum(any(abs(a - b) < 1.2 for b in many) for a in few) > 0.8 * len(few) \
        and len({round(b - a) for a, b in zip(few, few[1:])}) > 1


def _goes_on(cols):
    """Are these the columns of an article, a text that goes on from the foot of one to the top of the
    next? In Word it is one text, easier to change than one cut in cells."""
    if len(cols) < 2 or any(it["kind"] == "text" and it["block"].get("bar") for c in cols[1:] for it in c):       # (notes, each with its bar)
        return False
    wide, sizes = [], set()
    top = min(it["bbox"][1] for c in cols for it in c)
    high = max(it["bbox"][3] for c in cols for it in c) - top
    for c in cols:
        tall = [it for it in c if it["kind"] == "text" and LK.tall(LK.said(it["block"]["lines"]))]
        if not tall:
            return False
        if min(it["bbox"][1] for it in tall) > top + high * 0.4 and any(sum(it["kind"] == "rule" for it in o) > 1 or any(it["kind"] == "table" for it in o) for o in cols):
            return False                            # (a chart and a little table, with some text under them)
        wide.append(max(it["bbox"][2] - it["bbox"][0] for it in tall))
        lines = [l for it in tall for l in it["block"]["lines"]]            # (the sources at the end are smaller)
        sizes.add(Counter(round(l["spans"][0]["size"]) for l in lines).most_common(1)[0][0])
    return len(sizes) == 1 and min(wide) > 0.75 * max(wide)


def _apart(cols):
    """Do these columns need a table to stay side by side? Not a label and its value, the words of
    a row, the columns of an article (that goes on from one to the next), some pictures in a row."""
    if len(cols) < 2 or all(it["kind"] == "image" for c in cols for it in c):
        return False
    said = [_lines(c) for c in cols]
    if any(any(l["dir"][0] < 0.99 for l in s) for s in said if s):
        return False
    if sum(c[0]["kind"] == "zone" for c in cols) < 2 and any(s and all(LK.MARK.fullmatch("".join(sp["text"] for sp in l["spans"]).strip() + " ") for l in s) for s in said):
        return False                                # the signs of a list
    if None in said and sum(any(it["kind"] == "rule" for it in c) and any(it["kind"] == "text" for it in c) for c in cols) > 1:
        return True                                 # the lines to sign on, with a name each
    if None in said:
        return any(it["kind"] != "rule" for c, s in zip(cols, said) if s is None for it in c)
    if any(it["kind"] == "text" and it["block"].get("bar") for c in cols[1:] for it in c):
        return True                                 # (a coloured bar down its side: of a paragraph of its own)
    most = max(said, key=len)
    foot = lambda l: l["bbox"][3] - l["spans"][0]["size"] * 0.21                # noqa: E731
    odd = [sum(all(abs(foot(l) - foot(m)) > 2.5 for m in most) for l in s) for s in said if s is not most]
    # (a name in large letters in the middle of the height of some small lines beside it)
    if len(cols) == 2 and all(said) and min(map(len, said)) == 1 and 1 < len(most) < 5:
        name = min(said, key=len)[0]
        if name["spans"][0]["size"] > max(l["spans"][0]["size"] for l in most) * 1.4 and abs(name["bbox"][1] + name["bbox"][3] - most[0]["bbox"][1] - most[-1]["bbox"][3]) < 5:
            return True
    # what goes on for some lines beside something else (the thing sold and its price)
    from .export import _paragraphs
    flows = any(it["block"].get("lines") and len(_rows(it["block"]["lines"])) > len(_paragraphs(it["block"], True)) for c in cols for it in c)
    # (a letterhead beside an address of twice its lines: near the rows, not on them)
    own = lambda l: min(abs(foot(l) - foot(m)) for m in most)                   # noqa: E731
    near = any(s is not most and 1 < len(s) <= len(most) - 2 and sum(own(l) > 1.2 for l in s) * 2 >= len(s) for s in said)
    return (any(odd) or flows or near) and sum(map(len, said)) > len(said)


def _rows(lines):
    """The rows of the page some lines are on: [[line]]."""
    out = []
    for l in lines:
        if out and l["bbox"][1] < (out[-1][-1]["bbox"][1] + out[-1][-1]["bbox"][3]) / 2 < l["bbox"][3]:
            out[-1].append(l)
        else:
            out.append([l])
    return out


def _whole(items):
    # (not with |, that leaves out a line without a height; the bar down the side of a text is a part of it)
    bar = lambda it: it["block"]["bar"] if it.get("kind") == "text" and it["block"].get("bar") else (0, None, 0)       # noqa: E731
    return fitz.Rect(min(it["bbox"][0] - bar(it)[0] - bar(it)[2] for it in items), *(f(it["bbox"][k] for it in items) for k, f in ((1, min), (2, max), (3, max))))


def _order(items):
    return LK.reading_order(items, lambda it: it["bbox"], lambda it: it["kind"] == "text" and LK.tall(LK.said(it["block"]["lines"])))


def _in_boxes(items, boxes):
    """The items, the texts read together with what is in a box beside them ("-> Evacuation", a scheme) cut there."""
    out = []
    for it in items:
        lines = it["block"]["lines"] if it["kind"] == "text" else ()
        if len(lines) < 2 or any(l["dir"][0] < 0.99 for l in lines):
            out.append(it)
            continue
        where = [next((k for k, p in enumerate(boxes) if fitz.Point((l["bbox"][0] + l["bbox"][2]) / 2, (l["bbox"][1] + l["bbox"][3]) / 2) in p["bbox"]
                       and p["bbox"].x0 - 1 < l["bbox"][0] and l["bbox"][2] < p["bbox"].x1 + 1), None) for l in lines]
        parts = []
        for l, k in zip(lines, where):
            if parts and parts[-1][0] == k:
                parts[-1][1].append(l)
            else:
                parts.append((k, [l]))
        if len(parts) < 2 or any(p["bbox"].contains(fitz.Rect(it["bbox"])) for p in boxes if p["fill"] or p["line"]):
            out.append(it)
            continue
        for _, ls in parts:
            r = _whole(ls)
            out.append(dict(it, bbox=list(r), block=dict(it["block"], lines=ls, bbox=tuple(r))))
    return out


def _filled_in(items):
    """The rows of a form that has been filled in ("Alunno  Pietro Rossi......  Classe  2 B......"), each value over its
    line: a cell for each label and one for each value, that keeps the line under it."""
    rules = sorted((it for it in items if it["kind"] == "rule" and it["width"] < 1.6), key=lambda it: (it["bbox"][1], it["bbox"][0]))
    while rules:
        y = rules[0]["bbox"][1]
        row = sorted((it for it in rules if it["bbox"][1] - y < 1), key=lambda it: it["bbox"][0])
        rules = [it for it in rules if not any(it is o for o in row)]
        said = [it for it in items if it["kind"] == "text" and it["bbox"][3] > y - 6 and it["bbox"][1] < y]
        lines = [(it, l) for it in said for l in it["block"]["lines"]]
        if not lines or any(l["dir"][0] < 0.99 or not -3 < y - l["bbox"][3] < 6 for _, l in lines):
            continue
        lines.sort(key=lambda q: q[1]["bbox"][0])
        over = [[q for q in lines if r["bbox"][0] - 2 < q[1]["bbox"][0] and q[1]["bbox"][2] < r["bbox"][2] + 2] for r in row]
        free = [q for q in lines if not any(q is o for some in over for o in some)]
        # (a name and its value over each line, side by side with others: "Batteria ...... OK    Fari ...... OK")
        if len(row) > 1 and not free and max(map(len, over)) > 1 and min(map(len, over)) > 0 and all(b["bbox"][0] - a["bbox"][2] > 3 for a, b in zip(row, row[1:])):
            cells = []
            for r, some in zip(row, over):
                box = fitz.Rect(some[0][1]["bbox"])
                for _, l in some:
                    box |= l["bbox"]
                it = dict(some[0][0], bbox=list(box), block=dict(some[0][0]["block"], lines=[l for _, l in some], bbox=tuple(box)))
                cells.append({"bbox": _whole([it, r]), "items": [it, r], "fill": None, "line": None})
            items = [it for it in items if not any(it is o for o in said + row)] + [{"kind": "zone", "bbox": list(_whole(said + row)), "cells": cells}]
            continue
        # (each line has one value on it and a label before it; not the amounts over their total)
        if any(len(some) != 1 or r["bbox"][2] - r["bbox"][0] < 40 or not any(0 < r["bbox"][0] - q[1]["bbox"][2] < 90 for q in free) for r, some in zip(row, over)) \
                or any(q[1]["bbox"][0] < r["bbox"][2] and q[1]["bbox"][2] > r["bbox"][0] for q in free for r in row) or not row[0].get("dots") and sum(it["kind"] == "rule" for it in items) < 2:
            continue
        one = lambda q: dict(q[0], bbox=list(q[1]["bbox"]), block=dict(q[0]["block"], lines=[q[1]], bbox=tuple(q[1]["bbox"])))      # noqa: E731
        cells = [{"bbox": fitz.Rect(q[1]["bbox"]), "items": [one(q)]} for q in free]
        cells += [{"bbox": _whole([one(some[0]), r]), "items": [one(some[0]), r]} for r, some in zip(row, over)]
        cells = [dict(c, fill=None, line=None) for c in sorted(cells, key=lambda c: c["bbox"].x0)]
        part = said + row
        items = [it for it in items if not any(it is o for o in part)] + [{"kind": "zone", "bbox": list(_whole(part)), "cells": cells}]
    return items


def _parted(items):
    """The rows of words with something between two of them, or over the last ones: the bars of a chart, each between its
    name and its value; the line to sign on, over the name of who signs, beside a date. Each becomes a row of cells."""
    for it in list(items):
        lines = sorted(it["block"]["lines"], key=lambda l: l["bbox"][0]) if it["kind"] == "text" else []
        if len(lines) != 2 or any(l["dir"][0] < 0.99 for l in lines) or len(_rows(lines)) > 1:
            continue
        p, q = (l["bbox"] for l in lines)
        high = p[3] - p[1]
        o = next((o for o in items if o["kind"] == "image" and p[2] - 1 < o["bbox"][0] and o["bbox"][2] < q[0] + 1 and o["bbox"][3] - o["bbox"][1] < high * 2.2
                  and min(p[3], o["bbox"][3]) - max(p[1], o["bbox"][1]) > high * 0.6), None)
        rule = next((o for o in items if o["kind"] == "rule" and -3 < q[1] - o["bbox"][3] < 8 and p[2] + 8 < o["bbox"][0] < q[0] + 2 and q[2] - 2 < o["bbox"][2]
                     and abs(q[0] + q[2] - o["bbox"][0] - o["bbox"][2]) < 8 and 60 < o["bbox"][2] - o["bbox"][0] < 260), None)
        if rule and any(x is not rule and x["kind"] == "rule" and abs(x["bbox"][1] - rule["bbox"][1]) < 2 for x in items):
            rule = None                             # (two who sign: _with_names)
        if not o and not rule:
            continue
        one = [dict(it, bbox=list(l["bbox"]), block=dict(it["block"], lines=[l], bbox=tuple(l["bbox"]))) for l in lines]
        parts = [[one[0]], [o], [one[1]]] if o else [[one[0]], [rule, one[1]]]
        cells = [{"bbox": _whole(c), "items": c, "fill": None, "line": None} for c in parts]
        zone = {"kind": "zone", "bbox": list(_whole(sum(parts, []))), "cells": cells}
        items = [zone if x is it else x for x in items if x is not (o or rule)]
    return items


def _two_sides(items, lines):
    """What is on the left and on the right of a tall line drawn down the page (the columns of a telephone book), as
    the two parts of a zone. lines: uprights()."""
    for r, _, _ in lines:
        x = (r.x0 + r.x1) / 2
        within = [it for it in items if r.y0 - 4 < (it["bbox"][1] + it["bbox"][3]) / 2 < r.y1 + 4]
        left, right = [it for it in within if it["bbox"][2] < x + 1], [it for it in within if it["bbox"][0] > x - 1]
        cols = [left, right]
        if r.height < 100 or len(left) + len(right) < len(within) or min(sum(it["kind"] == "text" for it in c) for c in cols) < 3 \
                or min(sum(it["kind"] in ("rule", "table") for it in c) for c in cols) < 2 or _goes_on(cols):
            continue
        cells = [{"bbox": _whole(c), "fill": None, "line": None, "items": arrange(_order(c), [])} for c in cols]
        zone = {"kind": "zone", "bbox": list(_whole(within)), "cells": cells}
        return _order([it for it in items if not any(it is o for o in within)] + [zone])
    return items


def arrange(items, boxes, lines=()):
    """The items of a page (layout.page_items) with the ones that stand side by side, or in a box, put
    together: {"kind": "zone", "bbox", "cells": [{"bbox", "items", "fill", "line"}]}. lines: uprights()."""
    items, boxes = _in_boxes(items, boxes), list(boxes)
    within = lambda q: next((p for p in boxes if (p["bbox"] + (-1, -1, 1, 1)).contains(q[0])), None)       # noqa: E731
    inlaid, lines = [q for q in lines if within(q)], [q for q in lines if not within(q)]

    def sides(q):
        """Is this rule the upper or the lower side of some boxes side by side?"""
        on = [p["bbox"] for p in boxes if p["line"] and min(abs(p["bbox"].y0 - q[1]), abs(p["bbox"].y1 - q[3])) < 1.5 and p["bbox"].x0 > q[0] - 2 and p["bbox"].x1 < q[2] + 2]
        return len(on) > 1 and sum(r.width for r in on) > (q[2] - q[0]) * 0.97
    items = [it for it in items if it["kind"] != "rule" or not sides(it["bbox"])]
    made = False
    while boxes:
        p = boxes.pop(0)
        r = p["bbox"]
        inside = [it for it in items if it["kind"] != "zone" and abs(fitz.Rect(it["bbox"]) & r) >= abs(fitz.Rect(it["bbox"])) * 0.8
                  and (r + (-2, -2, 2, 2)).contains(fitz.Point((it["bbox"][0] + it["bbox"][2]) / 2, (it["bbox"][1] + it["bbox"][3]) / 2))
                  or it["kind"] == "rule" and p["fill"] and not p["line"] and -0.5 < it["bbox"][1] - r.y1 < 1.2 and max(abs(it["bbox"][0] - r.x0), abs(it["bbox"][2] - r.x1)) < 3]        # (the line at its foot)
        if not any(it["kind"] in ("text", "table") for it in inside) or any(it["kind"] == "image" and abs(fitz.Rect(it["bbox"])) > abs(r) * 0.85 for it in inside):
            continue
        inner = [q for q in boxes if (r + (-2, -2, 2, 2)).contains(q["bbox"])]
        boxes = [q for q in boxes if not any(q is i for i in inner)]
        items = [it for it in items if not any(it is i for i in inside)]
        if p["line"]:                               # (its sides are not lines to write on)
            inside = [it for it in inside if it["kind"] != "rule" or min(it["bbox"][1] - r.y0, r.y1 - it["bbox"][3]) > 1.5 or it["bbox"][2] - it["bbox"][0] < r.width * 0.9]
        for it in inside:
            if it["kind"] == "text" and p["fill"]:
                it["block"] = dict(it["block"], lines=[dict(l, chars=[(c, q, s, (k[0], k[1], None if k[2] and (p.get("faded") or _near(k[2], p["fill"])) else k[2])) for c, q, s, k in l["chars"]]) if l.get("chars") else l
                                                       for l in it["block"]["lines"]])
        own = [q for q in inlaid if (r + (-1, -1, 1, 1)).contains(q[0])]
        items.append({"kind": "zone", "bbox": list(r), "cells": [dict(p, items=divided(arrange(_order(inside), inner, own), own))]})
        made = True
    items = _two_sides(items, lines)
    rows = len(items)
    items = _parted(_filled_in(items))
    if len(items) != rows:
        items, made = _order(items), True
    bands, k = _with_names(_bands(items)), 0
    now = [it for band in bands for it in band]
    items = [p for it in items for p in ([it] if any(it is o for o in now) else [o for o in now if o.get("of") is it])]
    faced = next((range(i, n) for i in range(len(bands)) for n in range(len(bands), i + 2, -1)
                  if len(_columns(bands[i])) == 2 and _facing(_columns([it for b in bands[i:n] for it in b]))), ())
    while k < len(bands):
        go = None if k in faced else next((n for n in range(next((n for n in range(k + 1, len(bands)) if _signed(bands[n])), len(bands)), k, -1) if _goes_on(_columns([it for b in bands[k:n] for it in b]))), None)
        if go:
            k = go
            continue
        cols = _columns(bands[k])
        lined = _lined(bands, k, lines) or _two_lists(bands, k)
        if not _apart(cols) and not lined:
            k += 1
            continue
        part, n = [it for band in bands[k:lined or k + 1] for it in band], lined or k + 1
        cols = _columns(part)
        edge = min(it["bbox"][0] for c in cols[1:] for it in c)
        side = max(it["bbox"][2] for it in cols[0])
        # (on the left: only a text as wide as its column)
        beside = lambda band: min(it["bbox"][0] for it in band) >= edge - 2 or all(             # noqa: E731
            it["kind"] == "text" and len(it["block"]["lines"]) > 1 and side - 30 < it["bbox"][2] < edge - 4 for it in band)
        # (boxes that end together: what is under one of them, the number of the page, is not in it)
        shut = all(len(c) == 1 and c[0]["kind"] == "zone" and len(c[0]["cells"]) == 1 and c[0]["cells"][0]["line"] for c in cols) and len({round(c[0]["bbox"][3]) for c in cols}) == 1
        while not shut and n < len(bands) and beside(bands[n]) and bands[n][0]["bbox"][1] - max(it["bbox"][3] for it in part) < 60 \
                and len(_columns(part + bands[n])) == len(cols):           # the longer column goes on below the other
            part += bands[n]
            n += 1
        cells = []
        for it in part:                             # a few short words one under the other are lines ended by hand
            if it["kind"] == "text" and len(it["block"]["lines"]) < 5 and max(len(t) for _, t in LK.said(it["block"]["lines"])) < 26:
                it["block"] = dict(it["block"], loose=True)
        cols = _siblings(_columns(part))
        if len(cols) > 2:                           # a strip of colour down the side of a slide: the rest is one page beside it
            slim = lambda c: len(c) == 1 and c[0]["kind"] == "image" and _whole(c).width < 60 and _whole(c).height > _whole(part).height * 0.8     # noqa: E731
            cols = [cols[0], sum(cols[1:], [])] if slim(cols[0]) else [sum(cols[:-1], []), cols[-1]] if slim(cols[-1]) else cols
        for c in cols:
            r = _whole(c)
            if len(c) == 1 and c[0]["kind"] == "zone" and len(c[0]["cells"]) == 1 and r.height > _whole(part).height * 0.8:
                cells.append(c[0]["cells"][0])
            else:
                cells.append({"bbox": r, "fill": None, "line": None, "items": arrange(_order(c), []) if len(c) > 1 else c})
        items = [it for it in items if not any(it is i for i in part)] + [{"kind": "zone", "bbox": list(_whole(part)), "cells": cells}]
        made = True
        k = n
    return _order(items) if made else items


def _two_lists(bands, k):
    """Two columns of short paragraphs, whose rows are not those of each other (a glossary), stay two columns down to their
    end: the band after their last one, or None. (Cut where a white line crosses both by chance they would be read by turns.)"""
    if len(_columns(bands[k])) != 2:
        return None
    n = last = k + 1
    while n < len(bands) and all(it["kind"] == "text" for it in bands[n]) and len(_columns([it for b in bands[k:n + 1] for it in b])) == 2:
        before = [it for b in bands[k:n] for it in b]
        if len(_columns(bands[n])) != 2:            # (the foot of the longer one)
            x = min(it["bbox"][0] for it in bands[n])
            over = [it["bbox"][3] for it in min(_columns(before), key=lambda c: abs(_whole(c).x0 - x))]
            if min(it["bbox"][1] for it in bands[n]) - max(over) > 14:
                break
        n += 1
        last = n
    part = [it for b in bands[k:last] for it in b]
    cols = _columns(part)
    if last - k < 3 or len(cols) != 2 or any(it["kind"] != "text" for it in part) or min(map(len, cols)) < 5:
        return None
    tops = [[it["block"]["lines"][0]["bbox"][1] for it in c] for c in cols]
    few, many = sorted(tops, key=len)
    long = [sum(len(_rows(it["block"]["lines"])) > 1 for it in c) for c in cols]
    return last if min(long) > 1 and sum(any(abs(a - b) < 2 for b in many) for a in few) < len(few) * 0.35 else None


def _lined(bands, k, lines):
    """Short things side by side with a line drawn between each two of them are apart too: the band after the last
    one that goes with them, or None. lines: uprights()."""
    cols = _columns(bands[k])
    if len(cols) < 3:
        return None
    n = k + 1
    while n < len(bands) and len(_columns(bands[n])) == len(cols) == len(_columns([it for b in bands[k:n + 1] for it in b])) \
            and any(q[0].y0 - 3 < _whole(bands[k]).y0 and _whole(bands[n]).y1 < q[0].y1 + 3 for q in lines):
        n += 1
    cols = [_whole(c) for c in _columns([it for b in bands[k:n] for it in b])]
    top, low = min(c.y0 for c in cols), max(c.y1 for c in cols)
    between = lambda a, b: any(a.x1 < q[0].x0 and q[0].x1 < b.x0 and min(q[0].y1, low) - max(q[0].y0, top) > max((low - top) * 0.6, 20) for q in lines)       # noqa: E731
    return n if all(between(a, b) for a, b in zip(cols, cols[1:])) else None


def uprights(page, taken, boxes=()):
    """The lines down the page, on their own, that divide two columns: [(box, thickness, colour)]. taken: the tables.
    boxes: panels(), whose sides are not such lines."""
    from .document import _shown
    out = []
    for d in PG.seen(page, True):
        r, color = _shown(page, d["rect"]), d.get("fill") or d.get("color")
        thick = max(r.width, (d.get("width") or 0) if d.get("color") else 0)
        if color and thick < 3 and r.height > 20 and min(color) < 0.95 and not any((fitz.Rect(t) + (-3, -3, 3, 3)).contains(r) for t in taken) \
                and not any((q + (-3, -3, 3, 3)).contains(r) and min(r.x0 - q.x0, q.x1 - r.x1) < 8 for q in (p["bbox"] for p in boxes)):
            out.append((r, thick, color))
    # (a short one, only with another just as long beside it)
    out = [o for o in out if o[0].height > 40 or any(q[0].x0 > o[0].x1 + 40 or q[0].x1 < o[0].x0 - 40 for q in out if abs(q[0].y0 - o[0].y0) < 0.5 and abs(q[0].y1 - o[0].y1) < 0.5)]
    # (not one with a line across at its end: it joins the boxes of a chart, the matches of a tournament)
    flat = [_shown(page, d["rect"]) for d in PG.seen(page, True)] if out else []
    flat = [q for q in flat if q.height < 3 and 8 < q.width < 200]
    return [(r, *o) for r, *o in out if not any(min(abs(q.y0 - r.y0), abs(q.y1 - r.y1)) < 1.5 and q.x0 - 1.5 < r.x0 < q.x1 + 1.5 for q in flat)]


def divided(items, lines):
    """Notes in the parts side by side (arrange) the line between two of them, "after": (x, thickness, colour)."""
    for k, it in enumerate(items):
        if it["kind"] != "zone" or len(it["cells"]) < 2:
            continue
        box, cells = fitz.Rect(it["bbox"]), it["cells"]
        for n, (c, then) in enumerate(zip(cells, cells[1:])):
            if c["fill"] or c["line"] or then["fill"] or then["line"]:
                continue
            for r, thick, color in lines:
                x = (r.x0 + r.x1) / 2
                if c["bbox"][2] - 1 < x < then["bbox"][0] + 1 and min(r.y1, box.y1) - max(r.y0, box.y0) > max(box.height * 0.6, 20) and r.y0 > box.y0 - 30:
                    cells[n] = c = dict(c, after=(x, thick, color))
                    # as long as it is drawn, down to what comes next
                    foot = min([r.y1] + [o["bbox"][1] - 4 for o in items if o["bbox"][1] > box.y1 - 2])
                    if foot > it["bbox"][3]:
                        it["bbox"][3] = foot
                    break
    return items


def _near(a, b):
    return max(abs(x - y) for x, y in zip(a, b)) < 0.03
