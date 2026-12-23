"""What goes with the words of a page without being text: the line under or through them (Word,
the browsers and LibreOffice draw it as a thin rectangle) and the area of a link. When the
words are moved, written again or deleted, these follow them."""
import re

import pymupdf as fitz

from . import pages as PG

NO_TEXT = dict(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
               text=fitz.PDF_REDACT_TEXT_NONE)


def _shown(page, r):
    return fitz.Rect(r) * page.rotation_matrix


def _chars(page, flags):
    """{box of a line: [(x0, x1, origin) of its characters]}, displayed coordinates."""
    out = {}
    for b in PG.text(page, "rawdict", flags)["blocks"]:
        for l in b.get("lines", []):
            boxes = [(_shown(page, c["bbox"]), (fitz.Point(c["origin"]) * page.rotation_matrix).x) for s in l["spans"] if s.get("alpha", 255) > 0 for c in s["chars"]]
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
        for r in rows:
            if r.y0 > area.y1 or r.y1 < area.y0 or r.x0 < area.x0 or r.x1 > area.x1 or r.width < 3:
                continue
            found.append({"kind": "rule", "rect": r, "d": d, "others": [q for q in rows if q is not r],
                          "thick": max(r.height, (d.get("width") or 0) if d.get("color") else 0)})
    for l in page.get_links():
        r = fitz.Rect(l["from"])
        if l.get("xref") and (r & area).is_valid and not (r & area).is_empty:
            found.append({"kind": "link", "rect": r, "d": l})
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
            elif not l["bbox"].y0 < mid < l["bbox"].y1 or r.height > size * 2.2:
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
            if abs(left) > size * 0.4 + 1 or abs(right) > size * 0.4 + 1:
                continue                            # a line of its own (a table, a rule), not of these words
            m.update(line=j, first=a, last=b, left=left, right=right, base=base, size=size,
                     ink=next((x["color"] for x in l["spans"]), 0))
            out.append(m)
            break
    return out


def _pdf_rect(page, r):
    r = (fitz.Rect(r) * ~PG.ctm(page)).normalize()
    return "[%.3f %.3f %.3f %.3f]" % tuple(r)


def place(page, marks, where, color=None):
    """where(mark): the boxes (displayed) it goes to, none to take it away, None to leave it
    where it is. color: the new colour of the words, for the lines that had their colour."""
    from .document import _unrot
    todo = [(m, where(m)) for m in marks]
    todo = [(m, [fitz.Rect(r) for r in to]) for m, to in todo if to is not None]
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
            page.add_redact_annot(_to_text(page, fitz.Rect(r.x0 - t, mid - t, r.x1 + t, mid + t)), fill=False)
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
                page.draw_rect(_unrot(page, fitz.Rect(r.x0, mid - t / 2, r.x1, mid + t / 2)), color=None, fill=shade,
                               fill_opacity=d.get("fill_opacity") or d.get("stroke_opacity") or 1)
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
