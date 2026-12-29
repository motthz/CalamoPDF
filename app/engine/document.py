"""PDF editing session: rendering, Word-like text editing, ink (handwriting)
editing, undo/redo and saving."""
import base64
import copy
import io
import difflib
import itertools
import os
import re
import unicodedata
from collections import Counter

import pymupdf as fitz
import numpy as np

from . import fonts as F
from . import handwriting as HW
from . import lift as LIFT
from . import marks as MK
from . import pages as PG
from . import writers as WR
from .handwriting import HandwritingLibrary, PageWritings
from .lexicon import LEXICON, WORD_RE
from .editing import EditingMixin
from .extras import ExtrasMixin
from .graphics import GraphicsMixin, tag_image
from .sync import PDF_LOCK
from .pdftools import PdfToolsMixin
from .ocr import PRINT_BELOW, Learning, prepare_page, read_page, read_region
from .storage import gc

# search expands typographic ligatures ("ﬃ" is found by "ffi")
SEARCH_FLAGS = fitz.TEXT_DEHYPHENATE | fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP
REDACT_KW = dict(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)
try:
    REDACT_KW["text"] = fitz.PDF_REDACT_TEXT_REMOVE
except AttributeError:
    pass


def _hex(color_int):
    return "#%06x" % (color_int & 0xFFFFFF)


def _rgb(hexstr):
    h = hexstr.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _view_matrix(page):
    """Page coordinates (drawing, text extraction) -> displayed coordinates (what the user
    sees and the OCR reads). Built like MuPDF does for rendering, so it is right also on
    pages with /Rotate and a cropbox not at the origin (where page.rotation_matrix is not)."""
    if not page.rotation:
        return fitz.Identity
    try:
        return ~page.transformation_matrix * PG.ctm(page)
    except Exception:
        return page.rotation_matrix


def _unrot(page, rect):
    """Displayed coordinates -> the page's own coordinates, used to draw on it."""
    return fitz.Rect(rect) * ~_view_matrix(page)


def _shown(page, rect):
    """Text extraction / search coordinates -> displayed coordinates."""
    return fitz.Rect(rect) * page.rotation_matrix if page.rotation else fitz.Rect(rect)


def _to_text(page, rect):
    """Displayed coordinates -> the coordinates of text and redactions."""
    return fitz.Rect(rect) * page.derotation_matrix


def text_width(font, text, size):
    """font.text_length, from the advance of each character remembered on the font: the
    same characters come back thousands of times when a whole document is rewritten."""
    adv = getattr(font, "_calamo_adv", None)
    if adv is None:
        adv = font._calamo_adv = {}
    w = 0.0
    for c in text:
        a = adv.get(c)
        if a is None:
            a = adv[c] = font.glyph_advance(ord(c))
        w += a
    return w * size


def _append_words(tw, pos, text, font, size, spaces=False):
    """TextWriter.append without the space characters: each word is placed where it goes
    and the gaps are left empty. Windows fonts draw the space and the no-break space with
    the same glyph, and MuPDF records it as a no-break space: copied or searched, "dopo il"
    would not be "dopo il". Readers put real spaces back from the gaps, but not next to
    Chinese and Japanese characters: spaces=True writes them. Nor after letters joined in one
    sign (\ufb03): that space is written with its word."""
    x, y = pos
    for part in re.split(r"( +)", text) if spaces or not font.has_glyph(32) else re.split(r"((?<![\ufb00-\ufb06]) +)", text):
        if part and (spaces or not part.startswith(" ")):
            tw.append((x, y), part, font=font, fontsize=size)
        x += text_width(font, part, size)
    return x


def _rows(font, line, size, wide):
    """A line of text in the rows it takes in this width: between words, and inside one longer than the row."""
    if text_width(font, line, size) <= wide:
        return [line]
    out, cur = [], ""
    for part in re.findall(r"\s*\S+", line):
        if cur and text_width(font, cur + part, size) > wide:
            out.append(cur)
            cur, part = "", part.lstrip()
        if not cur and text_width(font, part, size) > wide:
            part = part.lstrip()
        for c in part if text_width(font, cur + part, size) > wide else [part]:
            if cur and text_width(font, cur + c, size) > wide:
                out.append(cur)
                cur = ""
            cur += c
    return out + [cur]


# what begins a line of its own under a name: the town with its code, the tax number, how to call
_AT = re.compile(r"\s*\S+\s+(?=\S)")
_IN_DISC = re.compile(r"\s*\d{1,2} +(?=\S)")
# a word cut short, after which a sentence goes on: "difesa dall'avv. | Pasquale Dilena"
_SHORT = re.compile(r"(?:^|[\s'\u2019(])(?i:avv|dott|prof|ing|arch|geom|rag|sigg?|artt?|pagg?|nn?|cfr|es|ill|on|mons)\.(?:(?:ssa|ra|mo|ma)\.?)?$|(?:^|\s)(?:sig|dott|prof)\.(?:ssa|ra)$")
_TO_STREET = re.compile(r"(?i)\s(c\.da|via|viale|piazza|p\.za|corso|largo|contrada|vico)$")
_OF_ADDRESS = re.compile(r"\s*(?:\d{5}\s+[A-ZÀ-Ý][\w'’ ]+\([A-Z]{2}\)|P\.?\s?IVA\b|C\.\s?F\.|Cod\. ?[Ff]isc|Partita IVA|IBAN\b|Codice fiscale|[Tt]el[.:]|PEC[ :]|[Ee]-?mail[ :]|\+\d{1,3}[ \d./-]{6,})")
LIST_MARK = re.compile(r"\s*(?!P\.\s?IVA|C\.\s?F\.|[npv]\.\s+[A-Z]{0,3}\d)(\d{1,3}[.)]|\[\d{1,3}\]|[A-Za-z][.)]|(?:x{0,3}(?:ix|iv|vi{1,3}|i{2,3})|x{2,3})[.)]|[•·▪◦‣●○■▷▶▸►➢➤✓✔❖➔\u2610\u2611\u2612\uf0a7\uf0b7–-])\s")


_CHOICE = re.compile(r"\s(V\W{1,6}F|F\W{1,6}V|[Ss][iì]\W{1,6}[Nn]o|SI\W{1,6}NO|SÌ\W{1,6}NO|[Vv]ero\W{1,6}[Ff]also)\W*$")


def risen(spans):
    """The pieces of a line, the small ones above or below it (m\u00b2, the number of a note) with how far
    ("rise") and how large they are beside the others ("share"), and the height of the line itself."""
    said = [s for s in spans if s["text"].strip()] or spans
    main = max(said, key=lambda s: (round(s["size"], 1), len(s["text"])))
    base, size = main["origin"][1], main["size"]
    out = []
    for s in spans:
        off = base - s["origin"][1]
        out.append(dict(s, rise=off, share=s["size"] / size) if s["size"] < size * (0.98 if abs(off) > size * 0.2 and s["text"].strip().isdigit() else 0.85) and size * 0.08 < abs(off) < size * 0.7 else s)
    return out, base


def _pad(last, s, size):
    """The room before a piece of text (Session._spans_of), if it is after the one it was after."""
    return s["pad"][1] * size / s["size"] if last is not None and last is not s and s.get("pad") and last.get("nth") == s["pad"][0] else 0.0


def _sized(s, override):
    """How large a piece of text is written: a small raised one stays smaller than the rest."""
    return override["size"] * s.get("share", 1) if override.get("size") else s["size"] * override.get("scale", 1)


def _middle(r):
    return (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2


def _letters(text):
    return "".join(c for c in text if not c.isspace() and c not in "-\xad\u2010")


def _redact(page, keep_links=True, **kw):
    """page.apply_redactions(): on a page both turned and with its edges cut PyMuPDF paints the
    boxes in the wrong place, so the page is put straight meanwhile. MuPDF also deletes every
    link the boxes touch: they are set aside, unless what is under them must go for good."""
    links = MK.hide_links(page) if keep_links else None
    doc, rot = page.parent, page.rotation
    theirs = [a[0] for a in page.annot_xrefs() if a[1] == fitz.PDF_ANNOT_REDACT and doc.xref_get_key(a[0], PG.THEIRS)[1] == "true"]
    for x in theirs:
        doc.xref_set_key(x, "Subtype", "/Square")
    if rot:
        page.set_rotation(0)
    try:
        LIFT.steady(page)
        page.apply_redactions(**kw)
    finally:
        for x in theirs:
            doc.xref_set_key(x, "Subtype", "/Redact")
        if rot:
            page.set_rotation(rot)
        if links:
            MK.show_links(page, links)


def clear_text(page, rects):
    """Remove for good the letters under these areas (displayed coordinates): the ones that are
    seen there, even in part. MuPDF alone measures the letters by their font, higher than they
    are, and would take pieces of the lines above and below too."""
    rects = [fitz.Rect(_to_text(page, r)) for r in rects]

    def under():
        out = []
        for b in PG.text(page, "rawdict", fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES)["blocks"]:
            for l in b.get("lines", []):
                dx, dy = l["dir"]
                flat = max(abs(dx), abs(dy)) > 0.999
                for s in l["spans"]:
                    h, last = s["size"], None
                    for c in s["chars"]:
                        box = fitz.Rect(c["bbox"])
                        ink, core = box, fitz.Rect(_middle(box), _middle(box)) + (-0.3, -0.3, 0.3, 0.3)
                        if flat:
                            o, w = c["origin"], box.width if abs(dx) > 0.5 else box.height
                            low, high = -0.22 * h if c["c"] in "gjpqyQ,;()[]{}|@/\\_ç" else -0.02 * h, 0.75 * h
                            # along the line and up from it, whichever way it goes
                            at = lambda x, y: fitz.Point(o[0] + dx * x + dy * y, o[1] + dy * x - dx * y)        # noqa: E731,B023
                            ink = fitz.Rect(at(0, low), at(w, high)).normalize()
                            core = fitz.Rect(at(w * 0.2, 0.08 * h), at(w * 0.8, 0.3 * h)).normalize()
                        both = [ink & r for r in rects]
                        if not any(q.is_valid and q.width > min(ink.width * 0.12, 1) and q.height > min(ink.height * 0.12, 1) for q in both if ink.width > 0):
                            last = None
                            continue
                        if last is not None and flat and not c["c"].isspace():
                            last.include_rect(core)
                        elif not c["c"].isspace():
                            last = core
                            out.append(last)
        return out
    done = under()
    if not done:
        return
    for r in done:
        page.add_redact_annot(r, fill=False)
    _redact(page, keep_links=True, **REDACT_KW)
    if under():                                         # something would not go: at any cost
        for r in rects:
            page.add_redact_annot(r, fill=False)
        _redact(page, keep_links=True, **REDACT_KW)


_BF = re.compile(rb"begin(bfchar|bfrange)(.*?)endbf(?:char|range)", re.S)
# the letters and signs people write, the usual ones first: a font can draw two of them with one glyph
_USUAL = [*range(0x20, 0x7f), *range(0xa1, 0xad), *range(0xae, 0xd0), *range(0xd1, 0x180), 0xd0, 0x192, *range(0x218, 0x21c), 0x2c6, 0x2dc,
          *range(0x384, 0x3cf), *range(0x400, 0x460), *range(0x2012, 0x2027), 0x2030, 0x2032, 0x2033, 0x2039, 0x203a, 0x2044, 0x20ac, 0x2116, 0x2122,
          *range(0x2190, 0x2196), 0x2202, 0x2206, 0x2211, 0x2212, 0x221a, 0x221e, 0x2248, 0x2260, 0x2264, 0x2265, 0x25a0, 0x25a1, 0x25cf]
_KNOWN = set(_USUAL) - {0x37e, 0x387, 0x3bc}


def fonts_of(page):
    return {f[0] for f in page.parent.get_page_fonts(page.number)}


def plain_marks(page, before):
    """Windows fonts draw the hyphen and the invisible one of the end of a line with the same
    glyph (the space and the no-break space, the semicolon and the Greek question mark, too),
    and MuPDF records the wrong one: copied from the PDF "e-mail" would be "email".
    The fonts just added to the page are told the common ones."""
    doc = page.parent
    for f in fonts_of(page) - before:
        kind, val = doc.xref_get_key(f, "ToUnicode") if f else ("null", "")
        if kind != "xref":
            continue
        x = int(val.split()[0])
        data = doc.xref_stream(x) or b""
        try:
            font = fitz.Font(fontbuffer=doc.extract_font(f)[3])
        except Exception:
            continue
        usual = {}
        for c in _USUAL:
            n = font.has_glyph(c)
            if n:
                usual.setdefault(n, b"%04x" % c)

        # its table, glyph by glyph: <glyph> <sign> or <from> <to> <first sign>
        said, wrong = {}, False
        for kind, body in _BF.findall(data):
            q = re.findall(rb"<([0-9a-f]+)>", body, re.I)
            step = 2 if kind == b"bfchar" else 3
            if b"[" in body or len(q) % step:
                said = {}
                break
            for k in range(0, len(q), step):
                a, b = int(q[k], 16), int(q[k + step - 2], 16)
                for n in range(a, b + 1):
                    said[n] = q[k + step - 1] if a == b else b"%04x" % (int(q[k + step - 1], 16) + n - a)
        for n, sign in usual.items():
            if n in said and said[n].lower() != sign and int(said[n], 16) not in _KNOWN:
                said[n], wrong = sign, True
        if not wrong:
            continue
        rows = [b"<%04x> <%s>\n" % q for q in sorted(said.items())]
        table = b"".join(b"%d beginbfchar\n" % len(rows[k:k + 100]) + b"".join(rows[k:k + 100]) + b"endbfchar\n" for k in range(0, len(rows), 100))
        head, tail = re.split(rb"\d+\s+beginbf", data, maxsplit=1)[0], data[data.rindex(b"endcmap"):]
        doc.update_stream(x, head + table + tail)


def _write_upright(page, tw, opacity=-1, pre=None):
    before = fonts_of(page)
    _lay(page, tw, opacity, pre)
    plain_marks(page, before)


def _lay(page, tw, opacity=-1, pre=None):
    """Write a TextWriter filled in displayed coordinates so the text lands exactly there,
    reading horizontally, whatever the page rotation and cropbox.

    write_text puts the text in PDF space with its own matrix (P -> P * tw.ctm), then
    prepends a cropbox shift; we add the matrix that maps all of that back onto the view."""
    try:
        cb, mb = page.cropbox_position, page.mediabox
        delta = page.rect.height - page.rect.width if page.rotation in (90, 270) else 0
        shift = fitz.Identity
        if bool(cb) or mb.y0 != 0 or delta != 0:
            shift = fitz.Matrix(1, 0, 0, 1, cb.x, cb.y + mb.y0 - delta)
        m = ~tw.ctm * ~PG.ctm(page) * ~shift
    except Exception:
        return PG.write_text(tw, page, opacity=opacity)
    if pre is not None:                       # e.g. a watermark turned around its centre
        m = pre * m
    if abs(m.a - 1) + abs(m.b) + abs(m.c) + abs(m.d - 1) + abs(m.e) + abs(m.f) < 1e-6:
        return PG.write_text(tw, page, opacity=opacity)
    PG.write_text(tw, page, matrix=m, opacity=opacity)


def _write_hidden(page, tw):
    before = fonts_of(page)
    _lay_hidden(page, tw)
    plain_marks(page, before)


def _lay_hidden(page, tw):
    """Invisible (searchable) text, placed in displayed coordinates like _write_upright."""
    if not page.rotation and not bool(page.cropbox_position) and page.mediabox.y0 == 0:
        return PG.write_text(tw, page, render_mode=3)
    try:
        cb, mb = page.cropbox_position, page.mediabox
        delta = page.rect.height - page.rect.width if page.rotation in (90, 270) else 0
        shift = fitz.Identity
        if bool(cb) or mb.y0 != 0 or delta != 0:
            shift = fitz.Matrix(1, 0, 0, 1, cb.x, cb.y + mb.y0 - delta)
        PG.write_text(tw, page, matrix=~tw.ctm * ~PG.ctm(page) * ~shift, render_mode=3)
    except Exception:
        pass


def _image_upright(page, rect, png, role="Ink"):
    xref = page.insert_image(_unrot(page, rect), stream=png, overlay=True, rotate=page.rotation)
    tag_image(page.parent, xref, role)
    return xref


def _stack(pngs):
    """Preview of a paragraph: the images of its lines one under the other."""
    from PIL import Image
    imgs = [Image.open(io.BytesIO(p)) if p else None for p in pngs]
    h = max(i.height for i in imgs if i)
    W = max(i.width for i in imgs if i)
    out = Image.new("RGBA", (W, int(h * 1.15) * len(imgs)), (0, 0, 0, 0))
    for k, i in enumerate(imgs):
        if i:
            out.paste(i, (0, int(h * 1.15) * k))
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()


def _apart(b):
    """The parts of a text block: a sentence written over other text is on its own, MuPDF takes
    it for one more line of what is under it."""
    lines = [l for l in b.get("lines", []) if l["spans"]]
    if len(lines) < 2:
        return [b]

    def over(l, m):
        r, q, d = fitz.Rect(l["bbox"]), fitz.Rect(m["bbox"]), l["dir"]
        if d != m["dir"] or abs(d[0] * d[1]) > 1e-3:
            return False
        along, k = ("width", 1) if abs(d[0]) > 0.5 else ("height", 0)
        common = getattr(r & q, along) if not (r & q).is_empty else 0
        size = min(l["spans"][0]["size"], m["spans"][0]["size"])
        return (common > max(2, 0.25 * min(getattr(r, along), getattr(q, along)))
                and abs(l["spans"][0]["origin"][k] - m["spans"][0]["origin"][k]) < size * 0.6
                and "".join(s["text"] for s in l["spans"]).strip() != "".join(s["text"] for s in m["spans"]).strip())    # (written twice: bold)
    groups = [[lines[0]]]
    for l in lines[1:]:
        if "".join(s["text"] for s in l["spans"]).strip() and any(over(l, m) for m in groups[-1]):
            groups.append([l])
        else:
            groups[-1].append(l)
    if len(groups) == 1:
        return [b]
    out = []
    for g in groups:
        r = fitz.Rect(g[0]["bbox"])
        for l in g:
            r |= l["bbox"]
        out.append(dict(b, lines=g, bbox=tuple(r)))
    return out


def _whole_rows(page, blocks):
    """The rows of some amounts beside their names ("VAT 22 %   € 380,39") as a block each: where the words of a row leave
    no space before the amount, MuPDF takes that row, the amount of the one before and the name of the next for a paragraph."""
    if page.rotation:
        return blocks
    flat = lambda b: b.get("type") == 0 and b["lines"] and all(l["dir"][0] > 0.99 and l["spans"] for l in b["lines"])       # noqa: E731
    base = lambda l: l["spans"][0]["origin"][1]                 # noqa: E731
    whole = lambda b, ls: dict(b, lines=ls, bbox=(min(l["bbox"][0] for l in ls), min(l["bbox"][1] for l in ls), max(l["bbox"][2] for l in ls), max(l["bbox"][3] for l in ls)))       # noqa: E731
    out = list(blocks)
    for b in blocks:
        if not flat(b) or not 1 < len(b["lines"]) < 9:
            continue
        first, rest = b["lines"][0], b["lines"][1:]
        size, x0 = first["spans"][0]["size"], min(l["bbox"][0] for l in rest)
        if first["bbox"][0] - x0 < size * 3 or not re.search(r"\d", "".join(s["text"] for s in first["spans"])):
            continue
        near = [o for o in out if o is not b and flat(o) and len(o["lines"]) == 1]
        mate = next((o for o in near if abs(base(o["lines"][0]) - base(first)) < 1 and abs(o["bbox"][0] - x0) < 2 and o["bbox"][2] < first["bbox"][0] - size * 0.3), None)
        if mate is None:
            continue
        rows, gone = [whole(b, [mate["lines"][0], first])], [mate]
        for l in rest:
            if rows and len(rows) > 1 and abs(base(rows[-1]["lines"][-1]) - base(l)) < 1:
                rows[-1] = whole(b, [*rows[-1]["lines"], l])
                continue
            side = next((o for o in near if o is not mate and abs(base(o["lines"][0]) - base(l)) < 1 and o["bbox"][0] > l["bbox"][2] + size * 0.3), None)
            gone += [side] if side else []
            rows.append(whole(b, [l, side["lines"][0]] if side else [l]))
        if len(gone) < 2:                           # (a paragraph after it: it stays one)
            rows = [rows[0], whole(b, rest)]
        k = next(k for k, o in enumerate(out) if o is b)
        out[k:k + 1] = rows
        out = [o for o in out if not any(o is g for g in gone)]
    return out


def _choices(page, blocks):
    """The answers to choose from on a row, each after its circle or its box, are one block: not the first of them with the
    question over them and the others alone."""
    from .looks import drawn_bullets
    if page.rotation:
        return blocks
    rows = {}
    for r, sign in drawn_bullets(page):
        if sign in "○●☐☑☒":
            rows.setdefault(round((r.y0 + r.y1) / 2), []).append(r)
    box = lambda ls: (min(l["bbox"][0] for l in ls), min(l["bbox"][1] for l in ls), max(l["bbox"][2] for l in ls), max(l["bbox"][3] for l in ls))      # noqa: E731
    for y, marks in rows.items():
        on = lambda l: l["dir"][0] > 0.99 and l["bbox"][1] < y < l["bbox"][3]          # noqa: E731,B023
        after = lambda l: on(l) and any(0 < l["bbox"][0] - r.x1 < 9 for r in marks)     # noqa: B023,E731
        part = [k for k, b in enumerate(blocks) if b.get("type") == 0 and any(map(after, b["lines"]))]
        if len(marks) < 2 or len(part) != 2:
            continue
        a, b = (blocks[k] for k in part)
        # (only those: the last row of the first block, all of the second)
        mine = [l for l in a["lines"] if on(l)]
        rest = [l for l in a["lines"] if not on(l)]
        if rest and mine and all(map(after, mine + b["lines"])) and max(l["bbox"][3] for l in rest) < min(l["bbox"][3] for l in mine):
            both = sorted(mine + b["lines"], key=lambda l: l["bbox"][0])
            blocks = [dict(a, lines=rest, bbox=box(rest)) if q is a else dict(b, lines=both, bbox=box(both)) if q is b else q for q in blocks]
    return blocks


def _other_side(page, b):
    """The parts of a text block that are in different places of the page (the number of an invoice
    and the address on the other side: MuPDF puts together what follows in the file)."""
    from .looks import apart, odd, one_line, stretched
    if b.get("type") != 0 or len(b["lines"]) < 2 or any(l["dir"][0] < 0.99 for l in b["lines"]) or page.rotation:
        return [b]
    rows = stretched(b["lines"], lambda l: l["bbox"], lambda row: dict(one_line(row), row=row))
    parts = []
    for g in apart(rows):
        now = []
        for l in g:                                  # a name, and a note in small italics under it
            if now and odd(now[-1], l) and l["bbox"][1] > (now[-1]["bbox"][1] + now[-1]["bbox"][3]) / 2:
                parts.append(now)
                now = []
            now.append(l)
        parts.append(now)
    parts = [[q for l in g for q in l.get("row", [l])] for g in parts]
    out = []
    if len(parts) == 1 and all(len("".join(s["text"] for s in l["spans"]).strip()) == 1 and l["spans"][0]["size"] > 20 for l in b["lines"]):
        parts = [[l] for l in b["lines"]]           # the big first letters of two articles side by side
    if len(parts) == 1 and len(parts[0]) == len(b["lines"]) and parts[0][0]["bbox"][2] < b["lines"][0]["bbox"][0]:
        return [dict(b, lines=parts[0])]            # (the hour on the left, that comes after its words in the file)
    for g in parts if len(parts) > 1 else []:
        r = fitz.Rect(g[0]["bbox"])
        for l in g:
            r |= l["bbox"]
        out.append(dict(b, lines=g, bbox=tuple(r)))
    return out or [b]


def _own_sentences(blocks):
    """Two or three sentences, a line each, far from where the lines of the page end (the notes under a table): they do not go on."""
    rows = [fitz.Rect(l["bbox"]) for b in blocks if b.get("type") == 0 for l in b["lines"]]
    for b in blocks:
        if b.get("type") != 0 or not 1 < len(b["lines"]) < 5 or any(l["dir"][0] < 0.99 or l.get("flows") for l in b["lines"]):
            continue
        said = ["".join(s["text"] for s in l["spans"]).strip() for l in b["lines"]]
        q = fitz.Rect(b["bbox"])
        if max(abs(l["bbox"][0] - q.x0) for l in b["lines"]) > 1 or not all(re.search(r"[.!?][)\u00bb]?$", a) and c[:1].isupper() for a, c in zip(said, said[1:])):
            continue
        beside = [r.x0 for r in rows if r.y0 < q.y1 and r.y1 > q.y0 and r.x0 > q.x1]
        end = min(beside, default=max(r.x1 for r in rows if r.x0 < q.x0 + 60 or r.y1 < q.y0 or r.y0 > q.y1))
        if end - q.x1 > max(80, q.width * 0.25):
            for l in b["lines"][1:]:
                l["item"] = True


def _other_cell(page, b):
    """The parts of a text block that are two cells of a row, one of them with some lines ("2 | In case of fog... and
    disturb the others"): a line of the table is drawn between them. (A row of one line each stays together.)"""
    ls = b.get("lines", []) if b.get("type") == 0 else []
    if not 3 <= len(ls) < 12 or page.rotation or any(l["dir"][0] < 0.99 for l in ls):
        return [b]
    size = lambda l: max(s["size"] for s in l["spans"])        # noqa: E731
    n = next((k for k in range(2, len(ls)) if size(ls[k]) * 1.8 < size(ls[0])), 0)
    if n and all((size(l) * 1.8 < size(ls[0])) == (k >= n) for k, l in enumerate(ls)) and max(l["bbox"][2] for l in ls[:n]) <= min(l["bbox"][0] for l in ls[n:]):
        # the big numbers of some steps, one under the other, and what is written beside the last
        return [dict(b, lines=g, bbox=(min(l["bbox"][0] for l in g), min(l["bbox"][1] for l in g), max(l["bbox"][2] for l in g), max(l["bbox"][3] for l in g)))
                for g in (ls[:n], ls[n:])]
    for own, rest in ((ls[:1], ls[1:]), (ls[:-1], ls[-1:])):
        x0, x1 = max(l["bbox"][2] for l in own), min(l["bbox"][0] for l in rest)
        low, top = max(min(l["bbox"][1] for l in g) for g in (own, rest)), min(max(l["bbox"][3] for l in g) for g in (own, rest))
        two = any(l["bbox"][1] > m["bbox"][3] - (m["bbox"][3] - m["bbox"][1]) * 0.4 for g in (own, rest) for l in g for m in g)
        if two and x1 > x0 and top - low > 3 and any(x0 - 1 < x < x1 + 1 and a < (low + top) / 2 < z for x, a, z in PG.bars(page)):
            return [q for g in (own, rest) for q in _other_cell(page, dict(b, lines=g, bbox=(
                min(l["bbox"][0] for l in g), min(l["bbox"][1] for l in g), max(l["bbox"][2] for l in g), max(l["bbox"][3] for l in g))))]
    return [b]


def _under_a_side(page, b):
    """The parts of a text block that are a paragraph and what is in the first cell of the table under it, near and set in
    from the side: MuPDF gives them together, and the last words of the one would go into the other."""
    ls = b.get("lines", []) if b.get("type") == 0 else []
    if len(ls) < 2 or page.rotation or any(l["dir"][0] < 0.99 for l in ls):
        return [b]
    sides = PG.bars(page)
    for k in range(1, len(ls)):
        p, q = ls[k - 1]["bbox"], ls[k]["bbox"]
        if q[1] < p[3] - (p[3] - p[1]) * 0.35:
            continue
        own = [(x, a) for x, a, z in sides if p[3] - (p[3] - p[1]) * 0.35 < a < q[1] + (q[3] - q[1]) * 0.35 and z > q[3] - 1]
        own = [(x, a) for x, a in own if not any(abs(x - o) < 1.5 and s < (p[1] + p[3]) / 2 < e for o, s, e in sides)]         # (none of its sides goes on beside the words over it)
        if any(x < q[0] + 1 < q[2] < y and abs(a - o) < 1 and any(r.x0 < x + 3 and r.x1 > y - 3 and abs(r.y0 - a) < 2 for r in map(fitz.Rect, (d["rect"] for d in PG.seen(page))))
               for x, a in own for y, o in own):
            box = lambda g: (min(l["bbox"][0] for l in g), min(l["bbox"][1] for l in g), max(l["bbox"][2] for l in g), max(l["bbox"][3] for l in g))        # noqa: E731
            return [dict(b, lines=ls[:k], bbox=box(ls[:k])), *_under_a_side(page, dict(b, lines=ls[k:], bbox=box(ls[k:])))]
    return [b]


def _other_box(page, b):
    """The parts of a text block that are one in a coloured square and one beside it (the number of a day, and what is done
    on it): together only because one follows the other in the file."""
    ls = b.get("lines", []) if b.get("type") == 0 else []
    if not 1 < len(ls) < 12 or page.rotation or any(l["dir"][0] < 0.99 for l in ls):
        return [b]
    if max(l["bbox"][3] for l in ls) - min(l["bbox"][3] for l in ls) < 2:
        # the cells of a row: but what is written in cards side by side, with a space between them, is of each card
        cards = sorted({tuple(round(v, 1) for v in r) for r in (_shown(page, d["rect"]) for d in PG.seen(page))
                        if r.width > 60 and r.height > 2.5 * (ls[0]["bbox"][3] - ls[0]["bbox"][1]) and r.width < page.rect.width * 0.5})
        its = [next((r for r in cards if r[0] - 1 < l["bbox"][0] and l["bbox"][2] < r[2] + 1 and r[1] < (l["bbox"][1] + l["bbox"][3]) / 2 < r[3]), None) for l in ls]
        if None in its or any(p != q and p[2] + 3 > q[0] and q[2] + 3 > p[0] for p in its for q in its):
            return [b]
        return [dict(b, lines=g, bbox=(min(l["bbox"][0] for l in g), min(l["bbox"][1] for l in g), max(l["bbox"][2] for l in g), max(l["bbox"][3] for l in g)))
                for g in ([l for l, r in zip(ls, its) if r == c] for c in dict.fromkeys(its))]
    x0, x1 = min(l["bbox"][0] for l in ls), max(l["bbox"][2] for l in ls)
    for d in PG.seen(page):
        r = _shown(page, d["rect"])
        if not d.get("fill") or min(d["fill"]) > 0.985 or not 24 < r.width < 120 or not 24 < r.height < 120 or x0 < r.x0 - 1 or x1 < r.x1:
            continue
        own = [fitz.Point(_middle(fitz.Rect(l["bbox"]))) in r and l["bbox"][2] < r.x1 + 1 for l in ls]
        if any(own) and not all(own) and all(o or l["bbox"][0] > r.x1 - 1 for o, l in zip(own, ls)):
            return [dict(b, lines=g, bbox=(min(l["bbox"][0] for l in g), min(l["bbox"][1] for l in g), max(l["bbox"][2] for l in g), max(l["bbox"][3] for l in g)))
                    for g in ([l for o, l in zip(own, ls) if o], [l for o, l in zip(own, ls) if not o])]
    return [b]


def _overlap(a, b):
    """Share of box a covered by box b."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = max((a[2] - a[0]) * (a[3] - a[1]), 1e-6)
    return ix * iy / area


def _norm(t):
    return "".join(c for c in t.lower() if c.isalnum() or c == " ").strip()


LIGATURES = {"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl"}
_SIGNS = {"'": "['\u2019\u2018]", '"': '["\u201c\u201d\u201e]', " ": "[ \xa0]", "-": "[-\xad\u2010\u2011]"}
# a word pasted from another document may have letters joined in one sign, spaces that do not break
_PASTED = str.maketrans({**LIGATURES, "\xa0": " ", "\u202f": " ", "\u2009": " ", "\xad": None, "\u200b": None})

_JOINED = {"ffi": "ffi|\ufb03|f\ufb01|\ufb00i", "ffl": "ffl|\ufb04|f\ufb02|\ufb00l", "ff": "ff|\ufb00", "fi": "fi|\ufb01", "fl": "fl|\ufb02"}


def typed(term):
    """A term as it is typed, to be found as programs write it: capitals or not, with the
    apostrophe of a book, with "fi" as one sign. A compiled expression."""
    term = term.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.compile("".join(f"(?:{_JOINED[t.lower()]})" if t.lower() in _JOINED else _SIGNS.get(t, re.escape(t))
                              for t in re.findall(r"(?i)ffi|ffl|ff|fi|fl|(?s:.)", term)), re.I)


def in_its_place(found, term, repl):
    """The new text with the capitals and the apostrophes of the one it takes the place of."""
    if not repl:
        return repl
    if found != term and term == term.lower():
        letters = [c for c in found if c.isalpha()]
        if len(letters) > 1 and all(c.isupper() for c in letters):
            repl = repl.upper()
        elif found[:1].isupper():
            repl = repl[:1].upper() + repl[1:]
    return repl.replace("'", "\u2019") if "\u2019" in found and "\u2019" not in term else repl


def _find_in_line(line, term):
    """Where a term appears in a read line: exact matches, and - since handwriting readings
    contain mistakes - words that are almost the same ("Rassi" finds "Rossi").
    Returns [(bbox, fuzzy)] with the box of the matching words."""
    words = [w for w in line.get("words") or [] if w.get("text")]
    toks = line["text"].split()
    if [w["text"] for w in words] != toks:
        # the text was corrected: spread its words over the line by their length
        x0, y0, x1, y1 = line["bbox"]
        total, pos, words = max(len(line["text"]), 1), 0, []
        for t in toks:
            a = line["text"].index(t, pos)
            pos = a + len(t)
            words.append({"text": t, "bbox": [x0 + (x1 - x0) * a / total, y0, x0 + (x1 - x0) * pos / total, y1]})
    q = _norm(term)
    if not q:
        return []
    n = max(1, len(q.split()))
    out = []
    for k in range(len(words)):
        span = words[k:k + n]
        if len(span) < n and k:
            break
        text = _norm(" ".join(w["text"] for w in span))
        bbox = [min(w["bbox"][0] for w in span), min(w["bbox"][1] for w in span),
                max(w["bbox"][2] for w in span), max(w["bbox"][3] for w in span)]
        if q in text:
            out.append((bbox, False))
        elif len(q) >= 4 and abs(len(text) - len(q)) <= max(2, len(q) // 3):
            # OCR look-alikes cost less (see Lexicon.distance)
            if LEXICON.distance(text, q) <= max(1.0, len(q) * 0.25):
                out.append((bbox, True))
    return out


_SIDS = itertools.count(1)


class NoRoom(RuntimeError):
    """A text longer than its place (Session.edit_block)."""


def _file_time(path):
    """When a file was written and how long it is, None if it is not there."""
    try:
        st = os.stat(path)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


class Session(EditingMixin, ExtrasMixin, GraphicsMixin, PdfToolsMixin):
    MAX_UNDO = 40
    MAX_UNDO_BYTES = 400 * 1024 * 1024

    def __init__(self):
        self.lock = PDF_LOCK          # shared by all documents: see sync.py
        self.sid = next(_SIDS)        # never used again, not even after the document is closed
        self.doc = None
        self.path = None
        self.dirty = False
        self.undo_stack, self.redo_stack = [], []
        self.ink = {}            # page index -> [ink line]
        self.hands = {}          # page index -> PageWritings: the people / typefaces of each page
        self.ignored = {}        # page index -> [rect]: "this is not writing", said by the user
        self.learning = Learning()
        self.resolver = None
        self.lost = []           # pages of a damaged file that could not be read
        self.repaired = False    # the file was damaged: MuPDF rebuilt it in memory
        self.title = None        # name of a document not saved yet (converted, translated...)
        self.version = 0         # bumps on every change, per page versions below
        self.page_versions = {}
        self.doc_gen = 0         # bumps when another document takes the place of this one
                                 # (open, undo of a whole document), not when saving reloads it

    # ------------------------------------------------------------------ lifecycle
    def open(self, path, password=None):
        with self.lock:
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except FileNotFoundError:
                raise RuntimeError(f"Il file “{os.path.basename(path)}” non c'è più: è stato spostato o eliminato.")
            except PermissionError:
                raise RuntimeError(f"Non ho il permesso di leggere “{os.path.basename(path)}”.")
            try:
                doc = fitz.open(stream=data, filetype="pdf")
                if not doc.is_pdf or (not doc.needs_pass and not len(doc)):
                    raise ValueError("no pages")
            except Exception:
                raise RuntimeError(f"“{os.path.basename(path)}” non è un PDF valido o è troppo danneggiato. "
                                   "Puoi provare con Strumenti → Ripara PDF.")
            if doc.needs_pass:
                if not password:
                    raise RuntimeError("PASSWORD_REQUIRED")
                self._auth = doc.authenticate(password)
                if not self._auth:
                    raise RuntimeError("PASSWORD_WRONG")
                self._perm = doc.permissions
            else:
                password = None                 # not needed: the file is not protected
            self.repaired = bool(doc.is_repaired)
            doc, self.lost = PG.settle(doc), []
            if self.repaired:
                doc, self.lost = PG.mend(doc)
                password = None if self.lost else password    # (a new document, without it)
            self.doc, self.path = doc, path
            self._written = _file_time(path)
            self._password = password
            self.dirty = False
            self.undo_stack, self.redo_stack = [], []
            self.ink, self.page_versions, self.hands = {}, {}, {}
            self._to_learn = set()
            self.ignored = {}
            self.resolver = F.FontResolver(doc)
            self.version += 1
            self.doc_gen += 1
            return self.info()

    def open_bytes(self, data, title):
        """A document made in Calamo (converted, merged, translated): not on disk yet."""
        with self.lock:
            doc = PG.settle(fitz.open(stream=data, filetype="pdf"))
            self.doc, self.path, self.title, self._password = doc, None, title, None
            self.dirty = True
            self.undo_stack, self.redo_stack = [], []
            self.ink, self.page_versions, self.hands = {}, {}, {}
            self._to_learn = set()
            self.ignored = {}
            self.resolver = F.FontResolver(doc)
            self.version += 1
            self.doc_gen += 1
            return self.info()

    def new_blank(self):
        with self.lock:
            doc = fitz.open()
            doc.new_page(width=595, height=842)
            self.doc, self.path = doc, None
            self.dirty = True
            self.undo_stack, self.redo_stack = [], []
            self.ink, self.page_versions, self.hands = {}, {}, {}
            self._to_learn = set()
            self.ignored = {}
            self.resolver = F.FontResolver(doc)
            self.version += 1
            self.doc_gen += 1
            return self.info()

    def info(self):
        pages = [{"w": p.rect.width, "h": p.rect.height, "v": self.page_versions.get(i, 0)}
                 for i, p in enumerate(self.doc)]
        return {"sid": self.sid, "path": self.path, "name": os.path.basename(self.path) if self.path else (self.title or "Senza titolo.pdf"),
                "pages": pages, "dirty": self.dirty, "canUndo": bool(self.undo_stack),
                "canRedo": bool(self.redo_stack), "analyzed": sorted(self.ink.keys()),
                "protected": bool(getattr(self, "_password", None)), "forms": bool(self.doc.is_form_pdf),
                "repaired": self.repaired, "lost": [i + 1 for i in self.lost]}

    def _crypt(self):
        """How to save the document so that it stays protected as it was opened."""
        if not getattr(self, "_password", None):
            return {}
        import secrets
        owner = self._password if getattr(self, "_auth", 0) & 4 else secrets.token_hex(16)
        return dict(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=self._password, owner_pw=owner,
                    permissions=getattr(self, "_perm", -1))

    def save(self, path=None):
        with self.lock:
            target = path or self.path
            if not target:
                raise RuntimeError("Nessun percorso di salvataggio.")
            if not self.dirty and self.path and os.path.exists(self.path) and \
                    os.path.normcase(os.path.abspath(target)) == os.path.normcase(os.path.abspath(self.path)):
                return self.info()                  # nothing changed: the file (and its signatures) stays as it is
            tmp = target + ".calamo-tmp"
            # a document opened with its password stays protected by it, with the same limits
            # (the document in memory is no longer encrypted after an undo: protect it again)
            try:
                self.doc.save(tmp, garbage=gc(self.doc, 3), deflate=True, clean=False, **self._crypt())
                os.replace(tmp, target)
            except Exception:
                try:                                # no half-written file left next to it
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            # saving compacts the document in memory and renumbers its objects; PyMuPDF's
            # record of the fonts already written then points at the wrong objects, and text
            # written after the save would be unreadable when copied or searched. Go on from
            # the saved file instead.
            self._reload(target)
            self.path = target
            self._written = _file_time(target)
            self.repaired = False
            self.dirty = False
            return self.info()

    def changed_outside(self):
        """Someone else wrote the file since it was opened or saved here."""
        now = _file_time(self.path) if self.path else None
        return now is not None and now != getattr(self, "_written", now)

    def _reload(self, path):
        with open(path, "rb") as f:
            doc = fitz.open(stream=f.read(), filetype="pdf")
        if doc.needs_pass and not doc.authenticate(getattr(self, "_password", None) or ""):
            return                                  # keep working on the document in memory
        self.doc = doc
        self.resolver = F.FontResolver(doc)

    # ------------------------------------------------------------------ undo
    def _snapshot(self, page=None):
        """What undo needs to go back. An edit on one page saves only that page (fast and
        small even on big documents); page operations, forms and links save everything."""
        # the writings are copied: the page goes on changing them (letters learned, marked)
        if page is not None and self._page_only_ok(page):
            one = fitz.open()
            PG.insert(one, self.doc, from_page=page, to_page=page, links=False, annots=True)
            return ("page", page, one.tobytes(garbage=1, deflate=True), copy.deepcopy(self.ink.get(page)),
                    copy.deepcopy(self.hands.get(page)), self.page_versions.get(page, 0),
                    copy.deepcopy(self.ignored.get(page)))
        return ("doc", self.doc.tobytes(), copy.deepcopy(self.ink), dict(self.page_versions),
                copy.deepcopy(self.hands), copy.deepcopy(self.ignored),
                set(self.__dict__.get("_to_learn", ())))

    def _page_only_ok(self, page):
        try:
            p = self.doc[page]
            # bookmarks are fine: they are put back after the page (see _restore); links from
            # other pages to this one are not (deleting the page deletes them)
            return len(self.doc) > 1 and not self.doc.is_form_pdf and p.first_link is None \
                and page not in self._link_targets()
        except Exception:
            return False

    def _link_targets(self):
        """Pages that links on other pages go to; remembered until the next change."""
        doc = self.doc
        key = (id(doc), self.doc_gen, self.version, len(doc))
        hit = self.__dict__.get("_links_seen")
        if hit and hit[0] == key:
            return hit[1]
        out = set()
        for i in range(len(doc)):
            # read from the page object, without loading pages that have no annotations
            if doc.xref_get_key(doc.page_xref(i), "Annots")[0] == "null":
                continue
            for l in doc[i].get_links():
                t = l.get("page")
                if isinstance(t, int) and t >= 0 and t != i:
                    out.add(t)
        self._links_seen = (key, out)
        return out

    def _checkpoint(self, page=None):
        turned = self.__dict__.get("_seen")            # (see _on_table: kept as it is seen)
        if turned:
            p = self.doc[turned[0]]
            now = p.rotation
            p.set_rotation(turned[1])
        self.undo_stack.append(self._snapshot(page))
        if turned:
            p.set_rotation(now)
        if len(self.undo_stack) > self.MAX_UNDO:
            self.undo_stack.pop(0)
        self.redo_stack.clear()
        # a copy of a big scan for every step would fill the memory: the oldest steps go
        # once the copies weigh too much (the last one always stays)
        while len(self.undo_stack) > 1 and sum(self._snap_size(x) for x in self.undo_stack) > self.MAX_UNDO_BYTES:
            self.undo_stack.pop(0)

    def undo_mark(self):
        """Where undo is now, before an operation that could fail (see undo_failed)."""
        return self.doc, list(self.undo_stack), list(self.redo_stack), self.dirty

    def undo_failed(self, mark):
        """An operation stopped with an error: the document goes back to how it was, also
        when it had been changed in part, and undo has no step that undoes nothing."""
        doc, undo, redo, dirty = mark
        known = {id(x) for x in undo}
        new = [x for x in self.undo_stack if id(x) not in known]
        if self.doc is not doc or not new:
            return
        self.undo_stack[:] = undo + new[:1]
        self._restore(self.undo_stack, [])
        self.redo_stack[:] = redo
        self.dirty = dirty

    @staticmethod
    def _snap_size(snap):
        return len(snap[1]) if snap[0] == "doc" else len(snap[2])

    def _touch(self, *pages):
        self.dirty = True
        self.version += 1
        for p in pages:
            self.page_versions[p] = self.page_versions.get(p, 0) + 1

    def _restore(self, src, dst):
        if not src:
            return self.info()
        snap = src.pop()
        if snap[0] == "page":
            _, i, data, ink, hands, ver, ignored = snap
            dst.append(self._snapshot(i))
            one = fitz.open(stream=data, filetype="pdf")
            toc = PG.read_toc(self.doc)     # deleting the page would drop its bookmarks
            self.doc.delete_page(i)
            PG.insert(self.doc, one, start_at=i, links=False, annots=True)
            if toc:
                PG.write_toc(self.doc, toc)
            for store, value in ((self.ink, ink), (self.hands, hands), (self.ignored, ignored)):
                if value is None:
                    store.pop(i, None)
                else:
                    store[i] = value
            self.page_versions[i] = max(ver, self.page_versions.get(i, 0)) + 1
            if self.ink.get(i):
                self.__dict__.setdefault("_to_learn", set()).add(i)       # learned when needed
        else:
            dst.append(self._snapshot())
            _, data, ink, versions, self.hands, self.ignored, self._to_learn = snap
            self.doc = fitz.open(stream=data, filetype="pdf")
            self.doc_gen += 1
            self.resolver = F.FontResolver(self.doc)
            self.ink = ink
            # every page gets a new version so the UI re-renders it
            self.page_versions = {i: max(versions.get(i, 0), self.page_versions.get(i, 0)) + 1
                                  for i in range(len(self.doc))}
        self.dirty = True
        self.version += 1
        return self.info()

    def undo(self):
        with self.lock:
            return self._restore(self.undo_stack, self.redo_stack)

    def redo(self):
        with self.lock:
            return self._restore(self.redo_stack, self.undo_stack)

    # ------------------------------------------------------------------ rendering
    def render(self, index, scale, fmt="png"):
        mime, data = self.render_bytes(index, scale, fmt)
        return "data:%s;base64,%s" % (mime, base64.b64encode(data).decode("ascii"))

    def render_bytes(self, index, scale, fmt="png"):
        """(mime type, image bytes) of a page."""
        with self.lock:
            page = self.doc[index]
            if fmt == "auto":
                # a scan or a photo travels as JPEG (a fifth of the PNG); text and drawings
                # stay PNG, sharp at every zoom
                fmt = "jpeg" if self._is_scan(page) else "png"
            # at most ~12 megapixels a page: a huge zoom would otherwise send images of tens
            # of megabytes to the window, which then stutters or runs out of memory
            r = page.rect
            scale = min(float(scale), (12e6 / max(r.width * r.height, 1)) ** 0.5)
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, annots=True)
            data = pix.tobytes("jpeg", jpg_quality=88) if fmt == "jpeg" else pix.tobytes("png")
            return ("image/jpeg" if fmt == "jpeg" else "image/png"), data

    def _background(self, page, rect):
        """Median paper colour in a ring just outside rect."""
        ring = fitz.Rect(rect.x0 - 4, rect.y0 - 4, rect.x1 + 4, rect.y1 + 4) & page.rect
        pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), clip=ring, alpha=False)
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        if a.size == 0:
            return (1, 1, 1)
        edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
        lum = edge.mean(axis=1)
        light = edge[lum >= np.percentile(lum, 40)]
        c = np.median(light if len(light) else edge, axis=0) / 255.0
        return tuple(float(v) for v in c)

    def _cover_letters(self, page, rect, zoom=3.0):
        """Remove only the letters inside rect: the paper under them is rebuilt from what
        surrounds them, so a highlighter, the borders of a table, the rules of a notebook
        and the shading of a scan go on as before. False when there were no letters."""
        rect = fitz.Rect(rect) & page.rect
        if rect.is_empty:
            return False
        m = max(rect.height * 1.5, 14)
        ctx = fitz.Rect(rect.x0 - 2 * m, rect.y0 - m, rect.x1 + 2 * m, rect.y1 + m) & page.rect
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=ctx, alpha=False)
        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        # the rendered pixels start at a whole pixel: work from where they really are
        ox, oy = pix.x / zoom, pix.y / zoom
        x0, y0 = int((rect.x0 - ox) * zoom), int((rect.y0 - oy) * zoom)
        x1, y1 = int(round((rect.x1 - ox) * zoom)), int(round((rect.y1 - oy) * zoom))
        x0, y0 = max(x0, 0), max(y0, 0)
        x1, y1 = min(x1, rgb.shape[1]), min(y1, rgb.shape[0])
        if x1 - x0 < 2 or y1 - y0 < 2:
            return False
        from .letters import erase_letters
        patch, n, (x0, y0, x1, y1) = erase_letters(rgb, (x0, y0, x1, y1), max(rect.height / 1.28, 9.0) * zoom)
        if patch is None:
            return False
        from PIL import Image
        buf = io.BytesIO()
        img = Image.fromarray(patch, "RGB")
        # twice the pixels: drawing it back on the page then hardly softens anything
        img.resize((img.width * 2, img.height * 2), Image.BICUBIC).save(buf, "PNG")
        target = fitz.Rect(ox + x0 / zoom, oy + y0 / zoom, ox + x1 / zoom, oy + y1 / zoom)
        xref = page.insert_image(_unrot(page, target), stream=buf.getvalue(), rotate=page.rotation, overlay=True)
        tag_image(self.doc, xref, "Cover")
        return True

    def _cell_right(self, page, r, zoom=2.0):
        """Right border of the table cell holding the line r (displayed coordinates), or
        None: rewritten text must stay inside its cell."""
        h = r.height
        ctx = fitz.Rect(r.x0, r.y0 - h, page.rect.x1, r.y1 + h) & page.rect
        if ctx.is_empty:
            return None
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=ctx, alpha=False)
        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        from .letters import cell_right
        row = (int((r.y0 - ctx.y0) * zoom), int((r.y1 - ctx.y0) * zoom))
        x = cell_right(rgb, row, int((r.x1 - ctx.x0) * zoom) - 2, h / 1.28 * zoom)
        return ctx.x0 + x / zoom if x is not None else None

    def _border_below(self, page, x0, x1, y0, y1, zoom=2.0):
        """A horizontal table border between y0 and y1 (displayed coordinates)."""
        r = fitz.Rect(x0, y0, x1, y1) & page.rect
        if r.is_empty or r.width < 8:
            return False
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=r, alpha=False)
        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        from .letters import analyse
        letters, vert, horiz, ink = analyse(rgb, (y1 - y0) / 3 * zoom)
        return bool(horiz.any())

    def _cover(self, page, rect, zoom=3.0):
        """Hide what is inside rect (displayed coordinates) by rebuilding the paper around
        it: every row continues the colour found left and right of the area, so ruled
        lines, shading and the grain of a scan go on under the removed writing. A plain
        white page simply gets a white rectangle."""
        rect = fitz.Rect(rect) & page.rect
        if rect.is_empty:
            return
        m = max(4.0, min(rect.height * 0.8, 14.0))
        ring = fitz.Rect(rect.x0 - m, rect.y0, rect.x1 + m, rect.y1) & page.rect
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=ring, alpha=False)
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        H, W = a.shape[:2]
        lx = int(round((rect.x0 - ring.x0) * zoom))
        rx = int(round((rect.x1 - ring.x0) * zoom))
        bw = max(int(m * zoom * 0.8), 3)
        left = a[:, max(lx - bw, 0):lx].astype(np.float32)
        right = a[:, rx:min(rx + bw, W)].astype(np.float32)
        sides = [x for x in (left, right) if x.shape[1] >= 2]
        if H < 2 or not sides:
            page.draw_rect(_unrot(page, rect), color=None, fill=self._background(page, rect), overlay=True)
            return
        border = np.concatenate(sides, axis=1)
        if float(border.std()) < 1.5:                    # flat paper (a digital page)
            c = tuple(float(v) / 255 for v in np.median(border.reshape(-1, 3), axis=0))
            page.draw_rect(_unrot(page, rect), color=None, fill=c, overlay=True)
            return
        # each side's colour per row; a word touching the area is sparse in a row, the median ignores it
        cols = [np.median(x, axis=1) for x in sides]
        # rows hit by neighbouring writing are much darker than the paper: use the lighter side
        if len(cols) == 2:
            lum = [c.mean(axis=1) for c in cols]
            gap = lum[0] - lum[1]
            cols = [np.where((gap < -40)[:, None], cols[1], cols[0]), np.where((gap > 40)[:, None], cols[0], cols[1])]
        w = rx - lx
        t = np.linspace(0, 1, max(w, 1))[None, :, None]
        fill = cols[0][:, None, :] * (1 - t) + cols[-1][:, None, :] * t
        # the grain of the paper: small deviations of the border pixels, reused at random
        dev = border - np.median(border, axis=1, keepdims=True)
        dev = dev[(np.abs(dev).max(axis=2) < 14)]
        if len(dev):
            rng = np.random.default_rng(0)
            fill = fill + dev[rng.integers(0, len(dev), size=fill.shape[:2])]
        patch = np.clip(fill, 0, 255).astype(np.uint8)
        from PIL import Image
        buf = io.BytesIO()
        Image.fromarray(patch).save(buf, "JPEG", quality=92)
        target = fitz.Rect(ring.x0 + lx / zoom, ring.y0, ring.x0 + rx / zoom, ring.y1)
        xref = page.insert_image(_unrot(page, target), stream=buf.getvalue(), rotate=page.rotation, overlay=True)
        tag_image(self.doc, xref, "Cover")

    # ------------------------------------------------------------------ text model
    TEXT_FLAGS = fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_MEDIABOX_CLIP

    @staticmethod
    def _line_list(b, page):
        """Lines of a block in displayed coordinates. Only text that reads horizontally
        on screen is editable in place (on a rotated page that is rotated text)."""
        upright = fitz.Point(1, 0) * fitz.Matrix(-page.rotation)
        lines = []
        for l in b["lines"]:
            d = l.get("dir", (1, 0))
            if d[0] * upright.x + d[1] * upright.y < 0.99:
                return []
            # invisible text (the OCR layer of scanners, or of print rewritten by Calamo) is
            # not something the user sees, so it is not offered for editing
            # the space and the no-break space are one glyph in the fonts of Windows, and come out
            # as the second: a line would be a single word that never wraps
            spans = [dict(s, origin=tuple(fitz.Point(s["origin"]) * page.rotation_matrix), text=s["text"].replace("\xa0", " ").replace("\xad", "-"))
                     for s in l["spans"] if s["text"] and s.get("alpha", 255) > 0]
            if spans:
                box = _shown(page, l["bbox"])
                lines.append({"bbox": box, "spans": spans, "text": "".join(s["text"] for s in spans), "parts": [_shown(page, q) for q in l.get("pieces") or [l.get("whole", l["bbox"])]],
                              "slope": fitz.Point(d) * fitz.Matrix(page.rotation), "flows": l.get("flows", False), "item": l.get("item", False)})
        return Session._rows(lines, _shown(page, b["bbox"]))

    @staticmethod
    def _rows(lines, box):
        """A justified row with wide gaps comes from MuPDF as many lines, a word each: it is
        one again, with its spaces. The cells of a table row stay apart."""
        if len(lines) < 3:
            return lines
        rows = []
        for l in lines:
            y, size = l["spans"][0]["origin"][1], l["spans"][0]["size"]
            if rows and abs(rows[-1][-1]["spans"][0]["origin"][1] - y) < size * 0.1 and l["bbox"].x0 > rows[-1][-1]["bbox"].x1 - 1:
                rows[-1].append(l)
            else:
                rows.append([l])
        if len(rows) < 2:
            return lines
        out = []
        for row in rows:
            size = row[0]["spans"][0]["size"]
            gaps = [b["bbox"].x0 - a["bbox"].x1 for a, b in zip(row, row[1:])]
            if not gaps or any(l["item"] for l in row[1:]) or max(gaps) > size * (4 if len(gaps) > 2 else 2) or max(gaps) - min(gaps) > size * 0.4 \
                    or row[0]["bbox"].x0 > box.x0 + size * 4 or row[-1]["bbox"].x1 < box.x1 - 1.5:
                out += row
                continue
            spans = []
            for k, l in enumerate(row):
                spans += l["spans"]
                if l["text"].endswith(" ") and k < len(row) - 1 and row[k + 1]["text"].startswith(" "):
                    spans[-1] = dict(spans[-1], text=spans[-1]["text"].rstrip(" "), own=spans[-1]["text"])
                elif k < len(row) - 1 and not l["text"].endswith(" ") and not row[k + 1]["text"].startswith(" "):
                    spans[-1] = dict(spans[-1], text=spans[-1]["text"] + " ", own=spans[-1]["text"])
            out.append({"bbox": row[0]["bbox"] | row[-1]["bbox"], "spans": spans, "text": "".join(s["text"] for s in spans),
                        "parts": [l["bbox"] for l in row], "slope": row[0].get("slope"), "flows": row[-1]["flows"], "item": row[0].get("item", False)})
        return out

    @staticmethod
    def _items(page, blocks):
        """Mark ("item") the lines that begin on their own though they look like the end of a sentence:
        those after a dot drawn on the page, and the lines of some code in a text."""
        from .looks import cut_word, drawn_bullets, even, lined
        some = [b for b in blocks if b.get("type") == 0 and len(b["lines"]) > 1 and all(l["dir"][0] > 0.99 for l in b["lines"])]
        if not some or page.rotation:
            return
        typed = lambda b: all(even(s) for l in b["lines"] for s in l["spans"] if s["text"].strip())       # noqa: E731
        count = lambda bs: sum(len(b["lines"]) for b in bs)                                              # noqa: E731
        code = [b for b in some if typed(b)]
        if code and count(code) * 5 < 3 * count(b for b in blocks if b.get("type") == 0):
            for b in code:
                for l in b["lines"][1:]:
                    l["item"] = True
        dots = [r for r, _ in drawn_bullets(page)]
        for b in some if dots else ():
            for l in b["lines"]:
                # the spaces that a browser writes inside a box to tick are not of the words after it
                n = next((n for n, s in enumerate(l["spans"]) if s["text"].strip()), 0)
                if n and any(r.width > 5.5 and r.x0 - 1 < l["bbox"][0] < r.x1 < l["spans"][n]["bbox"][0] and l["bbox"][1] < (r.y0 + r.y1) / 2 < l["bbox"][3] for r in dots):
                    l["whole"], l["spans"] = l["bbox"], l["spans"][n:]             # (they go away with it)
                    l["bbox"] = (l["spans"][0]["bbox"][0], *l["bbox"][1:])
                q = l["bbox"]
                high = q[3] - q[1]
                if any(0 < q[0] - r.x1 < high * 1.6 and q[1] + high * 0.2 < (r.y0 + r.y1) / 2 < q[3] - high * 0.1 for r in dots):
                    l["item"] = True
        # a few short lines where the text of the page goes much further to the right were ended by hand
        for b in some:                              # (and a line to sign on is a line)
            for k, l in enumerate(b["lines"]):
                if re.fullmatch(r"[\s_]{6,}", "".join(s["text"] for s in l["spans"])):
                    for m in b["lines"][max(k, 1):k + 2]:
                        m["item"] = True
        # a line drawn under each, wider than they are: a list (of what a dish is made of), unless they fill it
        rules = lined(page) if any(len(b["lines"]) > 2 for b in some) else []
        for b in some if len(rules) > 2 else ():
            under = []
            for l, m in zip(b["lines"], b["lines"][1:]):
                q, say = l["bbox"], "".join(s["text"] for s in m["spans"]).split()
                word = (m["bbox"][2] - m["bbox"][0]) * (len(say[0]) + 1) / max(sum(len(w) + 1 for w in say), 1) if say else 0
                under.append(next((r for r in rules if abs(r.x0 - q[0]) < 12 and q[2] + word < r.x1 and q[1] + (q[3] - q[1]) * 0.8 < r.y0 < m["bbox"][1] + (m["bbox"][3] - m["bbox"][1]) * 0.3), None))
            for m, r in zip(b["lines"][1:], under):
                if r and sum(o is not None and abs(o.x1 - r.x1) < 1 for o in under) > 1:
                    m["item"] = True
        texts = [b for b in blocks if b.get("type") == 0 and b["lines"] and b["lines"][0]["dir"][0] > 0.99]
        # what some names on the left are about, a line each
        names = [t["bbox"] for t in texts if len(t["lines"]) == 1]
        for b in some:
            q = b["bbox"]
            named = [any(n[2] < q[0] - 2 and q[0] - n[2] < 120 and n[2] - n[0] < (q[2] - q[0]) * 0.6 and abs(n[3] - l["bbox"][3]) < 1.5 and l["bbox"][0] < q[0] + 2 for n in names) for l in b["lines"]]
            if named[0]:
                for l, own in zip(b["lines"][1:], named[1:]):
                    if own:
                        l["item"] = True
        pictures = None
        for b in some:
            q, say = b["bbox"], ["".join(s["text"] for s in l["spans"]).strip() for l in b["lines"]]
            if len(say) > 24 or any(cut_word(x, y) for x, y in zip(say, say[1:])):
                continue
            # who a letter is for, on the right, or what is written in the middle of its top: far from as wide as what is under it
            around = [t["bbox"] for t in texts if t is not b and len(t["lines"]) > 1 and t["bbox"][2] - t["bbox"][0] > 25 * b["lines"][0]["spans"][0]["size"] and t["bbox"][0] < q[0] + 2 and t["bbox"][2] > q[2] - 2] if b["lines"][0]["spans"] else []
            room = max((o[2] - q[0] for o in around), default=0)
            mids = [(l["bbox"][0] + l["bbox"][2]) / 2 for l in b["lines"]]
            if max(mids) - min(mids) < 1.5 and max(l["bbox"][0] for l in b["lines"]) > q[0] + 2:
                room = max((2 * min(mids[0] - o[0], o[2] - mids[0]) for o in around), default=0)
            elif q[0] < page.rect.width * 0.45:             # (or some verses, set in)
                verses = max(l["bbox"][0] for l in b["lines"]) < q[0] + 2 and len(say) > 2 and any(o[0] < q[0] - 10 and not LIST_MARK.match(say[0]) for o in around)
                room = room if verses and not any(r[0] < q[2] + 250 and r[2] > q[0] + 2 and r[1] < q[3] and r[3] > q[1] for r in [d["bbox"] for d in PG.pictures(page)] + [
                    tuple(d["rect"]) for d in PG.seen(page) if d["rect"].height > 14]) else 0
            under = not any(t is not b and t["bbox"][2] < q[0] and t["bbox"][1] < q[3] - 2 and t["bbox"][3] > q[1] + 2 for t in texts) and all(m["bbox"][1] > (l["bbox"][1] + l["bbox"][3]) / 2 for l, m in zip(b["lines"], b["lines"][1:]))
            if room and under and all(l["bbox"][2] - l["bbox"][0] + (len(y.split()[0]) + 1) * (l["bbox"][2] - l["bbox"][0]) / max(len(x), 1) < room * 0.72 for l, x, y in zip(b["lines"], say, say[1:]) if x and y):
                for l in b["lines"][1:]:
                    l["item"] = True
                continue
            if len(say) > 4:
                continue
            if not any(o is not b and len(o["lines"]) > 1 and abs(o["bbox"][0] - q[0]) < 2 and o["bbox"][2] - o["bbox"][0] > 2.2 * (q[2] - q[0])
                       and abs(o["lines"][0]["spans"][0]["size"] - b["lines"][0]["spans"][0]["size"]) < 1.5 for o in texts if o["lines"][0]["spans"] and b["lines"][0]["spans"]):
                continue
            if any(o is not b and len(o["lines"]) > 2 and abs(o["bbox"][0] - q[0]) < 2 and abs(o["bbox"][2] - q[2]) < (q[2] - q[0]) * 0.15 for o in texts):
                continue                            # (the foot of a column)
            if pictures is None:
                pictures = [im["bbox"] for im in PG.pictures(page)] + [tuple(d["rect"]) for d in PG.seen(page) if d["rect"].height > 14]
            if not any(o[0] < q[2] + 250 and o[2] > q[0] + 2 and o[1] < q[3] and o[3] > q[1] for o in [t["bbox"] for t in texts if t is not b] + pictures):
                for l in b["lines"][1:]:
                    l["item"] = True

    def _text_blocks(self, page, flags=None, comments=False):
        """The blocks of the page (get_text "dict"). MuPDF now and then cuts a paragraph in two
        in the middle of a sentence, and takes every line of a centred one for a paragraph:
        the parts are put together again. comments: also what fields and text boxes say."""
        flags = self.TEXT_FLAGS if flags is None and not comments else flags
        state = PG.state(page)
        state = state and (state, flags, comments, str(self.__dict__.get("_wholes", {}).get(page.xref)))
        known = self.__dict__.setdefault("_blocks_seen", {})
        if state and state in known:
            return copy.deepcopy(known[state])
        out = self._read_blocks(page, flags, comments)
        from .looks import against_right
        for b in out:                               # against the right margin: an address, a line each
            if b.get("type") == 0 and 2 < len(b["lines"]) < 9 and not page.rotation and b["bbox"][0] > page.rect.width * 0.4 and against_right([l["bbox"] for l in b["lines"]]):
                for l in b["lines"][1:]:
                    l["item"] = True
        if not page.rotation:
            _own_sentences(out)
        if state:
            while len(known) > 2:
                known.pop(next(iter(known)))
            known[state] = copy.deepcopy(out)
        return out

    def _read_blocks(self, page, flags, comments):
        read = (PG.as_seen(PG.together(page.get_text("dict", flags=flags), page, flags), page) if comments else PG.text(page, "dict", flags))["blocks"]
        out = [q for b in PG.close_cells(page, read, flags) for q in _apart(b)]
        out = [q for b in out for q in _other_side(page, b)]
        out = [r for b in out for q in _under_a_side(page, b) for r in _other_cell(page, q)]
        out = _choices(page, _whole_rows(page, [q for b in out for q in _other_box(page, b)]))
        for k, b in enumerate(out):
            if b.get("type") == 0 and len(b["lines"]) > 1:
                # the first line, written again, comes after the others
                seen = [(_shown(page, l["bbox"]), fitz.Point(l["spans"][0]["origin"]) * page.rotation_matrix) for l in b["lines"]]
                if any(q.y < p.y - r.height * 0.5 and min(r.x1, t.x1) - max(r.x0, t.x0) > min(r.width, t.width) * 0.5 for (r, p), (t, q) in zip(seen, seen[1:])):
                    order = sorted(range(len(seen)), key=lambda n: (round(seen[n][1].y), seen[n][1].x))
                    out[k] = dict(b, lines=[b["lines"][n] for n in order])
        self._items(page, out)
        for box, text in self.__dict__.get("_wholes", {}).get(page.xref, []):
            inside = [b for b in out if b.get("type") == 0 and fitz.Point(_middle(_shown(page, b["bbox"]))) in box]
            # its number, left where it was, may be read with the next item of the list
            within = lambda l: fitz.Point(_middle(_shown(page, l["bbox"]))) in box       # noqa: E731,B023
            mixed = [b for b in out if b.get("type") == 0 and 0 < sum(map(within, b["lines"])) < len(b["lines"])]
            if mixed and _letters(c for b in out if b.get("type") == 0 for l in b["lines"] if within(l) for s in l["spans"] for c in s["text"]) == text:
                split = []
                for b in out:
                    if any(b is m for m in mixed):
                        for part in ([l for l in b["lines"] if within(l)], [l for l in b["lines"] if not within(l)]):
                            r = fitz.Rect(part[0]["bbox"])
                            for l in part:
                                r |= l["bbox"]
                            split.append(dict(b, lines=part, bbox=tuple(r)))
                    else:
                        split.append(b)
                out = split
                inside = [b for b in out if b.get("type") == 0 and within(b)]
            if len(inside) < 2:
                continue
            at = lambda l: fitz.Point(l["spans"][0]["origin"]) * page.rotation_matrix
            lines = sorted((l for b in inside for l in b["lines"]), key=lambda l: (round(at(l).y), at(l).x))
            if _letters(c for l in lines for s in l["spans"] for c in s["text"]) == text:   # else changed since
                out = self._as_one(out, inside, lines)
        # by the top edge: what was written again is at the end of the page, not in its place
        tops = sorted(((_shown(page, b["bbox"]), b) for b in out if b.get("type") == 0), key=lambda t: t[0].y0)
        written = [_shown(page, l["bbox"]) for _, b in tops for l in b["lines"]]
        from .looks import drawn_bullets, set_right
        dots = [r for r, _ in drawn_bullets(page)] if len(tops) > 1 else []
        i = 0
        while i < len(tops):
            ra, a = tops[i]
            tight = max(2, _shown(page, a["lines"][-1]["bbox"]).height * 0.35)          # lines close to each other
            k = next((k for k in range(i + 1, len(tops)) if ra.y1 - tight < tops[k][0].y0 < ra.y1 + 30
                      and tops[k][0].x0 < ra.x1 and (tops[k][0].x1 > ra.x0 or self._under_initial(
                          [_shown(page, l["bbox"]) for l in a["lines"]], [_shown(page, l["bbox"]) for l in tops[k][1]["lines"]], written)) and self._continues(page, a, tops[k][1], written, dots)), None)
            if k is None:
                i += 1
                continue
            rb, b = tops.pop(k)
            lines = a["lines"] + b["lines"]
            if not set_right([(_shown(page, l["bbox"]), "".join(s["text"] for s in l["spans"])) for l in lines]):
                lines[len(a["lines"]) - 1] = dict(a["lines"][-1], flows=True)
            out = self._as_one(out, [a, b], lines)
            tops[i] = (ra | rb, next(x for x in out if x.get("lines") is lines))
        from .looks import with_initials
        return with_initials(out) if comments and not page.rotation else out

    @staticmethod
    def _as_one(blocks, parts, lines):
        box = fitz.Rect(parts[0]["bbox"])
        for b in parts:
            box |= b["bbox"]
        k = min(j for j, b in enumerate(blocks) if any(b is x for x in parts))
        return [dict(b, lines=lines, bbox=tuple(box)) if j == k else b for j, b in enumerate(blocks)
                if j == k or not any(b is x for x in parts)]

    def _keep_whole(self, page, box, text):
        """Lines written again go to the end of the page, and MuPDF, that reads in that order,
        would see them as a paragraph of their own: remember that this one is one."""
        known = self.__dict__.setdefault("_wholes", {}).setdefault(page.xref, [])
        box = fitz.Rect(box)
        known[:] = [w for w in known if abs(w[0] & box) < 0.5 * min(abs(w[0]), abs(box))][-40:]
        known.append((box, _letters(text)))

    @staticmethod
    def _hangs(la, lb, written):
        """Is it the first line of an entry of a dictionary (or of a list of books), that sticks out on the left,
        and the ones under it? Others on the page are made like it, and there the line is full."""
        out, to, size = la[0]["bbox"].x0, lb[0]["bbox"].x0, la[-1]["spans"][-1]["size"]
        if not size * 0.4 < to - out < size * 4 or any(abs(l["bbox"].x0 - to) > 1 for l in la[1:] + lb) or LIST_MARK.match(la[0]["text"]) or LIST_MARK.match(lb[0]["text"]):
            return False
        first, rest = [r for r in written if abs(r.x0 - out) < 1], [r for r in written if abs(r.x0 - to) < 1]
        if len(first) < 3 or len(rest) < 3:
            return False
        p, q, word = la[-1]["bbox"], lb[0]["bbox"], (lb[0]["text"].split() or [""])[0]
        return p.width > size * 8 and p.x1 + q.width * (len(word) + 1) / max(len(lb[0]["text"]), 1) > max(r.x1 for r in first + rest if r.x1 < p.x1 + size * 8) - size * 0.3

    @staticmethod
    def _under_initial(a, b, written):
        """Are the lines a beside the big first letter of an article, and the lines b under it?"""
        last, first = a[-1], b[0]
        return len(a) > 1 and last.height < last.x0 - first.x0 < last.height * 7 and max(r.x0 for r in a) - min(r.x0 for r in a) < 1 \
            and all(abs(r.x0 - first.x0) < 1.5 for r in b) \
            and any(abs(n.x0 - first.x0) < last.height * 0.6 and n.x1 < last.x0 + 1 and n.height > last.height * 1.8 and n.y0 < a[0].y1 and last.y0 < n.y1 < first.y1 for n in written)

    def _continues(self, page, a, b, written=(), dots=()):
        """Is block b the rest of the paragraph a? written: the boxes of the lines of the page."""
        from .looks import by_hand, cut_word
        ra, rb = _shown(page, a["bbox"]), _shown(page, b["bbox"])
        la, lb = self._line_list(a, page), self._line_list(b, page)
        if not la or not lb:
            return False
        last, first = la[-1], lb[0]
        sa, sb = last["spans"][-1], first["spans"][0]
        text, size = last["text"].rstrip(), sa["size"]
        if len(la) > 1 and last["bbox"].width > size * 20 and last["bbox"].x1 > ra.x1 - size and abs(last["bbox"].x0 - first["bbox"].x0) < 1.5:
            # it goes on with some words in another font (what is written in a form, a code)
            sb = next((s for s in first["spans"] if s["text"].strip() and abs(s["size"] - size) < 0.1 and F.family_key(s["font"]) == F.family_key(sa["font"]) and s["flags"] & 16 == sa["flags"] & 16), sb)
        hangs = self._hangs(la, lb, written)
        goes = text[-1:] in (":", ";") and first["text"][:1].islower() and last["bbox"].width > size * 25 \
            and (rb.width > size * 25 or sum(abs(n.x1 - last["bbox"].x1) < 0.6 and n.width > size * 25 for n in written) > 2) and abs(last["bbox"].x0 - first["bbox"].x0) < 1.5 \
            and last["bbox"].x1 + size * 0.45 * len(first["text"].split()[0]) > max(ra.x1, rb.x1)
        if not text or text[-1] in ".:;!?" and not hangs and not goes and not (_SHORT.search(text) and last["bbox"].width > size * 30 and abs(last["bbox"].x0 - first["bbox"].x0) < 1.5) or abs(size - sb["size"]) > 0.1:
            return False
        # a line that Calamo wrote again can have a font that is only like the others
        if F.family_key(sa["font"]) != F.family_key(sb["font"]) and (len(la) + len(lb) < 3 or not first["text"][:1].islower()):
            return False
        heavy = [{bool(s["flags"] & 16 or "bold" in s["font"].lower()) for s in l["spans"] if s["text"].strip()} for l in (last, first)]
        if heavy == [{True}, {False}] and text[-1] != "," and abs(last["bbox"].x0 + last["bbox"].x1 - first["bbox"].x0 - first["bbox"].x1) < 2 and abs(last["bbox"].x0 - first["bbox"].x0) > size:
            return False                            # (the name of a course, in the middle, and under it the law it is held by)
        if _OF_ADDRESS.match(first["text"]) and abs(last["bbox"].x0 - first["bbox"].x0) > 2:
            return False                            # (the letterhead of a school: its address and, under it, its e-mail)
        begin = [l["bbox"].x0 for l in la + lb]
        if max(begin) - min(begin) > size * 0.8 and all(abs(l["bbox"].x0 + l["bbox"].x1 - ra.x0 - ra.x1) < 3 for l in la + lb) and by_hand([(l["bbox"], l["text"]) for l in la + lb]):
            return False                            # (the foot of a receipt: the hour, the number, the till, each in the middle)
        # the same distance from line to line
        y = lambda l: l["spans"][0]["origin"][1]
        gap = y(first) - y(last)
        step = (y(last) - y(la[0])) / (len(la) - 1) if len(la) > 1 else (y(lb[-1]) - y(first)) / (len(lb) - 1) if len(lb) > 1 else 0
        # wide spaces to reach the right side: it is not the last line of its paragraph
        full = len(la) == 1 and last["bbox"].width > size * 25 and -1.5 < last["bbox"].x0 - first["bbox"].x0 < size * 6 and self._wide_spaces(page, last["bbox"], first["bbox"])
        set_in = len(la) == 1 and 4 < last["bbox"].x0 - first["bbox"].x0 < size * 6 and (full or first["text"][:1].islower())      # the first line of a paragraph
        one = next((k for k in range(len(la) - 1, 0, -1) if LIST_MARK.match(la[k]["text"])), 0)      # (the last item of a)
        item = LIST_MARK.match(la[one]["text"]) and last["bbox"].width > size * 25 and size * 0.4 < first["bbox"].x0 - la[one]["bbox"].x0 < size * 4 and first["text"][:1].islower()
        if item and 0 < one == len(la) - 1:             # (the lines of an item are nearer than the items)
            step = (y(lb[-1]) - y(first)) / (len(lb) - 1) if len(lb) > 1 else 0
        raised = any(s["size"] < size * 0.85 for s in first["spans"])                # (the number of a note makes room for itself)
        if not -size * 0.08 < gap - step < size * (0.3 if raised else 0.08) if step > 0 else not size < gap < size * (
                2.4 if item or last["bbox"].width > size * 30 and (set_in or abs(last["bbox"].x0 - first["bbox"].x0) < 1.5) and (full or first["text"][:1].islower() or _SHORT.search(text) or _TO_STREET.search(text)) else 1.75):
            return False
        # (how far to the right the lines go: not a title in the middle that grew past the margins)
        edge = max((n.x1 for n in written if n.x0 > last["bbox"].x0 - size), default=0)
        if step <= 0 and not item and gap > size * 1.75 and last["bbox"].x1 + size * (0.55 * len(first["text"].split(" ")[0]) + 1) < edge:
            return False                            # (far under it, and that line had room for more: another paragraph)
        if any(0 < first["bbox"].x0 - r.x1 < size * 1.6 and first["bbox"].y0 + size * 0.2 < (r.y0 + r.y1) / 2 < first["bbox"].y1 - size * 0.1 for r in dots):
            return False                            # (the next item of a list, with its dot drawn)
        if hangs:
            return True
        A, B, wide = last["bbox"], first["bbox"], max(ra.width, rb.width)
        if first["text"][:1].islower() and A.x1 > max(ra.x1, rb.x1) - size * 6 and self._under_initial([l["bbox"] for l in la], [l["bbox"] for l in lb], written):
            return True
        # what two names on the left are about, a line each
        names = [n for n in written if 2 < min(A.x0, B.x0) - n.x1 < 120 and n.width < wide * 0.6]
        if any(abs(n.y1 - A.y1) < 1.5 and abs(m.y1 - B.y1) < 1.5 and abs(n.x0 - m.x0) < 1.5 for n in names for m in names):
            return False
        if not first["text"][:1].islower():
            # a name, perhaps: when the paragraph is one already, and the word had no room above
            word = first["text"].split(" ")[0]
            # (a full line that stops half way, "oltre / IVA", "dell'ing. di / Rocco", says it alone)
            half = A.width > size * 30 and abs(A.x0 - B.x0) < 1.5 and re.search(r"\s[^\W\d_A-Z]+$", text) and (
                re.fullmatch(r"[A-Z]{2,6}\W*", word) or re.search(r"\s(d[aei]|del|dell[aeo]|dal|dalla|al|alla|nel|nella|il|lo|la|gli|le|un|una|e|con|per|tra|fra|su|sul|sulla)$", text))
            half = half or A.width > size * 20 and abs(A.x0 - B.x0) < 1.5 and _TO_STREET.search(text)
            half = half or A.width > size * 30 and abs(A.x0 - B.x0) < 1.5 and _SHORT.search(text)
            # (so do words in bold that begin at the end of a line and go on in the next: "la sig.ra <Irene / Montemurro>, nata")
            other = lambda l, s: any(x["font"] != s["font"] and re.search(r"[^\W\d_]{2}", x["text"]) for x in l["spans"])       # noqa: E731
            half = half or A.width > size * 30 and abs(A.x0 - B.x0) < 1.5 and sa["font"] == sb["font"] and sa.get("color") == sb.get("color") and other(last, sa) and other(first, sb)
            half = half or full
            alike = lambda s: (s["font"], s.get("color"), round(s["size"], 1))       # noqa: E731
            under_title = len(la) == 2 and alike(la[0]["spans"][-1]) != alike(sa) and len(la[0]["text"]) < 25       # (the first dish under "Primi")
            if (len(la) < 2 or under_title) and not half or not full and not word[:1].isalpha() and not (word[:1].isdigit() and _SHORT.search(text)) or A.width + B.width * (len(word) + 1) / len(first["text"]) < wide:
                return False
        # (a short sentence in quotation marks that are still open)
        said = " ".join(l["text"] for l in la)
        quoted = any(said.count(o) > said.count(c) and c in " ".join(l["text"] for l in lb) for o, c in ("\u00ab\u00bb", "\u201c\u201d"))
        if A.width < size * (8 if len(la) > 1 or quoted or cut_word(text, first["text"]) else 15) or A.width < wide * 0.75:
            return False
        if abs(ra.x0 - rb.x0) < 1.5 and abs(A.x0 - ra.x0) < 1.5 and abs(B.x0 - ra.x0) < 1.5:
            # from the left edge: the line above has no room for more
            return A.x1 > max(ra.x1, rb.x1) - size * 6
        if len(la) == 1 and 0 < B.x0 - A.x0 < size * 0.6 and first["text"][:1].islower() and A.width > size * 30 and A.x1 > edge - size \
                and sa["font"] != sb["font"] and all(abs(l["bbox"].x0 - A.x0) < size * 0.6 for l in lb):
            return True                             # (what is written in a form, a little further in on its line)
        upto = next((k for k, l in enumerate(lb) if LIST_MARK.match(l["text"]) and abs(l["bbox"].x0 - la[0]["bbox"].x0) < size * 0.6), len(lb))      # (then the next item)
        if LIST_MARK.match(la[0]["text"]) and not LIST_MARK.match(first["text"]) and all(abs(l["bbox"].x0 - B.x0) < 1.5 for l in la[one + 1:] + lb[:upto]) \
                and size * 0.4 < B.x0 - la[one]["bbox"].x0 < size * 4:
            return A.x1 > max(ra.x1, rb.x1) - size * 6          # the item of a list goes on under its text
        if set_in and (A.width > size * 30 or A.width > size * 18 and self._full_line(page, A, B)) and all(abs(l["bbox"].x0 - B.x0) < 1.5 for l in lb):
            return A.x1 > max(l["bbox"].x1 for l in lb) - size * 6
        # centred, or against the right edge, all of them
        lines = la + lb
        middle = [(l["bbox"].x0 + l["bbox"].x1) / 2 for l in lines]
        right = [l["bbox"].x1 for l in lines]
        return max(middle) - min(middle) < size * 0.3 or max(right) - min(right) < size * 0.3

    @staticmethod
    def _wide_spaces(page, one, two):
        """Are the spaces of this line wider than those of the next?"""
        gaps = []
        for r in (one, two):
            row = sorted(q for w in page.get_text("words") for q in [tuple(_shown(page, w[:4]))] if abs(q[1] - r.y0) < r.height * 0.3 and r.x0 - 1 < q[0] and q[2] < r.x1 + 1)
            gaps.append([b[0] - a[2] for a, b in zip(row, row[1:])])
        return len(gaps[0]) > 5 and len(gaps[1]) > 2 and min(gaps[0][1:]) > max(sorted(gaps[1])[len(gaps[1]) // 2], 0) * 1.05

    @staticmethod
    def _full_line(page, first, second):
        """Does this line, the first of a paragraph (the second begins further left), end where the column does?"""
        near = [_shown(page, b[:4]) for b in page.get_text("blocks") if b[6] == 0]
        return any(abs(r.x0 - second.x0) < 1.5 and abs(r.x1 - first.x1) < 1.5 and r.height > first.height * 1.6 and not r.intersects(first) for r in near)

    @staticmethod
    def _paragraph(lines, block_rect):
        """Join visual lines into paragraph text. Returns (text, styles, starts)
        where styles[i] is the span of char i and starts[j] the char offset of line j."""
        from .looks import BLANK, BY_ITSELF, FIRM, LED, NEW_LINE, OWN_LINE, by_hand, dated, ended_by_hand, raised_number, set_right, voices, aside
        chars, styles, starts, named, days = [], [], [], voices(lines), dated([l["text"] for l in lines])
        # an address: its lines are near to the same length, but they do not go on
        own = len(lines) > 2 and not any(l["flows"] for l in lines) and by_hand([(l["bbox"], l["text"]) for l in lines])
        if len(lines) == 2 and not lines[0]["flows"] and max(len(l["text"].strip()) for l in lines) < 31:       # two short things, not a title that goes on
            own = by_hand([(l["bbox"], l["text"]) for l in lines]) and not re.search(r"(?:^|\s)(?:[a-zà-ÿ]{1,3}|[a-z]{2,3}l[aeo]|degli|dagli|negli|sugli|agli)\s*$", lines[0]["text"])
        middle = [l["bbox"].x0 + l["bbox"].x1 for l in lines]
        if 1 < len(lines) < 9 and not own and not any(l["flows"] for l in lines) and (max(middle) - min(middle) < 5 or set_right([(l["bbox"], l["text"]) for l in lines])) \
                and max(l["bbox"].x0 for l in lines) - min(l["bbox"].x0 for l in lines) > 4:
            own = ended_by_hand([(l["bbox"], l["text"]) for l in lines])
        heavy = lambda q: all(s["flags"] & 16 or "bold" in s["font"].lower() for s in q["spans"] if s["text"].strip())      # noqa: E731
        for j, l in enumerate(lines):
            starts.append(len(chars))
            for s in l["spans"]:
                for c in s["text"]:
                    chars.append(c)
                    styles.append(s)
            if j == len(lines) - 1:
                break
            txt = l["text"].rstrip()
            full = not own and (l["bbox"].width >= block_rect.width * 0.82 or l["flows"])
            high, low = (max((s["size"] for s in q["spans"] if s["text"].strip()), default=1) for q in (l, lines[j + 1]))
            if LED.search(txt) or BLANK.search(txt) or id(lines[j + 1]) in named or OWN_LINE.match(lines[j + 1]["text"]) or aside(l, lines[j + 1]):
                full = False                        # an entry of an index, a thing and its price
            if not l["flows"] and max(high, low) > min(high, low) * 1.25:
                full = False                        # a title and what is under it
            tall = [{round(s["size"], 1) for s in q["spans"] if s["text"].strip()} for q in (l, lines[j + 1])]
            if len(lines) < 5 and len(tall[0]) == len(tall[1]) == 1 and low < high * 0.9 and l["bbox"].width < high * 25 and max(l["spans"], key=lambda s: len(s["text"]))["size"] == high and any(abs(s["bbox"][0] - lines[j + 1]["bbox"].x0) < 1.5 for s in l["spans"]) and not txt.endswith((",", "-")):
                full = False                        # an article and, small under it, its number and its colour
            if not l["flows"] and len(lines) < 5 and len(tall[0]) == len(tall[1]) == 1 and abs(high - low) > high * 0.04 and l["bbox"].width < high * 22 \
                    and re.match(r"\s*[\"\u201c\u00ab]?[A-Z\u00c0-\u00dd]", lines[j + 1]["text"]) and not txt.endswith((",", "-")):
                full = False                        # a title only a little larger than what is under it
            if not l["flows"] and heavy(l) and not heavy(lines[j + 1]) and lines[j + 1]["text"].strip()[:1].isupper() and not txt.endswith((":", ",")):
                full = False
            if not l["flows"] and len(lines) == 2 and heavy(l) and not heavy(lines[1]) and max(l["bbox"].width, lines[1]["bbox"].width) < high * (
                    30 if abs(middle[0] - middle[1]) < 1.5 and abs(l["bbox"].x0 - lines[1]["bbox"].x0) > high else 20) and not txt.endswith((":", ",")):
                full = False                        # the name of a thing, and what it is under it
            slant, colour = ([[s[k] & 2 if k == "flags" else s[k] for s in q["spans"] if s["text"].strip()] for q in (l, lines[j + 1])] for k in ("flags", "color"))
            if not l["flows"] and txt.endswith((".", "!", "?", ")")) and lines[j + 1]["text"].strip()[:1].isupper() and all(slant) \
                    and len(set(slant[0])) == len(set(slant[1])) == 1 and slant[0][0] != slant[1][0] and set(colour[0]).isdisjoint(colour[1]):
                full = False                        # who speaks, in grey italics, under the title of the talk
            if not l["flows"] and len(lines) < 5 and lines[j + 1]["text"].strip()[:1].isupper() and not txt.endswith((",", ":", "-")) \
                    and len(set(slant[0])) == len(set(slant[1])) == 1 and slant[0][0] != slant[1][0]:
                full = False                        # the lot of the goods, in italics under their name
            if not l["flows"] and len(lines) < 5 and (_OF_ADDRESS.match(lines[j + 1]["text"]) or txt.endswith((".", "!", "?", "\u00bb", "\u201d", '"'))
                                                      and re.match(r"\s*[\u2013\u2014]\s?[^\W\d_]", lines[j + 1]["text"])):      # (who said it)
                full = False
            if len(lines) < 5 and len(set(slant[0])) == len(set(slant[1])) == 1 and slant[0][0] != slant[1][0] and set(colour[0]).isdisjoint(colour[1]) and not txt.endswith((",", "-")):
                full = False                        # a course and, in grey italics, "with laboratory"
            under = lines[j + 1]["text"].strip()
            if not l["flows"] and len(lines) < 5 and max(q["bbox"].width for q in lines) < high * 22 and (
                    txt[-1:].isdigit() and re.match(r"[a-z\u00e0-\u00ff]{3,12}: \S", under) or re.search(r"[^\W\d_]{4}$|\d$", txt) and under[:1].isupper() and re.search(r"\b\d{3,4} \d{3} \d{3,4}\b", under)):
                full = False                        # (the number of a meter, and under it "readings: 418"; by when to answer, and whom to call)
            if j + 1 in days or _CHOICE.search(l["text"]) and lines[j + 1]["text"].strip()[:1].isupper():      # (or the next question of a test)
                full = False
            if not l["flows"] and len(lines) < 7 and (NEW_LINE.match(lines[j + 1]["text"]) or FIRM.search(txt) and lines[j + 1]["text"].strip()[:1].isupper()) and max(q["bbox"].width for q in lines) < high * 26:
                full = False                        # (the town of an address, the hours of another day)
            if not l["flows"] and len(lines) < 7 and (BY_ITSELF.match(txt) or BY_ITSELF.match(lines[j + 1]["text"])) and max(q["bbox"].width for q in lines) < high * 22:
                full = False                        # (a telephone number under an address, the day of an estimate)
            bold = [{bool(s["flags"] & 16 or "bold" in s["font"].lower()) for s in q["spans"] if s["text"].strip()} for q in (l, lines[j + 1])]
            if not l["flows"] and len(lines) < 5 and len(bold[0]) == 2 and bold[1] == {False} and heavy(dict(l, spans=[s for s in l["spans"] if s["text"].strip()][:1])) \
                    and re.match(r"\s*\d+ [^\W\d_]", lines[j + 1]["text"]) and txt[-1:].isalpha() and not next(s["text"] for s in l["spans"] if s["text"].strip()).rstrip().endswith((":", ".")):
                full = False                        # a medicine, and under it how to take it ("1 tablet in the evening")
            if not l["flows"] and len(lines) < 7 and bold in ([{True}, {False}], [{False}, {True}]) and max(l["bbox"].width, lines[j + 1]["bbox"].width) < high * 14 \
                    and not re.match(r"\s*(?!(?:via|viale|piazza|corso|largo|contrada|c\.da|vico) [A-Z\d])[a-zà-ÿ]", lines[j + 1]["text"]) and not txt.endswith(("-", "\u2010")):
                full = False                        # who a letter is for, with the name in bold
            if set(colour[0]).isdisjoint(colour[1]) and bold in ([{True}, {False}], [{False}, {True}]):
                full = False                        # the chords over the words of a song
            q, r = l["bbox"], lines[j + 1]["bbox"]
            if lines[j + 1].get("item") or raised_number(lines[j + 1]["spans"]) or not l["flows"] and r.x0 - q.x1 > high * (0.5 if set(colour[0]).isdisjoint(colour[1]) and heavy(l) != heavy(lines[j + 1]) else 1.5) and abs(l["spans"][-1]["origin"][1] - lines[j + 1]["spans"][0]["origin"][1]) < high * 0.35:
                full = False                        # after a drawn dot, on the other side of a blank to fill in, or (the dates) in another colour
            elif LIST_MARK.match(lines[0]["text"]):
                if LIST_MARK.match(lines[j + 1]["text"]):
                    full = False                    # the next item of a list
                elif lines[j + 1]["bbox"].x0 - min(q["bbox"].x0 for q in lines if LIST_MARK.match(q["text"])) > 4 and not aside(l, lines[j + 1]):
                    full = True                     # the item goes on, further in than its number
            if txt.endswith((".", ";", ":")) and LIST_MARK.match(lines[j + 1]["text"]) and l["bbox"].x0 - lines[j + 1]["bbox"].x0 > high * 0.4:
                full = False                        # the item after the end of another
            if re.match(r"\s*[\u2610\u2611\u2612\u25a1]\s", lines[j + 1]["text"]):
                full = False                        # a box to tick begins its own line
            # drop trailing spaces of the visual line
            while chars and chars[-1] == " ":
                chars.pop()
                styles.pop()
            if full and txt.endswith(("-", "\u2010")) and len(txt) > 1 and txt[-2].isalpha():
                chars.pop()
                styles.pop()
            elif full and re.search(r"\d[-\u2010]$", txt) and re.match(r"\s*\d", lines[j + 1]["text"]):
                pass                                # (a code, a telephone number: "88-410")
            elif full:
                chars.append(" ")
                styles.append(l["spans"][-1])
            else:
                chars.append("\n")
                styles.append(l["spans"][-1])
        return "".join(chars), styles, starts

    def blocks(self, index):
        with self.lock:
            page = self.doc[index]
            # the text of form fields and text boxes is extracted with the page, but it is not
            # page text: it is filled in with Compila or moved as an object
            over = [_shown(page, w.rect) for w in (page.widgets() or [])]
            over += [_shown(page, a.rect) for a in page.annots() if a.type[1] in ("FreeText", "Stamp")]
            out, turned = [], []             # turned: text not horizontal on screen, not editable as it is
            for bi, b in enumerate(self._text_blocks(page)):
                if b.get("type") != 0:
                    continue
                if over:
                    c = _shown(page, b["bbox"])
                    c = fitz.Point((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2)
                    if any(r.contains(c) for r in over):
                        continue
                lines = self._line_list(b, page)
                if not lines or not "".join(x["text"] for x in lines).strip():
                    if not lines and any(s["text"].strip() and s.get("alpha", 255) > 0 for l in b["lines"] for s in l["spans"]):
                        turned.append(list(_shown(page, b["bbox"])))
                    continue
                brect = _shown(page, b["bbox"])
                text, _, _ = self._paragraph(lines, brect)
                spans = [s for l in lines for s in l["spans"] if s["text"].strip()] or lines[0]["spans"]
                main = max(spans, key=lambda s: len(s["text"]))
                bold, italic, serif, mono = F.style_from(F.clean_name(main["font"]), main["flags"])
                o0, o1 = lines[0]["spans"][0]["origin"], lines[-1]["spans"][0]["origin"]
                lh = (o1[1] - o0[1]) / (len(lines) - 1) if len(lines) > 1 else main["size"] * 1.2
                out.append({
                    "id": bi, "bbox": list(brect), "text": text, "nlines": len(lines),
                    "font": F.clean_name(main["font"]), "css": F.css_family(main["font"], main["flags"]),
                    "size": round(main["size"], 2), "color": _hex(main["color"]),
                    "bold": bold, "italic": italic, "lineHeight": lh,
                    "align": self._align(lines[0]["bbox"], brect) if len(lines) == 1 else "left",
                    "firstBaseline": o0[1], "fixed": F.why_not(text),
                })
            styles = self.hands[index].listing(self.ink.get(index, [])) if index in self.hands else []
            return {"blocks": out, "turned": turned, "ink": self._ink_public(index), "styles": styles,
                    "objects": self.objects(index), "links": self.links(index),
                    "version": self.page_versions.get(index, 0)}

    def _raw_block(self, page, ref):
        """ref: block bbox (preferred - indices shift after edits) or index."""
        self.resolver.note(page)
        blocks = self._text_blocks(page)
        if isinstance(ref, (list, tuple)):
            target = fitz.Rect(ref)
            b, score = None, 0.0
            for cand in blocks:
                if cand.get("type") != 0:
                    continue
                r = _shown(page, cand["bbox"])
                inter = r & target
                if inter.is_empty:
                    continue
                iou = inter.get_area() / max(r.get_area() + target.get_area() - inter.get_area(), 1e-6)
                if iou > score:
                    b, score = cand, iou
            if b is None or score < 0.5:
                raise RuntimeError("Il testo è cambiato nel frattempo: riprova.")
        else:
            b = blocks[ref]
        return b, self._line_list(b, page)

    @staticmethod
    def _runs(text, styles):
        runs = []
        for c, s in zip(text, styles):
            if runs and runs[-1][1] is s:
                runs[-1][0] += c
            else:
                runs.append([c, s])
        return [(t, s) for t, s in runs]

    def _font_for(self, page, s, text, override):
        return self.resolver.resolve(page, s["font"], s["flags"], text,
                                     override.get("family"), override.get("bold"), override.get("italic"))

    def _pieces(self, page, runs, override):
        """The runs with the font of each: (text, span, font)."""
        for text, s in runs:
            if text:
                if any(c in LIGATURES for c in text):       # one sign in the font of the page, letters in another
                    font = self._font_for(page, s, "".join(LIGATURES.get(c, c) for c in text), override)
                    text = "".join(LIGATURES[c] if c in LIGATURES and not font.has_glyph(ord(c)) else c for c in text)
                for t, font in self.resolver.pieces(page, s["font"], s["flags"], text, override.get("family"),
                                                    override.get("bold"), override.get("italic")):
                    yield t, s, font

    def _measure(self, page, runs, override):
        w, last = 0.0, None
        for t, s, font in self._pieces(page, runs, override):
            size = _sized(s, override)
            w, last = w + _pad(last, s, size), s
            w += font.text_length(t, fontsize=size) + s.get("track", 0) * size / s["size"] * len(t)
        return w

    def _write_runs(self, page, writers, x, y, runs, override, wider=0.0):
        """wider: added to every space (a justified line)."""
        spaces = any(F.EAST.search(t) for t, _ in runs)
        if spaces:                                  # a space on its own is not written: with what is before it
            glued = []
            for t, s in runs:
                if glued and t and not t.strip():
                    glued[-1] = (glued[-1][0] + t, glued[-1][1])
                else:
                    glued.append((t, s))
            runs = glued
        before = last = None
        pieces = list(self._pieces(page, runs, override))
        for (text, s, font), then in zip(pieces, pieces[1:] + [None]):
            size = _sized(s, override)
            x, last = x + _pad(last, s, size), s
            up = s.get("rise", 0) * size / s["size"]
            color = _rgb(override["color"]) if override.get("color") else \
                tuple(((s["color"] >> k) & 255) / 255 for k in (16, 8, 0))
            tw = fitz.TextWriter(page.rect, color=color)
            track = s.get("track", 0) * size / s["size"]
            # (words set wide are far from each other: with a space between, or they are two lines)
            for t in re.findall(r"[^ ] ?| ", text) if track else re.findall(r"[^ ]+ ?| ", text) if wider else [text]:
                alone = not text.strip() and before is not None and then is not None and before is not then[2] and bool(font.has_glyph(32))
                if t != " " or alone:
                    # (between two fonts a gap is not always read as a space)
                    _append_words(tw, (x, y - up), t, font, size, spaces or alone or track > size * 0.1 or bool(font.has_glyph(32)) and (
                        t[0] == " " and before not in (None, font) or t[-1] == " " and then is not None and then[2] is not font and then[0][:1] != " "))
                x += font.text_length(t, fontsize=size) + track * len(t) + (wider if t[-1:] == " " else 0)
            writers.append(tw)
            before = font
        return x

    def _spans_of(self, page, lines):
        """The pieces of text of these lines, each with the place of its characters ("xs") and,
        where the letters are set wide or tight, the extra space after each ("track")."""
        out = []
        for nth, (l, xs) in enumerate(zip(lines, MK.places(page, lines, self.TEXT_FLAGS))):
            at = 0
            for k, sp in enumerate(l["spans"]):
                n = len(sp["text"])
                if xs:
                    sp = dict(sp, xs=xs[at:at + n])
                    text, size = sp["text"], sp["size"]
                    font = self._font_for(page, sp, text, {})
                    more = [sp["xs"][i + 1][2] - sp["xs"][i][2] - text_width(font, text[i], size)
                            for i in range(n - 1) if text[i] != " " and text[i + 1] != " "]
                    if len(more) > 2:
                        # (against the letters of the page too: another font here is only wider or narrower)
                        own = [sp["xs"][i + 1][2] - sp["xs"][i][1] for i in range(n - 1) if text[i] != " " and text[i + 1] != " "]
                        track = min(float(np.median(more)), float(np.median(own)), key=abs)
                        if np.median(more) * np.median(own) < 0:
                            track = 0
                        elif track == np.median(own):
                            more = own
                        # the same everywhere: not another font, not the pairs drawn closer
                        if abs(track) > size * 0.04 and sum(abs(m - track) < max(size * 0.02, track * 0.35 if track > size * 0.1 else 0) for m in more) >= len(more) * (0.6 if track > size * 0.1 else 0.8):          # ("AT", "TA" are nearer to each other)
                            sp["track"] = track
                    if not sp.get("track"):
                        sp["few"] = more                # too short to tell
                    l["spans"][k] = sp
                at += n
                if sp["text"].strip():
                    out.append(sp)
            # the room around a word in a box of its own (a key to press, a piece of code)
            if xs and len(l["spans"]) > 1:
                gaps = [q["xs"][i + 1][2] - q["xs"][i][1] for q in l["spans"] for i in range(1, len(q["text"]) - 1) if q["text"][i] == " "]
                more = max(float(np.median(gaps)), 0) if gaps else 0       # (a justified line)
                for k, sp in enumerate(l["spans"]):
                    sp["nth"] = nth, k
                    q = l["spans"][k - 1]
                    if k and q["text"] and sp["text"] and not sp.get("track") and not q.get("track") and abs(q["origin"][1] - sp["origin"][1]) < sp["size"] * 0.1:
                        gap = sp["xs"][0][2] - q["xs"][-1][1] - (more if q["text"][-1] == " " else 0)
                        if sp["size"] * 0.12 < gap < sp["size"] * 1.2:
                            sp["pad"] = (nth, k - 1), gap
            # a short word among others set wide is set wide too
            for sp in l["spans"]:
                few = sp.pop("few", None)
                like = next((q["track"] for q in l["spans"] if q.get("track") and abs(q["size"] - sp["size"]) < 0.1), 0)
                if few is not None and len(few) < 3 and like and all(abs(m - like) < sp["size"] * 0.03 for m in few):
                    sp["track"] = like
        return out

    def _write_again(self, page, writers, span, pos, k=1.0):
        """A piece of text of the page at another place, k times as large: every word where it
        was in the line (a justified one has its own spaces), and every letter if they are
        set wide."""
        size, xs = {"size": span["size"] * k}, span.get("xs")
        text = span["text"]
        if not xs:
            return self._write_runs(page, writers, pos[0], pos[1], [(span.get("own", text), dict(span, track=0))], size)
        plain = dict(span, track=0)
        font = self._font_for(page, span, text, {})
        wide = [text_width(font, c, span["size"]) for c in text]
        # with the same letters, a word goes in pieces where two were drawn closer ("11", "AV"): written
        # whole it would be longer, and touch the next one
        same = all(abs(w - (x[1] - x[0])) < span["size"] * 0.02 for w, x, c in zip(wide, xs, text) if c != " ")
        for m in re.finditer(r"[^ ]+", text):
            a, b = m.span()
            at = [a]
            for i in range(a + 1, b):
                if span.get("track") or same and abs(xs[i][2] - xs[at[-1]][2] - sum(wide[at[-1]:i])) > span["size"] * 0.05:
                    at.append(i)
            for i, j in zip(at, at[1:] + [b]):
                self._write_runs(page, writers, pos[0] + (xs[i][2] - span["origin"][0]) * k, pos[1], [(text[i:j], plain)], size)

    def _take_line(self, page, text, styles, pos, width, override):
        """Greedy word wrap: returns end offset of the line starting at pos and
        the offset where the next line starts."""
        n = len(text)
        nl = text.find("\n", pos)
        hard_end = n if nl < 0 else nl
        end, i = pos, pos
        while i < hard_end:
            j = i
            while j < hard_end and text[j] == " ":
                j += 1
            k = j
            while k < hard_end and text[k] != " ":
                k += 1
            seg_w = self._measure(page, self._runs(text[pos:k], styles[pos:k]), override)
            if seg_w > width and end > pos:
                nxt = end
                while nxt < hard_end and text[nxt] == " ":
                    nxt += 1
                return end, nxt
            end = i = k
        return hard_end, (hard_end + 1 if hard_end < n else n)

    def _edit_cells(self, index, page, lines, starts, old, new, checkpoint):
        """A row of a table comes as one text, a line for each cell: what changed is written in
        its cell, on the side and with the room it has there. False when it is not a table."""
        was, now = old.split("\n"), new.split("\n")
        side = any(abs(a["spans"][0]["origin"][1] - b["spans"][0]["origin"][1]) < 2 for a, b in zip(lines, lines[1:]))
        if len(was) != len(now) or not (side or len(lines) < 4):
            return False
        drawn = [_shown(page, d["rect"]) for d in page.get_cdrawings()]
        low, high = min(l["bbox"].y0 for l in lines), max(l["bbox"].y1 for l in lines)
        if len(drawn) < 3 or not any(r.y0 < high and r.y1 > low for r in drawn):       # nothing drawn beside it
            return False
        try:
            tables = self._find_tables(index)
        except Exception:
            return False
        spans, changes, tid = self._spans(page), [], None
        for k, (a, b) in enumerate(zip(was, now)):
            if a == b:
                continue
            box = lines[starts.index(sum(len(w) + 1 for w in was[:k]))]["bbox"]
            mid = fitz.Point((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
            at = next(((t, r, c) for t, table in enumerate(tables) for r, row in enumerate(table["rows"]) for c, cell in enumerate(row)
                       if cell and mid in cell), None)
            if at is None or tid not in (None, at[0]) or not b.strip():
                return False
            tid = at[0]
            text = self._cell_text(spans, tables[tid]["rows"][at[1]][at[2]])
            if " ".join(unicodedata.normalize("NFKC", text).split()) != " ".join(unicodedata.normalize("NFKC", a).split()):
                return False                            # there is more in the cell
            changes.append({"r": at[1], "c": at[2], "text": b})
        if not changes:
            return False
        return self._edit_table(index, tid, changes, checkpoint)

    def _how_set(self, page, q, texts):
        """How a line alone (its box q) is set, from what is above and below it: "left", "center",
        "right" or None. texts: the boxes of the lines of the page."""
        from .looks import drawn_bullets
        by = lambda a, b: abs(a - b) < 0.9                                      # noqa: E731
        if any(0 < q.x0 - r.x1 < q.height * 1.6 and r.width < q.height * 0.6 and q.y0 + q.height * 0.2 < (r.y0 + r.y1) / 2 < q.y1 - q.height * 0.1 for r, _ in drawn_bullets(page)):
            return "left"                                   # (the item of a list, after its dot)
        strips = [r for r in (_shown(page, d["rect"]) for d in PG.seen(page) if d.get("fill")) if r.height < q.height * 2.2 and (r + (0, -2, 0, 2)).contains(q)]
        if any(r.width > q.width * 1.8 and 1 < q.x0 - r.x0 < 12 and r.x1 - q.x1 > (q.x0 - r.x0) * 4 for r in strips):
            return "left"                                   # (at the beginning of a strip of colour)
        near = [r for r in texts if min(r.y1, q.y1) - max(r.y0, q.y0) < q.height * 0.3 and max(r.y0 - q.y1, q.y0 - r.y1) < q.height * 2.5
                and r.x0 < q.x1 and r.x1 > q.x0]
        if any(0 <= q.y0 - r.y1 < q.height * 2 and 18 < r.width < page.rect.width * 0.4 and r.height > q.height * 1.5 and abs(r.x0 + r.x1 - q.x0 - q.x1) < 1.2 and abs(r.x0 - q.x0) > 1.5
               for r in (_shown(page, d["rect"]) for d in PG.seen(page) if d.get("fill"))):
            return "center"                                 # what is written under a disc, a symbol
        # in the middle of the page with another line, or in the middle of its frame
        W = page.rect.width
        mid = lambda r, a=0.0, b=W: abs(r.x0 + r.x1 - a - b)                    # noqa: E731
        if q.x0 > W * 0.12 and mid(q) < 4 and any(mid(r) < 6 and r.x0 > W * 0.12 and abs(r.x0 - q.x0) > 2 for r in near):
            return "center"
        if q.x0 > W * 0.2 and mid(q) < 4 and any(mid(r) < 4 for r in near) and sum(abs(r.x0 - q.x0) < 3 for r in texts) == 2:
            return "center"                                 # (a title and what is under it, as long as each other by chance)
        # at the right of its card, as far from its edge as the other texts of it are from the left one (a price)
        for r in (_shown(page, d["rect"]) for d in PG.seen(page)):
            if r.contains(q) and 80 < r.width < W * 0.6 and r.height > q.height * 2.5 and 3 < r.x1 - q.x1 < 24 and q.x0 - r.x0 > r.width * 0.45:
                own = [t for t in texts if r.contains(t) and (t.y0 > q.y0 + 1 or t.y0 < q.y0 - 1)]
                if len(own) > 1 and abs(min(t.x0 for t in own) - r.x0 - r.x1 + q.x1) < 1.2 and not any(by(t.x0, q.x0) for t in own):
                    return "right"
        # in the middle of its cell, under a word as long as it is
        sides = [x for x, y0, y1 in PG.bars(page) if y0 < (q.y0 + q.y1) / 2 < y1]
        a, z = max((x for x in sides if x < q.x0 + 1), default=None), min((x for x in sides if x > q.x1 - 1), default=None)
        if a is not None and z is not None and mid(q, a, z) < 1 and q.x0 - a > max((z - a) * 0.12, 8):
            return "center"
        # some lines almost as long as each other that end with the page, far from where the text begins
        far = [r.x1 for r in texts] + [r.x1 for r in (_shown(page, d["rect"]) for d in PG.seen(page)) if W * 0.5 < r.width < W * 0.96]
        listed = sum(abs(r.x0 - q.x0) < 0.3 and abs(r.x1 - q.x1) > 1.5 for r in texts) > 1         # (a list, of which two lines are as long by chance)
        if q.x0 > W * 0.6 and not listed and any(by(r.x1, q.x1) for r in near) and q.x1 > max(far, default=0) - 1.2:
            return "right"
        if any(r.height < 2.5 and 60 < r.width < W * 0.6 and -2.5 < q.y0 - r.y1 < q.height and mid(q, r.x0, r.x1) < 2 and q.x0 - r.x0 > 8 for r in (_shown(page, d["rect"]) for d in PG.seen(page))):
            return "center"                                 # (who signs, under the line to sign on)
        around = [r for r in texts if max(r.y0 - q.y1, q.y0 - r.y1) < q.height * 5 and (r.y0 > q.y0 + 1 or r.y0 < q.y0 - 1)]
        begin = sum(by(r.x0, q.x0) for r in around)         # (one may begin there by chance, over a column of amounts)
        if begin and q.x0 > W * 0.5 and all(by(r.x1, q.x1) for r in around if by(r.x0, q.x0)) and sum(by(r.x1, q.x1) and abs(r.x0 - q.x0) > 2 for r in around) \
                and sum(by(r.x1, q.x1) and abs(r.x0 - q.x0) > 2 for r in texts) > 1:
            return "right"                                  # (the name of the column, as long as the amount under it)
        first = q.x0 < W * 0.2 and sum(by(r.x0, q.x0) and r != q for r in texts) > 4       # (where most lines of the page begin: a name under it is centred by chance)
        alike = [r for r in near if abs(r.x0 + r.x1 - q.x0 - q.x1) < 2.6 and abs(r.x0 - q.x0) > 1.5]
        # (two items of a list under a price begin together, whatever their length)
        alike = [r for r in alike if not begin or not any(abs(r.x0 - o.x0) < 0.3 and abs(r.x1 - o.x1) > 0.7 for o in alike)]
        if not first and len(alike) > 1:
            return "center"                                 # (the longest of some lines, that begins before all of them)
        if not first and len(near) > 1 and all(by(r.x0 + r.x1, q.x0 + q.x1) for r in near) and any(abs(r.x0 - q.x0) > 5 for r in near):
            return "center"                                 # (one of them is as long as this by chance)
        if begin and all(0.3 < abs(r.x0 - q.x0) for r in around if by(r.x0, q.x0) and r != q) and sum(abs(r.x1 - q.x1) < 0.3 and abs(r.x0 - q.x0) > 0.3 for r in around) > 1:
            return "right"                                  # (they end together to a hair, and begin nearly together by chance)
        if q.x0 < min((r.x0 for r in texts), default=0) + 1 or begin and not (begin == 1 and sum(by(r.x1, q.x1) and abs(r.x0 - q.x0) > 2 for r in around) > 1):
            return "left"
        # what is written just before a box, with nothing before it on its row (the final amount of a form)
        if q.x0 > W * 0.25 and any(2 < x - q.x1 < 9 and y0 < q.y0 and y1 > q.y1 and y1 - y0 < q.height * 3.5 for x, y0, y1 in PG.bars(page)) \
                and not any(r.x1 <= q.x0 + 1 and min(r.y1, q.y1) - max(r.y0, q.y0) > q.height * 0.5 for r in texts) and not any(by(r.x0, q.x0) and r != q for r in texts):
            return "right"
        if any(by(r.x0 + r.x1, q.x0 + q.x1) and abs(r.x0 - q.x0) > 0.95 for r in near):
            return "center"
        if any(r.contains(q) and r.height < q.height * 4 and mid(q, r.x0, r.x1) < 2 and q.x0 - r.x0 > max(r.width * 0.08, 12) for r in (_shown(page, d["rect"]) for d in PG.seen(page))):
            return "center"
        if any(by(r.x1, q.x1) and abs(r.x0 - q.x0) > 2 or q.x0 > W * 0.6 and abs(r.x1 - q.x1) < 1.6 and abs(r.x0 - q.x0) > 10 for r in near):
            return "right"
        # at the end of a row, against the margin where other lines of the page end: the date of a letter
        ends = [r for r in texts if r.x1 > q.x1 - 1.2 and r != q]
        ends = ends or [r for r in (_shown(page, d["rect"]) for d in PG.seen(page)) if W * 0.5 < r.width < W * 0.95 and abs(r.x1 - q.x1) < 1.2]
        if q.x0 > W * 0.5 and ends and max(r.x1 for r in ends) < q.x1 + 1.2 and any(r.x1 < q.x0 - q.height * 3 and min(r.y1, q.y1) - max(r.y0, q.y0) > q.height * 0.6 for r in texts):
            return "right"
        if q.x0 > W * 0.55 and not any(by(r.x0, q.x0) and r != q for r in around) and any(W * 0.5 < r.width < W * 0.96 and r.height < (4 if q.width > W * 0.3 else 40) and by(r.x1, q.x1) for r in (_shown(page, d["rect"]) for d in PG.seen(page))):
            return "right"                                  # who signs, against the margin where a line of the page ends
        # as far from the edge of the page as the text on the other side of the row is from its own
        if q.x0 > W * 0.5 and any(abs(r.x0 + q.x1 - W) < 2 and r.x1 < q.x0 - q.height * 3 and min(r.y1, q.y1) - max(r.y0, q.y0) > q.height * 0.4 for r in texts):
            return "right"
        # who signs, against the margin the lines of the page reach (with the space at their end)
        edge, many = Counter(round(r.x1) for r in texts).most_common(1)[0] if texts else (0, 0)
        if many > 2 and q.x0 > W * 0.55 and edge - 4.6 < q.x1 < edge + 1.2:
            return "right"
        return "center" if abs(q.x0 + q.x1 - W) < 2 and q.x0 > W * 0.12 and not any(by(r.x0, q.x0) and r != q for r in texts) else None

    def _dots_again(self, page, span, old, new, wide=()):
        """The lines of an index or of a price list (new, old before) with fewer dots, or more, when what is
        before them changes: the number at their end stays under the others. wide: how wide each line is."""
        from .looks import BLANK, LED
        rows, was = new.split("\n"), old.split("\n")
        if len(rows) != len(was):
            return new
        for k, (a, b) in enumerate(zip(was, rows)):
            if a != b and BLANK.search(a) and BLANK.search(b):              # the same for the blanks to fill in: the longest one gives
                font = self._font_for(page, span, a + b, {})
                less = round((text_width(font, b, 10) - text_width(font, a, 10)) / text_width(font, "_", 10) + 0.4)
                at = max(re.finditer("_+", b), key=lambda m: m.end() - m.start())
                rows[k] = b[:at.start()] + "_" * max(at.end() - at.start() - less, 4) + b[at.end():]
                continue
            p, q = LED.search(a), LED.search(b)
            # (one between two that change is written again too)
            if not p or not q or p[1] != q[1] or a == b and not (p[2] and was[:k] != new.split("\n")[:k] and was[k:] != new.split("\n")[k:]):
                continue
            dot = ". " if p[2] else "."
            if p[2] and len(wide) == len(rows):     # as many as there is room for, and blanks for what is left
                size, end = span["size"], b[q.end(1):].strip()
                b, blank = b[:q.start(1)].rstrip() + " ", text_width(font := self._font_for(page, span, a + b, {}), " ", size)
                free = wide[k] - text_width(font, b + end, size)
                many = max(int(free / text_width(font, dot, size)), 3)
                rows[k] = b + dot * many + " " * max(int((free - many * text_width(font, dot, size)) / blank), 0) + end
                continue
            font = self._font_for(page, span, a + b, {})
            more = text_width(font, b, 10) - text_width(font, a, 10)
            many = max(len(q[1]) // len(dot) - round(more / text_width(font, dot, 10)), 3)
            rows[k] = b[:q.start(1)] + dot * many + b[q.end(1):]
        return "\n".join(rows)

    def edit_block(self, index, block_ref, new_text, style=None, checkpoint=True, room=None, was=None):
        """Replace the text of a block like a word processor: only the lines that
        change are rewritten, inline styles are preserved, paragraphs re-wrap.
        style: optional overrides {family, size, color, bold, italic, align} for the whole block, or
        scale, how large its letters become. room: (right, bottom) not to be crossed; when the text
        would, NoRoom is raised and nothing changes. was: the text it must have now (texts near each
        other are divided in another way when one of them changes)."""
        from .looks import against_right
        style = {k: v for k, v in (style or {}).items() if v not in (None, "", "Originale")}
        new_text = new_text.replace("\r", "")
        with self.lock:
            page = self.doc[index]
            b, lines = self._raw_block(page, block_ref)
            if not lines:
                raise RuntimeError("Questo testo non è modificabile (ruotato).")
            brect = _shown(page, b["bbox"])
            self._spans_of(page, lines)
            for l in lines:
                l["spans"], l["base"] = risen(l["spans"])
            # the edges of the words, without the spaces at the end of the lines
            for l in lines:
                ends = [sp["xs"][k][1] for sp in l["spans"] for k, c in enumerate(sp["text"]) if c != " " and sp.get("xs")]
                l["ink"] = fitz.Rect(l["bbox"].x0, l["bbox"].y0, max(ends) if ends else l["bbox"].x1, l["bbox"].y1)
            brect.x1 = max(l["ink"].x1 for l in lines)
            old, old_styles, starts = self._paragraph(lines, brect)
            if was is not None and _letters(old) != _letters(was):
                raise RuntimeError("Il testo è cambiato nel frattempo: riprova.")
            if was and "\n" in was and "\n" not in old.strip() and new_text.count("\n") == was.count("\n"):
                new_text = re.sub(r"\s*\n\s*", " ", new_text)                 # (pieces of one line, that were read as a line each)
            if old[:1] == " " and new_text[:1].strip():
                new_text = old[:len(old) - len(old.lstrip(" "))] + new_text       # (the room after a coloured mark)
            if new_text == old and not style:
                return self.blocks(index)
            begin = [0] + [m.end() for m in re.finditer("\n", old)] + [len(old) + 1]          # (each line of old, the pieces it has on the page)
            rows = [[l["ink"] for l, s in zip(lines, starts) if a <= s < z] or [brect] for a, z in zip(begin, begin[1:])]
            new_text = self._dots_again(page, lines[0]["spans"][0], old, new_text, [max(r.x1 for r in row) - min(r.x0 for r in row) for row in rows])
            if F.why_not(new_text):
                raise RuntimeError(F.why_not(new_text))
            cells = not style and self._edit_cells(index, page, lines, starts, old, new_text, checkpoint)
            if cells:
                return {**self.blocks(index), "warning": cells.get("warning", "")}
            if checkpoint:
                self._checkpoint(index)

            # carry styles through the edit
            trace = MK.Trace(old, new_text)
            p = trace.head
            styles = trace.styles(old_styles) if old_styles else [lines[0]["spans"][0]] * len(new_text)
            shift = len(new_text) - len(old)

            # geometry
            first = lines[0]["spans"][0]
            if "rise" in first:                         # the number of a note comes first
                main = max(lines[0]["spans"], key=lambda q: q["size"])
                first = dict(first, size=main["size"], origin=(first["origin"][0], lines[0]["base"]))
            size_ratio = (style["size"] / first["size"]) if style.get("size") else style.get("scale", 1.0)
            if len(lines) > 1:
                lh = (lines[-1]["base"] - first["origin"][1]) / (len(lines) - 1)
            else:
                lh = first["size"] * 1.22
            lh *= size_ratio
            single = len(lines) == 1
            # a list or an address, no line of which goes on in the next: a longer one has the page
            rows = [l["base"] for l in lines]
            loose = single or all(old[st - 1] == "\n" for st in starts[1:]) and all(
                b - a > min(l["spans"][0]["size"], m["spans"][0]["size"]) * 0.8 for a, b, l, m in zip(rows, rows[1:], lines, lines[1:]))
            restyle = bool(style)
            first_dirty = 0 if restyle else max(0, max(j for j, st in enumerate(starts) if st <= p))
            # a change that touches the start of a line can pull words back onto the previous line
            if not restyle and first_dirty > 0 and p - starts[first_dirty] < 1:
                first_dirty -= 1

            # a paragraph whose lines reach both edges: the lines written again do too
            edges = [abs(l["ink"].x1 - brect.x1) < 1.2 and l["ink"].x0 - brect.x0 < first["size"] * 4 for l in lines]
            stretched = False
            if len(lines) == 2 and edges[0]:                # one full line only: its spaces tell
                gaps = [sp["xs"][k + 1][2] - sp["xs"][k][1]
                        for sp in lines[0]["spans"] if sp.get("xs") and not sp.get("track") for k in range(1, len(sp["text"].rstrip()) - 1) if sp["text"][k] == " "]
                stretched = bool(gaps) and abs(float(np.median(gaps))) > first["size"] * 0.03 and max(gaps) - min(gaps) < first["size"] * 0.05
            else:                                           # lines full by chance have the same spaces
                wide = [float(np.median(g)) for l, full in zip(lines, edges) if full
                        for g in [[sp["xs"][k + 1][2] - sp["xs"][k - 1][1] for sp in l["spans"] if sp.get("xs") and abs(sp["size"] - first["size"]) < 0.1
                                   for k in range(1, len(sp["text"].rstrip()) - 1) if sp["text"][k] == " "]] if g]
                if len(wide) > 1 and max(wide) - min(wide) < first["size"] * 0.008:
                    edges = []
            edges = edges if not style.get("align") and (sum(edges) > 1 or stretched) and sum(edges) * 2 >= len(lines) - 1 else []

            # centred or against the right edge: every line, also one as wide as the paragraph
            seen = {self._align(l["ink"], brect) for l in lines if brect.width - l["ink"].width >= 13}
            common = seen.pop() if len(seen) == 1 and all(b > a for a, b in zip(rows, rows[1:])) else None
            # (lines almost as wide as each other, too: none begins where the others do)
            mid = [(l["ink"].x0 + l["ink"].x1) / 2 for l in lines]
            left, right = [l["ink"].x0 for l in lines], [l["ink"].x1 for l in lines]
            boxed = lambda: any(r.contains(brect) and abs(r.x0 + r.x1 - 2 * mid[0]) < 2 and r.x0 < brect.x0 - 3 and r.height < brect.height * 4      # noqa: E731
                                for r in (_shown(page, d["rect"]) for d in PG.seen(page)))
            # (two lines in a box, as long as each other by chance, under a title in the middle of it)
            twins = lambda: len(lines) == 2 and boxed() and any(                # noqa: E731
                abs(r.x0 + r.x1 - 2 * mid[0]) < 1.2 and abs(r.x0 - brect.x0) > 5 and -0.4 * first["size"] < brect.y0 - r.y1 < first["size"] and r.y0 < brect.y0
                for r in (_shown(page, o["bbox"]) for o in self._text_blocks(page) if o.get("type") == 0))
            if len(lines) > 1 and max(mid) - min(mid) < 1 and (min(max(left) - min(left), max(right) - min(right)) > (1.5 if len(lines) > 2 else 0.8) or twins()) and not style.get("align") \
                    and (len(lines) > 2 or not common and (boxed() or any(
                        abs(r.x0 + r.x1 - 2 * mid[0]) < 1.2 and abs(r.x0 - brect.x0) > 5 and max(r.y0 - brect.y1, brect.y0 - r.y1) < first["size"] and not r.intersects(brect + (0, 2, 0, -2))
                        for r in (_shown(page, o["bbox"]) for o in self._text_blocks(page) if o.get("type") == 0)))):
                common, edges = "center", []
            elif len(lines) == 2 and not common and not style.get("align") and "\n" in old and new_text.count("\n") == 1 and abs(mid[0] - mid[1]) < 0.5 and abs(left[0] - left[1]) > 0.8 and rows[1] > rows[0] \
                    and brect.x0 > page.rect.x1 * 0.5 and abs(brect.x1 - max(_shown(page, o["bbox"]).x1 for o in self._text_blocks(page) if o.get("type") == 0)) < 1.5:
                # who signs, one line in the middle of the other and the longer one against the margin: they grow towards the left
                common, edges, at = "center", [], new_text.index("\n")
                need = max(self._measure(page, self._runs(new_text[a:b], styles[a:b]), style) for a, b in ((0, at), (at + 1, len(new_text))))
                brect.x0 = min(brect.x0, brect.x1 - need)
            elif not common and not style.get("align") and all(b > a for a, b in zip(rows, rows[1:])) and against_right([l["ink"] for l in lines]):
                common, edges = "right", []
            # beside the big first letter of an article, and then under it: from the left edge
            capped = next((k for k, x in enumerate(left) if x < left[0] - 1), 0)
            capped = capped if capped and (common != "right" or edges) and left[0] - brect.x0 > first["size"] * 1.2 and max(left[:capped]) - min(left[:capped]) < 1 \
                and max(left[capped:]) - brect.x0 < 1 and all(b > a for a, b in zip(rows, rows[1:])) and capped > 1 else 0
            if len(lines) == 2 and not style.get("align") and (max(left) - min(left) > 4 or any(re.fullmatch(r"[\s_]{6,}", l["text"]) for l in lines)) and brect.x0 > page.rect.x1 * 0.5 \
                    and max(right) - min(right) < 1.5 and brect.x1 > max(_shown(page, o["bbox"]).x1 for o in self._text_blocks(page) if o.get("type") == 0) - first["size"] * 0.4:
                common, edges = "right", []                     # who signs, against the right margin
            # a paragraph with its first line set in
            wider_spaces = lambda l: (r := sorted((sp["xs"][k + 1][0] - sp["xs"][k - 1][1]) / max(sp["xs"][k][1] - sp["xs"][k][0], 0.1) for sp in l["spans"]        # noqa: E731
                                                  if sp.get("xs") for k in range(1, len(sp["text"].rstrip()) - 1) if sp["text"][k] == " ")) and r[len(r) // 2] > 1.03
            set_in = len(lines) > 1 and old[starts[1] - 1] != "\n" and 4 < left[0] - left[1] < first["size"] * 6 and max(left[1:]) - brect.x0 < 1.5 \
                and brect.x1 - right[0] < first["size"] * 6 and (brect.width > first["size"] * (25 if len(lines) == 2 and old[:1] != " " else 12)
                                                                 or left[0] - left[1] < first["size"] * 2.5 and all(map(wider_spaces, lines))          # (it goes on in the next column)
                                                                 or left[0] - left[1] < first["size"] * 2.5 and brect.width > first["size"] * 12 and sum(        # (in a narrow column)
                                                                     abs(_shown(page, l["bbox"]).x0 - left[1]) < 0.8 for o in self._text_blocks(page) if o.get("type") == 0 and len(o["lines"]) > 2 for l in o["lines"]) > 2)
            if not style.get("align") and (capped or set_in or LIST_MARK.match(lines[0]["text"]) and len(left) > 1 and left[1] - left[0] > first["size"] * 0.4):
                common = None                                   # (nor is the item of a list in the middle)
                plain = True
            else:
                plain = False

            # the last line may be the widest: the column is as wide as the paragraphs around it
            edge = brect.x1
            if not edges and common in (None, "left") and len(lines) > 1:
                boxes = [(_shown(page, o["bbox"]), len(o["lines"])) for o in self._text_blocks(page) if o.get("type") == 0]
                # (a photograph beside it stops it as another text does)
                shapes = [_shown(page, d["bbox"]) for d in PG.pictures(page)] + [r for r in (_shown(page, d["rect"]) for d in PG.seen(page)) if r.width > 12 and r.height > 12]
                beside = min([r.x0 - 6 for r in [r for r, _ in boxes] + shapes if r.x0 > brect.x1 and r.y0 < brect.y1 and r.y1 > brect.y0],
                             default=page.rect.x1 - 18)
                edge = max([edge] + [r.x1 for r, n in boxes if n > 1 and abs(r.x0 - brect.x0) < 2 and r.x1 < beside])

            # where the lines of each paragraph (or item of a list) begin, and against which edge
            parts = []                                          # (first character, x of each line, edge)
            for k, l in enumerate(lines):
                if k == 0 or old[starts[k] - 1] == "\n" or not style.get("align") and not common and self._align(l["ink"], brect) != "left" \
                        and not plain and not LIST_MARK.match(lines[0]["text"]):
                    # (an item of a list as long as to stand in the middle by chance: the one beside it begins where it does)
                    item = LIST_MARK.match(lines[0]["text"]) and any(0 <= n < len(lines) and abs(lines[n]["ink"].x0 - l["ink"].x0) < 0.6 for n in (k - 1, k + 1))
                    parts.append((starts[k], [], "left" if plain or item else self._align(l["ink"], brect), l))
                parts[-1][1].append(l["spans"][0]["origin"][0])

            # some short lines ended by hand (the number and the date of a letter), the longest against the margin: a longer one moves them to the left
            if 1 < len(lines) < 6 and loose and common in (None, "left") and not style.get("align") and new_text.count("\n") == len(lines) - 1 == old.count("\n") and len(parts) == len(lines) \
                    and max(left) - min(left) < 1 and brect.x0 > page.rect.x1 * 0.5 and not any(LIST_MARK.match(l["text"]) for l in lines):
                others = [_shown(page, l["bbox"]) for o in self._text_blocks(page) if o.get("type") == 0 for l in o["lines"]]
                ends = [0, *(k + 1 for k, c in enumerate(new_text) if c == "\n"), len(new_text) + 1]
                more = max(self._measure(page, self._runs(new_text[a:b - 1].rstrip(" "), styles[a:b - 1]), style) for a, b in zip(ends, ends[1:])) + 0.5 - brect.width
                free = brect.x0 - max([r.x1 for r in others if r.x1 < brect.x0 and r.y0 < brect.y1 and r.y1 > brect.y0], default=18) - first["size"]
                if 0.5 < more < free and abs(brect.x1 - max(r.x1 for r in others)) < 1.5 and page.rect.x1 - brect.x1 < min(r.x0 for r in others) + first["size"] \
                        and not any(brect.x0 - more - 1 < x < brect.x0 + 1 and y0 < brect.y1 and y1 > brect.y0 for x, y0, y1 in PG.bars(page)):           # (nor out of its cell)
                    for part in parts:
                        part[1][0] -= more
                    brect.x0, first_dirty, restyle = brect.x0 - more, 0, True

            # pieces side by side, on the same row: each stays where it is, however long
            cells = any(abs(b - a) < first["size"] * 0.5 for a, b in zip(rows, rows[1:])) or any(         # (a small word beside a big number, half way up)
                l["ink"].x1 < m["ink"].x0 and (abs(l["ink"].y0 + l["ink"].y1 - m["ink"].y0 - m["ink"].y1) < 4 or min(l["ink"].y1, m["ink"].y1) - max(l["ink"].y0, m["ink"].y0) > 0.6 * min(l["ink"].height, m["ink"].height))
                for l, m in zip(lines, lines[1:]))
            if cells:
                inner = [b - a for a, b, st in zip(rows, rows[1:], starts[1:]) if old[st - 1] != "\n" and b - a > first["size"] * 0.6]
                lh = min(inner or [b - a for a, b in zip(rows, rows[1:]) if b - a > first["size"]], default=first["size"] * 1.22) * size_ratio
            sets, frames = {}, []
            if (single or cells) and not style.get("align") and (not LIST_MARK.match(lines[0]["text"]) or single and brect.x0 > page.rect.width * 0.5 and lines[0]["text"].strip()[0] in "\u2013\u2014-"):
                texts = [_shown(page, l["bbox"]) for o in self._text_blocks(page) if o.get("type") == 0 for l in o["lines"]]
                sets = {part[0]: self._how_set(page, part[3]["ink"], texts) for part in parts}
                for part in parts[1:]:          # (the number of the page, against the right margin, far from what the foot begins with)
                    ink = part[3]["ink"]
                    row = [q[3]["ink"] for q in parts if q is not part and abs(q[3]["base"] - part[3]["base"]) < first["size"] * 0.5]
                    ends = [_shown(page, l["bbox"]).x1 for o in self._text_blocks(page) if o.get("type") == 0 and len(o["lines"]) > 1 for l in o["lines"]] \
                        + [r.x1 for r in (_shown(page, d["rect"]) for d in PG.seen(page)) if r.height < 3 and r.width > page.rect.width * 0.5]
                    if row and max(q.x1 for q in row) < ink.x0 - first["size"] * 8 and sets.get(part[0]) != "center" and sum(abs(e - ink.x1) < 1 for e in ends if e > page.rect.width * 0.8) > 1 \
                            and max(ends) < ink.x1 + 5:
                        sets[part[0]] = "right"
                if single and sets[parts[0][0]] in ("center", "right"):
                    common = sets[parts[0][0]]
                    frames = [r for r in (_shown(page, d["rect"]) for d in PG.seen(page)) if r.contains(brect) and r.height > brect.height]
            until = {}                                          # what stands alone under them (the text of a card) keeps its width
            for k, part in enumerate(parts if cells else ()):
                mine = [i for i, st in enumerate(starts) if part[0] <= st < (parts[k + 1][0] if k + 1 < len(parts) else len(old) + 1)]
                if any(abs(rows[i] - rows[n]) < first["size"] * 0.5 for i in mine for n in range(len(rows)) if n not in mine):
                    if rows[mine[-1]] - rows[mine[0]] > first["size"] * 0.5 and part[3]["ink"].x0 == max(l["ink"].x0 for i, l in enumerate(lines) if i not in mine or i == mine[0]):
                        until[part[0]] = brect.x1           # the words of an item, beside its number: they go on under themselves
                    continue
                inside = min((r for r in (_shown(page, d["rect"]) for d in PG.seen(page)) if r.contains(brect) and r.width < page.rect.width * 0.8), key=abs, default=None)
                if inside or rows[mine[-1]] - rows[mine[0]] > first["size"] * 0.5:
                    until[part[0]] = max(brect.x1, inside.x1 - min(brect.x0 - inside.x0, 12) if inside else 0)
            pieces = [0] + [k + 1 for k, c in enumerate(new_text) if c == "\n"]
            below = {}                                          # lines added under each piece

            def part_of(at):
                if len(pieces) == len(parts):
                    return parts[pieces.index(at)] if at in pieces else parts[0]
                was = next((o for o in trace.origin[at:] if o is not None), len(old))
                return max((q for q in parts if q[0] <= was), key=lambda q: q[0])

            # one line near the edge of the page (a page number, a date) that grows: under it there is
            # no room, so it begins further left, and higher when even so it does not fit
            up = 0.0
            if single and (style.get("align") or common or parts[0][2]) == "left":
                def fits(x):
                    pos, rows, wide = 0, 0, 0
                    while pos < len(new_text):
                        end, nxt = self._take_line(page, new_text, styles, pos, max(page.rect.x1 - 36 - x, brect.x1 - x + 1.5, 30), style)
                        wide = max(wide, self._measure(page, self._runs(new_text[pos:end].rstrip(" "), styles[pos:end]), style))
                        pos, rows = nxt, rows + 1
                    low = first["origin"][1] + (rows - 1) * lh + first["size"] * size_ratio * 0.25 - max(page.rect.y1 - 3, brect.y1 + 1)
                    return x + wide > max(page.rect.x1 - 4, brect.x1 + 1.5), max(low, 0.0)      # (too wide, too low by)
                x = parts[0][1][0]
                if any(fits(x)):
                    tries = {t: fits(t) for t in [x] + [x - k for k in range(12, int(x - 18), 12)] + [min(x, 18)]}
                    x = min(tries, key=lambda t: (tries[t][0], round(tries[t][1]), -t))      # as little as needed
                    parts[0][1][0], up = x, max(min(tries[x][1], first["origin"][1] - first["size"] * size_ratio), 0)

            def begin(at, nth):
                """x and edge of the nth line of the paragraph that begins at this character."""
                part = part_of(at)
                xs, x = part[1], part[1][0]
                if nth and len(xs) > 1:
                    x = xs[min(nth, len(xs) - 1)]
                elif nth and LIST_MARK.match(part[3]["text"]):
                    # under the words of the item, as the others do
                    x += next((q[1][1] - q[1][0] for q in parts if len(q[1]) > 1), 0)
                if nth and size_ratio != 1 and LIST_MARK.match(part[3]["text"]):
                    x = xs[0] + (x - xs[0]) * size_ratio
                return x, part[2]

            # paragraphs with some room between them: that room stays between them, however many lines each has now
            within, between = ([b - a for a, b, st in zip(rows, rows[1:], starts[1:]) if (old[st - 1] == "\n") == hard] for hard in (False, True))
            steps = within and between and not cells and not capped and max(within) - min(within) < 0.6 and max(between) - min(between) < 0.6 and min(between) > max(within) + 0.6
            y = None
            # (the rows of a list, each over a line of its own: smaller letters stay in their rows)
            pitch = size_ratio
            if size_ratio < 1 and len(lines) > 1 and not cells and new_text.count("\n") == old.count("\n") == len(lines) - 1:
                from .looks import _drawn
                under = [r.y0 for r, _, _ in _drawn(page)[0] if r.x0 < brect.x0 + 3 and r.x1 > brect.x1 - 3]
                if all(any(a < q < b for q in under) for a, b in zip(rows, rows[1:])):
                    pitch = 1

            writers, redact, lo, hi = [], [], None, None
            pos = starts[first_dirty]
            j = first_dirty
            top = new_text.rfind("\n", 0, pos) + 1               # the paragraph it is in, and which line of it
            nth = sum(top <= st < pos for st in starts)
            if cells and nth:
                # (its number is a piece of its own, on the same row)
                begun = next(i for i, st in enumerate(starts) if st >= top)
                below[part_of(top)[0]] = sum(b - a > first["size"] * 0.5 for a, b in zip(rows[begun:first_dirty], rows[begun + 1:first_dirty + 1])) - 1
            while pos < len(new_text) or j == first_dirty:
                if steps and y is not None:
                    y += (between if new_text[pos - 1] == "\n" else within)[0] * size_ratio
                elif j < len(lines):
                    L = lines[j]
                    y = first["origin"][1] + (L["base"] - first["origin"][1]) * pitch
                else:
                    y = first["origin"][1] + (lines[-1]["base"] - first["origin"][1]) * size_ratio \
                        + lh * (j - len(lines) + 1)
                if pos == 0 or new_text[pos - 1] == "\n":
                    top, nth = pos, 0
                x, align = begin(top, nth)
                nth += 1
                if capped:
                    x = left[0] if y < rows[capped - 1] + 1 else brect.x0
                if cells:
                    part = part_of(top)
                    # an amount keeps its end in place, words their beginning
                    align = align if align == "right" and re.fullmatch(r"[\s\d.,%€$£+-]+([^\W\d_]{1,4}[²³]?)?\s*", part[3]["text"]) else sets.get(part[0]) or "left"
                    low = below[part[0]] = below.get(part[0], -1) + 1
                    y = first["origin"][1] + (part[3]["base"] - first["origin"][1]) * size_ratio + lh * low
                align = style.get("align") or common or align
                if align != "left":
                    x = brect.x0
                limit = max(page.rect.x1 - 36 - x, brect.x1 - x + 1.5) if loose or cells else (edge - x + 1.5)
                if single and align == "left" and not cells and brect.width > first["size"] * 25:       # a paragraph as the others of its column
                    column = [r.x1 for r in (_shown(page, o["bbox"]) for o in self._text_blocks(page) if o.get("type") == 0 and len(o["lines"]) > 1)
                              if abs(r.x0 - brect.x0) < 1 and r.x1 > brect.x1 - 1.5]
                    limit = min(limit, max(column) - x + 1.5) if column else limit
                if cells and part[0] in until:
                    limit = until[part[0]] - x + 1.5
                if loose and not single and not cells and common in ("center", "right") and not style.get("align"):
                    # an address against the right margin, some lines in the middle: they grow towards the left too
                    if lo is None:
                        near = [q for q in (_shown(page, o["bbox"]) for o in self._text_blocks(page) if o.get("type") == 0)
                                if q.y0 < brect.y1 and q.y1 > brect.y0 and (q.x1 < brect.x0 + 1 or q.x0 > brect.x1 - 1)]
                        held = [r for r in (_shown(page, d["rect"]) for d in PG.seen(page)) if r.contains(brect) and r.height > brect.height]
                        lo = max([page.rect.x0 + 18] + [r.x0 + 3 for r in held] + [q.x1 + first["size"] for q in near if q.x1 < brect.x0 + 1])
                        hi = min([page.rect.x1 - 18] + [r.x1 - 3 for r in held] + [q.x0 - first["size"] for q in near if q.x0 > brect.x1 - 1])
                    middle = (brect.x0 + brect.x1) / 2
                    limit = max(2 * min(middle - lo, hi - middle) if common == "center" else brect.x1 - lo, brect.width + 1.5)
                if single and common and not style.get("align"):        # as much room on both sides, in the box it is in
                    lo, hi = max([page.rect.x0 + 18] + [r.x0 + 1 for r in frames]), min([page.rect.x1 - 18] + [r.x1 - 1 for r in frames])
                    middle = (brect.x0 + brect.x1) / 2
                    limit = max(2 * min(middle - lo, hi - middle) if common == "center" else brect.x1 - lo, brect.width + 1.5)
                lead, further = 0, 0.0                      # the item of a list: how far its words are from its sign
                # (or the number in a disc before a title, in a font or a colour of its own)
                inks = [s for s in part_of(top)[3]["spans"] if s["text"].strip()] if nth == 1 and align == "left" and not cells else []
                mark = _IN_DISC if len(inks) > 1 and inks[0]["text"].strip().isdigit() and (inks[0]["font"], inks[0]["color"]) != (inks[1]["font"], inks[1]["color"]) else LIST_MARK
                if len(inks) > 1 and len(part_of(top)[1]) > 1 and abs(part_of(top)[1][1] - inks[1]["bbox"][0]) < 1 and inks[1]["bbox"][0] - inks[0]["bbox"][2] > first["size"] * 0.5 and " " not in inks[0]["text"].strip():
                    mark = _AT
                elif len(inks) > 1 and re.fullmatch(r"\d{1,2}[.:]\d\d", inks[0]["text"].strip()) and inks[1]["bbox"][0] - inks[0]["bbox"][0] - self._measure(page, self._runs(inks[0]["text"].strip(), [inks[0]] * 5), {}) > first["size"] * 0.5:
                    mark = _AT                      # (the time of an event, with the text set in beside it)
                sign = mark.match(new_text, pos) if nth == 1 and align == "left" and not cells else None
                if sign and mark.match(part_of(top)[3]["text"]):
                    old_line, said = part_of(top)[3], 0
                    for s in old_line["spans"]:
                        if said > mark.match(old_line["text"]).end() + 1:
                            break                       # (the sign and the first words are one piece)
                        if said >= mark.match(old_line["text"]).end() > 0:
                            lead = sign.end() - pos
                            at = x + (s["origin"][0] - old_line["spans"][0]["origin"][0]) * (1 if mark is _AT else size_ratio)
                            further = at - x - self._measure(page, self._runs(new_text[pos:pos + lead], styles[pos:pos + lead]), style)
                            break
                        said += len(s["text"])
                    if further < 1:
                        lead, further = 0, 0.0
                limit = max(limit - further, 30)
                end, nxt = self._take_line(page, new_text, styles, pos, limit, style)
                # re-synchronised with the original layout? keep the rest untouched
                if not restyle and j > first_dirty and j < len(lines) and pos - shift == starts[j] \
                        and new_text[pos:] == old[starts[j]:]:
                    break
                runs = self._runs(new_text[pos:end].rstrip(" "), styles[pos:end])
                if j < len(lines):
                    redact.append(lines[j]["bbox"])
                w = self._measure(page, runs, style)
                own = part[3]["ink"] if cells else brect
                if lead and end > pos + lead:
                    head = self._runs(new_text[pos:pos + lead].rstrip(" "), styles[pos:pos + lead])
                    writers.append((x, y - up, head, 0.0, pos))
                    runs = self._runs(new_text[pos + lead:end].rstrip(" "), styles[pos + lead:end])
                    x += further + w - self._measure(page, runs, style)
                    w, pos = self._measure(page, runs, style), pos + lead
                if align == "center":
                    x = own.x0 + (own.width - w) / 2
                elif align == "right":
                    x = own.x1 - w
                wider = 0.0
                if any(edges[max(j - 1, 0):j + 1] or edges[-2:]) and nxt < len(new_text) and new_text[nxt - 1] != "\n":
                    gaps = sum(t.count(" ") for t, _ in runs)
                    wider = max((brect.x1 - x - w) / gaps, 0) if gaps and brect.x1 - x - w < brect.width * 0.35 else 0.0
                writers.append((x, y - up, runs, wider, pos))
                pos = nxt
                j += 1
                if pos >= len(new_text):
                    # the paragraph got shorter: clear the remaining old lines
                    for k in range(j, len(lines)):
                        redact.append(lines[k]["bbox"])
                    break
            if room:
                ends = [(x, y, x + self._measure(page, runs, style)) for x, y, runs, _, _ in writers]
                # the boxes to tick drawn between one word and the next
                from .looks import drawn_bullets
                ticks = [r for r, sign in drawn_bullets(page) if sign in "☐☑○●■"] if cells else []
                # (or the bar of a chart)
                held = [l["ink"] for l in lines]
                ticks += [r for d in PG.seen(page) if cells and d.get("fill") and min(d["fill"]) < 0.9 for r in [_shown(page, d["rect"])]
                          if r.height > 4 and r.width > 8 and r.x0 > brect.x0 and r.x1 < brect.x1 and r.height < brect.height * 2 and r.y1 > brect.y0 and not any(r.intersects(q) for q in held)]
                last = [x + self._measure(page, [(t.rstrip(), *more) if q == len(runs) - 1 else (t, *more) for q, (t, *more) in enumerate(runs)], style) for x, _, runs, _, _ in writers] if ticks else []
                if any(x < r.x0 < e + 1.5 and y - first["size"] < (r.y0 + r.y1) / 2 < y for (x, y, _), e in zip(ends, last) for r in ticks):
                    raise NoRoom("Il testo non entra nel suo spazio.")
                # (two pieces that were closer already, a sign in its square and what it says, may stay so)
                tall_ = lambda w: max((r[1]["size"] for r in w[2] if r[0].strip()), default=0) * size_ratio * 0.72        # noqa: E731
                apart = min([max(2, first["size"] * size_ratio * 0.45)] + [q["ink"].x0 - l["ink"].x1 - 0.5 for l in lines for q in lines if abs(l["base"] - q["base"]) < 1 and q["ink"].x0 > l["ink"].x1])
                if any(e > room[0] or y + first["size"] * size_ratio * 0.2 > room[1] for _, y, e in ends) \
                        or any(a[1] == b[1] and a[0] < b[0] < a[2] + apart for a in ends for b in ends if cells) \
                        or cells and any(p is not q and a[0] + 2 < b[0] < a[2] and abs(a[1] - b[1]) > 0.5 and a[1] > b[1] - tall_(q) and b[1] > a[1] - tall_(p)         # (large figures beside a name on two lines)
                                         for p, a in zip(writers, ends) for q, b in zip(writers, ends)) \
                        or cells and any(l["bbox"] not in redact and x + 2 < l["ink"].x0 < e and l["base"] - y > 0.5 and y > l["base"] - max(s["size"] for s in l["spans"]) * 0.72 for x, y, e in ends for l in lines) \
                        or cells and any(l["bbox"] not in redact and abs(l["base"] - y) < 1 and x < l["ink"].x0 < e + max(2, first["size"] * size_ratio * 0.45) for x, y, e in ends for l in lines):
                    raise NoRoom("Il testo non entra nel suo spazio.")
            gone = [l for l in lines if l["bbox"] in redact]
            marks = MK.find(page, gone, self.TEXT_FLAGS)
            LIFT.lines(page, gone, self.TEXT_FLAGS)
            tws = []
            for x, y, runs, wider, _ in writers:
                self._write_runs(page, tws, x, y, runs, style, wider)
            lean, o = lines[0].get("slope"), first["origin"]     # a label a little on a slant stays so
            pre = fitz.Matrix(1, 0, 0, 1, -o[0], -o[1]) * fitz.Matrix(lean.x, lean.y, -lean.y, lean.x, 0, 0) * fitz.Matrix(1, 0, 0, 1, *o) \
                if lean and abs(lean.y) > 2e-3 else None
            for tw in tws:
                _write_upright(page, tw, pre=pre and ~tw.ctm * pre * tw.ctm)

            def follow(m):
                """Where the words of an underline or of a link are now."""
                at = starts[lines.index(gone[m["line"]])]
                a, b = trace.at(at + m["first"], at + m["last"])
                m["k"] = size_ratio
                out = []
                for x, y, runs, wider, start in writers:
                    text = "".join(t for t, _ in runs)
                    i, e = max(a - start, 0), min(b - start, len(text))
                    while i < e and text[i] == " ":
                        i += 1
                    while i < e and text[e - 1] == " ":
                        e -= 1
                    if i >= e:
                        continue
                    to = lambda n: x + self._measure(page, self._runs(text[:n], styles[start:start + n]), style) + wider * text[:n].count(" ")
                    r, dy = m["rect"], lambda v: y + (v - m["base"]) * size_ratio
                    one = self._runs(text[i:i + 1], styles[start + i:start + i + 1])            # (with the room before it)
                    out.append((to(i + 1) - self._measure(page, one, style) + m["left"], dy(r.y0), to(e) + m["right"], dy(r.y1)))
                return out
            MK.place(page, marks, follow, _rgb(style["color"]) if style.get("color") else None)
            if any(l.get("item") for l in lines) and not page.rotation and not pre:
                self._dots_follow(page, lines, old, starts, pieces, trace, {start: y for _, y, _, _, start in reversed(writers)}, len(new_text), redact)
            whole = fitz.Rect(brect)
            for x, y, runs, wider, _ in writers:
                whole |= fitz.Rect(x, y - lh * 0.6, x + self._measure(page, runs, style) + wider * sum(t.count(" ") for t, _ in runs), y + lh * 0.3)
            self._keep_whole(page, whole, new_text)
            self._touch(index)
            res = self.blocks(index)
            res["box"] = list(whole)
            grown = len(writers) + first_dirty > len(lines)
            res["warning"] = "Il paragrafo è più lungo dell'originale: controlla che non si sovrapponga al testo sotto." \
                if grown and not single else None
            if not res["warning"]:
                near = [_shown(page, o["bbox"]) for o in self._text_blocks(page) if o.get("type") == 0]
                over = lambda a, b: (a & b).width > 1 and (a & b).height > min(a.height, b.height) * 0.3      # noqa: E731
                line = [fitz.Rect(x, y - first["size"] * size_ratio * 0.7, x + self._measure(page, runs, style), y) for x, y, runs, _, _ in writers]
                beside = any(over(a, b) for k, a in enumerate(line) for b in line[k + 1:] + [l["ink"] for l in lines if l not in gone]) if cells else False
                line = [r for r in line if r.x1 > brect.x1 + 1]
                if beside or any(over(r, q) and not over(brect, q) and not q.contains(r) for r in line for q in near):
                    res["warning"] = "Il testo è più lungo dell'originale e finisce sopra quello accanto."
            return res

    @staticmethod
    def _dots_follow(page, lines, old, starts, pieces, trace, rows, end, redact):
        """The dots drawn before the items of a list go where their items are now, and with one taken away
        goes its own. rows: {first character: how high} of the lines written again."""
        from .looks import drawn_bullets
        dots, todo, like, given = [r for r, _ in drawn_bullets(page)], {}, None, set()
        for k, l in enumerate(lines):
            if k and old[starts[k] - 1] != "\n" or l["bbox"] not in redact:
                continue
            q, high = l["bbox"], l["bbox"].height
            own = [r for r in dots if 0 < q.x0 - r.x1 < high * 1.6 and q.y0 + high * 0.2 < (r.y0 + r.y1) / 2 < q.y1 - high * 0.1]
            if not own:
                continue
            stop = next((s for s, m in zip(starts[k + 1:], lines[k + 1:]) if old[s - 1] == "\n"), len(old) + 1)
            at = next((a for a, b in zip(pieces, pieces[1:] + [end + 1]) if any(o is not None and starts[k] <= o < stop - 1 for o in trace.origin[a:b])), None)
            like, given = like or (own[0], l["base"]), given | {at}
            y = min((v for s, v in rows.items() if at is not None and s >= at and s < next((p for p in pieces if p > at), end + 1)), default=None)
            if at is None and k:
                todo.setdefault(None, []).extend(own)
            elif y is not None and abs(y - l["base"]) > 0.3:
                todo.setdefault(round(y - l["base"], 2), []).extend(own)
        drawn = PG.seen(page)
        look = next((d for d in drawn if like and d.get("fill") and max(abs(a - b) for a, b in zip(_shown(page, d["rect"]), like[0])) < 0.2), None)
        for a, b in zip(pieces, pieces[1:] + [end + 1]) if look else ():       # one more item, one more dot
            y = min((v for s, v in rows.items() if a <= s < b), default=None)
            if y is not None and a not in given and not any(o is not None for o in trace.origin[a:b - 1]):
                r = _unrot(page, like[0] + (0, y - like[1], 0, y - like[1]))
                (page.draw_oval if look["items"][0][0] == "c" else page.draw_rect)(r, color=None, fill=look["fill"])
        where = {}
        for dy, own in todo.items():                # (all found before any is moved)
            for k, d in enumerate(drawn):
                if any(max(abs(a - b) for a, b in zip(_shown(page, d["rect"]), r)) < 0.2 for r in own):
                    where.setdefault(dy, []).append(k)
        for dy, mine in sorted(where.items(), key=lambda t: t[0] is None):
            LIFT.drawings(page, mine, None if dy is None else fitz.Matrix(1, 0, 0, 1, 0, dy))

    @staticmethod
    def _shrink(r):
        h = r.height
        return fitz.Rect(r.x0, r.y0 + h * 0.18, r.x1, r.y1 - h * 0.18)

    @staticmethod
    def _align(line_rect, block_rect):
        if block_rect.width - line_rect.width < 6:
            return "left"
        lc, bc = (line_rect.x0 + line_rect.x1) / 2, (block_rect.x0 + block_rect.x1) / 2
        if abs(lc - bc) < 2.5 and line_rect.x0 - block_rect.x0 > 6:
            return "center"
        if abs(line_rect.x1 - block_rect.x1) < 2 and line_rect.x0 - block_rect.x0 > 6:
            return "right"
        return "left"

    def delete_block(self, index, block_id):
        with self.lock:
            page = self.doc[index]
            b, lines = self._raw_block(page, block_id)
            self._checkpoint(index)
            marks = MK.find(page, lines, self.TEXT_FLAGS)
            LIFT.lines(page, lines, self.TEXT_FLAGS)
            MK.place(page, marks, lambda m: [])
            self._touch(index)
            return self.blocks(index)

    def add_text(self, index, x, y, text, style):
        if F.why_not(text):
            raise RuntimeError("Calamo non sa scrivere in questo alfabeto.")
        with self.lock:
            page = self.doc[index]
            self._checkpoint(index)
            family = style.get("family") or "Arial"
            if family == "Originale":
                family = "Arial"
            font, _ = F.system_font(family, bool(style.get("bold")), bool(style.get("italic")))
            size = float(style.get("size") or 12)
            tw = fitz.TextWriter(page.rect, color=_rgb(style.get("color") or "#111111"))
            # it goes to a new line before the edge of the page, as in the box it was written in
            rows = text.replace("\r", "").split("\n")
            wide = page.rect.x1 - 10 - x
            longest = max((text_width(font, w, size) for r in rows for w in r.split()), default=0)
            if longest > wide:                                    # a word that does not fit there: further left
                wide = min(longest + 1, max(page.rect.x1 - 20, 20))
                x = max(page.rect.x1 - 10 - wide, page.rect.x0 + min(x, 10))
            rows = [q for r in rows for q in _rows(font, r, size, wide)]
            y = max(min(y, page.rect.y1 - 6 - size * 1.25 * len(rows)), min(y, 6))
            widths = [text_width(font, r.rstrip(), size) for r in rows]
            side = {"center": 0.5, "right": 1}.get(style.get("align"), 0)       # in the box as wide as its longest row
            for k, line in enumerate(rows):
                _append_words(tw, (x + (max(widths) - widths[k]) * side, y + size * 0.8 + size * 1.25 * k), line, font, size)
            _write_upright(page, tw)
            self._touch(index)
            return self.blocks(index)

    def erase_area(self, index, rect):
        """Whiteout an arbitrary area (paper colour) - useful for scans."""
        with self.lock:
            page = self.doc[index]
            r = fitz.Rect(rect)
            self._checkpoint(index)
            clear_text(page, [r])
            page.add_redact_annot(_to_text(page, r), fill=False)            # the links there
            _redact(page, keep_links=False, **dict(REDACT_KW, text=fitz.PDF_REDACT_TEXT_NONE))
            self._cover(page, r)
            self._touch(index)
            return self.blocks(index)

    # ------------------------------------------------------------------ search / replace
    def search(self, term):
        with self.lock:
            hits, term = [], (term or "").translate(_PASTED)
            if not term:
                return hits
            # (the apostrophe and the quotes of the keyboard are not those of a book)
            curly = re.sub(r'(^|[\s(])"', "\\1\u201c", term.replace("'", "\u2019")).replace('"', "\u201d")
            plain = term.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
            terms = list(dict.fromkeys((term, curly, plain)))
            for i, page in enumerate(self.doc):
                for r in [r for t in terms for r in page.search_for(t, flags=SEARCH_FLAGS)] + PG.wide_words(page, term):
                    r = _shown(page, r)
                    hits.append({"page": i, "bbox": [r.x0, r.y0, r.x1, r.y1], "kind": "text"})
                for j, l in enumerate(self.ink.get(i, [])):
                    for bbox, fuzzy in _find_in_line(l, term):
                        hits.append({"page": i, "bbox": bbox, "kind": "ink", "id": j, "fuzzy": fuzzy})
            return hits

    def replace_all(self, term, repl, progress=None):
        with self.lock:
            term = (term or "").translate(_PASTED)
            if not term:
                return {"count": 0, "info": self.info()}
            count, touched, look = 0, [], typed(term)
            swap = lambda t: look.sub(lambda m: in_its_place(m.group(), term, repl), t)       # noqa: E731
            self._checkpoint()
            for i, page in enumerate(self.doc):
                if progress:                        # (stopped by the user, the caller puts everything back)
                    progress(i, len(self.doc))
                targets = []
                for b in self._text_blocks(page, fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES):
                    if b.get("type") != 0:
                        continue
                    # the text as edit_block sees it: invisible or rotated text is not editable
                    lines = self._line_list(b, page)
                    if not lines:
                        continue
                    txt, _, _ = self._paragraph(lines, _shown(page, b["bbox"]))
                    if look.search(txt):
                        targets.append((list(_shown(page, b["bbox"])), txt))
                for bbox, txt in targets:
                    try:
                        self.edit_block(i, bbox, swap(txt), checkpoint=False)
                    except RuntimeError:
                        continue                    # this block could not be changed: the next ones still are
                    count += len(look.findall(txt))
                    touched.append(i)
                n = self._replace_in_comments(self.doc[i], look, swap)
                if n:
                    count += n
                    touched.append(i)
                    self._touch(i)
            if not touched:
                self.undo_stack.pop()
            return {"count": count, "info": self.info()}

    def _replace_in_comments(self, page, look, swap):
        """The same in the filled fields, the text boxes and the notes. How many."""
        from .pdftools import update_field
        n = 0
        for w in list(page.widgets() or []):
            v = w.field_value
            if w.field_type != fitz.PDF_WIDGET_TYPE_TEXT or not isinstance(v, str) or not look.search(v) or (w.field_flags or 0) & 1:       # (1: read only)
                continue
            w.field_value = swap(v)
            update_field(w)
            n += len(look.findall(v))
        for a in list(page.annots()):
            v = a.info.get("content") or ""
            if a.type[1] in ("Stamp", "Popup", "Link", "Widget", "Redact") or not look.search(v):
                continue
            PG.rewrite(a, swap(v))
            n += len(look.findall(v))
        return n

    # ------------------------------------------------------------------ ink / handwriting
    def _ink_public(self, index):
        out = []
        for j, l in enumerate(self.ink.get(index, [])):
            out.append({"id": j, "bbox": l["bbox"], "text": l["text"], "raw": l["raw"],
                        "source": l["source"], "doubt": l["doubt"], "synthetic": l.get("synthetic", False),
                        "kind": l.get("kind", "hand"), "style": l.get("style")})
        return out

    def _result(self, index, sid=None, learn=True, **extra):
        """What the UI needs after a change: the lines, and the writings of the page."""
        return {"ink": self._ink_public(index), **self.hand_info(index, sid, learn), **extra}

    def learn_page(self, index):
        """Learn the letters of a page read with analyze() (if not learned yet): the panel
        asks for it right after the text is shown. One writing at a time, letting go of the
        document in between, so the window stays free. Returns the writings of the page."""
        with self.lock:
            todo = self.__dict__.setdefault("_to_learn", set())
            sids, pw = [], None
            if index in todo:
                if self.ink.get(index):
                    pw = self.writings(index, learn=False)
                    sids = list(pw.libs)
                if not sids:
                    todo.discard(index)
            gen = self.doc_gen
        # the page stays to be learned until every writing is: an edit made in between
        # learns what is still missing itself (see writings)
        for k, sid in enumerate(sids):
            with self.lock:
                if self.doc_gen != gen or index not in self._to_learn or self.hands.get(index) is not pw:
                    break
                self._relearn(index, {sid})
                if k == len(sids) - 1:
                    self._to_learn.discard(index)
        with self.lock:
            return {**self.hand_info(index), "learned": True}

    def _doc_words(self, index):
        """Words already on the page (digital text and confirmed readings): the dictionary
        prefers them, so names and terms of the document are read the same everywhere."""
        words = set()
        try:
            for w in self.doc[index].get_text("words"):
                words.add(w[4].lower().strip(".,;:!?()\"'"))
        except Exception:
            pass
        for lines in self.ink.values():
            for l in lines:
                if l.get("source") == "user":
                    words.update(t.lower().strip(".,;:!?()\"'") for t in l["text"].split())
        return words

    def analyze(self, index, lang=None, include_native=False, reader=None, cancelled=None):
        """Read a page. The slow part (OCR, handwriting model) runs WITHOUT the document lock,
        so the user can keep scrolling and working while pages are being read."""
        with self.lock:
            gen = self.doc_gen
            job = prepare_page(self.doc[index], include_native)
            version = self.page_versions.get(index, 0)
            prefer = self._doc_words(index)
        lines = read_page(job, self.learning, lang, reader, LEXICON, prefer, cancelled)
        with self.lock:
            if self.doc_gen != gen:
                raise RuntimeError("Il documento è cambiato durante la lettura.")
            if self.page_versions.get(index, 0) != version:
                raise RuntimeError(f"La pagina {index + 1} è stata modificata durante la lettura: leggila di nuovo.")
            # what the user said is not writing stays out; what they outlined by hand stays in
            lines = [l for l in lines if not self._is_ignored(index, l["bbox"])]
            kept = [l for l in self.ink.get(index, []) if l.get("marked") and l.get("feat")]
            lines = [l for l in lines if not any(_overlap(l["bbox"], k["bbox"]) > 0.5 for k in kept)] + kept
            old, old_lines = self.hands.get(index), self.ink.get(index, [])
            pw = self.hands[index] = PageWritings()
            # lines written the same way (same pen, stroke, slant, size) belong to one writing
            groups = WR.group([l["feat"] for l in lines], boxes=[l["bbox"] for l in lines]) if lines else []
            for g in sorted(set(groups)):
                members = [l for l, k in zip(lines, groups) if k == g]
                # printed or handwritten is decided for the whole writing, so it is coherent
                score = float(np.mean([l["handScore"] for l in members]))
                kind = "hand" if score >= PRINT_BELOW else "print"
                feat = WR._mean([l["feat"] for l in members])
                sid = pw.new(kind, feat)
                for l in members:
                    l["style"], l["kind"] = sid, kind
            self.ink[index] = lines
            self._carry_over(old, pw, old_lines, lines)
            # the letters of the writings are learned when they are first needed (rewriting,
            # the panel of the letters: see learn_page), not before the text is shown
            self.__dict__.setdefault("_to_learn", set()).add(index)
            return self._result(index, learn=False, read=sum(1 for l in lines if l["source"] != "unread"),
                                model=sum(1 for l in lines if l["source"] == "model"))

    def _is_ignored(self, index, bbox):
        return any(_overlap(bbox, r) > 0.6 for r in self.ignored.get(index, []))

    def remove_ink(self, index, line_id):
        """'This is not writing': the line goes, and a new reading will not bring it back."""
        with self.lock:
            lines = self.ink.get(index, [])
            line = lines[line_id]
            if line.get("synthetic"):
                raise RuntimeError("Questa riga è stata scritta con Calamo: per toglierla usa la gomma.")
            self._checkpoint(index)
            del lines[line_id]
            self.ignored.setdefault(index, []).append(list(line["bbox"]))
            self._lines_removed(index, [line_id])
            self._relearn(index)
            self.writings(index).drop_empty({l.get("style") for l in lines})
            return self._result(index)

    def _lines_removed(self, index, removed):
        """Letters marked on the lines that follow keep pointing to their own line."""
        removed = sorted(removed)
        for lib in self.writings(index).libs.values():
            for ch in list(lib.manual):
                gs = []
                for g in lib.manual[ch]:
                    if g.src and g.src[0] == "manual":
                        if g.src[1] in removed:
                            continue
                        g.src = ("manual", g.src[1] - sum(1 for r in removed if r < g.src[1]))
                    gs.append(g)
                if gs:
                    lib.manual[ch] = gs
                else:
                    del lib.manual[ch]
            lib._font = None

    def mark_ink(self, index, rect, lang=None, reader=None):
        """Writing the reading missed, outlined by the user: read it and add it to the page,
        in the writing of the person whose hand it looks like."""
        with self.lock:
            gen = self.doc_gen
            job = prepare_page(self.doc[index], True)
            prefer = self._doc_words(index)
            hs = [l["bbox"][3] - l["bbox"][1] for l in self.ink.get(index, []) if not l.get("synthetic")]
            line_h = float(np.median(hs)) if hs else None
        new = read_region(job, [rect], self.learning, lang, reader, LEXICON, prefer, line_h)
        with self.lock:
            if self.doc_gen != gen:
                raise RuntimeError("Il documento è cambiato durante la lettura.")
            self._checkpoint(index)
            lines = self.ink.setdefault(index, [])
            r = fitz.Rect(rect)
            # lines of the automatic reading inside the outline are replaced by it
            drop = [j for j, l in enumerate(lines) if not l.get("synthetic")
                    and r.contains(fitz.Point((l["bbox"][0] + l["bbox"][2]) / 2, (l["bbox"][1] + l["bbox"][3]) / 2))]
            if drop:
                for j in reversed(drop):
                    del lines[j]
                self._lines_removed(index, drop)
            self.ignored[index] = [g for g in self.ignored.get(index, []) if _overlap(g, list(rect)) < 0.3]
            pw = self.writings(index)
            cents = [(lib.feat, lib.kind) for lib in pw.libs.values() if lib.feat is not None]
            sids = [sid for sid, lib in pw.libs.items() if lib.feat is not None]
            added = []
            for l in new:
                i, d = WR.closest(l["feat"], cents) if cents else (None, None)
                if i is not None and d is not None and d < 1.3:
                    sid = sids[i]
                else:
                    sid = pw.new(l["kind"], l["feat"])
                    cents.append((l["feat"], l["kind"]))
                    sids.append(sid)
                l["style"], l["kind"] = sid, pw.get(sid).kind
                lines.append(l)
                added.append(len(lines) - 1)
            self._relearn(index)
            pw.drop_empty({l.get("style") for l in lines})
            return self._result(index, added=added)

    @staticmethod
    def _carry_over(old, pw, old_lines=(), lines=()):
        """Letters marked, names and loaded calligraphies survive a new reading of the page.
        A marked letter points to its line again: the new line in the same place, if any."""
        if not old:
            return
        moved = {}
        for j, l in enumerate(old_lines):
            best = max(((_overlap(l["bbox"], n["bbox"]), k) for k, n in enumerate(lines)), default=(0, None))
            moved[j] = best[1] if best[0] > 0.5 else None
        cents = [(lib.feat, lib.kind) for lib in pw.libs.values()]
        sids = list(pw.libs)
        for lib in old.libs.values():
            if not (lib.manual or lib.loaded or not lib.auto_name) or lib.feat is None or not cents:
                continue
            i, d = WR.closest(lib.feat, cents, lib.kind)
            if i is None or d > 1.5:
                continue
            new = pw.libs[sids[i]]
            for ch, gs in lib.manual.items():
                for g in gs:
                    if g.src and g.src[0] == "manual":
                        k = moved.get(g.src[1])
                        g.src = ("manual", k) if k is not None else None
                new.manual.setdefault(ch, []).extend(gs)
            if lib.loaded:
                new.loaded, new.loaded_name = lib.loaded, lib.loaded_name
                new.loaded_ink, new.loaded_height = getattr(lib, "loaded_ink", None), getattr(lib, "loaded_height", None)
            if not lib.auto_name:
                new.name, new.auto_name = lib.name, False

    def _relearn(self, index, sids=None):
        """Learn every writing of the page from its own lines only."""
        if sids is None:
            self.__dict__.setdefault("_to_learn", set()).discard(index)
        page = self.doc[index]
        pw = self.writings(index, learn=False)
        for sid, lib in pw.libs.items():
            if sids is not None and sid not in sids:
                continue
            lib.learn_lines(page, [(l, j) for j, l in enumerate(self.ink.get(index, [])) if l.get("style") == sid])

    # ------------------------------------------------------------------ writings of a page
    def writings(self, index, learn=True):
        """The writings (people, typefaces) of one page, created empty the first time; the
        letters of a page just read are learned here, the first time they are needed."""
        if index not in self.hands:
            self.hands[index] = PageWritings()
        if learn and index in self.__dict__.setdefault("_to_learn", set()):
            self._to_learn.discard(index)
            if self.ink.get(index):
                self._relearn(index)
        return self.hands[index]

    def _lib(self, index, sid=None, kind="hand"):
        """A writing by id, else the main one of that kind (created if the page has none)."""
        pw = self.writings(index)
        lib = pw.get(sid) if sid is not None else None
        if lib is None:
            lib = pw.default(kind)
        if lib is None:
            lib = pw.get(pw.new(kind))
        return lib

    def _line_lib(self, index, line):
        sid = line.get("style")
        lib = self.writings(index).get(sid) if sid is not None else None
        if lib is None:                         # lines from older versions / added by hand
            lib = self._lib(index, None, line.get("kind", "hand"))
            line["style"] = lib.sid
        return lib

    def hand_info(self, index, sid=None, learn=True):
        pw = self.writings(index, learn)
        lines = self.ink.get(index, [])
        lib = pw.get(sid) if sid is not None else (pw.default("hand") or pw.default("print"))
        return {"styles": pw.listing(lines), "selected": lib.sid if lib else None,
                "suspects": self._kind_suspects(index),
                "hand": lib.summary() if lib else HandwritingLibrary().summary(),
                "height": lib.typical_height() if lib else 14.0, "learning": self.learning.stats()}

    def _kind_suspects(self, index):
        """Lines that look printed inside a handwritten writing, or handwritten inside a
        printed one: printed or handwritten is decided for a whole writing, and a line
        clearly of the other kind is asked about instead of being decided silently."""
        out = {"print": [], "hand": []}
        for j, l in enumerate(self.ink.get(index, [])):
            if l.get("synthetic") or l.get("kindOk") or l.get("source") in ("user", "unread"):
                continue
            h = l.get("handScore")
            if h is None or len((l.get("text") or "").strip()) < 5:
                continue
            if l.get("kind") == "hand" and h < PRINT_BELOW - 0.2:
                out["print"].append(j)
            elif l.get("kind") == "print" and h > PRINT_BELOW + 0.34:
                out["hand"].append(j)
        return out

    def separate_lines(self, index, ids, kind):
        """The lines asked about are of the other kind: they go to a writing of that kind
        (the closest one of the page, else a new one), and no longer teach their old one."""
        with self.lock:
            kind = "print" if kind == "print" else "hand"
            lines = self.ink.get(index, [])
            pw = self.writings(index)
            self._checkpoint(index)
            touched = set()
            target = None
            for j in ids:
                if not (0 <= j < len(lines)):
                    continue
                l = lines[j]
                touched.add(l.get("style"))
                if target is None:
                    cents = [(lib.feat, lib.kind) for lib in pw.libs.values() if lib.feat is not None]
                    sids = [sid for sid, lib in pw.libs.items() if lib.feat is not None]
                    i, d = WR.closest(l["feat"], cents, kind) if cents and l.get("feat") else (None, None)
                    target = sids[i] if i is not None and d is not None and d < 1.5 else pw.new(kind, l.get("feat"))
                l["style"], l["kind"], l["kindOk"] = target, kind, True
            for l in lines:
                l["kindOk"] = True if l.get("style") in touched or l.get("style") == target else l.get("kindOk")
            self._relearn(index, touched | {target})
            pw.drop_empty({l.get("style") for l in lines})
            return self._result(index, target)

    def keep_lines(self, index, ids):
        """The lines asked about are fine where they are."""
        with self.lock:
            for j in ids:
                if 0 <= j < len(self.ink.get(index, [])):
                    self.ink[index][j]["kindOk"] = True
            return self._result(index)

    def rename_style(self, index, sid, name):
        lib = self.writings(index).get(sid)
        name = (name or "").strip()
        if lib and name:
            lib.name, lib.auto_name = name, False
        return self._result(index, sid)

    def save_style(self, index, sid, name):
        name = (name or "").strip()
        if not name:
            raise RuntimeError("Scrivi un nome per la calligrafia.")
        lib = self.writings(index).get(sid)
        if lib is None or not (lib.glyphs or lib.manual):
            raise RuntimeError("Questa scrittura non ha ancora lettere apprese: analizza la pagina o segna le lettere prima.")
        HW.save_style(dict(lib.to_style(name), kind=lib.kind))
        return HW.style_list()

    def load_style(self, index, sid, name):
        lib = self._lib(index, sid)
        if name:
            lib.load_style(HW.get_style(name))
        else:
            lib.unload_style()
        lib._font = None
        return self.hand_info(index, lib.sid)

    def set_ink_kind(self, index, line_id, kind):
        """The user says that a writing is handwritten ("hand") or printed ("print"):
        it applies to every line of the same writing, so the page stays coherent."""
        with self.lock:
            kind = "print" if kind == "print" else "hand"
            line = self.ink[index][line_id]
            lib = self._line_lib(index, line)
            pw = self.writings(index)
            pw.set_kind(lib.sid, kind)
            changed = 0
            for l in self.ink.get(index, []):
                if l.get("style") == lib.sid:
                    l["kind"] = kind
                    if kind == "hand" and l["source"] == "ocr":
                        l["doubt"] = min(l["doubt"], 0.4)
                    changed += 1
            self._relearn(index, {lib.sid})
            return self._result(index, lib.sid, changed=changed)

    def set_line_style(self, index, line_id, sid):
        """Move a line to another writing of the page ("new" = a writing of its own)."""
        with self.lock:
            line = self.ink[index][line_id]
            pw = self.writings(index)
            old = self._line_lib(index, line)
            if sid == "new":
                sid = pw.new(line.get("kind", "hand"), line.get("feat"))
            new = pw.get(int(sid))
            if new is None:
                raise RuntimeError("Scrittura non trovata.")
            line["style"], line["kind"] = new.sid, new.kind
            new.take_manual(old, line_id)
            self._relearn(index, {old.sid, new.sid})
            pw.drop_empty({l.get("style") for l in self.ink.get(index, [])})
            return self._result(index, new.sid)

    def merge_styles(self, index, src, dst):
        """Two writings are the same person (or typeface): all lines of src go to dst."""
        with self.lock:
            pw = self.writings(index)
            a, b = pw.get(int(src)), pw.get(int(dst))
            if a is None or b is None or a is b:
                raise RuntimeError("Scrittura non trovata.")
            for j, l in enumerate(self.ink.get(index, [])):
                if l.get("style") == a.sid:
                    l["style"], l["kind"] = b.sid, b.kind
                    b.take_manual(a, j)
            for ch, gs in a.manual.items():          # letters marked on no line in particular
                b.manual.setdefault(ch, []).extend(gs)
            a.manual = {}
            if not b.loaded and a.loaded:
                b.loaded, b.loaded_name = a.loaded, a.loaded_name
            a.loaded = {}
            del pw.libs[a.sid]
            pw._names()
            self._relearn(index, {b.sid})
            return self._result(index, b.sid)

    def split_style(self, index, sid):
        """A writing that mixes two people: its lines are divided in two by how they are
        written (ink, stroke, slant, size), the two most different lines leading each part."""
        with self.lock:
            pw = self.writings(index)
            lib = pw.get(int(sid))
            members = [(j, l) for j, l in enumerate(self.ink.get(index, [])) if l.get("style") == lib.sid]
            measured = [(j, l) for j, l in members if l.get("feat")]
            if len(measured) < 2:
                raise RuntimeError("Servono almeno due righe lette per dividere una scrittura.")
            best, pair = -1.0, None
            for x in range(len(measured)):
                for y in range(x + 1, len(measured)):
                    d = WR.distance(measured[x][1]["feat"], measured[y][1]["feat"])
                    if d > best:
                        best, pair = d, (measured[x][1]["feat"], measured[y][1]["feat"])
            # a few rounds of 2-means on the writer distance
            cents = list(pair)
            for _ in range(4):
                side = {j: int(WR.distance(l["feat"], cents[1]) < WR.distance(l["feat"], cents[0]))
                        for j, l in measured}
                parts = [[l["feat"] for j, l in measured if side[j] == k] for k in (0, 1)]
                if not all(parts):
                    break
                cents = [WR._mean(p) for p in parts]
            if not all(parts):
                raise RuntimeError("Le righe di questa scrittura sembrano tutte uguali.")
            new = pw.get(pw.new(lib.kind, cents[1]))
            lib.feat = cents[0]
            for j, l in members:
                k = side.get(j)
                if k is None:                       # a line written by the user: nearest line
                    near = min(measured, key=lambda m: abs(m[1]["bbox"][1] - l["bbox"][1]))
                    k = side[near[0]]
                if k == 1:
                    l["style"] = new.sid
                    new.take_manual(lib, j)
            self._relearn(index, {lib.sid, new.sid})
            return self._result(index, new.sid)

    def ink_letters(self, index, line_id):
        """Image of a line plus where each letter is, for marking letters one by one."""
        with self.lock:
            page = self.doc[index]
            line = self.ink[index][line_id]
            lib = self._line_lib(index, line)
            clip = lib._line_clip(page, line["bbox"])
            zoom = 4
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip, alpha=False)
            return {"img": "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode(),
                    "rect": [clip.x0, clip.y0, clip.x1, clip.y1], "line": line["bbox"], "text": line["text"],
                    "segments": lib.propose_segments(page, line)}

    def teach_letters(self, index, line_id, segments, update_text=True):
        """Store the letters/digits the user marked (in the line's own writing) and,
        optionally, use them as the line reading."""
        with self.lock:
            page = self.doc[index]
            line = self.ink[index][line_id]
            lib = self._line_lib(index, line)
            stored = lib.learn_manual(page, line["bbox"], segments, line_id, line["text"])
            learned = 0
            marked = sorted((s for s in segments if s.get("char", "").strip()), key=lambda s: s["x0"])
            if update_text and marked:
                text = self._letters_text(line, marked)
                if text != line["text"]:
                    learned = self.learning.learn(line["raw"] if line["source"] != "user" else line["text"], text)
                    line["text"] = text
                line["source"], line["doubt"] = "user", 0.0
            return self._result(index, lib.sid, stored=stored, learned=learned, stats=self.learning.stats())

    @staticmethod
    def _letters_text(line, marked):
        """Reading of a line from the letters marked by the user, with spaces between words."""
        chars = "".join(s["char"] for s in marked)
        if chars == "".join(line["text"].split()):
            return line["text"]                     # same letters: keep the spacing of the reading
        h = line["bbox"][3] - line["bbox"][1]
        words = line.get("words") or []
        breaks = [(a["bbox"][2], b["bbox"][0]) for a, b in zip(words, words[1:])]
        gaps = [cur["x0"] - prev["x1"] for prev, cur in zip(marked, marked[1:])]
        typical = sorted(gaps)[len(gaps) // 2] if gaps else 0
        text = marked[0]["char"]
        for prev, cur, gap in zip(marked, marked[1:], gaps):
            # a space where the OCR saw two words, or where the gap is much wider than between letters
            mid = (prev["x1"] + cur["x0"]) / 2
            split = any(a - h * 0.1 <= mid <= b + h * 0.1 for a, b in breaks) or gap > max(h * 0.25, typical + h * 0.15)
            text += (" " if split else "") + cur["char"]
        return text

    def correct_ink(self, index, line_id, text):
        """User teaches the app what is really written."""
        with self.lock:
            line = self.ink[index][line_id]
            learned = self.learning.learn(line["raw"] if line["source"] != "user" else line["text"], text) \
                if not line.get("synthetic") and line["raw"] else 0
            if line["source"] == "unread" and not line["words"] and text.strip():
                # an unread line becomes one word per space-separated chunk spread on its width
                line["words"] = [{"text": text, "bbox": list(line["bbox"])}]
            before = line["text"]
            line["text"] = text
            line["source"] = "user"
            line["doubt"] = 0.0
            lib = self._line_lib(index, line)
            # the same writer makes the same mistakes: fix them in the other lines too
            fixed = self._propagate(index, lib, before, text, line_id)
            self._relearn(index, {lib.sid})
            return self._result(index, lib.sid, learned=learned, stats=self.learning.stats(), propagated=fixed)

    def _propagate(self, index, lib, before, after, skip):
        """Apply a correction to the other lines of the same writing that the user has not
        confirmed yet: whole words first ("Firnoato" -> "Firmato" everywhere), then the
        letter swaps learned from it ("rn" -> "m") when they turn a non-word into a word."""
        a, b = before.split(), after.split()
        words, swaps = {}, []
        if len(a) == len(b):
            for x, y in zip(a, b):
                cx, cy = LEXICON.core(x), LEXICON.core(y)
                if cx and cy and cx != cy:
                    words[cx.lower()] = cy
                    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, cx.lower(), cy.lower()).get_opcodes():
                        if tag != "equal" and i2 - i1 <= 2 and j2 - j1 <= 2:
                            swaps.append((cx.lower()[i1:i2], cy.lower()[j1:j2]))
        lib.confusions = getattr(lib, "confusions", []) + swaps
        if not words and not lib.confusions:
            return []
        changed = []
        for j, l in enumerate(self.ink.get(index, [])):
            if j == skip or l.get("style") != lib.sid or l.get("synthetic") or l["source"] in ("user", "unread"):
                continue
            out, n = [], 0
            for tok in l["text"].split(" "):
                m = WORD_RE.match(tok)
                if not m:
                    out.append(tok)
                    continue
                pre, core, post = m.groups()
                new = words.get(core.lower())
                if new is None and not LEXICON.known(core):
                    for wrong, right in lib.confusions:
                        if wrong and wrong in core.lower():
                            cand = core.lower().replace(wrong, right)
                            if LEXICON.known(cand):
                                new = cand
                                break
                if new and new.lower() != core.lower():
                    if core[:1].isupper():
                        new = new[:1].upper() + new[1:]
                    out.append(pre + new + post)
                    n += 1
                else:
                    out.append(tok)
            if n:
                l["text"] = " ".join(out)
                l["source"] = "learned"
                l["doubt"] = min(l["doubt"], 0.3)
                changed.append(j)
        return changed

    def ink_crop(self, index, line_id):
        with self.lock:
            page = self.doc[index]
            r = fitz.Rect(self.ink[index][line_id]["bbox"])
            r = fitz.Rect(r.x0 - 6, r.y0 - r.height * 0.4, r.x1 + 6, r.y1 + r.height * 0.4) & page.rect
            pix = page.get_pixmap(matrix=fitz.Matrix(3, 3), clip=r, alpha=False)
            return "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode()

    def preview_hand(self, index, text, height=None, color=None, sid=None, line_id=None):
        with self.lock:
            if line_id is not None:
                line = self.ink[index][line_id]
                lib = self._line_lib(index, line)
                xh = HW.measure_line(self.doc[index], line["bbox"], line["text"])[1] \
                    if not line.get("synthetic") else line.get("xh") or lib.typical_xh()
            else:
                lib = self._lib(index, sid)
                xh = height * 0.45 if height else lib.typical_xh()
            parts = [lib.render_best(t, xh, _rgb(color) if color else None) if t.strip() else None
                     for t in text.split("\n")]
            if not any(parts):
                return None
            png = parts[0]["png"] if len(parts) == 1 else _stack([p["png"] if p else None for p in parts])
            return {"img": "data:image/png;base64," + base64.b64encode(png).decode(),
                    "coverage": round(lib.coverage(text), 2), "style": lib.sid, "kind": lib.kind}

    def _place(self, page, lib, text, x, baseline, xh, color, right=None):
        """Draw text composed with a writing, sitting on `baseline` with x-height `xh`;
        scanned print also gets an invisible text layer, so it can still be searched and
        copied like the original OCR'd scan."""
        res = lib.render_best(text, xh, color, max_width_pt=(right if right else page.rect.x1 - 18) - x)
        if not res:
            return None
        top = baseline + res["top_offset_pt"]
        rect = fitz.Rect(x, top, x + res["width_pt"], top + res["height_pt"])
        _image_upright(page, rect, res["png"])
        if lib.kind == "print":
            try:
                font, _ = F.system_font("Arial")
                size = xh / 0.52
                # as wide as the picture of the text, so a search highlights the right words
                size *= min(max(res["width_pt"] / max(font.text_length(text, fontsize=size), 1), 0.3), 3)
                tw = fitz.TextWriter(page.rect)
                _append_words(tw, (x, baseline), text, font, size)
                _write_hidden(page, tw)
            except Exception:
                pass
        return res

    def _line_pitch(self, index, lib, xh):
        """Distance between two baselines of this writing, measured on the page (the
        lines of a paragraph written by the same person); else a usual handwriting pitch."""
        ys = sorted((l["bbox"][1] + l["bbox"][3]) / 2 for l in self.ink.get(index, [])
                    if l.get("style") == lib.sid and l.get("source") != "unread")
        gaps = [b - a for a, b in zip(ys, ys[1:]) if xh * 2.2 <= b - a <= xh * 7]
        return float(np.median(gaps)) if gaps else xh * (2.6 if lib.kind == "print" else 3.4)

    def _wrap(self, lib, text, xh, max_w):
        """Lines of a text: the user's line breaks, and long lines broken between words
        where they would run off the page."""
        out = []
        for para in text.split("\n"):
            words = para.split()
            if not words:
                out.append("")
                continue
            cur = words[0]
            for w in words[1:]:
                res = lib.render(cur + " " + w, xh, seed=0)
                if res and res["width_pt"] > max_w:
                    out.append(cur)
                    cur = w
                else:
                    cur += " " + w
            out.append(cur)
        while out and not out[-1]:
            out.pop()
        return out

    def _free(self, page, index, rect, skip=()):
        """True if nothing is written in rect: no read line, no text, no ink on the image."""
        for j, l in enumerate(self.ink.get(index, [])):
            if j not in skip and fitz.Rect(l["bbox"]).intersects(rect):
                return False
        if page.get_text("text", clip=_to_text(page, rect)).strip():
            return False
        pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), clip=rect, alpha=False)
        a = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        if not a.size:
            return False
        g = a.mean(axis=2)
        return float((g < np.percentile(g, 90) - 60).mean()) < 0.004

    def _place_lines(self, index, page, lib, text, x, base, xh, color, skip=(), right=None, until=None):
        """Write a (multi-line) text; returns [(text, res, baseline)] for each written line.
        The following lines go below only where the page is free: otherwise the rest of the
        text is squeezed into the last line that fits, never written over other writing.
        until: where the next word of the same row begins; the text is squeezed before it."""
        pitch = self._line_pitch(index, lib, xh)
        # inside a table the text stays in its cell, elsewhere within the page margin
        in_cell = bool(right)
        right = min(page.rect.x1 - 24, right - 3) if right else page.rect.x1 - 24
        lines = self._wrap(lib, text, xh, right - x) if until is None else [text]
        right = right if until is None else min(right, until)
        rows = 1
        while rows < len(lines):
            b = base + rows * pitch
            rect = fitz.Rect(x, b - xh * 1.9, right, b + xh * 0.9)
            if rect.y1 > page.rect.y1 or not self._free(page, index, rect, skip):
                break
            if in_cell and self._border_below(page, x, right, base, b + xh * 0.9):
                break                                  # the next line would leave the cell
            rows += 1
        if rows < len(lines):
            lines = lines[:rows - 1] + [" ".join(t for t in lines[rows - 1:] if t)]
        done = []
        for k, t in enumerate(lines):
            if not t.strip():
                continue
            b = base + k * pitch
            res = self._place(page, lib, t, x, b, xh, color, right)
            if res:
                done.append((t, res, b))
        return done

    def _beside(self, index, line_id, lib, text, xh):
        """(until, over): a new text longer than the old one meets the next word of its row.
        until: it fits before that word if written a little smaller; over: it cannot fit."""
        r = fitz.Rect(self.ink[index][line_id]["bbox"])
        mid = (r.y0 + r.y1) / 2
        near = [l["bbox"][0] for j, l in enumerate(self.ink[index]) if j != line_id
                and l["bbox"][1] < mid < l["bbox"][3] and l["bbox"][0] >= r.x1 - 3]
        res = lib.render(text, xh, seed=0) if near and text.strip() and "\n" not in text else None
        if not res:
            return None, False
        room = min(near) - 2 - r.x0
        if res["width_pt"] <= room:
            return None, False
        return (min(near) - 2, False) if room >= res["width_pt"] * 0.7 else (None, True)

    def edit_ink(self, index, line_id, text, color=None):
        with self.lock:
            page = self.doc[index]
            line = self.ink[index][line_id]
            lib = self._line_lib(index, line)
            r = fitz.Rect(line["bbox"])
            h = r.height
            # size and baseline of the line being replaced, measured before covering it
            if line.get("synthetic") and line.get("base"):
                base, xh = line["base"], line["xh"]
            else:
                base, xh = HW.measure_line(page, r, line["text"])
            self._checkpoint(index)
            cover = fitz.Rect(r.x0 - 2, r.y0 - h * 0.14, r.x1 + 2, r.y1 + h * 0.14) & page.rect
            right = self._cell_right(page, r)
            if not self._cover_letters(page, cover):
                self._cover(page, cover)
            written = []
            until, over = self._beside(index, line_id, lib, text, xh)
            if text.strip():
                # the line is rewritten with the letters of ITS writing only (never mixed)
                ink_color = _rgb(color) if color else lib.ink_color()
                written = self._place_lines(index, page, lib, text, r.x0, base, xh, ink_color, skip=(line_id,),
                                            right=right, until=until)
            if written:
                text, res, _ = written[0]
                line["bbox"] = [r.x0, r.y0, max(r.x0 + res["width_pt"], r.x0 + 4), r.y1]
            # the following lines of a paragraph become lines of the same writing
            for t, res, b in written[1:]:
                self.ink[index].append({
                    "bbox": [r.x0, b - (base - r.y0), r.x0 + res["width_pt"], b + (r.y1 - base)], "raw": t, "text": t,
                    "words": [], "source": "user", "doubt": 0.0, "synthetic": True, "kind": lib.kind,
                    "style": lib.sid, "base": b, "xh": xh, "feat": line.get("feat"), "handScore": line.get("handScore")})
            line["base"], line["xh"] = base, xh
            line["text"] = text if written or not text.strip() else text.replace("\n", " ")
            line["synthetic"] = True
            line["source"] = "user"
            line["doubt"] = 0.0
            self._touch(index)
            return {**self.blocks(index), "over": over}

    def add_hand(self, index, x, y, text, height=None, color=None, sid=None):
        with self.lock:
            page = self.doc[index]
            lib = self._lib(index, sid)
            xh = float(height) * 0.45 if height else lib.typical_xh()
            # near the edge of the page: further in, where the longest word and the lines fit
            size = {w: (lib.render(w, xh, seed=0) or {}).get("width_pt", 0) for w in set(text.split())}
            x = max(min(x, page.rect.x1 - 26 - max(size.values(), default=0)), min(x, 10))
            rows = len(self._wrap(lib, text, xh, page.rect.x1 - 24 - x))
            low = page.rect.y1 - xh * 2.7 - (rows - 1) * self._line_pitch(index, lib, xh)
            y = max(min(y, low), min(y, 6))
            base = y + xh * 1.6                    # (x, y) is the top-left of the new line
            self._checkpoint(index)
            for t, res, b in self._place_lines(index, page, lib, text, x, base, xh,
                                               _rgb(color) if color else lib.ink_color()):
                self.ink.setdefault(index, []).append({
                    "bbox": [x, b - xh * 1.6, x + res["width_pt"], b + xh * 0.6], "raw": t, "text": t, "words": [],
                    "source": "user", "doubt": 0.0, "synthetic": True, "kind": lib.kind, "style": lib.sid,
                    "base": b, "xh": xh})
            self._touch(index)
            return self.blocks(index)

    # ------------------------------------------------------------------ pages
    def rotate_page(self, index, delta=90):
        with self.lock:
            self._checkpoint(index)                 # one page changes: undo keeps only that page
            p = self.doc[index]
            p.set_rotation((p.rotation + delta) % 360)
            self.ink.pop(index, None)
            self.ignored.pop(index, None)
            self._touch(index)
            return self.info()

    def delete_page(self, index):
        with self.lock:
            if len(self.doc) <= 1:
                raise RuntimeError("Il documento deve avere almeno una pagina.")
            self._checkpoint()
            PG.select(self.doc, [i for i in range(len(self.doc)) if i != index])
            self.ink = {(k if k < index else k - 1): v for k, v in self.ink.items() if k != index}
            self.hands = {(k if k < index else k - 1): v for k, v in self.hands.items() if k != index}
            self.ignored = {(k if k < index else k - 1): v for k, v in self.ignored.items() if k != index}
            self._to_learn = {(k if k < index else k - 1) for k in self.__dict__.get("_to_learn", ()) if k != index}
            self.page_versions = {i: self.page_versions.get(i, 0) + 1 for i in range(len(self.doc))}
            self._touch()
            return self.info()

    def insert_blank(self, index):
        with self.lock:
            self._checkpoint()
            ref = self.doc[min(index, len(self.doc) - 1)].rect
            self.doc.new_page(pno=index + 1, width=ref.width, height=ref.height)
            self.ink = {(k if k <= index else k + 1): v for k, v in self.ink.items()}
            self.hands = {(k if k <= index else k + 1): v for k, v in self.hands.items()}
            self.ignored = {(k if k <= index else k + 1): v for k, v in self.ignored.items()}
            self._to_learn = {(k if k <= index else k + 1) for k in self.__dict__.get("_to_learn", ())}
            self.page_versions = {i: self.page_versions.get(i, 0) + 1 for i in range(len(self.doc))}
            self._touch()
            return self.info()
