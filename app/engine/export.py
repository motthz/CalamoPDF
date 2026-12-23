"""Export to Word (.docx) and Excel (.xlsx), keeping styles, images and tables,
plus the recognised handwriting."""
import io
import re

import pymupdf as fitz
from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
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
    """The tables of a page, in displayed coordinates."""
    try:
        page, _tables.keep = table_page(page)       # the tables read their text from this page
        return [t for t in MK.tables(page) if t.row_count >= 2 and t.col_count >= 2]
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
        return "justify" if len(lines) > 2 and same(x1[:-1]) else "left"
    if len(lines) > 2 and same(x0[1:]) and same(x1[:-1]):
        return "justify"                            # the first line set in
    if same([a + b for a, b in zip(x0, x1)], 5):
        return "center"
    return "right" if same(x1) else "left"


def _paragraphs(b, upright):
    """The lines of a block of text as paragraphs: [[(what joins it to the one before, line)]].
    A new one starts at each item of a list, and where a line was ended before the margin
    (an address, a list of names): the next word would have fit."""
    out = []
    right = max(l["bbox"][2] for l in b["lines"])
    wide = right - min(l["bbox"][0] for l in b["lines"])
    middle = upright and len(b["lines"]) > 1 and _set([l["bbox"] for l in b["lines"]]) in ("center", "right")
    own = upright and LK.by_hand(LK.said(b["lines"]))
    prev, alone = None, False
    for l in b["lines"]:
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
            if min(p[3], q[3]) - max(p[1], q[1]) >= 0.5 * h and q[0] >= p[2] - 2:       # the same row of the page
                out[-1].append(("\t" if alone or q[0] - p[2] > h * 0.9 else " ", l))
            elif own or _mark.match(text) or out[-1][-1][0] == "\t" and not _mark.match(_line_text(out[-1][0][1])) or not prev.get("flows") and first < room - h * 0.5 and not LK.cut_word(_line_text(prev), text):
                out.append([("", l)])
            else:
                out[-1].append((" ", l))
        prev, alone = l, bool(_mark.fullmatch(text.strip() + " ") or _mark.fullmatch(text.strip()))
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
        run = para.add_run(text)
        bold, italic, serif, mono = F.style_from(F.clean_name(sp["font"]), sp["flags"])
        run.bold, run.italic = bold, italic
        if script == "super":                       # Word makes it small by itself
            run.font.superscript = True
        elif script == "sub":
            run.font.subscript = True
        run.font.size = Pt(round(size * 2) / 2)
        run.font.name = F.css_family(sp["font"], sp["flags"])
        c = sp["color"]
        run.font.color.rgb = RGBColor((c >> 16) & 255, (c >> 8) & 255, c & 255)
        if look[0]:
            run.underline = True
        if look[1]:
            run.font.strike = True
        if look[2] is not None:
            _shade(run._r.get_or_add_rPr(), look[2])


def _join(para, pieces):
    """A line goes on in the next: a space, or a word cut in two put together."""
    if para.runs:
        before, between = LK.join(para.runs[-1].text, "".join(p[0] for p in pieces))
        if between:
            if not para.runs[-1].text.endswith(" "):
                para.add_run(between)
        else:
            para.runs[-1].text = before


ALIGN = {"center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT, "justify": WD_ALIGN_PARAGRAPH.JUSTIFY}


def _write_text(word, b, bb, gap, W, left, usable):
    """A block of digital text: its paragraphs, with the font, size and colour of every piece."""
    upright = all(l["dir"][0] > 0.99 for l in b["lines"])
    whole = _set([l["bbox"] for l in b["lines"]]) if upright and len(b["lines"]) > 1 else "left"
    parts = _paragraphs(b, upright)
    for lines in parts:
        para = word.add_paragraph()
        pf = para.paragraph_format
        if gap is not None:
            pf.space_before = gap
        gap = None
        boxes = [l["bbox"] for _, l in lines]
        if upright:                                 # without the spaces at the end of the lines
            boxes = [(q[0], q[1], max((c[1].x1 for c in l["chars"] if not c[0].isspace()), default=q[2]) if l.get("chars") else q[2], q[3])
                     for q, (_, l) in zip(boxes, lines)]
        x0, x1 = (min(q[0] for q in boxes), max(q[2] for q in boxes)) if upright else (bb[0], bb[2])
        mode = _set(boxes, W, left, left + usable) if upright else "left"
        if mode == "left" and whole in ("center", "right"):
            mode = whole
        hang = len(lines) > 1 and lines[1][0] == "\t" and _mark.match(_line_text(lines[0][1]))
        indent = x0 - left
        if mode in ALIGN:
            para.alignment = ALIGN[mode]
        if hang:                                    # the item of a list: its sign, then the text set in
            text_x = lines[1][1]["bbox"][0]
            pf.left_indent = Pt(max(text_x - left, 6))
            pf.first_line_indent = Pt(min(x0 - text_x, 0))
        elif mode in ("left", "justify") and indent > 6 and (len(lines) == 1 or len(parts) > 1 or x1 - x0 > usable * 0.6):
            pf.left_indent = Pt(min(indent, max(usable * 0.6, usable - (x1 - x0) * 1.08)))        # (not a column: its text takes the whole line)
        elif mode == "left" and len(lines) < 4 and indent > usable * 0.4 and x1 - x0 < usable * 0.4:      # a few words on the right
            pf.left_indent = Pt(min(indent, usable - (x1 - x0) * 1.08))
            pf.right_indent = Pt(max(usable - indent - (x1 - x0) * 1.08, 0))
        if upright and len(lines) > 1:              # as far apart as on the page
            steps = [b[3] - a[3] for a, b in zip(boxes, boxes[1:]) if b[3] - a[3] > 3]
            tall = max(sp["size"] for _, l in lines for sp in l["spans"])
            if steps and tall * 1.02 < min(steps) and max(steps) - min(steps) < tall * 0.5:
                pf.line_spacing = Pt(sum(steps) / len(steps))
        for li, (join, l) in enumerate(lines):
            if join == "\t" and not hang and l["bbox"][0] - left > 1:            # side by side: where it was
                if li == len(lines) - 1 and boxes[li][2] - left > usable * 0.95:       # up to the margin: it would not fit
                    pf.tab_stops.add_tab_stop(Pt(min(boxes[li][2] - left, usable)), WD_TAB_ALIGNMENT.RIGHT)
                else:
                    pf.tab_stops.add_tab_stop(Pt(l["bbox"][0] - left))
            pieces = LK.runs(l["chars"]) if l.get("chars") else [(LK.plain(sp["text"]), sp, (False, False, None)) for sp in l["spans"]]
            if li:
                if join == " ":
                    _join(para, pieces)
                else:
                    para.add_run(join)
            _write_runs(para, pieces)


def _space(word, gap):
    """An empty paragraph as tall as the space between two things."""
    pf = word.add_paragraph().paragraph_format
    pf.line_spacing = Pt(max(gap.pt, 1))


def _rule(para, width, color):
    """A line under a paragraph."""
    bdr, low = OxmlElement("w:pBdr"), OxmlElement("w:bottom")
    for k, v in (("val", "single"), ("sz", str(min(max(round(width * 8), 2), 48))), ("space", "2"), ("color", _hex(color))):
        low.set(qn("w:" + k), v)
    bdr.append(low)
    between = OxmlElement("w:between")              # (alike paragraphs in a row show one line only, without it)
    for k, v in low.attrib.items():
        between.set(k, v)
    bdr.append(between)
    pr = para._p.get_or_add_pPr()
    # its place among the properties is fixed
    after = [e for e in pr if e.tag in {qn("w:" + t) for t in ("shd", "tabs", "spacing", "ind", "contextualSpacing", "jc", "rPr")}]
    if after:
        after[0].addprevious(bdr)
    else:
        pr.append(bdr)


def _write_table(word, cells, box, left):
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
    tbl.style = "Table Grid"
    if regular:
        tbl.autofit = False
        ends = xs[1:] + [box[2]]
        for k, col in enumerate(tbl.columns):
            col.width = Pt(max(ends[k] - xs[k], 4))
        ind = OxmlElement("w:tblInd")
        ind.set(qn("w:w"), str(round((box[0] - left) * 20)))
        ind.set(qn("w:type"), "dxa")
        tbl._tbl.tblPr.append(ind)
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
            shades = {look[2] for l in c["lines"] for _, _, _, look in l}
            if len(shades) == 1 and None not in shades or c.get("fill"):
                _shade(cell._tc.get_or_add_tcPr(), c.get("fill") or next(iter(shades)))
                c["lines"] = [[(t, r, s, (look[0], look[1], None)) for t, r, s, look in l] for l in c["lines"]]
            if ci == 0 or not any(row[:ci]):
                tbl.rows[ri].height = Pt(max(min(d["bbox"].height for d in row if d) - 1, 4))      # at least
            para = cell.paragraphs[0]
            if not c["lines"]:
                continue
            x0 = min(l[0][1].x0 for l in c["lines"])
            x1 = max(l[-1][1].x1 for l in c["lines"])
            a, z = x0 - q.x0, q.x1 - x1
            if a > 6 and abs(a - z) < 3:
                para.alignment = ALIGN["center"]
            elif z <= 12 and a > z + 6:
                para.alignment = ALIGN["right"]
            above, below = min(ch[1].y0 for l in c["lines"] for ch in l) - q.y0, q.y1 - max(ch[1].y1 for l in c["lines"] for ch in l)
            if above > 3 and abs(above - below) < 4:
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            for l, j in zip(c["lines"], c["joins"]):
                pieces = LK.runs(l)
                if j == "\n":
                    para.add_run().add_break()
                elif j:
                    _join(para, pieces)
                _write_runs(para, pieces)


def _side_by_side(items):
    """The short texts one beside the other at the top of a letter or an invoice (who writes, to
    whom, the number and the date), line by line, so that each row of the page stays a row."""
    def loose(it):
        """Is every line of this text a line of its own (an address)?"""
        lines = it["block"]["lines"] if it["kind"] == "text" else ()
        return 0 < len(lines) < 7 and all(l["dir"][0] > 0.99 for l in lines) and len(_paragraphs(it["block"], True)) == len(lines)
    out, run = [], []

    def close():
        beside = [any(o is not it and min(o["bbox"][3], it["bbox"][3]) - max(o["bbox"][1], it["bbox"][1]) > 2 for o in run) for it in run]
        cut = [dict(it, bbox=list(l["bbox"]), block=dict(it["block"], lines=[l])) for it, b in zip(run, beside) if b for l in it["block"]["lines"]]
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


def _margins(session, first):
    """(left, top, right, bottom): the least room around what is written on the pages of a section,
    from this one to the last of the same size. (A cover does not decide for the pages after it.)"""
    doc, out = session.doc, None
    size = doc[first].rect
    for pi in range(first, len(doc)):
        page = doc[pi]
        W, H = page.rect.width, page.rect.height
        if abs(W - size.width) > 1 or abs(H - size.height) > 1:
            break
        boxes = [_on_page(page, b[:4]) for b in page.get_text("blocks", flags=LK.FLAGS) if b[4].strip()]
        boxes += [l["bbox"] for l in session.ink.get(pi, []) if (l.get("text") or "").strip()]
        boxes += [q for q in (_on_page(page, im["bbox"]) for im in page.get_image_info()) if 0 < abs(q) < W * H * 0.5]
        if boxes:
            room = (min(q[0] for q in boxes), min(q[1] for q in boxes), W - max(q[2] for q in boxes), H - max(q[3] for q in boxes))
            out = [min(a, b) for a, b in zip(out, room)] if out else room
    out = out or (40, 40, 40, 40)
    return tuple(min(max(v, 18), k * 0.3) for v, k in zip(out[:3], (size.width, size.height, size.width))) + (out[3],)


def _on_page(page, box):
    return MK._shown(page, fitz.Rect(box)) & page.rect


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

    n = len(doc)
    for pi in range(n):
        if progress:
            progress(pi, n)
        items, info = page_items(session, pi)
        items = _one_row(_side_by_side(items))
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
            left, high, right, low = _margins(session, pi)
            sec.top_margin, sec.bottom_margin = Pt(high), Pt(min(max(low * 0.5, 14), 40))
            sec.left_margin, sec.right_margin, known = Pt(left), Pt(right), sec
        usable = W - left - right
        columns = [(q[0], q[2]) for q in (it["bbox"] for it in items if it["kind"] == "text" and LK.tall(LK.said(it["block"]["lines"])))
                   if q[0] - left > 20 and q[2] - q[0] < usable * 0.6]
        last_bottom = high
        row_para, row_bottom = None, None
        written = len(word.element.body)
        text_below, text_to = None, 0               # where the text just written ends, if the last thing is text
        for it in items:
            kind, bb = it["kind"], it["bbox"]
            gap = Pt(max(0, min(bb[1] - last_bottom, 40 if it is not items[0] else H * 0.3)))
            if kind == "text":
                # in a column what is set in is so from the side of the column, that becomes the margin
                _write_text(word, it["block"], bb, gap, W, max((a for a, b in columns if a - 3 <= bb[0] < b), default=left), usable)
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
                run = para.add_run(l["text"])
                run.font.name = "Calibri" if printed else HAND_FONT
                run.font.size = Pt(_font_size(l))
                run.font.color.rgb = RGBColor(0x1A, 0x1B, 0x20) if printed else RGBColor(0x1F, 0x2A, 0x5A)
                row_para, row_bottom = para, list(bb)
                last_bottom = max(last_bottom or 0, bb[3])
            elif kind == "rule":
                if text_below is not None and bb[1] - text_below < 14 and word.paragraphs:
                    para = word.paragraphs[-1]
                    if text_to <= bb[2] + 2 and bb[2] < left + usable * 0.9 and not para.alignment:       # as long as the text, not as the page
                        para.paragraph_format.right_indent = Pt(max(left + usable - bb[2], 0))
                    _rule(para, it["width"], it["color"])
                else:
                    para = word.add_paragraph()
                    para.add_run(" ").font.size = Pt(1)
                    if gap is not None:
                        para.paragraph_format.space_before = gap
                    if bb[2] - bb[0] < usable * 0.9:
                        para.paragraph_format.left_indent = Pt(max(bb[0] - left, 0))
                        para.paragraph_format.right_indent = Pt(max(left + usable - bb[2], 0))
                    _rule(para, it["width"], it["color"])
                last_bottom, row_para = max(last_bottom or 0, bb[3]), None
            elif kind == "table" and it.get("cells"):
                if text_below is not None and gap is not None:
                    word.paragraphs[-1].paragraph_format.space_after = gap
                elif gap is not None:               # two tables with nothing between would become one
                    _space(word, gap)
                _write_table(word, it["cells"], bb, left)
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
                        if ri == 0:
                            for p in cell.paragraphs:
                                for run in p.runs:
                                    run.bold = True
                last_bottom, row_para = bb[3], None
            elif kind == "image":
                try:
                    w = min(bb[2] - bb[0], usable)
                    word.add_picture(io.BytesIO(it["png"]), width=Pt(w))
                    side = ((bb[0] + bb[2]) / 2 - left) / max(usable, 1)           # where it was across the page
                    word.paragraphs[-1].alignment = (WD_ALIGN_PARAGRAPH.LEFT if side < 0.35 else
                                                     WD_ALIGN_PARAGRAPH.RIGHT if side > 0.65 else WD_ALIGN_PARAGRAPH.CENTER)
                except Exception:
                    pass
                last_bottom, row_para = bb[3], None
            text_below = None
        if start:                                   # (a break in a paragraph of its own would leave an empty page after a full one)
            if len(word.element.body) == written:
                _space(word, Pt(1))
            new = word.element.body[written - 1]    # (the last thing of the body is the section)
            next(p for p in word.paragraphs if p._p is new).paragraph_format.page_break_before = True
    word.save(path)
    return path


# --------------------------------------------------------------------------- Excel
def _cell(v):
    """What a cell of the page becomes in Excel: (value, number format). Amounts are numbers, written
    as on the page; codes stay text (tax codes, post codes and phones would lose their zeros or digits)."""
    if v is None:
        return None, "General"
    written = ILLEGAL_CHARACTERS_RE.sub("", str(v)).strip()
    s = written.replace("\n", " ")
    euro, percent = "€" in s, s.endswith("%")
    t = re.sub(r"\s*€\s*|\s*%$", "", s)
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
    if percent:
        return round(val / 100, 10), fmt + "%"
    if not dec:
        val = int(val)
    return val, fmt + ' "€"' if euro else fmt if dec or "," in fmt else "General"


def _layout_rows(page, ink_lines):
    """No ruled tables: rebuild a grid from word positions."""
    words = page.get_text("words")
    if ink_lines:
        hidden = _hidden_rects(page)
        words = [w for w in words if not _inside(fitz.Rect(w[:4]), hidden)]
    items = [(w[0], w[1], w[2], w[3], w[4]) for w in words]
    for l in ink_lines:
        items.append((l["bbox"][0], l["bbox"][1], l["bbox"][2], l["bbox"][3], l["text"]))
    if not items:
        return []
    items.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    rows, cur, cy = [], [], None
    for w in items:
        mid = (w[1] + w[3]) / 2
        if cy is None or abs(mid - cy) <= max(3, (w[3] - w[1]) * 0.45):
            cur.append(w)
            cy = mid if cy is None else (cy + mid) / 2
        else:
            rows.append(cur)
            cur, cy = [w], mid
    if cur:
        rows.append(cur)
    for row in rows:
        row.sort(key=lambda w: w[0])

    def divide(row, starts=()):
        cells = [[row[0]]]
        for w in row[1:]:
            h, gap = max(w[3] - w[1], 4), w[0] - cells[-1][-1][2]
            # (a narrow gap too, where other rows begin a cell)
            if gap > h * 1.2 or gap > h * 0.4 and sum(abs(x - w[0]) < 1.5 for x in starts) > 1:
                cells.append([w])
            else:
                cells[-1].append(w)
        return cells
    starts = [c[0][0] for row in rows for c in divide(row)]
    grid = [[(c[0][0], c[-1][2], " ".join(x[4] for x in c)) for c in divide(row, starts)] for row in rows]
    # the columns, from the rows with more cells: what is over or under a cell, however it is lined
    # up (12,50 under 1.212,50), is in its column
    columns, place = [], {}
    for k in sorted(range(len(grid)), key=lambda k: -len(grid[k])):
        for j, (x0, x1, _) in enumerate(grid[k]):
            over = [c for c in columns if min(x1, c[1]) - max(x0, c[0]) > 0 and c not in [place.get((k, i)) for i in range(j)]]
            c = over[0] if over else None
            if c is None:
                c = [x0, x1]
                columns.append(c)
            elif len(over) == 1 and len(grid[k]) > 1:
                c[0], c[1] = min(c[0], x0), max(c[1], x1)
            place[k, j] = c
        columns.sort()
    out = []
    for k, row in enumerate(grid):
        line = [None] * len(columns)
        for j, (_, _, text) in enumerate(row):
            ci = next(i for i, c in enumerate(columns) if c is place[k, j])
            line[ci] = (line[ci] + " " + text) if line[ci] else text
        out.append(line)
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
        for ri, row in enumerate(rows, start=1):
            for ci, val in enumerate(row, start=1):
                v, fmt = _cell(val)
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
        tables = [it["rows"] for it in items if it["kind"] == "table"]
        for ti, rows in enumerate(tables, start=1):
            ws = wb.create_sheet(f"P{pi + 1} Tabella {ti}"[:31])
            write(ws, rows, header=True)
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
