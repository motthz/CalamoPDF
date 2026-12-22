"""The geometry of a page: the part of it that is seen, and pages put straight for the functions
of PyMuPDF that go wrong on pages turned or with their edges cut."""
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


def table_page(page):
    """The page where to look for tables: find_tables() takes comments for lines of a table, and
    on a turned page it changes the page itself. A copy, so, without comments and straight: the
    tables come in displayed coordinates. Returns (page, the document to keep while using it)."""
    if not page.rotation and page.first_annot is None:
        return page, page.parent
    one = fitz.open()
    one.insert_pdf(page.parent, from_page=page.number, to_page=page.number, annots=True, links=False)
    p = one[0]
    for a in list(p.annots() or []):
        p.delete_annot(a)
    if p.first_widget is not None:
        one.bake(annots=False, widgets=True)
        p = one[0]
    return straighten(p), one
