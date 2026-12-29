"""Export to Word (.docx) and Excel (.xlsx), keeping styles, images and tables,
plus the recognised handwriting."""
import copy
import io
import math
import re
from collections import Counter
from xml.sax.saxutils import escape

import pymupdf as fitz
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.text.paragraph import Paragraph
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import fonts as F
from . import looks as LK
from . import marks as MK
from . import pages as PG
from .pages import table_page

HAND_FONT = "Segoe Print"


def _tables(page):
    """The tables of a page, in displayed coordinates. (One row alone too, if there is something in
    its cells: the head of a table that goes on in the next page, or the photographs of some goods.)"""
    seen = lambda t: sum(any((fitz.Rect(c) + (-1, -1, 1, 1)).contains(i["bbox"]) for i in page.get_image_info()) for c in t.rows[0].cells if c)      # noqa: E731
    try:
        page, _tables.keep = table_page(page)       # the tables read their text from this page
        return [t for t in MK.tables(page) if t.col_count >= 2 and (
            t.row_count >= 2 or (t.bbox[3] - t.bbox[1] < 60 or seen(t) >= 2) and hasattr(t, "extract") and sum(bool((c or "").strip()) for c in t.extract()[0]) >= 2)]
    except Exception:
        return []


def _inside(rect, rects):
    c = fitz.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
    return any(r.contains(c) for r in rects)


def _ink_lines(ink, pi):
    """Recognised lines to export (handwriting and scanned print, as read or rewritten)."""
    return list(ink.get(pi, []))


def _hidden_rects(page):
    """Invisible text: a scanner's OCR layer or the searchable copy of rewritten print.
    On a page Calamo has read, the recognised lines replace it in the export."""
    out = []
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            for s in l["spans"]:
                if s["text"].strip() and s.get("alpha", 255) == 0:
                    out.append(fitz.Rect(s["bbox"]))
    return out


# --------------------------------------------------------------------------- Word
def _font_size(line):
    printed = line.get("kind") == "print"
    return max(8, min(round((line["bbox"][3] - line["bbox"][1]) * (0.75 if printed else 0.8)), 28))


_mark = LK.MARK


def _line_text(l):
    return LK.plain("".join(sp["text"] for sp in l["spans"]))


def _set(lines, W=None, left=0.0, right=None):
    """How lines (boxes) are set: "left", "center", "right" or "justify"."""
    x0, x1 = [b[0] for b in lines], [b[2] for b in lines]
    same = lambda v, by=1.6: max(v) - min(v) <= by
    if len(lines) == 1:
        if W and abs((x0[0] + x1[0]) / 2 - W / 2) < 12 and x1[0] - x0[0] < W * 0.7 and x0[0] - left > 20:
            return "center"
        return "right" if right and right - x1[0] < 2 and x0[0] > (W or right) * 0.45 else "left"
    if same(x0):
        return "justify" if len(lines) > 2 and same(x1[:-1]) or len(lines) == 2 and same(x1, 0.4) and x1[0] - x0[0] > 20 * (lines[0][3] - lines[0][1]) else "left"
    if len(lines) > 2 and same(x0[1:]) and same(x1[:-1]):
        return "justify"                            # the first line set in
    if len(lines) == 2 and same(x1) and 4 < x0[0] - x0[1] < 60 and x0[1] - left < 3 and x1[0] - x0[1] > 12 * (lines[0][3] - lines[0][1]):
        return "justify"
    if len(lines) == 2 and 4 < x0[0] - x0[1] < 60 and x1[0] - x0[1] > 22 * (lines[0][3] - lines[0][1]):
        return "left"                               # (two long lines that end together by chance)
    if same([a + b for a, b in zip(x0, x1)], 5):
        return "center"
    return "right" if same(x1) or LK.against_right(lines) else "left"


_DOTS = re.compile(r"(\. ?){6,}\s*$")


def _bare_number(lines, sign, first):
    """Is this the number of an item of a list, alone and without a dot, with the text of the item set in beside it?"""
    left = first["bbox"][0]
    return bool(re.fullmatch(r"\d{1,2}(?:\.\d{1,2}){0,3}", _line_text(sign).strip())) and left - sign["bbox"][2] > first["spans"][0]["size"] * 0.4 and left - sign["bbox"][0] < 45 \
        and re.match(r"\s*[^\W\d_](?:[^\W\d_]|['\u2019]|\s+[^\W\d_]{2})", _line_text(first)) is not None \
        and all(l is sign or abs(l["bbox"][0] - (left if l["spans"][0]["text"].strip()[:1].isalpha() else sign["bbox"][0])) < 1.5 for l in lines)


def _paragraphs(b, upright, edge=None):
    """The lines of a block of text as paragraphs: [[(what joins it to the one before, line)]].
    A new one starts at each item of a list, and where a line was ended before the margin
    (an address, a list of names): the next word would have fit. edge: where its column ends."""
    out = []
    heavy = lambda l: {bool(sp["flags"] & 16 or "bold" in sp["font"].lower()) for sp in l["spans"] if sp["text"].strip()}         # noqa: E731
    # (a name in bold and what it is, both ended well before their column does)
    if edge and upright and len(b["lines"]) == 2 and [heavy(l) for l in b["lines"]] == [{True}, {False}] and abs(b["lines"][0]["bbox"][0] - b["lines"][1]["bbox"][0]) < 1.5:
        p, q = (l["bbox"] for l in b["lines"])
        said = _line_text(b["lines"][1])
        if q[1] > p[3] - (p[3] - p[1]) * 0.5 and p[2] + (q[2] - q[0]) * (len((said.split() or [""])[0]) + 1) / max(len(said), 1) < edge - (p[3] - p[1]):
            b = dict(b, loose=True)
    right = max(l["bbox"][2] for l in b["lines"])
    wide = right - min(l["bbox"][0] for l in b["lines"])
    middle = upright and len(b["lines"]) > 1 and _set([l["bbox"] for l in b["lines"]]) in ("center", "right") and not b.get("set_in")
    own = upright and not b.get("set_in") and LK.by_hand(LK.said(b["lines"]))
    if middle and len(b["lines"]) < 9 and not own:
        own = LK.ended_by_hand([(l["bbox"], _line_text(l)) for l in b["lines"]])
    prev, alone, voices, days = None, False, LK.voices(b["lines"]), LK.dated([_line_text(l) for l in b["lines"]]) if upright else ()
    for n, l in enumerate(b["lines"]):
        text = _line_text(l)
        if prev is None:
            out.append([("", l)])
        elif not upright:
            out[-1].append((" ", l))
        else:
            p, q = prev["bbox"], l["bbox"]
            h = min(p[3] - p[1], q[3] - q[1])
            word = (text.split() or [""])[0]
            first = (q[2] - q[0]) * (len(word) + 1) / max(len(text), 1)
            room = wide - (p[2] - p[0]) if middle else right - p[2]
            if min(p[3], q[3]) - max(p[1], q[1]) >= 0.5 * h and q[0] >= (p[2] if q[0] >= p[2] - 2 else _ends([prev])[0][2]) - 2:       # the same row of the page
                sign = l.get("sign") or bool(_mark.fullmatch(text.strip() + " "))          # (some boxes to tick on a row)
                row = [_line_text(m) for m in b["lines"] if min(p[3], m["bbox"][3]) - max(p[1], m["bbox"][1]) >= 0.5 * h]
                pieces = 0 if any("__" in t for t in row) else len(row)             # (four or more: a row of a table)
                led = (LK.LED.search(text) or _DOTS.search(text)) and re.fullmatch(r"[\dIVXLC.]+", _line_text(prev).strip()) and q[0] - p[2] > h * 0.4                         # (the number of a chapter, in an index)
                bold = [{bool(sp["flags"] & 16) for sp in m["spans"] if sp["text"].strip()} for m in (prev, l)]
                named = bold == [{True}, {False}] and len(b["lines"]) == 2          # ("Duration", in bold, and what it is)
                near = not led and q[0] - (_ends([prev])[0][2] if sign else p[2]) <= h * (0.5 if sign or pieces > 3 or LK.odd(prev, l) or named or len(out[-1]) == 1 and re.fullmatch(r"\d{1,2}[:.]\d\d", _line_text(prev).strip()) else 0.9)     # (an hour, and what happens then)
                alone = alone or not led and _bare_number(b["lines"], prev, l) and len(out[-1]) == 1
                out[-1].append((" " if near and not (alone and len(out[-1]) == 1) else "\t", l))
            elif own or n in days or re.match(r"\s*IBAN\b[: ]*[A-Z]{2}\d", text) or l.get("item") or id(l) in voices or LK.aside(prev, l) or b.get("loose") and not LK.cut_word(_line_text(prev), text) or LK.odd(prev, l) or LK.raised_number(l["spans"]) or LK.LED.search(_line_text(prev)) or LK.BLANK.search(_line_text(prev)) or _mark.match(text) or LK.PHONE.match(text) or l.get("sign") or out[-1][-1][0] == "\t" and not out[-1][0][1].get("sign") and not _mark.match(_line_text(out[-1][0][1])) and not _bare_number(b["lines"], *(m for _, m in out[-1][:2])) or len(b["lines"]) < 7 and LK.NEW_LINE.match(text) and wide < h * 26 or not prev.get("flows") and first < room - h * (0.2 if len(b["lines"]) == 2 else 0.5) and not LK.cut_word(_line_text(prev), text):
                out.append([("", l)])
            else:
                out[-1].append((" ", l))
        prev, alone = l, l.get("sign") or bool(_mark.fullmatch(text.strip() + " ") or _mark.fullmatch(text.strip()))
    return out


def _hex(color):
    return "".join(f"{max(0, min(255, round(v * 255))):02X}" for v in color[:3])


def _shade(props, color):
    """The colour behind a piece of text or a cell (rPr or tcPr)."""
    shd = OxmlElement("w:shd")
    for k, v in (("val", "clear"), ("color", "auto"), ("fill", _hex(color))):
        shd.set(qn("w:" + k), v)
    props.append(shd)


def _write_runs(para, pieces):
    """[(text, span, look)] with font, size, colour, lines under and through."""
    for (text, sp, look), (script, size) in zip(pieces, LK.script(pieces)):
        if not text:
            continue
        if sp.get("bar") and text.strip() == "■":   # the coloured bar of a legend: some spaces with that colour behind
            c = sp["color"]
            text, look = " " * max(round(sp["bar"] / (size * 0.278)), 2), (False, False, (c >> 16 & 255, c >> 8 & 255, c & 255))
            look = (*look[:2], tuple(v / 255 for v in look[2]))
        run = para.add_run(text)
        bold, italic, serif, mono = F.style_from(F.clean_name(sp["font"]), sp["flags"])
        run.bold, run.italic = bold, italic
        if script == "super":                       # Word makes it small by itself
            run.font.superscript = True
        elif script == "sub":
            run.font.subscript = True
        run.font.size = Pt(round(size * 2) / 2)
        run.font.name = F.css_family(sp["font"], sp["flags"]) if "☑" not in text else "Segoe UI Symbol"        # (else Word takes the coloured one of the faces)
        c = sp["color"]
        run.font.color.rgb = RGBColor((c >> 16) & 255, (c >> 8) & 255, c & 255)
        if sp.get("spread"):
            wide = OxmlElement("w:spacing")
            wide.set(qn("w:val"), str(round(sp["spread"] * 20)))
            run._r.rPr.find(qn("w:color")).addnext(wide)
        if look[0]:
            run.underline = True
        if look[1]:
            run.font.strike = True
        if look[2] is not None:
            _shade(run._r.get_or_add_rPr(), look[2])
        if sp.get("bar") and not text.strip():
            para.add_run(" ").font.size = run.font.size          # (its words are a little further)


def _join(para, pieces):
    """A line goes on in the next: a space, or a word cut in two put together."""
    if para.runs:
        before, between = LK.join(para.runs[-1].text, "".join(p[0] for p in pieces))
        if between:
            if not para.runs[-1].text.endswith(" "):
                para.runs[-1].text += between       # (in a run of its own it would be as wide as in a text of 11 points)
        else:
            para.runs[-1].text = before


ALIGN = {"center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}


def _ends(lines):
    """The boxes of these lines, without the spaces at their end."""
    return [(q[0], q[1], max((c[1].x1 for c in l["chars"] if not c[0].isspace()), default=q[2]) if l.get("chars") else q[2], q[3])
            for q, l in ((l["bbox"], l) for l in lines)]


def _after_sign(line):
    """(the space after the sign of the item of a list, where its text begins) if the line has both."""
    chars = line.get("chars") or ()
    text = "".join(c[0] for c in chars)
    found = _mark.match(text)
    if not found or "....." in text or found.end() >= len(chars) or not chars[found.end() - 1][0].isspace():
        return None
    k = found.end() - 1
    x, y = chars[k + 1][1], chars[0][1]
    return (k, x.x0) if x.x0 - y.x1 > 2 and len(found.group().strip()) < 5 else None


def _set_in(lines):
    """How much the first line of a paragraph is set in from the others."""
    first, rest = lines[0][0], [b[0] for b in lines[1:]]
    return first - min(rest) if rest and max(rest) - min(rest) <= 1.6 and 4 < first - min(rest) < 72 else 0


def _goes_over(lines):
    """Is this the beginning of a paragraph that goes on in the next column: two lines or more from side to side, the first set in?"""
    ends = _ends(lines)
    return len(lines) > 1 and 4 < ends[0][0] - min(e[0] for e in ends) < 30 and max(e[0] for e in ends[1:]) - ends[1][0] < 1.5 \
        and max(e[2] for e in ends) - min(e[2] for e in ends) < 1 and _stretched([*lines, None])


def _stretched(lines):
    """Are the spaces of all these lines wider than those of the last? Then they go from side to side, also if they
    are only two."""
    wide = lambda l: [(q[1].x0 - p[1].x1) / c[1].width for p, c, q in zip(l.get("chars") or (), l["chars"][1:], l["chars"][2:])       # noqa: E731
                      if c[0] == " " and " " not in (p[0], q[0]) and c[1].width > 0.5]
    over = lines[-1:] == [None]                     # (no last line: it is in another column)
    lines = lines[:-1] if over else lines
    if len(lines) < 2 or not all(l["dir"][0] > 0.99 and l.get("chars") for l in lines):
        return False
    each, ends = [wide(l) for l in lines], [e[2] for e in _ends(lines)]
    usual = lambda q: sorted(q)[len(q) // 2] if q else 1        # noqa: E731
    if over:
        return all(len(q) > 3 and usual(q) > 1.02 for q in each)
    return all(len(q) > 3 and usual(q) > usual(each[-1]) + 0.02 for q in each[:-1]) and usual(each[-1]) < 1.01 and ends[-1] < min(ends[:-1])


def _write_text(word, b, bb, gap, W, left, usable, edges=()):
    """A block of digital text: its paragraphs, with the font, size and colour of every piece."""
    tall_ = 0.0
    upright = all(l["dir"][0] > 0.99 for l in b["lines"])
    whole = _set([l["bbox"] for l in b["lines"]]) if upright and len(b["lines"]) > 1 else "left"
    if whole == "center" and len(b["lines"]) < 7 and bb[2] - bb[0] < W * (0.6 if len(b["lines"]) < 4 else 0.5) and abs(bb[0] + bb[2] - W) < 6 and not any(re.search(r"[-\u00ad\u2010]\s*$", _line_text(l)) for l in b["lines"]):       # (an invitation: much narrower than the page, its lines end where they were meant to)
        b = dict(b, loose=True)
    if b.get("set_in") or whole == "right" and _goes_over(b["lines"]):
        whole = "justify"
    if whole == "right" and len(b["lines"]) < 7 and bb[2] - bb[0] < W * 0.4 and not any(LK.cut_word(_line_text(p), _line_text(l)) for p, l in zip(b["lines"], b["lines"][1:])):       # (who signs, at the right)
        b = dict(b, loose=True)
    parts = _paragraphs(b, upright, left + usable)
    for nth, lines in enumerate(parts):
        para = word.add_paragraph()
        pf = para.paragraph_format
        if gap is not None:
            pf.space_before = gap
        gap = None
        boxes = _ends([l for _, l in lines]) if upright else [l["bbox"] for _, l in lines]
        x0, x1 = (min(q[0] for q in boxes), max(q[2] for q in boxes)) if upright else (bb[0], bb[2])
        one = upright and 1 < len(lines) and all(j != "\t" for j, _ in lines) and max(q[1] for q in boxes) < min(q[3] for q in boxes) - 2      # the pieces of one row
        mode = _set([(x0, boxes[0][1], x1, boxes[0][3])] if one else boxes, W, left, left + usable) if upright else "left"
        if b.get("set_in") and len(lines) > 1:
            mode = "justify"
        elif b.get("side") and not any(j == "\t" for j, _ in lines):
            mode = b["side"]
        elif mode == "left" and whole in ("center", "right") and not (whole == "center" and _mark.match(_line_text(lines[0][1]))):
            mode = whole
        elif mode == "center" and (whole == "right" or _mark.match(_line_text(lines[0][1]))):       # (the items of a list are never centred)
            mode = "right" if whole == "right" else "left"
        elif mode == "right" and len(lines) == 1 and whole == "left" and any(abs(l["bbox"][0] - x0) < 1 and l is not lines[0][1] for l in b["lines"]):
            mode = "left"                           # (it begins under the others, and is as long as the column by chance)
        elif mode == "right" and len(lines) > 1 and all(j != "\t" for j, _ in lines) and _goes_over([l for _, l in lines]):
            mode = "justify"
        first_in = _set_in(boxes) if upright and mode in ("left", "justify") and not any(j == "\t" for j, _ in lines) else 0
        if mode == "left" and len(boxes) > 1 and any(all(abs(q[2] - e) < 0.7 for q in boxes[:-1]) for e in edges):
            mode = "justify"                        # two lines say little alone: as the other paragraphs of the page
        elif mode == "left" and all(k == 0 or j == " " or k == 1 and j == "\t" for k, (j, _) in enumerate(lines)) and _stretched(
                [l for _, l in (lines[1:] if len(lines) > 1 and lines[1][0] == "\t" else lines)]):
            mode = "justify"
            if left + usable - x1 > 6:
                pf.right_indent = Pt(left + usable - x1)
        sign = _after_sign(lines[0][1]) if upright and mode in ("left", "justify") else None
        if sign and len(b["lines"]) == 1 and x0 > left + usable * 0.5 and _line_text(lines[0][1]).strip()[0] in "\u2013\u2014-":
            sign = None                             # (who said it, under a quotation)
        hang = len(lines) > 1 and lines[1][0] == "\t" and (lines[0][1].get("sign") or _mark.match(_line_text(lines[0][1])) or _bare_number(b["lines"], lines[0][1], lines[1][1]))
        if hang and len(lines) == 2 and len(_line_text(lines[0][1]).split()) > 2 and boxes[1][0] - boxes[0][2] > 40 and boxes[1][2] - left > usable * 0.95 and boxes[1][2] - boxes[1][0] < usable * 0.25:
            hang = False                            # (a question and, at the end of its row, the points it is worth)
        indent = x0 - left
        if mode in ALIGN:
            para.alignment = ALIGN[mode]
        off = (x0 + x1) / 2 - left - usable / 2      # its middle is not the one of the text of the page
        most = (usable - (x1 - x0) * 1.08) / 2
        if most < abs(off) < most + 8 and len(parts) > 1:
            off = most if off > 0 else -most        # (as far as the shorter lines over it, or nearly)
        if mode == "center" and 2 < abs(off) <= most:
            if off > 0:
                pf.left_indent = Pt(off * 2)
            else:
                pf.right_indent = Pt(-off * 2)
        elif mode == "right" and 3 < left + usable - x1 < usable - (x1 - x0) * 1.4:
            pf.right_indent = Pt(left + usable - x1)
        elif mode == "right" and (whole == "right" or len(b["lines"]) == 1) and left + usable - x1 > 3 and usable > (bb[2] - bb[0]) * 1.03 + 3:       # (nearly as wide as its column)
            pf.right_indent = Pt(min(left + usable - x1, usable - (bb[2] - bb[0]) * 1.03))
        if hang:                                    # the item of a list: its sign, then the text set in
            text_x = lines[1][1]["bbox"][0]
            pf.left_indent = Pt(max(text_x - left, 6))
            pf.first_line_indent = Pt(min(x0 - text_x, 0))
            if _line_text(lines[0][1]).strip() in ("☐", "☑", "■") and text_x - x0 < max(sp["size"] for sp in lines[1][1]["spans"]) * 1.2:
                lines = [lines[0], (" ", lines[1][1]), *lines[2:]]          # (too near for a tab: it would go to the next stop)
        elif sign and not (len(boxes) > 1 and abs(boxes[1][0] - x0) < 2):         # its sign and its text on one line
            k, text_x = sign
            pf.left_indent = Pt(max(text_x - left, 6))
            pf.first_line_indent = Pt(min(x0 - text_x, 0))
            first = lines[0][1]
            first["chars"][k] = ("\t", *first["chars"][k][1:])
        elif upright and mode in ("left", "justify") and len(boxes) > 1 and _mark.match(_line_text(lines[0][1])) and boxes[1][0] - x0 > 4:
            pf.left_indent = Pt(boxes[1][0] - left)          # the lines of an item under its text
            pf.first_line_indent = Pt(x0 - boxes[1][0])
        elif mode in ("left", "justify") and indent > 3 and (len(lines) == 1 or len(parts) > 1 or x1 - x0 > usable * 0.6 or indent < usable * 0.15 or lines[1][0] == "\t"):
            if len(lines) == 1 and mode == "left" and indent > max(usable * 0.4, usable - (x1 - x0) * 1.08) and x1 > left + usable - 6 and _mark.match(_line_text(lines[0][1])) is None:
                para.alignment = ALIGN["right"]     # (no room for a hair more: it keeps its end)
                pf.right_indent = Pt(max(left + usable - x1, 0))
                indent = 0
            pf.left_indent = Pt(min(indent, max(usable * 0.6, usable - (x1 - x0) * (1 if any(j == "\t" for j, _ in lines) else 1.08))))        # (not a column: its text takes the whole line)
        elif mode == "left" and len(lines) < 4 and indent > usable * 0.4 and x1 - x0 < usable * 0.4:      # a few words on the right
            pf.left_indent = Pt(min(indent, usable - (x1 - x0) * 1.08))
            pf.right_indent = Pt(max(usable - indent - (x1 - x0) * 1.08, 0))
        elif mode in ("left", "justify") and (len(lines) == 1 and -9 < indent or left < 18.5 and -18 < indent) and indent < -3:
            pf.left_indent = Pt(indent)
        if len(lines) == 1 and upright and mode in ("left", "center") and x1 - x0 > max(usable - 1.5, 120) and not pf.right_indent and not hang:
            pf.right_indent = Pt(-5)                # (the line as wide as the text: Word measures a hair more, and its last word must not go down)
            if mode == "center":
                pf.left_indent = Pt(-5)
        if mode == "left" and upright and not hang and not sign and len(boxes) > 1 and indent > 12 and not pf.right_indent and all(j == " " for j, _ in lines[1:]):
            # (narrow on purpose, as what is said in a script: no line had room for the next word, but the page had)
            next_ = [q[2] + (r[2] - r[0]) * (len(_line_text(l).split()[0]) + 1) / max(len(_line_text(l)), 1) for q, r, (_, l) in zip(boxes, boxes[1:], lines[1:]) if _line_text(l).split()]
            if next_ and x1 < min(next_) < left + usable * 0.97:
                pf.left_indent = pf.left_indent or Pt(indent)
                pf.right_indent = Pt(left + usable - (x1 + min(next_)) / 2)
        if mode in ("left", "justify") and upright and not hang and not sign and len(boxes) > 1 and not pf.first_line_indent and all(j != "\t" for j, _ in lines) \
                and max(q[0] for q in boxes[1:]) - min(q[0] for q in boxes[1:]) < 1.6 and 4 < boxes[1][0] - x0 < 60:         # (the entry of a dictionary)
            pf.left_indent = Pt(max(boxes[1][0] - left, 6))
            pf.first_line_indent = Pt(x0 - boxes[1][0])
        if first_in and not hang and not sign:
            pf.first_line_indent = Pt(first_in)
        if upright and len(lines) > 1:              # as far apart as on the page
            steps = [b[3] - a[3] for a, b in zip(boxes, boxes[1:]) if b[3] - a[3] > 3]
            tall = max(sp["size"] for _, l in lines for sp in l["spans"])
            if steps and tall * (1.02 if tall < 20 else 0.9) < min(steps) and max(steps) - min(steps) < tall * 0.5:
                pf.line_spacing = Pt(sum(steps) / len(steps))
        elif upright and all(j == "\t" for j, _ in lines[1:]) and len(parts) > 1:        # (an address: a line, a paragraph)
            k, ends = nth, [_ends([l for _, l in q]) for q in parts]
            step = ends[max(k, 1)][0][3] - ends[max(k, 1) - 1][-1][3]
            size = max(sp["size"] for sp in lines[0][1]["spans"])
            if size * (1.02 if size < 20 else 0.9) < step < size * (3 if any(LK.BLANK.search(_line_text(l)) for q in parts for _, l in q) else 2):
                pf.line_spacing = Pt(step)
        if upright and len(lines) > 1 and all(j == " " for j, _ in lines[1:]) and nth:          # (with some room over it)
            over = boxes[0][3] - _ends([l for _, l in parts[nth - 1]])[-1][3]
            size = max(sp["size"] for sp in lines[0][1]["spans"])
            over -= pf.line_spacing.pt if hasattr(pf.line_spacing, "pt") else size * 1.15
            if 1.5 < over < size * 2:
                pf.space_before = Pt(over)
                tall_ += over
        rows = sum(1 for k, (j, l) in enumerate(lines) if not k or j != "\t" and not (upright and abs(l["bbox"][3] - lines[k - 1][1]["bbox"][3]) < 3))
        tall_ += rows * (pf.line_spacing.pt if isinstance(pf.line_spacing, Pt) or hasattr(pf.line_spacing, "pt") else 1.2 * max(sp["size"] for _, l in lines for sp in l["spans"]))
        strip = lines[0][1].get("strip") if upright and len(lines) == 1 and lines[0][1].get("chars") else None
        if strip and lines[0][1]["chars"][0][3][2] is not None:     # (not when it is the colour of its cell) words on a strip of colour: the colour goes from side to side of it
            l = lines[0][1]
            shade = l["chars"][0][3][2]
            lines = [(lines[0][0], dict(l, chars=[(t, r, s, (look[0], look[1], None)) for t, r, s, look in l["chars"]]))]
            _on_strip(para, strip, shade, boxes[0], left, usable)
        for li, (join, l) in enumerate(lines):
            if l.get("chars") and len(lines) == 1 and upright and mode in ("left", "justify") and LK.BLANK.search(_line_text(l)):
                l = dict(l, chars=_blanks(l["chars"], pf, left, usable))
            if l.get("chars") and li + 1 < len(lines) and lines[li + 1][0] == "\t":
                l = dict(l, chars=l["chars"][:next((n for n in range(len(l["chars"]), 0, -1) if not l["chars"][n - 1][0].isspace()), len(l["chars"]))])
            if join == "\t" and li + 1 == len(lines) and _DOTS.search(was := _line_text(lines[li - 1][1])) and LK.LED.search(was + _line_text(l)):
                join = " "                          # (the number of the page, a little further than the dots)
            if join == "\t" and (not hang or li > 1) and l["bbox"][0] - left > 1:            # side by side: where it was
                if all(j == " " for j, _ in lines[li + 1:]) and not LK.LED.search(_line_text(l)) and boxes[-1][2] - left > usable * 0.95 and abs(boxes[-1][3] - boxes[li][3]) < 4:       # up to the margin: it would not fit
                    pf.tab_stops.add_tab_stop(Pt(min(boxes[-1][2] - left, usable)), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS if l.get("led") else WD_TAB_LEADER.SPACES)
                else:
                    pf.tab_stops.add_tab_stop(Pt(l["bbox"][0] - left), WD_TAB_ALIGNMENT.LEFT, WD_TAB_LEADER.DOTS if l.get("led") else WD_TAB_LEADER.SPACES)
            pieces = LK.runs(l["chars"]) if l.get("chars") else [(LK.plain(sp["text"]), sp, (False, False, None)) for sp in l["spans"]]
            if li:
                if join == " ":
                    _join(para, pieces)
                else:
                    tab = para.add_run(join)
                    if join == "\t" and l.get("led") and len(l["led"]) == 3:            # (the dots, in their colour)
                        tab.font.color.rgb = RGBColor(*(round(v * 255) for v in l["led"]))
            _write_runs(para, pieces)
        if upright and all(j == "\t" for j, _ in lines[1:]) and (re.search(r"\w\s*\.{5,}\s*\w{1,5}\s*$", para.text) or LK.LED.search(para.text)):         # a line of an index: the number at the margin
            for run in para.runs:
                if re.search(r"\.{5,}|(\. ?){5,}", run.text):
                    run.text = re.sub(r"\s*(\.{5,}|(\. ?){5,})\s*", "\t", run.text, count=1)
                    if re.search(r"\t[^\t]{1,12}$", para.text):
                        pf.tab_stops.add_tab_stop(Pt(min(x1 - left, usable)), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
                    break
        if b.get("bar") and mode in ("left", "justify"):
            _rule(para, b["bar"][0], b["bar"][1], "left", True)
            para._p.pPr.find(qn("w:pBdr"))[0].set(qn("w:space"), str(round(min(max(b["bar"][2], 1), 31))))
    return tall_


def _blanks(chars, pf, left, usable):
    """The blanks to fill in of a line ("nome ________ nato a ______"): each one before other words is a
    tab with a line, that ends where it did."""
    chars = chars[:next(n for n in range(len(chars), 0, -1) if not chars[n - 1][0].isspace())]
    text, out, last = "".join(c[0] for c in chars), [], 0
    if len(text) != len(chars) or "\t" in text:
        return chars
    for m in re.finditer(r"_{6,}", text):
        c, end = chars[m.start()], chars[m.end() - 1][1].x1
        if m.end() == len(text):                        # the last one is as it was, a little shorter if it may not fit
            return out + chars[last:m.end() - (2 if end - left > usable - 12 else 0)]
        out += [*chars[last:m.start()], ("\t", fitz.Rect(c[1].x0, c[1].y0, end, c[1].y1), *c[2:])]
        pf.tab_stops.add_tab_stop(Pt(min(end - left, usable - 1)), WD_TAB_ALIGNMENT.LEFT, WD_TAB_LEADER.LINES)
        last = m.end()
    return out + chars[last:]


def _goes_on(one, two):
    """Does the text at the foot of a column go on at the top of the next one?"""
    a, b = one["block"]["lines"], two["block"]["lines"]
    if two["bbox"][1] > one["bbox"][3] - min(40, (one["bbox"][3] - one["bbox"][1]) * 0.6) or two["bbox"][0] < one["bbox"][2] or any(l["dir"][0] < 0.99 for l in a + b):
        return False
    size = [l["spans"][k]["size"] for l, k in ((a[-1], -1), (b[0], 0))]
    said, then = _line_text(a[-1]).strip(), _line_text(b[0]).strip()
    return abs(size[0] - size[1]) < 0.3 and len(said) > 12 and said[-1] not in ".!?:;" and then[:1].islower() \
        and not _mark.match(then) and (_ends(a)[-1][2] > one["bbox"][2] - size[0] * 2 or bool(re.search(r"(?:^|\s)(?:[Ii]l|[Ll][aeo]|[Gg]li|[Ii]|[Uu]n[ao]?|di|del|dell[aeo']|e|a|al|in|per|con|che|the|of|and|to)$", said)))


def _put_together(word, k):
    """The paragraph k of the body becomes the end of the one before."""
    here = {q._p: q for q in word.paragraphs}
    p, q = (here.get(e) for e in word.element.body[k - 1:k + 1])
    if p is None or q is None or not p.runs or not q.runs:
        return
    before, between = LK.join(p.runs[-1].text, q.runs[0].text)
    p.runs[-1].text = before + between
    for run in q.runs:
        p._p.append(run._r)
    q._p.getparent().remove(q._p)


def _space(word, gap):
    """An empty paragraph as tall as the space between two things."""
    pf = word.add_paragraph().paragraph_format
    pf.line_spacing = Pt(max(gap.pt, 1))


def _rule(para, width, color, side="bottom", alone=False, dots=False, space=2):
    """A line under a paragraph (or over it). alone: not one with those of the paragraphs beside it."""
    bdr, low = OxmlElement("w:pBdr"), OxmlElement("w:" + side)
    for k, v in (("val", dots if isinstance(dots, str) else "dotted" if dots else "single"), ("sz", str(min(max(round(width * 8), 2), 48))), ("space", str(space)), ("color", _hex(color))):
        low.set(qn("w:" + k), v)
    bdr.append(low)
    over = para._p.getprevious() if not alone else None
    was = over.pPr.find(qn("w:pBdr")) if over is not None and over.tag == qn("w:p") and over.pPr is not None else None
    was_low = was.find(qn("w:" + side)) if was is not None else None
    if was_low is not None and dict(was_low.attrib) == dict(low.attrib):       # (alike paragraphs in a row show one line only: a hair of difference)
        ink = int(low.get(qn("w:color")), 16)
        low.set(qn("w:color"), "%06X" % (ink - 1 if ink & 255 else ink + 1))
    pr = para._p.get_or_add_pPr()
    if pr.find(qn("w:pBdr")) is not None:           # (it has a bar on its left)
        pr.find(qn("w:pBdr")).insert(0 if side in ("top", "left") else len(pr.find(qn("w:pBdr"))), low)
        return
    # its place among the properties is fixed
    after = [e for e in pr if e.tag in {qn("w:" + t) for t in ("shd", "tabs", "spacing", "ind", "contextualSpacing", "jc", "rPr")}]
    if after:
        after[0].addprevious(bdr)
    else:
        pr.append(bdr)


def _on_strip(para, strip, shade, box, left, usable):
    """The colour of a strip behind a paragraph of a line (box: its words), as wide and as high as on the page."""
    pf = para.paragraph_format
    pf.left_indent, pf.right_indent = Pt(max(strip.x0 - left, 0)), Pt(max(left + usable - strip.x1, 0))
    over = para._p.getprevious()
    was = over.pPr.find(qn("w:shd")) if over is not None and over.tag == qn("w:p") and over.pPr is not None else None
    if was is not None and was.get(qn("w:fill")) == _hex(shade):        # (two alike, one under the other, would be one: a hair of difference)
        shade = (*shade[:2], shade[2] + (1 if shade[2] < 0.5 else -1) / 255)
    middle = abs(strip.x0 + strip.x1 - box[0] - box[2]) < 4
    para.alignment = WD_ALIGN_PARAGRAPH.CENTER if middle else None
    pf.first_line_indent = None if middle else Pt(max(box[0] - max(strip.x0, left), 0))
    over, under = max(box[1] - strip.y0, 0), max(strip.y1 - box[3], 0)
    if pf.space_before:
        pf.space_before = Pt(max(pf.space_before.pt - over, 0))
    for side, room in (("bottom", under), ("top", over)):
        if room > 1:
            _rule(para, 0.5, shade, side, True, space=round(min(room - 0.5, 31)))
    pr = para._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    for k, v in (("val", "clear"), ("color", "auto"), ("fill", _hex(shade))):
        shd.set(qn("w:" + k), v)
    after = [e for e in pr if e.tag in {qn("w:" + t) for t in ("tabs", "spacing", "ind", "contextualSpacing", "jc", "rPr")}]
    after[0].addprevious(shd) if after else pr.append(shd)


def _borders(tbl, width, color):
    """The lines of a table, as thick and of the colour they have on the page."""
    bdr = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement("w:" + side)
        for k, v in (("val", "single"), ("sz", str(min(max(round(width * 8), 2), 48))), ("space", "0"), ("color", _hex(color))):
            e.set(qn("w:" + k), v)
        bdr.append(e)
    after = next((e for e in tbl._tbl.tblPr if e.tag in {qn("w:" + t) for t in ("shd", "tblLayout", "tblCellMar", "tblLook")}), None)
    if after is not None:
        after.addprevious(bdr)
    else:
        tbl._tbl.tblPr.append(bdr)


def _sides(tc, sides):
    """The lines of one cell; a side without a line has none in Word too."""
    bdr = OxmlElement("w:tcBorders")
    for side in ("top", "left", "bottom", "right"):
        if side not in sides:
            continue
        e, line = OxmlElement("w:" + side), sides[side]
        for k, v in (("val", line[2] if len(line) > 2 else "single"), ("sz", str(min(max(round(line[0] * 8), 2), 48))), ("space", "0"), ("color", _hex(line[1]))) if line else (("val", "nil"),):
            e.set(qn("w:" + k), v)
        bdr.append(e)
    pr = tc.get_or_add_tcPr()
    after = next((e for e in pr if e.tag in {qn("w:" + t) for t in ("shd", "noWrap", "tcMar", "textDirection", "tcFitText", "vAlign", "hideMark")}), None)
    if after is not None:
        after.addprevious(bdr)
    else:
        pr.append(bdr)


def _page_frame(sec, frame, size, margins, first):
    """The frame around the page of a section. first: only on its first page."""
    r, width, color, double = frame
    far = {"top": r.y0, "left": r.x0, "bottom": size[1] - r.y1, "right": size[0] - r.x1}
    page = max(far.values()) <= 31 or any(not 0 <= room - far[side] <= 31 for side, room in zip(("top", "left", "bottom", "right"), margins))       # (Word counts up to 31 points, from the paper or from the text)
    bdr = OxmlElement("w:pgBorders")
    bdr.set(qn("w:offsetFrom"), "page" if page else "text")
    if first:
        bdr.set(qn("w:display"), "firstPage")
    for side, room in zip(("top", "left", "bottom", "right"), margins):
        e = OxmlElement("w:" + side)
        # (the names go from the top down and from left to right, not from the outside in)
        thin = (double == "thin") == (side in ("top", "left"))
        style = ("thinThickSmallGap" if thin else "thickThinSmallGap") if double in ("thin", "thick") else "double" if double else "single"
        for k, v in (("val", style), ("sz", str(min(max(round(width * 8), 2), 96))),
                     ("space", str(round(min(max(far[side] if page else room - far[side], 0), 31)))), ("color", _hex(color))):
            e.set(qn("w:" + k), v)
        bdr.append(e)
    next(e for e in sec._sectPr if e.tag == qn("w:pgMar")).addnext(bdr)


def _write_table(word, cells, box, left, line=None):
    """A digital table: columns as wide as on the page, merged cells, and in every cell the
    text with its look, its place and the colour behind."""
    known = [c for row in cells for c in row if c]
    n = max(len(r) for r in cells)
    xs = []                                         # where each column starts
    for x in sorted(c["bbox"].x0 for c in known):
        if not xs or x - xs[-1] > 1.5:
            xs.append(x)
    ys = []
    for y in sorted(c["bbox"].y0 for c in known):
        if not ys or y - ys[-1] > 1.5:
            ys.append(y)
    at = lambda v, x: min(range(len(v)), key=lambda k: abs(v[k] - x))
    regular = len(xs) == n and len(ys) == len(cells)
    tbl = word.add_table(rows=len(cells), cols=n)
    lined = {v for c in known for v in c.get("sides", {}).values()}
    each = regular and (None in lined or len(lined) > 1 or any(len(v) > 2 for v in lined))         # some sides have no line, or another one
    if line and not each:                           # (without lines, only colours: no lines in Word too)
        tbl.style = "Table Grid"
        _borders(tbl, *line)
    side_ = _narrow(known)
    if regular:
        tbl.autofit = False
        ends = xs[1:] + [box[2]]
        for k, col in enumerate(tbl.columns):
            col.width = Pt(max(ends[k] - xs[k], 4))
        ind = OxmlElement("w:tblInd")
        # (counted from the text of the cells, but from the side of a table that is in a cell of another)
        ind.set(qn("w:w"), str(round((box[0] - left + (0 if word._parent.__class__.__name__ == "Table" else side_)) * 20)))
        ind.set(qn("w:type"), "dxa")
        tbl._tbl.tblPr.append(ind)
        if side_ != 5.4:
            mar = OxmlElement("w:tblCellMar")
            for side in ("left", "right"):
                e = OxmlElement("w:" + side)
                e.set(qn("w:w"), str(round(side_ * 20)))
                e.set(qn("w:type"), "dxa")
                mar.append(e)
            tbl._tbl.tblPr.append(mar)
    top_of = lambda o: min(ch[1].y0 for l in o["lines"] for ch in l)            # noqa: E731
    foot_of = lambda o: max(ch[1].y1 for l in o["lines"] for ch in l)           # noqa: E731
    for ri, row in enumerate(cells):
        for ci, c in enumerate(row):
            cell = tbl.cell(ri, ci)
            if c is None:
                continue
            q = c["bbox"]
            if regular:
                cell.width = Pt(max(ends[ci] - xs[ci], 4))
                last = max([k for k in range(ci, n) if xs[k] < q.x1 - 1.5] or [ci])
                low = max([k for k in range(ri, len(cells)) if ys[k] < q.y1 - 1.5] or [ri])
                if (last > ci or low > ri) and at(xs, q.x0) == ci:
                    cell = cell.merge(tbl.cell(low, last))
                if each and any(lined):
                    tc, sides = cell._tc, c["sides"]
                    for k in range(ri, low + 1):    # (a cell over some rows is one for each row)
                        _sides(tc, {s: v for s, v in sides.items() if s != "top" and s != "bottom" or s == "top" and k == ri or s == "bottom" and k == low})
                        tc = tc._tc_below if k < low else tc
            shades = {look[2] for l in c["lines"] for _, _, _, look in l}
            if len(shades) == 1 and None not in shades and not c.get("pill") or c.get("fill"):
                fill = c.get("fill") or next(iter(shades))
                _shade(cell._tc.get_or_add_tcPr(), fill)
                c["lines"] = [[(t, r, s, (look[0], look[1], None if look[2] == fill else look[2])) for t, r, s, look in l] for l in c["lines"]]
            if ci == 0 or not any(row[:ci]):
                top = min(d["bbox"].y0 for d in row if d)
                # (where all its cells are higher than it, the next ones begin before their end: the plan of a flat)
                step = min((d["bbox"].y0 - top for o in cells[ri + 1:] for d in o if d and d["bbox"].y0 > top + 3), default=1e9)
                tbl.rows[ri].height = Pt(max(min([step] + [d["bbox"].height for d in row if d]) - 1, 4))      # at least
            para = cell.paragraphs[0]
            seen = sorted(c.get("pictures", []), key=lambda p: (round(p[0].y0 / 8), p[0].x0))
            if seen:                                # its picture: over the words, or before them
                for k, (r, png) in enumerate(seen):
                    if k:
                        para.add_run(" ")
                    _picture(para.add_run(), png, min(r.width, max(q.width - 2 * side_, 6)))
                mid, over = sum(r.x0 + r.x1 for r, _ in seen) / 2 / len(seen), max(r.y1 for r, _ in seen)
                first, last = min(r.x0 for r, _ in seen) - q.x0, q.x1 - max(r.x1 for r, _ in seen)       # (the room on its two sides)
                para.alignment = WD_ALIGN_PARAGRAPH.CENTER if abs(2 * mid - q.x0 - q.x1) < 4 or min(first, last) > 10 and abs(first - last) < 14 else None
                beside = c["lines"] and all(r.x1 < c["lines"][0][0][1].x0 + 2 and abs(r.y0 + r.y1 - c["lines"][0][0][1].y0 - c["lines"][0][0][1].y1) < max(r.height, 12) for r, _ in seen)
                if not c["lines"] or not beside and all(over < l[0][1].y1 for l in c["lines"]):
                    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                    if c["lines"]:
                        para.paragraph_format.space_after = Pt(2)
                        para = cell.add_paragraph()
                else:
                    para.add_run(" ")
            if not c["lines"]:
                if c["text"]:
                    run = para.add_run(c["text"])
                    if c.get("drawn"):              # as large as it is drawn, and in its colour
                        run.font.size, run.font.color.rgb = Pt(min(max(round(c["drawn"][0] * 1.4), 8), 20)), RGBColor(*c["drawn"][1].to_bytes(3, "big"))
                    if c.get("middle"):
                        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                continue

            way = _upwards(c["lines"])
            if way:                                 # (the name of a narrow column, written upwards)
                e = OxmlElement("w:textDirection")
                e.set(qn("w:val"), way)
                pr = cell._tc.get_or_add_tcPr()
                after = next((x for x in pr if x.tag in {qn("w:" + t) for t in ("tcFitText", "vAlign", "hideMark")}), None)
                pr.append(e) if after is None else after.addprevious(e)
                cell.vertical_alignment, para.alignment = WD_ALIGN_VERTICAL.CENTER, WD_ALIGN_PARAGRAPH.CENTER
                for k, l in enumerate(c["lines"]):
                    if k:
                        para.add_run().add_break()
                    _write_runs(para, LK.runs(l))
                continue

            def side(lines, q=q):
                a, z = min(l[0][1].x0 for l in lines) - q.x0, q.x1 - max(l[-1][1].x1 for l in lines)
                return "center" if a > 6 and abs(a - z) < 3 or a > 2.5 and abs(a - z) < 0.8 or a > 40 and abs(a - z) < a * 0.06 else "right" if z <= 12 and a > z + 6 else None
            mode = side(c["lines"])
            # two things on one row, far from each other: the second stays where it is
            wide_ = {li: b[0][1].x0 for li, (a, b) in enumerate(zip(c["lines"], c["lines"][1:]), start=1) if c["joins"][li] == " "
                     and min(a[0][1].y1, b[0][1].y1) - max(a[0][1].y0, b[0][1].y0) > a[0][1].height * 0.5 and b[0][1].x0 - a[-1][1].x1 > a[0][1].height * 2.5}
            alone = [j == "\n" for j in c["joins"][1:]]
            if mode == "center" and len(alone) > 1 and all(alone) and sum(abs(l[0][1].x0 + l[-1][1].x1 - q.x0 - q.x1) > 8 for l in c["lines"]) > 1:
                mode = None                         # (the name on one side and the amount on the other: together as wide as the cell)
            starts, ends_ = [l[0][1].x0 for l in c["lines"]], [l[-1][1].x1 for l in c["lines"]]
            level_ = len(starts) > 1 and max(starts) - min(starts) < 1 and max(ends_) - min(ends_) > 6
            if wide_ or mode == "center" and level_:                   # (they begin together: the longest fills the cell)
                mode = None
            elif mode == "center" and "\n" in c["joins"] and side(c["lines"][:1]) is None and side(c["lines"][-1:]) == "right":
                mode = None
            if mode != "right" and not wide_ and regular and _ends_with(c, [o[ci] for o in cells if len(o) > ci and o[ci] and o[ci]["lines"] and o[ci] is not c]):
                mode = "right"
            if mode == "center":                    # (as long as its column is wide, but the others begin where it does)
                x = min(l[0][1].x0 for l in c["lines"])
                if any(o[ci] and o[ci]["lines"] and o[ci] is not c and abs(min(l[0][1].x0 for l in o[ci]["lines"]) - x) < 1
                       and side(o[ci]["lines"], o[ci]["bbox"]) is None for o in cells if len(o) > ci):
                    mode = None
            para.alignment = ALIGN.get(mode)
            if mode is None and regular:            # one set in under the others of its column
                x = lambda o: min([l[0][1].x0 for l in o["lines"]] + [r.x0 for r, _ in o.get("pictures", [])]) - o["bbox"].x0                       # noqa: E731
                far = x(c) - min((x(o[ci]) for o in cells if len(o) > ci and o[ci] and o[ci]["lines"] and side(o[ci]["lines"], o[ci]["bbox"]) is None), default=x(c))
                if 3 < far < q.width * 0.4 and re.match(r"[^\W\d_]|\d{1,2}[.)]\s*[^\W\d_]{2}", "".join(ch[0] for ch in c["lines"][0]).strip()):
                    para.paragraph_format.left_indent = Pt(far)
            # a small name on the left and its amount on the right, under it: a paragraph each
            apart = mode != "center" and not level_ and "\n" in c["joins"] and " " not in c["joins"] and [side([l]) or ("right" if mode is None and l[-1][1].x1 > q.x1 - 18 and l[0][1].x0 > (q.x0 + q.x1) / 2 else None) for l in c["lines"]]
            if apart and len(set(apart)) > 1:
                para.alignment = ALIGN.get(apart[0])
            else:
                apart = None
            above, below = top_of(c) - q.y0, q.y1 - foot_of(c)
            level = [o for o in row if o and o["lines"] and o is not c and abs(top_of(o) - top_of(c)) < 1 and o["bbox"].y1 - foot_of(o) > above + 4]
            if above > 3 and abs(above - below) < (4 if above < 20 else (above + below) * 0.1) and not level:
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            elif 1.5 < above < 12 and below > above - 1:
                para.paragraph_format.space_before = Pt(above - 1)
            for li, (l, j) in enumerate(zip(c["lines"], c["joins"])):
                pieces = LK.runs(l)
                if j == "\n" and apart:
                    para.paragraph_format.space_after = Pt(0)
                    para = cell.add_paragraph()
                    gap = min(ch[1].y0 for ch in l) - max(ch[1].y1 for ch in c["lines"][li - 1])
                    para.paragraph_format.space_before = Pt(min(gap, 40) if gap > 2 else 0)
                    para.alignment = ALIGN.get(apart[li])
                elif j == "\n":
                    para.add_run().add_break()
                elif li in wide_:
                    end = q.x1 - l[-1][1].x1 < 12
                    para.add_run("\t")
                    para.paragraph_format.tab_stops.add_tab_stop(Pt(q.width - 2 * side_ - 0.5 if end else wide_[li] - q.x0 - side_), WD_TAB_ALIGNMENT.RIGHT if end else WD_TAB_ALIGNMENT.LEFT)
                elif j:
                    _join(para, pieces)
                _write_runs(para, pieces)


def _ends_with(c, others):
    """Does this amount end where those of its column do, that begin each at another place?"""
    ends = lambda o: max(l[-1][1].x1 for l in o["lines"])                       # noqa: E731
    begins = [round(min(l[0][1].x0 for l in o["lines"])) for o in others + [c] if abs(ends(o) - ends(c)) < 0.8]
    text = "".join(ch[0] for l in c["lines"] for ch in l).strip()
    return len(c["lines"]) == 1 and len(begins) > max(2, len(others) * 0.6) and len(set(begins)) > 1 and max(begins) - min(begins) > 2 \
        and re.fullmatch(r"[-–+€$£%.,'\d\s]+", text) is not None


def _upwards(lines):
    """How Word calls the way this text goes, if it is written from the foot to the top or the other way."""
    ways = set()
    for l in lines:
        q = [ch[1] for ch in l if not ch[0].isspace()]
        if len(q) < 3 or max(r.x1 for r in q) - min(r.x0 for r in q) > 1.6 * max(r.width for r in q):
            return None
        steps = [b.y0 - a.y0 for a, b in zip(q, q[1:])]
        ways.add("btLr" if all(s < 0 for s in steps) else "tbRl" if all(s > 0 for s in steps) else None)
    return ways.pop() if len(ways) == 1 else None


def _narrow(cells):
    """The room at the two sides of the text of a table: that of Word (5.4 points), or less where the
    longest text of a column would not fit any more on its line (Word does not bring "P." together)."""
    room = [(c["bbox"].width - max(max(ch[1].x1 for ch in l) - min(ch[1].x0 for ch in l), sum(ch[1].width for ch in l) if not _upwards([l]) else 0) - 1) / 2 for c in cells for l in c["lines"] if l]
    # (one word, an amount: with the font it gets in Word, or it would be cut in two, "350,0" and "0")
    for c in cells:
        for l in c["lines"]:
            said = "".join(ch[0] for ch in l).strip()
            if said and not re.search(r"\s", said) and not _upwards([l]):
                bold, _, _, _ = F.style_from(F.clean_name(l[0][2]["font"]), l[0][2]["flags"])
                font = {"Arial": ("helv", "hebo"), "Times New Roman": ("tiro", "tibo")}.get(F.css_family(l[0][2]["font"], l[0][2]["flags"]))
                if font:
                    room.append((c["bbox"].width - fitz.get_text_length(said, font[bool(bold)], round(l[0][2]["size"] * 2) / 2) - 1) / 2)
    # (labels with a wide margin all round keep it)
    inset = min((min(ch[0][1].x0 - c["bbox"].x0, c["bbox"].x1 - ch[-1][1].x1) for c in cells for ch in c["lines"] if ch), default=0)
    return min(max(min(room, default=5.4), 0.4), 5.4 if inset < 8 else min(inset - 0.6, 16))


def _tallest(part):
    """How tall something can be on the pages of this document (or of the one of this cell), in points."""
    sec = part.part.document.sections[-1]
    return (sec.page_height - sec.top_margin - sec.bottom_margin) / 12700 - 16


def _picture(run, png, width):
    """A picture in the text (python-docx leaves out how far the words stay from it, and LibreOffice sets it aside)."""
    shape = run.add_picture(io.BytesIO(png), width=Pt(width))
    room = _tallest(run) / shape.height.pt
    if room < 1:                                    # (one as tall as the sheet: a little lower, not a page further on)
        shape.height = int(shape.height * room)
        if room < 0.88:
            shape.width = int(shape.width * room)
    for side in "TBLR":
        shape._inline.set("dist" + side, "0")


def _write_zone(word, zone, W, left, usable):
    """The parts of a page that stand side by side, or in a box: a table with a row, without lines
    but those of the boxes. How much lower than on the page it ends is what it gives back."""
    late = 0.0
    x, cols = zone["bbox"][0], []                   # [(width, cell or None for the space between two)]
    cells = list(zone["cells"])
    for k, c in list(enumerate(cells))[1:][-1:]:    # an address against the right side: room for its longest line
        last, q = cells[k - 1], c["bbox"]
        if not (c["fill"] or c["line"]) and any(it["kind"] == "text" for it in c["items"]) and all(it["kind"] == "image" or it["kind"] == "text" and all(l["dir"][0] > 0.99 for l in it["block"]["lines"]) for it in c["items"]):
            rows = [e for it in c["items"] if it["kind"] == "text" for e in _ends(it["block"]["lines"])]
            free = q.x0 - (last["bbox"].x1 if last["fill"] or last["line"] else max(it["bbox"][2] for it in last["items"]))
            if len(rows) > 1 and all(it["kind"] == "text" for it in c["items"]) and (_set(rows) == "right" or min(e[2] for e in rows) > left + usable - 2) and free > 30:
                cells[k] = dict(c, bbox=q + (-min(free * 0.4, 40), 0, 0, 0), right=True)
            elif free > 30 and q.x1 > left + usable - 3 and not any(it["kind"] == "text" and (_stretched(it["block"]["lines"]) or _set(_ends(it["block"]["lines"])) == "justify") for it in c["items"]) and any(q.width - (e[2] - e[0]) < 3 for e in rows):       # (who signs, in the middle: as wide as the cell)
                cells[k] = dict(c, bbox=q + (-6, 0, 6, 0))
    for c, then in zip(cells, cells[1:] + [None]):
        a, b = c["bbox"].x0, c["bbox"].x1
        boxed = [bool(q and (q["fill"] or q["line"])) for q in (c, then)]
        ends = [l["bbox"] for it in c["items"] if it["kind"] == "text" for l in it["block"]["lines"]]
        if a - x > 3 and not boxed[0] and len(ends) > 1 and _set(ends) == "right" and min(e[0] for e in ends) < a + 2:
            a -= min(a - x - 1, 4)                  # (against the right side: Word may want a hair more for the longest)
            c = dict(c, bbox=fitz.Rect(a, c["bbox"].y0, b, c["bbox"].y1))
        if a - x > 1:
            cols.append((a - x, None))
        end = b if boxed[0] else max(b, left + usable) if not then else c["after"][0] if c.get("after") else then["bbox"].x0 - (0 if boxed[1] else 4)
        if then is None and len(cells) > 1 and not boxed[0]:
            starts = [round(it["bbox"][0]) for it in c["items"] if it["kind"] == "text"]
            widest = max((it["bbox"] for it in c["items"]), key=lambda q: q[2])
            if starts.count(round(widest[0])) > 1 and widest[0] > a + 6:        # (beside their numbers: as wide as the longest)
                end += 4
        cols.append((end - a, c))
        x = end
    tbl = word.add_table(1, len(cols))
    tbl.autofit = False
    pr = tbl._tbl.tblPr
    ind, mar = OxmlElement("w:tblInd"), OxmlElement("w:tblCellMar")
    bar = zone["cells"][0].get("bar")               # (a side is drawn half out of the cell)
    for e, v in ((ind, zone["bbox"][0] - left + (bar[0] / 2 if bar else 0)),):
        e.set(qn("w:w"), str(round(v * 20)))
        e.set(qn("w:type"), "dxa")
    for side in ("left", "right"):
        e = OxmlElement("w:" + side)
        e.set(qn("w:w"), "0")
        e.set(qn("w:type"), "dxa")
        mar.append(e)
    look = pr.find(qn("w:tblLook"))
    for e in (ind, pr.find(qn("w:tblLayout")), mar):                 # (their order is fixed)
        if e is not None:
            pr.append(e) if look is None else look.addprevious(e)
    for k, (wide, c) in enumerate(cols):
        tbl.columns[k].width = tbl.cell(0, k).width = Pt(max(wide, 1))
        cell = tbl.cell(0, k)
        first = cell.paragraphs[0]
        if c is None:
            first.paragraph_format.line_spacing = Pt(1)
            continue
        box = c["bbox"]
        # a line along the upper or lower side of a coloured strip (a row of a table) is its border
        sides = {} if not c["fill"] or c["line"] or c.get("bar") else {
            side: it for side, y in (("top", box.y0), ("bottom", box.y1)) for it in c["items"]
            if it["kind"] == "rule" and not it.get("dots") and abs((it["bbox"][1] + it["bbox"][3]) / 2 - y) < 1.5 and it["bbox"][2] - it["bbox"][0] > box.width * 0.95}
        if sides and any(it["kind"] == "text" for it in c["items"]):
            c = dict(c, items=[it for it in c["items"] if not any(it is o for o in sides.values())])
        else:
            sides = {}
        strips = [l["strip"] if l.get("strip") and len(it["block"]["lines"]) == 1 else l["bbox"] for it in c["items"] if it["kind"] == "text" for l in it["block"]["lines"]]
        said = [it["bbox"] for it in c["items"] if it["kind"] != "text"] + [(max(q[0], box.x0), q[1], min(q[2], box.x1) if q[2] < box.x1 + 3 else q[2], q[3]) for q in strips]
        bars = [it["block"]["bar"] for it in c["items"] if it["kind"] == "text" and it["block"].get("bar")]
        x0, x1 = min(q[0] for q in said) - max((b[0] + b[2] for b in bars), default=0), max(q[2] for q in said)        # (what is in the margin of a cell is not seen)
        inner = 0 if c.get("right") else max(min(x0 - box.x0, 60), 0)
        part = cell._tc.get_or_add_tcPr()
        if c["line"]:
            bdr = OxmlElement("w:tcBorders")
            for side in ("top", "bottom") if c.get("open") else ("top", "left", "bottom", "right"):
                e, (thick, color) = OxmlElement("w:" + side), c["cap"] if side == "top" and c.get("cap") else c["bar"] if side == "left" and c.get("bar") else c["line"]
                for n, v in (("val", "dashed" if c.get("dash") else "single"), ("sz", str(min(max(round(thick * 8), 2), 48))), ("space", "0"), ("color", _hex(color))):
                    e.set(qn("w:" + n), v)
                bdr.append(e)
            part.append(bdr)
        elif sides:
            bdr = OxmlElement("w:tcBorders")
            for side, it in sides.items():
                e = OxmlElement("w:" + side)
                for n, v in (("val", "single"), ("sz", str(min(max(round(it["width"] * 8), 2), 48))), ("space", "0"), ("color", _hex(it["color"]))):
                    e.set(qn("w:" + n), v)
                bdr.append(e)
            part.append(bdr)
        elif c.get("cap") or c.get("bar") or c.get("after"):        # (its bar, at the top or down its side, or the line between it and the next)
            bdr = OxmlElement("w:tcBorders")
            for side, look in (("top", c.get("cap")), ("left", c.get("bar")), ("right", c["after"][1:] if c.get("after") else None)):
                if look:
                    e = OxmlElement("w:" + side)
                    for n, v in (("val", "single"), ("sz", str(min(max(round(look[0] * 8), 2), 72))), ("space", "0"), ("color", _hex(look[1]))):
                        e.set(qn("w:" + n), v)
                    bdr.append(e)
            part.append(bdr)
        if c["fill"]:
            _shade(part, c["fill"])
        after = max(min(box.x1 - x1, inner) - 2, 0) if c["fill"] or c["line"] else 0
        if not after and x1 - x0 > 100 and any(it["kind"] == "text" and LK.tall(LK.said(it["block"]["lines"])) for it in c["items"]):
            full = any(it["kind"] == "text" and _set(_ends(it["block"]["lines"])) == "justify" for it in c["items"])
            after = max(box.x0 + wide - x1 - (1 if full else max((x1 - x0) * 0.04, 6)), 0)               # its lines end where they do on the page
        # (a line under a title, or a table, goes from side to side)
        if not (c["fill"] or c["line"]) and x1 - x0 > 150 and box.x0 + wide - x1 < (x1 - x0) * 0.2 and any(it["kind"] in ("rule", "table") and it["bbox"][2] > x1 - 0.6 and it["bbox"][0] < x0 + 0.6 for it in c["items"]):
            after = max(box.x0 + wide - x1, 0)
        if inner > 0.5 or after > 0.5:
            mar = OxmlElement("w:tcMar")
            for side, v in (("left", inner), ("right", after)):
                e = OxmlElement("w:" + side)
                e.set(qn("w:w"), str(round(v * 20)))
                e.set(qn("w:type"), "dxa")
                mar.append(e)
            part.append(mar)
        if c.get("after"):
            tbl.rows[0].height = Pt(min(zone["bbox"][3] - zone["bbox"][1], _tallest(word)))
        if c["fill"] or c["line"]:
            tbl.rows[0].height = Pt(max(min(box.height, W * 1.2 if word.part.document.sections[-1].top_margin else box.height, _tallest(word)), tbl.rows[0].height.pt if tbl.rows[0].height else 0))        # at least
        first._p.getparent().remove(first._p)
        texts = [it for it in c["items"] if it["kind"] == "text" and all(l["dir"][0] > 0.99 for l in it["block"]["lines"])]
        for it in texts:                            # an address in a box: it had room for longer lines
            if (c["line"] or c["fill"]) and 1 < len(it["block"]["lines"]) < 7 and it["bbox"][2] - it["bbox"][0] < (box.width - 2 * inner) * 0.75:
                it["block"] = dict(it["block"], loose=True)
        ends = [_ends(it["block"]["lines"]) for it in texts]
        if len(texts) > 1 and len(texts) == len(c["items"]) and _set([(min(q[0] for q in e), e[0][1], max(q[2] for q in e), e[0][3]) for e in ends]) == "right":
            for it in texts:                        # some lines against the right side, the longest too
                it["block"] = dict(it["block"], side="right")
        room = max(wide - inner - after, 10)
        top = zone["bbox"][1]
        if len(cols) > 1 and not (c["fill"] or c["line"]) and box.y0 - top > 2 and abs(box.y0 + box.y1 - top - zone["bbox"][3]) < 3:
            cell.vertical_alignment, top = WD_ALIGN_VERTICAL.CENTER, box.y0          # in the middle of the row
        ends_at = _write_items(cell, c["items"], 2 * (box.x0 + inner) + room, box.x0 + inner, room, top, inside=True)
        if top == zone["bbox"][1]:
            late = max(late, ends_at - zone["bbox"][3])
        for p in cell._tc.iterchildren(qn("w:p")):  # (what python-docx puts after a table in a cell)
            if p.getprevious() is not None and p.getprevious().tag == qn("w:tbl") and not p.findall(qn("w:r")):
                next(q for q in cell.paragraphs if q._p is p).paragraph_format.line_spacing = Pt(1)
        if not len(cell._tc) or cell._tc[-1].tag != qn("w:p"):
            cell.add_paragraph().paragraph_format.line_spacing = Pt(1)
    return late


def _side_by_side(items):
    """The short texts one beside the other at the top of a letter or an invoice (who writes, to
    whom, the number and the date), line by line, so that each row of the page stays a row."""
    def loose(it):
        """Is every line of this text a line of its own (an address), or are they all on one row (some amounts)?"""
        lines = it["block"]["lines"] if it["kind"] == "text" else ()
        if not 0 < len(lines) < 7 or any(l["dir"][0] < 0.99 for l in lines):
            return False
        return len(_paragraphs(it["block"], True)) == len(lines) or level(lines)

    def level(lines):
        return min(l["bbox"][3] for l in lines) - max(l["bbox"][1] for l in lines) > 0.6 * min(l["bbox"][3] - l["bbox"][1] for l in lines)

    def rows(it):
        return [it["block"]["lines"]] if level(it["block"]["lines"]) else [[l] for l in it["block"]["lines"]]
    out, run = [], []

    def close():
        beside = [any(o is not it and min(o["bbox"][3], it["bbox"][3]) - max(o["bbox"][1], it["bbox"][1]) > 2 for o in run) for it in run]
        cut = [dict(it, bbox=[f(l["bbox"][k] for l in ls) for k, f in enumerate((min, min, max, max))], block=dict(it["block"], lines=ls))
               for it, b in zip(run, beside) if b for ls in rows(it)]
        whole = [it for it, b in zip(run, beside) if not b]
        out.extend(PG.by_rows(cut + whole, lambda it: it["bbox"]) if cut else run)
        run.clear()
    for it in items:
        if loose(it):
            run.append(it)
        else:
            close()
            out.append(it)
    close()
    return out


def _one_row(items):
    """A label and its value, written as two things on the same row, become one line of text (with
    a tab between): in Word they would end one under the other."""
    def row(it):
        """(top, bottom) if it is digital text all on one row."""
        if it["kind"] != "text" or any(l["dir"][0] < 0.99 for l in it["block"]["lines"]):
            return None
        q = [l["bbox"] for l in it["block"]["lines"]]
        a, b = max(r[1] for r in q), min(r[3] for r in q)
        return (min(r[1] for r in q), max(r[3] for r in q)) if b - a > min(r[3] - r[1] for r in q) * 0.5 else None
    out = []
    for it in items:
        a, b = row(out[-1]) if out else None, row(it)
        if a and b and it["bbox"][0] >= out[-1]["bbox"][2] - 1 and min(a[1], b[1]) - max(a[0], b[0]) > min(a[1] - a[0], b[1] - b[0]) * 0.6:
            p, q = out[-1]["bbox"], it["bbox"]
            out[-1] = dict(out[-1], bbox=[p[0], min(p[1], q[1]), q[2], max(p[3], q[3])],
                           block=dict(out[-1]["block"], lines=out[-1]["block"]["lines"] + it["block"]["lines"]))
        else:
            out.append(it)
    return out


def _printed(items):
    """The printed lines read on a scan as blocks of text, like those of a digital page: lines one
    under the other, of the same size, are a paragraph. Their size is the one that makes them as
    wide as they are on the page (the height of a box the OCR drew changes from line to line)."""
    items, before = [], items
    for it in before:                               # the pieces of a justified row
        last = items[-1] if items else None
        if it["kind"] == "ink" and it["line"].get("kind") == "print" and last and last.get("row") == it["row"]:
            p, q = last["bbox"], it["bbox"]
            items[-1] = dict(last, bbox=[p[0], min(p[1], q[1]), q[2], max(p[3], q[3])], wide=True,
                             line=dict(last["line"], text=last["line"]["text"].strip() + " " + it["line"]["text"].strip()))
        else:
            items.append(it)
    ink = [it for it in items if it["kind"] == "ink" and it["line"].get("kind") == "print"]
    if not ink:
        return items
    font = fitz.Font("helv")
    size = {}
    for it in ink:
        text, (x0, y0, x1, y1) = it["line"]["text"].strip(), it["bbox"]
        size[id(it)] = min(max((x1 - x0) / max(font.text_length(text, 1) * 0.93, 0.1), (y1 - y0) * 0.6), (y1 - y0) * 1.15)
    for part in {it["row"][0]: 0 for it in ink}:   # one paragraph, one size
        own = [it for it in ink if it["row"][0] == part]
        tell = [it for it in own if len(it["line"]["text"]) > 12 and not it.get("wide")]
        if tell:
            k = sorted(size[id(it)] for it in tell)[len(tell) // 2]
            size.update({id(it): k for it in own})
    order = sorted(ink, key=lambda it: size[id(it)])
    groups = [[order[0]]] if order else []
    for it in order[1:]:                            # sizes nearly the same are the same
        if size[id(it)] < size[id(groups[-1][0])] * 1.18:
            groups[-1].append(it)
        else:
            groups.append([it])
    for group in groups:
        long = [it for it in group if len(it["line"]["text"]) > 12] or group
        own = sorted(size[id(it)] for it in long)[len(long) // 2]
        for it in group:
            size[id(it)] = round(min(max(own, 6), 40) * 2) / 2
    same = lambda a, b: min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1])         # noqa: E731
    for it in ink:                                  # a sign or two say little: as what follows on their row
        if len(it["line"]["text"].strip()) < 4:
            after = [o for o in ink if o["bbox"][0] >= it["bbox"][2] - 2 and len(o["line"]["text"]) > 3 and same(o["bbox"], it["bbox"])]
            if after:
                size[id(it)] = size[id(min(after, key=lambda o: o["bbox"][0]))]
    out = []
    for it in items:
        if id(it) not in size:
            out.append(it)
            continue
        q, k = [float(v) for v in it["bbox"]], size[id(it)]
        mid = (q[1] + q[3]) / 2                     # as tall as a line of this size, not as its letters
        q[1], q[3] = mid - k * 0.6, mid + k * 0.6
        color = it["line"].get("feat", {}).get("ink")
        color = (0, 0, 0) if color is None else [float(c) for c in color]
        color = sum(int(min(max(c * 0.8, 0), 255)) << s for c, s in zip(color, (16, 8, 0))) if max(color) - min(color) > 22 else 0x1A1B20
        span = {"text": it["line"]["text"].strip(), "font": "Calibri", "flags": 0, "size": k, "color": color, "origin": (q[0], q[3] - k * 0.2)}
        line = {"bbox": tuple(q), "dir": (1.0, 0.0), "spans": [span], "chars": None, "sign": bool(re.fullmatch(r"\d{1,2}|[a-z]", span["text"]))}
        last = out[-1] if out and out[-1].get("read") else None
        if last:
            above = last["block"]["lines"][-1]
            p, step = above["bbox"], q[3] - above["bbox"][3]
            before = last.get("step")
            row = min(p[3], q[3]) - max(p[1], q[1]) > 0.5 * min(p[3] - p[1], q[3] - q[1]) and q[0] >= p[2] - 2
            if row or above["spans"][0]["size"] == k and above["spans"][0]["color"] == color and 0.6 * k < step < 1.75 * k and (
                    not before or abs(step - before) < k * 0.35) and it["row"][0] == last["part"] and min(p[2], q[2]) - max(p[0], q[0]) > 0:
                last["block"]["lines"].append(line)
                last["bbox"] = [min(last["bbox"][0], q[0]), min(last["bbox"][1], q[1]), max(last["bbox"][2], q[2]), max(last["bbox"][3], q[3])]
                if not row:
                    last["step"] = step
                continue
        out.append({"kind": "text", "bbox": q, "read": True, "part": it["row"][0], "block": {"type": 0, "lines": [line]}})
    return out


def _margins(session, first, run=None):
    """(left, top, right, bottom): the least room around what is written on the pages of a section,
    from this one to the last of the same size. (A cover does not decide for the pages after it.)"""
    doc, out = session.doc, None
    size = doc[first].rect
    for pi in range(first, len(doc)):
        page = doc[pi]
        W, H = page.rect.width, page.rect.height
        if abs(W - size.width) > 1 or abs(H - size.height) > 1:
            break
        last = pi + 1
        turn = fitz.Matrix(page.rotation)           # (what is written upwards or across the page has its own place)
        boxes = [_on_page(page, b["bbox"]) for b in page.get_text("dict", flags=LK.FLAGS)["blocks"] if b.get("type") == 0
                 and any(s["text"].strip() for l in b["lines"] for s in l["spans"]) and any((fitz.Point(l["dir"]) * turn).x > 0.99 for l in b["lines"])]
        for side, v in (run or {}).items():         # (what is in the head and in the foot of the page has its own place)
            if v["all"] or pi != first:
                boxes = [q for q in boxes if (q[3] > v["high"] + 1 if side == "top" else q[1] < v["high"] - 1)]
        boxes += [l["bbox"] for l in session.ink.get(pi, []) if (l.get("text") or "").strip()]
        boxes += [q for q in (_on_page(page, im["bbox"]) for im in PG.pictures(page)) if 0 < abs(q) < W * H * 0.5]
        if boxes:
            room = (min(q[0] for q in boxes), min(q[1] for q in boxes), W - max(q[2] for q in boxes), H - max(q[3] for q in boxes))
            begin, many = Counter(round(q[0]) for q in boxes if q[0] < room[0] + 9).most_common(1)[0]        # (a small head that begins a little before the text)
            if 3 < begin - room[0] < 9 and many > 3 and all(q[3] < H * 0.08 or q[1] > H * 0.92 for q in boxes if q[0] < begin - 2):
                room = (min(q[0] for q in boxes if q[0] > begin - 2), *room[1:])
            # (the coloured strip that the first words are on)
            over = [r[1] for r in (_on_page(page, d["rect"]) for d in PG.seen(page) if d.get("fill") and min(d["fill"]) < 0.985 and LK._solid(d))
                    if 1.5 < r[1] < room[1] < r[3] and r.height < H * 0.4 and r.width > W * 0.4 and room[1] - r[1] < 60]
            if over and (pi != first or "top" not in (run or {})):
                room = (room[0], min(over), *room[2:])
            out_of = [q for q in boxes if q[3] < H * 0.08 or q[1] > H * 0.92]
            inner = max((q[2] for q in boxes if q not in out_of), default=0)
            if out_of and 3 < W - room[2] - inner < 9 and sum(abs(q[2] - inner) < 1 for q in boxes) + sum(
                    abs(_on_page(page, d["rect"])[2] - inner) < 1 for d in PG.seen(page)) > 3:
                room = (*room[:2], W - inner, room[3])
            # a form with little text at the right: its boxes and lines say where the margin is
            sides = [q[2] for q in (_on_page(page, d["rect"]) for d in PG.seen(page)) if q.width > 40 and q[0] > room[0] - 3 and abs(W - q[2] - room[0]) < 3]
            if room[2] > room[0] + 30 and len(sides) > 2:
                room = (*room[:2], W - max(sides), room[3])
            # (a fading picture that goes further to the right than the words)
            wide = [q[2] for q in PG.shades(page) if q.height > 40 and q.width < W * 0.6 and q[0] > room[0] - 3 and room[0] - 3 < W - q[2] < room[2]]
            if wide:
                room = (*room[:2], W - max(wide), room[3])
            # (or to the left, as a line does over a short foot in the middle of the page)
            wide = [q[0] for q in PG.shades(page) if q.height > 40 and q.width < W * 0.6] + [
                q[0] for q in (_on_page(page, d["rect"]) for d in PG.seen(page)) if q.height < 3 and q.width > W * 0.6 and abs(q[0] + q[2] - W) < 6]
            wide = [x for x in wide if 18 < x < room[0] - 20]
            if wide:
                room = (min(wide), *room[1:])
            if room[2] > room[0] + 4 and any(abs((q[0] + q[2]) / 2 - W / 2) < 1.5 and q[0] > room[0] + 4 for q in boxes):
                room = (room[0], room[1], room[0], room[3])        # a title in the middle of the page: as much room on both sides
            out = [min(a, b) for a, b in zip(out, room)] if out else room
    out = out or (40, 40, 40, 40)
    least = 18 if size.width > 300 else 8           # (a receipt is written up to its sides)
    out = tuple(min(max(v, least), k * 0.3) for v, k in zip(out[:3], (size.width, size.height, size.width))) + (out[3],)
    # a band of colour from the very top of every page (a slide, a curriculum) begins there in Word too
    if "top" not in (run or {}):
        for pi in range(first, last):
            page = doc[pi]
            painted = [_on_page(page, d["rect"]) for d in PG.seen(page) if d.get("fill") and min(d["fill"]) < 0.985 and LK._solid(d)] + PG.shades(page) \
                + [_on_page(page, im["bbox"]) for im in PG.pictures(page)]
            painted = [r for r in painted if r.y0 < 1.5 and r.height > 20 and r.width > page.rect.width * 0.15]
            if not painted:
                break
        else:
            out = (out[0], 0, out[2], -1 if last == first + 1 and "foot" not in (run or {}) and any(r.y1 > size.height - 6 for r in painted) else out[3])
    return out


PAGE = "\ue0f1"                                     # stands for the number of the page


def _running(session, first):
    """What is written again at the top and at the foot of every page of a section, as the name of a
    document and the number of the page: {"top": …, "foot": …}, each None or {"high": its last (first)
    point, "all": on the first page of the section too, "number": the number that page has, "at": {page: the box of the number}}."""
    doc = session.doc
    size, pages = doc[first].rect, []
    for pi in range(first, len(doc)):
        page = doc[pi]
        if abs(page.rect.width - size.width) > 1 or abs(page.rect.height - size.height) > 1:
            break
        ink, rows = session.ink.get(pi), []
        if ink:                                     # the lines read on a scan, a word after the other
            words = []
            for l in ink:
                x0, y0, x1, y1 = (float(v) for v in l["bbox"])
                text, far = l["text"].strip(), 0
                for w in text.split():
                    words.append((x0 + (x1 - x0) * far / len(text), y0, x0 + (x1 - x0) * (far + len(w)) / len(text), y1, w))
                    far += len(w) + 1
        elif session._is_scan(page):
            return {}
        else:
            words = [(*_on_page(page, w[:4]), w[4]) for w in page.get_text("words", flags=LK.FLAGS)]
        for w in PG.by_rows(words, lambda w: w):
            if rows and min(rows[-1][0][3], w[3]) - max(rows[-1][0][1], w[1]) > 0.5 * min(rows[-1][0][3] - rows[-1][0][1], w[3] - w[1]):
                rows[-1].append(w)
            else:
                rows.append([w])
        pages.append((pi, rows))
    if len(pages) < 2:
        return {}

    def alike(some, k):
        """Is the row k (from the top; negative, from the foot) the same in these pages? None, or what they say."""
        rows = [(pi, r[k]) for pi, r in some if len(r) >= (k + 1 if k >= 0 else -k)]
        if session.ink and len(rows) == len(some):  # read on a scan: a dash or a number may be missing here and there
            bare = {re.sub(r"[^a-zà-ÿ]", "", "".join(w[4] for w in r).lower()) for _, r in rows}
            if len({tuple(w[4] for w in r) for _, r in rows}) > 1 and len(bare) == 1 and len(bare.pop()) > 8 and len({len(r) for _, r in rows}) > 1:
                box = (min(w[1] for _, r in rows for w in r), max(w[3] for _, r in rows for w in r))
                return {"number": None, "at": {}, "box": box} if (box[1] < size.height * 0.14 if k >= 0 else box[0] > size.height * 0.84) else None
        if len(rows) < len(some) or len({len(r) for _, r in rows}) != 1:
            return None
        edge = [min(w[1] for w in r) for _, r in rows]
        if max(edge) - min(edge) > (6 if session.ink else 2) or not (edge[0] < size.height * 0.14 if k >= 0 else edge[0] > size.height * 0.84):
            return None
        number, at = None, {}
        for j, w in enumerate(rows[0][1]):
            said = [(pi, r[j]) for pi, r in rows]
            if len({q[4] for _, q in said}) == 1 and abs(said[0][1][0] - said[-1][1][0]) < 30:
                continue
            shape = {re.sub(r"\d+", "#", q[4], count=1) for _, q in said}
            nums = [re.search(r"\d+", q[4]) for _, q in said]
            if number is not None or len(shape) != 1 or not all(nums) or len({int(m.group()) - pi for m, (pi, _) in zip(nums, said)}) != 1:
                return None
            number = int(nums[0].group()) - said[0][0]
            at = {pi: q[:4] for pi, q in said}
        return {"number": number, "at": at, "box": (min(edge), max(w[3] for _, r in rows for w in r))}
    from .zones import panels
    # a row on a strip of colour, the names of the columns of a long table, stays with the strip in the page
    bands = [b["bbox"] for b in panels(doc[first], []) if b["fill"] and b["bbox"].width > size.width * 0.5 and b["bbox"].height < 40 and b["bbox"].y0 > 5] if not session._is_scan(doc[first]) else []
    out = {}
    for side, step in (("top", 1), ("foot", -1)):
        for some, whole in ((pages, True), (pages[1:], False)):
            if len(some) < 2:
                break
            k, got = 0 if step > 0 else -1, []
            while len(got) < 4 and (row := alike(some, k)) and (not got or abs(row["box"][0] - got[-1]["box"][0]) < 40):
                if any(b.y0 < sum(row["box"]) / 2 < b.y1 for b in bands):
                    break
                got.append(row)
                k += step
            if got and sum(g["number"] is not None for g in got) < 2 and all(len(r) > len(got) for _, r in some):
                num = next((g for g in got if g["number"] is not None), {"number": None, "at": {}})
                out[side] = {"high": max(g["box"][1] for g in got) if step > 0 else min(g["box"][0] for g in got),
                             "far": min(g["box"][0] for g in got) if step > 0 else max(g["box"][1] for g in got),
                             "all": whole, "number": num["number"], "at": num["at"]}
                break
    # pictures there (a logo) stay with their text, in the page
    for pi, _ in pages:
        for im in PG.pictures(doc[pi]):
            q = _on_page(doc[pi], im["bbox"])
            if abs(q) < size.width * size.height * 0.5:
                if "top" in out and q.y0 < out["top"]["high"]:
                    del out["top"]
                if "foot" in out and q.y1 > out["foot"]["high"]:
                    del out["foot"]
    if len({v["number"] for v in out.values() if v["number"] is not None}) > 1:
        out.pop("top")
    return out


def _take_out(items, pi, run, first):
    """The items of a page without what runs on every page: (the rest, {"top": items, "foot": items})."""
    rest, away = [], {}
    for it in items:
        side = next((s for s, v in run.items() if (v["all"] or pi != first) and (
            it["bbox"][1] < v["high"] - 1 if s == "top" else it["bbox"][3] > v["high"] + 1)), None)
        q = it["bbox"]
        if it["kind"] == "rule" and side is None:
            side = next((s for s, v in run.items() if (v["all"] or pi != first) and (0 <= q[1] - v["high"] < 14 if s == "top" else 0 <= v["high"] - q[3] < 14)), None)
        if side is None or it["kind"] not in ("text", "rule"):
            rest.append(it)
            continue
        if it["kind"] == "rule":
            away.setdefault(side, []).append(it)
            continue
        v, lines = run[side], it["block"]["lines"]
        own = [l for l in lines if (l["bbox"][1] + l["bbox"][3] < v["high"] * 2 if side == "top" else l["bbox"][1] + l["bbox"][3] > v["high"] * 2)]
        others = [l for l in lines if l not in own]
        for some, to in ((own, away.setdefault(side, [])), (others, rest)):
            if some:
                r = fitz.Rect(some[0]["bbox"])
                for l in some:
                    r |= l["bbox"]
                to.append(dict(it, bbox=list(r), block=dict(it["block"], lines=some)))
    return rest, away


def _numbered(items, box):
    """The number of the page (its box) in these items as a sign that stands for it."""
    if not box:
        return
    for it in items:
        for l in it["block"]["lines"] if it["kind"] == "text" else ():
            done = False
            for k, c in enumerate(l.get("chars") or ()):
                q = c[1]
                if box[0] - 1 <= (q.x0 + q.x1) / 2 <= box[2] + 1 and box[1] - 1 <= (q.y0 + q.y1) / 2 <= box[3] + 1 and c[0].isdigit():
                    if done and not (l["chars"][k - 1][0] in ("", PAGE)):
                        break
                    l["chars"][k] = ("" if done else PAGE, *c[1:])
                    done = True


def _write_running(part, items, v, pi, W, left, usable, first=0.0):
    """The head or the foot of the pages of a section, with the number of the page as Word keeps it."""
    part.is_linked_to_previous = False
    empty = part.paragraphs[0] if part.paragraphs else None
    _numbered(items, v["at"].get(pi) if v else None)
    last = None
    for it in items:
        if it["kind"] == "text":
            if v and v["number"] is not None:
                for l in it["block"]["lines"]:
                    if not l.get("chars") and l["bbox"][1] < v["at"][pi][3] and l["bbox"][3] > v["at"][pi][1]:
                        l["spans"][0]["text"] = re.sub(rf"(?<!\d){pi + v['number']}(?!\d)", PAGE, l["spans"][0]["text"], count=1)
            _write_text(part, it["block"], it["bbox"], Pt(max(it["bbox"][1] - last, 0) if last else first), W, left, usable)
        else:
            para = part.paragraphs[-1] if last else part.add_paragraph()
            _rule(para, it["width"], it["color"], "bottom" if last else "top")
        last = it["bbox"][3]
    if items and empty is not None:
        empty._p.getparent().remove(empty._p)
    for para in part.paragraphs:
        for run in para.runs:
            if PAGE in run.text:
                before, after = run.text.split(PAGE, 1)
                run.text = before
                here = run._r
                for kind, text in (("begin", None), (None, " PAGE "), ("separate", None), ("text", str(pi + v["number"])), ("end", None), ("text", after)):
                    r = OxmlElement("w:r")
                    if run._r.rPr is not None:
                        r.append(copy.deepcopy(run._r.rPr))
                    e = OxmlElement("w:t" if kind == "text" else "w:fldChar" if kind else "w:instrText")
                    if kind and kind != "text":
                        e.set(qn("w:fldCharType"), kind)
                    else:
                        e.text = text
                        e.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    r.append(e)
                    here.addnext(r)
                    here = r


def _on_page(page, box):
    return MK._shown(page, fitz.Rect(box)) & page.rect


def _number_from(sec, start, pi):
    """The number of the first page of a section, if it is not the one it has by its place."""
    for old in sec._sectPr.findall(qn("w:pgNumType")):          # (a new section is born like the one before)
        sec._sectPr.remove(old)
    if start != pi + 1:
        num = OxmlElement("w:pgNumType")
        num.set(qn("w:start"), str(max(start, 0)))
        next(e for e in sec._sectPr if e.tag == qn("w:pgMar")).addnext(num)


def _abreast(items):
    """Pictures one beside the other, each a little higher or lower: from the left."""
    items, k = list(items), 1
    while k < len(items):
        a, b = items[k - 1], items[k]
        p, q = a["bbox"], b["bbox"]
        if a["kind"] == b["kind"] == "image" and q[2] <= p[0] + 1 and min(p[3], q[3]) - max(p[1], q[1]) > min(p[3] - p[1], q[3] - q[1]) * 0.7:
            items[k - 1], items[k] = b, a
            k = max(k - 2, 0)
        k += 1
    return items


def _write_items(word, items, W, left, usable, top, inside=False, placed=None, roomy=False):
    """The things of a page one after the other, in a document or in a cell (inside) of a table:
    left and usable are the side and the width of the text, top is where it begins. Where on the
    page the last one ends is what it gives back. placed: gets the paragraph and the box of each text.
    roomy: the page is not full, and the spaces can be as large as they are."""
    from .zones import _rows
    margins = [min(l["bbox"][0] for l in it["block"]["lines"]) for it in items if it["kind"] == "text" and len(it["block"]["lines"]) > 2]
    for it in items:                            # two lines of a narrow column, the first one set in: a paragraph, not against the right
        q = _ends(it["block"]["lines"]) if it["kind"] == "text" else ()
        if len(q) == 2 and 4 < q[0][0] - q[1][0] < 30 and abs(q[0][2] - q[1][2]) < 1.6 and any(abs(q[1][0] - m) < 0.8 for m in margins) and q[1][1] > q[0][3] - 3:
            it["block"] = dict(it["block"], set_in=True)
    if W:                                       # (W: twice the middle) the longest line of a page where every other one is in the middle too
        alone = [it for it in items if it["kind"] == "text" and all(l["dir"][0] > 0.99 for l in it["block"]["lines"])]
        middle = [it for it in alone if abs(it["bbox"][0] + it["bbox"][2] - W) < 4]
        if len(alone) > 3 and len(middle) == len(alone) and sum(it["bbox"][0] - left > 20 for it in alone) >= len(alone) - 1:
            for it in alone:
                if len(it["block"]["lines"]) == 1 and it["bbox"][0] - left <= 20:
                    it["block"] = dict(it["block"], side="center")
    items = _one_row(_side_by_side(items))
    tall = [it["bbox"] for it in items if it["kind"] == "text" and LK.tall(LK.said(it["block"]["lines"]))]
    columns = [(q[0], q[2]) for q in tall if q[0] - left > 20 and q[2] - q[0] < usable * 0.6
               and any(p[2] < q[0] + 3 and p[2] - p[0] > (q[2] - q[0]) * 0.6 and p[3] > q[1] for p in tall)]        # (else who a letter is for, lower than who sends it, or who signs it)
    if not columns and not inside:                  # (or two paragraphs of three lines, or more, one under the other, and one beside them on the left)
        some = [it["bbox"] for it in items if it["kind"] == "text" and len(it["block"]["lines"]) > 2 and usable * 0.4 < it["bbox"][2] - it["bbox"][0] < usable * 0.55]
        columns = [(q[0], q[2]) for q in some if q[0] - left > usable * 0.45 and sum(abs(p[0] - q[0]) < 1 and abs(p[2] - q[2]) < 3 for p in some) > 1
                   and any(p[2] < q[0] - 3 and abs(p[0] - left) < 6 for p in some)][:1]
    edges = [q[0][2] for q in (_ends(it["block"]["lines"]) for it in items if it["kind"] == "text") if len(q) > 2 and _set(q) == "justify"]
    pairs = [q[0] for q in (_ends(it["block"]["lines"]) for it in items if it["kind"] == "text") if len(q) == 2 and abs(q[0][0] - q[1][0]) < 1 and q[0][2] - q[0][0] > 20 * (q[0][3] - q[0][1])]
    edges += [p[2] for p in pairs if sum(abs(p[2] - q[2]) < 0.3 and abs(p[0] - q[0]) < 1 for q in pairs) > 2]       # (three of two lines that end together)
    last_bottom, late = top, 0.0               # late: how much lower than on the page Word is by now
    real, done, wrapped = top, 0.0, False       # about how low Word is, with what the last thing takes; has the page gone on from the top of a column?
    row_para, row_bottom = None, None
    beside, moved = None, 0                     # the pictures just written
    usual = 0                                   # how far a paragraph is from the one before
    before = None                               # the text just written, if the last thing is text
    ruled = 0                                   # how many lines to write on, one after the other
    text_below, text_to = None, 0               # where the text just written ends, if the last thing is text
    for it in _abreast(items):
        kind, bb = it["kind"], it["bbox"]
        space = max(bb[1] - last_bottom, 0)
        if (kind == "text" and (before is None or len(it["block"]["lines"]) == 1) or kind == "zone" and columns and not inside) and bb[1] < last_bottom - 30 and it is not items[0]:
            space = 8                               # (the top of the next column: a title, or what is after a table or a picture)
        elif kind == "text" and before is not None and bb[1] < last_bottom - 30 and it is not items[0] and not _goes_on(before, it):
            space = usual                           # (as between the other paragraphs)
        elif kind == "text" and before is not None:
            usual = min(space, 12)
        real += done
        if not inside and wrapped and bb[1] > last_bottom + 60:     # what is under some columns, that in Word are one after the other
            late = max(late, real - last_bottom)
        wrapped = wrapped or bb[1] < last_bottom - 30
        late, space = max(late - space, 0), max(space - late, 0)            # (a little less where it is wide: the page must not spill over)
        gap = Pt(space if roomy else max(0, min(space, 200 if inside else 40), space - 12 - bb[1] * 0.06))
        done = gap.pt + bb[3] - bb[1]
        ruled = ruled if kind == "rule" else 0
        if kind == "text":
            # in a column what is set in is so from the side of the column, that becomes the margin
            k = 0 if inside else len(word.element.body) - 1      # (the last thing of the body is the section)
            goes_on = before is not None and not inside and _goes_on(before, it)
            tall_ = _write_text(word, it["block"], bb, gap, W, max((a for a, b in columns if a - 3 <= bb[0] < b), default=left), usable, edges)
            if placed is not None and word.element.body[k].tag == qn("w:p"):
                placed.append((word.element.body[k], bb))
            late = max(late + tall_ - bb[3] + bb[1], 0) if not goes_on else 0.0
            said, share = [len(q) for q in _paragraphs(it["block"], True)], min((bb[2] - bb[0]) / usable, 1)       # (its lines are as long as the page)
            done = (0 if goes_on else gap.pt) + tall_ * sum(math.ceil(n * share) for n in said) / max(sum(said), 1)
            if goes_on:
                _put_together(word, k)
            before, beside = it, None
            last_bottom, row_para = bb[3], None
            text_below, text_to = bb[3], bb[2]
            continue
        elif kind == "ink":
            l = it["line"]
            printed = l.get("kind") == "print"
            # lines side by side on one row of the page stay on one row, separated by a tab
            if row_para is not None and bb[0] >= row_bottom[2] - 2 and (
                    min(bb[3], row_bottom[3]) - max(bb[1], row_bottom[1])) >= 0.5 * min(bb[3] - bb[1], row_bottom[3] - row_bottom[1]):
                para = row_para
                para.add_run("\t")
            else:
                para = word.add_paragraph()
                if gap is not None:
                    para.paragraph_format.space_before = gap
                indent = bb[0] - left
                if indent > 6:
                    para.paragraph_format.left_indent = Pt(min(indent, usable * 0.6))
                para.paragraph_format.line_spacing = Pt(max(bb[3] - bb[1], _font_size(l) * 1.1))       # (fonts of handwriting are very tall)
            run = para.add_run(l["text"])
            run.font.name = "Calibri" if printed else HAND_FONT
            run.font.size = Pt(_font_size(l))
            run.font.color.rgb = RGBColor(0x1A, 0x1B, 0x20) if printed else RGBColor(0x1F, 0x2A, 0x5A)
            row_para, row_bottom = para, list(bb)
            last_bottom = max(last_bottom or 0, bb[3])
        elif kind == "rule":
            for x0, x1 in columns:                  # one in the second column of an article, that is written under the first
                if x0 - 3 < bb[0] and bb[2] < x1 + 3:
                    bb, text_to = [bb[0] - x0 + left, bb[1], bb[2] - x0 + left, bb[3]], text_to - x0 + left if text_to > x0 else text_to
                    break
            short = before is not None and bb[0] > before["bbox"][0] + 3 and bb[2] < before["bbox"][2] - 3      # an ornament in the middle, under a longer line
            if text_below is not None and not (short and word.paragraphs and word.paragraphs[-1].alignment == WD_ALIGN_PARAGRAPH.CENTER) and bb[1] - text_below < 14 and bb[0] < text_to + 20 and it["width"] < 3 and not (before is not None and bb[0] > max(before["bbox"][0], left) + 12) and not (text_to > bb[2] + 12 and bb[2] - bb[0] < usable * 0.9) and word.paragraphs and not (
                    word.paragraphs[-1].paragraph_format.left_indent and word.paragraphs[-1].paragraph_format.left_indent.pt > bb[0] - left + 25):
                para = word.paragraphs[-1]
                if bb[2] > left + usable + 1 and not para.alignment:
                    para.paragraph_format.right_indent = Pt(left + usable - bb[2])
                elif para.alignment == WD_ALIGN_PARAGRAPH.CENTER and before is not None and abs(sum(before["bbox"][::2]) - bb[0] - bb[2]) < 6 and bb[0] <= before["bbox"][0] + 2 and bb[2] - bb[0] < usable * 0.95:
                    para.paragraph_format.left_indent, para.paragraph_format.right_indent = Pt(max(bb[0] - left, 0)), Pt(max(left + usable - bb[2], 0))
                elif text_to <= bb[2] + 2 and bb[2] < left + usable * 0.9 and not para.alignment:       # as long as the text, not as the page
                    para.paragraph_format.right_indent = Pt(max(left + usable - bb[2], 0))
                    stops = para.paragraph_format.tab_stops
                    if len(stops) == 1 and stops[0].alignment == WD_TAB_ALIGNMENT.LEFT and before is not None and abs(text_to - bb[2]) < 2:       # what is at the end of the line ends there (Word measures a hair more)
                        lead = stops[0].leader
                        stops.clear_all()
                        stops.add_tab_stop(Pt(bb[2] - left), WD_TAB_ALIGNMENT.RIGHT, lead)
                pf = para.paragraph_format
                over = Paragraph(para._p.getprevious(), para._parent) if para._p.getprevious() is not None and para._p.getprevious().tag == qn("w:p") else None
                if over is not None and over._p.pPr is not None and over._p.pPr.find(qn("w:pBdr")) is not None and not over.text.strip():
                    over.paragraph_format.right_indent = Pt((over.paragraph_format.right_indent.pt if over.paragraph_format.right_indent else 0) + 0.5)     # (else the two lines are one)
                if before is not None and len(_rows(before["block"]["lines"])) == 1 and not para.alignment and pf.left_indent and not pf.first_line_indent and pf.left_indent.pt > bb[0] - left + 3:
                    pf.first_line_indent = Pt(pf.left_indent.pt - max(bb[0] - left, 0))        # it begins before the words over it
                    pf.left_indent = Pt(max(bb[0] - left, 0))
                _rule(para, it["width"], it["color"], dots=it.get("dots", False), space=min(max(round(bb[1] - text_below), 2), 14))
            else:
                para = word.add_paragraph()
                para.add_run(" ").font.size = Pt(1)
                if gap is not None:
                    para.paragraph_format.space_before = gap
                if not inside and bb[2] > left + usable + 12:       # longer than what is written (a label)
                    para.paragraph_format.left_indent, para.paragraph_format.right_indent = Pt(max(bb[0] - left, -40)), Pt(max(left + usable - bb[2], -150))
                elif bb[2] - bb[0] < usable * 0.9 or bb[0] - left > 5 or left + usable - bb[2] > 5:
                    para.paragraph_format.left_indent = Pt(max(bb[0] - left, 0))
                    para.paragraph_format.right_indent = Pt(max(left + usable - bb[2], 0 if inside else -60))
                pf = para.paragraph_format          # (alike lines one after the other would be drawn together, as a frame)
                pf.right_indent = Pt((pf.right_indent.pt if pf.right_indent else 0) + 0.5 * (ruled % 2))
                _rule(para, it["width"], it["color"], alone=True, dots=it.get("dots", False))
            last_bottom, row_para = max(last_bottom or 0, bb[3]), None
            ruled += 1
            text_below = before = beside = None
            continue
        elif kind == "zone":
            if text_below is not None and gap is not None:
                word.paragraphs[-1].paragraph_format.space_after = gap
            elif gap is not None or not inside:
                _space(word, gap or Pt(1))
            # (in the second column of an article, that is written under the first)
            late += _write_zone(word, it, W, next((x0 for x0, x1 in columns if not inside and x0 - 3 < bb[0] and bb[2] < x1 + 3), left), usable)
            last_bottom, row_para = bb[3], None
        elif kind == "table" and it.get("cells"):
            if text_below is not None and gap is not None:
                word.paragraphs[-1].paragraph_format.space_after = gap
            elif gap is not None:               # two tables with nothing between would become one
                _space(word, gap)
            _write_table(word, it["cells"], bb, left, it.get("line"))
            last_bottom, row_para = bb[3], None
        elif kind == "table":
            if gap is not None:
                _space(word, gap)
            rows = it["rows"]
            cols = max(len(r) for r in rows)
            tbl = word.add_table(rows=len(rows), cols=cols)
            tbl.style = "Table Grid"
            for ri, row in enumerate(rows):
                for ci, val in enumerate(row):
                    cell = tbl.cell(ri, ci)
                    cell.text = (val or "").replace("\n", " ")
                    if ri == 0 and len(rows) > 1:
                        for p in cell.paragraphs:
                            for run in p.runs:
                                run.bold = True
            last_bottom, row_para = bb[3], None
        elif kind == "image":
            try:
                off = next((x0 - left for x0, x1 in columns if not inside and x0 - 12 < bb[0] and bb[2] < x1 + 12), 0)
                if off and beside and not moved and min(beside[3], bb[3]) - max(beside[1], bb[1]) > (bb[3] - bb[1]) * 0.7:
                    off = 0                             # (one of two photographs over the columns)
                bb = [bb[0] - off, bb[1], bb[2] - off, bb[3]]               # (in the second column of an article)
                w = min(bb[2] - bb[0], usable)
                if beside and min(beside[3], bb[3]) - max(beside[1], bb[1]) > (bb[3] - bb[1]) * 0.7 and bb[0] >= beside[2] - 1 and bb[2] - beside[0] < usable + (12 if inside else 80):
                    para = word.paragraphs[-1]          # one beside the other
                    past = bb[2] - left - usable + 1    # (a little wider than the words above: into the margin)
                    if not inside and 1 < past < 80:
                        para.paragraph_format.right_indent = Pt(-past)
                    else:
                        past = 0
                    if para.alignment in (None, WD_ALIGN_PARAGRAPH.LEFT) and bb[0] - beside[2] > 2:
                        para.add_run("\t").font.size = Pt(4)
                        para.paragraph_format.tab_stops.add_tab_stop(Pt(bb[0] - left))
                        w = min(w, left + usable + past - bb[0] - 1)
                    else:
                        para.add_run(" " * max(round((bb[0] - beside[2]) / 6), 1)).font.size = Pt(11)
                    _picture(para.add_run(), it["png"], w)
                    beside = [beside[0], beside[1], bb[2], beside[3]]
                    last_bottom = max(last_bottom, bb[3])
                    continue
                out = not inside and bb[2] - bb[0] > usable + 6             # (wider than the text, up to the sides of the sheet)
                _picture(word.add_paragraph().add_run(), it["png"], bb[2] - bb[0] if out else w)
                beside, moved = bb, off
                word.paragraphs[-1].paragraph_format.space_before = gap
                pf, room = word.paragraphs[-1].paragraph_format, left + usable - bb[2]       # where it was across the page
                if out:
                    pf.left_indent, pf.right_indent = Pt(bb[0] - left), Pt(min(room, 0))
                elif bb[0] - left < 6:
                    pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
                elif abs(bb[0] - left - room) < 12:
                    pf.alignment = WD_ALIGN_PARAGRAPH.CENTER
                elif room < 6:
                    pf.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                else:
                    pf.left_indent = Pt(max(min(bb[0] - left, usable - w), 0))
            except Exception:
                pass
            last_bottom, row_para, late = max(last_bottom, bb[3]), None, late + 4
        text_below = before = None
        beside = beside if kind == "image" else None
    return last_bottom + late


def _written_across(items):
    """(the items, what is written upwards or across the page: [(line, is it under other text?)])."""
    flat, out = [], []
    for it in items:
        lines = it["block"]["lines"] if it["kind"] == "text" else ()
        if not lines or any(l["dir"][0] > 0.99 for l in lines):
            flat.append(it)
            continue
        for l in lines:
            r = fitz.Rect(l["bbox"])
            out.append((l, any(o is not it and o["kind"] in ("text", "table") and r.intersects(o["bbox"]) for o in items)))
    return flat, out


_FLOAT = """<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
 xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"
 xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"><mc:AlternateContent><mc:Choice Requires="wps"><w:drawing>
<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="{n}" behindDoc="{under}" locked="0" layoutInCell="0" allowOverlap="1">
<wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="page"><wp:posOffset>{x}</wp:posOffset></wp:positionH>
<wp:positionV relativeFrom="page"><wp:posOffset>{y}</wp:posOffset></wp:positionV><wp:extent cx="{w}" cy="{h}"/><wp:wrapNone/>
<wp:docPr id="{n}" name="Testo {n}"/><wp:cNvGraphicFramePr/><a:graphic><a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">
<wps:wsp><wps:cNvSpPr txBox="1"/><wps:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>
<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/><a:ln><a:noFill/></a:ln></wps:spPr>
<wps:txbx><w:txbxContent><w:p><w:pPr><w:spacing w:before="0" w:after="0"/><w:jc w:val="center"/></w:pPr></w:p></w:txbxContent></wps:txbx>
<wps:bodyPr vert="{turn}" wrap="square" lIns="0" tIns="0" rIns="0" bIns="0" anchor="ctr"><a:noAutofit/></wps:bodyPr></wps:wsp>
</a:graphicData></a:graphic></wp:anchor></w:drawing></mc:Choice></mc:AlternateContent></w:r>"""


_SLANTING = """<w:r xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:v="urn:schemas-microsoft-com:vml"
 xmlns:o="urn:schemas-microsoft-com:office:office"><w:pict><v:shapetype id="_x0000_t136" coordsize="21600,21600" o:spt="136" adj="10800"
 path="m@7,l@8,m@5,21600l@6,21600e"><v:formulas><v:f eqn="sum #0 0 10800"/><v:f eqn="prod #0 2 1"/><v:f eqn="sum 21600 0 @1"/><v:f eqn="sum 0 0 @2"/>
<v:f eqn="sum 21600 0 @3"/><v:f eqn="if @0 @3 0"/><v:f eqn="if @0 21600 @1"/><v:f eqn="if @0 0 @2"/><v:f eqn="if @0 @4 21600"/><v:f eqn="mid @5 @6"/>
<v:f eqn="mid @8 @5"/><v:f eqn="mid @7 @8"/><v:f eqn="mid @6 @7"/><v:f eqn="sum @6 0 @5"/></v:formulas><v:path textpathok="t" o:connecttype="custom"
 o:connectlocs="@9,0;@10,10800;@11,21600;@12,10800" o:connectangles="270,180,90,0"/><v:textpath on="t" fitshape="t"/></v:shapetype>
<v:shape id="Testo{n}" type="#_x0000_t136" style="position:absolute;margin-left:{x}pt;margin-top:{y}pt;width:{w}pt;height:{h}pt;rotation:{turn};z-index:{z};mso-position-horizontal-relative:page;mso-position-vertical-relative:page"
 fillcolor="#{color}" stroked="f"><v:textpath style="{style}" string="{text}"/></v:shape></w:pict></w:r>"""


def _round_it(page, across, items):
    """[(box, png, lines)] of what is written on a slant with a frame round it (the stamp of an office, "PAID" in a box),
    each with the lines of `across` it is of. A picture: Word has no frame that turns with its words."""
    out, slant = [], [l for l, _ in across if min(abs(l["dir"][0]), abs(l["dir"][1])) > 0.01]
    for d in PG.seen(page) if slant else ():
        r = LK._shown(page, d["rect"])
        mine = [l for l in slant if fitz.Rect(l["bbox"]) in r + (-3, -3, 3, 3)]
        if not mine or "s" not in d["type"] or not d.get("color") or d["type"] != "s" and min(d.get("fill") or (1,)) < 0.98 or not d.get("items"):
            continue
        words = fitz.Rect(mine[0]["bbox"])
        for l in mine:
            words |= l["bbox"]
        if abs(r) > max(abs(words) * 12, 900) or r.width > page.rect.width * 0.6 or any(it["kind"] in ("text", "table") and fitz.Rect(it["bbox"]).intersects(r + (6, 6, -6, -6)) for it in items):
            continue
        box = r + (-2, -2, 2, 2)
        clip = box * page.derotation_matrix if page.rotation else box
        out.append((box, page.get_pixmap(clip=clip, dpi=200, alpha=True, annots=False).tobytes("png"), mine))
    return out


def _float_picture(word, p, box, png, there, said):
    """A picture over the text, beside the paragraph p as it was on the page, where p had the box `there`. said: its words."""
    run = Paragraph(p, None).add_run()
    rid, _ = word.part.get_or_add_image(io.BytesIO(png))
    n = word.part.next_id
    emu = lambda v: round(v * 12700)                                            # noqa: E731
    run._r.append(parse_xml(f"""<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
 xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="{n}" behindDoc="0"
 locked="0" layoutInCell="0" allowOverlap="1"><wp:simplePos x="0" y="0"/><wp:positionH relativeFrom="page"><wp:posOffset>{emu(box.x0)}</wp:posOffset></wp:positionH>
<wp:positionV relativeFrom="line"><wp:posOffset>{emu(box.y0 - there[1])}</wp:posOffset></wp:positionV><wp:extent cx="{emu(box.width)}" cy="{emu(box.height)}"/>
<wp:wrapNone/><wp:docPr id="{n}" name="Timbro {n}" descr="{escape(said, {'"': '&quot;'})}"/><wp:cNvGraphicFramePr/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic>
<pic:nvPicPr><pic:cNvPr id="{n}" name="Timbro {n}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{emu(box.width)}" cy="{emu(box.height)}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>
</a:graphicData></a:graphic></wp:anchor></w:drawing>"""))


def _float_text(p, l, under):
    """A line written upwards or across the page, where it was, in a box of its own held by the paragraph p."""
    r, (dx, dy) = fitz.Rect(l["bbox"]), l["dir"]
    high = max(s["size"] for s in l["spans"]) * (1.25 if abs(l["dir"][0]) < 0.01 else 0.95)
    c, s = abs(dx), abs(dy)
    line = max(sp["size"] * min(max(sp.get("ascender", 0.9) - sp.get("descender", -0.2), 0.95), 1.4) for sp in l["spans"]) if c > 0.01 else high       # as high as its box is
    wide = (r.width - line * s) / c if c > s else (r.height - line * c) / s
    wide = max(wide * (1.02 if c > 0.01 else 1.06), high)
    n = 1000 + sum(1 for e in p.getroottree().iter() if str(e.tag).endswith(("}docPr", "}textpath")))
    pieces = LK.runs(l["chars"]) if l.get("chars") else [(s["text"], s, (False, False, None)) for s in l["spans"]]
    if c > 0.01:                                    # slanting: as Word itself writes "Bozza" across the sheet
        sp = pieces[0][1]
        bold, italic, _, _ = F.style_from(F.clean_name(sp["font"]), sp["flags"])
        run = parse_xml(_SLANTING.format(
            n=n, x=round((r.x0 + r.x1 - wide) / 2, 1), y=round((r.y0 + r.y1 - high) / 2, 1), w=round(wide, 1), h=round(high, 1), z=("-" if under else "") + str(251650000 + n),
            turn=round(math.degrees(math.atan2(dy, dx)) % 360, 1), color=f"{sp['color']:06X}",
            style=escape(f'font-family:"{F.css_family(sp["font"], sp["flags"])}";font-size:1pt' + ";font-weight:bold" * bold + ";font-style:italic" * italic, {'"': "&quot;"}),
            text=escape("".join(t for t, _, _ in pieces).strip(), {'"': "&quot;"})))
        p.append(run)
        return
    emu = lambda v: round(v * 12700)                                            # noqa: E731
    run = parse_xml(_FLOAT.format(n=n, under=int(under), x=emu((r.x0 + r.x1 - high) / 2), y=emu((r.y0 + r.y1 - wide) / 2),
                                  w=emu(high), h=emu(wide), turn="vert" if dy > 0 else "vert270"))
    p.append(run)
    _write_runs(Paragraph(next(run.iter(qn("w:txbxContent")))[0], None), pieces)


def _tuck(word):
    """The end of a section goes in the paragraph before it, not in an empty one of its own."""
    ends = [p for p in word.element.body.iterchildren(qn("w:p")) if p.pPr is not None and p.pPr.find(qn("w:sectPr")) is not None]
    if not ends:
        return
    p, before = ends[-1], ends[-1].getprevious()
    if before is not None and before.tag == qn("w:p") and (before.pPr is None or before.pPr.find(qn("w:sectPr")) is None):
        before.get_or_add_pPr().append(p.pPr.find(qn("w:sectPr")))
        word.element.body.remove(p)
    else:
        next(q for q in word.paragraphs if q._p is p).paragraph_format.line_spacing = Pt(1)


def to_docx(session, path, progress=None):
    """A Word document with the text as paragraphs (with their font, size and colour),
    tables as Word tables, pictures as pictures. On a scanned page the lines Calamo read
    become text, its ruled tables Word tables, its drawings pictures: never the page as
    one picture (unless there is nothing to read on it, like a photo)."""
    from .layout import page_items
    from .zones import arrange, divided, frame, in_two
    session = LK.as_read(session)
    doc = session.doc
    word = Document()
    st = word.styles["Normal"]
    st.font.name = "Calibri"
    st.font.size = Pt(11)
    st.paragraph_format.space_after = Pt(0)
    st.paragraph_format.line_spacing = 1.0
    first = doc[0].rect
    sec = word.sections[0]
    sec.page_width, sec.page_height = Pt(first.width), Pt(first.height)
    if first.width > first.height:
        sec.orientation = WD_ORIENT.LANDSCAPE
    sec.top_margin = sec.bottom_margin = Pt(40)
    size = (first.width, first.height)

    n, papers = len(doc), []
    for pi in range(n):
        if progress:
            progress(pi, n)
        items, info = page_items(session, pi)
        papers.append(info["paper"])
        held = [fitz.Rect(it["bbox"]) for it in items if it.get("cut")]            # (what is in a picture taken from the scan is seen there)
        items = _printed([it for it in items if it["kind"] != "ink" or not any(
            abs(q & r) > abs(q) * 0.8 for q in [fitz.Rect(it["bbox"])] for r in held)])
        W, H = info["size"]
        if pi and (abs(W - size[0]) > 1 or abs(H - size[1]) > 1):
            sec = word.add_section(WD_SECTION.NEW_PAGE)          # a page of another size, or turned sideways
            sec.page_width, sec.page_height = Pt(W), Pt(H)
            sec.orientation = WD_ORIENT.LANDSCAPE if W > H else WD_ORIENT.PORTRAIT
            _tuck(word)
        start = pi > 0 and sec is known             # a new page of the same section
        size = (W, H)
        # the margins of the page are those of its text (Word has one for all the pages of a section)
        if pi == 0 or sec is not known:
            running, began = _running(session, pi), pi
            left, high, right, low = _margins(session, pi, running)
            sec.top_margin, sec.bottom_margin = Pt(high), Pt(min(max(low * 0.5, 14), 40) if low >= 0 else 0)
            sec.left_margin, sec.right_margin, known = Pt(left), Pt(right), sec
            around = frame(doc[pi]) if not info["scan"] else None
            grid = next((it["bbox"] for it in items if it["kind"] == "table" and it.get("cells") and it["bbox"][1] < high - 5), None)
            if around and grid and max(abs(u - v) for u, v in zip(around[0], grid)) < 3:
                around = None                       # (it is the border of a table as large as the page: a label)
                sec.bottom_margin = Pt(max(min(sec.bottom_margin.pt, H - grid[3] - 6), 0))
            if around and in_two(doc[pi]):
                high = around[0].y0
                sec.top_margin, sec.bottom_margin = Pt(high), Pt(max(min(sec.bottom_margin.pt, H - around[0].y1 - 18), 0))
                around = None
            if grid and not running:
                high = max(grid[1], 0)
                sec.top_margin = Pt(high)
            over = min((it["bbox"][1] for it in items if it["kind"] in ("rule", "image")), default=high)
            over = min([over] + [p["bbox"][1] for p in info["panels"] if p["bbox"][1] < high < p["bbox"][3]])       # (the frame the page begins with)
            if "top" not in running and not around and 15 < over < high - 5:        # (a line over the title, a drawn emblem)
                high = over
                sec.top_margin = Pt(high)
            if around:
                _page_frame(sec, around, size, (high, left, sec.bottom_margin.pt, right), pi + 1 < n and not frame(doc[pi + 1]))
            _number_from(sec, next((pi + v["number"] for v in running.values() if v["number"] is not None), pi + 1), pi)
            sec.different_first_page_header_footer = any(not v["all"] for v in running.values())
            if pi:
                sec.header.is_linked_to_previous = sec.footer.is_linked_to_previous = False
            if "top" in running:
                sec.header_distance = Pt(running["top"]["far"])
            if "foot" in running:
                sec.footer_distance = Pt(max(H - running["foot"]["far"], 10))
                sec.bottom_margin = Pt(H - running["foot"]["high"] + 2)
        items, away = _take_out(items, pi, running, began)
        items, across = _written_across(items) if not info["scan"] else (items, [])
        for side, v in running.items():
            which = "header" if side == "top" else "footer"
            for part, page in ((which, began if v["all"] else began + 1), ("first_page_" + which, began)):
                if pi == page and (part == which or v["all"] and sec.different_first_page_header_footer):
                    _write_running(getattr(sec, part), copy.deepcopy(_one_row(_side_by_side(away.get(side, [])))), v, pi, W, left, W - left - right)
        written = len(word.element.body)
        placed = []
        _write_items(word, divided(arrange(items, info["panels"], info["uprights"]), info["uprights"]) if not info["scan"] else items, W, left, W - left - right, high, placed=placed,
                     roomy=max((it["bbox"][3] for it in items), default=H) < H * 0.75)
        if across and len(word.element.body) == written:
            _space(word, Pt(1))
        for box, png, own in _round_it(doc[pi], across, items):         # beside the text it was beside: Word may write that a little higher
            p, there = min(placed, key=lambda q: abs((q[1][1] + q[1][3]) / 2 - (box.y0 + box.y1) / 2), default=(None, None))
            if p is None or abs(there[1] - box.y0) > 200:
                continue
            _float_picture(word, p, box, png, there, " ".join("".join(sp["text"] for sp in l["spans"]).strip() for l in own))
            across = [q for q in across if not any(q[0] is l for l in own)]
        for l, under in across:                     # (held by the first paragraph of the page)
            new = word.element.body[written - 1]
            while new.tag != qn("w:p"):
                new = new.find(".//" + qn("w:p"))
            _float_text(new, l, under)
        if start:                                   # (a break in a paragraph of its own would leave an empty page after a full one)
            if len(word.element.body) == written:
                _space(word, Pt(1))
            new = word.element.body[written - 1]    # (the last thing of the body is the section)
            next(p for p in word.paragraphs if p._p is new).paragraph_format.page_break_before = True
    if papers and papers[0] and all(p == papers[0] for p in papers):         # the sheet of a poster is coloured
        back = OxmlElement("w:background")
        back.set(qn("w:color"), _hex(papers[0]))
        word.element.insert(0, back)
        shown = OxmlElement("w:displayBackgroundShape")
        first = next((e for e in word.settings.element if e.tag not in {qn("w:" + t) for t in ("writeProtection", "view", "zoom", "removePersonalInformation",
                                                                                                "removeDateAndTime", "doNotDisplayPageBoundaries")}), None)
        first.addprevious(shown) if first is not None else word.settings.element.append(shown)
    word.save(path)
    return path


# --------------------------------------------------------------------------- Excel
_TAKEN = re.compile(r"\((?:€\s?)?(\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+,\d\d?)(\s?€)?\)")
_COMMAS = re.compile(r"[-+\u2212]?\s?[\u20ac£$]?\s?[1-9]\d{0,2}(,\d{3})+\s?[\u20ac£$]?")


def _english(rows):
    """Are the numbers of these rows written the English way, "1,650" for one thousand and more? Alone it could be one and
    65 hundredths: it is not where "550" and "210" are in its column, or "45.00" in the table, and no other number has a comma."""
    said = [(k, str(v).strip()) for row in rows for k, v in enumerate(row) if re.search(r"\d", str(v or ""))]
    large = {k for k, t in said if _COMMAS.fullmatch(t)}
    if not large or any(re.fullmatch(r"\D{0,3}(0,\d+|\d+,(\d{1,2}|\d{4,})|\d{1,3}(\.\d{3})+(,\d+)?)\D{0,3}", t) for _, t in said):
        return False
    return any(re.fullmatch(r"\D{0,3}\d[\d,]*\.\d\d\D{0,3}", t) for _, t in said) \
        or sum(_COMMAS.fullmatch(t) is not None for _, t in said) > 2 and sum(k in large and re.fullmatch(r"-?[1-9]\d\d", t) is not None for k, t in said) > 1


def _cell(v):
    """What a cell of the page becomes in Excel: (value, number format). Amounts are numbers, written
    as on the page; codes stay text (tax codes, post codes and phones would lose their zeros or digits)."""
    if v is None:
        return None, "General"
    written = ILLEGAL_CHARACTERS_RE.sub("", str(v)).strip()
    s = re.sub(r"^\u2212(?=\s?[€£$]?\s?\d)", "-", written.replace("\n", " "))
    s = re.sub(r"^\u2013\s?(?=(?:€\s?\d[\d.]*(?:,\d+)?|\d[\d.]*,\d\d(?:\s?€)?)$)", "-", s)            # (a sum taken away: "– € 874,00")
    other = re.fullmatch(r"(-?)([£$])\s?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)", s)          # £1,234.50
    if other and len(re.sub(r"\D", "", s)) < 16:
        dec, amount = len(other.group(3).partition(".")[2]), (other.group(1) + other.group(3)).replace(",", "")
        return float(amount) if dec else int(amount), f'"{other.group(2)}"#,##0' + ("." + "0" * dec if dec else "")
    taken = _TAKEN.fullmatch(s)                     # (12.300), in brackets as in a balance sheet
    if taken:
        val, fmt = _cell(taken[1] + (" €" if "€" in s else ""))
        return -val, f"{fmt};({fmt})"
    euro, percent = "€" in s, s.endswith("%")
    t = re.sub(r"\s*€\s*|\s*%$", "", s)
    plus = "+" if re.match(r"\+\d+([.,]\d+)*$", t) and (percent or euro or re.search(r"[.,]\d{1,2}$", t)) else ""       # +20,9% (not +39 0971…)
    t = t[len(plus):]
    if re.fullmatch(r"-?\d{1,3}( \d{3})+(,\d+)?", t) and (euro or "," in t):
        t = t.replace(" ", ".")                 # thousands separated by spaces: 1 234,50
    m = re.fullmatch(r"(-?)(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?", t)                 # 1.234,50
    if not m:
        m = re.fullmatch(r"(-?)(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?", t)             # 1,234.50
    whole = re.sub(r"[.,]", "", m.group(2)) if m else ""
    if not m or len(whole + (m.group(3) or "")) > 15 or (len(whole) > 1 and whole[0] == "0"):
        return written, "General"
    dec = m.group(3) or ""
    val = float(f"{m.group(1)}{whole}.{dec or 0}")
    fmt = ("#,##0" if len(m.group(2)) > len(whole) or euro else "0") + ("." + "0" * len(dec) if dec else "")
    signed = lambda f: f"+{f};-{f};{f}" if plus else f              # noqa: E731
    if percent:
        return round(val / 100, 10), signed(fmt + "%")
    if not dec:
        val = int(val)
    return val, signed(fmt + ' "€"') if euro else signed(fmt) if dec or "," in fmt else "General"


def _layout_rows(page, ink_lines):
    """No ruled tables: rebuild a grid from word positions."""
    ups = LK.powers(page)
    words = [(*w[:4], ups.get(w[4]) or "".join(LK.SIGNS.get(c, c) for c in w[4]), *w[5:]) for w in page.get_text("words")]        # (the dot of a list, in a font of signs)
    for l in (l for b in PG.together(page.get_text("rawdict", flags=LK.FLAGS))["blocks"] for l in b.get("lines", []) if l.get("wide") and l["dir"][0] > 0.99):
        box, own = fitz.Rect(l["bbox"]), [[]]       # (set wide, "T I T L E": a word is one)
        for c in (c for s in l["spans"] for c in s["chars"]):
            own += [[]] if c["c"].isspace() else []
            if not c["c"].isspace():
                own[-1].append(c)
        words = [w for w in words if not (box.x0 - 1 < (w[0] + w[2]) / 2 < box.x1 + 1 and box.y0 < (w[1] + w[3]) / 2 < box.y1)] + [
            (min(c["bbox"][0] for c in w), box.y0, max(c["bbox"][2] for c in w), box.y1, "".join(c["c"] for c in w)) for w in own if w]
    blocks = [[l for l in b.get("lines", []) if any(s["text"].strip() for s in l["spans"])] for b in page.get_text("dict", flags=LK.FLAGS)["blocks"]]
    lines = sum(blocks, [])
    slant = [ls for ls in blocks if ls and all(abs(l["dir"][0]) < 0.3 for l in ls)]
    turned = sum(map(len, slant))
    for ls in slant if turned < len(lines) * 0.3 or len(lines) - turned > 5 else ():        # written upwards along a side: all in a cell, at half its height
        text = " ".join("".join(s["text"] for s in l["spans"]).strip() for l in ls)
        if len(text.split()) > 1:
            box = fitz.Rect(min(l["bbox"][0] for l in ls), min(l["bbox"][1] for l in ls), max(l["bbox"][2] for l in ls), max(l["bbox"][3] for l in ls))
            mid = (box.y0 + box.y1) / 2
            words = [w for w in words if not (box.x0 - 1 < (w[0] + w[2]) / 2 < box.x1 + 1 and box.y0 - 1 < w[1] and w[3] < box.y1 + 1)] + [(box.x0, mid - box.width / len(ls) / 2, box.x1, mid + box.width / len(ls) / 2, text)]
    if ink_lines:
        hidden = _hidden_rects(page)
        words = [w for w in words if not _inside(fitz.Rect(w[:4]), hidden)]
    items = []
    for w in words:                                 # "2026........€", with a price after the dots: two cells
        led = re.fullmatch(r"([^.].*?)?\.{6,}([^.].*)?", w[4])
        if not led or not (led[1] or led[2]):
            if not led or not any(abs(q[1] - w[1]) < 3 and -1 < q[0] - w[2] < 6 for q in words) or not any(abs(q[1] - w[1]) < 3 and -1 < w[0] - q[2] < 6 for q in words):
                items.append(tuple(w[:5]))
            continue
        each = (w[2] - w[0]) / fitz.get_text_length(w[4], "helv", 10)
        if led[1]:
            items.append((w[0], w[1], w[0] + each * fitz.get_text_length(led[1], "helv", 10), w[3], led[1]))
        if led[2]:
            items.append((w[2] - each * fitz.get_text_length(led[2], "helv", 10), w[1], w[2], w[3], led[2]))
    for w in [w for w in items if re.fullmatch(r"[^\W\d_]['\u2019]?", w[4]) and w[4][0].isupper()]:       # the big first letter of an article, and the rest of its word
        rest = next((q for q in items if q[4][:1].islower() and 0 <= q[0] - w[2] < (w[3] - w[1]) * 0.35 and w[3] - w[1] > (q[3] - q[1]) * 1.6 and w[1] - 2 < (q[1] + q[3]) / 2 < (w[1] + w[3]) / 2 + 2), None)
        if rest:
            items = [q for q in items if q is not w and q is not rest] + [(w[0], rest[1], *rest[2:4], w[4] + rest[4])]
    for r, sign, q in LK.ticks(page):               # (a box to tick with its word)
        k = next((k for k, w in enumerate(items) if q and abs(w[0] - q.x0) < 0.5 and w[1] < (q.y0 + q.y1) / 2 < w[3]), None)
        if k is not None:
            items[k] = (r.x0, *items[k][1:4], sign + " " + items[k][4])
        else:
            items.append((*r, sign))
    for l in ink_lines:
        items.append((l["bbox"][0], l["bbox"][1], l["bbox"][2], l["bbox"][3], l["text"]))
    if not items:
        return []
    items.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows, cur, cy = [], [], None
    for w in items:
        mid = (w[1] + w[3]) / 2
        # (never two things one over the other: they are of two lines near something larger)
        if cy is None or abs(mid - cy) <= max(3, (w[3] - w[1]) * 0.45) and not any(
                min(w[2], q[2]) - max(w[0], q[0]) > 1 and abs(mid - (q[1] + q[3]) / 2) > min(w[3] - w[1], q[3] - q[1]) * 0.5 for q in cur):
            cur.append(w)
            cy = mid if cy is None else (cy + mid) / 2
        else:
            rows.append(cur)
            cur, cy = [w], mid
    if cur:
        rows.append(cur)
    for row in rows:
        row.sort(key=lambda w: w[0])

    amount = lambda w: re.fullmatch(r"[-+\u2212]?[€£$]?\d+([.,]\d+)*[€%]?", w[4])           # noqa: E731

    # (a telephone number, in letters all as wide)
    phone = lambda p, w: re.fullmatch(r"(\+\d\d|0\d{1,3}|3\d\d)", p[4]) and re.fullmatch(r"\d{5,8}", w[4]) and w[0] - p[2] < 0.7 * max(w[3] - w[1], 4)            # noqa: E731

    # (what there is in 100 g and in a portion, near to each other: "1,6 g   0,6 g")
    both = lambda p, w: re.fullmatch(r"g|mg|kg|ml|cl|kcal|kJ|%|\u20ac|mm|cm|m", p[4]) and re.match(r"\d", w[4])           # noqa: E731

    def divide(row, starts=(), cuts=(), ends=()):
        gaps = [q[0] - p[2] for p, q in zip(row, row[1:])]
        if len(row) > 4 and max(gaps) < min(gaps) * 1.15 and (sum(w[4].islower() for w in row) > len(row) * 0.6
                                                              or len(row) > 9 and sum(bool(re.search(r"[a-zà-ÿ]{4}", w[4])) for w in row) > 2):
            return [row]                            # (a line of a justified paragraph, its spaces wide)
        cells = [[row[0]]]
        # (the letters of a receipt, all as wide: one space is as wide as a letter)
        each = [(w[2] - w[0]) / len(w[4]) for w in row if len(w[4]) > 1]
        letter = max(each) if len(each) > 1 and max(each) - min(each) < 0.02 * max(each) else 0
        prose = len(row) > 6 and sum(w[4].islower() for w in row) > len(row) * 0.5          # (two columns of an article)
        for k, w in enumerate(row[1:]):
            h, gap = max(w[3] - w[1], 4), w[0] - cells[-1][-1][2]
            # (a narrow gap too, where other rows begin a cell)
            if phone(cells[-1][-1], w) or gap < letter * 1.4:
                cells[-1].append(w)
            elif gap > h * 1.2 or gap > h * 0.4 and not (prose and all(gap * 0.65 < q for q in gaps[max(k - 1, 0):k] * (len(cells[-1]) > 1) + gaps[k + 1:k + 2]) and gap < 1.3 * max([gaps[max(k - 1, 0)], *gaps[k + 1:k + 2]])) and sum(abs(x - w[0]) < 1.5 for x in starts) > 1 \
                    or gap > h * 0.4 and (amount(w) and amount(cells[-1][-1]) or len(row) < 13 and len(cells[-1]) > 1 and re.search(r"\d$", cells[-1][-2][4]) and both(cells[-1][-1], w) or sum(cells[-1][-1][2] < x < w[0] for x in cuts) > 1
                                       or amount(w) and re.search(r"[^\W\d]{3}$", cells[-1][-1][4]) and sum(abs(e - w[2]) < 0.6 and s > cells[-1][-1][2] for s, e in ends) > 1):
                cells.append([w])
            else:
                cells[-1].append(w)
        return cells
    starts = [c[0][0] for row in rows for c in divide(row)]
    # (and where, in three rows or more, a word begins after a gap that is no space: lists close to each other, their numbers on the right)
    gapped = [q[0] for row in rows for p, q in zip(row, row[1:]) if q[0] - p[2] > max(q[3] - q[1], 4) * 0.8 and re.search(r"\d[%€]?$", p[4]) and q[4][:1].isalpha()]
    starts += [x for x in gapped if sum(abs(x - o) < 1 for o in gapped) > 2]
    # (the first of the amounts of a row, near to a long name: it ends where those above it do)
    ends = [(c[0][0], c[0][2]) for row in rows for c in divide(row)[1:] if len(c) == 1 and amount(c[0])]
    cuts = [(p[-1][2] + q[0][0]) / 2 for row in rows for c in [divide(row)] for p, q in zip(c, c[1:]) if amount(p[-1]) and amount(q[0])]       # between two columns of numbers
    grid = [[(c[0][0], c[-1][2], LK.shown(" ".join(x[4] for x in c))) for c in divide(row, starts, cuts, ends)] for row in rows]
    # (some short words in large letters, near to each other, and under each what it is: "20 min", "facile" over "tempo", "difficoltà")
    for k, row in enumerate(rows):
        for near in (grid[k - 1] if k else (), grid[k + 1] if k + 1 < len(grid) else ()):
            if len(grid[k]) < len(near) <= len(row) < 9:
                at = sorted(sorted(range(1, len(row)), key=lambda i: row[i - 1][2] - row[i][0])[:len(near) - 1])        # noqa: B023
                parts = [row[a:b] for a, b in zip([0, *at], [*at, len(row)])]
                if all(abs(p[0][0] + p[-1][2] - c[0] - c[1]) < 3 for p, c in zip(parts, near)):
                    grid[k] = [(p[0][0], p[-1][2], LK.shown(" ".join(x[4] for x in p))) for p in parts]
                    break
    # (the bars of a chart, a name before each and its amount after it: the amounts are one column, however long the bars)
    k = 0
    while k < len(grid):
        n = k
        while n < len(grid) and len(grid[n]) == 2 and re.fullmatch(r"[-+\u2212]?[€£$]?\s?\d+([.,]\d+)*\s?[€%]?", grid[n][1][2]) and not grid[n][0][2][:1].isdigit() \
                and min(grid[n][0][1], grid[k][0][1]) > max(grid[n][0][0], grid[k][0][0]):
            n += 1
        said = [row[1] for row in grid[k:n]]
        if len(said) > 2 and min(c[1] for c in said) < max(c[0] for c in said):
            x0, x1, _ = min(said)
            for row in grid[k:n]:
                row[1] = (x0, x1, row[1][2])
        k = max(n, k + 1)
    if all(len(row) == 1 for row in grid):          # (a page of paragraphs, with some titles in the middle)
        return [[row[0][2]] for row in grid]
    # the columns, from the rows with more cells: what is over or under a cell, however it is lined
    # up (12,50 under 1.212,50), is in its column
    columns, place = [], {}
    for k in sorted(range(len(grid)), key=lambda k: -len(grid[k])):
        for j, (x0, x1, _) in enumerate(grid[k]):
            over = [c for c in columns if min(x1, c[1]) - max(x0, c[0]) > 0 and c not in [place.get((k, i)) for i in range(j)]]
            c = next((c for c in over if abs(c[0] - x0) < 1), over[0]) if over else None         # (of two, the one that begins there)
            if len(grid[k]) == 1 and len(over) > 1 and over[1][0] < x0 + 1 and c[1] - x0 < (x1 - x0) * 0.35:
                c = over[1]                         # (one that only touches the end of the first)
            if c is None:
                c = [x0, x1]
                columns.append(c)
            elif len(over) == 1 and len(grid[k]) > 1:
                c[0], c[1] = min(c[0], x0), max(c[1], x1)
            place[k, j] = c
        columns.sort()
    # (a heading on the left of its column, and the amounts on the right: never in a row together, and near to each other)
    held = lambda c: [(k, *grid[k][j]) for (k, j), o in place.items() if o is c]           # noqa: E731
    money = re.compile(r"[-+\u2212]?\s?[€£$]?\s?\d+([.,]\d+)*\s?[€%]?")
    for c, d in list(zip(columns, columns[1:])):
        head, below = sorted(held(c)), held(d)
        if head and not any(re.search(r"\d", h[3]) for h in head) and len(grid[head[-1][0]]) > 2:
            sums = [b for b in below if b[0] > head[-1][0]]
            if len(sums) > 1 and all(money.fullmatch(b[3]) for b in sums) and not {h[0] for h in head} & {b[0] for b in below} and d[0] - c[1] < max(c[1] - c[0], 20) * 0.6:
                for at in [at for at, o in place.items() if o is c]:
                    place[at] = d
                columns = [o for o in columns if o is not c]
    out = []
    for k, row in enumerate(grid):
        line = [None] * len(columns)
        for j, (_, _, text) in enumerate(row):
            ci = next(i for i, c in enumerate(columns) if c is place[k, j])
            line[ci] = (line[ci] + " " + text) if line[ci] else text
        out.append(line)
    return out


def _whole_tables(page, items):
    """The rows of the tables of a page, for Excel, with those of the page that are on their columns but in no table: the
    total under the last line, a white row between two parts on a colour. There, what is in no table is not exported."""
    tables = [it for it in items if it["kind"] == "table" and len(it["rows"]) > 1]
    if page.rotation or not tables or any("cells" not in it for it in tables):
        return [it["rows"] for it in tables]
    words = [w for w in page.get_text("words") if w[4].strip()]
    mid = lambda w: ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)          # noqa: E731
    inside = lambda w, r: r[0] - 1 < mid(w)[0] < r[2] + 1 and r[1] - 1 < mid(w)[1] < r[3] + 1       # noqa: E731
    free = [w for w in words if not any(inside(w, it["bbox"]) for it in items if it["kind"] == "table")]
    out = []
    for it in tables:
        x0, top, x1, low = it["bbox"]
        n = max(map(len, it["cells"]))
        cols = [min((c["bbox"] for r in it["cells"] if k < len(r) and (c := r[k])), key=lambda b: b[2] - b[0], default=None) for k in range(n)]
        if n < 3 or None in cols:
            out.append(it["rows"])
            continue
        own = [w for w in words if inside(w, it["bbox"])]
        sums = [[w for w in own if re.search(r"\d", w[4]) and c[0] - 1 < w[0] and w[2] < c[2] + 1] for c in cols]
        step = max(sorted(max(c["bbox"][3] - c["bbox"][1] for c in r if c) for r in it["cells"] if any(r))[len(it["cells"]) // 2], 14)
        rows = list(it["rows"])
        for down in (False, True):
            lines = {}
            for w in free:
                if x0 - 2 < w[0] and w[2] < x1 + 2 and (mid(w)[1] > low if down else mid(w)[1] < top):
                    lines.setdefault(next((y for y in lines if abs(y - mid(w)[1]) < 2.5), mid(w)[1]), []).append(w)
            at, some, whole = low if down else top, [], []
            for y in sorted(lines, reverse=not down):
                line = sorted(lines[y])
                if abs(y - at) > step * 1.7 or any(o is not it and min(at, y) < o["bbox"][1] < max(at, y) and o["bbox"][0] < x1 and o["bbox"][2] > x0 for o in items if o["kind"] == "table"):
                    break
                at, parts = y, []
                for w in line:                      # (the words of one cell are near to each other)
                    if parts and w[0] - parts[-1][-1][2] < (w[3] - w[1]) * 0.5:
                        parts[-1].append(w)
                    else:
                        parts.append([w])
                row, right = [""] * n, 0
                for p in parts:
                    k = next((k for k, c in enumerate(cols) if c[0] - 2 < (p[0][0] if not row[0] else mid((p[0][0], 0, p[-1][2], 0))[0]) < c[2] + 1), 0)
                    row[k] = (row[k] + " " + " ".join(w[4] for w in p)).strip()
                    # an amount, under those of its column
                    right += k > 0 and re.search(r"\d", p[-1][4]) is not None and p[0][0] > cols[k][0] - 1 and p[-1][2] < cols[k][2] + 1 and sum(
                        min(abs(q[0] - p[0][0]), abs(q[2] - p[-1][2])) < 1.5 for q in sums[k]) > 1
                some.append(row)
                # (one amount alone is enough for the total, right under the table)
                total = down and not some[:-1] and re.match(r"(?i)(sub)?tot(ale|ali|al)?\b|somma\b|saldo\b", row[0]) and all(re.search(r"\d", t) for t in row[1:] if t) and sum(
                    k > 0 and p[0][0] > c[0] - 1 and p[-1][2] < c[2] + 1 for p in parts[1:] for k, c in enumerate(cols)) == len(parts) - 1 > 0
                if (right > 1 or total) and row[0]:
                    whole, some = whole + some, []
            rows = rows + whole if down else whole[::-1] + rows
            if whole:                               # (they are of this table, and not of the next one too)
                taken = [w for y in list(sorted(lines, reverse=not down))[:len(whole)] for w in lines[y]]
                free = [w for w in free if not any(w is q for q in taken)]
        out.append(rows)
    # what is left, with a name and two amounts or more far from each other (the profit, alone between two lines under the accounts)
    lines = {}
    for w in free:
        lines.setdefault(next((y for y in lines if abs(y - mid(w)[1]) < 2.5), mid(w)[1]), []).append(w)
    for y in sorted(lines):
        parts = []
        for w in sorted(lines[y]):
            if parts and w[0] - parts[-1][-1][2] < (w[3] - w[1]) * 0.5:
                parts[-1].append(w)
            else:
                parts.append([w])
        said = [" ".join(w[4] for w in p) for p in parts]
        if len(said) > 2 and re.search(r"[^\W\d_]{3}", said[0]) and all(re.fullmatch(r"[-+\u2212(]?\s?(\u20ac\s?)?\d[\d.,']*(\s?[%\u20ac])?\)?", t) for t in said[1:]) and sum(re.search(r"\d[.,]\d", t) is not None for t in said[1:]) > 1:
            out.append([said])
    return out


def to_xlsx(session, path, progress=None):
    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="1F2430")
    head_font = Font(bold=True, color="F4D58D")
    thin = Side(style="thin", color="C9CED8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    zebra = PatternFill("solid", fgColor="F5F6F9")
    count = 0

    def write(ws, rows, header=True):
        widths = {}
        # a column of codes, some with zeros in front ("0010", "4000"): none of them is an amount
        codes = {ci for row in rows for ci, val in enumerate(row, start=1) if re.fullmatch(r"0\d+", str(val or "").strip())}
        # the hours of a timetable, with a point (7.10 is not seven and a tenth)
        said = [str(val).strip() for row in rows for val in row if re.search(r"\d[.,]\d", str(val or ""))]
        hours = len(said) > 7 and all(re.fullmatch(r"([01]?\d|2[0-3])\.[0-5]\d", t) for t in said) and len({t[-2:] for t in said if t[-1] not in "05"}) > 2
        # (so are those of a day, one after the other down the first column: 9.30, 11.00, 16.30)
        day = [str(row[0]).strip() for row in rows if row and re.fullmatch(r"\d.*", str(row[0] or "").strip())]
        if not hours and len(day) > 2 and all(re.fullmatch(r"([01]?\d|2[0-3])\.[0-5]\d", t) for t in day) and all(float(a) < float(b) for a, b in zip(day, day[1:])) \
                and all(t[-1] in "05" for t in day) and not any(re.fullmatch(r"\d+\.\d\d", t) for t in said if t not in day):
            hours, said = True, day
        english = _english(rows)
        # (where one amount is in brackets, "(1.201)", so are the small ones: "(58)" is less than zero)
        taken = any(_TAKEN.fullmatch(str(val or "").strip()) for row in rows for val in row)
        for ri, row in enumerate(rows, start=1):
            for ci, val in enumerate(row, start=1):
                val = str(val).replace(",", ".") if english and _COMMAS.fullmatch(str(val or "").strip()) and not re.search(r"[£$]", str(val)) else val
                v, fmt = _cell(val) if not (hours and str(val).strip() in said) else (str(val).strip(), "@")
                if taken and isinstance(v, str) and re.fullmatch(r"\(\d{1,3}\)", v):
                    v, fmt = -int(v[1:-1]), "0;(0)"
                if ci in codes and isinstance(v, (int, float)) and str(val).strip().isdigit():
                    v, fmt = str(val).strip(), "@"
                c = ws.cell(row=ri, column=ci, value=v)
                if isinstance(v, str):
                    c.data_type = "s"            # a text that starts with "=" is not a formula
                c.number_format = fmt
                c.border = border
                c.alignment = Alignment(vertical="top", wrap_text=True)
                if header and ri == 1:
                    c.fill, c.font = head_fill, head_font
                elif ri % 2 == 0:
                    c.fill = zebra
                widths[ci] = max(widths.get(ci, 8), min(max(map(len, str(val or "").split("\n"))) + 2, 60))
        for ci, w in widths.items():
            ws.column_dimensions[get_column_letter(ci)].width = w
        if header and rows:
            ws.freeze_panes = "A2"

    from .layout import page_items
    session = LK.as_read(session)
    doc, ink = session.doc, session.ink
    for pi in range(len(doc)):
        page = doc[pi]
        if progress:
            progress(pi, len(doc))
        items, _ = page_items(session, pi)
        tables = _whole_tables(page, items)
        ups = LK.powers(page)
        if ups:
            tables = [[[" ".join(ups.get(w, w) for w in t.split(" ")) if isinstance(t, str) else t for t in row] for row in rows] for rows in tables]
        for ti, rows in enumerate(tables, start=1):
            ws = wb.create_sheet(f"P{pi + 1} Tabella {ti}"[:31])
            # (a table that goes on from the page before has no head: amounts are in its first row too)
            write(ws, rows, header=not any(isinstance(v, float) or isinstance(v, int) and not 1900 < v < 2100 for v in (_cell(c)[0] for c in rows[0])))
            count += 1
        if not tables:
            rows = _layout_rows(page, _ink_lines(ink, pi))
            if rows:
                ws = wb.create_sheet(f"Pagina {pi + 1}")
                write(ws, rows, header=False)
                count += 1
    if not wb.sheetnames:
        wb.create_sheet("Vuoto")
    wb.save(path)
    return count
