"""Other files to PDF (Word, Excel, PowerPoint, images, web pages, text) and PDF pages to
images. Office files go through Microsoft Office when it is installed (exact layout), else
LibreOffice, else a simple built-in conversion of their text and tables."""
import base64
import collections
import datetime
import html
import io
import os
import re
import shutil
import subprocess
import sys
import traceback
import unicodedata
import urllib.parse
import urllib.request
import zipfile

import pymupdf as fitz

from . import lift as LIFT
from . import pages as PG
from .storage import file_error, gc, work_folder

IMAGE_EXT = {"jpg", "jpeg", "png", "bmp", "gif", "tif", "tiff", "webp"}
OFFICE_EXT = {"doc", "docx", "rtf", "odt", "xls", "xlsx", "ods", "csv", "ppt", "pptx", "odp"}
MUPDF_EXT = {"xps", "oxps", "epub", "fb2", "cbz", "mobi", "svg"}
WEB_EXT = {"html", "htm", "xhtml", "mht", "mhtml", "txt", "md"}
ALL_EXT = sorted(IMAGE_EXT | OFFICE_EXT | MUPDF_EXT | WEB_EXT)
A4 = fitz.paper_rect("a4")


def _decode(raw, declared=None):
    """Bytes to text. Without a declared encoding: UTF-8 or UTF-16 when they are, else the Windows
    one (Notepad's "ANSI" and Excel's CSV: read as UTF-8 they would lose every accented letter)."""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "replace")
    if (declared or "").lower() in ("iso-8859-1", "latin1", "latin-1", "us-ascii", "ascii"):
        declared = "cp1252"                    # what browsers do
    try:
        return raw.decode(declared or "utf-8")
    except LookupError:                        # an encoding that does not exist
        return _decode(raw)
    except UnicodeDecodeError:
        return raw.decode(declared or "cp1252", "replace")


def _decode_html(raw, declared=None):
    """A page's text: many only give their encoding inside the page."""
    m = re.search(rb"<meta[^>]*?charset\s*=\s*[\"']?\s*([\w-]+)|<\?xml[^>]*?encoding=[\"']([\w-]+)", raw[:4096], re.I)
    return _decode(raw, declared or (m and (m.group(1) or m.group(2)).decode("ascii", "ignore")))


def _ext(path):
    return os.path.splitext(path)[1].lower().lstrip(".")


# ---------------------------------------------------------------- images
def on_white(im):
    """The picture as on paper: transparent parts white (not black), 16-bit greys kept."""
    from PIL import Image
    if im.mode.startswith("I"):                # 16 bits per pixel: only the top 8 are shown
        im = im.convert("I").point(lambda v: v / 256).convert("L")
    if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        paper = Image.new("RGB", im.size, "white")
        paper.paste(im, mask=im.getchannel("A"))
        return paper
    return im.convert("RGB")


def images_to_pdf(paths, out_path=None, fit="a4"):
    """One page per image: on A4 (portrait or landscape, as the picture) with a margin,
    or a page as big as the picture."""
    from PIL import Image, ImageOps
    out = fitz.open()
    for p in paths:
        try:
            img = Image.open(p)
            frames = getattr(img, "n_frames", 1) if img.format == "TIFF" else 1      # a scan of many pages, not an animation
            ims = []
            for k in range(frames):
                img.seek(k)
                ims.append(on_white(ImageOps.exif_transpose(img)))      # phone photos stand up
        except (OSError, SyntaxError, ValueError) as e:
            if isinstance(e, (FileNotFoundError, PermissionError)):
                raise
            raise RuntimeError(f"“{os.path.basename(p)}” è danneggiato o non è un'immagine che si può leggere.")
        for im in ims:
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
            w, h = im.size
            if fit == "a4":
                page = out.new_page(width=A4.width if h >= w else A4.height, height=A4.height if h >= w else A4.width)
                box = page.rect + (24, 24, -24, -24)
            else:
                dpi = (im.info.get("dpi") or (150, 150))[0] or 150
                page = out.new_page(width=w * 72 / dpi, height=h * 72 / dpi)
                box = page.rect
            # (its shape is kept here: PyMuPDF stretches square pictures)
            k = min(box.width / w, box.height / h)
            x, y = box.x0 + (box.width - w * k) / 2, box.y0 + (box.height - h * k) / 2
            page.insert_image(fitz.Rect(x, y, x + w * k, y + h * k), stream=buf.getvalue(), keep_proportion=False)
    if out_path:
        out.save(out_path, garbage=gc(out, 3), deflate=True)
    return out


# ---------------------------------------------------------------- HTML (web pages, built-in conversions)
CSS = """
body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.35; color: #111; }
h1 { font-size: 18pt; } h2 { font-size: 15pt; } h3 { font-size: 12.5pt; }
table { border-collapse: collapse; margin: 6pt 0; }
td, th { border: 0.6pt solid #888; padding: 2pt 4pt; font-size: 9pt; vertical-align: top; }
td p { margin: 0; } th { background: #eee; } pre { font-family: monospace; font-size: 9pt; white-space: pre-wrap; }
img { max-width: 100%; } code { font-family: monospace; font-size: 95%; } h4, h5, h6 { font-size: 11pt; }
sup { vertical-align: super; font-size: 70%; } sub { vertical-align: sub; font-size: 70%; }
"""


def _tame(text):
    """HTML made for a screen, for a sheet: what is written on one endless line, wider than the
    sheet, beyond its margins, or on a new page from inside a table, would be cut away."""
    def css(m):
        """One style: its rules, without the ones that take the text off the sheet."""
        out = []
        for rule in re.split(r";(?![^(]*\))", html.unescape(m.group(3))):
            name, _, value = (x.strip().lower() for x in rule.partition(":"))
            sizes = [float(n) * {"px": 1, "pt": 4 / 3, "cm": 37.8, "mm": 3.78, "in": 96, "em": 16, "rem": 16, "vw": 8}[u]
                     for n, u in re.findall(r"(-?\d*\.?\d+)\s*(px|pt|cm|mm|in|rem|em|vw)\b", value)]
            if (name in ("position", "top", "left", "right", "bottom")      # (it would be written over the rest)
                    or name == "white-space" and value.startswith("nowrap")
                    or name in ("width", "min-width") and any(n > 680 for n in sizes)
                    or name.startswith(("margin", "padding", "text-indent")) and any(n < 0 or n > 400 for n in sizes)
                    or inside and "break-" in name):
                continue
            out.append(rule.strip())
        return m.group(1) + m.group(2) + html.escape("; ".join(x for x in out if x)) + m.group(2)

    out, inside = [], 0                             # (inside: how many tables it is in)
    for part in re.split(r"(<[a-zA-Z/][^>]*>)", text):
        if part[:1] == "<":
            if re.match(r"(?i)</table\b", part):
                inside = max(inside - 1, 0)
            part = re.sub(r"""(?is)(\bstyle\s*=\s*)(["'])(.*?)\2""", css, part)
            part = re.sub(r"""(?i)(<(?:table|t[dhr]|div|col)\b[^>]*?)\swidth\s*=\s*["']?(\d+)(?:px)?["']?(?=[\s>/])""",
                          lambda m: m.group(1) if int(m.group(2)) > 680 else m.group(0), part)
            if re.match(r"(?i)<table\b", part):
                inside += 1
        out.append(part)
    return "".join(out)


def _one_table(text):
    """No table inside another (MuPDF draws it over its neighbours, a word on each line): the one
    around becomes plain blocks, when what it holds is mostly the one inside; else the one inside does."""
    parts = re.split(r"(?i)(</?(?:table|t[rdh]|thead|tbody|tfoot|caption|colgroup|col)\b[^>]*>)", text)
    tables, open_, of = [], [], {}                 # tables: [the one around, letters, letters in tables inside]
    for k, part in enumerate(parts):
        if k % 2 == 0:
            if open_:
                n = len(re.sub(r"<[^>]*>|\s", "", part))
                tables[open_[-1]][1] += n
                for t in open_[:-1]:
                    tables[t][2] += n
        elif re.match(r"(?i)<table\b", part):
            tables.append([open_[-1] if open_ else None, 0, 0])
            open_.append(len(tables) - 1)
            of[k] = open_[-1]
        elif open_:
            of[k] = open_[-1]
            if re.match(r"(?i)</table\b", part):
                open_.pop()
    around = {t[0] for t in tables if t[0] is not None}
    if not around:
        return text
    plain = set()
    for n, (up, own, inside) in enumerate(tables):    # (from the outside)
        if up is not None and up not in plain or n in around and inside >= own:
            plain.add(n)
    for k, n in of.items():
        if n in plain:
            m = re.match(r"(?i)<(/?)(\w+)", parts[k])
            block = m.group(2).lower() in ("table", "tr", "td", "th", "caption")
            parts[k] = f"<{m.group(1)}div>" if block else ""
    return "".join(parts)


def _letters(text):
    """How many of each letter, written in whatever way."""
    return collections.Counter(re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text)))


def _width(doc, area):
    """How wide the text really is: a long word goes beyond its cell, and the filled area doesn't say it."""
    return max([b[2] - area.x0 for p in doc for kind, b in p.get_bboxlog() if "image" not in kind and b[3] > 10] + [0])


def _pictures(text, base):
    """The pictures of a page, as MuPDF reads them; for one that is not there, the words that describe it."""
    from PIL import Image

    def one(m):
        tag = m.group(0)
        get = lambda name: next((html.unescape(a or b or c) for a, b, c in      # noqa: E731
                                 re.findall(rf"""(?i)\s{name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"']+))""", tag)), "")
        src, alt = get("src").strip(), html.escape(get("alt").strip())
        if re.match(r"(?i)data:image/(png|jpe?g|gif|bmp);base64,", src):
            return tag
        try:
            if src[:5].lower() == "data:":
                raw = urllib.request.urlopen(src).read()
            else:
                name = src
                if base and not (name and os.path.isfile(os.path.join(base, name))):
                    name = urllib.parse.unquote(re.split(r"[?#]", src)[0])
                    name = re.sub(r"(?i)^file:/*(?=/|[a-z]:)", "", name)
                if not base or not name or re.match(r"(?i)[a-z][a-z0-9+.-]+:", name):
                    return alt
                with open(os.path.join(base, name), "rb") as f:
                    raw = f.read()
            if raw[:3] != b"\xff\xd8\xff" and raw[:8] != b"\x89PNG\r\n\x1a\n":        # (WebP, GIF, TIFF, an SVG drawing)
                buf = io.BytesIO()
                if b"<svg" in raw[:2000]:
                    buf.write(fitz.open(stream=raw, filetype="svg")[0].get_pixmap(dpi=200, alpha=False).tobytes("png"))
                else:
                    on_white(Image.open(io.BytesIO(raw))).save(buf, "PNG")
                raw = buf.getvalue()
            with Image.open(io.BytesIO(raw)) as im:
                if min(im.size) < 1:
                    return alt
            data = f' src="data:image/png;base64,{base64.b64encode(raw).decode()}"'
            return re.sub(r"""(?i)\ssrc\s*=\s*("[^"]*"|'[^']*'|[^\s>"']+)""", lambda _: data, tag, count=1)
        except Exception:
            return alt

    return re.sub(r"(?i)<img\b[^>]*>", one, text)


def _links(story):
    """[(area, address)] of what has just been placed: the pieces of a line are one."""
    out = []

    def add(pos):
        to = str(getattr(pos, "href", None) or "")
        if re.match(r"(?i)(https?|mailto|tel|ftp):", to):
            r = fitz.Rect(pos.rect)
            if out and out[-1][1] == to and abs(out[-1][0].y0 - r.y0) < 1 and abs(out[-1][0].x1 - r.x0) < 1:
                out[-1][0].include_rect(r)
            else:
                out.append((r, to))
    story.element_positions(add)
    return out


def _link(page, r, to):
    r = r & page.rect
    if not r.is_empty:
        page.insert_link({"kind": fitz.LINK_URI, "from": r, "uri": to})


def _written(buf):
    """The document just written by MuPDF, the letters of its fonts put right."""
    doc = fitz.open(stream=buf.getvalue(), filetype="pdf")
    for x in {f[0] for page in doc for f in page.get_fonts() if f[2] == "Type0"}:
        PG.far_signs(doc, x)
    return doc


def _flow(text, sheet, area, base, want):
    """The document written by MuPDF page after page, or None when
    it goes wrong. It never ends when a page break comes first, and goes back to the beginning
    after something that does not fit."""
    story, most = fitz.Story(html=text, user_css=CSS, archive=base), 1.05 * sum(want.values()) + 100
    doc, buf, writer = fitz.open(), io.BytesIO(), None
    more, pages, now, links = 1, 0, 0, []
    while more:
        writer = writer or fitz.DocumentWriter(buf)
        dev = writer.begin_page(sheet)
        more, filled = story.place(area)
        links += [(pages, *x) for x in _links(story)] if "href" in text else []
        story.draw(dev)
        writer.end_page()
        pages += 1
        if filled[3] > area.y1 + 60:                  # a row of a table taller than the sheet: it would be cut
            return None
        if not more or pages > 3 and not pages & (pages - 1):
            writer.close()
            doc.insert_pdf(_written(buf))
            buf, writer = io.BytesIO(), None
            before, now = now, sum(sum(_letters(p.get_text()).values()) for p in doc)
            if more and (now == before or now > most):
                return None
    for n, r, to in links:
        _link(doc[n], r, to)
    return doc


def _whole(text, sheet, area, base):
    """The document written on a single endless page, then cut into sheets."""
    ids = []

    def mark(m):
        """A page break: it is taken away, and its place remembered."""
        tag = m.group(0)
        found = {w for w, v in re.findall(r"(?i)break-(before|after)\s*:\s*([\w-]+)", tag) if v.lower() not in ("avoid", "auto", "inherit")}
        if not found:
            return tag
        ids.append(found)
        tag = re.sub(r"""(?i)\sid\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""", "", re.sub(r"(?i)(page-)?break-(before|after)", "x-none", tag))
        return re.sub(r"^<\w+", lambda t: f'{t.group(0)} id="cut-{len(ids) - 1}"', tag)

    text = re.sub(r"<[a-zA-Z][^>]*\bstyle\s*=[^>]*>", mark, text)
    story, doc, buf = fitz.Story(html=text, user_css=CSS, archive=base), fitz.open(), io.BytesIO()
    writer, more, cuts, links = fitz.DocumentWriter(buf), 1, [], []
    while more and len(cuts) < 3:
        more, filled = story.place(fitz.Rect(area.tl, area.x1, 1_000_000))
        filled, here = fitz.Rect(filled), []

        def place(pos):
            m = re.fullmatch(r"cut-(\d+)", str(getattr(pos, "id", None) or ""))
            if m and ("before" in ids[int(m.group(1))] and pos.open_close & 1 or "after" in ids[int(m.group(1))] and pos.open_close & 2):
                here.append(fitz.Rect(pos.rect).y0 if pos.open_close & 1 and "before" in ids[int(m.group(1))] else fitz.Rect(pos.rect).y1)

        story.element_positions(place)
        cuts.append(here)
        links.append(_links(story))
        story.draw(writer.begin_page(fitz.Rect(sheet.tl, sheet.x1, filled.y1 + 1000)))      # (some text may go lower)
        writer.end_page()
    writer.close()
    tall = _written(buf)
    for n, here in enumerate(cuts):
        _slice(doc, tall, n, sheet, area, here, links[n])
    if not len(doc):
        doc.new_page(width=sheet.width, height=sheet.height)
    return doc


def _slice(doc, tall, n, sheet, area, breaks, links=()):
    """Divide a page taller than the sheet into sheets: at its page breaks, and between one line
    of text (or image) and the next."""
    page = tall[n]
    lines = [fitz.Rect(ln["bbox"]) for t in page.get_text("dict", flags=0)["blocks"] for ln in t["lines"]]
    solid = [(b[1] + (b[3] - b[1]) * 0.15, b[3] - (b[3] - b[1]) * 0.15) for b in
             lines + [b for kind, b in page.get_bboxlog() if "image" in kind]]
    solid = sorted(x for x in solid if x[1] - x[0] < area.height)
    top, end, parts, k = area.y0, max([b[3] for _, b in page.get_bboxlog()] + [area.y0 + 2]), [], 0
    breaks = sorted(breaks)
    while top < end - 1:
        cut = min([b for b in breaks if b > top + 2] + [top + area.height])
        while k < len(solid) and solid[k][1] < top - area.height:
            k += 1
        if cut < end:
            up, near = cut, [x for x in solid[k:k + 5000] if x[1] > top and x[0] < cut]
            while any(a < up < b for a, b in near):
                up = min(a for a, b in near if a < up < b)
            if up > top + area.height / 3 or cut in breaks and up > top + 2:
                cut = up
            else:                                     # texts side by side, never a gap for all: where the least is crossed
                cut = min({cut, *(a for a, b in near if a > top + area.height / 2)},
                          key=lambda y: (round(max([min(y - a, b - y) for a, b in near if a < y < b] + [0])), -y))
        parts.append((top, min(cut, end)))
        top = cut

    def middle(b):
        return (b.y0 + b.y1) / 2

    def divide(one, parts):
        """Halve it again and again: each half has less to look through."""
        if len(parts) > 1:
            half = len(parts) // 2
            cut = parts[half][0]
            for some, above in ((parts[:half], True), (parts[half:], False)):
                # a line across the cut (side by side with others, there may be no better place) stays
                # whole, on the side where most of it is
                other = fitz.open()
                other.insert_pdf(one)
                p = other[0]
                across = [b for b in lines if b.y0 < cut < b.y1]
                far = max([b.y1 for b in across] + [cut + 4]) if above else min([b.y0 for b in across] + [cut - 4])
                p.add_redact_annot(fitz.Rect(p.rect.x0, far, p.rect.x1, p.rect.y1) if above else fitz.Rect(p.rect.x0, 0, p.rect.x1, far), fill=False)
                for b in lines:
                    if (middle(b) >= cut and b.y0 <= far) if above else (middle(b) < cut and b.y1 >= far):
                        p.add_redact_annot(fitz.Rect(b.x0, middle(b) - 0.5, b.x1, middle(b) + 0.5), fill=False)
                LIFT.steady(p)
                p.apply_redactions(images=0, graphics=0)
                divide(other, some)
            return
        top, cut = parts[0]
        if any(b[3] > top + 2 and b[1] < cut - 2 for _, b in one[0].get_bboxlog()):
            new = doc.new_page(width=sheet.width, height=sheet.height)
            mine = [b for b in lines if top <= middle(b) < cut]
            clip = fitz.Rect(sheet.x0, min([b.y0 for b in mine if b.y0 > top - 40] + [top]), sheet.x1, max([b.y1 for b in mine if b.y1 < cut + 40] + [cut]))
            new.show_pdf_page(clip + (0, area.y0 - top, 0, area.y0 - top), one, 0, clip=clip)
            for r, to in links:
                if top <= middle(r) < cut:
                    _link(new, r + (0, area.y0 - top, 0, area.y0 - top), to)

    one = fitz.open()
    one.insert_pdf(tall, from_page=n, to_page=n)
    divide(one, parts)


def html_to_pdf(text, out_path=None, base=None):
    """HTML laid out on A4 pages (MuPDF's HTML engine: text, tables, images, simple CSS).
    A table wider than the sheet goes on sheets turned sideways, and smaller if it still
    does not fit: its columns on the right would be cut away."""
    margin = (40, 46, -40, -46)
    text = _one_table(_pictures(text, base))
    want = _letters(html.unescape(re.sub(r"(?is)<head\b.*?</head>|<!--.*?-->|<[^>]*>", " ", text)))

    def lay(sheet):
        """The document on pages of this size, how much of its content is beyond the right margin,
        and how many letters are not there."""
        def lost(doc):
            return sum((want - _letters("".join(p.get_text() for p in doc))).values())
        area = sheet + margin
        doc = _flow(text, sheet, area, base, want)
        gone = doc and lost(doc)
        if doc is None or gone:
            whole = _whole(text, sheet, area, base)
            less = lost(whole)
            if doc is None or less < gone:
                doc, gone = whole, less
        return doc, _width(doc, area) - area.width - 6, gone

    doc, over, gone = lay(A4)
    side = fitz.Rect(0, 0, A4.height, A4.width)
    # (MuPDF doesn't write the letters beyond the margin: if on a much larger sheet they are there, that's why)
    if over > 0 or gone and lay(side * 3)[2] < gone:
        best, k = (gone, 1, doc), 1
        for n in range(7):                             # turned sideways, then laid out on bigger and bigger sheets
            doc, over, gone = lay(fitz.Rect(0, 0, side.width * k, side.height * k))
            best = min(best, (gone, 0 if over <= 0 else 1, doc), key=lambda b: b[:2])
            if over <= 0 and not gone:
                break
            k = max((side.width * k + over + 8) / side.width, k * (1 if not gone and n < 2 else 1.15 if n < 4 else 1.4))
        doc = best[2]
        if doc[0].rect.width > side.width + 1:         # brought back to A4
            big, doc = doc, fitz.open()
            for p in big:
                page = doc.new_page(width=side.width, height=side.height)
                page.show_pdf_page(side, big, p.number)
                for link in p.get_links():
                    _link(page, link["from"] * fitz.Matrix(side.width / p.rect.width, side.height / p.rect.height), link["uri"])
    if out_path:
        doc.save(out_path, garbage=gc(doc, 3), deflate=True)
    return doc


def _strip_scripts(text):
    text = re.sub(r"(?is)<(script|style|noscript|iframe|svg)\b.*?</\1>", "", text)
    return _tame(re.sub(r"(?is)<link\b[^>]*>", "", text))


def ascii_url(url):
    """The address as the network wants it: accented site names and paths, spaces ("perché.it/città 1")."""
    u = urllib.parse.urlsplit(url.strip())
    host = u.hostname or ""
    if not host.isascii():
        host = host.encode("idna").decode("ascii")
    elif ":" in host:
        host = f"[{host}]"
    if u.port:
        host += f":{u.port}"
    if "@" in u.netloc:
        host = u.netloc.rsplit("@", 1)[0] + "@" + host
    safe = "/%:@!$&'()*+,;=~?"
    return urllib.parse.urlunsplit((u.scheme, host, urllib.parse.quote(u.path, safe=safe),
                                    urllib.parse.quote(u.query, safe=safe), ""))


def _whole_links(text, base):
    """The links of a page saved elsewhere: "/contatti" is of its own site."""
    def one(m):
        try:
            return f'{m.group(1)}"{html.escape(urllib.parse.urljoin(base, html.unescape(m.group(3)).strip()))}"'
        except ValueError:
            return m.group(0)
    return re.sub(r"""(?i)(<a\b[^>]*?\shref\s*=\s*)(["'])(?!#)(.*?)\2""", one, text) if re.match("(?i)https?:", base or "") else text


def _web_file(raw, kind, url, out_path):
    """The address of a file, not of a page: a PDF is taken as it is, pictures, texts and Office
    documents are converted. False if it is a page."""
    ext = _ext(urllib.parse.unquote(urllib.parse.urlsplit(url).path))
    if b"%PDF-" in raw[:1024]:
        d = fitz.open(stream=raw, filetype="pdf")
        if d.needs_pass:
            raise RuntimeError("Il PDF di questo indirizzo è protetto da password: scaricalo con il browser e poi aprilo con Calamo.")
        if not len(d):
            raise RuntimeError("Il PDF di questo indirizzo è danneggiato.")
        with open(out_path, "wb") as f:
            f.write(raw)
        return True
    image = next((e for start, e in ((b"\x89PNG", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"), (b"BM", "bmp"), (b"II*\0", "tif"), (b"MM\0*", "tif"))
                  if raw.startswith(start)), "webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else None)
    if image or kind == "text/plain":
        ext = image or (ext if ext in ("md", "csv") else "txt")
    elif kind in ("text/html", "application/xhtml+xml") or ext not in OFFICE_EXT | MUPDF_EXT:
        if b"\0" in raw[:4096] and raw[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            raise RuntimeError("Questo indirizzo non è di una pagina web né di un file che Calamo sa convertire.")
        return False
    src = os.path.join(work_folder("web"), "file." + ext)
    with open(src, "wb") as f:
        f.write(raw)
    files_to_pdf([src], out_path)
    return True


def url_to_pdf(url, out_path=None):
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    url = ascii_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) CalamoPDF"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        charset = r.headers.get_content_charset()
        final, kind = r.geturl() or url, r.headers.get_content_type()              # after the redirects
    if _web_file(raw, kind, final, out_path):
        return
    text = _decode_html(raw, charset)
    tmp = work_folder("web")
    # pictures are fetched (relative addresses from the page's own); the page keeps text, headings, tables

    def fetch(m):
        src = m.group(2)
        try:
            full = urllib.parse.urljoin(final, html.unescape(src))
            if not full.startswith("data:"):
                full = ascii_url(full)
            name = f"img{len(os.listdir(tmp))}" + (os.path.splitext(full.split("?")[0])[1][:5] or ".img")
            req2 = urllib.request.Request(full, headers={"User-Agent": "Mozilla/5.0 CalamoPDF"})
            with urllib.request.urlopen(req2, timeout=10) as r2, open(os.path.join(tmp, name), "wb") as f:
                f.write(r2.read())
            return f'{m.group(1)}"{name}"'
        except Exception:
            return "<img "
    text = _whole_links(_strip_scripts(text), final)
    text = re.sub(r'(<img\b[^>]*?\ssrc=)["\']([^"\']+)["\']', fetch, text, count=40)
    return html_to_pdf(text, out_path, base=tmp)


def mht_to_pdf(path, out_path):
    """A web page saved in a single file (Edge, Chrome, Word): the page and its pictures."""
    import email
    import email.policy
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)
    page, tmp = None, work_folder("web")
    pics = {}
    for part in msg.walk():
        kind = part.get_content_type()
        data = part.get_payload(decode=True)
        if kind == "text/html" and page is None:
            page = _decode_html(data or b"", part.get_content_charset())
            base = str(part.get("Content-Location", "")).strip()
        elif kind.startswith("image/") and data:
            name = f"img{len(pics)}.{kind.split('/')[1].split('+')[0]}"
            with open(os.path.join(tmp, name), "wb") as f:
                f.write(data)
            pics[str(part.get("Content-Location", "")).strip() or name] = name
            if part.get("Content-ID"):
                pics["cid:" + str(part["Content-ID"]).strip("<> ")] = name
    if page is None:
        raise RuntimeError(f"“{os.path.basename(path)}” non contiene una pagina web.")

    def local(m):
        src = html.unescape(m.group(2))
        name = pics.get(src) or pics.get(urllib.parse.urljoin(base, src))
        return f'{m.group(1)}"{name}"' if name else "<img "
    page = re.sub(r'(<img\b[^>]*?\ssrc=)["\']([^"\']+)["\']', local, _whole_links(_strip_scripts(page), base))
    html_to_pdf(page, out_path, base=tmp)


def text_to_html(text, markdown=False):
    if markdown:
        return "\n".join(_md_blocks(text.expandtabs(4).splitlines()))
    text = re.sub(r"\S{94}(?=\S)", r"\g<0>\n", text)      # a very long word (an address) goes on to the next line
    pages = re.sub(r"\f+$", "", text).split("\f")          # (some programs write a sign where a page ends)
    pages = [html.escape("\n".join(line.expandtabs(8) for line in p.split("\n"))) for p in pages]
    return '<div style="page-break-before:always"></div>'.join(f"<pre>{p}</pre>" for p in pages)


def _md_inline(text):
    """The signs of Markdown inside a line: bold, italic, code, links, images."""
    kept = []

    def keep(t):
        kept.append(t)
        return f"\x00{len(kept) - 1}\x00"

    text = re.sub(r"(`+)(.+?)\1(?!`)", lambda m: keep(f"<code>{html.escape(m.group(2).strip())}</code>"), text)
    text = re.sub(r"\\([!-/:-@\[-`{-~])", lambda m: keep(html.escape(m.group(1))), text)
    text = html.escape(text)
    where = r"\(\s*(?:&lt;)?([^\s()]*(?:\([^\s()]*\)[^\s()]*)*?)(?:&gt;)?(?:\s+(?:&quot;|&#x27;).*?(?:&quot;|&#x27;))?\s*\)"
    text = re.sub(r"!\[([^\]]*)\]" + where, lambda m: keep(f'<img src="{m.group(2)}" alt="{m.group(1)}">'), text)
    text = re.sub(r"\[([^\]]+)\]" + where, lambda m: keep(f'<a href="{m.group(2)}">') + m.group(1) + keep("</a>"), text)
    text = re.sub(r"&lt;((?:https?://|mailto:)[^\s&]+(?:&amp;[^\s&]+)*)&gt;", lambda m: keep(f'<a href="{m.group(1)}">{m.group(1)}</a>'), text)
    for sign, tag in ((r"\*\*\*", "b><i"), (r"\*\*", "b"), (r"\*", "i"), ("~~", "s")):
        end = "".join(f"</{t}>" for t in reversed(tag.split("><")))
        text = re.sub(rf"{sign}(?=\S)(.+?)(?<=\S){sign}", lambda m: f"<{tag}>{m.group(1)}{end}", text)       # noqa: B023
    text = re.sub(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", r"<b>\1</b>", text)
    text = re.sub(r"(?<!\w)_(?=\S)(.+?)(?<=\S)_(?!\w)", r"<i>\1</i>", text)
    while "\x00" in text:
        text = re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)
    return text


def _md_blocks(lines):
    """Markdown, block by block: titles, lists one inside the other, tables, code, quotes, paragraphs."""
    out, k = [], 0
    item = r"^( *)([-*+]|\d{1,9}[.)])( +|$)(.*)"
    rule = r"^ {0,3}([-*_])( *\1){2,} *$"
    row = r"^ {0,3}\|?( *:?-+:? *\|)+( *:?-+:? *)?$"

    def cells(line):
        line = re.sub(r"^\||(?<!\\)\|$", "", line.strip())
        return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line)]

    while k < len(lines):
        line = lines[k]
        k += 1
        if not line.strip():
            continue
        m = re.match(r"^ {0,3}(`{3,}|~{3,})(?!.*`)", line)
        if m:                                          # code, as it is written
            end = k
            while end < len(lines) and not re.match(rf"^ {{0,3}}{re.escape(m.group(1))}[`~]* *$", lines[end]):
                end += 1
            out.append("<pre>" + html.escape("\n".join(lines[k:end])) + "</pre>")
            k = end + 1
            continue
        if re.match(r"^ {4}", line):
            end = k
            while end < len(lines) and (not lines[end].strip() or lines[end].startswith("    ")):
                end += 1
            out.append("<pre>" + html.escape("\n".join(t[4:] for t in lines[k - 1:end]).rstrip()) + "</pre>")
            k = end
            continue
        m = re.match(r"^ {0,3}(#{1,6}) +(.*?)( +#+)? *$", line)
        if m:
            n = min(len(m.group(1)), 6)
            out.append(f"<h{n}>{_md_inline(m.group(2))}</h{n}>")
            continue
        if re.match(rule, line):
            out.append("<hr>")
            continue
        if re.match(r"^ {0,3}>", line):
            end = k
            while end < len(lines) and lines[end].strip() and not re.match(r"^ {0,3}(#|```|~~~)", lines[end]):
                end += 1
            out.append('<div style="margin-left:18pt;color:#555">' + "".join(_md_blocks([re.sub(r"^ {0,3}> ?", "", t) for t in lines[k - 1:end]])) + "</div>")
            k = end
            continue
        m = re.match(item, line)
        if m:
            left, kind, start = len(m.group(1)), m.group(2)[-1], m.group(2)[:-1]
            items, loose = [], False
            k -= 1
            while k < len(lines):
                m = re.match(item, lines[k])
                if not m or len(m.group(1)) > left + 1 or m.group(2)[-1] != kind or re.match(rule, lines[k]):
                    break
                inner = len(m.group(1)) + len(m.group(2)) + min(max(len(m.group(3)), 1), 4)
                part = [m.group(4)]
                k += 1
                while k < len(lines):                   # what is under it, further in (or the rest of its paragraph)
                    t = lines[k]
                    if not t.strip():
                        after = next((x for x in lines[k:] if x.strip()), "")
                        if len(after) - len(after.lstrip()) < inner:
                            break
                        loose = True
                    elif len(t) - len(t.lstrip()) < min(inner, left + 2) and (re.match(item, t) or re.match(r"^ {0,3}(#|>|```|~~~)", t) or re.match(rule, t)):
                        break
                    part.append(re.sub(rf"^ {{0,{inner}}}", "", t))
                    k += 1
                box = re.match(r"\[([ xX])\] +", part[0])
                if box:
                    part[0] = part[0][box.end():]
                body = _md_blocks(part)
                body[:1] = [re.sub(r"^<p>(.*)</p>$", r"\1", t, flags=re.S) for t in body[:1]]
                items.append(("☐ " if box and box.group(1) == " " else "☑ " if box else "") + "".join(body))
                while k < len(lines) and not lines[k].strip() and k + 1 < len(lines) and re.match(item, lines[k + 1]) and len(re.match(item, lines[k + 1]).group(1)) <= left + 1:
                    k += 1
            tag, first = ("ul", "") if kind in "-*+" else ("ol", f' start="{int(start)}"')
            out.append(f"<{tag}{first}>" + "".join(f"<li>{t}</li>" for t in items) + f"</{tag}>")
            continue
        if "|" in line and k < len(lines) and re.match(row, lines[k]) and len(cells(line)) == len(cells(lines[k])):
            sides = ["center" if c[:1] == ":" and c[-1:] == ":" else "right" if c[-1:] == ":" else "left" for c in cells(lines[k])]
            k += 1
            rows = [("th", cells(line))]
            while k < len(lines) and "|" in lines[k] and lines[k].strip():
                rows.append(("td", cells(lines[k])))
                k += 1
            out.append("<table>" + "".join("<tr>" + "".join(f'<{tag} style="text-align:{side}">{_md_inline(c)}</{tag}>' for c, side in
                                                            zip(r + [""] * len(sides), sides)) + "</tr>" for tag, r in rows) + "</table>")
            continue
        part = [line.strip()]                          # a paragraph: its lines are one text
        broken = [bool(re.search(r"( {2,}|\\)$", line))]
        level = 0
        while k < len(lines) and lines[k].strip():
            t = lines[k]
            m = re.match(r"^ {0,3}(=+|-+) *$", t)
            if m:
                level, k = 1 if m.group(1)[0] == "=" else 2, k + 1
                break
            if re.match(r"^ {0,3}(#{1,6} |>|```|~~~)", t) or re.match(rule, t) or re.match(r"^ {0,3}([-*+]|1[.)]) ", t):
                break
            part.append(t.strip())
            broken.append(bool(re.search(r"( {2,}|\\)$", t)))
            k += 1
        text = "".join(re.sub(r"\\$", "", t) + ("\x01" if b else " ") for t, b in zip(part, broken))
        text = _md_inline(text.rstrip(" \x01")).replace("\x01", "<br>")
        out.append(f"<h{level}>{text}</h{level}>" if level else f"<p>{text}</p>")
    return out


# ---------------------------------------------------------------- Office
def _office_com(path, out_path):
    """Microsoft Office (Word / Excel / PowerPoint) prints the file to PDF: exact layout. The 'x'
    is a password: a file that has none ignores it, one that has another fails at once instead of
    asking for it in a window that nobody sees."""
    if sys.platform != "win32":
        return False
    ext = _ext(path)
    if ext in ("doc", "docx", "rtf", "odt"):
        script = ("$w = New-Object -ComObject Word.Application; $w.Visible = $false; $w.DisplayAlerts = 0; "
                  "try { $d = $w.Documents.Open($env:CALAMO_IN, $false, $true, $false, 'x'); $d.ExportAsFixedFormat($env:CALAMO_OUT, 17); "
                  "$d.Close($false) } finally { $w.Quit() }")
    elif ext in ("xls", "xlsx", "ods"):
        script = ("$x = New-Object -ComObject Excel.Application; $x.Visible = $false; $x.DisplayAlerts = $false; "
                  "try { $b = $x.Workbooks.Open($env:CALAMO_IN, 0, $true, 5, 'x'); $b.ExportAsFixedFormat(0, $env:CALAMO_OUT); "
                  "$b.Close($false) } finally { $x.Quit() }")
    elif ext in ("ppt", "pptx", "odp"):
        script = ("$p = New-Object -ComObject PowerPoint.Application; "
                  "try { $s = $p.Presentations.Open($env:CALAMO_IN, $true, $false, $false); $s.SaveAs($env:CALAMO_OUT, 32); "
                  "$s.Close() } finally { $p.Quit() }")
    else:
        return False
    env = dict(os.environ, CALAMO_IN=os.path.abspath(path), CALAMO_OUT=os.path.abspath(out_path))
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env, timeout=180,
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return False
    return os.path.exists(out_path) and os.path.getsize(out_path) > 0


def _locked(path):
    """An Office file that asks for a password to be opened: nobody is there to answer."""
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:2] == b"PK":                       # (LibreOffice: the zip says which of its parts are encrypted)
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                return b"encryption-data" in z.read("META-INF/manifest.xml")
        except (KeyError, zipfile.BadZipFile, RuntimeError):
            return False
    return raw[:4] == b"\xd0\xcf\x11\xe0" and "EncryptedPackage".encode("utf-16-le") in raw


def _soffice():
    for p in (shutil.which("soffice"), r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe", "/usr/bin/soffice", "/usr/bin/libreoffice"):
        if p and os.path.exists(p):
            return p
    return None


def _libreoffice(path, out_path):
    exe = _soffice()
    if not exe:
        return False
    tmp = work_folder("lo")
    try:
        subprocess.run([exe, "--headless", "--convert-to", "pdf", "--outdir", tmp, path], timeout=180,
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        made = os.path.join(tmp, os.path.splitext(os.path.basename(path))[0] + ".pdf")
        if os.path.exists(made):
            shutil.move(made, out_path)
            return True
    except Exception:
        pass
    return False


def docx_to_html(path, media):
    """The text of a Word file with its headings, tables and pictures (saved in the folder `media`)."""
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from .looks import SIGNS
    d = docx.Document(path)

    new = '<div style="page-break-before:always"></div>'
    notes = {}                                 # {number in the file: number shown}

    def has(props, tag):
        """A switch of the format (bold, italic...): there, and not turned off."""
        x = props.find(qn(tag)) if props is not None else None
        return x is not None and x.get(qn("w:val")) not in ("0", "false", "off", "none")

    named = {x.get(qn("w:styleId")): x.find(qn("w:rPr")) for x in d.styles.element.iterchildren(qn("w:style"))}

    def on(look, tag):
        """The same for a run: its own format, else the one of its named style (Strong, Emphasis)."""
        style = look.find(qn("w:rStyle"))
        return has(look if look.find(qn(tag)) is not None or style is None else named.get(style.get(qn("w:val"))), tag)

    def words(el):
        out = ""
        for x in el.iterchildren():
            tag, kind = x.tag.rpartition("}")[2], x.get(qn("w:type"))
            if tag == "t":
                out += html.escape(x.text or "")
            elif tag in ("tab", "ptab"):
                out += "&emsp;"
            elif tag in ("br", "cr"):
                out += "\f" if kind == "page" else "<br>"
            elif tag == "noBreakHyphen":
                out += "-"
            elif tag == "sym":
                c = chr(int(x.get(qn("w:char")) or "2022", 16))
                out += SIGNS.get(c) or (c if ord(c) < 0xE000 else "•")
            elif tag == "footnoteReference":
                out += f"<sup>{notes.setdefault(x.get(qn('w:id')), len(notes) + 1)}</sup>"
        return out

    def run(el):
        t, look = words(el), el.rPr
        if t and has(look, "w:vanish"):
            return ""
        if t.strip("\f") and look is not None:
            css = ""
            for tag, key, form in (("w:color", "color", lambda v: "#" + v if re.fullmatch("[0-9A-Fa-f]{6}", v) else ""),
                                   ("w:sz", "font-size", lambda v: f"{float(v) / 2:g}pt")):
                x = look.find(qn(tag))
                v = form(x.get(qn("w:val")) or "0") if x is not None else ""
                css += f"{key}:{v};" if v and v != "0pt" else ""
            low = look.find(qn("w:vertAlign"))
            low = low.get(qn("w:val")) if low is not None else ""
            tags = [t_ for t_, yes in (("b", on(look, "w:b")), ("i", on(look, "w:i")), ("u", on(look, "w:u")), ("s", on(look, "w:strike")),
                                      ("sup", low == "superscript"), ("sub", low == "subscript")) if yes]
            t = "\f".join("".join(f"<{x}>" for x in tags) + (f'<span style="{css}">{part}</span>' if css else part)
                          + "".join(f"</{x}>" for x in reversed(tags)) if part else "" for part in t.split("\f"))
        for blip in el.iter(qn("a:blip")):
            part = d.part.related_parts.get(blip.get(qn("r:embed")))
            if part is not None and any(blip.iterancestors(qn("w:r"))) and next(blip.iterancestors(qn("w:r"))) is el:
                name = f"img{len(os.listdir(media))}.png"
                try:
                    from PIL import Image
                    im = Image.open(io.BytesIO(part.blob))
                    im.save(os.path.join(media, name))
                except Exception:              # a drawing of Windows (WMF, EMF): it can't be shown
                    continue
                size = next(blip.iterancestors(qn("wp:inline"), qn("wp:anchor")), None)
                ext = size.find(qn("wp:extent")) if size is not None else None
                wide = min(int(ext.get("cx")) / 12700, 515) if ext is not None else min(im.width * 0.75, 515)
                t += f'<img src="{name}" style="width:{wide:.0f}pt">'
        return t

    counts = {}                                 # {list: (how many at each level, the ones already begun)}

    def mark(p):
        """(sign or number, level, format of the level) of a paragraph of a list, as Word would write it."""
        own = p._p.pPr.numPr if p._p.pPr is not None else None
        style = p.style
        while own is None and style is not None:       # the list may come with the style
            own = style.element.pPr.numPr if style.element.pPr is not None else None
            style = style.base_style
        if own is None or own.numId is None or not own.numId.val:
            return None
        num, level = own.numId.val, own.ilvl.val if own.ilvl is not None else 0
        try:
            root = d.part.numbering_part.element
        except (KeyError, NotImplementedError):
            return None
        val = lambda el, tag: next((x.get(qn("w:val")) for x in el.iterchildren(qn(tag))), None) if el is not None else None      # noqa: E731
        this = next((n for n in root.iterchildren(qn("w:num")) if n.get(qn("w:numId")) == str(num)), None)
        base = next((a for a in root.iterchildren(qn("w:abstractNum")) if a.get(qn("w:abstractNumId")) == val(this, "w:abstractNumId")), None)
        if base is None:
            return None
        levels = {int(x.get(qn("w:ilvl"))): x for x in base.iterchildren(qn("w:lvl"))}
        first = {k: int(val(x, "w:start") or 1) for k, x in levels.items()}
        over = set()                               # the levels that start again
        for o in this.iterchildren(qn("w:lvlOverride")):
            k = int(o.get(qn("w:ilvl")))
            levels.update({k: x for x in o.iterchildren(qn("w:lvl"))})
            start = val(o, "w:startOverride")
            if start is not None:
                first[k], over = int(start), over | {k}
        kind = val(levels.get(level), "w:numFmt")
        if kind == "none" or level not in levels:
            return None
        # lists made from the same one go on counting together; one that starts again does it once
        count, used = counts.setdefault(val(this, "w:abstractNumId"), ({}, set()))
        if level in over and (num, level) not in used:
            count.pop(level, None)
        used.add((num, level))
        count[level] = count.get(level, first.get(level, 1) - 1) + 1
        for k in [k for k in count if k > level]:
            del count[k]
        if kind == "bullet":
            return "•", level, levels[level].find(qn("w:pPr"))
        sign = re.sub(r"%(\d)", lambda m: _number(count.get(int(m.group(1)) - 1, first.get(int(m.group(1)) - 1, 1)),
                                                  val(levels.get(int(m.group(1)) - 1), "w:numFmt")), val(levels[level], "w:lvlText") or "")
        return sign, level, levels[level].find(qn("w:pPr"))

    def linked(el, text):
        link = next(el.iterancestors(qn("w:hyperlink")), None)
        rel = d.part.rels.get(link.get(qn("r:id"))) if link is not None else None
        if rel is None or not rel.is_external or not text or "\f" in text:
            return text
        return f'<a href="{html.escape(rel.target_ref)}">{text}</a>'

    def paragraph(el):
        p = Paragraph(el, d)
        # every run: also those of links, content controls and text boxes; not what was deleted under review
        text = "".join(linked(r, run(r)) for r in el.iter(qn("w:r"))
                       if not any(a.tag.endswith(("}del", "}moveFrom", "}Fallback")) for a in r.iterancestors()))
        # a page break inside it: what follows is on the next page
        pages, props = text.split("\f"), el.pPr
        style = (p.style.name or "").lower() if p.style is not None else ""
        first = new if has(props, "w:pageBreakBefore") else ""
        if len(pages) > 1 and not "".join(pages).strip():
            return first + new * (len(pages) - 1)
        sign = mark(p)
        out = [_paragraph(p, props, style, sign if k == 0 else None, t) for k, t in enumerate(pages) if t.strip() or len(pages) == 1 or 0 < k < len(pages) - 1]
        return first + (new.join(out) if len(out) == len(pages) else (new if not pages[0].strip() else "") + new.join(out) + (new if not pages[-1].strip() else ""))

    def far(p, sign):
        """How far from the margin a paragraph begins, in points."""
        chain, style = [p._p.pPr, sign[2] if sign else None], p.style
        while style is not None:
            chain.append(style.element.pPr)
            style = style.base_style
        for props in chain:
            ind = props.find(qn("w:ind")) if props is not None else None
            v = ind is not None and (ind.get(qn("w:left")) or ind.get(qn("w:start")))
            if v and re.fullmatch(r"-?\d+", v):
                return max(min(int(v) / 20, 250), 0)
        return 36 * (sign[1] + 1) if sign else 0

    def _paragraph(p, props, style, sign, text):
        m = re.search(r"(heading|titolo)\s*(\d)", style)
        if m or style.startswith("title"):
            n = max(min(int(m.group(2)), 3), 1) if m else 1
            return f"<h{n}>{html.escape(sign[0]) + ' ' if sign and sign[0] != '•' else ''}{text}</h{n}>"
        if not sign and re.search(r"(list|elenco) (bullet|puntato)|punto elenco", style):
            sign = "•", 0, None
        if sign:
            return f'<p style="margin:2pt 0 2pt {max(far(p, sign) - 18, 0):.0f}pt">{html.escape(sign[0])} {text}</p>'
        jc = props.find(qn("w:jc")) if props is not None else None
        align = {"center": "center", "right": "right", "end": "right", "both": "justify", "distribute": "justify"}.get(
            jc.get(qn("w:val")) if jc is not None else "", "left")
        left = far(p, None)
        return f'<p style="text-align:{align}{f";margin-left:{left:.0f}pt" if left else ""}">{text or "&nbsp;"}</p>'

    def table(el):
        rows, seen = [], set()
        for row in Table(el, d).rows:
            cells = []
            for c in row.cells:                # a merged cell comes back once per place it takes
                if c._tc in seen:
                    if cells and cells[-1][0] is c._tc:
                        cells[-1][2] += 1
                    else:
                        cells.append([c._tc, "", 1])
                else:
                    seen.add(c._tc)
                    cells.append([c._tc, blocks(c._tc), 1])
            rows.append("<tr>" + "".join(f'<td{f" colspan={n}" if n > 1 else ""}>{t}</td>' for _, t, n in cells) + "</tr>")
        return "<table>" + "".join(rows) + "</table>"

    def blocks(parent):
        out = []
        for child in parent.iterchildren():
            if child.tag == qn("w:p"):
                out.append(paragraph(child))
            elif child.tag == qn("w:tbl"):
                out.append(table(child))
            elif child.tag in (qn("w:sdt"), qn("w:sdtContent"), qn("w:ins")):      # index, fields to fill in
                out.append(blocks(child))
        return "\n".join(out)
    def around(which):
        """The header or the footer of the document, once: a web page has none."""
        part = getattr(d.sections[0], which)
        text = "" if part.is_linked_to_previous else blocks(part._element)
        return text if re.sub(r"<(?!img)[^>]+>|&nbsp;|\s", "", text) else ""

    def footnotes():
        """The footnotes, at the end."""
        part = next((r.target_part for r in d.part.rels.values() if r.reltype.endswith("/footnotes")), None)
        if part is None:
            return ""
        from docx.oxml import parse_xml
        out = []
        for n in parse_xml(part.blob).iterchildren(qn("w:footnote")):
            text, shown = " ".join("".join(t.text or "" for t in q.iter(qn("w:t"))) for q in n.iter(qn("w:p"))), notes.get(n.get(qn("w:id")))
            if text.strip() and shown:
                out.append((shown, f'<p style="font-size:9pt">{shown}. {html.escape(text.strip())}</p>'))
        out = [t for _, t in sorted(out)]
        return "<hr>" + "".join(out) if out else ""
    return "\n".join(x for x in (around("header"), blocks(d.element.body), footnotes(), around("footer")) if x).replace(
        new + "\n" + new, new + "<p>&nbsp;</p>" + new)


def _number(n, kind):
    """A number as the lists of Word write it."""
    if kind in ("lowerLetter", "upperLetter"):
        t = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)
    elif kind in ("lowerRoman", "upperRoman"):
        t = ""
        for v, r in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
            t += r * (n // v)
            n %= v
    else:
        return f"{n:02d}" if kind == "decimalZero" else str(n)
    return t.upper() if kind.startswith("upper") else t


def xlsx_to_html(path):
    import openpyxl
    from openpyxl.utils import column_index_from_string
    big = os.path.getsize(path) > 3_000_000       # (reading it all, to know what is hidden, would take minutes)
    wb = openpyxl.load_workbook(path, data_only=True, read_only=big)
    plain = None
    out = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        rows = [[(c.value, c.number_format if c.value is not None else "") for c in r] for r in ws.iter_rows()]
        if not big:
            # a formula whose result is not in the file (written by a program) is shown as it is
            plain = plain or openpyxl.load_workbook(path)
            for r, line in enumerate(plain[ws.title].iter_rows()):
                for c, x in enumerate(line):
                    if x.data_type == "f" and rows[r][c][0] is None:
                        rows[r][c] = (x.value if isinstance(x.value, str) else getattr(x.value, "text", ""), "")
            away = set()
            for key, dim in ws.column_dimensions.items():
                if dim.hidden:
                    a = dim.min or column_index_from_string(key)
                    away.update(range(a, (dim.max or a) + 1))
            rows = [[x for c, x in enumerate(r, 1) if c not in away] for k, r in enumerate(rows, 1) if not ws.row_dimensions[k].hidden]
        rows = [r for r in rows if any(v is not None and str(v).strip() for v, _ in r)]
        if not rows:
            continue
        width = max(max((k + 1 for k, (v, _) in enumerate(r) if v is not None), default=0) for r in rows)
        out.append(f"<h2>{html.escape(ws.title)}</h2><table>")
        for k, r in enumerate(rows):
            tag = "th" if k == 0 else "td"
            r = r[:width] + [(None, "")] * (width - len(r))
            out.append("<tr>" + "".join(f"<{tag}>{_cell('' if v is None else _fmt(v, nf))}</{tag}>" for v, nf in r) + "</tr>")
        out.append("</table>")
    return "\n".join(out)


def _fmt(v, number_format=""):
    """A cell's value written the Italian way."""
    if isinstance(v, bool):
        return "VERO" if v else "FALSO"
    if isinstance(v, (int, float)):
        nf = re.sub(r'"[^"]*"|\[[^\]]*\]', "", (number_format or "").split(";")[0])
        percent = "%" in nf
        m = re.search(r"\.(0+)", nf)
        x = v * 100 if percent else v
        places = len(m.group(1)) if m else 0 if x == int(x) or percent and "0" in nf else 2
        t = f"{x:,.{places}f}".replace(",", "X").replace(".", ",")
        t = t.replace("X", "." if "#,##" in nf or places and not percent else "")
        return t + ("%" if percent else " €" if "€" in (number_format or "") else "")
    if isinstance(v, datetime.datetime):
        return v.strftime("%d/%m/%Y" if not (v.hour or v.minute or v.second) else "%d/%m/%Y %H:%M")
    if isinstance(v, datetime.date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, datetime.time):
        return v.strftime("%H:%M:%S" if v.second else "%H:%M")
    if isinstance(v, datetime.timedelta):
        s = round(v.total_seconds())
        return f"{s // 3600}:{s % 3600 // 60:02d}" + (f":{s % 60:02d}" if s % 60 else "")
    return str(v)


def _cell(text):
    """The text of a cell, with its own lines."""
    return html.escape(text.strip("\r\n")).replace("\r\n", "\n").replace("\n", "<br>")


def csv_to_html(path):
    import csv
    with open(path, "rb") as f:
        text = _decode(f.read())
    first = re.sub(r'"[^"]*"', "", text.split("\n", 1)[0])     # the headings tell the separator: the
    sep = max(";\t,", key=first.count)                         # figures below may have decimal commas
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=sep))
    return "<table>" + "".join("<tr>" + "".join(f"<td>{_cell(c)}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


# ---------------------------------------------------------------- any file
def to_pdf(path, out_path):
    """Convert a file to PDF at out_path. Returns how it was converted."""
    try:
        return _to_pdf(path, out_path)
    except (RuntimeError, FileNotFoundError, PermissionError) as e:
        if type(e) is RuntimeError or not isinstance(e, RuntimeError):
            raise
    except Exception as e:
        if isinstance(file_error(e), OSError) and not isinstance(e, OSError):         # it cannot be written, not read
            raise
        traceback.print_exc()
    raise RuntimeError(f"“{os.path.basename(path)}” è danneggiato o non è un vero file .{_ext(path)}: non riesco a leggerlo.")


def _to_pdf(path, out_path):
    ext = _ext(path)
    if ext == "pdf":
        shutil.copyfile(path, out_path)
        return "pdf"
    if ext in IMAGE_EXT:
        images_to_pdf([path], out_path)
        return "image"
    if ext in MUPDF_EXT:
        d = fitz.open(path)
        conv = fitz.open("pdf", d.convert_to_pdf())
        conv.save(out_path, garbage=gc(conv), deflate=True)
        return "mupdf"
    if ext in ("html", "htm", "xhtml"):
        with open(path, "rb") as f:
            raw = f.read()
        html_to_pdf(_strip_scripts(_decode_html(raw)), out_path, base=os.path.dirname(os.path.abspath(path)))
        return "html"
    if ext in ("mht", "mhtml"):
        mht_to_pdf(path, out_path)
        return "html"
    if ext in ("txt", "md"):
        with open(path, "rb") as f:
            text = _decode(f.read()).replace("\r\n", "\n")
        html_to_pdf(text_to_html(text, ext == "md"), out_path, base=os.path.dirname(os.path.abspath(path)))
        return "text"
    if ext == "csv":                           # (Office and LibreOffice take only the comma for a separator)
        html_to_pdf(csv_to_html(path), out_path)
        return "text"
    if ext in OFFICE_EXT:
        if _locked(path):
            raise RuntimeError(f"“{os.path.basename(path)}” è protetto da password: aprilo con il suo programma, togli la password e riprova.")
        if _office_com(path, out_path):
            return "office"
        if _libreoffice(path, out_path):
            return "libreoffice"
        if ext == "docx":
            media = work_folder("word")
            html_to_pdf(docx_to_html(path, media), out_path, base=media)
            return "builtin"
        if ext == "xlsx":
            html_to_pdf(xlsx_to_html(path), out_path)
            return "builtin"
        raise RuntimeError(f"Per convertire i file .{ext} serve Microsoft Office o LibreOffice installato.")
    raise RuntimeError(f"Non so convertire i file .{ext} in PDF.")


def files_to_pdf(paths, out_path):
    """Several files (also mixed: images, Word, pages...) in one PDF, in order."""
    if all(_ext(p) in IMAGE_EXT for p in paths):
        images_to_pdf(paths, out_path)
        return {"path": out_path, "how": ["image"] * len(paths)}
    out, how = fitz.open(), []
    tmp = work_folder("conv")
    for k, p in enumerate(paths):
        one = os.path.join(tmp, f"{k}.pdf")
        how.append(to_pdf(p, one))
        out.insert_pdf(fitz.open(one))
    out.save(out_path, garbage=gc(out, 3), deflate=True)
    return {"path": out_path, "how": how}


# ---------------------------------------------------------------- PDF to images
def pdf_to_images(doc, pages, folder, base, fmt="png", dpi=150, progress=None):
    fmt = "jpeg" if fmt in ("jpg", "jpeg") else "png"
    paths = []
    width = len(str(max(pages) + 1)) if pages else 1
    for i, p in enumerate(pages):
        if progress:
            try:
                progress(i, len(pages))
            except Exception:                       # stopped by the user: nothing is left half done
                for path in paths:
                    os.remove(path)
                raise
        pix = doc[p].get_pixmap(dpi=int(dpi), alpha=False)
        name, ext, k = f"{base} - pagina {str(p + 1).zfill(width)}", "jpg" if fmt == "jpeg" else "png", 2
        path = os.path.join(folder, f"{name}.{ext}")
        while os.path.exists(path):                 # never over a file that is there already
            path, k = os.path.join(folder, f"{name} ({k}).{ext}"), k + 1
        if fmt == "jpeg":
            pix.save(path, jpg_quality=90)
        else:
            pix.save(path)
        paths.append(path)
    return {"files": paths, "folder": folder}
