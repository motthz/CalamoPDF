"""The geometry of a page: the part of it that is seen, and pages put straight for the functions
of PyMuPDF that go wrong on pages turned or with their edges cut."""
import re

import pymupdf as fitz


def shown_box(page, r=None):
    """The part of the page that is seen (or r, in the coordinates of page.cropbox) as the file
    writes it: PyMuPDF counts from the top of the MediaBox, which may not start at 0."""
    mb, cb = page.mediabox, r if r is not None else page.cropbox
    return fitz.Rect(max(cb.x0, mb.x0), max(mb.y1 - cb.y1, mb.y0), min(cb.x1, mb.x1), min(mb.y1 - cb.y0, mb.y1))


def set_box(page, key, r):
    """Write a box of the page (in the file's own coordinates). Returns the page read again."""
    doc = page.parent
    doc.xref_set_key(page.xref, key, "[%s]" % " ".join(f"{v:.3f}".rstrip("0").rstrip(".") for v in r) if r is not None else "null")
    return doc.reload_page(page)


def straighten(page):
    """The page really turned as it is seen: no rotation left, the same picture. For copies: a
    turned page whose edges were cut loses for good what is beyond them."""
    if not page.rotation:
        return page
    box = shown_box(page)                      # (remove_rotation goes wrong on a page with its edges cut)
    page = set_box(set_box(page, "CropBox", box), "MediaBox", box)
    page.remove_rotation()
    return set_box(page, "CropBox", page.mediabox)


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
    try:
        out.insert_pdf(src, from_page=from_page, to_page=to_page, **kw)
    finally:
        for x, k, (kind, val) in kept:
            if src.xref_get_key(x, k) != (kind, val):
                src.xref_set_key(x, k, val if kind != "null" else "null")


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
def sub_toc(toc, pages, level=0):
    """The bookmarks that lead to `pages` (0-based, in their new order; None for a page that
    comes from elsewhere), with their new page numbers; a bookmark whose parent went stays,
    one level up. level: put them all under a bookmark of that level."""
    where = {p: k for k, p in reversed(list(enumerate(pages))) if p is not None}
    out, kept = [], []                             # kept: old levels of the bookmarks above this one
    for lvl, title, page, *rest in toc:
        while kept and kept[-1] >= lvl:
            kept.pop()
        if page - 1 in where:
            kept.append(lvl)
            out.append([level + len(kept), title, where[page - 1] + 1, *rest])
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


def _prune_fields(doc):
    """Forget the form fields whose page is gone: a missing one, if required, would keep the
    form from being sent."""
    cat = doc.pdf_catalog()
    kind, val = doc.xref_get_key(cat, "AcroForm")
    if kind not in ("xref", "dict"):
        return
    af, pre = (int(val.split()[0]), "") if kind == "xref" else (cat, "AcroForm/")
    alive = set()
    for page in doc:
        for x, t, *_ in page.annot_xrefs():
            if t != fitz.PDF_ANNOT_WIDGET:
                continue
            while x and x not in alive:
                alive.add(x)
                k, v = doc.xref_get_key(x, "Parent")
                x = int(v.split()[0]) if k == "xref" else 0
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
    labels, toc = _labels(doc), doc.get_toc(simple=False)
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
            doc.set_toc(sub_toc(toc, order))
        except Exception:
            pass
    _prune_fields(doc)


def _raw(kind, val):
    return fitz.get_pdf_str(val) if kind == "string" else ("/" + val.lstrip("/") if kind == "name" else val)


def _same(a, b):
    return all(abs(x - y) < 1.5 for x, y in zip(a, b))


def _relink(src, out, pages, at, into=None):
    """The links between the copied pages, that insert_pdf leaves behind when the pages come
    one at a time. into(k) -> how the points of page k were moved (a matrix), if they were."""
    where = {p: k for k, p in reversed(list(enumerate(pages)))}
    for k, p in enumerate(pages):
        page, new = src[p], None
        for l in page.get_links():
            t, inside = l.get("page", -1), l["kind"] in (fitz.LINK_GOTO, fitz.LINK_NAMED)
            m = into(k) if into else None
            if not (inside and t in where) and not (m and l["kind"] == fitz.LINK_URI):
                continue
            if new is None:
                new = out[at + k]
                there = [fitz.Rect(x["from"]) for x in new.get_links()]
            fr = fitz.Rect(l["from"])
            if m:
                fr = fr * m
            if any(_same(fr, x) for x in there):
                continue
            box = fr * ~new.transformation_matrix
            rect = "[%g %g %g %g]" % tuple(box.normalize())
            if inside:
                to, target = l.get("to"), out[at + where[t]]
                y = "null"
                if to is not None and not target.rotation and not into:
                    y = "%g" % (fitz.Point(to) * ~target.transformation_matrix).y
                what = f"/Dest[{target.xref} 0 R/XYZ null {y} null]"
            else:
                what = f"/A<</S/URI/URI{fitz.get_pdf_str(l['uri'])}>>"
            new._addAnnot_FromString((f"<</Type/Annot/Subtype/Link/Rect{rect}/Border[0 0 0]{what}>>",))
            there.append(fr)
        if new is not None:
            out.reload_page(new)


def copy_pages(src, pages, out, at=None, join=False):
    """Pages of a document into another (before page `at`; at the end if None), with the links
    between them. Pages in a row go together. join: fields with the same name are the same
    field (pages of one form), not two."""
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
    _relink(src, out, pages, at)
    return at


def take(src, pages):
    """A new document with these pages of another: their links and bookmarks, title and author."""
    out = fitz.open()
    copy_pages(src, pages, out, join=True)
    try:
        toc = sub_toc(src.get_toc(simple=False), pages)
        if toc:
            out.set_toc(toc)
        out.set_metadata({k: v for k, v in (src.metadata or {}).items() if k in ("title", "author", "subject", "keywords") and v})
    except Exception:
        pass
    return out


def add_toc(doc, src, pages, at):
    """The bookmarks of pages just copied into doc at `at`, among those already there."""
    new = [[l, t, p + at, *r] for l, t, p, *r in sub_toc(src.get_toc(simple=False), pages)]
    if not new:
        return
    toc = doc.get_toc(simple=False)
    k = next((i for i, t in enumerate(toc) if t[0] == 1 and t[2] - 1 >= at + len(pages)), len(toc))
    try:
        doc.set_toc(toc[:k] + new + toc[k:])
    except Exception:
        pass


def carry_document(src, out, scaled=None, pages=None):
    """What belongs to the whole document, from src to out, rebuilt with the same pages (or with
    `pages` of them): links
    (scaled: {page: matrix} for the pages whose content was moved), attachments, language,
    page numbers."""
    scaled, pages = scaled or {}, list(range(len(src))) if pages is None else pages
    _relink(src, out, pages, 0, (lambda k: scaled.get(k)) if scaled else None)
    for name in src.embfile_names():
        i = src.embfile_info(name)
        out.embfile_add(name, src.embfile_get(name), filename=i.get("filename"), ufilename=i.get("ufilename"), desc=i.get("description"))
    kind, val = src.xref_get_key(src.pdf_catalog(), "Lang")
    if kind == "string":
        out.xref_set_key(out.pdf_catalog(), "Lang", _raw(kind, val))
    labels = _labels(src)
    if labels:
        _set_labels(out, [labels[p] for p in pages])
