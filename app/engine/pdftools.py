"""The PDF tools of the big suites: forms (fill, create, recognise, flatten), cropping and
resizing pages, several pages per sheet and booklets, bookmarks, links, document properties,
removing a password, grayscale, PDF/A for archiving with a check of the document, and
exporting to PowerPoint, HTML and plain text.

Like the rest of the app, coordinates coming from the interface are displayed coordinates
(what the user sees); they are converted to the page's own where PDF objects are made."""
import datetime
import io
import math
import os
import re
import unicodedata
from collections import Counter

import numpy as np
import pymupdf as fitz

from . import fonts as F
from . import looks as LK
from . import marks as MK
from . import pages as PG
from .editing import parse_pages
from .pages import insert, resize, set_box as _set_box, shown_box as _shown_box, straighten
from .storage import gc

FIELD_TYPES = {"text": fitz.PDF_WIDGET_TYPE_TEXT, "checkbox": fitz.PDF_WIDGET_TYPE_CHECKBOX,
               "radio": fitz.PDF_WIDGET_TYPE_RADIOBUTTON, "combo": fitz.PDF_WIDGET_TYPE_COMBOBOX,
               "list": fitz.PDF_WIDGET_TYPE_LISTBOX, "signature": fitz.PDF_WIDGET_TYPE_SIGNATURE}
FIELD_KIND = {v: k for k, v in FIELD_TYPES.items()}
FIELD_LABEL = {"text": "Testo", "checkbox": "Casella", "radio": "Scelta singola", "combo": "Menu a tendina",
               "list": "Elenco", "signature": "Firma", "other": "Campo"}

# paper sizes in points (portrait)
SIZES = {"A3": (841.89, 1190.55), "A4": (595.28, 841.89), "A5": (419.53, 595.28),
         "Letter": (612.0, 792.0), "Legal": (612.0, 1008.0)}
MM = 72 / 25.4
CHECK_CHARS = "☐□❏◻⬜▢"
TICKED = "☒☑"
SIGNS = CHECK_CHARS + "☑☒○●◯✂✄✁•"                   # not part of the name of a field
PDFA_RGB = "sRGB IEC61966-2.1"
HIDDEN = fitz.PDF_ANNOT_IS_HIDDEN | fitz.PDF_ANNOT_IS_NO_VIEW


def _plain_name(name):
    """The name of a field without points, that would divide it: "C.F." is CF, not C F."""
    name = re.sub(r"\b(?:[A-Z]\.){2,}", lambda m: m[0].replace(".", "") + " ", name or "")
    return re.sub(r"[\s.:]+", " ", name).strip()[:40].strip()


def _mostly_written(rows, letters):
    """rows: the cells of a table; letters: where its letters are."""
    cells = [fitz.Rect(c) for r in rows for c in r if c]
    return sum(any(p in c for p in letters) for c in cells) > 0.55 * len(cells)


def _size(name, w=None, h=None):
    if name in SIZES:
        return SIZES[name]
    if w and h:
        return float(w) * MM, float(h) * MM
    raise RuntimeError("Formato della pagina non valido.")


def _fit(src, box):
    """src (w, h) scaled to fit box, centred: the rectangle it takes."""
    k = min(box.width / src[0], box.height / src[1])
    w, h = src[0] * k, src[1] * k
    x, y = box.x0 + (box.width - w) / 2, box.y0 + (box.height - h) / 2
    return fitz.Rect(x, y, x + w, y + h)


def _refs(doc, x, key):
    """The objects a dictionary of the file points to (one level of names, or the object itself)."""
    kind, val = doc.xref_get_key(x, key)
    if kind == "xref":
        y = int(val.split()[0])
        if doc.xref_is_stream(y) or doc.xref_get_key(y, "Type")[1] == "/Font":
            return [y]
        val = doc.xref_object(y, compressed=True)
    elif kind != "dict":
        return []
    return [int(v) for v in re.findall(r"/[^\s/<>\[\]()]+\s+(\d+) 0 R", val)]


_AMOUNT = re.compile(r"(EUR|USD|GBP|CHF|[€$£])?\s?[-+\u2212]?\d[\d.,]*\s?(EUR|USD|GBP|CHF|[€$£%])?")
STANDARD = re.compile(r"(helvetica|arial(mt)?|times(newroman)?(ps)?(mt)?|couriernew(ps)?(mt)?|courier|symbol|zapfdingbats)"
                      r"(roman|regular|bold|italic|oblique|bolditalic|boldoblique)?(mt)?$")


def _builtin(name):
    """The font MuPDF has in place of a standard one that is not in the file."""
    low = F.clean_name(name).lower()
    if "dingbat" in low or low.startswith("symbol"):
        return "zadb" if "dingbat" in low else "symb"
    bold, italic, *_ = F.style_from(low, 0)
    family = F.family_key(name)
    return {"times": "tiro tibo tiit tibi", "courier": "cour cobo coit cobi"}.get(family, "helv hebo heit hebi").split()[bold + 2 * italic]


def _advances(doc, x):
    """How far each code of a simple font that is not in the file moves the pen, in thousandths,
    whatever its encoding: measured on a page written with it."""
    kind, enc = doc.xref_get_key(x, "Encoding")
    enc = doc.xref_object(int(enc.split()[0]), compressed=True) if kind == "xref" else enc
    one = fitz.open()
    page = one.new_page(width=2000, height=3000)
    f, c = one.get_new_xref(), one.get_new_xref()
    one.update_object(f, f"<</Type/Font/Subtype{doc.xref_get_key(x, 'Subtype')[1]}/BaseFont{doc.xref_get_key(x, 'BaseFont')[1]}"
                         f"{'/Encoding' + (enc if enc[:1] in '/<' else '/' + enc) if enc != 'null' else ''}>>")
    one.update_object(c, "<<>>")
    one.update_stream(c, b"BT /Z 10 Tf " + b" ".join(b"1 0 0 1 100 %d Tm <%02x%02x> Tj" % (10 + 11 * k, k, k) for k in range(32, 256)) + b" ET")
    one.xref_set_key(page.xref, "Resources", f"<</Font<</Z {f} 0 R>>>>")
    one.xref_set_key(page.xref, "Contents", f"{c} 0 R")
    at = {}
    for span in one[0].get_texttrace():
        for ch in span["chars"]:
            at.setdefault(round((3000 - ch[2][1] - 10) / 11), []).append(ch[2][0])
    return {k: round((max(v) - 100) * 100) for k, v in at.items() if len(v) > 1}


def _state(doc, x):
    """The name a button of a form has when it is on, as written in the file ("/Yes")."""
    kind, val = doc.xref_get_key(x, "AP/N")
    if kind == "xref":
        val = doc.xref_object(int(val.split()[0]), compressed=True)
    return next((k for k in re.findall(r"(/[^\s/<>\[\]()]+)\s*\d+ 0 R", val) if k != "/Off"), "")


def update_field(w):
    """Draw a form field again. Where MuPDF's drawing goes wrong it is put right: letters
    outside Western Europe (Ł, ș, ż) came out invisible in a field with automatic size, a list
    did not show what is chosen, a tick was a "3" in the readers that follow the file to the letter."""
    doc, x = w.parent.parent, w.xref
    if w.field_type in (fitz.PDF_WIDGET_TYPE_TEXT, fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_LISTBOX):
        if w.field_value == "":                    # emptied: PyMuPDF would leave the text that was there
            up = doc.xref_get_key(x, "Parent")
            for y in [x] + ([int(up[1].split()[0])] if up[0] == "xref" else []):
                if doc.xref_get_key(y, "V")[0] != "null":
                    doc.xref_set_key(y, "V", "()")
        w.update()
        look = next(iter(_refs(doc, x, "AP/N")), None)
        m = re.search(rb"/F\d+ ([\d.]+) Tf\n[^\n]* Tm\n", doc.xref_stream(look) or b"") if look else None
        if m:                                      # letters that its own fonts do not have
            one_line = w.field_type != fitz.PDF_WIDGET_TYPE_LISTBOX and not (w.field_flags or 0) & 4096
            x0, y0, x1, y1 = [float(v) for v in re.findall(r"-?[\d.]+", doc.xref_get_key(look, "BBox")[1])]
            size = float(m.group(1))
            if not size:                           # automatic, that is: invisible
                size = 12.0
                if one_line:
                    helv, edge = fitz.Font("helv"), 4 * (w.border_width or 0)
                    plain = unicodedata.normalize("NFKD", str(w.field_value or ""))
                    wide = sum(helv.glyph_advance(ord(c)) if helv.has_glyph(ord(c)) else 0.7 for c in plain if not unicodedata.combining(c)) * 1.05 or 1
                    size = max(min((y1 - y0 - edge) / 1.25, (x1 - x0 - edge) / wide), 2)
                da = doc.xref_get_key(x, "DA")
                w.text_fontsize = size
                w.update()
                w.text_fontsize = 0
                if da[0] == "string":              # the size stays automatic for the next text
                    doc.xref_set_key(x, "DA", fitz.get_pdf_str(da[1]))
                look = next(iter(_refs(doc, x, "AP/N")), look)
            if one_line:                           # MuPDF puts the line below the middle, half outside the field
                s = re.sub(rb"\n[\d. -]+ re\nW n\n", b"\n", doc.xref_stream(look), count=1)
                s = re.sub(rb"( [\d.-]+) [\d.-]+ Tm\n", lambda m: m.group(1) + b" %.3f Tm\n" % ((y1 - y0) / 2 + size * 0.35), s, count=1)
                doc.update_stream(look, s)
        if w.field_type == fitz.PDF_WIDGET_TYPE_LISTBOX:
            _show_choice(doc, w)
        return
    w.update()
    if w.field_type == fitz.PDF_WIDGET_TYPE_CHECKBOX:
        for a in _refs(doc, x, "AP/N") + _refs(doc, x, "AP/D"):
            # the tick is drawn, not written: a reader without that font showed a "3"
            s = doc.xref_stream(a) or b""
            m = re.search(rb"BT\n(.*?)([\d.]+) ([\d.]+) Td\n/ZaDb ([\d.]+) Tf\n\([34]\) Tj\nET\n", s, re.S)
            if m:
                x0, y0, k = (float(v) for v in m.groups()[1:])
                pts = [(x0 + k * px, y0 + k * py) for px, py in ((0.05, 0.30), (0.15, 0.36), (0.29, 0.16), (0.63, 0.70), (0.70, 0.66), (0.33, 0.0), (0.25, 0.0))]
                path = " ".join(f"{px:.3f} {py:.3f} {'l' if i else 'm'}" for i, (px, py) in enumerate(pts))
                doc.update_stream(a, s[:m.start()] + m.group(1) + path.encode() + b" f\n" + s[m.end():])


def _show_choice(doc, w):
    """The chosen line of a list stands out, and is in sight."""
    look = next(iter(_refs(doc, w.xref, "AP/N")), None)
    opts = [o[1] if isinstance(o, (list, tuple)) else o for o in w.choice_values or []]
    keys = [o[0] if isinstance(o, (list, tuple)) else o for o in w.choice_values or []]
    vals = w.field_value if isinstance(w.field_value, (list, tuple)) else [w.field_value]
    rows = [k for k in range(len(opts)) if opts[k] in vals or keys[k] in vals]
    if not look or not rows:
        return
    s = (doc.xref_stream(look) or b"").decode("latin-1")
    m = re.search(r"BT\n(?:[^\n]* rg\n)?([\d.]+) ([\d.]+) Td\n0 -([\d.]+) Td\n", s)
    if not m:
        # with letters its own fonts do not have, MuPDF writes the list upside down (y goes down)
        m = re.search(r"([\d.]+) [\d.]+ ([\d.]+) [\d.]+ re\nW n\n(?=[^\n]* rg\nBT\n[^\n]* Tf\n[^\n]* ([\d.]+) Tm\n[^\n]*TJ\n(?:0 -([\d.]+) Td)?)", s)
        if not m:
            return
        left, width, first, step = (float(v or 0) for v in m.groups())
        step = step or first
        height = float(re.findall(r"-?[\d.]+", doc.xref_get_key(look, "BBox")[1])[3])
        up = max(first + step * rows[0] + step * 0.3 - height, 0)
        bars = "".join(f"{left / 2:.2f} {first + step * (k - 0.75):.2f} {width + left:.2f} {step:.2f} re f\n" for k in rows)
        s = s[:m.end()] + f"1 0 0 1 0 {-up:.3f} cm\nq .6 .75 .95 rg\n{bars}Q\n" + s[m.end():]
        doc.update_stream(look, s.encode("latin-1"))
        return
    left, top, step = (float(v) for v in m.groups())
    width = float(re.findall(r"-?[\d.]+", doc.xref_get_key(look, "BBox")[1])[2])
    seen = max(int((top - left) // step), 1)
    up = max(rows[0] - seen + 1, 0) * step         # scrolled as far as the chosen line
    bars = "".join(f"{left / 2:.2f} {top + up - step * (k + 1) - step * 0.25:.2f} {width - left:.2f} {step:.2f} re f\n" for k in rows)
    s = s[:m.start()] + "q .6 .75 .95 rg\n" + bars + "Q\n" + s[m.start():m.start(2)] + f"{top + up:.3f}" + s[m.end(2):]
    doc.update_stream(look, s.encode("latin-1"))


def _baked(doc):
    """A copy of the document with annotations and form fields drawn into the pages, and turned
    pages really turned: what show_pdf_page needs to place a page as it is seen."""
    copy = fitz.open(stream=doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE), filetype="pdf")
    try:
        copy.bake()
    except Exception:
        pass
    for i in range(len(copy)):
        straighten(copy[i])
    return copy


def _pdf_date(dt):
    return dt.strftime("D:%Y%m%d%H%M%S+00'00'")


def _xmp_escape(s):
    s = re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s or "")      # (they are not allowed there)
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def _overlaps(a, b, k=0.4):
    i = a & b
    if i.is_empty:
        return False
    return abs(i) > k * min(abs(a), abs(b))


def _row_of_letters(upright, flat):
    """The boxes for the letters of a code that a browser draws as upright lines, a few points apart, with a
    line over them and one under them (not the rows of a table, that have others over or under)."""
    rows, out = {}, []
    for x, a, b in sorted(upright):
        if 9 < b - a < 32:
            rows.setdefault((round(a), round(b)), []).append(x)
    for (a, b), xs in rows.items():
        near = [x for (p, q), others in rows.items() if abs(q - a) < 3 or abs(p - b) < 3 for x in others]
        if sum(any(abs(x - v) < 1 for v in near) for x in xs) > len(xs) * 0.6:
            continue
        k = 0
        while k < len(xs) - 1:
            n, wide = k + 1, xs[k + 1] - xs[k]
            while n < len(xs) and abs(xs[n] - xs[n - 1] - wide) < 1.4:
                n += 1
            run, k = xs[k:n], max(n - 1, k + 1)
            if len(run) < 4 or not 6 < wide < 30:
                continue
            ends = []
            for y in (a, b):
                on = [r for r in flat if abs(r.y0 - y) < 1.8 and r.x1 > run[0] and r.x0 < run[-1]]
                ends.append(max(r.x1 for r in on) if sum(min(r.x1, run[-1]) - max(r.x0, run[0]) for r in on) > (run[-1] - run[0]) * 0.9 else 0)
            if min(ends) > run[-1] + wide * 0.8:    # (the last one is open)
                run.append(run[-1] + wide)
            if min(ends) and len(run) > 4:
                step = (run[-1] - run[0]) / (len(run) - 1)
                out += [fitz.Rect(run[0] + step * i, a, run[0] + step * (i + 1), b) for i in range(len(run) - 1)]
    return out


def _sides_as_box(items):
    """A box drawn side after side (as some programs do, and as any box is on a turned page) for
    what it is, a rectangle."""
    if len(items) == 1 and items[0][0] == "qu":
        q = fitz.Quad(items[0][1])
        items = [("l", a, b) for a, b in ((q.ul, q.ur), (q.ur, q.lr), (q.lr, q.ll), (q.ll, q.ul))]
    if len(items) not in (3, 4) or any(it[0] != "l" for it in items) \
            or any(abs(a[2] - b[1]) > 0.5 for a, b in zip(items, items[1:])):
        return items
    pts = [it[1] for it in items] + [items[-1][2]]
    r = fitz.Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))
    at = {(p.x - r.x0 > r.width / 2, p.y - r.y0 > r.height / 2) for p in pts
          if min(p.x - r.x0, r.x1 - p.x) < 0.8 and min(p.y - r.y0, r.y1 - p.y) < 0.8}
    straight = all(min(abs(it[1].x - it[2].x), abs(it[1].y - it[2].y)) < 0.8 for it in items)
    return [("re", r)] if len(at) == 4 and straight else items


class PdfToolsMixin:
    """Mixed into Session: uses self.doc, self.lock, self._checkpoint, self._touch, self.info,
    self.ink, self.hands, self._shown, self._text_rect."""

    def _forget_pages(self, pages):
        """The coordinates of these pages changed: the handwriting read there is read again."""
        for i in pages:
            self.ink.pop(i, None)
            self.hands.pop(i, None)
            self.ignored.pop(i, None)
            self.__dict__.get("_to_learn", set()).discard(i)

    # ================================================================== forms
    def _widget(self, page, xref):
        for w in page.widgets() or []:
            if w.xref == int(xref):
                return w
        raise RuntimeError("Campo non trovato (forse è stato eliminato).")

    def _field_public(self, i, page, w):
        kind = FIELD_KIND.get(w.field_type, "other")
        value = w.field_value
        if kind in ("checkbox", "radio"):
            on = w.on_state()
            if kind == "radio" and self.doc.xref_get_key(w.xref, "AS")[0] == "name":
                value = self.doc.xref_get_key(w.xref, "AS")[1] != "/Off"
            value = value is True or (value not in (False, None, "", "Off") and (value == on or value == "Yes" or on is True))
        signed = False
        if kind == "signature":
            signed = bool(getattr(w, "is_signed", False))
        return {"page": i, "id": w.xref, "name": w.field_name or "", "label": w.field_label or w.field_name or "",
                "kind": kind, "kindLabel": FIELD_LABEL.get(kind, "Campo"), "value": value,
                "options": list(w.choice_values or []), "rect": list(self._shown(page, w.rect)),
                "readonly": bool((w.field_flags or 0) & 1), "required": bool((w.field_flags or 0) & 2),
                "multiline": kind == "text" and bool((w.field_flags or 0) & 4096), "signed": signed,
                "most": (w.text_maxlen or 0) if kind == "text" else 0}

    def fields(self, index=None):
        """The form fields of a page, or of the whole document."""
        with self.lock:
            pages = range(len(self.doc)) if index is None else [int(index)]
            out = []
            for i in pages:
                page = self.doc[i]
                for w in page.widgets() or []:
                    out.append(self._field_public(i, page, w))
            return out

    def fill_fields(self, values):
        """values: [{page, id, value}]. Text, checkbox (true / false), choice (the option)."""
        with self.lock:
            if not values:
                return {**self.info(), "fields": self.fields()}
            self._checkpoint()
            touched = set()
            for v in values:
                page = self.doc[int(v["page"])]
                w = self._widget(page, v["id"])
                kind = FIELD_KIND.get(w.field_type, "other")
                val = v.get("value")
                if kind == "checkbox":
                    w.field_value = bool(val)
                elif kind == "radio":
                    if not _state(self.doc, w.xref):
                        update_field(w)              # never drawn
                    if val:                          # the other buttons of the group go off
                        for i2, x in self._group(w.field_name):
                            if x != w.xref:
                                self._tick(x, False)
                                touched.add(i2)
                    self._tick(w.xref, bool(val))
                    touched.add(int(v["page"]))
                    continue
                elif kind == "list" and isinstance(val, list):
                    w.field_value = val
                elif kind == "signature":
                    continue
                else:
                    val = "" if val is None else str(val)
                    most = w.text_maxlen if kind == "text" else 0      # no more letters than the field takes
                    w.field_value = val[:most] if most else val
                update_field(w)
                touched.add(int(v["page"]))
                if kind in ("text", "combo", "list", "checkbox"):
                    for i2, x in self._copies(w.xref):
                        p2 = self.doc[i2]             # (a field lives as long as its page)
                        o = self._widget(p2, x)
                        if kind != "checkbox" or o.on_state() == w.on_state():
                            o.field_value = w.field_value if kind != "checkbox" else bool(val)
                            update_field(o)
                            touched.add(i2)
            self._touch(*touched)
            return {**self.info(), "fields": self.fields()}

    def _group(self, name):
        """The buttons that go together, one chosen at a time: [(page, xref)]."""
        return [(i, w.xref) for i, p in enumerate(self.doc) for w in (p.widgets(types=[fitz.PDF_WIDGET_TYPE_RADIOBUTTON]) or [])
                if w.field_name == name]

    def _holder(self, xref):
        """The object with the name and the value of a field shown here."""
        up = self.doc.xref_get_key(xref, "Parent")
        return int(up[1].split()[0]) if up[0] == "xref" and self.doc.xref_get_key(xref, "T")[0] == "null" else xref

    def _tick(self, xref, on):
        """A button of a group chosen or not."""
        doc = self.doc
        state = _state(doc, xref) or "/Yes"
        top = self._holder(xref)
        doc.xref_set_key(xref, "AS", state if on else "/Off")
        if on:
            doc.xref_set_key(top, "V", state)
        elif top == xref or doc.xref_get_key(top, "V")[1].lstrip("/") == state[1:]:
            doc.xref_set_key(top, "V", "/Off")

    def _join_group(self, xref, name):
        """A new button in the group with this name, made if there is none yet: one field with
        a button for each choice, each with a state of its own. With the same state in all,
        other readers would choose them all together."""
        doc = self.doc
        others = [x for _, x in self._group(name) if x != xref]
        ups = {doc.xref_get_key(x, "Parent") for x in others if doc.xref_get_key(x, "T")[0] == "null"}
        if len(ups) == 1 and all(doc.xref_get_key(x, "T")[0] == "null" for x in others):
            top = int(ups.pop()[1].split()[0])
            kids, new = [int(k) for k in re.findall(r"(\d+) 0 R", doc.xref_get_key(top, "Kids")[1])], [xref]
        elif ups:
            return                                    # a group made otherwise: as it is
        else:
            top, kids, new = doc.get_new_xref(), [], others + [xref]
            doc.update_object(top, f"<</FT/Btn/Ff 49152/T{fitz.get_pdf_str(name)}/TU{fitz.get_pdf_str(name)}/V/Off/Kids[]>>")
        form = doc.pdf_catalog()
        ref = doc.xref_get_key(form, "AcroForm")
        form, at = (int(ref[1].split()[0]), "Fields") if ref[0] == "xref" else (form, "AcroForm/Fields")
        place = doc.xref_get_key(form, at)
        if place[0] == "xref":
            form, at = int(place[1].split()[0]), ""
        fields = [int(k) for k in re.findall(r"(\d+) 0 R", doc.xref_object(form) if not at else place[1])]
        fields = f"[{' '.join(f'{k} 0 R' for k in [f for f in fields if f not in new and f != top] + ([top] if doc.xref_get_key(top, 'Parent')[0] == 'null' else []))}]"
        if at:
            doc.xref_set_key(form, at, fields)
        else:
            doc.update_object(form, fields)
        used = {_state(doc, k) for k in kids}
        for x in new:
            on, mine = doc.xref_get_key(x, "AS")[1] not in ("/Off", "null") and x != xref, _state(doc, x) or "/Yes"
            state, k = mine, len(kids) + 1
            while state in used or state == "/Yes":
                state, k = f"/Scelta{k}", k + 1
            used.add(state)
            for look in ("AP/N", "AP/D"):
                kind, val = doc.xref_get_key(x, look)
                val = doc.xref_object(int(val.split()[0]), compressed=True) if kind == "xref" else val
                if val.startswith("<<"):
                    doc.xref_set_key(x, look, re.sub(re.escape(mine) + r"(?=\s*\d+ 0 R)", lambda m: state, val))
            for k in ("T", "TU", "FT", "Ff", "V", "DV"):
                doc.xref_set_key(x, k, "null")
            doc.xref_set_key(x, "Parent", f"{top} 0 R")
            kids.append(x)
            self._tick(x, on)
        doc.xref_set_key(top, "Kids", f"[{' '.join(f'{k} 0 R' for k in kids)}]")

    def _copies(self, xref):
        """The other places where the same field is shown: [(page, xref)]."""
        up = self.doc.xref_get_key(xref, "Parent")
        kids = self.doc.xref_get_key(int(up[1].split()[0]), "Kids")[1] if up[0] == "xref" else ""
        if self.doc.xref_get_key(xref, "T")[0] != "null":
            return []                                # the parent is only a group of fields
        others = {int(k) for k in re.findall(r"(\d+) 0 R", kids)} - {xref}
        return [(i, a[0]) for i, p in enumerate(self.doc) for a in p.annot_xrefs() if a[0] in others] if others else []

    def _field_names(self):
        return {w.field_name for p in self.doc for w in (p.widgets() or []) if w.field_name}

    def _unique_name(self, base, taken):
        base = _plain_name(base) or "Campo"
        name, k = base, 2
        while name in taken:
            name = f"{base} {k}"
            k += 1
        taken.add(name)
        return name

    def _make_widget(self, page, kind, rect_unrot, name, options=None, multiline=False, value=None, cells=0):
        w = fitz.Widget()
        w.field_type = FIELD_TYPES[kind]
        w.rect = fitz.Rect(rect_unrot)
        w.field_name = name
        w.field_label = name
        w.border_color = (0.55, 0.6, 0.75)
        w.border_width = 0.8
        w.fill_color = (0.93, 0.95, 1.0)
        w.text_font = "Helv"
        w.text_fontsize = 0                      # automatic: the text fits the field
        if kind in ("combo", "list"):
            opts = [o for o in (options or []) if str(o).strip()] or ["Opzione 1", "Opzione 2"]
            w.choice_values = opts
            w.field_value = value if value in opts else opts[0]
        elif kind in ("checkbox", "radio"):
            w.field_value = bool(value)
        elif kind == "text":
            w.field_value = value or ""
            if multiline:
                w.field_flags |= 4096
            if cells:                                # a letter in each box
                w.text_maxlen = cells
                w.field_flags |= 1 << 24
        elif kind == "signature":
            w.fill_color = None
        page.add_widget(w)                       # (w itself does not know its number in the file)
        new = page.annot_xrefs()[-1][0]
        w = self._widget(page, new)
        if kind != "signature":
            update_field(w)
        return w

    def add_field(self, index, kind, rect, name="", options=None, multiline=False):
        """A new form field drawn on the page (rect in displayed coordinates)."""
        with self.lock:
            if kind not in FIELD_TYPES:
                raise RuntimeError("Tipo di campo sconosciuto.")
            page = self.doc[int(index)]
            r = fitz.Rect(rect)
            if kind in ("checkbox", "radio") and (r.width < 6 or r.height < 6):
                c = fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
                r = fitz.Rect(c.x - 6, c.y - 6, c.x + 6, c.y + 6)
            if r.width < 6 or r.height < 6:
                raise RuntimeError("Trascina un riquadro un po' più grande per il campo.")
            self._checkpoint()
            taken = self._field_names()
            clean = _plain_name(name)
            groups = {w.field_name for p in self.doc for w in (p.widgets(types=[fitz.PDF_WIDGET_TYPE_RADIOBUTTON]) or [])}
            if kind == "radio" and (name in groups or clean in groups):
                name = name if name in groups else clean       # one more button of an existing group
            else:
                name = self._unique_name(name or FIELD_LABEL[kind], taken)
            w = self._make_widget(page, kind, self._text_rect(page, r), name, options, multiline)
            if kind == "radio":
                self._join_group(w.xref, name)
            self._touch(int(index))
            return {**self.info(), "fields": self.fields(), "id": w.xref}

    def edit_field(self, index, xref, name=None, options=None, multiline=None, required=None):
        with self.lock:
            page = self.doc[int(index)]
            w = self._widget(page, xref)
            self._checkpoint()
            if FIELD_KIND.get(w.field_type) == "radio":
                if name and name.strip() and name.strip() != w.field_name:
                    name, group = self._unique_name(name, self._field_names()), self._group(w.field_name)
                    for x in {self._holder(x) for _, x in group}:
                        self.doc.xref_set_key(x, "T", fitz.get_pdf_str(name))
                        self.doc.xref_set_key(x, "TU", fitz.get_pdf_str(name))
                    self._touch(*{i for i, _ in group})
                if required is not None:
                    x = self._holder(w.xref)
                    flags = int(self.doc.xref_get_key(x, "Ff")[1]) if self.doc.xref_get_key(x, "Ff")[0] == "int" else 0
                    self.doc.xref_set_key(x, "Ff", str(flags | 2 if required else flags & ~2))
                    self._touch(int(index))
                return {**self.info(), "fields": self.fields()}
            if name and name.strip() and name.strip() != w.field_name:
                w.field_name = self._unique_name(name, self._field_names())
                w.field_label = w.field_name
            if options is not None and FIELD_KIND.get(w.field_type) in ("combo", "list"):
                opts = [o for o in options if str(o).strip()]
                if opts:
                    w.choice_values = opts
                    if w.field_value not in opts:
                        w.field_value = opts[0]
            if multiline is not None and FIELD_KIND.get(w.field_type) == "text":
                w.field_flags = (w.field_flags | 4096) if multiline else (w.field_flags & ~4096)
            if required is not None:
                w.field_flags = (w.field_flags | 2) if required else (w.field_flags & ~2)
            update_field(w)
            self._touch(int(index))
            return {**self.info(), "fields": self.fields()}

    def delete_field(self, index, xref):
        with self.lock:
            page = self.doc[int(index)]
            w = self._widget(page, xref)
            self._checkpoint()
            page.delete_widget(w)
            del w, page
            PG.let_go()                           # (what is left of it would hold the page as it was)
            self._touch(int(index))
            return {**self.info(), "fields": self.fields()}

    def detect_fields(self, spec="", progress=None):
        """Recognise the places to fill in a form made for paper: dotted and underscored
        blanks, lines to write on, empty boxes and checkboxes. They become real fields,
        named after the label written beside them."""
        with self.lock:
            pages = parse_pages(spec, len(self.doc))
            found = {}
            for k, i in enumerate(pages):
                if progress:
                    progress(k, len(pages))
                found[i] = self._detect_on(i)
            total = sum(len(v) for v in found.values())
            if not total:
                return {**self.info(), "fields": self.fields(), "added": 0}
            self._checkpoint()
            taken = self._field_names()
            for i, items in found.items():
                page = self.doc[i]
                for kind, rect, label in items:
                    if kind == "text" and re.fullmatch(r"\d[\d.,]*\s?(mm|cm|m|km)", label or ""):
                        total -= 1
                        continue                        # (the measure of a drawing, under its line)
                    kind, _, cells = kind.partition(" ")
                    several = kind == "area"            # room for some lines
                    kind = "text" if cells or several else kind
                    self._make_widget(page, kind, rect, self._unique_name(label or FIELD_LABEL[kind], taken), cells=int(cells or 0), **({"multiline": True} if several else {}))
                if items:
                    self._touch(i)
            return {**self.info(), "fields": self.fields(), "added": total}

    def _form_cells(self, index):
        """[(box, label)] of the empty cells beside their label, or under the names of the columns, in a
        table made to be filled in. Where some cells of the column are written it is a table of data."""
        page, out = self.doc[index], []
        said = page.get_text("words")
        words = [(fitz.Rect(w[:4]) * page.rotation_matrix).normalize() for w in said]
        for t in self._find_tables(index):
            full = [[c is not None and any((w.tl + w.br) / 2 in c for w in words) for c in row] for row in t["rows"]]
            wide = max(len(r) for r in full)
            # cells with a small name at their top and room to write under it ("Cognome", "Nome")
            asks = []
            for row in t["rows"]:
                own = [(c, [(fitz.Rect(w[:4]) * page.rotation_matrix, w[4]) for w in said if (fitz.Point(w[0] + w[2], w[1] + w[3]) / 2) * page.rotation_matrix in c]) for c in row if c]
                own = [(c, ws) for c, ws in own if ws]
                if own and all(max(r.y1 for r, _ in ws) - min(r.y0 for r, _ in ws) < 1.5 * ws[0][0].height and ws[0][0].height < 13 and c.y1 - ws[0][0].y1 >= 9
                               and c.y1 - ws[0][0].y1 > (ws[0][0].y0 - c.y0) + 4 and ws[0][1][:1].isalpha() and len(" ".join(w for _, w in ws)) < 46 for c, ws in own):
                    asks += [(fitz.Rect(c.x0 + 1.5, max(r.y1 for r, _ in ws), c.x1 - 1.5, c.y1 - 1), " ".join(w for _, w in ws).strip(" :")[:40]) for c, ws in own if c.width >= 24]
            if len(asks) > 1:
                out += asks
                continue
            first = full[0]
            if len(full) > 1 and wide > 2 and len(first) == wide and all(first[1:]) and (first[0] or all(r[0] for r in full[1:])) and all(len(r) == wide and not any(r[1:]) for r in full[1:]) \
                    and len({r[0] for r in full[1:]}) == 1:
                # only the names of the columns are written, and perhaps the number of each row
                write = lambda c: " ".join(w[4] for w in sorted((w for w in said if (fitz.Point(w[0] + w[2], w[1] + w[3]) / 2) * page.rotation_matrix in c), key=lambda w: (round(w[3]), w[0])))      # noqa: E731
                names = [write(c) for c in t["rows"][0]]
                for n, r in enumerate(t["rows"][1:], 1):
                    its = n if first[0] else write(r[0])[:18]          # (the corner is empty: a timetable, each row with its hours)
                    asked = "" if first[0] or its[:1].isdigit() else write(r[0]).strip(" :?.")       # (or the questions of a form, each with its answers)
                    out += [(c + (1.5, 1.5, -1.5, -1.5), f"{asked[:39 - len(name[:16])].strip()} {name[:16]}" if asked else f"{name[:36 if first[0] else 20]} {its}") for k, (c, name) in enumerate(zip(r, names))
                            if c and not full[n][k] and c.width >= 20 and c.height >= 10]
                continue
            boxes = [fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) for r, sign in LK.drawn_bullets(page) if sign == "\u2610"] if len(full) > 1 and wide > 2 else ()
            if boxes and len(first) == wide and all(first) and all(len(r) == wide and any(c and p in c for c in q for p in boxes) for r, q in zip(full[1:], t["rows"][1:])):
                # each thing with its box to tick, and columns without a word ("Quantità", "Motivo")
                write = lambda c: " ".join(w[4] for w in said if (fitz.Point(w[0] + w[2], w[1] + w[3]) / 2) * page.rotation_matrix in c)      # noqa: E731
                for k, c in enumerate(t["rows"][0]):
                    if c and not any(r[k] or q[k] is None or any(p in q[k] for p in boxes) for r, q in zip(full[1:], t["rows"][1:])):
                        out += [(q[k] + (1.5, 1.5, -1.5, -1.5), f"{write(c)[:36]} {n}") for n, q in enumerate(t["rows"][1:], 1) if q[k].width >= 20 and q[k].height >= 10]
                continue
            if t.get("ruled") or any(not any(r) for r in full):        # (only lines under its rows: what is empty is not a box)
                continue
            for k in range(1, wide):
                rows = [(r, f) for r, f in zip(t["rows"], full) if len(r) > k and r[k]]
                if rows and all(f[k - 1] and not f[k] for r, f in rows):
                    out += [(r[k] + (1.5, 1.5, -1.5, -1.5), " ".join(w[4] for w in said if (fitz.Point(w[0] + w[2], w[1] + w[3]) / 2) * page.rotation_matrix in r[k - 1]).strip(" :.*")[:40] or None) for r, f in rows if r[k].width >= 30 and r[k].height >= 10]
        return out

    def _detect_on(self, index):
        """[(kind, rect in page coordinates, label)] for one page."""
        real = page = self.doc[index]
        taken = [(fitz.Rect(w.rect) * page.rotation_matrix).normalize() for w in (page.widgets() or [])]
        cells = self._form_cells(index)
        if cells:                                       # (the choice made already, a full circle, is not a cell to write in)
            made = [fitz.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) for r, sign in LK.drawn_bullets(page) if sign in "●☑"]
            cells = [(r, n) for r, n in cells if not any(p in r for p in made)]
        if page.rotation:                               # a copy as it is seen: words and lines straight
            page, _keep = PG.table_page(page)
        cands = []
        raw = page.get_text("rawdict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
        text_boxes = []
        words = []                                      # without the blanks, often written against them
        for b in raw.get("blocks", []):
            for line in b.get("lines", []):
                chars = [c for s in line["spans"] for c in s["chars"]]
                whole = "".join(c["c"] for c in chars)
                blank = re.sub(r"_+|\.{4,}|\u2026{2,}|\[\s{0,4}\]|\s", lambda m: " " * len(m.group()), whole)
                for m in re.finditer(rf"[{CHECK_CHARS}]|[^\s{CHECK_CHARS}]+", blank):
                    r = fitz.Rect(chars[m.start()]["bbox"])
                    for c in chars[m.start():m.end()]:
                        r |= fitz.Rect(c["bbox"])
                    words.append((*r, m.group()))

        def label_left(r, far=45):
            """The words just before r on its line: the name of the field."""
            row = [w for w in words if w[2] <= r.x0 + 2 and min(w[3], r.y1) - max(w[1], r.y0) > 0.4 * (w[3] - w[1])
                   and r.x0 - w[2] < 160]
            row.sort(key=lambda w: w[0])
            # the words close together just before the blank
            out = []
            x = r.x0
            for w in reversed(row):
                if x - w[2] > (far if not out else 12):
                    break
                if w[4] in SIGNS or out and re.fullmatch(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}", w[4]):
                    break                           # the scissors, the box of a choice
                out.insert(0, w[4])
                x = w[0]
            if out and out[-1].endswith("(") and r.width < 50 and any(w[4].startswith(")") and 0 <= w[0] - r.x1 + 2 < 8 and min(w[3], r.y1) > max(w[1], r.y0) for w in words):
                return "Provincia"                      # nato a ______ (__)
            if len(out) > 1 and re.fullmatch(r"\d{1,2}[.)]", out[0]):
                del out[0]                          # the number of the question
            if set(out) in ({"/"}, {"."}, {"-"}):        # ___/___/____
                before = max(((c, name) for k, c, name in cands if k == "text" and abs(c.y1 - r.y1) < 3 and 0 <= r.x0 - c.x1 < 14), key=lambda q: q[0].x1, default=None)
                if before and before[1]:
                    return before[1][:-6].strip() + " (anno)" if before[1].endswith(" (mese)") else f"{before[1][:33]} (mese)"
            said = " ".join(out).strip(" :;,-.").lstrip(") ").rstrip("( ")[:40]
            return re.sub(r"\b((?:[A-Z]\.)+[A-Z])$", r"\1.", said)        # ("C.F.", whole)

        def label_over(r):
            """The last words of the line above, where a sentence goes on with a blank: "delega / ______ a rappresentarlo"."""
            over = sorted((w for w in words if 0 < r.y1 - w[3] < r.height * 2.2 and r.y0 - w[1] > r.height * 0.6), key=lambda w: (round(w[3]), w[0]))
            over = [w for w in over if over[-1][3] - w[3] < 2]
            if not over or over[-1][2] < max(w[2] for w in words) - 30 or not over[-1][4][-1:].isalpha() or not over[-1][4][:1].islower():
                return ""
            out = [over[-1]]
            for w in reversed(over[:-1]):
                if out[0][0] - w[2] > 12 or len(out) > 2 or not w[4][-1:].isalpha():
                    break
                out.insert(0, w)
            return " ".join(w[4] for w in out)[:40]

        def label_right(r):
            """The words just after a checkbox: what it means."""
            row = sorted([w for w in words if w[0] >= r.x1 - 1 and min(w[3], r.y1 + 3) - max(w[1], r.y0 - 3) > 0
                          and w[0] - r.x1 < 200], key=lambda w: w[0])
            on = [w for w in row if w[1] + (w[3] - w[1]) * 0.15 < (r.y0 + r.y1) / 2 < w[3] - (w[3] - w[1]) * 0.1]
            on = [w for w in on if w[0] - r.x1 < 20]
            if on:                                  # (not the small words above it or below)
                near = min(on, key=lambda w: abs((w[1] + w[3]) - (r.y0 + r.y1)) + max(w[0] - r.x1, 0))
                row = [w for w in row if abs((w[1] + w[3]) - (near[1] + near[3])) < near[3] - near[1]]
            out, x = [], r.x1
            for w in row:
                if w[0] - x > (20 if not out else 8) or len(" ".join(out)) > 40 or w[4][0] in CHECK_CHARS:
                    break
                out.append(w[4])
                x = w[2]
            return " ".join(out).strip(" :;,.")[:40]

        def label_box(r):
            """After a box to tick, just before it, or what its row begins with (in a table)."""
            own = [w[4] for w in words if len(w[4]) < 3 and w[4].isalnum() and w[4] not in "xXvV" and r.contains(fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2))]
            if len(own) == 1:
                return own[0]                       # (the number in a circle)
            row = sorted([w for w in words if w[2] <= r.x0 and min(w[3], r.y1) - max(w[1], r.y0) > 0.4 * (w[3] - w[1])], key=lambda w: w[0])
            n = next((k for k in range(1, len(row)) if row[k][0] - row[k - 1][2] > 8), len(row))
            return label_right(r) or label_left(r, 15) or " ".join(w[4] for w in row[:n]).strip(" :;,.")[:40] or label_row(r)

        def label_row(r):
            """What the row says after a box that is alone in the first cell of a table ("Maglione in lana")."""
            at = (r.tl + r.br) / 2
            row = next((row for t in self._find_tables(index) for row in t["rows"] if any(c and at in c for c in row)), ())
            for c in sorted((c for c in row if c and c.x0 > at.x), key=lambda c: c.x0):
                own = [w for w in words if fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) in c]
                if own:
                    y = min(w[3] for w in own)
                    return " ".join(w[4] for w in sorted(own) if w[3] - y < 3).strip(" :;,.")[:40]
            return ""

        def label_above(r):
            above = [w for w in words if w[3] <= r.y0 + 2 and r.y0 - w[3] < 18 and w[0] < r.x1 and w[2] > r.x0]
            above.sort(key=lambda w: (-w[3], w[0]))
            if not above:
                return ""
            y = above[0][3]
            ticks = [c.x1 for k, c, _ in cands if k == "checkbox" and c.y0 < y < c.y1 + 6]
            if ticks and any(w[0] > max(ticks) for w in above):         # after the last box to tick
                above = [w for w in above if w[0] > max(ticks)]
            row = sorted([w for w in above if abs(w[3] - y) < 3], key=lambda w: w[0])
            if row[0][4][0] in CHECK_CHARS + TICKED:           # (what a box to tick, or a ticked one, says)
                return ""
            return " ".join(w[4] for w in row).strip(" :")[:40]

        def label_below(r):
            """The name in the middle under the line of a signature."""
            row = sorted((w for w in words if -2 < w[1] - r.y1 < 9 and w[0] > r.x0 - 12 and w[2] < r.x1 + 12), key=lambda w: (round(w[3] / 3), w[0]))
            row = [w for w in row if abs(w[3] - row[0][3]) < 3]
            left = row and abs(row[0][0] - r.x0) < 3 and len(row) < 6 and row[-1][2] < r.x1 and row[0][4][0].isalpha()
            if not row or abs(row[0][0] + row[-1][2] - r.x0 - r.x1) > 12 and not left or any(b[0] - a[2] > 12 for a, b in zip(row, row[1:])):
                return ""
            over = sorted((w for w in words if -3 < r.y1 - w[3] < 30 and w[0] > r.x0 - 12 and w[2] < r.x1 + 12), key=lambda w: w[0])
            taken = over and any(abs(c.x0 - r.x0) < 3 and abs(c.x1 - r.x1) < 3 and 0 <= over[0][3] - c.y1 < 16 and c.y1 < r.y0 + 2 for c in abreast)      # (the name of the line above)
            if over and any(abs(w[3] - over[-1][3]) < 3 and 0 <= w[0] - over[-1][2] < 8 or abs(w[3] - over[0][3]) < 3 and 0 <= over[0][0] - w[2] < 8 for w in words):
                over = []                           # (a part of a longer row)
            if over and not taken and over[0][4][0] not in CHECK_CHARS + TICKED and abs(over[0][0] + over[-1][2] - r.x0 - r.x1) < 12:
                if row[0][4].lower().strip("()") == "firma" and len(row) == 1 and all(0 <= b[0] - a[2] < 8 for a, b in zip(over, over[1:])):
                    return " ".join(w[4] for w in over).strip(" :")[:40]        # ("(firma)" under it: who signs is over)
                return ""                           # (it is over the line)
            t = " ".join(w[4] for w in row).strip(" :")[:40]
            return t.strip("()") if t[0] == "(" else t

        def over_start(r):
            """How high over the line r the words are that begin where it does (0: there are none)."""
            return next((round(r.y1 - w[3]) for w in words if abs(w[0] - r.x0) < 3 and 4 < r.y1 - w[3] < 24), 0)

        def label_name(r):
            """Who signs, a name some room over the line, that begins where it does or is in the middle of it."""
            row = [w for w in words if w[3] <= r.y0 + 2 and r.y1 - w[3] < 60 and w[0] < r.x1 and w[2] > r.x0]
            row = sorted((w for w in row if w[3] > max(q[3] for q in row) - 3), key=lambda w: w[0])
            if not 1 < len(row) < 6 or not all(w[4][0].isupper() and w[4].replace("'", "").replace(".", "").isalpha() for w in row) \
                    or any(abs(w[3] - row[0][3]) < 3 and not any(w is q for q in row) for w in words) \
                    or min(abs(row[0][0] - r.x0), abs(row[0][0] + row[-1][2] - r.x0 - r.x1)) > 4:
                return ""
            return " ".join(w[4] for w in row)[:40]

        def label(r):
            """Beside it, above it where it begins, or on its row further to the left."""
            close = any(abs(w[0] - r.x0) < 12 and w[3] <= r.y0 + 2 and r.y0 - w[3] < 10
                        and not any(abs(v[3] - w[3]) < 3 and -1 < w[0] - v[2] < 12 for v in words)
                        # (nor the name of a blank on its own row)
                        and not any(c.y0 < w[3] - 2 < c.y1 and -2 < c.x0 - w[2] < 45 for _, c, _ in cands)
                        # (nor what is written on the line above, as long as this one)
                        and not any(abs(x0 - r.x0) < 3 and abs(x1 - r.x1) < 3 and -1 < y - w[3] + 2 < 5 and r.y1 - y > 8 for x0, x1, y in hlines) for w in words)
            under = label_below(r)
            if close and under and any(abs(c.y0 - r.y0) < 2 and abs(c.width - r.width) < 2 and c.x0 > r.x1 for c in abreast):
                close = False                       # two who sign side by side, each under a line
            row = [c for c in abreast if abs(c.y1 - r.y1) < 2 and abs(c.width - r.width) < 2]
            if len(row) > 2 and len({x for x in map(over_start, row) if x}) == 1 and all(map(over_start, row)):
                said = label_above(r + (0, 4, 0, 4))
                if said:
                    return said                     # a row of equal lines, each with its name over its beginning
            return label_left(r) or (label_above(r) if close else "") or under or label_left(r, 160) or label_above(r) or label_name(r)

        abreast, hlines = [], []                        # the lines to write on, each with the room over it; all the lines drawn across

        for b in raw.get("blocks", []):
            if b.get("type") != 0:
                continue
            for line in b["lines"]:
                horizontal = abs(line["dir"][0] - 1) < 1e-3
                for s in line["spans"]:
                    chars = s["chars"]
                    if not chars:
                        continue
                    text_boxes.append(fitz.Rect(s["bbox"]))
                    if not horizontal:
                        continue
                    size = s["size"]
                    base = s["origin"][1]
                    k = 0
                    while k < len(chars):
                        c = chars[k]["c"]
                        if c in CHECK_CHARS:
                            r = fitz.Rect(chars[k]["bbox"])
                            side = min(r.width, r.height, size) * 0.85
                            cx, cy = (r.x0 + r.x1) / 2, base - size * 0.35
                            box = fitz.Rect(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
                            cands.append(("checkbox", box, label_box(box)))
                            k += 1
                            continue
                        tick = re.match(r"\[\s{0,4}\]", "".join(q["c"] for q in chars[k:k + 6])) if c == "[" else None
                        if tick:                    # [ ] made with the keyboard
                            r = fitz.Rect(chars[k]["bbox"]) | chars[k + tick.end() - 1]["bbox"]
                            side, cx, cy = max(min(r.width, size) * 0.85, size * 0.6), (r.x0 + r.x1) / 2, base - size * 0.3
                            box = fitz.Rect(cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
                            cands.append(("checkbox", box, label_box(box)))
                            k += tick.end()
                            continue
                        if c in "_.…":
                            j = k
                            while j < len(chars) and chars[j]["c"] == c:
                                j += 1
                            n = j - k
                            if c != "_" and re.fullmatch(r"[\s.\u2026]*([\divxlc]{1,5}|[€$£]?\s*-?\d[\d.,]*\s*[€$£%]?)\s*", "".join(q["c"] for q in chars[j:])):
                                k = j                   # an index or a list of prices: the dots go to the number of a page, or to an amount
                                continue
                            within = k and chars[k - 1]["c"] == "(" and j < len(chars) and chars[j]["c"] == ")"
                            date = n > 1 and "/" in (chars[k - 1]["c"] if k else "", chars[j]["c"] if j < len(chars) else "")       # ..../..../......
                            if (c == "_" and (n >= 4 or n >= 2 and within)) or (c == "." and (n >= 6 or n > 2 and date)) or (c == "…" and n >= 2):
                                r = fitz.Rect(chars[k]["bbox"])
                                for ch in chars[k:j]:
                                    r |= fitz.Rect(ch["bbox"])
                                if r.width >= (8 if date else 10 if within else 15):
                                    box = fitz.Rect(r.x0, base - size * 1.05, r.x1, base + size * 0.3)
                                    goes = not "".join(q["c"] for q in chars[:k]).strip() and re.match(r"\s*[a-z\u00e0-\u00ff,(]", "".join(q["c"] for q in chars[j:]))
                                    cands.append(("text", box, label_left(box) or goes and label_over(box) or (label_above(box) or label_name(box) if c == "_" or not "".join(q["c"] for q in chars).strip(" ._\u2026") else "")))
                            k = j
                            continue
                        k += 1

        # lines to write on and empty boxes, drawn as vectors
        vlines, boxes = [], []

        def beside(x0, x1, y):
            """A short line to write on: right after a word, at the foot of its letters."""
            return any(-1 < x0 - w[2] < 9 and -5 < y - w[3] < 4 for w in words)
        try:
            drawings = PG.seen(page, True)
        except Exception:
            drawings = []
        solid = [fitz.Rect(d["rect"]) for d in drawings if d.get("fill") and min(d["fill"][:3]) < 0.95]
        dark = [fitz.Rect(d["rect"]) for d in drawings if d.get("fill") and sum(d["fill"][:3]) < 1.8]
        rings = [r for r, sign in LK.drawn_bullets(page) if sign == "○" and r.width <= 7]
        for d in drawings:
            r = fitz.Rect(d["rect"])
            if d["type"] == "s" and (7 < r.width < 20 or any(abs(r.x0 - q.x0) < 1 and abs(r.y0 - q.y0) < 1 for q in rings)) and abs(r.width - r.height) < 1 and any(i[0] == "c" for i in d["items"]):
                if any(w[4].strip().isalnum() and w[4] not in "xX" and fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) in r for w in words):
                    continue                        # (a key to press, with its letter)
                cands.append(("checkbox", r, label_box(r)))       # a box with round corners, or a circle
                continue
            if len(d["items"]) > 3 and any(i[0] in ("c", "qu") or i[0] == "l" and min(abs(i[1].x - i[2].x), abs(i[1].y - i[2].y)) > 1 for i in d["items"]):
                # a shape: its sides are not lines to write on; one with round corners may be a box
                straight = sum(max(abs(i[1].x - i[2].x), abs(i[1].y - i[2].y)) for i in d["items"] if i[0] == "l")
                if "s" in d["type"] and straight > (r.width + r.height) * 1.5 and any(i[0] == "c" for i in d["items"]) and not (d.get("fill") and sum(d["fill"][:3]) < 2.4):
                    boxes.append(r)
                elif d["type"] == "f" and straight > (r.width + r.height) * 1.5 and 12 <= r.height <= 34 and r.width >= 40 and min(d["fill"][:3]) > 0.8 \
                        and any(abs(w[0] - r.x0) < 6 and -1 < r.y0 - w[3] < 8 for w in words):
                    boxes.append(r)                             # a coloured box, with its name over it
                continue
            for it in _sides_as_box(d["items"]):
                if it[0] == "l":
                    p, q = it[1], it[2]
                    if abs(p.y - q.y) < 0.8 and (abs(p.x - q.x) >= 18):
                        hlines.append((min(p.x, q.x), max(p.x, q.x), (p.y + q.y) / 2))
                    elif abs(p.x - q.x) < 0.8 and abs(p.y - q.y) > 4:
                        vlines.append(((p.x + q.x) / 2, min(p.y, q.y), max(p.y, q.y)))
                elif it[0] == "re":
                    r = fitz.Rect(it[1])
                    if r.height < 1.6 and r.width >= 18:
                        hlines.append((r.x0, r.x1, (r.y0 + r.y1) / 2))
                    elif r.width < 1.6 and r.height > 4:
                        vlines.append(((r.x0 + r.x1) / 2, r.y0, r.y1))
                    else:
                        filled_dark = d.get("fill") and sum(d["fill"][:3]) < 2.4
                        if not filled_dark:
                            boxes.append(r)
        boxes += _row_of_letters(vlines, [r for d in drawings for r in [fitz.Rect(d["rect"])] if r.height < 1.6 and r.width > 4])
        pictures = [fitz.Rect(q["bbox"]) for q in PG.pictures(page)]
        # a frame round a drawing is no box to write in, nor is an empty cell among written ones
        shapes = [fitz.Rect(d["rect"]) for d in drawings if any(i[0] == "c" for i in d["items"])]
        frames = [r for r in boxes if r.height >= 34 and any(q in r and q.width > 6 and q.height > 6 and abs(q) < abs(r) * 0.8 for q in shapes)
                  or r.height > 60 and (sum(q in r and q.width > 6 and q.height > 6 and abs(q) < abs(r) * 0.8 for q in solid) > 1          # (the bars of a chart, its points)
                                        or sum(q in r and q.width > 2 for q in shapes) > 2)]
        boxes = [r for r in boxes if r not in frames]
        chars = [fitz.Point((c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2) for b in raw.get("blocks", [])
                 for l in b.get("lines", []) for s in l["spans"] for c in s["chars"] if c["c"].isalnum() and c["c"] not in "xX"]
        boxes = [r for r in boxes if r.width > 20 or r.height > 20 or not any(p in r for p in chars)]
        names = [q for q in dark if any(p in q for p in chars)]         # the head of a table with bands of colour
        boxes = [r for r in boxes if r not in solid or not any(abs(q.x0 - r.x0) < 1 and abs(q.x1 - r.x1) < 1 and q.y1 < r.y0 + 2 for q in names)]
        # little boxes in a row, one for each letter (a tax code): a single field
        boxes = PG.by_rows(boxes, tol=3)
        k = 0
        while k < len(boxes):
            j = k + 1
            while j < len(boxes) and abs(boxes[j].x0 - boxes[j - 1].x1) < max(2.5, min(boxes[k].width * 0.35, 5)) and abs(boxes[j].y0 - boxes[k].y0) < 1.5 \
                    and abs(boxes[j].width - boxes[k].width) < 1.5 and abs(boxes[j].height - boxes[k].height) < 1.5:
                j += 1
            if j - k >= 4 and 6 <= boxes[k].width <= 30 and 6 <= boxes[k].height <= 34:
                r = fitz.Rect(boxes[k].tl, boxes[j - 1].br)
                if not any(_overlaps(t, r, 0.2) for t in text_boxes):
                    cands.append((f"comb {j - k}", r, label(r)))
                del boxes[k:j]
            else:
                k = j
        # a table of data, mostly written (a time sheet): its empty cells, with a colour of their own, ask for nothing
        full = [t["bbox"] for t in self._find_tables(index) if len(t["rows"]) > 6 and len(t["rows"][0]) > 4 and _mostly_written(t["rows"], chars)] if boxes and not real.rotation else []
        grids = [t["bbox"] + (-1, -1, 1, 1) for t in self._find_tables(index) if len(t["rows"]) > 2 and len(t["rows"][0]) > 6] if boxes and not real.rotation else []
        # (the empty corner of a table, with names along its top and down its side)
        said = lambda c: c is not None and any(p in c for p in chars)                       # noqa: E731
        corners = [t["rows"][0][0] for t in self._find_tables(index) if len(t["rows"]) > 2 and len(t["rows"][0]) > 2 and t["rows"][0][0] and not said(t["rows"][0][0])
                   and all(said(c) for c in t["rows"][0][1:]) and all(r and said(r[0]) for r in t["rows"][1:])] if boxes and not real.rotation else []
        # (nor what a row of totals leaves empty under a column of numbers: the only one of its row and of its column)
        for t in self._find_tables(index) if boxes and not real.rotation else []:
            last = t["rows"][-1]
            # (nor the only cell without a note, on the colour of its row)
            void = [c for r in t["rows"] for c in r if c and not said(c)]
            if len(t["rows"]) > 3 and len(last) > 2 and len(void) == 1 and any(max(abs(a - b) for a, b in zip(q, void[0])) < 3 for q in solid):
                corners.append(void[0])
            if len(t["rows"]) > 3 and len(last) > 3 and all(len(r) == len(last) and all(r) for r in t["rows"]):
                bare = [k for k, c in enumerate(last) if not said(c)]
                above = [page.get_textbox(r[bare[0]]).strip() for r in t["rows"][1:-1]] if len(bare) == 1 else []
                if above and all(re.fullmatch(r"[-−+€]?\s?\d[\d.,]*\s?[%€]?", x) for x in above):
                    corners.append(last[bare[0]])
        paints = [(fitz.Rect(d["rect"]), tuple(d["fill"])) for d in drawings if d.get("fill") and min(d["fill"]) < 0.97 and 5.5 < d["rect"].width < 21 and abs(d["rect"].width - d["rect"].height) < 1]
        for r in boxes:
            if any(max(abs(a - b) for a, b in zip(q, r)) < 3 for q in corners):
                continue
            if r.height <= 34 and any((fitz.Rect(q) + (-2, -2, 2, 2)).contains(r) for q in full):
                continue
            if 6 <= r.width <= 20 and 6 <= r.height <= 20 and abs(r.width - r.height) < 3:
                if r in solid and any(r in t for t in grids):
                    continue                        # (a square cell of a table, with a colour: a day in a register)
                mine = next((c for q, c in paints if max(abs(a - b) for a, b in zip(q, r)) < 1.2), None)
                if mine and any(c != mine and abs(q.y0 - r.y0) < 1.2 and abs(q.y1 - r.y1) < 1.2 and abs(q.x0 - r.x0) > 3 for q, c in paints):
                    continue                        # (the squares of a legend, each of a colour of its own)
                cands.append(("checkbox", fitz.Rect(r), label_box(r)))
            elif r.width >= 60 and 12 <= r.height <= 300:
                inner = fitz.Rect(r.x0 + 2, r.y0 + 2, r.x1 - 2, r.y1 - 2)
                # (a day without a turn, in a table that is nearly all written)
                alike = [q for q in boxes if abs(q.width - r.width) < 1 and abs(q.height - r.height) < 1]
                if len(alike) > 11 and sum(any(p in q for p in chars) for q in alike) > len(alike) * 0.75:
                    continue
                if not any(_overlaps(t, inner, 0.2) for t in text_boxes) and (r.height <= 60 or label(r) and r.width > 150 and not any(
                        r.intersects(q) for q in pictures) and not any(q != r and q in r for q in boxes)):
                    cands.append(("area" if r.height > 34 else "text", inner, label(r)))
        # lines of dots drawn one by one: with who signs under them, or right after the name of what is to be written
        for r, _, _ in LK.rows_of_dots(page):
            y = (r.y0 + r.y1) / 2
            row = [w for w in words if w[1] < y < w[3] + 3]
            if r.width >= 50 and not any(-1 < w[0] - r.x1 < 20 or w[0] < r.x1 - 2 and w[2] > r.x0 + 2 for w in row) and (
                    beside(r.x0, r.x1, y) or label_below(r) and not any(w[0] < r.x1 and w[2] > r.x0 and 0 <= y - w[3] < 10 for w in words)):
                hlines.append((r.x0, r.x1, y))
        whole = []                                      # (the row of a table may be drawn a cell at a time)

        def sums(y):
            """Is it the line over the totals of a table?"""
            row = sorted((w for w in words if -3 < w[1] - y < 10), key=lambda w: w[0])
            return len(row) > 1 and MK._TOTAL.match(row[0][4]) and re.fullmatch(r"-?[\d.,]*\d[\d.,]*", row[-1][4])
        hlines = [h for h in hlines if not sums(h[2])]
        for x0, x1, y in sorted(hlines, key=lambda h: (round(h[2]), h[0])):
            if whole and abs(whole[-1][2] - y) < 0.8 and x0 - whole[-1][1] < 1:
                whole[-1] = (whole[-1][0], max(x1, whole[-1][1]), y)
            else:
                whole.append((x0, x1, y))
        whole = [h for h in whole if (h[1] - h[0] >= 50 or beside(*h)) and not any(f.width < page.rect.width * 0.7 and fitz.Rect(h[0], h[2] - 1, h[1], h[2] + 1) in f for f in frames)]

        def heads(x0, x1, y):
            """Does a row of names in columns stand under this line, and one more line under it?"""
            low = min((h[2] for h in whole if abs(h[0] - x0) < 3 and abs(h[1] - x1) < 3 and 8 < h[2] - y < 45), default=None)
            row = sorted((w for w in words if low and y < (w[1] + w[3]) / 2 < low and w[0] >= x0 - 2 and w[2] <= x1 + 2), key=lambda w: w[0])
            return low if row and row[-1][2] - row[0][0] > (x1 - x0) * 0.6 and any(b[0] - a[2] > 8 for a, b in zip(row, row[1:])) else None
        # the lines of a chart, each with its value beside it (not 1, 2, 3: those are answers to give)
        marks = {}
        for h in whole:
            at = [w[4] for w in words if -2 < h[0] - w[2] < 20 and w[1] - 1 < h[2] < w[3] + 1]
            if len(at) == 1 and re.fullmatch(r"[-−]?\d[\d.,]*\s?[%€$]?", at[0]):
                marks.setdefault((round(h[0]), round(h[1])), []).append((h, at[0].rstrip(".")))
        chart = [h for some in marks.values() if len(some) > 2 and [v for _, v in some] != [str(k) for k in range(1, len(some) + 1)] for h, _ in some]
        whole = [h for h in whole if h not in chart]
        # the lines from a dish to its price, from a chapter to its page
        near = lambda x, y: {w[4] for w in words if x(w) and w[1] - 1 < y < w[3] + 1}                               # noqa: E731
        led = [h for h in whole if near(lambda w: -2 < h[0] - w[2] < 12, h[2]) and any(                              # noqa: B023
            re.fullmatch(r"€|EUR|€?\d[\d.]*(,\d+)?€?", t) for t in near(lambda w: -2 < w[0] - h[1] < 12, h[2]))]      # noqa: B023
        whole = [h for h in whole if len(led) < 2 or h not in led]
        # (nor the ones over and under a word, nor the empty corner beside the coloured names of the columns)
        from .zones import _between_lines
        twins = [p["bbox"] for p in _between_lines(page, page.rect.width)]
        whole = [h for h in whole if not any(abs(h[0] - q.x0) < 1.5 and abs(h[1] - q.x1) < 1.5 and q.y0 - 1.5 < h[2] < q.y1 + 1.5 for q in twins)
                 and sum(abs(q.y1 - h[2]) < 1.5 and q.x0 > h[1] - 1.5 and q.height > 14 for q in names) < 2]
        ends = [(h[0], heads(*h)) for h in whole]
        grids_ = [t["bbox"] for t in self._find_tables(index)]          # (the foot of a table is no line to write on)
        abreast += [fitz.Rect(h[0], h[2] - 15, h[1], h[2] - 0.6) for h in whole]
        for k, (x0, x1, y) in enumerate(whole):
            if ends[k][1] or any(low == y and abs(x - x0) < 3 for x, low in ends):
                continue
            # a line of a table (with vertical lines at its ends) is not a line to write on
            if any(abs(vx - x0) < 2.5 or abs(vx - x1) < 2.5 for vx, vy0, vy1 in vlines if vy0 - 2 <= y <= vy1 + 2):
                continue
            # (not over the line of the row above)
            box = fitz.Rect(x0, max([y - 15] + [h[2] + 1 for h in whole if h[0] < x1 and h[1] > x0 and y - 15 <= h[2] < y - 9]), x1, y - 0.6)
            # the foot of a chart: its bars stand on it
            if sum(abs(q.y1 - y) < 1.5 and q.height > 5 and x0 - 1 < q.x0 and q.x1 < x1 + 1 and q.width < (x1 - x0) / 2 for q in solid) > 1:
                continue
            # the line over the notes at the foot of the page
            under = min((w for w in words if -4 < w[0] - x0 < 15 and -2 < w[1] - y < (12 if w[3] - w[1] > 9 else 24)), key=lambda w: (w[0] - x0 > 4, w[0] if w[0] - x0 > 4 else w[1]), default=None)
            if under and not label_left(box) and x1 - x0 < page.rect.width * 0.5 and re.match(r"(\d{1,3}|\*{1,3})(\D|$)", under[4]) \
                    and not any(h[2] > y + 4 and h[0] < x1 for h in whole):
                continue
            # a line under some text is an underline: the place is taken
            if any(_overlaps(t, box, 0.25) for t in text_boxes):
                continue
            if x1 - x0 > page.rect.width * 0.7 and not label_left(box) and not any(f.x0 < x0 - 3 and x1 + 3 < f.x1 and f.y0 < y - 12 and y + 3 < f.y1 for f in boxes) \
                    and not any(abs(h[0] - x0) < 3 and abs(h[1] - x1) < 3 and 8 < abs(h[2] - y) < 45 and not (h[2] < y and any(abs(b.y1 - h[2]) < 1.5 and abs(b.x0 - x0) < 3 and abs(b.x1 - x1) < 3 for b in grids_)) for h in whole) \
                    and not any(w[4].endswith(":") and 0 <= y - w[3] < 30 and not any(abs(v[3] - w[3]) < 2 and v[0] > w[2] for v in words) for w in words):
                continue                                # from side to side, alone: it divides the page
            # nor a long one in the middle, between two texts that are in the middle too (the foot of a notice)
            if abs(x0 + x1 - page.rect.width) < 6 and x1 - x0 > page.rect.width * 0.5:
                near = [[w for w in words if test(w)] for test in (lambda w: 0 < y - w[3] < 24, lambda w: 0 < w[1] - y < 24)]        # noqa: B023
                if all(some and abs(min(w[0] for w in some) + max(w[2] for w in some) - x0 - x1) < 6 and min(w[0] for w in some) > x0 + 12 for some in near):
                    continue
            # a short line in the middle, between two verses or two parts of the text
            over = max((w for w in words if w[3] < y and w[0] < x1 and w[2] > x0), key=lambda w: w[3], default=None)
            for w in sorted((w for w in words if over and abs(w[3] - over[3]) < 2), key=lambda w: w[0]):
                over = w if 0 <= w[0] - over[2] < 10 else over
            if abs(x0 + x1 - page.rect.width) < 6 and x1 - x0 < 130 and over and over[4][-1] in ".,;!?\u2026\u00bb\u201d" and not label_left(box) and not label_below(box):
                continue
            cands.append(("text", box, label(box)))

        for k, (kind, c, name) in enumerate(cands):
            whole = next((n for r, n in cells if n and fitz.Point((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2) in r), "")
            if whole and kind == "checkbox":        # (a circle under the name of its column)
                cands[k] = kind, c, whole
            elif name and re.search(r":\d\d$", whole) and (whole.startswith(name + " ") or whole.endswith(" " + name)):
                cands[k] = kind, c, whole           # (in a timetable: the day and the hours, not one of them)
            if not name:                            # the box of a cell far from its name
                # (or the next line of an answer, with nothing written between it and the line above)
                above = next((n for q, r, n in reversed(cands[:k]) if q == kind == "text" and n and abs(r.x0 - c.x0) < 3 and abs(r.x1 - c.x1) < 3 and 8 < c.y1 - r.y1 < 45
                              and not any(w[0] < c.x1 and w[2] > c.x0 and r.y1 < (w[1] + w[3]) / 2 < c.y1 for w in words)), "")
                cands[k] = kind, c, whole or above
        cands += [("text", r, name or label_left(r, 160)) for r, name in cells if not any(fitz.Point((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2) in r for _, c, _ in cands)]

        out = []
        for kind, r, label in cands:
            r = r & page.rect
            if r.is_empty or r.width < 5 or r.height < 5:
                continue
            if any(_overlaps(r, t, 0.3) for t in taken):
                continue
            taken.append(r)
            out.append((kind, self._text_rect(real, r), label))
            if len(out) >= 120:
                break
        return out

    def flatten(self, forms=True, annots=True):
        """Form fields and / or comments drawn into the pages: they can no longer be
        changed, and look the same everywhere."""
        with self.lock:
            if not forms and not annots:
                raise RuntimeError("Scegli cosa appiattire.")
            self._checkpoint()
            self.doc.bake(annots=bool(annots), widgets=bool(forms))
            self._touch(*range(len(self.doc)))
            return self.info()

    # ================================================================== crop and resize pages
    def _content_box(self, page):
        """Where something is printed on the page (displayed coordinates)."""
        z = 0.75
        pix = page.get_pixmap(matrix=fitz.Matrix(z, z), colorspace=fitz.csGRAY, alpha=False, annots=True)
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        ys, xs = np.nonzero(a < 235)
        if not len(xs):
            return None
        return fitz.Rect(xs.min() / z, ys.min() / z, (xs.max() + 1) / z, (ys.max() + 1) / z)

    def crop_pages(self, spec="", rect=None, margins=None, auto=False):
        """Cut the edges of pages: a rectangle drawn on the page, margins in millimetres
        [top, right, bottom, left], or automatically around what is printed."""
        with self.lock:
            pages = parse_pages(spec, len(self.doc))
            plans = []
            for i in pages:
                page = self.doc[i]
                R = page.rect
                if auto:
                    c = self._content_box(page)
                    if c is None:
                        continue
                    pad = 4 * MM
                    r = fitz.Rect(c.x0 - pad, c.y0 - pad, c.x1 + pad, c.y1 + pad) & R
                elif margins:
                    t, rr, b, l = [max(0.0, float(x or 0)) * MM for x in (list(margins) + [0, 0, 0, 0])[:4]]
                    r = fitz.Rect(l, t, R.width - rr, R.height - b)
                elif rect:
                    r = fitz.Rect(rect) & R
                else:
                    raise RuntimeError("Indica cosa ritagliare.")
                if r.is_empty or r.width < 36 or r.height < 36:
                    raise RuntimeError(f"Il ritaglio della pagina {i + 1} è troppo piccolo.")
                if abs(r.x0) + abs(r.y0) + abs(r.x1 - R.width) + abs(r.y1 - R.height) < 0.5:
                    continue
                plans.append((i, r))
            if not plans:
                return {**self.info(), "cropped": 0}
            self._checkpoint(plans[0][0] if len(plans) == 1 else None)
            for i, r in plans:
                page = self.doc[i]
                cb = page.cropbox
                u = (r * page.derotation_matrix).normalize()
                _set_box(page, "CropBox", _shown_box(page, fitz.Rect(u.x0 + cb.x0, u.y0 + cb.y0, u.x1 + cb.x0, u.y1 + cb.y0)))
            self._forget_pages([i for i, _ in plans])
            self._touch(*[i for i, _ in plans])
            return {**self.info(), "cropped": len(plans)}

    def reset_crop(self, spec=""):
        with self.lock:
            pages = [i for i in parse_pages(spec, len(self.doc)) if tuple(_shown_box(self.doc[i])) != tuple(self.doc[i].mediabox)]
            if not pages:
                return {**self.info(), "cropped": 0}
            self._checkpoint(pages[0] if len(pages) == 1 else None)
            for i in pages:
                _set_box(self.doc[i], "CropBox", self.doc[i].mediabox)
            self._forget_pages(pages)
            self._touch(*pages)
            return {**self.info(), "cropped": len(pages)}

    def _rebuild(self, new):
        """The document is replaced by `new` (same number of pages or not)."""
        try:
            toc = PG.read_toc(self.doc)
            if toc:
                PG.write_toc(new, [t for t in toc if t[2] <= len(new)])
        except Exception:
            pass
        try:
            new.set_metadata({k: v for k, v in self.doc.metadata.items()
                              if k in ("title", "author", "subject", "keywords", "creator", "producer",
                                       "creationDate", "modDate") and v})
        except Exception:
            pass
        self._take(new)

    def _take(self, new):
        data = new.tobytes(garbage=gc(new, 3), deflate=True)
        self.doc = fitz.open(stream=data, filetype="pdf")
        self.doc_gen += 1                     # readings in progress were made on the old pages
        self.resolver = F.FontResolver(self.doc)

    def resize_pages(self, spec="", size="A4", width=None, height=None):
        """Put pages on another paper size, scaled to fit, with their comments, fields and links."""
        with self.lock:
            W, H = _size(size, width, height)
            pages = sorted(set(parse_pages(spec, len(self.doc))))
            self._checkpoint()
            new = fitz.open(stream=self.doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE), filetype="pdf")
            for i in pages:
                r = new[i].rect
                resize(new, i, *((H, W) if r.width > r.height else (W, H)))
            self._take(new)
            self._forget_pages(pages)
            self._touch(*range(len(self.doc)))
            return {**self.info(), "resized": len(pages)}

    def nup_bytes(self, cols=2, rows=1, size="A4", spec="", border=False, landscape=None):
        """Several pages on each sheet: a new document."""
        with self.lock:
            cols, rows = max(1, int(cols)), max(1, int(rows))
            per = cols * rows
            if per < 2:
                raise RuntimeError("Scegli almeno due pagine per foglio.")
            pages = parse_pages(spec, len(self.doc))
            W, H = _size(size)
            if landscape is None:
                first = self.doc[pages[0]].rect
                landscape = (cols > rows) == (first.height >= first.width)
            if landscape:
                W, H = H, W
            src = _baked(self.doc)
            out = fitz.open()
            m, g = 18, 10
            cw, ch = (W - 2 * m - (cols - 1) * g) / cols, (H - 2 * m - (rows - 1) * g) / rows
            sheet = None
            for k, pno in enumerate(pages):
                j = k % per
                if j == 0:
                    sheet = out.new_page(width=W, height=H)
                cx, cy = j % cols, j // cols
                cell = fitz.Rect(m + cx * (cw + g), m + cy * (ch + g), m + cx * (cw + g) + cw, m + cy * (ch + g) + ch)
                r = src[pno].rect
                place = _fit((r.width, r.height), cell)
                sheet.show_pdf_page(place, src, pno)
                if border:
                    sheet.draw_rect(place, color=(0.6, 0.6, 0.6), width=0.5)
            return out.tobytes(garbage=gc(out, 3), deflate=True)

    def booklet_bytes(self, size="A4"):
        """An A5 booklet on A4 sheets (or the half of the chosen size): print on both sides,
        fold in the middle and staple."""
        with self.lock:
            W, H = _size(size)
            W, H = max(W, H), min(W, H)                 # landscape sheet
            src = _baked(self.doc)
            n = len(src)
            N = n + (-n) % 4
            out = fitz.open()
            halves = (fitz.Rect(0, 0, W / 2, H), fitz.Rect(W / 2, 0, W, H))
            for s in range(N // 4):
                for left, right in ((N - 1 - 2 * s, 2 * s), (2 * s + 1, N - 2 - 2 * s)):
                    sheet = out.new_page(width=W, height=H)
                    for pno, half in ((left, halves[0]), (right, halves[1])):
                        if pno < n:
                            r = src[pno].rect
                            box = fitz.Rect(half.x0 + 12, half.y0 + 12, half.x1 - 12, half.y1 - 12)
                            sheet.show_pdf_page(_fit((r.width, r.height), box), src, pno)
            return out.tobytes(garbage=gc(out, 3), deflate=True)

    # ================================================================== bookmarks
    def bookmarks(self):
        with self.lock:
            out = []
            for lvl, title, page, d in PG.read_toc(self.doc):
                # what the bookmark is besides its title comes back with it in set_bookmarks
                more = {k: d[k] for k in ("color", "bold", "italic", "collapse", "zoom") if d.get(k)}
                if page < 1:                    # out of this document: a web address, another file
                    more["out"] = {k: list(v) if isinstance(v, fitz.Point) else v for k, v in d.items() if k in ("kind", "uri", "file", "page", "to", "zoom")}
                elif d.get("to"):
                    more["to"] = [round(v, 2) for v in d["to"]]
                out.append({"level": lvl, "title": title, "page": page - 1 if page >= 1 else -1, **more})
            return out

    def set_bookmarks(self, items):
        """items: [{level, title, page}] in order; levels are fixed so the tree is valid."""
        with self.lock:
            n = len(self.doc)
            toc, prev = [], 0
            for it in items or []:
                title = str(it.get("title", "")).strip() or "Senza titolo"
                lvl = max(1, min(int(it.get("level") or 1), prev + 1))
                page = min(int(it.get("page") or 0), n - 1)
                d = {k: it[k] for k in ("color", "bold", "italic", "collapse", "zoom", "to") if it.get(k)}
                d["kind"] = fitz.LINK_GOTO if page >= 0 else fitz.LINK_NONE
                if page < 0:
                    d.update(it.get("out") or {})
                    if isinstance(d.get("to"), (list, tuple)):
                        d["to"] = fitz.Point(d["to"])
                toc.append([lvl, title, page + 1 if page >= 0 else -1, d])
                prev = lvl
            self._checkpoint()
            PG.write_toc(self.doc, toc)
            self._touch()
            return {**self.info(), "bookmarks": self.bookmarks()}

    def bookmarks_from_headings(self):
        """Titles found in the text (bigger or bold short lines), as bookmarks to propose."""
        with self.lock:
            sizes = Counter()
            lines, heads = [], {}                   # heads: a line in bold with other text right under it -> is that a paragraph?
            for i, page in enumerate(self.doc):
                d = PG.together(page.get_text("dict"), page, fitz.TEXTFLAGS_DICT)
                way = Counter(tuple(round(v) for v in l["dir"]) for b in d["blocks"] for l in b.get("lines", ())).most_common(1)
                # what is written in a form field is not a title
                fields = [fitz.Rect(w.rect) for w in (page.widgets() or [])]
                for b in d["blocks"]:
                    if b.get("type") != 0:
                        continue
                    blines = LK.stretched(b["lines"], lambda l: l["bbox"], LK.one_line) if all(l["dir"][0] > 0.99 for l in b["lines"]) else b["lines"]
                    heavy = [all(s["flags"] & 16 or "bold" in s["font"].lower() for s in l["spans"] if s["text"].strip()) for l in blines]
                    for n, l in enumerate(blines):
                        if fields and any(f.contains(fitz.Point((l["bbox"][0] + l["bbox"][2]) / 2, (l["bbox"][1] + l["bbox"][3]) / 2)) for f in fields):
                            continue
                        spans = [s for s in l["spans"] if s["text"].strip()]
                        if not spans:
                            continue
                        text = "".join(s["text"] for s in l["spans"]).strip()
                        for s in spans:
                            sizes[round(s["size"], 1)] += len(s["text"])
                        size = max(s["size"] for s in spans)
                        bold = all(s["flags"] & 16 or "bold" in s["font"].lower() for s in spans)
                        if tuple(round(v) for v in l["dir"]) != way[0][0]:
                            bold = False            # (the name of a room written upwards)
                        if n == 0 and bold and len(blines) > 2 and not heavy[1] and blines[1]["bbox"][1] > l["bbox"][3] - size * 0.5 and text[-1] not in ".,;:":
                            # (an invoice has its number and its date under its name)
                            heads[len(lines)] = not LK.by_hand(LK.said(blines[1:])) or all(re.match(r"\s*(n\.|nr\.|del|dal) ?\d", t) for _, t in LK.said(blines[1:]))
                        lines.append((i, l["bbox"], text, round(size, 1), bold, len(blines)))
            if not sizes:
                return []
            # a paragraph all in bold may be written line by line: its last, short line is not a title
            run, runs = 1, []                       # (how many lines alike in a row, for each line)
            for k in range(1, len(lines) + 1):
                a, b = lines[k - 1], lines[k] if k < len(lines) else None
                if b and a[0] == b[0] and a[3:5] == b[3:5] and abs(a[1][0] - b[1][0]) < a[3] * 2 and 0 < b[1][1] - a[1][1] < a[3] * 1.7:
                    run += 1
                    continue
                for j in range(k - run, k):
                    lines[j] = (*lines[j][:5], max(lines[j][5], run))
                    runs.append(run)
                run = 1
            body = sizes.most_common(1)[0][0]
            # (over some lines that are no paragraph it is a title if others like it, one under the other, are)
            look = lambda l: (l[0], 0 if re.match(r"\d{1,2}[.)] ", l[2]) else round(l[1][0] / 3), *l[3:5])                 # noqa: E731
            alike = {look(l) for k, l in enumerate(lines) if l[4] and runs[k] == 1 and (l[5] == 1 or heads.get(k))}
            for k, flows in heads.items():
                if runs[k] == 1 and (flows or look(lines[k]) in alike):
                    lines[k] = (*lines[k][:5], 1)
            # the rows of a table and the lines of an address, bigger than small print, are not titles
            rows, looks = Counter((i, round((q[1] + q[3]) / 6), z, h) for i, q, _, z, h, _ in lines), {}
            for (i, q, _, z, h, _), nb in zip(lines, runs):
                n = max(rows[i, round((q[1] + q[3]) / 6) + d, z, h] for d in (-1, 0, 1))
                looks.setdefault((z, h), []).append(n > 2 or not h and (nb > 2 or n > 1))
            # (some names in bold side by side, row after row, are the cards of a catalogue)
            deep = {}
            for (i, _, z, h), n in rows.items():
                deep.setdefault((z, h), []).append(n)
            common = {k for k, some in looks.items() if sum(some) > len(some) * 0.5 and not (k[1] and len(deep[k]) > 2 and len(set(deep[k])) == 1)}
            # "Total" and its amount, the name of a thing and, beside it, what it is: not titles
            labels, seen = {}, {}
            for l in lines:
                seen.setdefault((l[0], round(l[1][3] / 4)), []).append(l)
            for at, (i, q, _, z, h, _) in enumerate(lines):
                right = [l for d in (-1, 0, 1) for l in seen.get((i, round(q[3] / 4) + d), ()) if h and l[1][0] > q[2] + 2 and abs(l[1][3] - q[3]) < 2]
                if right:
                    labels[at] = (i, round(q[0] / 2), round(min(l[1][0] for l in right) / 2)), min(right, key=lambda l: l[1][0])
            pairs = Counter(k for k, _ in labels.values())
            labels = {at for at, (k, l) in labels.items() if not l[4] and pairs[k] > 2 or _AMOUNT.fullmatch(l[2])}
            # who a letter is for: the lines over the one with the post code too
            for at, l in enumerate(lines):
                k = at if re.match(r"\d{5} +[^\W\d_]", l[2]) else -1
                while k >= 0 and at - k < 5 and lines[k][0] == l[0] and lines[k][3:5] == l[3:5] and (k == at or 0 < lines[k + 1][1][1] - lines[k][1][1] < l[3] * 1.7):
                    labels.add(k)
                    k -= 1
            repeated = Counter(t for _, _, t, _, _, _ in lines)
            npages = len(self.doc)
            cands = []
            last = skipped = None
            for at, (i, box, text, size, bold, nb) in enumerate(lines):
                if len(text) < 3 or len(text) > 90 or not re.search(r"[^\W\d_]{2}", text):
                    continue
                if npages > 2 and repeated[text] > max(2, npages * 0.3):
                    continue                          # running headers and footers
                if (size, bold) in common and size < body * 1.7:
                    continue
                if at in labels and size < body * 1.7 or _AMOUNT.fullmatch(text) or len(text.split()) > 6 and text[-1] == "." and size < body * 1.3 or re.fullmatch(r"(https?://|www\.)\S+|\S+@\S+\.\w+", text):
                    continue
                if size >= body * 1.18 or (bold and size >= body * 0.98 and nb <= 2 and len(text) < 70):
                    if cands and last is lines[at - 1] and last[0] == i and last[3:5] == (size, bold) and -size < box[1] - last[1][3] < size * 0.7 \
                            and box[1] > last[1][1] + size * 0.5 and min(box[2], last[1][2]) > max(box[0], last[1][0]) and len(cands[-1][2] + text) < 120 \
                            and (len(last[2]) > 20 and (last[2] + text).isupper() or not LK.by_hand([(last[1], last[2]), (box, text)])):
                        before, between = LK.join(cands[-1][2], text)       # a title on two lines
                        cands[-1] = (i, tuple(fitz.Rect(cands[-1][1]) | box), before + between + text, size, bold)
                    elif text[0].islower() and size < body * 1.7:
                        skipped = lines[at]         # (the end of a label on two lines)
                        continue
                    elif skipped and skipped is lines[at - 1] and skipped[0] == i and skipped[3:5] == (size, bold) and -size < box[1] - skipped[1][3] < size * 0.7 and skipped[2][-1] not in ".:;":
                        continue                    # (it goes on)
                    else:
                        cands.append((i, box, text, size, bold))
                    last = lines[at]
            # some side by side in a table are the names of its columns
            for i in {c[0] for c in cands}:
                own = [c for c in cands if c[0] == i]
                pairs = [c for c in own if any(q is not c and abs(q[1][3] - c[1][3]) < c[3] * 1.6 and (q[1][0] > c[1][2] or q[1][2] < c[1][0]) and q[3:] == c[3:] for q in own)]
                for t in self._find_tables(i) if pairs else ():
                    box = fitz.Rect(t["bbox"])
                    heads = [c for c in pairs if fitz.Point((c[1][0] + c[1][2]) / 2, (c[1][1] + c[1][3]) / 2) * self.doc[i].rotation_matrix in box]
                    if len(heads) > 1:
                        cands = [c for c in cands if not any(c is h for h in heads)]
            if not cands:
                return []
            # from the top of the page down, whatever the order they were written in; a page in
            # columns stays in the order of its text
            for i in {c[0] for c in cands}:
                at = [k for k, c in enumerate(cands) if c[0] == i]
                own = [cands[k] for k in at]
                if max(c[1][0] for c in own) < min(c[1][2] for c in own):
                    for k, c in zip(at, sorted(own, key=lambda c: c[1][1])):
                        cands[k] = c
            levels = sorted({c[3] for c in cands}, reverse=True)[:3]
            out = []
            for i, box, text, size, bold in cands:
                lvl = next((k + 1 for k, s in enumerate(levels) if size >= s - 0.05), 3)
                if out and out[-1]["page"] == i and out[-1]["title"] == text:
                    continue
                r = self._shown(self.doc[i], fitz.Rect(box))
                out.append({"level": lvl, "title": re.sub(r"\s+", " ", text), "page": i, "to": [0, round(max(r.y0 - 12, 0), 2)]})
            above = []                                    # (titles that look the same are on the same level)
            for o in out:
                while above and above[-1] >= o["level"]:
                    above.pop()
                above.append(o["level"])
                o["level"] = len(above)
            return out[:300]

    # ================================================================== links
    def links(self, index):
        with self.lock:
            page = self.doc[int(index)]
            out = []
            for l in page.get_links():
                kind = {fitz.LINK_URI: "uri", fitz.LINK_GOTO: "page", fitz.LINK_NAMED: "page"}.get(l["kind"], "other")
                # get_links gives the rectangle as displayed already (insert_link takes it unrotated)
                out.append({"id": l.get("xref", 0), "rect": list(l["from"]), "kind": kind,
                            "uri": l.get("uri", ""), "page": l.get("page", -1) if kind == "page" else -1})
            return out

    def add_link(self, index, rect, uri=None, target_page=None):
        with self.lock:
            page = self.doc[int(index)]
            r = fitz.Rect(rect)
            if r.width < 3 or r.height < 3:
                raise RuntimeError("Trascina un riquadro sopra il testo da collegare.")
            # (PyMuPDF writes a link where it is seen only through this matrix, on a page both turned and cut)
            d = {"from": (r * ~PG.ctm(page) * page.transformation_matrix).normalize()}
            if uri:
                uri = uri.strip()
                if "@" in uri and not re.match(r"^[a-z]+:", uri, re.I):
                    uri = "mailto:" + uri
                elif not re.match(r"^[a-z][a-z0-9+.-]*:", uri, re.I):
                    uri = "https://" + uri
                d.update(kind=fitz.LINK_URI, uri=uri)
            elif target_page is not None:
                tp = int(target_page)
                if not (0 <= tp < len(self.doc)):
                    raise RuntimeError("Questa pagina non esiste.")
                # its top as it is seen, also when it is turned
                d.update(kind=fitz.LINK_GOTO, page=tp, to=fitz.Point(0, 0) * ~PG.ctm(self.doc[tp]) * self.doc[tp].transformation_matrix)
            else:
                raise RuntimeError("Indica un indirizzo web o una pagina.")
            self._checkpoint()
            page.insert_link(d)
            PG.again(page)             # the page keeps its list of links until reloaded
            self._touch(int(index))
            return {**self.info(), "links": self.links(index)}

    def delete_link(self, index, xref):
        with self.lock:
            page = self.doc[int(index)]
            link = next((l for l in page.get_links() if l.get("xref") == int(xref)), None)
            if not link:
                raise RuntimeError("Collegamento non trovato.")
            self._checkpoint()
            page.delete_link(link)
            PG.again(page)
            self._touch(int(index))
            return {**self.info(), "links": self.links(index)}

    # ================================================================== properties
    def _lang(self):
        try:
            v = self.doc.xref_get_key(self.doc.pdf_catalog(), "Lang")
            return v[1].strip("()") if v[0] == "string" else ""
        except Exception:
            return ""

    def properties(self):
        with self.lock:
            m = self.doc.metadata or {}
            cat = self.doc.pdf_catalog()
            tagged = self.doc.xref_get_key(cat, "StructTreeRoot")[0] != "null"
            nsig = sum(1 for p in self.doc for w in (p.widgets(types=[fitz.PDF_WIDGET_TYPE_SIGNATURE]) or [])
                       if getattr(w, "is_signed", False))

            def date(s):
                mt = re.match(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:\d{2})?(?:(Z)|([+-]\d{2})'?(\d{2})?)?", s or "")
                if not mt:
                    return ""
                y, mo, d, h, mi, z, zh, zm = mt.groups()
                if h and (z or zh):                     # the time there is here, not in Greenwich
                    try:
                        ahead = datetime.timedelta(hours=int(zh or 0), minutes=int(f"{(zh or '+')[0]}{zm or 0}"))
                        there = datetime.datetime(int(y), int(mo), int(d), int(h), int(mi or 0), tzinfo=datetime.timezone(ahead))
                        return there.astimezone().strftime("%d/%m/%Y %H:%M")
                    except (ValueError, OSError, OverflowError):
                        pass
                return f"{d or '01'}/{mo or '01'}/{y}" + (f" {h}:{mi or '00'}" if h else "")
            size = os.path.getsize(self.path) if self.path and os.path.exists(self.path) else None
            return {"title": m.get("title", ""), "author": m.get("author", ""), "subject": m.get("subject", ""),
                    "keywords": m.get("keywords", ""), "creator": m.get("creator", ""), "producer": m.get("producer", ""),
                    "created": date(m.get("creationDate")), "modified": date(m.get("modDate")),
                    "format": m.get("format", ""), "lang": self._lang(), "pages": len(self.doc),
                    "encrypted": bool(getattr(self, "_password", None)) or bool(self.doc.is_encrypted),
                    "forms": sum(1 for p in self.doc for _ in (p.widgets() or [])), "signatures": nsig,
                    "tagged": tagged, "bookmarks": len(self.doc.get_toc()), "size": size,
                    "pageSize": self._paper_name(self.doc[0].rect)}

    @staticmethod
    def _paper_name(r):
        w, h = sorted((r.width, r.height))
        for name, (a, b) in SIZES.items():
            if abs(w - a) < 3 and abs(h - b) < 3:
                return f"{name} {'orizzontale' if r.width > r.height else 'verticale'}"
        return f"{r.width / MM:.0f} × {r.height / MM:.0f} mm"

    def set_properties(self, props):
        with self.lock:
            self._checkpoint()
            m = {k: v for k, v in (self.doc.metadata or {}).items()
                 if k in ("title", "author", "subject", "keywords", "creator", "producer", "creationDate", "modDate", "trapped")}
            for k in ("title", "author", "subject", "keywords"):
                if k in props:
                    m[k] = str(props[k] or "").strip()
            m["modDate"] = _pdf_date(datetime.datetime.now(datetime.timezone.utc))
            self.doc.set_metadata(m)
            if "lang" in props:
                lang = str(props["lang"] or "").strip()
                self.doc.xref_set_key(self.doc.pdf_catalog(), "Lang", fitz.get_pdf_str(lang) if lang else "null")
            self._touch()
            return {**self.info(), "properties": self.properties()}

    # ================================================================== security, colour
    def save_unlocked(self, path):
        """A copy without the password and without the limits on printing and copying."""
        with self.lock:
            data = self.doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE)
            copy = fitz.open(stream=data, filetype="pdf")
            copy.save(path, garbage=gc(copy), deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
            return {"path": path}

    def to_grayscale(self):
        """Every colour turned to shades of gray (text, drawings and pictures): for printing
        in black and white."""
        with self.lock:
            self._checkpoint()
            self.doc.recolor(1)
            self._gray_fields()
            self._touch(*range(len(self.doc)))
            return self.info()

    def _gray_fields(self):
        """The colours of the fields of a form, that recolor() leaves as they are."""
        doc, done = self.doc, set()
        gray = lambda t: f"{sum(float(v) * k for v, k in zip(t, (0.3, 0.59, 0.11))):.3f}".rstrip("0").rstrip(".") if len(t) == 3 \
            else f"{max(1 - sum(float(v) * k for v, k in zip(t, (0.3, 0.59, 0.11, 1))), 0):.3f}".rstrip("0").rstrip(".")         # noqa: E731
        number = r"[-+]?(?:\d+\.?\d*|\.\d+)"
        colour = re.compile(rf"(?<![\w.])((?:{number}\s+){{3}})(rg|RG)\b|(?<![\w.])((?:{number}\s+){{4}})(k|K)\b")

        def turned(text):
            return colour.sub(lambda m: gray((m[1] or m[3]).split()) + (" g" if (m[2] or m[4]) in ("rg", "k") else " G"), text)
        for page in doc:
            for w in page.widgets() or []:
                kind, da = doc.xref_get_key(w.xref, "DA")
                if kind == "string" and turned(da) != da:
                    doc.xref_set_key(w.xref, "DA", fitz.get_pdf_str(turned(da)))
                for k in ("MK/BG", "MK/BC"):
                    kind, val = doc.xref_get_key(w.xref, k)
                    if kind == "array" and len(val.strip("[] ").split()) in (3, 4):
                        doc.xref_set_key(w.xref, k, f"[{gray(val.strip('[] ').split())}]")
                for x in (x for state in ("N", "D", "R") for x in _refs(doc, w.xref, "AP/" + state)):
                    if x not in done and doc.xref_is_stream(x):
                        done.add(x)
                        said = doc.xref_stream(x).decode("latin-1")
                        # (not what is written between brackets)
                        parts = re.split(r"(\((?:[^()\\]|\\.)*\))", said, flags=re.S)
                        new = "".join(p if k % 2 else turned(p) for k, p in enumerate(parts))
                        if new != said:
                            doc.update_stream(x, new.encode("latin-1"))

    # ================================================================== check and PDF/A
    def _missing_fonts(self, doc=None):
        doc = doc or self.doc
        miss = {}
        for i, page in enumerate(doc):
            for f in page.get_fonts():
                if f[1] == "n/a" and f[2] != "Type3":
                    miss.setdefault(F.clean_name(f[3]) or f[4], []).append(i)
        for name in self._bare_fonts(doc).values():
            miss.setdefault(F.clean_name(name), [])
        return miss

    @staticmethod
    def _bare_fonts(doc):
        """{xref: name} of the fonts not in the file that comments and fields are written with
        (get_fonts() only tells those of the page itself)."""
        out, seen = {}, set()

        def look(x, key=""):
            """The fonts in the resources of an object, and in those of the drawings it uses."""
            for f in _refs(doc, x, key + "Resources/Font"):
                sub = doc.xref_get_key(f, "Subtype")[1]
                if sub not in ("/Type1", "/TrueType", "/MMType1") or f in out:
                    continue
                d = doc.xref_get_key(f, "FontDescriptor")
                d = int(d[1].split()[0]) if d[0] == "xref" else 0
                if not d or not any(doc.xref_get_key(d, k)[0] == "xref" for k in ("FontFile", "FontFile2", "FontFile3")):
                    out[f] = doc.xref_get_key(f, "BaseFont")[1].lstrip("/")
            for f in _refs(doc, x, key + "Resources/XObject"):
                if f not in seen:
                    seen.add(f)
                    look(f)
        for page in doc:
            for x, t, *_ in page.annot_xrefs():
                for state in ("N", "D", "R"):
                    for a in _refs(doc, x, "AP/" + state):
                        if a not in seen:
                            seen.add(a)
                            look(a)
        return out

    def _embed_standard_fonts(self, doc):
        """The fonts every reader has (Helvetica, Times, Courier and the ones with their same
        widths) put in the file for the pages too, without touching what is written with them:
        it stays under or over what it was, in the same order. The others are left to
        _embed_missing_fonts. Returns the pages changed."""
        fonts, done = {}, {}
        for page in doc:
            for x, ext, kind, name, *_ in page.get_fonts(full=True):
                if x and ext == "n/a" and kind in ("Type1", "TrueType", "MMType1"):
                    fonts.setdefault(x, (name, []))[1].append(page.number)
        for x, (name, pages) in fonts.items():
            if not STANDARD.match(re.sub(r"[\s,_-]|#20", "", F.clean_name(name)).lower()):
                continue
            font = fitz.Font(_builtin(name))
            widths = _advances(doc, x)
            first, listed = doc.xref_get_key(x, "FirstChar"), doc.xref_get_key(x, "Widths")
            if listed[0] == "xref":
                listed = ("array", doc.xref_object(int(listed[1].split()[0]), compressed=True))
            if listed[0] == "array":
                theirs = [float(v) for v in re.findall(r"-?[\d.]+", listed[1])]
                start = int(first[1]) if first[0] == "int" else 0
                if any(v and widths.get(start + k) and abs(v - widths[start + k]) > 3 for k, v in enumerate(theirs)):
                    continue                          # another font with the same name
            base = re.sub(r"[^A-Za-z0-9+-]", "", font.name) or "Carattere"
            f, d = doc.get_new_xref(), doc.get_new_xref()
            doc.update_object(f, "<</Subtype/Type1C>>")
            doc.update_stream(f, font.buffer)
            b = [round(v * 1000) for v in fitz.Rect(font.bbox)]
            doc.update_object(d, f"<</Type/FontDescriptor/FontName/{base}/Flags {4 if _builtin(name) in ('zadb', 'symb') else 32}/FontBBox[{b[0]} {b[1]} {b[2]} {b[3]}]/ItalicAngle "
                                 f"{-12 if font.is_italic else 0}/Ascent {round(font.ascender * 1000)}/Descent {round(font.descender * 1000)}"
                                 f"/CapHeight 700/StemV 80/FontFile3 {f} 0 R>>")
            for k, v in (("Subtype", "/Type1"), ("BaseFont", "/" + base), ("FirstChar", "32"), ("LastChar", "255"),
                         ("FontDescriptor", f"{d} 0 R"),
                         ("Widths", "[%s]" % " ".join(str(widths.get(c, 0)) for c in range(32, 256)))):
                doc.xref_set_key(x, k, v)
            done.update(dict.fromkeys(pages))
        return sorted(done)

    def _embed_bare_fonts(self, doc):
        """Put in the file the fonts of comments and fields, which stay as they are (their text
        can still be edited). Returns how many."""
        bare = self._bare_fonts(doc)
        for x, name in bare.items():
            symbol = _builtin(name)
            font = fitz.Font(symbol)
            if symbol in ("zadb", "symb"):
                doc.xref_set_key(x, "Encoding", "null")        # its own signs, not letters
                flags = 4
            else:
                flags = 32
                if doc.xref_get_key(x, "Encoding")[0] == "null":
                    doc.xref_set_key(x, "Encoding", "/WinAnsiEncoding")
            for k in ("FirstChar", "LastChar", "Widths", "FontDescriptor"):
                doc.xref_set_key(x, k, "null")
            doc.xref_set_key(x, "Subtype", "/Type1")
            if symbol in ("zadb", "symb"):
                widths = [w for _, w in doc.get_char_widths(x)[32:256]]
            else:
                widths = [font.glyph_advance(ord(bytes([c]).decode("cp1252", "replace"))) for c in range(32, 256)]
            f, d = doc.get_new_xref(), doc.get_new_xref()
            doc.update_object(f, "<</Subtype/Type1C>>")
            doc.update_stream(f, font.buffer)
            b = [round(v * 1000) for v in fitz.Rect(font.bbox)]
            up = round(font.ascender * 1000)
            base = re.sub(r"[^A-Za-z0-9+-]", "", font.name) or "Carattere"
            doc.update_object(d, f"<</Type/FontDescriptor/FontName/{base}/Flags {flags}/FontBBox[{b[0]} {b[1]} {b[2]} {b[3]}]/ItalicAngle "
                                 f"{-12 if symbol[-2:] in ('it', 'bi') else 0}/Ascent {up}/Descent {round(font.descender * 1000)}/CapHeight 700/StemV 80/FontFile3 {f} 0 R>>")
            for k, v in (("BaseFont", "/" + base), ("FirstChar", "32"), ("LastChar", "255"), ("FontDescriptor", f"{d} 0 R"),
                         ("Widths", "[%s]" % " ".join(str(round(w * 1000)) for w in widths))):
                doc.xref_set_key(x, k, v)
        return len(bare)

    def _has_js(self, doc):
        try:
            for x in range(1, min(doc.xref_length(), 30000)):
                try:
                    obj = doc.xref_object(x, compressed=True)
                except Exception:
                    continue
                if "/JS" in obj or "/JavaScript" in obj:
                    return True
        except Exception:
            pass
        return False

    @staticmethod
    def _not_seen_or_printed(page):
        """[(xref, flags)] of the comments, fields and links that are hidden, or that the file does
        not say are to be printed: a PDF/A has none."""
        out = []
        for x, kind, *_ in page.annot_xrefs():
            flags = page.parent.xref_get_key(x, "F")
            flags = int(flags[1]) if flags[0] == "int" else 0
            if kind != fitz.PDF_ANNOT_POPUP and (not flags & fitz.PDF_ANNOT_IS_PRINT or flags & (HIDDEN | 1 | 256)):
                out.append((x, flags))
        return out

    def preflight(self, doc=None):
        """What keeps the document from being a PDF/A for archiving, and from being
        accessible to people who use a screen reader."""
        with self.lock:
            doc = doc or self.doc
            cat = doc.pdf_catalog()
            items = []

            def add(group, ok, label, detail="", fix=""):
                items.append({"group": group, "ok": bool(ok), "label": label, "detail": detail, "fix": fix})
            miss = self._missing_fonts(doc)
            add("pdfa", not miss, "Caratteri incorporati",
                "" if not miss else "Non incorporati: " + ", ".join(sorted(miss)[:6]), "pdfa")
            enc = doc.is_encrypted or (doc is self.doc and bool(getattr(self, "_password", None)))
            add("pdfa", not enc, "Senza password né cifratura", "" if not enc else "Il documento è protetto.", "pdfa")
            js = self._has_js(doc)
            add("pdfa", not js, "Senza JavaScript", "" if not js else "Contiene codice JavaScript.", "pdfa")
            emb = doc.embfile_count()
            add("pdfa", not emb, "Senza file allegati", "" if not emb else f"{emb} file allegati.", "pdfa")
            oi = doc.xref_get_key(cat, "OutputIntents")[0] != "null"
            add("pdfa", oi, "Profilo colore (Output Intent)", "" if oi else "Manca il profilo colore sRGB.", "pdfa")
            xmp = doc.get_xml_metadata() or ""
            ida = "pdfaid:part" in xmp
            add("pdfa", ida, "Dichiarazione PDF/A nei metadati", "" if ida else "Il file non si dichiara PDF/A.", "pdfa")
            hidden = sum(len(self._not_seen_or_printed(p)) for p in doc)
            add("pdfa", not hidden, "Commenti, campi e collegamenti stampabili",
                "" if not hidden else f"{hidden} non {'stampabile o nascosto' if hidden == 1 else 'stampabili o nascosti'}.", "pdfa")

            m = doc.metadata or {}
            add("access", bool((m.get("title") or "").strip()), "Titolo del documento",
                "" if m.get("title") else "Il titolo viene mostrato al posto del nome del file.", "props")
            lang = doc.xref_get_key(cat, "Lang")[0] == "string"
            add("access", lang, "Lingua del documento", "" if lang else "Serve ai lettori di schermo per pronunciare il testo.", "props")
            scans = [i + 1 for i, p in enumerate(doc) if not p.get_text("text").strip() and p.get_images()]
            add("access", not scans, "Testo leggibile (non solo immagini)",
                "" if not scans else "Pagine scansionate senza testo: " + ", ".join(map(str, scans[:12])) + ("…" if len(scans) > 12 else ""), "ocr")
            toc = doc.get_toc()
            add("access", bool(toc) or len(doc) < 6, "Segnalibri per navigare",
                "" if toc or len(doc) < 6 else "Un documento lungo è più facile da usare con i segnalibri.", "bookmarks")
            tagged = doc.xref_get_key(cat, "StructTreeRoot")[0] != "null"
            add("access", tagged, "Struttura (tag) per i lettori di schermo",
                "" if tagged else "Il PDF non ha la struttura dei contenuti: va creata nel programma d'origine (Word, ecc.) salvando come PDF accessibile.", "")
            pdfa = all(it["ok"] for it in items if it["group"] == "pdfa")
            return {"items": items, "pdfa": pdfa, "access": all(it["ok"] for it in items if it["group"] == "access")}

    def _embed_missing_fonts(self, doc, progress=None):
        """Rewrite the text set in fonts that are not in the file with installed fonts that
        get embedded, at the same place, size and width. Returns the pages changed."""
        from .document import REDACT_KW, _redact, fonts_of, plain_marks
        changed = []
        resolver = F.FontResolver(doc)
        from .document import text_width as length

        def append(tw, x, y, text, font, size):
            # like _append_words (no space glyphs), with the widths remembered
            for part in re.split(r"( +)", text):
                if part and not part.startswith(" "):
                    tw.append((x, y), part, font=font, fontsize=size)
                x += length(font, part, size)
        for i in range(len(doc)):
            page = doc[i]
            if progress:
                progress(i, len(doc))
            bad = {F.clean_name(f[3]) for f in page.get_fonts() if f[1] == "n/a" and f[2] != "Type3"}
            if not bad:
                continue
            rot = page.rotation
            if rot:
                page.set_rotation(0)
            cut = _shown_box(page)                 # the text beyond the edges cut away needs its fonts too
            if tuple(cut) != tuple(page.mediabox):
                page = _set_box(page, "CropBox", page.mediabox)
            else:
                cut = None
            # what is written in comments and fields is not in the page: rewritten there, it
            # would be twice (see _embed_bare_fonts)
            aside = doc.xref_get_key(page.xref, "Annots")
            if aside[0] in ("xref", "array"):
                doc.xref_set_key(page.xref, "Annots", "null")
                page = PG.again(page)
            d = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP)
            todo = []
            for b in d["blocks"]:
                if b.get("type") != 0:
                    continue
                for l in b["lines"]:
                    if any(F.clean_name(s["font"]) in bad for s in l["spans"]):
                        todo.append(l)
            if not todo:
                self._page_back(page, aside, cut, rot)
                continue
            resolver.note(page)
            for l in todo:
                r = fitz.Rect(l["bbox"])
                # narrowed across the text, so the lines next to it are not touched
                if abs(l["dir"][0]) >= abs(l["dir"][1]):
                    r = fitz.Rect(r.x0, r.y0 + r.height * 0.18, r.x1, r.y1 - r.height * 0.18)
                else:
                    r = fitz.Rect(r.x0 + r.width * 0.18, r.y0, r.x1 - r.width * 0.18, r.y1)
                page.add_redact_annot(r)
            _redact(page, **REDACT_KW)
            before = fonts_of(page)
            for l in todo:
                dx, dy = l["dir"]
                angle = -math.degrees(math.atan2(dy, dx))
                for s in l["spans"]:
                    text = s["text"]
                    if not text.strip():
                        continue
                    name = F.clean_name(s["font"])
                    b_, it_, serif, mono = F.style_from(name, s["flags"])
                    font = None
                    if name not in bad:
                        font = resolver.embedded(page, s["font"], s["flags"], text)
                        if font is not None and not all(font.has_glyph(ord(c)) for c in text if not c.isspace()):
                            font = None
                    if font is None:
                        font = F.system_font(name, b_, it_, serif, mono)[0]
                    size = s["size"]
                    color = tuple(((s["color"] >> k) & 255) / 255 for k in (16, 8, 0))
                    o = fitz.Point(s["origin"])
                    tw = fitz.TextWriter(page.rect, color=color)
                    append(tw, o.x, o.y, text, font, size)
                    want = math.hypot(s["bbox"][2] - s["bbox"][0], s["bbox"][3] - s["bbox"][1]) if angle else s["bbox"][2] - s["bbox"][0]
                    got = sum(length(font, p_, size) for p_ in re.split(r"( +)", text.rstrip()) if p_)
                    sx = max(0.75, min(1.3, want / got)) if got > 0 and want > 0 and not angle else 1.0
                    m = fitz.Matrix(sx, 0, 0, 1, 0, 0)
                    if angle:
                        m = m * fitz.Matrix(angle)
                    if abs(sx - 1) < 0.01 and not angle:
                        PG.write_text(tw, page)
                    else:
                        PG.write_text(tw, page, morph=(o, m))
            plain_marks(page, before)
            page.clean_contents()                  # the fonts no longer used leave the resources
            self._page_back(page, aside, cut, rot)
            changed.append(i)
        return changed

    @staticmethod
    def _page_back(page, annots, cut, rot):
        doc = page.parent
        if annots[0] in ("xref", "array"):
            doc.xref_set_key(page.xref, "Annots", annots[1])
            page = PG.again(page)
        if cut:
            page = _set_box(page, "CropBox", cut)
        if rot:
            page.set_rotation(rot)

    def save_pdfa(self, path, progress=None):
        """A PDF/A-2b copy for long-term archiving (e.g. for public offices): fonts
        embedded, sRGB colour profile, metadata declared, no password, JavaScript or
        attachments. The open document is not changed."""
        with self.lock:
            done = []
            d = fitz.open(stream=self.doc.tobytes(encryption=fitz.PDF_ENCRYPT_NONE), filetype="pdf")
            if self._has_js(d) or d.embfile_count():
                done.append("Tolti JavaScript e allegati")
            d.scrub(attached_files=True, clean_pages=False, embedded_files=True, hidden_text=False, javascript=True,
                    metadata=False, redactions=False, remove_links=False, reset_fields=False, reset_responses=False,
                    thumbnails=False, xml_metadata=True)
            fixed = sorted({*self._embed_standard_fonts(d), *self._embed_missing_fonts(d, progress)})
            if fixed:
                done.append(f"Caratteri incorporati in {len(fixed)} pagin{'a' if len(fixed) == 1 else 'e'}")
            for p in d:
                # an archive has nothing hidden: what is not seen goes, all the rest is printed too
                PG.drop(p, [x for x, flags in self._not_seen_or_printed(p) if flags & HIDDEN])
                p = PG.again(p)
                for x, flags in self._not_seen_or_printed(p):
                    d.xref_set_key(x, "F", str(flags & ~(HIDDEN | 1 | 256) | fitz.PDF_ANNOT_IS_PRINT))
                for a in p.annots() or []:
                    if d.xref_get_key(a.xref, "AP")[0] == "null":
                        try:
                            a.update()
                        except Exception:
                            pass
            if self._embed_bare_fonts(d) and not fixed:
                done.append("Caratteri incorporati nei commenti e nei campi")
            cat = d.pdf_catalog()
            af = d.xref_get_key(cat, "AcroForm")
            if af[0] == "xref":
                d.xref_set_key(int(af[1].split()[0]), "NeedAppearances", "null")
            elif af[0] == "dict":
                d.xref_set_key(cat, "AcroForm/NeedAppearances", "null")
            # sRGB output intent
            from PIL import ImageCms
            icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            ix = d.get_new_xref()
            d.update_object(ix, "<< /N 3 >>")
            d.update_stream(ix, icc)
            d.xref_set_key(cat, "OutputIntents", "[<< /Type /OutputIntent /S /GTS_PDFA1 /OutputConditionIdentifier "
                           f"({PDFA_RGB}) /Info ({PDFA_RGB}) /RegistryName (http://www.color.org) /DestOutputProfile {ix} 0 R >>]")
            # metadata, the same in the info dictionary and in XMP
            now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
            m = d.metadata or {}
            title = (m.get("title") or "").strip() or os.path.splitext(os.path.basename(path))[0]
            info = {"title": title, "author": m.get("author") or "", "subject": m.get("subject") or "",
                    "keywords": m.get("keywords") or "", "creator": m.get("creator") or "Calamo PDF Studio",
                    "producer": "Calamo PDF Studio", "creationDate": _pdf_date(now), "modDate": _pdf_date(now)}
            d.set_metadata(info)
            iso = now.strftime("%Y-%m-%dT%H:%M:%S+00:00")
            e = _xmp_escape
            xmp = f"""<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:pdf="http://ns.adobe.com/pdf/1.3/" xmlns:pdfaid="http://www.aiim.org/pdfa/ns/id/">
   <dc:format>application/pdf</dc:format>
   <dc:title><rdf:Alt><rdf:li xml:lang="x-default">{e(title)}</rdf:li></rdf:Alt></dc:title>
   {f'<dc:creator><rdf:Seq><rdf:li>{e(info["author"])}</rdf:li></rdf:Seq></dc:creator>' if info["author"] else ''}
   {f'<dc:description><rdf:Alt><rdf:li xml:lang="x-default">{e(info["subject"])}</rdf:li></rdf:Alt></dc:description>' if info["subject"] else ''}
   {f'<pdf:Keywords>{e(info["keywords"])}</pdf:Keywords>' if info["keywords"] else ''}
   <pdf:Producer>{e(info["producer"])}</pdf:Producer>
   <xmp:CreatorTool>{e(info["creator"])}</xmp:CreatorTool>
   <xmp:CreateDate>{iso}</xmp:CreateDate>
   <xmp:ModifyDate>{iso}</xmp:ModifyDate>
   <xmp:MetadataDate>{iso}</xmp:MetadataDate>
   <pdfaid:part>2</pdfaid:part>
   <pdfaid:conformance>B</pdfaid:conformance>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""
            d.set_xml_metadata(xmp)
            done.append("Profilo colore sRGB e metadati PDF/A-2b")
            d.save(path, garbage=gc(d, 3), deflate=True, encryption=fitz.PDF_ENCRYPT_NONE)
            check = self.preflight(fitz.open(path))
            left = [it for it in check["items"] if it["group"] == "pdfa" and not it["ok"]]
            return {"path": path, "done": done, "left": left, "ok": not left}

    # ================================================================== export
    def _ink_text(self, i):
        return "\n".join(l["text"] for l in self.ink.get(i, []) if l.get("text") and l.get("source") != "unread")

    def export_text(self, path):
        with self.lock:
            parts, seen = [], LK.as_read(self)
            for i, page in enumerate(seen.doc):
                if self.ink.get(i):
                    # a read scan: its tables as rows (cells separated by tabs), the rest in order
                    from .layout import page_items
                    items, _ = page_items(self, i)
                    out, last, row = [], None, None
                    for it in items:
                        q, beside = it["bbox"], last
                        last = q if it["kind"] == "ink" else None
                        if last and beside and q[0] >= beside[2] - 2 and min(q[3], beside[3]) - max(q[1], beside[1]) > 0.5 * min(q[3] - q[1], beside[3] - beside[1]):
                            out[-1] += (" " if it["row"] == row else "\t") + it["line"]["text"].strip()        # side by side on one row (the number and its item)
                        elif it["kind"] == "table":
                            out += ["\t".join(c.replace("\n", " ") for c in row) for row in it["rows"]]
                        elif it["kind"] == "ink":
                            out.append(it["line"]["text"].strip())
                            row = it["row"]
                        elif it["kind"] == "text":
                            out.append(" ".join("".join(sp["text"] for sp in l["spans"]).strip() for l in it["block"]["lines"]))
                    t = "\n".join(x for x in out if x.strip())
                else:
                    t = LK.page_text(page)
                parts.append(f"— Pagina {i + 1} —\n{t}")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n\n".join(parts) + "\n")
            return {"path": path, "name": os.path.basename(path)}

    def _scan_page_html(self, i):
        """A scanned page Calamo has read: the page without its letters as background, and
        every line read as real text where it is (selectable, searchable, translatable)."""
        import base64
        from .layout import page_items
        items, info = page_items(self, i, with_background=True)
        W, H = info["size"]
        bg = base64.b64encode(info["background"]).decode() if info["background"] else ""
        from .layout import text_size
        spans = []
        read = [l for l in self.ink.get(i, []) if (l.get("text") or "").strip() and l.get("source") != "unread"]
        for l in read:
            t = l["text"].strip()
            x0, y0, x1, y1 = l["bbox"]
            size = text_size(l, read)
            spans.append(f'<span style="left:{x0:.1f}pt;top:{y0:.1f}pt;width:{x1 - x0:.1f}pt;height:{y1 - y0:.1f}pt;'
                         f'font-size:{size:.1f}pt;line-height:{y1 - y0:.1f}pt">{_xmp_escape(t)}</span>')
        return (f'<div class="scan" style="width:{W:.1f}pt;height:{H:.1f}pt;background-image:url(data:image/png;base64,{bg})">'
                + "".join(spans) + "</div>")

    def _text_apart(self, i):
        """A page as a picture without its text, and its lines of text where they are:
        (png or None, [{x, y, w, h, angle, runs}]) in points of the displayed page. The box
        is the line's as if written straight: with an angle it turns around its centre."""
        from .document import REDACT_KW, _redact
        page = self.doc[i]
        one = fitz.open()
        insert(one, self.doc, from_page=i, to_page=i, annots=True)
        one.bake()                                 # what is written in the fields is text like the rest
        p1 = one[0]
        written = LK.page_lines(p1)
        looks = {tuple(round(v, 1) for v in l["bbox"]): l["chars"] for l in written}
        lines = [l for b in PG.close_cells(p1, PG.as_seen(PG.together(p1.get_text("dict", flags=LK.FLAGS), p1, LK.FLAGS), p1)["blocks"], LK.FLAGS) if b.get("type") == 0 for l in b["lines"]
                 if "".join(s["text"] for s in l["spans"]).strip()]
        for l in lines:
            l["hidden"] = all(s.get("alpha", 255) == 0 for s in l["spans"] if s["text"].strip())
            q = self._shown(p1, l["bbox"])
            chars = looks.get(tuple(round(v, 1) for v in q)) or next((          # (one cell of a row that is a line)
                [c for c in w["chars"] if q.x0 - 0.5 < (c[1].x0 + c[1].x1) / 2 < q.x1 + 0.5] for w in written if (w["bbox"] + (-1, -1, 1, 1)).contains(q)), None)
            l["runs"] = LK.runs(chars) if chars and not l["hidden"] else [(LK.plain(s["text"]), s, (False, False, None)) for s in l["spans"]]
            l["runs"] = [(LK.shown(t), *more) for t, *more in l["runs"]]
            while chars and chars[-1][0].isspace():     # (a web page may end its words with some spaces)
                chars = chars[:-1]
            # where each run begins and ends along the line
            l["ends"], k = [], 0
            if chars and l["dir"][0] > 0.99 and not p1.rotation and not l["hidden"] and 0 <= len(chars) - sum(len(t) for t, _, _ in l["runs"]) < 4:
                for t, _, _ in l["runs"]:
                    l["ends"].append((chars[k][1].x0, chars[k + len(t) - 1][1].x1) if t else None)
                    k += len(t)
        # the lines under and through the words are written with them
        upright = self._line_list({"bbox": p1.rect, "lines": [l for l in lines if l["dir"][0] > 0.99 and not l["hidden"]]}, p1) if not p1.rotation else []
        marks = [m for m in MK.find(p1, [l for l in upright if len(l["parts"]) == 1], LK.FLAGS) if m["kind"] == "rule"]
        MK.place(p1, marks, lambda m: [])
        strips = LK.highlights(p1, written) if not p1.rotation else []
        for r in strips:
            p1.add_redact_annot(r + (-0.4, -0.4, 0.4, 0.4), fill=False)
        if strips:
            _redact(p1, **MK.NO_TEXT)
        for l in lines:
            if not l["hidden"]:                    # (the invisible text of a scan: nothing to take away)
                p1.add_redact_annot(fitz.Rect(l["bbox"]))
        if lines:
            _redact(p1, **REDACT_KW)
        pix = p1.get_pixmap(dpi=150, alpha=False, annots=True)
        arr = np.frombuffer(pix.samples, dtype=np.uint8)
        out = []
        for l in lines:
            bb = self._shown(page, fitz.Rect(l["bbox"]))
            if l["ends"] and l["ends"][-1] and bb.x0 < l["ends"][-1][1] < bb.x1:
                bb.x1 = l["ends"][-1][1]
            angle = round(math.degrees(math.atan2(l["dir"][1], l["dir"][0])) + page.rotation) % 360
            w, h = bb.width, bb.height
            if angle % 180 == 90:
                w, h = h, w
            elif angle % 180:                      # on a slant: its size is that of its letters
                h = max(s["size"] for s in l["spans"]) * 1.2
                a = math.radians(angle)
                w = (bb.width - h * abs(math.sin(a))) / abs(math.cos(a)) if abs(math.cos(a)) > 0.7 \
                    else (bb.height - h * abs(math.cos(a))) / abs(math.sin(a))
            cx, cy = (bb.x0 + bb.x1) / 2, (bb.y0 + bb.y1) / 2
            for k, (t, sp, look) in enumerate(l["runs"]):       # the other colours stay in the picture
                if look[2] is not None and not any(r.contains(fitz.Point(sp["origin"]) * p1.rotation_matrix + (1, -2)) or
                                                   r.intersects(self._shown(p1, sp["bbox"])) for r in strips):
                    l["runs"][k] = (t, sp, (look[0], look[1], None))
            out.append({"x": cx - w / 2, "y": cy - h / 2, "w": w, "h": h, "angle": angle, "runs": l["runs"], "ends": l["ends"],
                        "hidden": l["hidden"]})
        # what lets the rest through ("COPIA" across the page) goes under it: here its colour is a solid one
        out.sort(key=lambda o: not all(0 < s.get("alpha", 255) < 255 for t, s, _ in o["runs"] if t.strip()))
        return pix.tobytes("png") if arr.size and arr.min() < 245 else None, out

    def _page_html(self, i):
        """A page as it is: its drawings and pictures behind, every line as real text in its place."""
        import base64
        page = self.doc[i]
        bg, lines = self._text_apart(i)
        R = page.rect
        body = []
        for l in lines:
            spans = []
            gaps, wide = sum(t.count(" ") for t, _, _ in l["runs"]), 0.0
            fonts = [F.system_font(s["font"], *F.style_from(F.clean_name(s["font"]), s["flags"]))[0] for _, s, _ in l["runs"]]
            length = lambda t, s, font: font.text_length(t, fontsize=s["size"]) + len(t) * s.get("spread", 0) if all(font.has_glyph(ord(c)) for c in t) else None       # noqa: E731
            natural = [length(t, s, font) for (t, s, _), font in zip(l["runs"], fonts)]
            if gaps and not l["hidden"] and None not in natural:            # a justified line: its spaces are wider
                wide = (l["w"] - sum(natural)) / gaps
                wide = wide if 0.3 < wide < l["h"] * 2 else 0.0
            at = l["x"]
            for k, ((text, s, look), (script, _)) in enumerate(zip(l["runs"], LK.script(l["runs"]))):
                bold, italic, serif, mono = F.style_from(F.clean_name(s["font"]), s["flags"])
                css = f"font-family:'{F.css_family(s['font'], s['flags'])}',{'monospace' if mono else 'serif' if serif else 'sans-serif'};" \
                      f"font-size:{s['size']:.1f}pt;color:" + ("transparent" if l["hidden"] else f"#{s['color'] & 0xffffff:06x}")
                css += f";letter-spacing:{s['spread']:.2f}pt" if s.get("spread") else ""
                css += (";font-weight:bold" if bold else "") + (";font-style:italic" if italic else "")
                css += ";text-decoration:" + " ".join(["underline"] * look[0] + ["line-through"] * look[1]) if look[0] or look[1] else ""
                css += f";background:#{''.join(f'{round(v * 255):02x}' for v in look[2])}" if look[2] else ""
                end = l["ends"][k] if l["ends"] and len(l["runs"]) > 1 and None not in natural else None
                if end:                             # every run where it is, also after a word in a little frame
                    own = (end[1] - end[0] - natural[k]) / text.count(" ") if text.count(" ") else 0.0
                    own = own if 0.05 < abs(own) < l["h"] * 2 else 0.0
                    if text.strip() and own < -0.1 * s["size"]:         # (another font, a wider one: every letter nearer)
                        closer = max((end[1] - end[0] - natural[k]) / len(text), -0.07 * s["size"])
                        css += f";margin-left:{end[0] - at:.2f}pt;letter-spacing:{s.get('spread', 0) + closer:.2f}pt"
                        at = end[0] + natural[k] + closer * len(text)
                    elif text.strip():
                        css += f";margin-left:{end[0] - at:.2f}pt;word-spacing:{own:.2f}pt"
                        at = end[0] + natural[k] + own * text.count(" ")
                    else:
                        css += ";word-spacing:0"
                    if text.strip() and not look[2]:            # (as wide as on the page also in a font this computer does not have)
                        css += f";display:inline-block;width:{max(end[1] - end[0], 0):.2f}pt"
                        at = end[1]
                    elif not text.strip():
                        at += natural[k]
                css += ";position:relative;top:-0.45em" if script == "super" else ";position:relative;top:0.2em" if script == "sub" else ""
                spans.append(f'<span style="{css}">{_xmp_escape(text)}</span>')
            turn = f";transform:rotate({l['angle']}deg)" if l["angle"] else ""
            body.append(f'<p style="left:{l["x"]:.1f}pt;top:{l["y"]:.1f}pt;width:{l["w"]:.1f}pt;height:{l["h"]:.1f}pt;'
                        f'line-height:{l["h"]:.1f}pt{f";word-spacing:{wide:.2f}pt" if wide else ""}{turn}">{"".join(spans)}</p>')
        for k in page.get_links():
            if k["kind"] == fitz.LINK_URI and re.match(r"^(https?|mailto):", k.get("uri", ""), re.I):
                r = self._shown(page, fitz.Rect(k["from"])) if page.rotation == 0 else fitz.Rect(k["from"])
                body.append(f'<a href="{_xmp_escape(k["uri"])}" aria-label="{_xmp_escape(k["uri"])}" style="left:{r.x0:.1f}pt;top:{r.y0:.1f}pt;'
                            f'width:{r.width:.1f}pt;height:{r.height:.1f}pt"></a>')
        back = f";background-image:url(data:image/png;base64,{base64.b64encode(bg).decode()})" if bg else ""
        return f'<div class="page" style="width:{R.width:.1f}pt;height:{R.height:.1f}pt{back}">' + "\n".join(body) + "</div>"

    def export_html(self, path, progress=None):
        with self.lock:
            title = (self.doc.metadata or {}).get("title") or os.path.splitext(os.path.basename(path))[0]
            body = []
            for i, page in enumerate(self.doc):
                if progress:
                    progress(i, len(self.doc))
                inner = self._scan_page_html(i) if self._is_scan(page) and self.ink.get(i) else self._page_html(i)
                body.append(f'<section class="pdf-page" aria-label="Pagina {i + 1}">{inner}</section>')
            html = f"""<!doctype html>
<html lang="{self._lang() or 'it'}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_xmp_escape(title)}</title>
<style>body{{background:#ecebe8;margin:0;padding:24px 0;font-family:sans-serif}}
.pdf-page{{width:max-content;max-width:100%;margin:0 auto 24px;background:#fff;box-shadow:0 2px 12px rgba(0,0,0,.18);overflow:auto}}
.pdf-page>div{{margin:0 auto}}
.page{{position:relative;overflow:hidden;background-size:100% 100%}}
.page p,.page a{{position:absolute;margin:0;white-space:pre}}
.scan{{position:relative;background-size:100% 100%;font-family:Calibri,Segoe UI,sans-serif;color:#1d2340}}
.scan span{{position:absolute;white-space:nowrap;overflow:visible}}</style></head>
<body>
{chr(10).join(body)}
</body></html>"""
            with open(path, "w", encoding="utf-8") as f:
                f.write(html)
            return {"path": path, "name": os.path.basename(path)}

    def export_pptx(self, path, progress=None):
        """One slide per page: the drawings and pictures of the page as the background,
        every line of text in an editable text box with its font, size and colour."""
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.enum.text import MSO_AUTO_SIZE
        from pptx.oxml.ns import qn
        from pptx.oxml.xmlchemy import OxmlElement
        from pptx.util import Emu, Pt
        with self.lock:
            EMU = 12700                                   # per point
            MAXPT = 4000
            first = self.doc[0].rect
            k0 = min(1.0, MAXPT / max(first.width, first.height))
            SW, SH = first.width * k0, first.height * k0
            prs = Presentation()
            prs.slide_width, prs.slide_height = Emu(int(SW * EMU)), Emu(int(SH * EMU))
            blank = prs.slide_layouts[6]
            n = len(self.doc)
            for i, page in enumerate(self.doc):
                if progress:
                    progress(i, n)
                R = page.rect
                k = min(SW / R.width, SH / R.height)
                ox, oy = (SW - R.width * k) / 2, (SH - R.height * k) / 2
                slide = prs.slides.add_slide(blank)
                if self._is_scan(page) and self.ink.get(i):
                    self._scan_slide(slide, i, k, ox, oy, EMU)
                    continue
                bg, lines = self._text_apart(i)
                if bg:
                    slide.shapes.add_picture(io.BytesIO(bg), Emu(int(ox * EMU)), Emu(int(oy * EMU)),
                                             Emu(int(R.width * k * EMU)), Emu(int(R.height * k * EMU)))
                for l in lines:
                    if l["hidden"]:
                        continue
                    w, h = max(l["w"] * k * 1.08, 6), max(l["h"] * k, 4)
                    x, y = ox + l["x"] * k, oy + l["y"] * k
                    if l["angle"]:
                        x -= (w - l["w"] * k) / 2          # it turns around its centre
                    tb = slide.shapes.add_textbox(Emu(int(x * EMU)), Emu(int(y * EMU)), Emu(int(w * EMU)), Emu(int(h * EMU)))
                    tb.rotation = l["angle"]
                    tf = tb.text_frame
                    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                    tf.word_wrap = False
                    tf.auto_size = MSO_AUTO_SIZE.NONE      # the box stays where the line was
                    para = tf.paragraphs[0]
                    pieces = []                            # the space before a word in a little frame is wider
                    for m, ((text, s, look), (script, size)) in enumerate(zip(l["runs"], LK.script(l["runs"]))):
                        more = l["ends"][m + 1][0] - l["ends"][m][1] if len(l["ends"]) > m + 1 and l["ends"][m] and l["ends"][m + 1] else 0
                        if text[-1:] == " " and 0.5 < more < 40:
                            pieces += [(text[:-1], s, look, script, size, 0), (" ", s, look, script, size, more)]
                        else:
                            pieces.append((text, s, look, script, size, 0))
                    for text, s, look, script, size, more in pieces:
                        if not text:
                            continue
                        run = para.add_run()
                        run.text = text
                        f = run.font
                        f.size = Pt(max(1, round(size * k * 2) / 2))
                        if more or s.get("spread"):
                            run._r.get_or_add_rPr().set("spc", str(round((more or s["spread"]) * k * 100)))
                        if script:
                            run._r.get_or_add_rPr().set("baseline", "30000" if script == "super" else "-25000")
                        bold, italic, _, _ = F.style_from(F.clean_name(s["font"]), s["flags"])
                        f.bold, f.italic = bold, italic
                        if look[0]:
                            f.underline = True
                        if look[1]:
                            run._r.get_or_add_rPr().set("strike", "sngStrike")
                        f.name = F.css_family(s["font"], s["flags"])
                        c = s["color"]
                        f.color.rgb = RGBColor((c >> 16) & 255, (c >> 8) & 255, c & 255)
                        if look[2]:                # after the colour of the letters: the order is fixed
                            mark = OxmlElement("a:highlight")
                            rgb = OxmlElement("a:srgbClr")
                            rgb.set("val", "".join(f"{round(v * 255):02X}" for v in look[2]))
                            mark.append(rgb)
                            run._r.rPr.find(qn("a:solidFill")).addnext(mark)
            prs.save(path)
            return {"path": path, "name": os.path.basename(path), "slides": n}

    def _scan_slide(self, slide, i, k, ox, oy, EMU):
        """A scanned page Calamo has read, on a slide: the page without its letters as
        the background (tables and drawings stay), every line read as a text box."""
        from pptx.dml.color import RGBColor
        from pptx.enum.text import MSO_AUTO_SIZE
        from pptx.util import Emu, Pt
        from .layout import page_items
        from .layout import text_size
        items, info = page_items(self, i, with_background=True)
        W, H = info["size"]
        read = [l for l in self.ink.get(i, []) if (l.get("text") or "").strip() and l.get("source") != "unread"]
        slide.shapes.add_picture(io.BytesIO(info["background"]), Emu(int(ox * EMU)), Emu(int(oy * EMU)),
                                 Emu(int(W * k * EMU)), Emu(int(H * k * EMU)))
        for l in self.ink.get(i, []):
            t = (l.get("text") or "").strip()
            if not t or l.get("source") == "unread":
                continue
            x0, y0, x1, y1 = l["bbox"]
            tb = slide.shapes.add_textbox(Emu(int((ox + x0 * k) * EMU)), Emu(int((oy + y0 * k) * EMU)),
                                          Emu(int(max((x1 - x0) * k * 1.1, 6) * EMU)), Emu(int(max((y1 - y0) * k, 4) * EMU)))
            tf = tb.text_frame
            tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
            tf.word_wrap = False
            tf.auto_size = MSO_AUTO_SIZE.NONE
            run = tf.paragraphs[0].add_run()
            run.text = t
            run.font.size = Pt(max(1, round(text_size(l, read, k) * 2) / 2))
            run.font.name = "Calibri"
            run.font.color.rgb = RGBColor(0x1D, 0x23, 0x40) if l.get("kind") != "print" else RGBColor(0x1A, 0x1B, 0x20)

    def remove_password(self):
        """The open document is saved without its password from now on."""
        with self.lock:
            if not getattr(self, "_password", None):
                raise RuntimeError("Questo documento non ha una password.")
            self._password = None
            self.dirty = True
            self.version += 1
            return self.info()

    # ================================================================== digital signatures
    def _signed_bytes(self, to_sign=False):
        """The bytes the signatures refer to: the file on disk when nothing changed (it must
        not be rewritten, or the signatures already in it would break)."""
        if self.path and not self.dirty and os.path.exists(self.path) and not (to_sign and self.repaired):
            with open(self.path, "rb") as f:
                return f.read()
        return self.doc.tobytes(garbage=1, deflate=True, **self._crypt())

    def sign_digital(self, out_path, cert_path, password, index=0, rect=None, field=None, reason="",
                     location="", tsa_url=""):
        """Sign with a certificate into a new file (rect in displayed coordinates)."""
        from . import signing
        with self.lock:
            box, data = None, self._signed_bytes(to_sign=True)
            if not field:
                if not rect:
                    raise RuntimeError("Trascina sulla pagina il riquadro della firma.")
                r = fitz.Rect(rect)
                if r.width < 40 or r.height < 18:
                    raise RuntimeError("Il riquadro della firma è troppo piccolo.")
                # displayed -> the coordinates of the file, that may count in units of its own (see PG.settle)
                with fitz.open(stream=data, filetype="pdf") as d:
                    if d.needs_pass:
                        d.authenticate(getattr(self, "_password", None) or "")
                    box = tuple((r * ~PG.ctm(d[int(index)])).normalize())
            turn = self.doc[int(index)].rotation
        return signing.sign(data, out_path, cert_path, password, page=int(index), box=box, field=field,
                            reason=reason, location=location, tsa_url=tsa_url,
                            page_turn=turn, opened=getattr(self, "_password", None) or "")

    def verify_signatures(self):
        from . import signing
        with self.lock:
            data = self._signed_bytes()
            if b"/ByteRange" not in data:
                return {"signatures": [], "dirty": self.dirty}
        return {"signatures": signing.verify(data, getattr(self, "_password", None) or ""), "dirty": bool(self.dirty and self.path)}
