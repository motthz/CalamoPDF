"""The geometry of a page: the part of it that is seen, and pages put straight for the functions
of PyMuPDF that go wrong on pages turned or with their edges cut."""
import itertools
import gc
import os
import re

import pymupdf as fitz


def by_rows(items, box=lambda it: it, tol=4):
    """Items row after row, from side to side. box(item): its rectangle. What starts together, or
    stands on the same line with letters of another size (a small label, a big value), is a row."""
    rows = []
    for it in sorted(items, key=lambda it: (box(it)[1], box(it)[0])):
        b = box(it)
        for row in rows[:-4:-1]:
            a = box(row[0])
            if min(a[3] - a[1], b[3] - b[1]) < 3 and min(a[3], b[3]) < max(a[1], b[1]) and min(a[2], b[2]) > max(a[0], b[0]):
                continue                            # (a line drawn over some words, or under them)
            if b[1] - a[1] < tol or abs(b[1] + b[3] - a[1] - a[3]) < 3 and b[3] - b[1] > (a[3] - a[1]) * 0.5 or abs(b[3] - a[3]) < tol and a[3] - a[1] < (b[3] - b[1]) * 2.5:
                row.append(it)
                break
        else:
            rows.append([it])

    def at(row, it):
        """One under another of its row (the name of who signs, a price) comes right after it."""
        b = box(it)
        over = min((box(o)[0] for o in row if o is not it and box(o)[3] <= b[1] + 1 and min(box(o)[2], b[2]) > max(box(o)[0], b[0])), default=b[0])
        return over, b[1]
    return [it for row in rows for it in sorted(row, key=lambda it: at(row, it) if len(row) > 2 else (box(it)[0], 0))]


def write_text(tw, page, **how):
    """tw.write_text(page) on the page as it is seen: one printed by a browser begins with a scale of
    its own that is never taken back, and what a TextWriter adds came out tiny and upside down."""
    if not page.is_wrapped:
        page.wrap_contents()
    known = page.parent.xref_length()
    done = tw.write_text(page, **how)
    for f in page.get_fonts() if page.parent.xref_length() > known else ():
        if f[0] >= known and f[2] == "Type0":
            far_signs(page.parent, f[0])
    return done


def far_signs(doc, font):
    """The table that says which letters the signs of a font just added are: MuPDF writes the ones beyond the
    first 65536 (\U0001d454, the pictures of the faces) with five digits, and they were copied and found as others."""
    kind, to = doc.xref_get_key(font, "ToUnicode")
    if kind != "xref":
        return
    x = int(to.split()[0])
    table = doc.xref_stream(x) or b""
    pair = lambda n: "<" + chr(n).encode("utf-16-be").hex() + ">"             # noqa: E731

    def run(m):
        a, b, n = (int(v, 16) for v in m.groups())
        if b == a:
            return f"<{a:04x}> <{b:04x}> {pair(n)}".encode()
        return f"<{a:04x}> <{b:04x}> [{' '.join(pair(n + k) for k in range(b - a + 1))}]".encode()
    new = re.sub(rb"<([0-9a-fA-F]{4})> <([0-9a-fA-F]{4})> <([0-9a-fA-F]{5,6})>", run, table)
    new = re.sub(rb"<([0-9a-fA-F]{4})> <([0-9a-fA-F]{5,6})>", lambda m: f"<{m[1].decode()}> {pair(int(m[2], 16))}".encode(), new)
    if new != table:
        doc.update_stream(x, new)


def again(page):
    """The page read again from the document. PyMuPDF refuses if something not yet thrown away
    (a deleted field) still holds it."""
    doc, n = page.parent, page.number
    try:
        return doc.reload_page(page)
    except AssertionError:
        gc.collect()
        return doc.load_page(n)


def let_go():
    """Throw away what nobody uses any more, with the pages it holds."""
    gc.collect()


def shown_box(page, r=None):
    """The part of the page that is seen (or r, in the coordinates of page.cropbox) as the file
    writes it: PyMuPDF counts from the top of the MediaBox, which may not start at 0."""
    mb, cb = page.mediabox, r if r is not None else page.cropbox
    return fitz.Rect(max(cb.x0, mb.x0), max(mb.y1 - cb.y1, mb.y0), min(cb.x1, mb.x1), min(mb.y1 - cb.y0, mb.y1))


def set_box(page, key, r):
    """Write a box of the page (in the file's own coordinates). Returns the page read again."""
    doc = page.parent
    doc.xref_set_key(page.xref, key, "[%s]" % " ".join(f"{v:.3f}".rstrip("0").rstrip(".") for v in r) if r is not None else "null")
    return again(page)


def straighten(page):
    """The page really turned as it is seen: no rotation left, the same picture. For copies: a
    turned page whose edges were cut loses for good what is beyond them."""
    if not page.rotation:
        return page
    box = shown_box(page)                      # (remove_rotation goes wrong on a page with its edges cut)
    page = set_box(set_box(page, "CropBox", box), "MediaBox", box)
    page.remove_rotation()
    return set_box(page, "CropBox", page.mediabox)


THEIRS = "CalamoKeep"            # on the redaction marks that were already in the file


def settle(doc):
    """Small things some programs leave out, that make PyMuPDF go wrong when a page is changed
    or copied: fonts kept in the page tree and not in the page (what is written on the page hid
    them, and its text became unreadable), comments and links written inside the page and not as
    objects of their own (they got lost), sizes in units of their own, edges beyond the sheet.
    Returns doc."""
    from pymupdf import mupdf
    pdf = fitz._as_pdf_document(doc)
    res, annots = fitz.PDF_NAME("Resources"), fitz.PDF_NAME("Annots")
    for i in range(len(doc)):
        try:
            page = mupdf.pdf_lookup_page_obj(pdf, i)
            above = mupdf.pdf_dict_get_inheritable(page, res)
            if mupdf.pdf_is_dict(above) and not mupdf.pdf_is_dict(mupdf.pdf_dict_get(page, res)):
                mupdf.pdf_dict_put(page, res, mupdf.pdf_deep_copy_obj(above))
            those = mupdf.pdf_dict_get(page, annots)
            for k in range(mupdf.pdf_array_len(those)):
                one = mupdf.pdf_array_get(those, k)
                if mupdf.pdf_is_dict(one) and not mupdf.pdf_is_indirect(one):
                    mupdf.pdf_array_put(those, k, mupdf.pdf_add_object(pdf, one))
                # the marks "to be blacked out" of another program wait for who made them: any
                # change to the text of the page would carry them out
                if mupdf.pdf_to_name(mupdf.pdf_dict_get(mupdf.pdf_array_get(those, k), fitz.PDF_NAME("Subtype"))) == "Redact":
                    mupdf.pdf_dict_put_bool(mupdf.pdf_array_get(those, k), mupdf.pdf_new_name(THEIRS), 1)
            # a cut wider than the sheet itself: what is written on the page would land beside its place
            cut = mupdf.pdf_dict_get_inheritable(page, fitz.PDF_NAME("CropBox"))
            if mupdf.pdf_is_array(cut):
                cut, all_ = mupdf.pdf_to_rect(cut), mupdf.pdf_to_rect(mupdf.pdf_dict_get_inheritable(page, fitz.PDF_NAME("MediaBox")))
                cut, all_ = fitz.Rect(cut.x0, cut.y0, cut.x1, cut.y1), fitz.Rect(all_.x0, all_.y0, all_.x1, all_.y1)
                seen = cut & all_
                if not all_.contains(cut) and seen.width > 1 and seen.height > 1:
                    mupdf.pdf_dict_put_rect(page, fitz.PDF_NAME("CropBox"), mupdf.FzRect(*seen))
            # a sheet measured in larger units (a drawing of a machine, of a building)
            unit = mupdf.pdf_dict_get_real(page, fitz.PDF_NAME("UserUnit"))
            if unit and abs(unit - 1) > 1e-6:
                r = doc[i].rect
                resize(doc, i, r.width, r.height)
        except Exception:                           # a damaged page: as it is
            pass
    return doc


_pair = re.compile(r"(-?[\d.]+)\s+(-?[\d.]+)")


def _above(doc, x, key):
    """A property a page or a field may have from what is above it: (kind, value)."""
    for _ in range(50):
        got = doc.xref_get_key(x, key)
        if got[0] != "null":
            return got
        up = doc.xref_get_key(x, "Parent")
        if up[0] != "xref":
            break
        x = int(up[1].split()[0])
    return "null", "null"


def resize(doc, i, w, h):
    """Page i of the document on a sheet of w x h (as it is seen): the content smaller or larger
    to fit, in the middle, and with it its comments, fields and links, that stay what they are."""
    page = doc[i]
    c = shown_box(page)
    if page.rotation % 180:
        w, h = h, w
    k = min(w / c.width, h / c.height)
    tx, ty = (w - c.width * k) / 2 - c.x0 * k, (h - c.height * k) / 2 - c.y0 * k
    num = lambda v: f"{v:.4f}".rstrip("0").rstrip(".")
    points = lambda t: _pair.sub(lambda m: f"{num(float(m[1]) * k + tx)} {num(float(m[2]) * k + ty)}", t)
    sizes = lambda t: re.sub(r"-?[\d.]+", lambda m: num(float(m[0]) * k), t)
    here = page.xref
    # the content becomes a picture made of its own drawings, placed on the sheet
    kind, res = _above(doc, here, "Resources")
    form, data = doc.get_new_xref(), page.read_contents()
    box = " ".join(num(v) for v in c)
    doc.update_object(form, f"<</Type/XObject/Subtype/Form/BBox[{box}]/Resources {res if kind != 'null' else '<<>>'}>>")
    doc.update_stream(form, data)
    body = doc.get_new_xref()
    doc.update_object(body, "<<>>")
    doc.update_stream(body, f"q {num(k)} 0 0 {num(k)} {num(tx)} {num(ty)} cm /Pagina Do Q".encode())
    doc.xref_set_key(here, "Rotate", str(page.rotation))
    doc.xref_set_key(here, "Resources", f"<</XObject<</Pagina {form} 0 R>>>>")
    doc.xref_set_key(here, "Contents", f"{body} 0 R")
    doc.xref_set_key(here, "MediaBox", f"[0 0 {num(w)} {num(h)}]")
    for key in ("CropBox", "BleedBox", "TrimBox", "ArtBox", "UserUnit"):
        if _above(doc, here, key)[0] != "null":
            doc.xref_set_key(here, key, "null" if key != "CropBox" else f"[0 0 {num(w)} {num(h)}]")
    val = doc.xref_get_key(here, "Annots")
    annots = doc.xref_object(int(val[1].split()[0])) if val[0] == "xref" else val[1]
    form_da = doc.xref_get_key(doc.pdf_catalog(), "AcroForm")
    if form_da[0] == "xref":
        form_da = doc.xref_get_key(int(form_da[1].split()[0]), "DA")
    elif form_da[0] != "null":
        form_da = doc.xref_get_key(doc.pdf_catalog(), "AcroForm/DA")
    for x in (int(v) for v in re.findall(r"(\d+) 0 R", annots)):
        for key, how in (("Rect", points), ("QuadPoints", points), ("Vertices", points), ("L", points), ("CL", points), ("InkList", points),
                         ("RD", sizes), ("BS/W", sizes)):
            kind, val = doc.xref_get_key(x, key)
            if kind == "xref":
                kind, val = "array", doc.xref_object(int(val.split()[0]), compressed=True)
            if kind != "null":
                doc.xref_set_key(x, key, how(val))
        kind, da = _above(doc, x, "DA")
        if kind == "null" and doc.xref_get_key(x, "Subtype")[1] == "/Widget":
            kind, da = form_da
        if kind == "string":                        # the size of what is written in it (0: as it fits)
            doc.xref_set_key(x, "DA", fitz.get_pdf_str(re.sub(r"([\d.]+)(?=\s+Tf\b)", lambda m: num(float(m[1]) * k), da)))
    # the links and bookmarks that lead to a point of the page
    to = re.compile(rf"(\[\s*{here} 0 R\s*/)(XYZ|FitH|FitV|FitBH|FitBV|FitR)([^\[\]]*)\]")

    def moved(m):
        v = m[3].split()
        for n in range(len(v)):
            if re.fullmatch(r"-?[\d.]+", v[n]) and not (m[2] == "XYZ" and n == 2):
                across = n == 0 and m[2] in ("XYZ", "FitV", "FitBV") or n in (0, 2) and m[2] == "FitR"
                v[n] = num(float(v[n]) * k + (tx if across else ty))
        return f"{m[1]}{m[2]} {' '.join(v)}]"
    for x in range(1, doc.xref_length()):
        try:
            text = doc.xref_object(x, compressed=True, ascii=True)
        except Exception:
            continue
        if f"{here} 0 R" in text and to.search(text) and not doc.xref_is_stream(x):
            doc.update_object(x, to.sub(moved, text))
    again(page)


def insert(out, src, from_page=-1, to_page=-1, **kw):
    """out.insert_pdf(src), leaving src as it was: PyMuPDF empties the list of the fields of the
    document it copies from (and takes from its fields their page), so the second copy of a page
    has no fields, and the form of the open document would be lost when it is saved."""
    kept, cat = [], src.pdf_catalog() if src.is_form_pdf else 0
    kind, val = src.xref_get_key(cat, "AcroForm") if cat else ("null", "")
    if kind == "xref":
        kept = [(int(val.split()[0]), k) for k in ("Fields", "CO")]
    if cat:
        for i in range(max(from_page, 0), (to_page if to_page >= 0 else len(src) - 1) + 1):
            kept += [(a[0], "P") for a in src[i].annot_xrefs() if a[1] == fitz.PDF_ANNOT_WIDGET]
    kept = [(x, k, src.xref_get_key(x, k)) for x, k in kept]
    first = out.xref_length()
    try:
        out.insert_pdf(src, from_page=from_page, to_page=to_page, **kw)
        _layers(src, out, first)
    finally:
        for x, k, (kind, val) in kept:
            if src.xref_get_key(x, k) != (kind, val):
                src.xref_set_key(x, k, val if kind != "null" else "null")


def _layers(src, out, first):
    """Copied pages take their layers with them but not the list that says which are switched
    off: what was hidden would show. first: where the new objects of out begin."""
    theirs = src.get_ocgs()
    if not theirs:
        return
    known, new, off = out.get_ocgs(), [], []
    left = sorted(theirs.items())
    for x in range(first, out.xref_length()):
        if x in known or out.xref_get_key(x, "Type") != ("name", "/OCG"):
            continue
        name = out.xref_get_key(x, "Name")
        same = next((t for t in left if src.xref_get_key(t[0], "Name") == name), None)
        if same:
            left.remove(same)
        new.append(x)
        if same and not same[1]["on"]:
            off.append(x)
    if not new:
        return
    holder, path = out.pdf_catalog(), []
    for key in ("OCProperties", "D"):                 # either may be an object of its own
        path.append(key)
        kind, val = out.xref_get_key(holder, "/".join(path))
        if kind == "xref":
            holder, path = int(val.split()[0]), []
        elif kind != "dict":
            out.xref_set_key(holder, "/".join(path), "<<>>")
        if key == "OCProperties":
            _append(out, holder, "/".join(path + ["OCGs"]), new)
    _append(out, holder, "/".join(path + ["Order"]), new)
    _append(out, holder, "/".join(path + ["OFF"]), off)


def _append(doc, x, key, refs):
    if not refs:
        return
    kind, val = doc.xref_get_key(x, key)
    if kind == "xref":
        val = doc.xref_object(int(val.split()[0]))
    inside = val.strip()[1:-1] if kind in ("array", "xref") else ""
    doc.xref_set_key(x, key, "[" + inside + " " + " ".join(f"{r} 0 R" for r in refs) + "]")


def bake(page, xrefs):
    """Draw some comments, stamps or fields (by xref) into the page, as they look, and forget
    them."""
    one = fitz.open()
    insert(one, page.parent, from_page=page.number, to_page=page.number, annots=True, links=False, widgets=True)
    # (the copy lists them in another order)
    what = lambda doc, a: (a[1], doc.xref_get_key(a[0], "Rect"), doc.xref_get_key(a[0], "Contents"), doc.xref_get_key(a[0], "V"))      # noqa: E731
    left = [what(page.parent, a) for a in page.annot_xrefs() if a[0] in xrefs]
    keep = []
    for a in one[0].annot_xrefs():
        if what(one, a) in left:
            left.remove(what(one, a))
            keep.append(a[0])
    if left:
        raise RuntimeError("annotations not copied")
    one.xref_set_key(one[0].xref, "Annots", "[" + " ".join(f"{x} 0 R" for x in keep) + "]")
    one.xref_set_key(one[0].xref, "Contents", "null")
    one = fitz.open(stream=one.tobytes(), filetype="pdf")
    one.bake()
    box, turn = page.rect, page.rotation
    p = straighten(one[0])
    drop(page, xrefs)
    from .document import _unrot
    if p.read_contents().strip():
        page.show_pdf_page(_unrot(page, box), one, 0, clip=p.rect, rotate=turn, keep_proportion=False)


def drop(page, xrefs):
    """Take comments and fields off a page, by xref."""
    for w in [w for w in page.widgets() if w.xref in xrefs]:
        page.delete_widget(w)
    for a in [a for a in page.annots() if a.xref in xrefs]:
        page.delete_annot(a)
    _prune_fields(page.parent)


def rewrite(annot, text):
    """Other words in a comment: also in its formatted copy, that some readers show instead."""
    doc = annot.parent.parent
    annot.set_info(content=text)
    if not text:                                       # (set_info leaves what was there)
        doc.xref_set_key(annot.xref, "Contents", "()")
    if doc.xref_get_key(annot.xref, "RC")[0] != "null":
        doc.xref_set_key(annot.xref, "RC", "null")
    annot.update()
    if annot.type[1] != "FreeText":
        return
    page, first = annot.parent, fitz.Rect(annot.rect)
    solid = lambda t: len("".join(t.split()))          # noqa: E731
    fits = lambda: (solid(annot.get_text()) >= solid(text) and all(            # noqa: E731
        l["bbox"][3] <= annot.rect.y1 + 1 for b in annot.get_text("dict")["blocks"] for l in b.get("lines", [])))
    if fits() or page.rotation:
        return
    for _ in range(40):                                 # a box too low for it: it goes further down
        r = annot.rect
        if r.y1 + 8 > page.rect.y1:
            break
        annot.set_rect(fitz.Rect(first.x0, first.y0, first.x1, r.y1 + 8))
        annot.update()
        if fits():
            return
    if solid(annot.get_text()) < solid(text) and annot.rect.y1 + 8 <= page.rect.y1:      # it was not the height
        annot.set_rect(first)
        annot.update()


def place(page, xref):
    """The box of a comment on the screen, as the file says it (the icon of a note is drawn
    upright, so a little beside it, on a turned page)."""
    v = [float(n) for n in re.findall(r"-?\d*\.?\d+", page.parent.xref_get_key(xref, "Rect")[1])]
    return (fitz.Rect(v[:4]) * ctm(page)).normalize()


def shift(page, xrefs, dx, dy):
    """Move comments and fields as they are, look included, by so much on the screen."""
    carry(page, xrefs, fitz.Matrix(1, 0, 0, 1, dx, dy))


def carry(page, xrefs, to):
    """The same with any matrix of the screen (without turning): moved, wider, higher."""
    doc, m = page.parent, ctm(page)
    m = m * to * ~m

    def move(x, key):
        t, val = doc.xref_get_key(x, key)
        if t == "xref":
            val = doc.xref_object(int(val.split()[0]), compressed=True)
        elif t != "array":
            return
        v = [float(n) for n in re.findall(r"-?\d*\.?\d+", val)]         # x and y in turn, whatever the nesting
        new = [fitz.Point(v[i], v[i + 1]) * m for i in range(0, len(v) - 1, 2)]
        if key == "Rect":
            r = fitz.Rect(new[0], new[1]).normalize()
            new = [r.tl, r.br]
        k = iter([c for p in new for c in p])
        doc.xref_set_key(x, key, re.sub(r"-?\d*\.?\d+", lambda n: f"{next(k, 0):.4f}", val))

    for x in xrefs:
        for key in ("Rect", "QuadPoints", "Vertices", "L", "CL", "InkList"):
            move(x, key)
        t, val = doc.xref_get_key(x, "Popup")
        if t == "xref":
            move(int(val.split()[0]), "Rect")


def mend(doc):
    """(document, pages left out) - a damaged file whose list of pages names some that are not
    there cannot be changed or saved: the pages that can be read, in a new document."""
    bad = []
    for i in range(len(doc)):
        try:
            if doc.xref_get_key(doc[i].xref, "Type") != ("name", "/Page"):
                raise ValueError("no page")
            cut = [x for x in doc[i].get_contents() if x >= doc.xref_length() or not doc.xref_is_stream(x)]
            if cut:                                   # the end of the page is missing: what is left of it
                doc.xref_set_key(doc[i].xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in doc[i].get_contents() if x not in cut) + "]")
            doc[i].get_pixmap(matrix=fitz.Matrix(0.1, 0.1))
        except Exception:
            bad.append(i)
    if not bad:
        return doc, []
    out, good = fitz.open(), []
    for i in range(len(doc)):
        if i not in bad:
            try:
                insert(out, doc, from_page=i, to_page=i, annots=True, links=True, join_duplicates=True)
                good.append(i)
            except Exception:
                bad.append(i)
    if not good:
        raise RuntimeError("Nessuna pagina leggibile in questo file.")
    try:
        carry_document(doc, out, pages=good)
    except Exception:
        pass
    try:
        toc = sub_toc(read_toc(doc), good, all_=True)
        if toc:
            write_toc(out, toc)
        out.set_metadata({k: v for k, v in doc.metadata.items() if k in ("title", "author", "subject", "keywords") and v})
    except Exception:
        pass
    return out, sorted(bad)


def drawings(page):
    """page.get_drawings() of what is on the page itself, not of its comments, stamps and fields
    (they come in the same list, at the end)."""
    out = page.get_drawings()
    if not out or (page.first_annot is None and page.first_widget is None):
        return out
    one = fitz.open()
    insert(one, page.parent, from_page=page.number, to_page=page.number, annots=False, links=False, widgets=False)
    return out[:len(one[0].get_drawings())]


def seen(page, all_=False):
    """The same as drawings(), each coloured shape only as large as it is seen: some programs draw a
    border as a big box behind a narrow opening (its clip). all_: with those of comments and fields."""
    key = state(page)                               # (asked many times for the same page)
    if key is None:
        return _seen(page, all_)
    if key not in _SEEN:
        while len(_SEEN) > 1:
            _SEEN.pop(next(iter(_SEEN)), None)
        _SEEN[key] = _seen(page, all_)              # (without comments and fields the two are the same)
    return [dict(d) for d in _SEEN.get(key) or _seen(page, all_)]


_SEEN = {}


def _thin_side(r, whole, paths):
    """The side of a box with round corners, seen through an opening that is as wide as the bend at its ends:
    only as thick as between the two long straight lines of the opening."""
    up, flat = r.width < 10 and r.height > 30, r.height < 10 and r.width > 30
    if not up and not flat:
        return r
    r = fitz.Rect(r)
    for it in (it for p in paths if any(i[0] == "c" for i in p) for it in p if it[0] == "l"):
        a, b = it[1], it[2]
        if up and abs(a.x - b.x) < 0.1 and abs(a.y - b.y) > r.height * 0.6 and r.x0 + 0.3 < a.x < r.x1 - 0.3:
            if abs(r.x0 - whole.x0) < 1:
                r.x1 = a.x
            elif abs(r.x1 - whole.x1) < 1:
                r.x0 = a.x
        elif flat and abs(a.y - b.y) < 0.1 and abs(a.x - b.x) > r.width * 0.6 and r.y0 + 0.3 < a.y < r.y1 - 0.3:
            if abs(r.y0 - whole.y0) < 1:
                r.y1 = a.y
            elif abs(r.y1 - whole.y1) < 1:
                r.y0 = a.y
    return r


def _seen(page, all_):
    out = page.get_drawings() if all_ else drawings(page)
    if not any(d.get("fill") for d in out):
        return out
    clips, k = {}, 0
    for d in page.get_drawings(extended=True):
        level = d.get("level", 0)
        clips = {n: c for n, c in clips.items() if n < level}
        if d["type"] == "clip":
            clips[level] = fitz.Rect(d["scissor"])
            clips[level].path = d.get("items") or []
        elif d["type"] != "group":
            if k >= len(out):
                break
            r = fitz.Rect(d["rect"])
            for c in clips.values():
                r &= c
            whole = out[k]["rect"]
            if d.get("fill") and "s" not in d["type"] and fitz.Rect(d["rect"]) == whole and (
                    r.width < whole.width - 1.5 or r.height < whole.height - 1.5) and r.is_valid:
                r = _thin_side(r, whole, [c.path for c in clips.values()])
                out[k] = dict(out[k], rect=r, items=[("re", fitz.Rect(r), 1)])
            k += 1
    return out


def pictures(page):
    """page.get_image_info() without the pictures repeated as a pattern (the stripes behind a cell), which it
    says are as large as all the page."""
    all_ = page.get_image_info()
    if not all_:
        return all_
    own = {(im[2], im[3]) for im in page.get_images(full=True)}
    if all((i["width"], i["height"]) in own for i in all_):
        return all_
    written = bool(re.search(rb"\sBI\s.{1,400}?\sID\s", page.read_contents(), re.S))      # (in the page itself)
    return [i for i in all_ if written or (i["width"], i["height"]) in own]


def shades(page):
    """Where the page has a colour that fades into another one, or a picture repeated as a pattern or
    written in the page itself (no drawing of get_drawings, no picture with a number): the boxes, as displayed."""
    log = [kind for kind, _ in page.get_bboxlog()]
    if "fill-image" in log:
        own = [fitz.Rect(i["bbox"]) for i in page.get_image_info(xrefs=True) if not i["xref"]]
        for k, (kind, r) in enumerate(page.get_bboxlog() if own else ()):
            if kind == "fill-image" and any(max(abs(a - b) for a, b in zip(q, r)) < 1 for q in own):
                log[k] = tuple(r)
    if "fill-shade" not in log and not any(isinstance(k, tuple) for k in log):
        return []
    out, open_, at = [], [], -1
    for d in page.get_drawings(extended=True) + [{"seqno": len(log), "type": "f"}]:
        if d["type"] == "clip":
            open_ = [c for c in open_ if c.get("level", 0) >= d.get("level", 0)] + [d] if not open_ or d.get("level", 0) >= open_[-1].get("level", 0) else open_
        elif d.get("seqno") is not None:
            some = log[at + 1:d["seqno"]]
            tiles = [fitz.Rect(k) for k in some if isinstance(k, tuple)]
            if open_ and "fill-shade" in some:
                tiles = [fitz.Rect(c["scissor"]) for c in open_[-some.count("fill-shade"):]]      # (two side by side have a shape each)
            elif open_:                             # (of a pattern only what its shape lets be seen)
                tiles = [q & fitz.Rect(open_[-1]["scissor"]) for q in tiles]
            for r in tiles:
                r = r * page.rotation_matrix & page.rect
                if not r.is_empty and r not in out:
                    out.append(r)
            open_, at = [], d["seqno"]
    return out


def bars(page):
    """The upright lines drawn on a page, as displayed: [(x, top, bottom)]."""
    out = []
    for d in drawings(page):
        for it in d["items"]:
            if it[0] in ("l", "re"):
                r = (fitz.Rect(it[1], it[2]) if it[0] == "l" else fitz.Rect(it[1])).normalize() * page.rotation_matrix
                if r.height > 5:
                    out += [(x, r.y0, r.y1) for x in ((r.x0, r.x1) if r.width > 2 else (r.x0,))]
    return out


def close_cells(page, blocks, flags):
    """The blocks of get_text "dict" where two cells of a table so close to each other that MuPDF
    reads one line ("8.25 recupero") are a line each: a line of the table is drawn between them."""
    if page.rotation:
        return blocks
    row = lambda p, q: min(p[3], q[3]) - max(p[1], q[1]) > (p[3] - p[1]) * 0.6      # noqa: E731
    rows = []                              # (only the rows of a table, that come in many pieces)
    for k, b in enumerate(blocks):
        ls = b.get("lines", [])
        rows += [(k, n) for n, l in enumerate(ls) if len(ls) > 1 and l["dir"][0] > 0.99 and " " in "".join(s["text"] for s in l["spans"]).strip()
                 and any(o is not l and row(l["bbox"], o["bbox"]) for o in ls[max(n - 1, 0):n + 2])]
    # (or a whole row of narrow cells read as one line, where the lines between them are taller than the text)
    sure = set(rows)
    rows += [(k, n) for k, b in enumerate(blocks) for n, l in enumerate(b.get("lines", [])) if (k, n) not in sure and l["dir"][0] > 0.99
             and " " in "".join(s["text"] for s in l["spans"]).strip()]
    upright = bars(page) if rows else []
    if not upright:
        return blocks
    # a row left white between two coloured ones has the cells of these
    between = [(x, low, top) for (x, _, low), (x2, top, end) in itertools.pairwise(sorted(upright))
               if abs(x - x2) < 0.2 and 8 < top - low < (end - top) * 1.4
               and not any(a < (low + top) / 2 < b for _, a, b in upright)]        # (one with sides of its own is a wide cell)
    cut, raw = {}, None
    for k, n in rows:
        l = blocks[k]["lines"][n]
        x0, y0, x1, y1 = l["bbox"]
        mid = (y0 + y1) / 2
        # (where the cells are taller than the text, the box behind a word in a row, the name of a command, is none)
        high = [low - top for _, top, low in upright if top < mid < low]
        least = (y1 - y0) * 1.25 if (k, n) not in sure or max(high, default=0) > (y1 - y0) * 1.4 else 0
        at = sorted({round(x, 1) for x, top, low in upright if top < mid < low and x0 + 2 < x < x1 - 2 and low - top > least})
        there = {round(x, 1) for x, top, low in between if top < mid < low and x0 + 2 < x < x1 - 2}
        if not at and not there:
            continue
        if raw is None:
            raw = {tuple(round(v, 1) for v in m["bbox"]): m for b in page.get_text("rawdict", flags=flags)["blocks"] for m in b.get("lines", [])}
        m = raw.get(tuple(round(v, 1) for v in l["bbox"]))
        if m is None or [len(s["chars"]) for s in m["spans"]] != [len(s["text"]) for s in l["spans"]]:
            continue
        said = [c["bbox"] for s in m["spans"] for c in s["chars"] if c["c"].strip()]
        if there and all(any(a[2] - 0.5 < x < b[0] + 0.5 and b[0] - a[2] > 1.5 for a, b in itertools.pairwise(said)) for x in there):
            at = sorted({*at, *there})              # (not a title across the columns)
        parts, now, last = [], [], None
        for s, own in zip(l["spans"], m["spans"]):
            piece = []
            for c in own["chars"]:
                if c["c"].strip():
                    if last is not None and any(last - 1 < x < c["bbox"][0] + 1 for x in at):
                        now.append((s, piece))
                        parts.append(now)
                        now, piece = [], []
                    last = c["bbox"][2]
                piece.append(c)
            now.append((s, piece))
        parts.append(now)
        if len(parts) < 2:
            continue
        new = []
        for part in parts:
            spans = []
            for s, cs in part:
                while part is not parts[-1] and (s, cs) == part[-1] and cs and not cs[-1]["c"].strip():
                    cs = cs[:-1]           # (the space between the cells)
                    part[-1] = (s, cs)
                if cs:
                    r = fitz.Rect(cs[0]["bbox"]) | cs[-1]["bbox"]
                    spans.append(dict(s, text="".join(c["c"] for c in cs), origin=cs[0]["origin"], bbox=(r.x0, s["bbox"][1], r.x1, s["bbox"][3])))
            if spans:
                new.append(dict(l, item=bool(new), spans=spans, bbox=(spans[0]["bbox"][0], y0, spans[-1]["bbox"][2], y1)))
        cut[k, n] = new
    return [dict(b, lines=[q for n, l in enumerate(b["lines"]) for q in cut.get((k, n), [l])]) if any(j == k for j, _ in cut) else b for k, b in enumerate(blocks)]


def ctm(page):
    """From the file's own coordinates to the screen's. (page.transformation_matrix is wrong
    on a turned page that is also cropped.)"""
    mb, m = fitz.mupdf.FzRect(), fitz.mupdf.FzMatrix()
    fitz.mupdf.pdf_page_transform(fitz._as_pdf_page(page), mb, m)
    return fitz.Matrix(m.a, m.b, m.c, m.d, m.e, m.f)


_TICKS = {"☐", "☑", "☒", "□", "■", "❏", "❑", "❒", "◻", "○", "●", "◯"}
_WIDE = re.compile(r"(?:[^\W\d_] ){4}|(?:[^\W_] ){9}")


def together(d, page=None, flags=None):
    """The text of a page (get_text "rawdict", or "dict" with the page and the flags it was read
    with) where a word set wide is a word: MuPDF gives "T i t o l o" for one, with spaces of
    its own. The ones between the words stay. d itself, changed."""
    of = lambda s: s["text"] if "text" in s else "".join(c["c"] for c in s["chars"])       # noqa: E731
    _boxes_in_line(d, page, flags)
    _marks_in_place(d, of)

    def wide(l):
        """Could this line be of words set wide?"""
        t = "".join(of(s) for s in l["spans"])
        return bool(_WIDE.search(t)) or 4 < len(t.strip()) < 60 and " " in t.strip() and abs(l["dir"][0]) > 0.99 \
            and l["bbox"][2] - l["bbox"][0] > len(t) * max(s["size"] for s in l["spans"]) * 0.62
    if not any(wide(l) for b in d["blocks"] for l in b.get("lines", []) if l["spans"]):
        return d
    if page is not None:
        raw = page.get_text("rawdict", textpage=flags) if isinstance(flags, fitz.TextPage) else page.get_text("rawdict", flags=flags)
        _marks_in_place(raw, of)
        if [len(b.get("lines", [])) for b in raw["blocks"]] != [len(b.get("lines", [])) for b in d["blocks"]]:
            return d
        together(raw)
        for b, own in zip(d["blocks"], raw["blocks"]):
            for l, m in zip(b.get("lines", []), own.get("lines", [])):
                if m.get("wide"):
                    l["wide"] = m["wide"]
                    l["spans"] = [dict({k: v for k, v in s.items() if k != "chars"}, text=of(s)) for s in m["spans"]]
        return d
    for b in d["blocks"]:
        for l in b.get("lines", []):
            chars = [(s, c) for s in l["spans"] for c in s["chars"]]
            if not _WIDE.search("".join(c["c"] for _, c in chars)):
                _closer(l, chars)
                continue
            put = [k for k in range(1, len(chars) - 1) if chars[k][1].get("synthetic") and chars[k][1]["c"] == " "]
            letters = sum(1 for _, c in chars if c["c"].isalpha())
            size = chars[0][0]["size"]
            near = [chars[k + 1][1]["bbox"][0] - chars[k - 1][1]["bbox"][2] for k in put]
            # (a code under a barcode: figures, all as near to each other, and nearer than those of a table)
            code = len(put) > 8 and abs(l["dir"][0]) > 0.99 and max(near) < size * 0.4 and sorted(near)[len(near) // 2] - min(near) < size * 0.05
            if len(put) < 4 or letters < 5 and not code:
                _closer(l, chars)
                continue
            gap = lambda k: max(abs(fitz.Rect(chars[k][1]["bbox"]).width), 0) if abs(l["dir"][0]) > 0.5 else fitz.Rect(chars[k][1]["bbox"]).height      # noqa: E731,B023
            gaps = sorted(gap(k) for k in put)
            usual = gaps[len(gaps) // 2]
            if usual > chars[0][0]["size"] * 0.7 or len(put) < 0.55 * sum(1 for x, y in zip(chars, chars[1:]) if x[1]["c"] != " " or y[1]["c"] != " ") / 2:
                _closer(l, chars)
                continue
            beside = lambda k: [chars[k + n][1] for n in (-1, 1) if chars[k + n][1]["c"] == " "]     # noqa: E731,B023
            # (one next to a space that is written would make two)
            extra = {id(chars[k][1]) for k in put if any(not c.get("synthetic") for c in beside(k)) or (gap(k) < usual * 1.5 and not beside(k))}
            for s in l["spans"]:
                s["chars"] = [c for c in s["chars"] if id(c) not in extra]
            whole = []                                  # (each letter may come as a piece of its own)
            for s in l["spans"]:
                if not s["chars"]:
                    continue
                last = whole[-1] if whole else None
                if last and all(last.get(k) == s.get(k) for k in ("font", "size", "color", "flags", "alpha")) and abs(last["origin"][1] - s["origin"][1]) < 0.1:
                    last["chars"] = last["chars"] + s["chars"]
                    last["bbox"] = tuple(fitz.Rect(last["bbox"]) | fitz.Rect(s["bbox"]))
                else:
                    whole.append(s)
            l["spans"], l["wide"] = whole, usual
    return d


_ITEM = re.compile(r"\s*(\d{1,3}[.)]|\[\d{1,3}\]|[a-zA-Z][.)]|[•◦▪■●○‣▷▶▸►➢➤✓✔–])\s*")


def _roots_in_line(d, said, flat):
    """The sign of a root, that hangs over the line and is one of its own, goes before its number. d itself, changed."""
    for b in list(d["blocks"]):
        for l in [l for l in b.get("lines", []) if flat(l) and said(l).strip() == "\u221a"]:
            s = l["spans"][0]
            after = next(((c, m) for c in d["blocks"] for m in c.get("lines", []) if m is not l and flat(m) and said(m).strip() and abs(m["bbox"][0] - l["bbox"][2]) < 1.5
                          and s["size"] * 0.3 < m["spans"][0]["origin"][1] - s["origin"][1] < s["size"] * 1.3), None)
            if not after:
                continue
            c, m = after
            for q in l["spans"]:                    # (it is no small number set higher)
                q["origin"] = (q["origin"][0], m["spans"][0]["origin"][1])
            m["pieces"] = [l["bbox"], m["bbox"]]    # (what is really on the page)
            m["spans"] = l["spans"] + m["spans"]
            for o in (m, c):
                o["bbox"] = tuple(fitz.Rect(o["bbox"]) | fitz.Rect(l["bbox"]))
            b["lines"].remove(l)
    d["blocks"] = [b for b in d["blocks"] if b.get("lines") or "lines" not in b]


def _marks_in_place(d, of):
    """The numbers of a list written all together after (or before) its text, in a block of their own, go back each
    to the row it is on. d itself, changed."""
    said = lambda l: "".join(of(s) for s in l["spans"])             # noqa: E731
    flat = lambda l: l["spans"] and l["dir"][0] > 0.99              # noqa: E731
    _roots_in_line(d, said, flat)
    marks = [b for b in d["blocks"] if b.get("lines") and all(flat(l) and _ITEM.fullmatch(said(l)) for l in b["lines"])]
    if not marks:
        return
    rows = [(b, l, next((s for s in l["spans"] if of(s).strip()), l["spans"][0])["origin"][1]) for b in d["blocks"] for l in b.get("lines", [])
            if flat(l) and said(l).strip() and not any(b is m for m in marks)]
    for m in marks:
        put = []
        for l in m["lines"]:
            s = l["spans"][0]
            near = [(q["bbox"][0], n) for n, (_, q, y) in enumerate(rows) if abs(y - s["origin"][1]) < s["size"] * 0.2 and -1 < q["bbox"][0] - l["bbox"][2] < s["size"] * 2.5]
            # (nothing else before it on its row)
            if near and not any(abs(y - s["origin"][1]) < s["size"] * 0.2 and l["bbox"][0] - s["size"] * 3 < q["bbox"][0] < l["bbox"][0] for _, q, y in rows):
                put.append((l, rows[min(near)[1]]))
        if len(put) < len(m["lines"]) or len({id(q) for _, (_, q, _) in put}) < len(put):
            continue
        for l, (b, q, _) in put:
            b["lines"].insert(next(k for k, o in enumerate(b["lines"]) if o is q), l)
            b["bbox"] = tuple(fitz.Rect(b["bbox"]) | fitz.Rect(l["bbox"]))
        d["blocks"] = [b for b in d["blocks"] if b is not m]


def _boxes_in_line(d, page, flags):
    """The boxes to tick written in a font of their own, all after (or before) the words they stand among, go back in
    the line: "☐ originale ☐ copia". d itself, changed."""
    of = lambda s: s["text"] if "text" in s else "".join(c["c"] for c in s["chars"])       # noqa: E731
    alone = [(b, l) for b in d["blocks"] for l in b.get("lines", []) if l["dir"][0] > 0.99 and "".join(of(s) for s in l["spans"]).strip() in _TICKS]
    if not alone:
        return
    raw, gone = None, set()
    hosts = {}
    for b, l in alone:
        (x0, y0, x1, y1), s = l["bbox"], next(s for s in l["spans"] if of(s).strip())
        for m in (m for c in d["blocks"] for m in c.get("lines", [])):
            if m is not l and m["dir"][0] > 0.99 and m["bbox"][0] - s["size"] < x1 and m["bbox"][2] > x1 and y0 < (m["bbox"][1] + m["bbox"][3]) / 2 < y1 \
                    and abs(m["spans"][0]["origin"][1] - s["origin"][1]) < s["size"] * 0.3 and "".join(of(q) for q in m["spans"]).strip() not in _TICKS:
                hosts.setdefault(id(m), (m, []))[1].append((b, l, s))
                break
    for m, signs in hosts.values():
        if not any(l["bbox"][0] > m["bbox"][0] + 1 for _, l, _ in signs):
            continue                                    # (one before its words is seen well enough)
        if "chars" in m["spans"][0]:
            own = m["spans"]
        else:
            if raw is None:
                there = page.get_text("rawdict", textpage=flags) if isinstance(flags, fitz.TextPage) else page.get_text("rawdict", flags=flags)
                raw = {tuple(round(v, 1) for v in q["bbox"]): q for b in there["blocks"] for q in b.get("lines", [])}
            own = raw.get(tuple(round(v, 1) for v in m["bbox"]), {"spans": []})["spans"]
            if [len(s["chars"]) for s in own] != [len(s["text"]) for s in m["spans"]]:
                continue
        chars = [(k, c) for k, s in enumerate(own) for c in s["chars"]]
        put = {}
        for b, l, s in signs:
            x0, x1 = l["bbox"][0], l["bbox"][2]
            at = next((n for n, (_, c) in enumerate(chars) if (c["bbox"][0] + c["bbox"][2]) / 2 > x1 or c["c"].strip() and c["bbox"][0] > x0), None)
            if at is None or any(c["c"].strip() and c["bbox"][2] > x0 + 1 for _, c in chars[:at]) or at in put:
                continue
            put[at] = s
            gone.add(id(l))
        spans, now, last = [], [], None

        def close(now=now, spans=spans, m=m):           # what was read so far of a span
            if now:
                k, r = now[0][0], fitz.Rect(now[0][1]["bbox"])
                for _, c in now:
                    r |= c["bbox"]
                s = m["spans"][k]
                what = {"chars": [c for _, c in now]} if "chars" in s else {"text": "".join(c["c"] for _, c in now)}
                spans.append(dict(s, origin=now[0][1]["origin"], bbox=tuple(r), **what))
                now.clear()
        for n, (k, c) in enumerate(chars):
            if n in put or last not in (None, k):
                close()
            if n in put:
                spans.append(put[n])
            now.append((k, c))
            last = k
        close()
        m["spans"] = spans
        r = fitz.Rect(m["bbox"])
        for s in put.values():
            r |= s["bbox"]
        m["bbox"] = tuple(r)
    for b, _ in alone if gone else ():
        b["lines"] = [l for l in b["lines"] if id(l) not in gone]
    if gone:
        d["blocks"] = [b for b in d["blocks"] if "lines" not in b or b["lines"]]


def _closer(l, chars):
    """The spaces MuPDF put in a line set a little wide, where the letters happen to be some more
    apart ("ATTES TATO"): they go if the other letters are nearly as far from each other."""
    put = [k for k in range(1, len(chars) - 1) if chars[k][1].get("synthetic") and chars[k][1]["c"] == " "]
    if not put or l["dir"][0] < 0.99:
        return
    apart = [(b["bbox"][0] - a["bbox"][2]) / s["size"] for (s, a), (_, b) in zip(chars, chars[1:]) if a["c"].isalpha() and b["c"].isalpha()]
    usual = sorted(apart)[len(apart) // 2] if len(apart) > 2 else 0
    if usual < 0.06:
        return
    extra = {id(chars[k][1]) for k in put if chars[k - 1][1]["c"].isalpha() and chars[k + 1][1]["c"].isalpha()
             and (chars[k + 1][1]["bbox"][0] - chars[k - 1][1]["bbox"][2]) / chars[k][0]["size"] < max(max(apart) + 0.03, usual * 1.3)}
    for s in l["spans"]:
        s["chars"] = [c for c in s["chars"] if id(c) not in extra]
    l["spans"] = [s for s in l["spans"] if s["chars"]]
    if extra:
        l["wide"] = usual * chars[0][0]["size"]


def text(page, kind, flags):
    """page.get_text() of what is written on the page itself: the words of fields, stamps and
    text boxes come with those of the page, even in the same line as the label beside them."""
    if page.first_annot is None and page.first_widget is None:
        d = page.get_text(kind, flags=flags)
        return as_seen(together(d, *(() if kind == "rawdict" else (page, flags))), page) if kind in ("dict", "rawdict") else d
    from pymupdf import mupdf
    rot = page.rotation
    if rot:
        page.set_rotation(0)
    try:
        p = page.this.super() if isinstance(page.this, mupdf.PdfPage) else page.this
        tp = mupdf.FzStextPage(mupdf.fz_bound_page(p))
        dev = mupdf.fz_new_stext_device(tp, mupdf.FzStextOptions(flags))
        mupdf.fz_run_page_contents(p, dev, mupdf.FzMatrix(), mupdf.FzCookie())
        mupdf.fz_close_device(dev)
    finally:
        if rot:
            page.set_rotation(rot)
    tp = fitz.TextPage(tp)
    tp.parent = page
    d = page.get_text(kind, textpage=tp)
    return as_seen(together(d, *(() if kind == "rawdict" else (page, tp))), page) if kind in ("dict", "rawdict") else d


def as_seen(d, page):
    """The text of a page with its colours as they look on paper where one lets it through, and the
    letters drawn one by one (a browser prints so the fonts that change weight) as bold and slanted
    as their font says. d itself, changed."""
    drawn = {}
    _capitals(d, page)
    for s in (s for b in d["blocks"] for l in b.get("lines", ()) for s in l["spans"]):
        a = s.get("alpha", 255) / 255
        rgb = [s["color"] >> k & 255 for k in (16, 8, 0)]
        if 0 < a < 1 and sum(rgb) < 460:            # (a light one is written on something dark)
            s["color"] = sum(round(255 - (255 - v) * a) << k for v, k in zip(rgb, (16, 8, 0)))
        if s["font"].startswith("Type3"):
            if s["font"] not in drawn:
                drawn[s["font"]] = _drawn_look(page, s["font"])
            s["flags"] |= drawn[s["font"]]
    return d


def _capitals(d, page):
    """Small capitals as they are drawn: a browser says they are small letters ("ActualText"), and written
    again they would be."""
    try:
        if b"/ActualText" not in page.read_contents():
            return
        seen = [(chr(c[0]), c[2]) for s in page.get_texttrace() for c in s["chars"] if c[0] > 0]
    except (RuntimeError, ValueError):
        return
    at = {(round(o[0], 1), round(o[1], 1)): k for k, (_, o) in enumerate(seen)}
    for s in (s for b in d["blocks"] for l in b.get("lines", ()) for s in l["spans"]):
        own = s["text"] if "text" in s else "".join(c["c"] for c in s["chars"])
        first = s["origin"] if "text" in s else s["chars"][0]["origin"] if s["chars"] else None
        k = at.get((round(first[0], 1), round(first[1], 1))) if first and own != own.upper() else None
        if k is None:
            continue
        caps = "".join(c for c, _ in seen[k:k + len(own)])
        if caps != own and caps.lower() == own.lower():
            if "text" in s:
                s["text"] = caps
            else:
                for c, big in zip(s["chars"], caps):
                    c["c"] = big


def _drawn_look(page, font):
    """The flags (bold 16, italic 2, serif 4, all as wide 8) of a font made of drawings, "Type3 (12 0 R)"."""
    try:
        doc, xref = page.parent, int(re.search(r"\((\d+) ", font)[1])
        kind, own = doc.xref_get_key(xref, "FontDescriptor")
        if kind != "xref":
            return 0
        own = int(own.split()[0])
        key = lambda k: doc.xref_get_key(own, k)[1]                             # noqa: E731
        num = lambda v: float(v) if re.fullmatch(r"-?[\d.]+", v) else 0         # noqa: E731
        flags, name = int(num(key("Flags"))), key("FontName").lower()
        return (16 if num(key("FontWeight")) >= 600 or "bold" in name else 0) | (2 if num(key("ItalicAngle")) or flags & 64 else 0) \
            | (4 if flags & 2 else 0) | (8 if flags & 1 else 0)
    except (TypeError, ValueError, RuntimeError):
        return 0


def wide_words(page, term):
    """Where a text is written in words set wide, that search_for() reads letter by letter:
    boxes as search_for() gives them."""
    out, look = [], " ".join(term.lower().split())
    for b in together(page.get_text("rawdict"))["blocks"]:
        for l in b.get("lines", []):
            if not l.get("wide") or not look:
                continue
            chars = [c for s in l["spans"] for c in s["chars"]]
            words = "".join(c["c"].lower()[:1] or " " for c in chars)
            at = words.find(look)
            while at >= 0:
                r = fitz.Rect(chars[at]["bbox"])
                for c in chars[at:at + len(look)]:
                    r |= c["bbox"]
                out.append(r)
                at = words.find(look, at + len(look))
    return out


def state(page):
    """What tells if the drawings and the text of a page have changed; None where it cannot be told
    in a moment (comments, fields, and pieces kept elsewhere)."""
    if page.first_annot is not None or page.first_widget is not None or page.get_xobjects():
        return None
    try:
        key = [page.parent.xref_get_key(page.xref, k) for k in ("Resources", "MediaBox", "CropBox", "Rotate")]
        return id(page.parent), page.xref, page.rotation, hash(page.read_contents()), str(key), str(page.parent.get_layer())
    except (RuntimeError, ValueError):
        return None


def table_page(page):
    """The page where to look for tables: find_tables() takes comments for lines of a table, and
    on a turned page it changes the page itself. A copy, so, without comments and straight: the
    tables come in displayed coordinates. Returns (page, the document to keep while using it)."""
    if not page.rotation and page.first_annot is None:
        return page, page.parent
    one = fitz.open()
    insert(one, page.parent, from_page=page.number, to_page=page.number, annots=True, links=False)
    p = one[0]
    for a in list(p.annots() or []):
        p.delete_annot(a)
    if p.first_widget is not None:
        one.bake(annots=False, widgets=True)
        p = one[0]
    return straighten(p), one


# ---------------------------------------------------------------------- pages as parts of a document
def goal(doc, link):
    """Where a link or a bookmark of get_links / get_toc arrives on its page, in the file's own
    coordinates (None: just the page). A destination with a name is given in those already."""
    to, n = link.get("to"), link.get("page", -1)
    if not isinstance(to, (tuple, list, fitz.Point)) or not isinstance(n, int) or not 0 <= n < len(doc):
        return None
    return fitz.Point(to) if link["kind"] == fitz.LINK_NAMED else fitz.Point(to) * ~ctm(doc[n])


def read_toc(doc):
    """doc.get_toc(simple=False), where a bookmark that goes to a named place says which place
    it is: set_toc would write it with no destination at all."""
    toc = doc.get_toc(simple=False)
    for t in toc:
        d = t[3]
        if d.get("kind") == fitz.LINK_NAMED and t[2] >= 1:
            at = goal(doc, {**d, "page": t[2] - 1})
            d.pop("nameddest", None)
            d.update(kind=fitz.LINK_GOTO, page=t[2] - 1)
            d["to"] = at * ctm(doc[t[2] - 1]) if at else None
        if t[2] < 1 and d.get("kind") == fitz.LINK_GOTO:
            d["kind"] = fitz.LINK_NONE
    return toc


def write_toc(doc, toc):
    """doc.set_toc() with the places as they are seen ("to", displayed; the top of the page if
    missing): PyMuPDF gets them wrong on turned and cropped pages."""
    rows = []
    for lvl, title, page, *rest in toc:
        d = dict(rest[0]) if rest and isinstance(rest[0], dict) else {"kind": fitz.LINK_GOTO if page >= 1 else fitz.LINK_NONE}
        to = d.pop("to", None) if d.get("kind") in (fitz.LINK_GOTO, fitz.LINK_NONE) else None
        rows.append(([lvl, title, page if page >= 1 else -1, d], to))
    doc.set_toc([r for r, _ in rows])
    for x, ((_, _, page, d), to) in zip(doc.get_outline_xrefs(), rows):
        if page < 1 or d.get("kind") != fitz.LINK_GOTO:
            continue
        p = doc[page - 1]
        at = fitz.Point(to) if to else fitz.Point(0, 0)
        at = fitz.Point(min(max(at.x, 0), p.rect.x1), min(max(at.y, 0), p.rect.y1)) * ~ctm(p)
        doc.xref_set_key(x, "A", "<</S/GoTo/D[%d 0 R/XYZ %g %g %g]>>" % (p.xref, at.x, at.y, d.get("zoom") or 0))


def sub_toc(toc, pages, level=0, all_=False):
    """The bookmarks that lead to `pages` (0-based, in their new order; None for a page that
    comes from elsewhere), with their new page numbers; a bookmark whose parent went stays,
    one level up. level: put them all under a bookmark of that level. all_: the document stays
    the same one, so the bookmarks that lead to no page (a web address, a heading) stay too."""
    where = {p: k for k, p in reversed(list(enumerate(pages))) if p is not None}
    out, kept = [], []                             # kept: old levels of the bookmarks above this one
    for lvl, title, page, *rest in toc:
        while kept and kept[-1] >= lvl:
            kept.pop()
        if page - 1 in where or page < 1:
            kept.append(lvl)
            out.append([level + len(kept), title, where[page - 1] + 1 if page >= 1 else -1, *rest])
    for k in range(len(out) - 1, -1, -1):          # a heading with nothing left under it
        if out[k][2] < 1 and not all_ and not (k + 1 < len(out) and out[k + 1][0] > out[k][0]):
            del out[k]
    return out


def _labels(doc):
    return [p.get_label() for p in doc] if doc.get_page_labels() else None


def _set_labels(doc, labels):
    """Page numbers as the file shows them (i, ii, 1, 2, A-1): a list with that of every page."""
    if not labels or not any(labels):
        return
    rules, prev = [], None
    for i, l in enumerate(labels):
        m = re.fullmatch(r"(.*?)(\d*)", l or "", re.S)
        pre, num = m.group(1), m.group(2)
        style, n = "D", int(num or 0)
        if not num:
            m = re.fullmatch(r"(.*?)([ivxlcdm]+|[IVXLCDM]+)", pre, re.S)
            n = _roman(m.group(2)) if m else 0
            style, pre = ("r" if m.group(2).islower() else "R", m.group(1)) if n else ("", pre)
        if not n or prev != (pre, style, n - 1):
            rules.append({"startpage": i, "prefix": pre, "style": style, "firstpagenum": max(n, 1)})
        prev = (pre, style, n)
    doc.set_page_labels(rules)


def _roman(s):
    v = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    n = [v[c] for c in s.lower()]
    t = sum(-a if a < b else a for a, b in zip(n, n[1:] + [0]))
    units = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))
    back, k = "", t
    for u, r in units:
        back, k = back + r * (k // u), k % u
    return t if back == s.lower() else 0           # ("ill" is not a number)


def _prune_fields(doc, groups=None):
    """Forget the form fields whose page is gone: a missing one, if required, would keep the
    form from being sent."""
    cat = doc.pdf_catalog()
    kind, val = doc.xref_get_key(cat, "AcroForm")
    if kind not in ("xref", "dict"):
        return
    af, pre = (int(val.split()[0]), "") if kind == "xref" else (cat, "AcroForm/")
    alive, below = set(), {}
    for page in doc:
        for x, t, *_ in page.annot_xrefs():
            if t != fitz.PDF_ANNOT_WIDGET:
                continue
            while x and x not in alive:
                alive.add(x)
                k, v = doc.xref_get_key(x, "Parent")
                up = int(v.split()[0]) if k == "xref" else 0
                if up:
                    below.setdefault(up, []).append(x)
                x = up
    for up, kids in below.items():                    # (select() leaves the groups empty)
        now = re.findall(r"(\d+) 0 R", doc.xref_get_key(up, "Kids")[1])
        was = now or (groups or {}).get(up, [])
        kids = [k for k in map(int, was) if k in kids] + [k for k in kids if str(k) not in was]
        if [str(k) for k in kids] != now:
            doc.xref_set_key(up, "Kids", "[%s]" % " ".join(f"{k} 0 R" for k in kids))
    kind, val = doc.xref_get_key(af, pre + "Fields")
    if kind == "xref":
        af, pre = int(val.split()[0]), None
        val = doc.xref_object(af, compressed=True)
    old = re.findall(r"(\d+) 0 R", val or "")
    keep = [x for x in old if int(x) in alive]
    if len(keep) == len(old):
        return
    arr = "[%s]" % " ".join(f"{x} 0 R" for x in keep)
    if pre is None:
        doc.update_object(af, arr)
    else:
        doc.xref_set_key(af, pre + "Fields", arr)


def _groups(doc):
    """The fields made of others, or of several buttons: {xref: [xref of each, as text]}."""
    out, todo = {}, [a[0] for p in doc for a in p.annot_xrefs() if a[1] == fitz.PDF_ANNOT_WIDGET]
    while todo:
        k, v = doc.xref_get_key(todo.pop(), "Parent")
        up = int(v.split()[0]) if k == "xref" else 0
        if up and up not in out:
            out[up] = re.findall(r"(\d+) 0 R", doc.xref_get_key(up, "Kids")[1])
            todo.append(up)
    return out


def select(doc, order):
    """The document with only these pages, in this order. PyMuPDF's select() throws away what
    belongs to the document rather than to a page: attachments, the form (its fields stop
    working in other programs), language, page numbers, viewer settings."""
    cat = doc.pdf_catalog()
    keep = {k: doc.xref_get_key(cat, k) for k in doc.xref_get_keys(cat)
            if k not in ("Type", "Pages", "Outlines", "PageLabels", "OpenAction", "Dests", "Info")}
    names = {}
    if keep.get("Names", ("",))[0] in ("xref", "dict"):
        for k in ("EmbeddedFiles", "JavaScript"):
            v = doc.xref_get_key(cat, "Names/" + k)
            if v[0] in ("xref", "dict"):
                names[k] = v
    keep.pop("Names", None)
    labels, toc = _labels(doc), read_toc(doc)
    groups = _groups(doc) if doc.is_form_pdf else {}
    doc.select(list(order))
    cat = doc.pdf_catalog()
    for k, (kind, val) in keep.items():
        if kind != "null" and doc.xref_get_key(cat, k)[0] == "null":
            doc.xref_set_key(cat, k, _raw(kind, val))
    for k, (kind, val) in names.items():
        if doc.xref_get_key(cat, "Names/" + k)[0] == "null":
            doc.xref_set_key(cat, "Names/" + k, _raw(kind, val))
    if labels:
        _set_labels(doc, [labels[i] for i in order])
    if toc:
        try:
            write_toc(doc, sub_toc(toc, order, all_=True))
        except Exception:
            pass
    _prune_fields(doc, groups)


def _raw(kind, val):
    return fitz.get_pdf_str(val) if kind == "string" else ("/" + val.lstrip("/") if kind == "name" else val)


def _same(a, b):
    return all(abs(x - y) < 1.5 for x, y in zip(a, b))


def _relink(src, out, pages, at, same=False):
    """The links between the copied pages, that insert_pdf leaves behind when the pages come
    one at a time. same: src is out as it was, so the links to its other pages are kept too."""
    where = {p: at + k for k, p in reversed(list(enumerate(pages)))}
    if same:
        where = {p: where.get(p, p if p < at else p + len(pages)) for p in range(len(src))}
    for k, p in enumerate(pages):
        page, new = src[p], None
        for l in page.get_links():
            t = l.get("page", -1)
            if l["kind"] not in (fitz.LINK_GOTO, fitz.LINK_NAMED) or t not in where:
                continue
            if new is None:
                new = out[at + k]
                there = [fitz.Rect(x["from"]) for x in new.get_links()]
            fr = fitz.Rect(l["from"])
            if any(_same(fr, x) for x in there):
                continue
            box = fr * ~ctm(new)
            rect = "[%g %g %g %g]" % tuple(box.normalize())
            to, target = goal(src, l), out[where[t]]
            spot = "null null" if to is None else "%g %g" % tuple(to) if target.rotation else "null %g" % to.y
            new._addAnnot_FromString((f"<</Type/Annot/Subtype/Link/Rect{rect}/Border[0 0 0]/Dest[{target.xref} 0 R/XYZ {spot} null]>>",))
            there.append(fr)
        if new is not None:
            again(new)


def copy_pages(src, pages, out, at=None, join=False, same=False):
    """Pages of a document into another (before page `at`; at the end if None), with the links
    between them. Pages in a row go together. join: fields with the same name are the same
    field (pages of one form), not two. same: src is a copy of out."""
    at = len(out) if at is None or at >= len(out) else at
    k = 0
    while k < len(pages):
        n = 1
        while k + n < len(pages) and pages[k + n] == pages[k] + n:
            n += 1
        pos = at + k
        insert(out, src, from_page=pages[k], to_page=pages[k + n - 1], start_at=pos if pos < len(out) else -1,
               annots=True, links=True, join_duplicates=join)
        k += n
    _relink(src, out, pages, at, same)
    return at


def take(src, pages):
    """A new document with these pages of another: their links and bookmarks, title and author."""
    out = fitz.open()
    copy_pages(src, pages, out, join=True)
    try:
        toc = sub_toc(read_toc(src), pages)
        if toc:
            write_toc(out, toc)
        out.set_metadata({k: v for k, v in (src.metadata or {}).items() if k in ("title", "author", "subject", "keywords") and v})
    except Exception:
        pass
    return out


def add_toc(doc, src, pages, at):
    """The bookmarks of pages just copied into doc at `at`, among those already there."""
    new = [[l, t, p + at if p >= 1 else -1, *r] for l, t, p, *r in sub_toc(read_toc(src), pages)]
    if not new:
        return
    toc = read_toc(doc)
    k = next((i for i, t in enumerate(toc) if t[0] == 1 and t[2] - 1 >= at + len(pages)), len(toc))
    try:
        write_toc(doc, toc[:k] + new + toc[k:])
    except Exception:
        pass


def carry_files(src, out):
    """The attachments of src into out; two with the same name both stay."""
    there = set(out.embfile_names())
    for name in src.embfile_names():
        i, new, k = src.embfile_info(name), name, 2
        stem, ext = os.path.splitext(name)
        while new in there:
            new, k = f"{stem} ({k}){ext}", k + 1
        there.add(new)
        same = new == name
        out.embfile_add(new, src.embfile_get(name), filename=i.get("filename") if same else new,
                        ufilename=i.get("ufilename") if same else new, desc=i.get("description"))


def carry_document(src, out, pages=None):
    """What belongs to the whole document, from src to out, rebuilt with the same pages (or with
    `pages` of them): links, attachments, language, page numbers."""
    pages = list(range(len(src))) if pages is None else pages
    _relink(src, out, pages, 0)
    carry_files(src, out)
    kind, val = src.xref_get_key(src.pdf_catalog(), "Lang")
    if kind == "string":
        out.xref_set_key(out.pdf_catalog(), "Lang", _raw(kind, val))
    labels = _labels(src)
    if labels:
        _set_labels(out, [labels[p] for p in pages])
