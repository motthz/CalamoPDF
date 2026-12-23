"""Every other element of a page, so it can be dragged like text: drawings (lines, boxes,
tables, logos made of vectors), pictures, form fields and, on a scan, the graphics drawn
in the image (a stamp, a logo, a box, a signature nobody read).

A vector element is the group of drawings that touch each other; whatever lies inside it
(the text of a table, a picture in a frame) goes with it. A scan element is a patch of
ink that is not writing: it is lifted off the paper, the paper is rebuilt under it."""
import io

import numpy as np
import pymupdf as fitz
from PIL import Image

from . import lift as LIFT
from . import marks as MK
from . import pages as PG
from .pdftools import update_field

ROLE_KEY = "CalamoRole"          # set on the pictures Calamo itself puts on a page


def _png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _fresh(png):
    """The same picture with a mark of its own. PyMuPDF reuses a picture already in the
    document when the same bytes are inserted again, and the one just taken away has been
    emptied: a moved picture would come back blank."""
    import uuid
    from PIL import PngImagePlugin
    try:
        img = Image.open(io.BytesIO(png))
        info = PngImagePlugin.PngInfo()
        info.add_text("calamo", uuid.uuid4().hex)
        buf = io.BytesIO()
        img.save(buf, "PNG", pnginfo=info)
        return buf.getvalue()
    except Exception:
        return png


def tag_image(doc, xref, role):
    """Mark a picture Calamo inserted: 'Cover' (rebuilt paper), 'Ink' (lifted or written
    writing), 'Graphic' (a lifted scan graphic). Covers and writing are not objects."""
    try:
        if xref:
            doc.xref_set_key(xref, ROLE_KEY, "/" + role)
    except Exception:
        pass


def image_role(doc, xref):
    try:
        t, v = doc.xref_get_key(xref, ROLE_KEY)
        return v.lstrip("/") if t == "name" else None
    except Exception:
        return None


def _union(rects):
    """Bounding box of rects, also of lines (rects with no width or height, which
    PyMuPDF's own union leaves out)."""
    return fitz.Rect(min(r.x0 for r in rects), min(r.y0 for r in rects),
                     max(r.x1 for r in rects), max(r.y1 for r in rects))


def _inside(r, area):
    return area.x0 <= r.x0 and area.y0 <= r.y0 and r.x1 <= area.x1 and r.y1 <= area.y1


def _iou(a, b, grow=1.0):
    a = fitz.Rect(a.x0 - grow, a.y0 - grow, a.x1 + grow, a.y1 + grow)
    b = fitz.Rect(b.x0 - grow, b.y0 - grow, b.x1 + grow, b.y1 + grow)
    i = a & b
    if i.is_empty:
        return 0.0
    return abs(i) / max(abs(a) + abs(b) - abs(i), 1e-6)


def _reach(p):
    """The box MuPDF gives a drawing when it removes what a redaction covers: a stroke
    counts half its width, and ten widths (the miter limit) where it turns a corner."""
    r = fitz.Rect(p["rect"])
    w = float(p.get("width") or 0) if "s" in (p.get("type") or "") else 0.0
    items = p.get("items") or []
    simple = all(it[0] == "re" for it in items) or (
        len(items) == 1 and items[0][0] == "l" and min(r.width, r.height) < 1e-3)          # (a slanting line counts as a corner)
    e = w / 2 if simple else w * 10
    return fitz.Rect(r.x0 - e, r.y0 - e, r.x1 + e, r.y1 + e)


def _closed(p):
    """Is this one line that ends where it begins? (get_drawings() does not always say so, and
    drawn again without closing it, its first corner is left with a notch)"""
    ends = [(it[1], it[-1]) for it in p["items"] if it[0] in "lc"]
    return bool(p.get("closePath")) or (len(ends) > 1 and len(ends) == len(p["items"]) and ends[-1][1] == ends[0][0]
                                        and all(a[1] == b[0] for a, b in zip(ends, ends[1:])))


def _cut_out(page, paths, to=None):
    """Is one of these drawings seen only in part, through a shape (its clip)? to: would it be,
    once carried there?"""
    wanted = {(p.get("seqno"), tuple(p["rect"])) for p in paths}
    clips = {}
    for d in page.get_drawings(extended=True):
        level = d.get("level", 0)
        clips = {k: c for k, c in clips.items() if k < level}
        if d.get("type") == "clip":
            clips[level] = d
        elif d.get("rect") and (d.get("seqno"), tuple(d["rect"])) in wanted:
            r = fitz.Rect(d["rect"]) * to if to is not None else fitz.Rect(d["rect"])
            for c in clips.values():
                items = c.get("items") or []
                if not _inside(r, fitz.Rect(c["scissor"]) + (-0.6, -0.6, 0.6, 0.6)):
                    return True
                if not (len(items) == 1 and items[0][0] in ("re", "qu")) and not all(i[0] == "l" for i in items):
                    return True
    return False


class _mapping:
    """Where a point of box goes when box becomes target (displayed coordinates)."""

    def __init__(self, box, target):
        self.box, self.target = fitz.Rect(box), fitz.Rect(target)
        self.sx = self.target.width / self.box.width if self.box.width >= 1 else 1.0
        self.sy = self.target.height / self.box.height if self.box.height >= 1 else 1.0
        self.k = (abs(self.sx * self.sy)) ** 0.5           # for line widths

    def point(self, p):
        return fitz.Point(self.target.x0 + (p[0] - self.box.x0) * self.sx, self.target.y0 + (p[1] - self.box.y0) * self.sy)

    @property
    def matrix(self):
        return fitz.Matrix(self.sx, 0, 0, self.sy, self.target.x0 - self.box.x0 * self.sx, self.target.y0 - self.box.y0 * self.sy)

    def rect(self, r):
        r = fitz.Rect(r)
        return fitz.Rect(self.point(r.tl), self.point(r.br)).normalize()

    def unrot_point(self, page, p):
        """A point of a drawing found on the page, moved: where to draw it."""
        from .document import _view_matrix
        return self.point(fitz.Point(p) * page.rotation_matrix) * ~_view_matrix(page)


def _map_rect(page, f, r):
    """A rect in the page's own coordinates, moved by f (displayed coordinates)."""
    return f.rect(fitz.Rect(r) * page.rotation_matrix) * page.derotation_matrix


def _place_field(page, w, f):
    """A field moved by f; drawn again only if its size changes."""
    if abs(f.sx - 1) < 1e-3 and abs(f.sy - 1) < 1e-3:
        PG.shift(page, [w.xref], f.target.x0 - f.box.x0, f.target.y0 - f.box.y0)
        return
    w.rect = _map_rect(page, f, fitz.Rect(w.rect))
    update_field(w)


def _image_turn(im):
    """How a picture of the page is turned (0, 90, 180, 270, as insert_image wants it), None if
    it is on a slant or mirrored. A page scanned on its side has them turned."""
    t = im.get("transform") or (1, 0, 0, 1, 0, 0)
    if abs(t[1]) < 1e-3 and abs(t[2]) < 1e-3 and t[0] * t[3] > 0:
        return 0 if t[0] > 0 else 180
    if abs(t[0]) < 1e-3 and abs(t[3]) < 1e-3 and t[1] * t[2] < 0:
        return 90 if t[1] < 0 else 270
    return None


def _map_drawn(page, f, r):
    """The same for something that is drawn again there (see document._view_matrix)."""
    from .document import _unrot
    return _unrot(page, f.rect(fitz.Rect(r) * page.rotation_matrix))


def _dilate(mask, r):
    """Square dilation of a boolean image by r pixels (box filter)."""
    if r <= 0:
        return mask
    m = mask.astype(np.int32)
    cs = np.cumsum(np.pad(m, ((0, 0), (r + 1, r))), axis=1)
    m = (cs[:, 2 * r + 1:] - cs[:, :-2 * r - 1]) > 0
    cs = np.cumsum(np.pad(m.astype(np.int32), ((r + 1, r), (0, 0))), axis=0)
    return (cs[2 * r + 1:] - cs[:-2 * r - 1]) > 0


def _smooth(v, k=9):
    """Running median along the first axis (a word touching the band is ignored)."""
    if len(v) < 3:
        return v
    k = min(k, len(v) - (1 - len(v) % 2))
    pad = k // 2
    p = np.pad(v, ((pad, pad),) + ((0, 0),) * (v.ndim - 1), mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(p, k, axis=0)
    return np.median(win, axis=-1)


def ink_alpha(rgb, k=20):
    """How strongly each pixel is drawn over the paper around it, 0..1, whatever the
    colour (a yellow marker counts as much as black ink)."""
    from .letters import paper
    o = rgb[:, :, :3].astype(np.float32)
    p = np.dstack([paper(rgb[:, :, c].astype(np.float32), k) for c in range(3)])
    p = np.maximum(p, 1)
    return np.clip(((p - o) / p).max(axis=2), 0, 1)


def paper_under(rgb, box, band=6):
    """The paper inside box (x0, y0, x1, y1 px of rgb), rebuilt from the paper around it:
    each side gives its colour along its length, and the inside blends the four sides."""
    x0, y0, x1, y1 = box
    H, W = rgb.shape[:2]
    a = rgb.astype(np.float32)

    def side(sl_rows, sl_cols, axis):
        part = a[sl_rows, sl_cols]
        if part.size == 0 or part.shape[axis] == 0:
            return None
        # across the band, the median: paper, not a stroke crossing it
        return _smooth(np.median(part, axis=axis), 15)

    top = side(slice(max(y0 - band, 0), y0), slice(x0, x1), 0)
    bot = side(slice(y1, min(y1 + band, H)), slice(x0, x1), 0)
    left = side(slice(y0, y1), slice(max(x0 - band, 0), x0), 1)
    right = side(slice(y0, y1), slice(x1, min(x1 + band, W)), 1)
    h, w = y1 - y0, x1 - x0
    est = []
    if top is not None or bot is not None:
        t_, b_ = top if top is not None else bot, bot if bot is not None else top
        t = np.linspace(0, 1, h)[:, None, None]
        est.append(t_[None] * (1 - t) + b_[None] * t)
    if left is not None or right is not None:
        l_, r_ = left if left is not None else right, right if right is not None else left
        t = np.linspace(0, 1, w)[None, :, None]
        est.append(l_[:, None] * (1 - t) + r_[:, None] * t)
    if not est:
        return np.full((h, w, 3), 255, np.float32)
    # each estimate is best near its own sides; their mean is good enough in the middle
    return np.mean(est, axis=0)


def lift(rgb, box, paper):
    """The graphic in box over the paper: (RGBA uint8, mask of its pixels).
    Each pixel is seen as some colour laid over the paper with some opacity; the
    smallest opacity explaining it is taken (so black stays black, yellow stays yellow)."""
    x0, y0, x1, y1 = box
    o = rgb[y0:y1, x0:x1].astype(np.float32)
    p = np.maximum(paper, 1)
    a = np.clip(((p - o) / p).max(axis=2), 0, 1)
    a[a < 0.12] = 0
    mask = _dilate(a > 0.18, 2) & (a > 0)
    a = np.where(mask, a, 0)
    k = np.maximum(a, 1e-3)[..., None]
    colour = np.clip((o - (1 - k) * paper) / k, 0, 255)
    rgba = np.dstack([colour, a * 255]).astype(np.uint8)
    return rgba, mask


class GraphicsMixin:
    # ------------------------------------------------------------------ finding the elements
    @staticmethod
    def _vector_groups(page):
        """Drawings that touch each other, as groups: [(rect, [paths])] in the page's
        own coordinates. The page background and frames around the whole page are left out."""
        area = abs(page.rect) or 1
        paths = []
        drawn = PG.drawings(page)
        for p, as_seen in zip(drawn, PG.seen(page)):
            r = fitz.Rect(as_seen["rect"])                  # (only what its clip lets be seen)
            if p.get("fill") is None and p.get("color") is None:
                continue                                    # invisible (a clip)
            if abs(r) > area * 0.5:
                continue                                    # background, page frame
            paths.append((r, p))
        if not paths:
            return []
        tol = 1.2
        n = len(paths)
        parent = list(range(n))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        order = sorted(range(n), key=lambda i: paths[i][0].x0)
        active = []
        for i in order:
            r = paths[i][0]
            active = [j for j in active if paths[j][0].x1 + 2 * tol >= r.x0]
            for j in active:
                q = paths[j][0]
                if q.y0 - tol <= r.y1 + tol and r.y0 - tol <= q.y1 + tol:
                    a, b = find(i), find(j)
                    if a != b:
                        parent[a] = b
            active.append(i)
        groups = {}
        for i in range(n):
            groups.setdefault(find(i), []).append(i)
        out = []
        for members in groups.values():
            rect = _union([paths[i][0] for i in members])
            if abs(rect) > area * 0.7 or (rect.width < 2 and rect.height < 2):
                continue
            out.append((rect, [paths[i][1] for i in sorted(members, key=lambda i: paths[i][1].get("seqno", 0))]))
        out.sort(key=lambda g: (g[0].y0, g[0].x0))
        return out

    def _content_images(self, page):
        """Pictures of the page content that are elements of their own (not the scan behind
        the page, not what Calamo put there to rebuild paper or writing)."""
        area = abs(page.rect)
        out = []
        for im in LIFT.images(page):
            x = im.get("xref")
            r = fitz.Rect(im["bbox"])
            if not x or r.is_empty or abs(r & fitz.Rect(page.mediabox)) > area * 0.5:
                continue
            if im.get("width", 9) <= 2 and im.get("height", 9) <= 2:
                continue
            if image_role(self.doc, x) in ("Cover", "Ink"):
                continue
            out.append((r, im))
        return out

    @staticmethod
    def _is_scan(page):
        area = abs(page.rect)
        return any(abs(fitz.Rect(i["bbox"]) & fitz.Rect(page.mediabox)) > area * 0.5 for i in PG.pictures(page))

    def graphics(self, index):
        """The elements of a page that are not text: [{id, kind, label, bbox}] in displayed
        coordinates. kind: 'vector', 'image', 'field', 'scan'."""
        cache = self.__dict__.setdefault("_gfx_cache", {})
        with self.lock:
            page = self.doc[index]
            ink = self.ink.get(index, [])
            key = (id(self.doc), self.page_versions.get(index, 0), tuple(tuple(l["bbox"]) for l in ink))
            hit = cache.get(index)
            if hit and hit[0] == key:
                return hit[1]
            shown = lambda r: fitz.Rect(r) * page.rotation_matrix
            out = []
            for rect, paths in self._vector_groups(page):
                n_text = len(page.get_text("words", clip=rect))
                out.append({"kind": "vector", "bbox": list(shown(rect)),
                            "label": "Tabella" if n_text >= 4 and len(paths) >= 4 else "Disegno"})
            for r, im in self._content_images(page):
                out.append({"kind": "image", "bbox": list(shown(r)), "xref": im["xref"],
                            "label": "Grafica" if image_role(self.doc, im["xref"]) == "Graphic" else "Immagine"})
            for w in page.widgets() or []:
                out.append({"kind": "field", "bbox": list(shown(w.rect)), "xref": w.xref,
                            "label": "Campo modulo"})
            scan = None
            if self._is_scan(page):
                zoom = 2.0
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False, annots=False)
                rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()
                text = [l["bbox"] for l in ink] + [list(shown(w[:4])) for w in page.get_text("words")]
                scan = (rgb, zoom, text, [g["bbox"] for g in out], bool(ink))
        if scan is not None:
            try:
                out += [{"kind": "scan", "bbox": b, "label": label} for b, label in self._scan_parts(*scan)]
            except Exception:
                pass
        for k, g in enumerate(out):
            g["id"] = k
        with self.lock:
            if self.page_versions.get(index, 0) == key[1]:
                cache[index] = (key, out)
        return out

    @staticmethod
    def _scan_parts(rgb, zoom, text, hard, analysed):
        """Patches of ink of a scan that are not writing: boxes in page points.
        text: the lines of writing (read, or found as text-like when not read yet);
        hard: elements already found (drawings, pictures), left out."""
        from . import writers as WR
        mask = ink_alpha(rgb) > 0.25
        H, W = mask.shape

        def px(r, pad_x=0.0, pad_y=0.0):
            return (int(max(r[0] * zoom - pad_x, 0)), int(max(r[1] * zoom - pad_y, 0)),
                    int(min(r[2] * zoom + pad_x, W)), int(min(r[3] * zoom + pad_y, H)))
        for r in hard:
            x0, y0, x1, y1 = px(r, 2, 2)
            mask[y0:y1, x0:x1] = False
        text = [list(b) for b in text]
        writing = []
        if not analysed:
            # not read yet: what looks like lines of text is writing, not a graphic; each
            # line can still be taken and moved by itself, without reading the page first
            try:
                writing = WR.unread_lines(rgb, zoom, text + list(hard))
                text += writing
            except Exception:
                pass
        in_text = np.zeros_like(mask)
        tboxes = []
        for r in text:
            h = (r[3] - r[1]) * zoom
            x0, y0, x1, y1 = px(r, h * 0.4, h * 0.25)
            in_text[y0:y1, x0:x1] = True
            tboxes.append((x0, y0, x1, y1))

        def within_line(x0, y0, x1, y1):
            """Does the piece fit in one line of writing? (a stamp's ring is cut by two)"""
            a = max((x1 - x0) * (y1 - y0), 1)
            return any(max(min(x1, b[2]) - max(x0, b[0]), 0) * max(min(y1, b[3]) - max(y0, b[1]), 0) >= a * 0.75
                       for b in tboxes)
        grown = _dilate(mask, int(1.5 * zoom))
        found = []
        area = W * H
        for x0, y0, x1, y1, n in WR._components(grown):
            w, h = (x1 - x0) / zoom, (y1 - y0) / zoom
            if max(w, h) < 8 or min(w, h) < 1.5 or (x1 - x0) * (y1 - y0) > area * 0.5:
                continue
            ink = mask[y0:y1, x0:x1]
            total = int(ink.sum())
            if total < 25 * zoom * zoom:
                continue                                    # specks
            if (ink & in_text[y0:y1, x0:x1]).sum() >= total * 0.6 and within_line(x0, y0, x1, y1):
                continue                                    # writing: a line, not a graphic
            found.append((x0, y0, x1, y1))
        # what lies inside a bigger graphic (the words of a stamp, a mark in a box) stays an
        # element of its own too: the outer one is then taken by its edges
        out = [([float(b[0]) / zoom, float(b[1]) / zoom, float(b[2]) / zoom, float(b[3]) / zoom], "Grafica")
               for b in found]
        # a "line" found inside a small drawing (the arc of a stamp) is part of the drawing
        def holder(b):
            bx = [v * zoom for v in b]
            t = 3 * zoom
            for f in found:
                if f[0] - t <= bx[0] and f[1] - t <= bx[1] and bx[2] <= f[2] + t and bx[3] <= f[3] + t:
                    inside = sum(1 for w in writing if f[0] - 2 <= w[0] * zoom and w[2] * zoom <= f[2] + 2
                                 and f[1] - 2 <= w[1] * zoom and w[3] * zoom <= f[3] + 2)
                    if inside <= 2:
                        return True
            return False
        out += [([float(v) for v in b], "Scritta") for b in writing if not holder(b)]
        return out

    # ------------------------------------------------------------------ moving them
    def move_graphic(self, index, item, dx, dy, checkpoint=True):
        """Drag an element found by graphics(): item = {kind, bbox, xref?} (displayed
        coordinates), dx/dy on screen."""
        with self.lock:
            box = fitz.Rect(item["bbox"])
            R = self.doc[index].rect | box
            dx = max(min(float(dx), R.x1 - box.x1), R.x0 - box.x0)
            dy = max(min(float(dy), R.y1 - box.y1), R.y0 - box.y0)
            if abs(dx) < 0.5 and abs(dy) < 0.5:
                return self.blocks(index)
            return self.resize_graphic(index, item, [box.x0 + dx, box.y0 + dy, box.x1 + dx, box.y1 + dy], checkpoint)

    def resize_graphic(self, index, item, rect, checkpoint=True):
        """Move and/or resize an element found by graphics() into rect (displayed
        coordinates): drawings are drawn again stretched (with the text inside, its size
        following the height), pictures and scan graphics scaled, fields resized."""
        from .document import _overlap
        with self.lock:
            page = self.doc[index]
            box = fitz.Rect(item["bbox"])
            target = fitz.Rect(rect)
            R = page.rect | box                         # (an edge that was beyond the page may stay there)
            target = fitz.Rect(max(target.x0, R.x0), max(target.y0, R.y0), min(target.x1, R.x1), min(target.y1, R.y1))
            if target.width < min(2, box.width) - 0.01 or target.height < min(2, box.height) - 0.01:        # (a line has no height)
                raise RuntimeError("Troppo piccolo.")
            kind = item.get("kind")
            if checkpoint:
                self._checkpoint(index)
            f = _mapping(box, target)
            links = MK.links_in(page, box)              # a logo that opens a site
            if kind == "vector":
                self._move_vector(page, index, box, f)
            elif kind == "image":
                self._move_image(page, int(item["xref"]), box, f)
            elif kind == "field":
                w = next((w for w in page.widgets() if w.xref == int(item["xref"])), None)
                if w is None:
                    raise RuntimeError("Campo non trovato.")
                _place_field(page, w, f)
            elif kind == "scan":
                self._move_scan(page, box, f)
            else:
                raise RuntimeError("Elemento sconosciuto.")
            MK.place(page, links, lambda m: [f.rect(m["rect"])])
            # what Calamo read of the scan inside the element went with it
            for l in self.ink.get(index, []):
                if _overlap(l["bbox"], list(box)) > 0.8 and kind in ("vector", "scan"):
                    l["bbox"] = list(f.rect(l["bbox"]))
                    for wd in l.get("words") or []:
                        if wd.get("bbox"):
                            wd["bbox"] = list(f.rect(wd["bbox"]))
            self._touch(index)
            res = self.blocks(index)
            res["moved"] = list(target)
            return res

    # ------------------------------------------------------------------ text and writing, resized
    def resize_block(self, index, bbox, rect, checkpoint=True):
        """A block of digital text made bigger or smaller: every piece is written again with
        its font and colour, its size and position scaled (the proportions are kept)."""
        from .document import REDACT_KW, _redact, _to_text, _write_upright
        from .editing import _shown_rect
        with self.lock:
            page = self.doc[index]
            b, lines = self._raw_block(page, bbox)
            if not lines:
                raise RuntimeError("Questo testo non si può ridimensionare (è ruotato).")
            old = fitz.Rect(_shown_rect(page, b["bbox"]))
            new = fitz.Rect(rect)
            k = new.height / max(old.height, 1)
            if new.height < 3 or k < 0.15:
                raise RuntimeError("Troppo piccolo.")
            if checkpoint:
                self._checkpoint(index)
            pieces = self._spans_of(page, lines)
            marks = MK.find(page, lines, self.TEXT_FLAGS)
            place = lambda x, y: (new.x0 + (x - old.x0) * k, new.y0 + (y - old.y0) * k)
            lay = self._lay_as_drawn(page, lines, place) if self._drawn_only(page, lines) else None
            LIFT.lines(page, lines, self.TEXT_FLAGS)
            tws = []
            if lay:
                lay()
                pieces = []
            for sp in pieces:
                self._write_again(page, tws, sp, place(*sp["origin"]), k)
            for tw in tws:
                _write_upright(page, tw)
            for m in marks:
                m["k"] = k
            MK.place(page, marks, lambda m: [place(m["rect"].x0, m["rect"].y0) + place(m["rect"].x1, m["rect"].y1)])
            self._keep_whole(page, place(old.x0, old.y0) + place(old.x1, old.y1), "".join(l["text"] for l in lines))
            self._touch(index)
            res = self.blocks(index)
            res["moved"] = [new.x0, new.y0, new.x0 + old.width * k, new.y0 + old.height * k]
            return res

    def resize_ink(self, index, line_id, rect, checkpoint=True):
        """A line of a scan made bigger or smaller: its ink is lifted (the paper under it
        rebuilt) and laid down scaled into rect."""
        from .document import _image_upright
        with self.lock:
            page = self.doc[index]
            lines = self.ink.get(index, [])
            if not (0 <= int(line_id) < len(lines)):
                raise RuntimeError("Riga non trovata.")
            line = lines[int(line_id)]
            box = fitz.Rect(line["bbox"])
            target = fitz.Rect(rect) & page.rect
            if target.width < 3 or target.height < 3:
                raise RuntimeError("Troppo piccolo.")
            png, area = self._lift_ink(page, box)
            if png is None:
                raise RuntimeError("Non trovo inchiostro in questa riga.")
            if checkpoint:
                self._checkpoint(index)
            if not self._cover_letters(page, box):
                self._cover(page, box)
            f = _mapping(box, target)
            _image_upright(page, f.rect(area), png)
            line["bbox"] = list(target)
            for w in line.get("words") or []:
                if w.get("bbox"):
                    w["bbox"] = list(f.rect(w["bbox"]))
            if line.get("xh"):
                line["xh"] = line["xh"] * f.sy
            self._touch(index)
            res = self.blocks(index)
            res["moved"] = line["bbox"]
            return res

    def _lay_drawing(self, page, lines, drawn, mine, pictures, box, f):
        """A drawing that cannot be drawn again piece by piece (cut out by a shape: a coloured
        edge, a chart): a copy of the page with nothing else on it, laid where it goes."""
        from .document import _unrot
        one = fitz.open()
        PG.insert(one, self.doc, from_page=page.number, to_page=page.number, annots=False, links=False, widgets=False)
        p = one[0]
        parts = [q for l in lines for q in l["parts"]]
        own = fitz.Rect(box) * page.derotation_matrix + (-2, -2, 2, 2)
        if not LIFT.drawings(p, [k for k in range(len(drawn)) if k not in mine]):
            if mine or lines or not pictures:
                return None
            LIFT.bare(p, lambda: [(x, r) for x, r in LIFT.placed(p) if _inside(r, own)])      # some are laid there in one piece
            if not LIFT.drawings(p, range(len(PG.drawings(p)))):
                return None
        if not parts or not LIFT.only(p, parts, self.TEXT_FLAGS):
            if parts:
                return None
            p.add_redact_annot(p.rect * p.derotation_matrix, fill=False)
            p.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)
        shown = [(i["xref"], fitz.Rect(i["bbox"])) for i in LIFT.images(p) if i["xref"]]      # (get_image_rects mixes equal pictures)
        for x in {x for x, _ in shown}:
            there = [r for y, r in shown if y == x]
            ours = [r for r in there if pictures and _inside(r, own)]
            if not ours:
                p.delete_image(x)
            elif len(ours) < len(there) and not all(LIFT.picture(p, x, r * p.rotation_matrix) for r in there if r not in ours):
                return None
        e = max([float(drawn[k].get("width") or 0) for k in mine] + [1]) / 2
        clip = fitz.Rect(box.x0 - e, box.y0 - e, box.x1 + e, box.y1 + e) & page.rect
        p = PG.straighten(p)
        return lambda: page.show_pdf_page(_unrot(page, f.rect(clip)), one, 0, clip=clip, rotate=page.rotation, keep_proportion=False)

    def _move_vector(self, page, index, box, f):
        """The drawings of a group, and the text, pictures and fields inside it."""
        from .document import REDACT_KW, _redact, _shown, _view_matrix, _write_upright
        own = box * page.derotation_matrix
        best, score = None, 0.0
        for rect, paths in self._vector_groups(page):
            s = _iou(rect, own)
            if s > score:
                best, score = (rect, paths), s
        if best is None or score < 0.5:
            raise RuntimeError("Il disegno è cambiato nel frattempo: riprova.")
        rect, members = best
        area = fitz.Rect(rect.x0 - 1.5, rect.y0 - 1.5, rect.x1 + 1.5, rect.y1 + 1.5)
        drawn = PG.drawings(page)
        ours = {(p.get("seqno"), tuple(p["rect"])) for p in members}
        mine = [k for k, p in enumerate(drawn) if (p.get("fill") is not None or p.get("color") is not None)
                and ((p.get("seqno"), tuple(p["rect"])) in ours or _inside(fitz.Rect(p["rect"]), area))]
        # text wholly inside (a table's cells, the label of a box)
        self.resolver.note(page)
        d = PG.text(page, "dict", self.TEXT_FLAGS)
        lines, turned = [], []
        for b in d["blocks"]:
            if b.get("type") != 0 or not _inside(fitz.Rect(b["bbox"]), area):
                continue
            own = self._line_list(b, page)
            lines += own
            if not own:                                 # it does not read from left to right on the screen
                for l in b["lines"]:
                    q = _shown(page, l["bbox"])
                    turned.append({"bbox": q, "parts": [q], "turned": q.height > q.width})
        pieces = self._spans_of(page, lines)
        images = [(r, im) for r, im in self._content_images(page) if _inside(r, area)]
        fields = [w for w in (page.widgets() or []) if _inside(fitz.Rect(w.rect), area)]
        pngs = []
        for r, im in images:
            pngs.append((r, im["xref"], self._image_png(im["xref"]), _image_turn(im) or 0))
        whole = not images and LIFT.form(page, lines + turned, mine, self.TEXT_FLAGS, f.matrix, box + (-2, -2, 2, 2))
        if whole:
            mine, lines, turned = [], [], []
        lay = self._lay_drawing(page, lines + turned, drawn, mine, [im["xref"] for _, im in images], box, f) if turned or _cut_out(page, [drawn[k] for k in mine]) else None
        # away from where they were
        if whole:
            pieces = []
        LIFT.lines(page, lines + (turned if lay else []), self.TEXT_FLAGS)
        paths, near = [drawn[k] for k in mine], []
        if whole or not lay and abs(f.sx - f.sy) < 1e-3 and not _cut_out(page, paths, page.rotation_matrix * f.matrix * ~page.rotation_matrix) \
                and LIFT.drawings(page, mine, f.matrix):
            paths = []                              # where they were in the pile: a highlight stays under the text
        elif not LIFT.drawings(page, mine):
            # the removal takes every drawing wholly inside its box (as MuPDF measures them): the
            # ones that are only near go back where they were
            red = _union([_reach(p) for p in members])
            red = fitz.Rect(red.x0 - 0.3, red.y0 - 0.3, red.x1 + 0.3, red.y1 + 0.3)
            near = [p for k, p in enumerate(drawn) if k not in mine and _inside(_reach(p), red)
                    and (p.get("fill") is not None or p.get("color") is not None)]
            page.add_redact_annot(red, fill=False)
            kw = dict(REDACT_KW, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
            if "text" in kw:
                kw["text"] = fitz.PDF_REDACT_TEXT_NONE
            _redact(page, **kw)
        # the pictures as they are; one that cannot be is taken off and put there again
        pngs = [] if lay else [q for q in pngs if not LIFT.picture(page, q[1], fitz.Rect(q[0]) * page.rotation_matrix, f.matrix)]
        pngs = [q for q in pngs if self._image_uses(q[1]) < 2]
        for xref in [q[1] for q in pngs] + ([im["xref"] for _, im in images if self._image_uses(im["xref"]) < 2] if lay else []):
            page.delete_image(xref)
        if lay:                                     # as it is, in one piece
            lay()
            paths = pngs = pieces = []
        # and drawn again where they go, in their order
        shape = page.new_shape()
        back = page.rotation_matrix * ~_view_matrix(page)
        for p, goes in [(p, False) for p in near] + [(p, True) for p in paths]:
            P = (lambda q: f.unrot_point(page, q)) if goes else (lambda q: fitz.Point(q) * back)          # noqa: E731
            for it in p["items"]:
                op = it[0]
                if op == "l":
                    shape.draw_line(P(it[1]), P(it[2]))
                elif op == "re":
                    r = fitz.Rect(it[1])
                    shape.draw_rect(fitz.Rect(P(r.tl), P(r.br)).normalize())
                elif op == "qu":
                    q = fitz.Quad(it[1])
                    shape.draw_quad(fitz.Quad(P(q.ul), P(q.ur), P(q.ll), P(q.lr)))
                elif op == "c":
                    shape.draw_bezier(P(it[1]), P(it[2]), P(it[3]), P(it[4]))
            cap = p.get("lineCap") or 0
            shape.finish(fill=p.get("fill"), color=p.get("color"), width=(p.get("width") or 0) * (f.k if goes else 1),
                         lineCap=max(cap) if isinstance(cap, (list, tuple)) else int(cap),
                         lineJoin=int(p.get("lineJoin") or 0), dashes=p.get("dashes") or None,
                         even_odd=bool(p.get("even_odd")), closePath=_closed(p),
                         fill_opacity=p.get("fill_opacity") if p.get("fill_opacity") is not None else 1,
                         stroke_opacity=p.get("stroke_opacity") if p.get("stroke_opacity") is not None else 1)
        shape.commit()
        for r, xref, png, turn in pngs:
            nx = page.insert_image(_map_drawn(page, f, fitz.Rect(r)), stream=_fresh(png), keep_proportion=False, rotate=turn)
            tag_image(self.doc, nx, image_role(self.doc, xref) or "Graphic")
        still = abs(f.sx - 1) < 1e-3 and abs(f.sy - 1) < 1e-3
        for o in self.objects(index):                   # notes, text boxes and stamps inside it
            if o["src"] != "annot":
                continue
            r = PG.place(page, o["id"])
            if _inside(r, box + (-1.5, -1.5, 1.5, 1.5)):
                to = f.rect(r)
                if still or o["type"] in ("Text", "FileAttachment"):
                    PG.shift(page, [o["id"]], to.x0 - r.x0, to.y0 - r.y0)
                else:
                    PG.carry(page, [o["id"]], f.matrix)
        for w in fields:
            _place_field(page, w, f)
        tws = []
        for sp in pieces:
            self._write_again(page, tws, sp, tuple(f.point(sp["origin"])), min(f.sx, f.sy))
        for tw in tws:
            _write_upright(page, tw)

    def _move_image(self, page, xref, box, f):
        own = box * page.derotation_matrix
        found = None
        for r, im in self._content_images(page):
            if im["xref"] == xref and (found is None or abs(r & own) > abs(found[0] & own)):
                found = (r, im)
        if found is None:
            raise RuntimeError("Immagine non trovata (forse è già stata spostata).")
        r, im = found
        here = fitz.Rect(r) * page.rotation_matrix
        if LIFT.picture(page, xref, here, f.matrix) or LIFT.form(page, [], [], self.TEXT_FLAGS, f.matrix, pictures=[(xref, r)]):
            return
        many = self._image_uses(xref, page.number) > 1
        if many or not image_role(self.doc, xref):          # cut out by a shape: laid as it is seen
            lay = self._lay_drawing(page, [], PG.drawings(page), [], [xref], here, f)
            if lay and (LIFT.picture(page, xref, here) if many else page.delete_image(xref) is None):
                lay()
                return
        if many:
            raise RuntimeError("Questa immagine è usata in più punti del documento: non la sposto per non cambiarli tutti.")
        turn = _image_turn(im)
        if turn is None:
            raise RuntimeError("Questa immagine è inclinata o specchiata: non riesco a spostarla.")
        role = image_role(self.doc, xref)
        png = self._image_png(xref)
        page.delete_image(xref)
        nx = page.insert_image(_map_drawn(page, f, fitz.Rect(r)), stream=_fresh(png), keep_proportion=False, rotate=turn)
        tag_image(self.doc, nx, role or "Graphic")

    def _move_scan(self, page, box, f, zoom=3.0):
        """Lift a graphic of the scan: the paper is rebuilt under it, and it is laid down
        again, with its own colours and soft edges, dx/dy further on."""
        from .document import _unrot
        m = 6.0
        ctx = fitz.Rect(box.x0 - m, box.y0 - m, box.x1 + m, box.y1 + m) & page.rect
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=ctx, alpha=False, annots=False)
        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        ox, oy = pix.x / zoom, pix.y / zoom
        x0, y0 = max(int((box.x0 - ox) * zoom), 0), max(int((box.y0 - oy) * zoom), 0)
        x1 = min(int(round((box.x1 - ox) * zoom)), rgb.shape[1])
        y1 = min(int(round((box.y1 - oy) * zoom)), rgb.shape[0])
        if x1 - x0 < 2 or y1 - y0 < 2:
            raise RuntimeError("Elemento troppo piccolo.")
        paper = paper_under(rgb, (x0, y0, x1, y1), band=max(int(5 * zoom), 3))
        rgba, mask = lift(rgb, (x0, y0, x1, y1), paper)
        # only the pieces of this element: not the end of a line of writing that
        # reaches into its box
        from .handwriting import HandwritingLibrary
        lab, stats = HandwritingLibrary._strokes(_dilate(ink_alpha(rgb, int(7 * zoom)) > 0.25, int(1.5 * zoom)))
        tol = 2 * zoom
        keep = [k for k, (a0, a1, _, b0, b1) in stats.items()
                if a0 >= x0 - tol and a1 <= x1 + tol and b0 >= y0 - tol and b1 <= y1 + tol]
        if keep:
            # the boxes of its pieces (a filled shape is ink inside too), less the others
            own = np.zeros((y1 - y0, x1 - x0), bool)
            for k in keep:
                a0, a1, _, b0, b1 = stats[k]
                own[max(b0 - y0, 0):max(b1 - y0, 0), max(a0 - x0, 0):max(a1 - x0, 0)] = True
            sub = lab[y0:y1, x0:x1]
            own &= ~((sub > 0) & ~np.isin(sub, keep))
            if (mask & own).sum() >= mask.sum() * 0.5:      # else it touches something now: all of the box
                mask &= own
                rgba[:, :, 3] = np.where(own, rgba[:, :, 3], 0)
        if not mask.any():
            raise RuntimeError("Non trovo inchiostro in questo elemento.")
        # the paper where it was
        orig = rgb[y0:y1, x0:x1].astype(np.float32)
        # the paper with the grain of the scan around it
        ring = np.concatenate([rgb[max(y0 - 6, 0):y0, x0:x1].reshape(-1, 3), rgb[y1:y1 + 6, x0:x1].reshape(-1, 3)]).astype(np.float32)
        fill = paper
        if len(ring) > 20:
            dev = ring - np.median(ring, axis=0)
            mad = float(np.median(np.abs(dev)))
            dev = dev[np.abs(dev).max(axis=1) <= min(2.5 * mad + 1, 14)]
            if mad >= 1 and len(dev):           # a flat (digital) paper has no grain
                rng = np.random.default_rng(0)
                fill = paper + dev[rng.integers(0, len(dev), size=paper.shape[:2])]
        # around the strokes too: a scan's compression leaves a halo there (not over other ink)
        o_alpha = np.clip(((np.maximum(paper, 1) - orig) / np.maximum(paper, 1)).max(axis=2), 0, 1)
        area = _dilate(mask, 1) | (_dilate(mask, int(1.5 * zoom)) & (o_alpha < 0.3))
        cover = np.where(area[..., None], fill, orig)
        cover = np.clip(cover, 0, 255).astype(np.uint8)
        target = fitz.Rect(ox + x0 / zoom, oy + y0 / zoom, ox + x1 / zoom, oy + y1 / zoom)
        xref = page.insert_image(_unrot(page, target), stream=_png(Image.fromarray(cover, "RGB")),
                                 rotate=page.rotation, overlay=True)
        tag_image(self.doc, xref, "Cover")
        # the graphic where it goes, cut to its ink
        ys, xs = np.nonzero(rgba[:, :, 3] > 0)
        ya, yb, xa, xb = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        part = f.rect([target.x0 + xa / zoom, target.y0 + ya / zoom, target.x0 + xb / zoom, target.y0 + yb / zoom])
        xref = page.insert_image(_unrot(page, part), stream=_png(Image.fromarray(rgba[ya:yb, xa:xb], "RGBA")),
                                 rotate=page.rotation, overlay=True)
        tag_image(self.doc, xref, "Graphic")
