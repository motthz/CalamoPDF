"""PDF editing beyond text: pages, signatures, pictures, markup and comments, redaction,
headers / page numbers / watermarks, comparing two versions, optimising and protecting.

Everything here works in displayed coordinates (what the user sees, as the rest of the
app), converted to the page's own coordinates where PDF objects are created."""
import base64
import datetime
import difflib
import io
import math
import os
import re
import secrets

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageOps

from . import fonts as F
from . import lift as LIFT
from . import marks as MK
from . import pages as PG
from .convert import on_white
from .storage import path as data_path
from .storage import gc, open_pdf

MARK_TYPES = {"highlight": fitz.PDF_ANNOT_HIGHLIGHT, "underline": fitz.PDF_ANNOT_UNDERLINE,
              "strike": fitz.PDF_ANNOT_STRIKE_OUT}
TYPE_NAMES = {"Highlight": "Evidenziato", "Underline": "Sottolineato", "StrikeOut": "Barrato",
              "Text": "Nota", "FreeText": "Testo", "Square": "Rettangolo", "Circle": "Ellisse",
              "Line": "Freccia", "Stamp": "Immagine", "Ink": "Disegno", "Polygon": "Poligono",
              "PolyLine": "Linea", "Image": "Immagine"}
# what a stamp annotation made by Calamo is: a signature or a picture
SIG_TAG, IMG_TAG = "Calamo:firma", "Calamo:immagine"

# sensitive data to black out, as found in Italian documents
SENSITIVE = {
    # (letters stand for some of its digits when two people would have the same one)
    "cf": ("Codice fiscale", r"\b(?=[\w\s]{0,20}\d)[A-Z]{3}\s?[A-Z]{3}\s?[\dL-NP-V]{2}\s?[A-EHLMPR-T]\s?[\dL-NP-V]{2}\s?[A-Z][\dL-NP-V]{3}\s?[A-Z]\b"),
    "iban": ("IBAN", r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b"),
    "email": ("Email", r"\b[\w.+-]+@\n?(?:[\w-]|(?<=-)\n)+\.[\w.-]+\b"),
    "phone": ("Telefono", r"(?<![\w/])(?:\+39[\s.]?)?(?:0[26][\s./-]\d{2}([\s.-])\d{2}\1\d{2}\1\d{2}"
              r"|(?:3\d{2}|0\d{1,3})[\s./-]?(?:\d{3,4}[\s.-]?\d{3,4}|\d{2}([\s.-])\d{2}\2\d{2,3}))(?![\w/])"),
    "card": ("Carta di credito", r"\b(?:\d{4}[\s-]?){3}\d{4}\b"),
}


def _hex(color, default=(1, 0.85, 0)):
    try:
        c = color.lstrip("#")
        return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except Exception:
        return default


def _rgbhex(c):
    if not c:
        return None
    return "#%02x%02x%02x" % tuple(int(max(0, min(1, v)) * 255) for v in c[:3])


def parse_pages(spec, n):
    """'1-3, 5, 8-' -> [0, 1, 2, 4, 7, ...] (0-based, within n pages). Empty = all."""
    spec = (spec or "").strip()
    if not spec:
        return list(range(n))
    out = []
    for part in spec.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"([0-9]*)\s*-\s*([0-9]*)", part)
        if m and (m.group(1) or m.group(2)):
            a = int(m.group(1)) if m.group(1) else 1
            b = int(m.group(2)) if m.group(2) else n
        elif re.fullmatch(r"[0-9]+", part):      # (isdigit() would take "²" too)
            a = b = int(part)
        else:
            raise RuntimeError(f"Intervallo di pagine non valido: “{part}”. Esempio: 1-3, 5")
        for p in range(max(a, 1), min(b, n) + 1):
            if p - 1 not in out:
                out.append(p - 1)
    if not out:
        raise RuntimeError("Nessuna pagina in questo intervallo.")
    return out


def clean_signature(img):
    """A photo or scan of a signature -> only the ink, on a transparent background,
    trimmed to its edges (the paper, its shadows and grain disappear)."""
    im = on_white(ImageOps.exif_transpose(img))          # a phone photo stands up; transparent is paper, not black
    if max(im.size) > 1600:
        im.thumbnail((1600, 1600))
    a = np.asarray(im).astype(np.float32)
    gray = a.mean(axis=2) * 0.6 + a.min(axis=2) * 0.4
    k = max(min(gray.shape) // 8, 8)
    from .letters import paper
    bg = paper(gray, k)
    dark = np.clip((bg - gray) / np.maximum(bg, 1), 0, 1)       # 0 paper .. 1 ink
    ink_level = float(np.percentile(dark[dark > 0.25], 60)) if (dark > 0.25).any() else 0.5
    alpha = np.clip((dark - 0.12) / max(ink_level - 0.12, 0.05), 0, 1)
    if alpha.max() <= 0:
        raise RuntimeError("Nell'immagine non trovo una firma: usa una foto più contrastata.")
    # the colour of the ink: the darkest pixels' average (blue, black...)
    sel = alpha > 0.8
    col = a[sel].mean(axis=0) if sel.any() else np.array([20, 20, 60], np.float32)
    rgba = np.zeros(a.shape[:2] + (4,), np.uint8)
    rgba[:, :, :3] = col.astype(np.uint8)
    rgba[:, :, 3] = (alpha * 255).astype(np.uint8)
    ys, xs = np.nonzero(alpha > 0.15)
    pad = 6
    rgba = rgba[max(ys.min() - pad, 0):ys.max() + pad, max(xs.min() - pad, 0):xs.max() + pad]
    return Image.fromarray(rgba, "RGBA")


def _shown_rect(page, r):
    return fitz.Rect(r) * page.rotation_matrix


def _png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _sig_dir():
    d = data_path("firme")
    os.makedirs(d, exist_ok=True)
    return d


class EditingMixin:
    """Mixed into Session: uses self.doc, self.lock, self._checkpoint, self._touch,
    self.info, self.ink, self.hands, self.ignored, self.page_versions."""

    # ================================================================== pages
    def _reorder(self, order):
        """Pages were rearranged: order[new index] = old index (None for a new page)."""
        for name in ("ink", "hands", "ignored"):
            old = getattr(self, name)
            setattr(self, name, {i: old[o] for i, o in enumerate(order) if o is not None and o in old})
        todo = self.__dict__.get("_to_learn", ())
        self._to_learn = {i for i, o in enumerate(order) if o is not None and o in todo}
        self.page_versions = {i: (self.page_versions.get(o, 0) if o is not None else 0) + 1
                              for i, o in enumerate(order)}
        self._touch()

    def move_page(self, src, dst):
        """Drag a page to another position."""
        with self.lock:
            n = len(self.doc)
            if not (0 <= src < n and 0 <= dst < n) or src == dst:
                return self.info()
            self._checkpoint()
            order = list(range(n))
            order.insert(dst, order.pop(src))
            PG.select(self.doc, order)
            self._reorder(order)
            return self.info()

    def merge_pdf(self, path, after=None):
        """Add the pages of another PDF (at the end, or after page `after`)."""
        with self.lock:
            other = open_pdf(path)
            if other.needs_pass:
                raise RuntimeError("Il PDF da unire è protetto da password.")
            n, m = len(self.doc), len(other)
            at = n if after is None else min(after + 1, n)
            self._checkpoint()
            PG.copy_pages(PG.settle(other), list(range(m)), self.doc, at)
            PG.add_toc(self.doc, other, list(range(m)), at)
            PG.carry_files(other, self.doc)
            self._name_copies(range(at, at + m))
            order = list(range(at)) + [None] * m + list(range(at, n))
            self._reorder(order)
            return {**self.info(), "added": m, "at": at}

    def extract_pages(self, spec, path):
        """Save some pages as a new PDF (the document stays as it is)."""
        with self.lock:
            pages = parse_pages(spec, len(self.doc))
            out = PG.take(self.doc, pages)
            out.save(path, garbage=gc(out, 3), deflate=True, **self._crypt())        # (protected as this one is)
            return {"pages": len(pages), "path": path, "protected": bool(self._crypt())}

    def split_every(self, every, folder, base):
        """Split the document into files of `every` pages each."""
        with self.lock:
            every = max(int(every), 1)
            n = len(self.doc)
            paths = []
            for k, a in enumerate(range(0, n, every)):
                out = PG.take(self.doc, list(range(a, min(a + every, n))))
                p = os.path.join(folder, f"{base}_parte{k + 1}.pdf")
                out.save(p, garbage=gc(out, 3), deflate=True)
                paths.append(p)
            return {"files": paths}

    def delete_pages(self, spec):
        with self.lock:
            pages = parse_pages(spec, len(self.doc))
            if len(pages) >= len(self.doc):
                raise RuntimeError("Il documento deve avere almeno una pagina.")
            self._checkpoint()
            keep = [i for i in range(len(self.doc)) if i not in pages]
            PG.select(self.doc, keep)
            self._reorder(keep)
            return self.info()

    def duplicate_page(self, index):
        with self.lock:
            self._checkpoint()
            n = len(self.doc)
            if any(a[1] == fitz.PDF_ANNOT_WIDGET for a in self.doc[index].annot_xrefs()):
                # its fields are fields of their own, known to the form
                PG.copy_pages(fitz.open(stream=self.doc.tobytes(), filetype="pdf"), [index], self.doc, index + 1, same=True)
                self._name_copies(range(index + 1, index + 2))
            else:
                self.doc.fullcopy_page(index, index + 1 if index + 1 < n else -1)
            order = list(range(index + 1)) + [None] + list(range(index + 1, n))
            self._reorder(order)
            return self.info()

    def _name_copies(self, pages):
        """The fields of pages just copied here whose name was taken: "Nome [41]" is "Nome 2"."""
        taken = None
        for i in pages:
            for x in [a[0] for a in self.doc[i].annot_xrefs() if a[1] == fitz.PDF_ANNOT_WIDGET]:
                top = self._holder(x)
                name = self.doc.xref_get_key(top, "T")[1]
                base = re.sub(r" \[\d+\]$", "", name)
                if base == name or self.doc.xref_get_key(top, "Parent")[0] == "xref":
                    continue
                taken = taken if taken is not None else self._field_names()
                if base in taken:
                    self.doc.xref_set_key(top, "T", fitz.get_pdf_str(self._unique_name(base, taken)))

    # ================================================================== objects on the page
    def _annot_by_id(self, page, xref):
        for a in page.annots():
            if a.xref == int(xref):
                return a
        raise RuntimeError("Oggetto non trovato (forse è già stato eliminato).")

    def _shown(self, page, rect):
        return fitz.Rect(rect) * page.rotation_matrix

    def _text_rect(self, page, rect):
        return fitz.Rect(rect) * page.derotation_matrix

    def objects(self, index):
        """Annotations, signatures and pictures of a page, for selecting and editing."""
        with self.lock:
            page = self.doc[index]
            out = []
            for a in page.annots():
                t = a.type[1]
                if t in ("Popup", "Link", "Widget", "Redact"):
                    continue
                info = a.info
                kind = "signature" if info.get("subject") == SIG_TAG else t
                out.append({"id": a.xref, "src": "annot", "type": kind,
                            "label": "Firma" if kind == "signature" else TYPE_NAMES.get(t, t),
                            "rect": list(self._shown(page, a.rect)),
                            "content": "" if t == "Stamp" else info.get("content", ""),
                            "color": _rgbhex(a.colors.get("stroke") or a.colors.get("fill"))})
            area = abs(page.rect)
            from .graphics import image_role
            times = {}
            for im in LIFT.images(page):
                r = self._shown(page, fitz.Rect(im["bbox"])) & page.rect
                if not im.get("xref") or r.is_empty or abs(r) > area * 0.6:
                    continue                    # the scan behind the page is not an object
                if image_role(self.doc, im["xref"]) in ("Cover", "Ink"):
                    continue                    # paper rebuilt by Calamo, writing (it is a line)
                if im.get("width", 9) <= 2 and im.get("height", 9) <= 2:
                    continue                    # what is left of a deleted picture
                k = times[im["xref"]] = times.get(im["xref"], -1) + 1        # the same picture again: another object
                out.append({"id": f"{im['xref']}_{k}" if k else im["xref"], "xref": im["xref"], "src": "image", "type": "Image", "label": "Immagine",
                            "rect": list(r), "content": "", "color": None})
            return out

    def _image_uses(self, xref, index=None):
        """How many times a picture is shown (on the page index also the same one drawn again)."""
        n = 0
        for p in self.doc:
            k = sum(1 for im in p.get_images(full=True) if im[0] == xref)
            if k and p.number == index:
                k = max(k, sum(1 for i in LIFT.images(p) if i["xref"] == xref))
            n += k
        return n

    def _picture(self, index, oid):
        """A picture of the page content, as objects() gives it."""
        obj = next((o for o in self.objects(index) if o["src"] == "image" and str(o["id"]) == str(oid)), None)
        if obj is None:
            raise RuntimeError("Immagine non trovata.")
        return obj

    def _image_png(self, xref):
        pix = fitz.Pixmap(self.doc, xref)
        info = self.doc.extract_image(xref)
        if info and info.get("smask"):
            try:
                mask = fitz.Pixmap(self.doc, info["smask"])
                pix = fitz.Pixmap(pix, mask)
            except Exception:
                pass
        if pix.n - pix.alpha >= 4:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        return pix.tobytes("png")

    def _stamp(self, page, rect, png, tag, content=""):
        """A picture as a stamp annotation: it can then be moved, resized and deleted."""
        img = Image.open(io.BytesIO(png))
        box = fitz.Rect(rect)
        k = box.width * img.height / max(box.height * img.width, 1e-6)
        if not 0.99 < k < 1.01:         # a stretched picture stays so: a stamp keeps the shape of its pixels
            img = img.convert("RGBA").resize((max(round(img.width * k), 1), img.height) if k > 1 else (img.width, max(round(img.height / k), 1)), Image.LANCZOS)
        if page.rotation:               # the stamp is drawn in the page's own orientation
            img = img.rotate(page.rotation, expand=True)
        from .graphics import _fresh
        a = page.add_stamp_annot(self._text_rect(page, rect), stamp=_fresh(_png(img)))
        a.set_info(subject=tag, content=content, title="Calamo")
        a.update()
        return a

    def _stamp_side(self, a):
        """The shorter side, in pixels, of the picture of a stamp (0 = not known)."""
        found = re.findall(r"(\d+) 0 R", " ".join(self.doc.xref_get_key(a.xref, "AP/N/Resources/XObject")))
        sides = [min(int(self.doc.xref_get_key(int(x), k)[1]) for k in ("Width", "Height")) for x in found
                 if self.doc.xref_get_key(int(x), "Subtype")[1] == "/Image"]
        return max(sides, default=0)

    def _stamp_alone(self, index, a, dpi):
        """A stamp as it is seen, with nothing under or over it (drawn on an empty copy of the
        page: Annot.get_pixmap changes the colours)."""
        box, kind = fitz.Rect(a.rect), a.type[0]
        with fitz.open() as one:
            one.insert_pdf(self.doc, from_page=index, to_page=index, links=False, widgets=False)
            page = one[0]
            one.xref_set_key(page.xref, "Contents", "null")
            all_ = [(x.xref, max(abs(u - v) for u, v in zip(x.rect, box)) if x.type[0] == kind else 1e9) for x in page.annots()]
            near = min(d for _, d in all_)
            keep = [x for x, d in all_ if d <= near + 0.01][-1]
            one.xref_set_key(page.xref, "Annots", f"[{keep} 0 R]")
            page = one.reload_page(page)
            pix = page.get_pixmap(clip=box * page.rotation_matrix, dpi=dpi, alpha=True, annots=True)
            return Image.open(io.BytesIO(pix.tobytes("png")))

    def _content_image_to_stamp(self, page, oid):
        """A picture of the page content becomes an object Calamo can move."""
        obj = self._picture(page.number, oid)
        xref = obj["xref"]
        im = min((i for i in LIFT.images(page) if i["xref"] == xref),
                 key=lambda i: sum(abs(u - v) for u, v in zip(self._shown(page, fitz.Rect(i["bbox"])) & page.rect, obj["rect"])))
        rect, png = fitz.Rect(im["bbox"]), self._image_png(xref)
        # its pixels as they are seen: the page may hold it turned or mirrored
        t = fitz.Matrix(im["transform"]) * page.rotation_matrix
        if max(abs(t.b), abs(t.c)) < 0.02 * max(abs(t.a), abs(t.d)) or max(abs(t.a), abs(t.d)) < 0.02 * max(abs(t.b), abs(t.c)):
            img, side = Image.open(io.BytesIO(png)), abs(t.b) > abs(t.a)
            if side:
                img = img.transpose(Image.TRANSPOSE)
            if (t.c if side else t.a) < 0:
                img = img.transpose(Image.FLIP_LEFT_RIGHT)
            if (t.b if side else t.d) < 0:
                img = img.transpose(Image.FLIP_TOP_BOTTOM)
            png = _png(img)
        else:                           # on a slant: as it is drawn
            png = page.get_pixmap(clip=rect * page.rotation_matrix, dpi=300, alpha=True, annots=False).tobytes("png")
        self._drop_image(page.number, oid, "Questa immagine è usata in più punti del documento: non la sposto per non cambiarli tutti.")
        return self._stamp(page, self._shown(page, rect), png, IMG_TAG)

    def move_object(self, index, src, oid, rect, checkpoint=True):
        """Move / resize an object (rect in displayed coordinates)."""
        with self.lock:
            page = self.doc[index]
            rect = fitz.Rect(rect)
            if rect.width < 2 or rect.height < 2:
                raise RuntimeError("Troppo piccolo.")
            if checkpoint:
                self._checkpoint(index)
            if src == "image":
                obj = self._picture(index, oid)
                from .graphics import _mapping
                try:
                    self._move_image(page, obj["xref"], fitz.Rect(obj["rect"]), _mapping(obj["rect"], rect))
                    self._touch(index)
                    res = self.objects(index)
                    near = min((o for o in res if o["src"] == "image"), key=lambda o: sum(abs(u - v) for u, v in zip(o["rect"], rect)), default=None)
                    return {"objects": res, "id": near["id"] if near else None}
                except RuntimeError:
                    a = self._content_image_to_stamp(page, oid)
            else:
                a = self._annot_by_id(page, oid)
            from .graphics import _mapping
            old = self._shown(page, a.rect)
            f = _mapping(old, rect)
            if abs(old.width - rect.width) < 0.3 and abs(old.height - rect.height) < 0.3:
                PG.shift(page, [a.xref], rect.x0 - old.x0, rect.y0 - old.y0)
            elif a.type[1] in ("Line", "Highlight", "Underline", "StrikeOut", "Squiggly", "Ink", "Polygon", "PolyLine"):
                PG.carry(page, [a.xref], f.matrix)     # made of points: an arrow keeps its direction
                a.update()
            else:
                a.set_rect(self._text_rect(page, rect))
                a.update()
                # a border makes the box grow when it is redrawn: put it where it was asked
                got = self._shown(page, a.rect)
                if max(abs(got.x0 - rect.x0), abs(got.y0 - rect.y0), abs(got.x1 - rect.x1), abs(got.y1 - rect.y1)) > 0.3:
                    fix = fitz.Rect(2 * rect.x0 - got.x0, 2 * rect.y0 - got.y0, 2 * rect.x1 - got.x1, 2 * rect.y1 - got.y1)
                    if fix.width > 2 and fix.height > 2:
                        a.set_rect(self._text_rect(page, fix))
                        a.update()
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    def _drop_image(self, index, oid, why):
        """Take a picture off this page only, also when other pages show it, or this one twice."""
        page, obj = self.doc[index], self._picture(index, oid)
        if self._image_uses(obj["xref"], index) < 2:
            page.delete_image(obj["xref"])
            return
        if not LIFT.picture(page, obj["xref"], fitz.Rect(obj["rect"])):
            raise RuntimeError(why)

    def delete_object(self, index, src, oid):
        with self.lock:
            page = self.doc[index]
            self._checkpoint(index)
            if src == "image":
                self._drop_image(index, oid, "Questa immagine è usata anche in altre pagine: usa la gomma per toglierla solo qui.")
            else:
                page.delete_annot(self._annot_by_id(page, oid))
            self._touch(index)
            return {"objects": self.objects(index)}

    def edit_object(self, index, oid, content):
        """Change the text of a note or comment."""
        with self.lock:
            page = self.doc[index]
            a = self._annot_by_id(page, oid)
            self._checkpoint(index)
            PG.rewrite(a, content)
            a.update()
            self._touch(index)
            return {"objects": self.objects(index)}

    # ================================================================== dragging page content
    def _drawn_only(self, page, lines):
        """Is this text to be moved as it is drawn, not written again? What Calamo cannot write
        the same: some alphabets, fonts made of drawings or that cannot be used to write, letters
        slanted by the page."""
        if any(F.HARD.search(l["text"]) or F.EAST.search(l["text"]) for l in lines):
            return True
        outside = {F.clean_name(f[3]) for f in page.get_fonts(full=True) if f[1] in ("n/a", "")}         # not in the file
        for sp in (s for l in lines for s in l["spans"] if s["text"].strip()):
            own = self.resolver.embedded(page, sp["font"], sp["flags"], sp["text"])
            if sp["font"].startswith("Type3") or not (F.can_write(own, sp["text"]) if own else F.clean_name(sp["font"]) in outside):
                return True
        return bool(re.search(rb"(?<![\d.-])[\d.]*[1-9][\d.]* 0 -?[\d.]*[1-9][\d.]* -?[\d.]+ -?[\d.]+ -?[\d.]+ (?:Tm|cm)\b", page.read_contents()))

    def _lay_as_drawn(self, page, lines, place):
        """The text of these lines moved without writing it again: a copy of the page with
        nothing else on it, laid where place(point) says. The original is still to be removed."""
        from .document import REDACT_KW, _redact, _shown, _to_text, _unrot
        one = fitz.open()
        PG.insert(one, self.doc, from_page=page.number, to_page=page.number, annots=False, links=False, widgets=False)
        p = one[0]
        mine = [q for l in lines for q in l["parts"]]
        p.add_redact_annot(_to_text(p, p.rect), fill=False)
        _redact(p, images=fitz.PDF_REDACT_IMAGE_REMOVE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED, text=fitz.PDF_REDACT_TEXT_NONE)
        same = lambda a, b: all(abs(u - v) < 0.5 for u, v in zip(a, b))
        if not LIFT.only(p, mine, self.TEXT_FLAGS):
            for b in p.get_text("dict", flags=self.TEXT_FLAGS)["blocks"]:
                for l in b.get("lines", []):
                    if not any(same(_shown(p, l["bbox"]), q) for q in mine):
                        r, d = fitz.Rect(l["bbox"]), l.get("dir", (1, 0))
                        w, h = (0, r.height * 0.18) if abs(d[0]) >= abs(d[1]) else (r.width * 0.18, 0)      # thinner, never shorter
                        p.add_redact_annot(r + (w, h, -w, -h), fill=False)
            _redact(p, **REDACT_KW)
        box = fitz.Rect(mine[0])
        for q in mine:
            box |= q
        by = max(s["size"] for l in lines for s in l["spans"]) * 0.4
        box = fitz.Rect(box.x0 - by, box.y0 - by, box.x1 + by, box.y1 + by) & page.rect
        p = PG.straighten(p)
        to = fitz.Rect(*place(box.x0, box.y0), *place(box.x1, box.y1))
        return lambda: page.show_pdf_page(_unrot(page, to), one, 0, clip=box, rotate=page.rotation)

    def _shift_lines(self, page, lines, dx, dy, along=("rule", "link", "band", "note", "key")):
        """These lines (Session._line_list), with what underlines them, dx/dy further on."""
        from .document import _write_upright
        pieces = self._spans_of(page, lines)
        marks = [m for m in MK.find(page, lines, self.TEXT_FLAGS) if m["kind"] in along]
        whole = LIFT.form(page, lines, [], self.TEXT_FLAGS, fitz.Matrix(1, 0, 0, 1, dx, dy))        # laid here before, in one piece
        lay = self._lay_as_drawn(page, lines, lambda x, y: (x + dx, y + dy)) if not whole and self._drawn_only(page, lines) else None
        if whole:
            pieces = []
        else:
            LIFT.lines(page, lines, self.TEXT_FLAGS)
        tws = []
        if lay:
            lay()
            pieces = []
        for sp in pieces:
            self._write_again(page, tws, sp, (sp["origin"][0] + dx, sp["origin"][1] + dy))
        for tw in tws:
            _write_upright(page, tw)
        MK.place(page, marks, lambda m: [m["rect"] + (dx, dy, dx, dy)])

    def move_block(self, index, bbox, dx, dy, checkpoint=True, along=True):
        """Drag a block of digital text: every piece is written again, with its own font,
        size and colour, dx/dy further on (displayed coordinates); the original is removed."""
        with self.lock:
            page = self.doc[index]
            b, lines = self._raw_block(page, bbox)
            if not lines:
                raise RuntimeError("Questo testo non si può spostare (è ruotato).")
            old = fitz.Rect(_shown_rect(page, b["bbox"]))
            R = page.rect | old
            dx = max(min(float(dx), R.x1 - old.x1), R.x0 - old.x0)
            dy = max(min(float(dy), R.y1 - old.y1), R.y0 - old.y0)
            if abs(dx) < 0.5 and abs(dy) < 0.5:
                return self.blocks(index)
            if checkpoint:
                self._checkpoint(index)
            self._shift_lines(page, lines, dx, dy, ("rule", "link", "band", "note") if along else ("rule", "link", "band"))
            self._keep_whole(page, old + (dx, dy, dx, dy), "".join(l["text"] for l in lines))
            self._touch(index)
            res = self.blocks(index)
            res["moved"] = [old.x0 + dx, old.y0 + dy, old.x1 + dx, old.y1 + dy]
            return res

    def move_ink(self, index, line_id, dx, dy, checkpoint=True):
        """Drag a line of a scan (handwriting or print read by Calamo): only the ink is
        lifted - the paper, a highlighter or a table under it stay - and put down dx/dy
        further on; where it was, the paper is rebuilt."""
        from .document import _image_upright
        with self.lock:
            page = self.doc[index]
            lines = self.ink.get(index, [])
            if not (0 <= int(line_id) < len(lines)):
                raise RuntimeError("Riga non trovata.")
            line = lines[int(line_id)]
            box = fitz.Rect(line["bbox"])
            R = page.rect
            dx = max(min(float(dx), R.x1 - box.x1), R.x0 - box.x0)
            dy = max(min(float(dy), R.y1 - box.y1), R.y0 - box.y0)
            if abs(dx) < 0.5 and abs(dy) < 0.5:
                return self.blocks(index)
            png, area = self._lift_ink(page, box)
            if png is None:
                raise RuntimeError("Non trovo inchiostro in questa riga.")
            if checkpoint:
                self._checkpoint(index)
            if not self._cover_letters(page, box):
                self._cover(page, box)
            _image_upright(page, fitz.Rect(area.x0 + dx, area.y0 + dy, area.x1 + dx, area.y1 + dy), png)
            line["bbox"] = [box.x0 + dx, box.y0 + dy, box.x1 + dx, box.y1 + dy]
            for w in line.get("words") or []:
                if w.get("bbox"):
                    x0, y0, x1, y1 = w["bbox"]
                    w["bbox"] = [x0 + dx, y0 + dy, x1 + dx, y1 + dy]
            self._touch(index)
            res = self.blocks(index)
            res["moved"] = line["bbox"]
            return res

    def _lift_ink(self, page, box, zoom=3.0):
        """The ink of the letters in box as a transparent PNG (and the area it covers).
        The paper under the letters is rebuilt the same way the eraser does (a highlighter,
        a table, ruled lines go on); each pixel's opacity is how much darker than that
        rebuilt paper it is, its colour the ink's. Borders and lines stay on the page."""
        from PIL import Image
        from .letters import erase_letters, _gray
        m = max(box.height * 1.5, 14)
        ctx = fitz.Rect(box.x0 - 2 * m, box.y0 - m, box.x1 + 2 * m, box.y1 + m) & page.rect
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=ctx, alpha=False)
        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        ox, oy = pix.x / zoom, pix.y / zoom
        x0, y0 = max(int((box.x0 - ox) * zoom), 0), max(int((box.y0 - oy) * zoom), 0)
        x1 = min(int(round((box.x1 - ox) * zoom)), rgb.shape[1])
        y1 = min(int(round((box.y1 - oy) * zoom)), rgb.shape[0])
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None, box
        patch, n, (x0, y0, x1, y1) = erase_letters(rgb, (x0, y0, x1, y1), max(box.height / 1.28, 9.0) * zoom)
        if patch is None or not n:
            return None, box
        orig = rgb[y0:y1, x0:x1].astype(np.float32)
        bg = patch.astype(np.float32)
        go, gb = _gray(rgb[y0:y1, x0:x1]), _gray(patch)
        solid = go < np.percentile(go[gb - go > 20], 30) if (gb - go > 20).any() else go < 0
        ink = np.median(orig[solid], axis=0) if solid.any() else np.array([20.0, 20.0, 20.0])
        depth = np.maximum(gb - float(_gray(ink[None, None, :].astype(np.uint8))[0, 0]), 30)
        alpha = np.clip((gb - go) / depth, 0, 1)
        alpha[alpha < 0.08] = 0
        # the colour each pixel has without the paper behind it (the soft edges keep the pen's tone)
        a = np.maximum(alpha, 1e-3)[..., None]
        colour = np.clip((orig - (1 - a) * bg) / a, 0, 255)
        colour = np.where((alpha > 0.35)[..., None], colour, ink[None, None, :])
        rgba = np.dstack([colour, alpha * 255]).astype(np.uint8)
        ys, xs = np.nonzero(alpha > 0)
        if not len(ys):
            return None, box
        ya, yb, xa, xb = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        img = Image.fromarray(rgba[ya:yb, xa:xb], "RGBA")
        return _png(img), fitz.Rect(ox + (x0 + xa) / zoom, oy + (y0 + ya) / zoom,
                                    ox + (x0 + xb) / zoom, oy + (y0 + yb) / zoom)

    # ================================================================== pictures
    @staticmethod
    def _on_page(page, x, y, w, h):
        """A box of this size centred at (x, y), moved inside the page when it would stick out."""
        x0 = max(min(x - w / 2, page.rect.x1 - w), page.rect.x0)
        y0 = max(min(y - h / 2, page.rect.y1 - h), page.rect.y0)
        return fitz.Rect(x0, y0, x0 + w, y0 + h)

    def insert_picture(self, index, png, x, y, width=None):
        """Insert a picture centred at (x, y), as an object that can be moved and resized."""
        with self.lock:
            page = self.doc[index]
            img = Image.open(io.BytesIO(png))
            img.load()
            w = min(float(width or min(220, page.rect.width * 0.4)), page.rect.width * 0.9)
            h = w * img.height / max(img.width, 1)
            if h > page.rect.height * 0.6:
                h = page.rect.height * 0.6
                w = h * img.width / max(img.height, 1)
            rect = self._on_page(page, x, y, w, h)
            self._checkpoint(index)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA")
            a = self._stamp(page, rect, _png(img), IMG_TAG)
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    def replace_picture(self, index, src, oid, png):
        """Put another picture in place of one, in the same box (keeping its proportions)."""
        with self.lock:
            page = self.doc[index]
            obj = next((o for o in self.objects(index) if str(o["id"]) == str(oid) and o["src"] == src), None)
            if obj is None:
                raise RuntimeError("Immagine non trovata.")
            self._checkpoint(index)
            box = fitz.Rect(obj["rect"])
            if src == "image":
                self._drop_image(index, oid, "Questa immagine è usata anche in altre pagine.")
            else:
                page.delete_annot(self._annot_by_id(page, oid))
            img = Image.open(io.BytesIO(png))
            s = min(box.width / img.width, box.height / img.height)
            w, h = img.width * s, img.height * s
            cx, cy = (box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2
            a = self._stamp(page, fitz.Rect(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2),
                            _png(img.convert("RGBA")), IMG_TAG)
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    def crop_picture(self, index, oid, frac):
        """Crop a picture object: frac = (left, top, right, bottom) shares of its size."""
        with self.lock:
            page = self.doc[index]
            obj = next((o for o in self.objects(index) if str(o["id"]) == str(oid)), None)
            if obj is None:
                raise RuntimeError("Immagine non trovata.")
            l, t, r, b = (max(0.0, min(0.95, float(v))) for v in frac)
            if l + r > 0.98 or t + b > 0.98:
                raise RuntimeError("Il ritaglio è troppo piccolo.")
            if obj["src"] != "annot":
                self._checkpoint(index)
                a = self._content_image_to_stamp(page, oid)
                checkpoint = False
            else:
                a = self._annot_by_id(page, oid)
                checkpoint = True
            # the picture alone: what is under it, or over it, is not part of it
            inch = max(min(a.rect.width, a.rect.height), 1) / 72
            img = self._stamp_alone(index, a, int(min(max(self._stamp_side(a) / inch, 200), 600, max(6000 / inch, 72))))
            W, H = img.size
            img = img.crop((int(W * l), int(H * t), int(W * (1 - r)), int(H * (1 - b))))
            box = fitz.Rect(obj["rect"])
            new = fitz.Rect(box.x0 + box.width * l, box.y0 + box.height * t,
                            box.x1 - box.width * r, box.y1 - box.height * b)
            if checkpoint:
                self._checkpoint(index)
            page.delete_annot(a)
            a = self._stamp(page, new, _png(img), IMG_TAG)
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    # ================================================================== signatures
    def signatures(self):
        out = []
        for f in sorted(os.listdir(_sig_dir())):
            if f.lower().endswith(".png"):
                with open(os.path.join(_sig_dir(), f), "rb") as fh:
                    out.append({"name": f[:-4], "img": "data:image/png;base64," + base64.b64encode(fh.read()).decode()})
        return out

    def _sig_name(self, name):
        name = re.sub(r"[^\w\- àèéìòù]", "", (name or "").strip())[:40] or "Firma"
        base, k = name, 2
        while os.path.exists(os.path.join(_sig_dir(), name + ".png")):
            name = f"{base} {k}"
            k += 1
        return name

    def save_signature(self, name, image_bytes, clean=True):
        """A signature drawn in the app (transparent PNG) or taken from a photo."""
        img = Image.open(io.BytesIO(image_bytes))
        if clean:
            img = clean_signature(img)
        else:
            img = img.convert("RGBA")
            bb = img.getbbox()
            if not bb:
                raise RuntimeError("La firma è vuota.")
            img = img.crop((max(bb[0] - 6, 0), max(bb[1] - 6, 0), bb[2] + 6, bb[3] + 6))
        name = self._sig_name(name)
        img.save(os.path.join(_sig_dir(), name + ".png"))
        return self.signatures()

    def delete_signature(self, name):
        p = os.path.join(_sig_dir(), os.path.basename(name) + ".png")
        if os.path.exists(p):
            os.remove(p)
        return self.signatures()

    def place_signature(self, index, name, x, y, width=None):
        with self.lock:
            p = os.path.join(_sig_dir(), os.path.basename(name) + ".png")
            if not os.path.exists(p):
                raise RuntimeError("Firma non trovata.")
            with open(p, "rb") as f:
                png = f.read()
            page = self.doc[index]
            img = Image.open(io.BytesIO(png))
            w = min(float(width or 150), page.rect.width * 0.9)
            h = w * img.height / max(img.width, 1)
            if h > page.rect.height * 0.9:
                w, h = w * page.rect.height * 0.9 / h, page.rect.height * 0.9
            rect = self._on_page(page, x, y, w, h)
            self._checkpoint(index)
            a = self._stamp(page, rect, png, SIG_TAG, content=f"Firma: {name}")
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    # ================================================================== markup and comments
    def _words_in(self, index, rect):
        """Words (displayed boxes) touched by rect: digital text and read handwriting."""
        page = self.doc[index]
        r = fitz.Rect(rect)
        out = []
        turn = self._reading_turn(page, r)

        def crossed(b):
            # a drag straight along the line, as with a real highlighter: it has almost no
            # height, and takes the words it goes through
            if turn % 2:
                return (r.width < b.width * 0.7 and b.x0 <= (r.x0 + r.x1) / 2 <= b.x1
                        and min(b.y1, r.y1) - max(b.y0, r.y0) > b.height * 0.4)
            return (r.height < b.height * 0.7 and b.y0 <= (r.y0 + r.y1) / 2 <= b.y1
                    and min(b.x1, r.x1) - max(b.x0, r.x0) > b.width * 0.4)
        for w in page.get_text("words"):
            b = self._shown(page, fitz.Rect(w[:4]))
            c = fitz.Point((b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2)
            if r.contains(c) or crossed(b) or (b.intersects(r) and abs(b & r) > abs(b) * 0.4):
                out.append(b)
        for l in self.ink.get(index, []):
            for w in (l.get("words") or [{"bbox": l["bbox"]}]):
                b = fitz.Rect(w["bbox"])
                if crossed(b) or (b.intersects(r) and abs(b & r) > abs(b) * 0.4):
                    out.append(b)
        return out

    @staticmethod
    def _reading_turn(page, rect):
        """Which way the text in rect goes as it is seen: 0 to the right, 1 down, 2 upside down, 3 up."""
        r, votes = fitz.Rect(rect), [0, 0, 0, 0]
        for b in page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]:
            for l in b.get("lines", []):
                s = fitz.Rect(l["bbox"]) * page.rotation_matrix
                if s.x0 < r.x1 and s.x1 > r.x0 and s.y0 < r.y1 + 1 and s.y1 > r.y0 - 1:
                    k = round(math.degrees(math.atan2(l["dir"][1], l["dir"][0])) + page.rotation) // 45
                    votes[((k + 1) // 2) % 4] += sum(len(x["text"]) for x in l["spans"])
        return votes.index(max(votes))

    def mark_text(self, index, rect, kind, color=None):
        """Highlight / underline / strike out the text inside the dragged rectangle; on a
        scan without readable text, the rectangle itself is marked."""
        with self.lock:
            page = self.doc[index]
            words = self._words_in(index, rect)
            turn = self._reading_turn(page, rect) if words else 0
            if turn % 2 and words:
                # text seen on its side: its lines are columns
                words.sort(key=lambda b: ((b.x0 + b.x1) / 2, b.y0))
                lines = []
                for b in words:
                    if lines and abs((lines[-1].x0 + lines[-1].x1) / 2 - (b.x0 + b.x1) / 2) < b.width * 0.5:
                        lines[-1] |= b
                    else:
                        lines.append(fitz.Rect(b))
            elif words:
                # one quad per line of text
                words.sort(key=lambda b: ((b.y0 + b.y1) / 2, b.x0))
                lines = []
                for b in words:
                    if lines and abs((lines[-1].y0 + lines[-1].y1) / 2 - (b.y0 + b.y1) / 2) < b.height * 0.5:
                        lines[-1] |= b
                    else:
                        lines.append(fitz.Rect(b))
            else:
                # (a line drawn where nothing is written marks nothing)
                lines = [fitz.Rect(rect)] if min(fitz.Rect(rect).width, fitz.Rect(rect).height) >= 3 else []
            quads = []
            for b in lines:
                if not b.is_empty:
                    # from the corner where the line begins: the viewer draws the mark along it
                    c = [p * page.derotation_matrix for p in (b.tl, b.tr, b.br, b.bl)]
                    ul, ur, lr, ll = c[turn:] + c[:turn]
                    quads.append(fitz.Quad(ul, ur, ll, lr))
            if not quads:
                raise RuntimeError("Trascina sopra al testo da segnare.")
            self._checkpoint(index)
            c = _hex(color, {"highlight": (1, 0.87, 0.2), "underline": (0.1, 0.4, 0.9),
                             "strike": (0.85, 0.1, 0.1)}[kind])
            if kind == "highlight":
                a = page.add_highlight_annot(quads=quads)
            elif kind == "underline":
                a = page.add_underline_annot(quads=quads)
            else:
                a = page.add_strikeout_annot(quads=quads)
            a.set_colors(stroke=c)
            a.set_info(title="Calamo")
            a.update()
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    def add_note(self, index, x, y, text, color=None):
        with self.lock:
            page = self.doc[index]
            self._checkpoint(index)
            p = fitz.Point(x, y) * page.derotation_matrix
            a = page.add_text_annot(p, text or "", icon="Comment")
            a.set_colors(stroke=_hex(color, (1, 0.8, 0.1)))
            a.set_info(title="Calamo")
            a.update()
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    def add_shape(self, index, kind, a_pt, b_pt, color=None, width=2):
        """Rectangle, ellipse or arrow from point a to point b (displayed coordinates)."""
        with self.lock:
            page = self.doc[index]
            c = _hex(color, (0.9, 0.15, 0.15))
            p, q = fitz.Point(a_pt), fitz.Point(b_pt)
            if p.distance_to(q) < 3:
                raise RuntimeError("Trascina per disegnare la forma.")
            if kind != "arrow" and min(abs(p.x - q.x), abs(p.y - q.y)) < 2:
                raise RuntimeError("Trascina in diagonale per disegnare la forma.")
            self._checkpoint(index)
            if kind == "arrow":
                a = page.add_line_annot(p * page.derotation_matrix, q * page.derotation_matrix)
                a.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
                a.set_colors(stroke=c, fill=c)
            else:
                r = self._text_rect(page, fitz.Rect(p, q).normalize())
                a = page.add_rect_annot(r) if kind == "rect" else page.add_circle_annot(r)
                a.set_colors(stroke=c)
            a.set_border(width=float(width))
            a.set_info(title="Calamo")
            a.update()
            self._touch(index)
            return {"objects": self.objects(index), "id": a.xref}

    @staticmethod
    def _marked_text(page, a):
        """The words under a highlight or an underline, row by row (its rectangle also touches
        the rows above and below)."""
        v = a.vertices or []
        rows = [fitz.Quad(v[k:k + 4]).rect for k in range(0, len(v) - 3, 4)] or [a.rect]
        words = page.get_text("words")
        out = []
        for r in rows:
            for w in words:
                x, y = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
                if r.x0 <= x <= r.x1 and r.y0 <= y <= r.y1:
                    out.append(w[4])
        return " ".join(out)

    def comments(self):
        """Every comment, mark and shape of the document, page by page."""
        with self.lock:
            out = []
            for i, page in enumerate(self.doc):
                for a in page.annots():
                    t = a.type[1]
                    if t in ("Popup", "Link", "Widget", "Redact") or a.info.get("subject") in (SIG_TAG, IMG_TAG):
                        continue
                    text = a.info.get("content", "")
                    if not text and t in ("Highlight", "Underline", "StrikeOut"):
                        try:
                            text = self._marked_text(page, a)
                        except Exception:
                            text = ""
                    out.append({"page": i, "id": a.xref, "type": TYPE_NAMES.get(t, t), "text": text,
                                "rect": list(self._shown(page, a.rect)),
                                "color": _rgbhex(a.colors.get("stroke") or a.colors.get("fill"))})
            return out

    # ================================================================== redaction
    def find_sensitive(self, kinds=(), term=""):
        """Where the sensitive data are: [{page, bbox, text, kind}] (text and handwriting)."""
        with self.lock:
            pats = [(k, re.compile(SENSITIVE[k][1], re.I if k in ("email", "cf") else 0)) for k in kinds if k in SENSITIVE]
            if term and term.strip():
                # also where it goes on in the next line, with a hyphen or without
                parts = ["(?:-\n)?".join(re.escape(c) for c in w) for w in _typed(term).split()]
                pats.append(("term", re.compile(r"\s+".join(parts), re.I)))
            out = []
            for i, page in enumerate(self.doc):
                # lines of text with the box of every character, to map matches to boxes; the
                # boxes are made only for what matches (a long document has millions of characters)
                rows = []
                # the boxes of the characters only on a page where something matches: most
                # pages of a long document have nothing, and their plain text is quick to read
                plain = re.sub(r"[ \t]+\n", "\n", _typed(page.get_text("text")))
                blocks = page.get_text("rawdict")["blocks"] if self.page_versions.get(i) or any(rx.search(plain) for _, rx in pats) else []
                for lines in _lines_in_order(blocks):
                    text, boxes = "", []                # a name or a number may go on in the next line
                    for chars in lines:
                        text += ("\n" if text else "") + "".join(z for z, _ in chars)
                        boxes += ([None] if boxes else []) + [q for _, q in chars]
                    rows.append((text, boxes))
                for l in self.ink.get(i, []):
                    if l.get("text"):
                        t = _typed(l["text"])
                        x0, y0, x1, y1 = l["bbox"]
                        step = (x1 - x0) / max(len(t), 1)
                        rows.append((t, [(x0 + k * step, y0, x0 + (k + 1) * step, y1) for k in range(len(t))], True))
                for a in page.annots(types=[t for t in range(28) if t not in (fitz.PDF_ANNOT_LINK, fitz.PDF_ANNOT_POPUP, fitz.PDF_ANNOT_FREE_TEXT, fitz.PDF_ANNOT_WIDGET)]):
                    note = a.info.get("content") or ""              # not on the page: its icon stands for it
                    if note and any(rx.search(note) for _, rx in pats):
                        rows.append((note, [tuple(self._shown(page, a.rect))] * len(note), True))
                hits = []
                for row in rows:
                    text, boxes, shown = row[0], row[1], len(row) > 2
                    for kind, rx in pats:
                        for m in rx.finditer(text):
                            if kind == "card" and not _luhn(m.group()):
                                continue
                            a, e = m.span()
                            if kind == "phone" and re.search(r"(?:C\.?\s?F\.?|P\.?\s?IVA|partita\s+iva|codice\s+fiscale)(?:\s*n\.?)?\s*[:/]?\s*(?:IT)?$", text[:a], re.I):
                                continue                        # the tax number of a firm
                            if kind in ("phone", "card") and "\n" in m.group() and (a == 0 or text[a - 1] == "\n") and (e == len(text) or text[e] == "\n"):
                                continue                        # a column of numbers
                            for q in re.finditer(r"[^\n]+", m.group()):         # a box for each line it is on
                                bs = boxes[a + q.start():a + q.end()]        # plain numbers: fitz.Rect is slow by the thousand
                                r = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
                                if r[2] <= r[0] or r[3] <= r[1]:
                                    continue
                                if not shown:
                                    r = tuple(self._shown(page, fitz.Rect(r)))
                                hits.append({"page": i, "bbox": list(r), "text": q.group(), "kind": kind,
                                             "label": SENSITIVE[kind][0] if kind in SENSITIVE else "Testo"})
                # a match inside a longer one (a "phone number" inside an IBAN) is the same data
                # (compared only with the kept ones on the same height: a page can have hundreds)
                kept, rows_kept = [], {}
                for h in sorted(hits, key=lambda h: -len(h["text"])):
                    b = h["bbox"]
                    area = (b[2] - b[0]) * (b[3] - b[1])
                    bands = range(int(b[1] // 24), int(b[3] // 24) + 1)          # (many for a text on its side)
                    near = [o for k in bands for o in rows_kept.get(k, ())]
                    if not any(max(0, min(b[2], o[2]) - max(b[0], o[0])) * max(0, min(b[3], o[3]) - max(b[1], o[1])) > area * 0.6
                               for o in near):
                        kept.append(h)
                        for k in bands:
                            rows_kept.setdefault(k, []).append(b)
                out.extend(sorted(kept, key=lambda h: (h["bbox"][1], h["bbox"][0])))
            return out

    def _black_comments(self, page, rects):
        """The fields, stamps and comments under the black boxes: what they show becomes part of
        the page, to be removed with it; the notes go. Otherwise they stay on top, readable."""
        shown, gone = [], []
        for a in list(page.widgets()) + list(page.annots()):
            r = fitz.Rect(a.rect) * page.rotation_matrix
            covered = max((abs(r & b) for b in rects if (r & b).is_valid), default=0)
            kind = "Widget" if isinstance(a, fitz.Widget) else a.type[1]
            if covered < 1 or kind in ("Link", "Popup", "Redact"):
                continue
            if kind in ("Widget", "FreeText", "Stamp"):
                shown.append(a.xref)
            elif covered > abs(r) * 0.3:
                gone.append(a.xref)
            elif kind in ("Highlight", "Underline", "StrikeOut", "Squiggly") and a.info.get("content"):
                PG.rewrite(a, "")                   # often the words it marks
        if gone:
            PG.drop(page, gone)
        if shown:
            try:
                PG.bake(page, shown)
            except Exception:
                PG.drop(page, shown)                # nothing readable may be left
        return PG.again(page) if shown or gone else page

    def redact(self, areas, metadata=False):
        """Black out areas for good: the text under them is removed (not just covered),
        the pixels of scans are blacked out. areas: [{page, bbox}]."""
        from .document import _redact, clear_text
        with self.lock:
            by_page = {}
            for a in areas:
                by_page.setdefault(int(a["page"]), []).append(fitz.Rect(a["bbox"]))
            if not by_page and not metadata:
                return self.info()
            if len(by_page) == 1 and not metadata:
                self._checkpoint(next(iter(by_page)))
            else:
                self._checkpoint()
            for i, rects in by_page.items():
                page = self._black_comments(self.doc[i], rects)
                clear_text(page, rects)
                for r in rects:
                    page.add_redact_annot(self._text_rect(page, fitz.Rect(r.x0 - 1, r.y0 - 1, r.x1 + 1, r.y1 + 1)),
                                          fill=(0, 0, 0))
                _redact(page, keep_links=False, images=fitz.PDF_REDACT_IMAGE_PIXELS,
                                      graphics=fitz.PDF_REDACT_LINE_ART_NONE,
                                      text=fitz.PDF_REDACT_TEXT_NONE)
                # what was read on the page under the black boxes is gone too
                lines = self.ink.get(i, [])
                keep = []
                for l in lines:
                    b = fitz.Rect(l["bbox"])
                    if any(abs(b & r) > abs(b) * 0.3 for r in rects):
                        self.ignored.setdefault(i, []).append(list(b))
                        continue
                    keep.append(l)
                if len(keep) != len(lines):
                    self.ink[i] = keep
                    try:
                        self._relearn(i)
                    except Exception:
                        pass
                self._touch(i)
            if metadata:
                self.doc.set_metadata({})
                try:
                    self.doc.del_xml_metadata()
                except Exception:
                    pass
            return {**self.info(), "redacted": sum(len(v) for v in by_page.values())}

    # ================================================================== headers, numbers, watermark
    def stamp_pages(self, spec):
        """Header / footer with variables ({n} {N} {data} {file}) and a watermark."""
        from .document import _append_words, _write_upright
        with self.lock:
            n = len(self.doc)
            pages = parse_pages(spec.get("pages", ""), n)
            start = int(spec.get("start", 1))
            size = float(spec.get("size") or 10)
            color = _hex(spec.get("color") or "#333333", (0.2, 0.2, 0.2))
            align = spec.get("align", "center")
            margin = float(spec.get("margin") or 24)
            font = fitz.Font("helv")
            today = datetime.date.today().strftime("%d/%m/%Y")
            fname = os.path.splitext(os.path.basename(self.path or self.title or "Documento.pdf"))[0]
            wm = (spec.get("watermark") or "").strip()
            bates0 = int(spec.get("bates_start", 1))          # Bates numbering: PREFIX000001...
            digits = max(1, min(int(spec.get("bates_digits") or 6), 12))
            if not (spec.get("header") or "").strip() and not (spec.get("footer") or "").strip() and not wm:
                raise RuntimeError("Scrivi un'intestazione, un piè di pagina o una filigrana.")
            self._checkpoint()
            for k, i in enumerate(pages):
                page = self.doc[i]
                R = page.rect

                def fill(t):
                    bates = f"{spec.get('bates_prefix') or ''}{str(bates0 + k).zfill(digits)}"
                    return (t.replace("{n}", str(start + k)).replace("{N}", str(start + len(pages) - 1))
                            .replace("{data}", today).replace("{file}", fname).replace("{bates}", bates))
                for key, y in (("header", R.y0 + margin), ("footer", R.y1 - margin + size * 0.8)):
                    t = fill((spec.get(key) or "").strip())
                    if not t:
                        continue
                    # too long for the page: a little smaller, then on more lines
                    room, long = max(R.width - 2 * margin, 40), lambda t, z: font.text_length(t, fontsize=z)       # noqa: E731
                    z = min(size, max(size * room / long(t, size), size * 0.8), *[size * room / max(long(w, size), 0.1) for w in t.split()])
                    rows = [""]
                    for w in t.split(" "):
                        if rows[-1] and long(f"{rows[-1]} {w}", z) > room + 0.1:
                            rows.append(w)
                        else:
                            rows[-1] = f"{rows[-1]} {w}" if rows[-1] else w
                    # large letters near the edge stay on the paper
                    y = max(y, R.y0 + z * 0.95 + 1) if key == "header" else min(y, R.y1 - z * 0.25 - 1) - (len(rows) - 1) * z * 1.2
                    for row in rows:
                        w = long(row, z)
                        x = {"left": R.x0 + margin, "right": R.x1 - margin - w}.get(align, (R.x0 + R.x1 - w) / 2)
                        tw = fitz.TextWriter(page.rect, color=color)
                        _append_words(tw, (x, y), row, font, z)
                        _write_upright(page, tw)
                        y += z * 1.2
                if wm:
                    wsize = float(spec.get("wm_size") or max(36, min(R.width, R.height) / max(len(wm), 4) * 1.4))
                    wcol = _hex(spec.get("wm_color") or "#c0392b", (0.75, 0.2, 0.2))
                    angle = float(spec.get("wm_angle", 45))
                    a, b = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
                    long = font.text_length(wm, fontsize=1)
                    if not spec.get("wm_size"):                       # a long text is smaller, to stay in the page
                        wsize = min(wsize, 0.94 * R.width / (long * a + b), 0.94 * R.height / (long * b + a))
                    w = long * wsize
                    c = fitz.Point((R.x0 + R.x1) / 2, (R.y0 + R.y1) / 2)
                    tw = fitz.TextWriter(page.rect, color=wcol)
                    _append_words(tw, (c.x - w / 2, c.y + wsize * 0.35), wm, font, wsize)
                    rot = fitz.Matrix(1, 0, 0, 1, -c.x, -c.y) * fitz.Matrix(angle) * fitz.Matrix(1, 0, 0, 1, c.x, c.y)       # upwards, left to right
                    _write_upright(page, tw, opacity=float(spec.get("wm_opacity") or 0.18), pre=rot)
                self._touch(i)
            return {**self.info(), "stamped": len(pages)}

    # ================================================================== comparing
    def compare_with(self, path, progress=None):
        """What changed between this document and another version of it: per page, the
        boxes (on this document) of what differs, and the text added / removed."""
        with self.lock:
            other = open_pdf(path)
            if other.needs_pass:
                raise RuntimeError("Il PDF da confrontare è protetto da password.")
            pages, last = [], 0
            pairs = self._pair_pages(other)
            for k, (i, j) in enumerate(pairs):
                if progress:
                    progress(k, len(pairs))
                if i is None:                       # shown where it would be
                    pages.append({"page": last, "otherPage": j, "status": "added", "boxes": [], "added": [_page_text(other[j])[:200]], "removed": []})
                elif j is None:
                    pages.append({"page": i, "status": "removed", "boxes": [list(self.doc[i].rect)],
                                  "added": [], "removed": [_page_text(self.doc[i])[:200]]})
                else:
                    pages.append(self._compare_page(i, other[j]))
                last = last if i is None else i
            n = max(len(self.doc), len(other))
            changed = [p for p in pages if p["status"] != "same"]
            return {"pages": pages, "changed": len(changed), "total": n,
                    "other": os.path.basename(path)}

    def _pair_pages(self, other):
        """Which page of the other version is each page: [(page or None, page of the other or
        None)]. A page added or taken away does not make all the following ones different."""
        from collections import Counter
        mine = [[w for w, _ in self._page_words(i, p)] for i, p in enumerate(self.doc)]
        theirs = [_plain(p.get_text()).split() for p in other]
        thumbs = {}

        def thumb(doc, k):
            if (doc is other, k) not in thumbs:
                page = doc[k]
                thumbs[doc is other, k] = _gray_pix(page, 40 / max(page.rect.width, 1), (56, 40))
            return thumbs[doc is other, k]

        def alike(i, j):
            a, b = Counter(mine[i]), Counter(theirs[j])
            if sum(a.values()) >= 5 or sum(b.values()) >= 5:
                return 2 * sum((a & b).values()) / (sum(a.values()) + sum(b.values()))
            return max(0.0, 1 - np.abs(thumb(self.doc, i).astype(float) - thumb(other, j)).mean() / 12)
        name = lambda doc, k, words: " ".join(words) if len(words) >= 5 else thumb(doc, k).astype(np.uint8).tobytes()
        a = [name(self.doc, i, w) for i, w in enumerate(mine)]
        b = [name(other, j, w) for j, w in enumerate(theirs)]
        out = []
        for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            n, m = a1 - a0, b1 - b0
            pairs = []
            if op == "equal":
                pairs = [(k, k) for k in range(n)]
            elif n and m and n * m <= 10000:         # the same page with something changed
                best = [[0.0] * (m + 1) for _ in range(n + 1)]
                like = [[alike(a0 + x, b0 + y) for y in range(m)] for x in range(n)]
                for x in range(n - 1, -1, -1):
                    for y in range(m - 1, -1, -1):
                        best[x][y] = max(best[x + 1][y], best[x][y + 1], best[x + 1][y + 1] + like[x][y] if like[x][y] > 0.3 else 0)
                x = y = 0
                while x < n and y < m:
                    if like[x][y] > 0.3 and best[x][y] == best[x + 1][y + 1] + like[x][y]:
                        pairs.append((x, y))
                        x, y = x + 1, y + 1
                    elif best[x][y] == best[x + 1][y]:
                        x += 1
                    else:
                        y += 1
            x = y = 0
            for p, q in pairs + [(n, m)]:            # what is left between them: a page written anew, or added, or taken away
                while x < p or y < q:
                    out.append((a0 + x if x < p else None, b0 + y if y < q else None))
                    x, y = min(x + 1, p), min(y + 1, q)
                if p < n and q < m:
                    out.append((a0 + p, b0 + q))
                x, y = p + 1, q + 1
        return out

    def _compare_page(self, i, opage):
        page = self.doc[i]
        wa = self._page_words(i, page)
        wb = [(_plain(w[4]), self._shown(opage, fitz.Rect(w[:4]))) for w in opage.get_text("words")]
        if len(wa) >= 5 or len(wb) >= 5:
            # columns, tables, words written again at the end of the file: of the ways to read
            # both, the one with the fewest differences
            best = None
            for order in (lambda ws: ws, _as_seen, _by_rows):
                xa, xb = order(wa), order(wb)
                m = difflib.SequenceMatcher(None, [w for w, _ in xa], [w for w, _ in xb], autojunk=False)
                off = sum(a1 - a0 + b1 - b0 for op, a0, a1, b0, b1 in m.get_opcodes() if op != "equal")
                if best is None or off < best[0]:
                    best = off, xa, xb, m
                if not off:
                    break
            _, wa, wb, sm = best
            boxes, added, removed = [], [], []
            # a word found where it was is the same, whatever was read before it
            ops = [op for op in sm.get_opcodes() if op[0] != "equal"]
            still, lone = set(), {}
            for k in (k for op in ops for k in range(op[3], op[4])):
                lone.setdefault(wb[k][0], []).append(k)
            for k in (k for op in ops for k in range(op[1], op[2])):
                r = wa[k][1]
                twin = next((q for q in lone.get(wa[k][0], ()) if abs(wb[q][1].x0 - r.x0) + abs(wb[q][1].x1 - r.x1) < 4 and abs(wb[q][1].y0 + wb[q][1].y1 - r.y0 - r.y1) < 5), None)
                if twin is not None:
                    lone[wa[k][0]].remove(twin)
                    still.update((("a", k), ("b", twin)))
            # a word cut in two at the end of a line here, whole there
            for _, a0, a1, b0, b1 in ops:
                for (one, x, p0, p1), (two, y, q0, q1) in ((("a", wa, a0, a1), ("b", wb, b0, b1)), (("b", wb, b0, b1), ("a", wa, a0, a1))):
                    for k in range(p0, p1 - 1):
                        if re.search(r"[^\W\d_][-\u2010]$", x[k][0]) and x[k + 1][1].y0 > x[k][1].y0 + x[k][1].height * 0.5:
                            whole = next((q for q in range(q0, q1) if (two, q) not in still and y[q][0] in (x[k][0][:-1] + x[k + 1][0], x[k][0] + x[k + 1][0])), None)
                            if whole is not None:
                                still.update(((one, k), (one, k + 1), (two, whole)))
            marks = []
            for _, a0, a1, b0, b1 in ops:
                was = [w for k, w in enumerate(wa[a0:a1], a0) if ("a", k) not in still]
                now = [w for k, w in enumerate(wb[b0:b1], b0) if ("b", k) not in still]
                if was:
                    # one box per line (a union across lines would cover half the page);
                    # rotated text (a watermark) has a huge box: listed, not boxed
                    lines = []
                    for _, b in was:
                        if abs(b) > abs(page.rect) / 12:
                            continue
                        if lines and min(b.y1, lines[-1].y1) - max(b.y0, lines[-1].y0) > 0.5 * min(b.height, lines[-1].height):
                            lines[-1] |= b
                        else:
                            lines.append(fitz.Rect(b))
                    boxes.extend(list(r) for r in lines)
                    removed.append(" ".join(w for w, _ in was))
                elif wa and now:
                    # inserted text: mark where it goes on this page
                    near = wa[min(a0, len(wa) - 1)][1]
                    marks.append((now[0][1], [near.x0 - 2, near.y0, near.x0 + 2, near.y1]))
                if now:
                    added.append(" ".join(w for w, _ in now))
            # (a word put in the place of another, but written at the end of the file, is already marked)
            boxes += [q for w, q in marks if not any(w.intersects(b) and min(w.y1, b[3]) - max(w.y0, b[1]) > w.height / 2 for b in boxes)]
            if boxes or added or removed:
                return {"page": i, "status": "changed", "boxes": boxes, "added": added[:30], "removed": removed[:30]}
        # the same words, or pages without text (scans): compare the pictures
        z = 0.75
        a = _gray_pix(page, z)
        b = _gray_pix(opage, z, a.shape)
        diff = np.abs(a.astype(int) - b.astype(int)) > 60
        if len(wa) >= 5 and any(abs(p.x0 - q.x0) + abs(p.y0 - q.y0) > 1 for (_, p), (_, q) in zip(wa, wb)):
            for _, r in wa + wb:                    # the words are a little elsewhere: only what is around them
                diff[max(int(r.y0 * z) - 2, 0):int(r.y1 * z) + 3, max(int(r.x0 * z) - 2, 0):int(r.x1 * z) + 3] = False
        boxes = []
        if diff.mean() > 0.0003:
            from .writers import _components
            grow = diff.copy()
            for k in range(1, 5):
                grow[k:] |= diff[:-k]
                grow[:, k:] |= diff[:, :-k]
            for x0, y0, x1, y1, cnt in _components(grow):
                if cnt >= 6:
                    boxes.append([x0 / z, y0 / z, x1 / z, y1 / z])
        return {"page": i, "status": "changed" if boxes else "same", "boxes": boxes[:200],
                "added": [], "removed": [], "pixels": True, "look": len(wa) >= 5}

    def _page_words(self, i, page):
        words = [(_plain(w[4]), self._shown(page, fitz.Rect(w[:4]))) for w in page.get_text("words")]
        for l in self.ink.get(i, []):
            if l.get("text") and l.get("source") != "unread":
                for w in (l.get("words") or []):
                    if w.get("text"):
                        words.append((_plain(w["text"]), fitz.Rect(w["bbox"])))
        return words

    # ================================================================== optimise and protect
    def save_optimized(self, path, quality="media"):
        """A lighter copy: pictures recompressed to a resolution good for screen and print,
        duplicate objects merged, everything compressed."""
        with self.lock:
            # never compact the open document itself (see Session.save): work on a copy
            data = self.doc.tobytes()
            d = fitz.open(stream=data, filetype="pdf")
            before = len(fitz.open(stream=data, filetype="pdf").tobytes(garbage=1, deflate=True))
            dpi, q = {"alta": (220, 85), "media": (150, 75), "bassa": (110, 60)}.get(quality, (150, 75))
            try:
                d.rewrite_images(dpi_threshold=dpi + 30, dpi_target=dpi, quality=q, lossy=True,
                                 lossless=True, bitonal=False, color=True, gray=True)
            except Exception:
                pass
            d.save(path, garbage=gc(d, 4), deflate=True, deflate_images=True, deflate_fonts=True, clean=True,
                   use_objstms=1, **self._crypt())
            after = os.path.getsize(path)
            return {"before": before, "after": after, "path": path, "protected": bool(self._crypt())}

    def save_protected(self, path, user_pw="", owner_pw="", allow_print=True, allow_copy=False, allow_edit=False):
        """A copy with a password to open it and/or limits on printing, copying, editing."""
        with self.lock:
            if not user_pw and not owner_pw:
                raise RuntimeError("Scrivi almeno una password.")
            if max(len(user_pw), len(owner_pw)) > 40:
                raise RuntimeError("La password può avere al massimo 40 caratteri.")
            # without an owner password the limits must still hold for whoever opens the file
            owner = owner_pw or secrets.token_hex(16)
            perm = fitz.PDF_PERM_ACCESSIBILITY
            if allow_print:
                perm |= fitz.PDF_PERM_PRINT | fitz.PDF_PERM_PRINT_HQ
            if allow_copy:
                perm |= fitz.PDF_PERM_COPY
            if allow_edit:
                perm |= fitz.PDF_PERM_MODIFY | fitz.PDF_PERM_ANNOTATE | fitz.PDF_PERM_FORM | fitz.PDF_PERM_ASSEMBLE
            copy = fitz.open(stream=self.doc.tobytes(), filetype="pdf")       # the open document stays as it is
            copy.save(path, garbage=gc(copy, 3), deflate=True, encryption=fitz.PDF_ENCRYPT_AES_256,
                          owner_pw=owner, user_pw=user_pw or "", permissions=perm)
            return {"path": path}


def _luhn(s):
    d = [int(c) for c in s if c.isdigit()]
    if len(d) < 13:
        return False
    tot = 0
    for k, v in enumerate(reversed(d)):
        if k % 2:
            v *= 2
            v -= 9 if v > 9 else 0
        tot += v
    return tot % 10 == 0


_TWINS = str.maketrans({"\ufb00": "ff", "\ufb01": "fi", "\ufb02": "fl", "\ufb03": "ffi", "\ufb04": "ffl", "\xad": "-", "\u2010": "-", "\u2011": "-", "\xa0": " "})


def _plain(text):
    """The letters as they are typed: a program may write "fi" as one sign, another as two."""
    return text.translate(_TWINS)


def _typed(text):
    """The same, with the apostrophe of the keyboard."""
    return _plain(text).replace("\u2019", "'")


def _lines_in_order(blocks):
    """The lines of a page (get_text "rawdict") as lists of (letter, box), each paragraph with its
    lines from the top down: a line written again is at the end of the page, not where it is seen."""
    flat, out = [], []
    for n, b in enumerate(blocks):
        own = []
        for l in b.get("lines", []):
            high = lambda s, c: (c["bbox"][0], max(c["bbox"][1], c["origin"][1] - s["size"] * 0.85), c["bbox"][2], min(c["bbox"][3], c["origin"][1] + s["size"] * 0.27)) \
                if l["dir"][0] > 0.99 else c["bbox"]                    # noqa: E731,B023  (as high as the letters, not as their font)
            chars = [(z, high(s, c)) for s in l["spans"] for c in s["chars"] for z in _typed(c["c"])]
            while chars and chars[-1][0].isspace():
                chars.pop()
            if chars:
                (flat if l["dir"][0] > 0.99 else own).append(((min(q[0] for _, q in chars), min(q[1] for _, q in chars), max(q[2] for _, q in chars), max(q[3] for _, q in chars)), chars, n) if l["dir"][0] > 0.99 else chars)
        if own:
            out.append(own)
    flat = PG.by_rows(flat, lambda l: l[0], 3)
    rows = []                                           # a line may come in pieces
    for r, chars, n in flat:
        last = next((q for q in rows[:-6:-1] if abs(q[0][3] - r[3]) < 2 and -1 <= r[0] - q[0][2] < (r[3] - r[1]) * (5 if n == q[2] else 0.8)), None)
        if last:
            last[1].extend([(" ", chars[0][1])] + chars)
            last[0][2], last[0][1] = r[2], min(last[0][1], r[1])
        else:
            rows.append([list(r), list(chars), n])
    under, taken = {}, set()
    for k, (r, _, _) in enumerate(rows):
        high = r[3] - r[1]
        for j in range(k + 1, len(rows)):
            q = rows[j][0]
            if q[1] - r[3] > high * 0.8:
                break
            if q[3] - r[3] > high * 0.5 and min(q[2], r[2]) - max(q[0], r[0]) > 0 and abs(q[3] - q[1] - high) < high * 0.3:
                under[k] = j
                taken.add(j)
                break
    for k in range(len(rows)):
        if k not in taken:
            lines = [rows[k][1]]
            while k in under:
                k = under[k]
                lines.append(rows[k][1])
            out.append(lines)
    return out


def _by_rows(words):
    """[(word, box)] row after row, from side to side."""
    return PG.by_rows(words, lambda w: w[1])


def _as_seen(words):
    """[(word, box)] in the order they are read: a column after the other."""
    segs = []                                          # the words of a line, up to a wide gap
    for w, r in words:
        last = segs[-1] if segs else None
        if last and abs(last[0].y0 - r.y0) < r.height * 0.4 and -1 < r.x0 - last[0].x1 < max(r.height * 0.9, 8):
            last[0].include_rect(r)
            last[1].append((w, r))
        else:
            segs.append((fitz.Rect(r), [(w, r)]))

    def gap(group, a, b):
        """The widest empty strip across the group: (width, where)."""
        end, best = None, (0, 0)
        for s in sorted(group, key=lambda s: getattr(s[0], a)):
            if end is not None and getattr(s[0], a) - end > best[0]:
                best = getattr(s[0], a) - end, getattr(s[0], a)
            end = max(getattr(s[0], b), end if end is not None else -1e9)
        return best
    out, todo = [], [segs]
    while todo:
        group = todo.pop()
        side = gap(group, "x0", "x1")
        down = gap(group, "y0", "y1")
        if len(group) > 1 and side[0] > 8:
            todo += [[s for s in group if s[0].x0 >= side[1]], [s for s in group if s[0].x0 < side[1]]]
        elif len(group) > 1 and down[0] > 0:
            todo += [[s for s in group if s[0].y0 >= down[1]], [s for s in group if s[0].y0 < down[1]]]
        else:
            out += [w for s in PG.by_rows(group, lambda s: s[0]) for w in s[1]]
    return out


def _page_text(page):
    return " ".join(page.get_text().split())


def _gray_pix(page, zoom, shape=None):
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    a = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3].mean(axis=2)
    if shape is not None and a.shape != shape:
        a = np.asarray(Image.fromarray(a.astype(np.uint8)).resize((shape[1], shape[0])), np.float32)
    return a
