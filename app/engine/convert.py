"""Other files to PDF (Word, Excel, PowerPoint, images, web pages, text) and PDF pages to
images. Office files go through Microsoft Office when it is installed (exact layout), else
LibreOffice, else a simple built-in conversion of their text and tables."""
import datetime
import html
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import urllib.parse
import urllib.request

import pymupdf as fitz
from .storage import gc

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
            page.insert_image(box, stream=buf.getvalue(), keep_proportion=True)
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
img { max-width: 100%; }
"""


def html_to_pdf(text, out_path=None, base=None):
    """HTML laid out on A4 pages (MuPDF's HTML engine: text, tables, images, simple CSS).
    A table wider than the sheet goes on sheets turned sideways, and smaller if it still
    does not fit: its columns on the right would be cut away."""
    margin = (40, 46, -40, -46)

    def lay(sheet):
        """The document on pages of this size, and how wide its content really is."""
        story = fitz.Story(html=text, user_css=CSS, archive=base)
        buf = io.BytesIO()
        writer = fitz.DocumentWriter(buf)
        more, wide = 1, 0
        while more:
            dev = writer.begin_page(sheet)
            more, filled = story.place(sheet + margin)
            wide = max(wide, fitz.Rect(filled).x1 - margin[0])
            story.draw(dev)
            writer.end_page()
        writer.close()
        return fitz.open(stream=buf.getvalue(), filetype="pdf"), wide

    doc, wide = lay(A4)
    side = fitz.Rect(0, 0, A4.height, A4.width)
    if wide > A4.width - 80 + 1 and re.search(r"<table\b", text, re.I):
        doc, wide = lay(side)
        if wide > side.width - 80 + 1:
            k = (wide + 80 + 2) / side.width                 # laid out on a bigger sheet, then brought back to A4
            big, _ = lay(fitz.Rect(0, 0, side.width * k, side.height * k))
            doc = fitz.open()
            for p in big:
                doc.new_page(width=side.width, height=side.height).show_pdf_page(side, big, p.number)
    if out_path:
        doc.save(out_path, garbage=gc(doc, 3), deflate=True)
    return doc


def _strip_scripts(text):
    text = re.sub(r"(?is)<(script|style|noscript|iframe|svg)\b.*?</\1>", "", text)
    return re.sub(r"(?is)<link\b[^>]*>", "", text)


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


def url_to_pdf(url, out_path=None):
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    url = ascii_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) CalamoPDF"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        charset = r.headers.get_content_charset()
        final = r.geturl() or url              # after the redirects
    text = _decode_html(raw, charset)
    tmp = tempfile.mkdtemp(prefix="calamo-web-")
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
    text = _strip_scripts(text)
    text = re.sub(r'(<img\b[^>]*?\ssrc=)["\']([^"\']+)["\']', fetch, text, count=40)
    return html_to_pdf(text, out_path, base=tmp)


def mht_to_pdf(path, out_path):
    """A web page saved in a single file (Edge, Chrome, Word): the page and its pictures."""
    import email
    import email.policy
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=email.policy.default)
    page, tmp = None, tempfile.mkdtemp(prefix="calamo-web-")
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
    page = re.sub(r'(<img\b[^>]*?\ssrc=)["\']([^"\']+)["\']', local, _strip_scripts(page))
    html_to_pdf(page, out_path, base=tmp)


def text_to_html(text, markdown=False):
    if markdown:
        out = []
        for line in text.splitlines():
            m = re.match(r"^(#{1,3})\s+(.*)", line)
            if m:
                out.append(f"<h{len(m.group(1))}>{html.escape(m.group(2))}</h{len(m.group(1))}>")
            elif line.strip():
                t = html.escape(line)
                t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
                out.append(f"<p>{t}</p>")
        return "\n".join(out)
    text = re.sub(r"\S{94}(?=\S)", r"\g<0>\n", text)      # a very long word (an address) goes on to the next line
    return f"<pre>{html.escape(text)}</pre>"


# ---------------------------------------------------------------- Office
def _office_com(path, out_path):
    """Microsoft Office (Word / Excel / PowerPoint) prints the file to PDF: exact layout."""
    if sys.platform != "win32":
        return False
    ext = _ext(path)
    if ext in ("doc", "docx", "rtf", "odt"):
        script = ("$w = New-Object -ComObject Word.Application; $w.Visible = $false; $w.DisplayAlerts = 0; "
                  "try { $d = $w.Documents.Open($env:CALAMO_IN, $false, $true); $d.ExportAsFixedFormat($env:CALAMO_OUT, 17); "
                  "$d.Close($false) } finally { $w.Quit() }")
    elif ext in ("xls", "xlsx", "ods", "csv"):
        script = ("$x = New-Object -ComObject Excel.Application; $x.Visible = $false; $x.DisplayAlerts = $false; "
                  "try { $b = $x.Workbooks.Open($env:CALAMO_IN, 0, $true); $b.ExportAsFixedFormat(0, $env:CALAMO_OUT); "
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
    tmp = tempfile.mkdtemp(prefix="calamo-lo-")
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
    from docx.text.run import Run
    d = docx.Document(path)

    def run(el):
        r = Run(el, d)
        t = html.escape(r.text).replace("\t", "&emsp;").replace("\n", "<br>")
        for on, tag in ((r.bold, "b"), (r.italic, "i"), (r.underline, "u")):
            if on and t:
                t = f"<{tag}>{t}</{tag}>"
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

    def paragraph(el):
        p = Paragraph(el, d)
        # every run: also those of links, content controls and text boxes; not what was deleted under review
        text = "".join(run(r) for r in el.iter(qn("w:r"))
                       if not any(a.tag.endswith(("}del", "}moveFrom", "}Fallback")) for a in r.iterancestors()))
        style = (p.style.name or "").lower() if p.style is not None else ""
        m = re.search(r"(heading|titolo)\s*(\d)", style)
        if m:
            n = max(min(int(m.group(2)), 3), 1)
            return f"<h{n}>{text}</h{n}>"
        if style.startswith("title"):
            return f"<h1>{text}</h1>"
        if "list" in style or "elenco" in style:
            return f"<p>• {text}</p>"
        align = {1: "center", 2: "right", 3: "justify"}.get(int(p.alignment) if p.alignment is not None else 0, "left")
        return f'<p style="text-align:{align}">{text or "&nbsp;"}</p>'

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
    return blocks(d.element.body)


def xlsx_to_html(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        rows = [[(c.value, c.number_format if c.value is not None else "") for c in r] for r in ws.iter_rows()]
        rows = [r for r in rows if any(v is not None and str(v).strip() for v, _ in r)]
        if not rows:
            continue
        width = max(max((k + 1 for k, (v, _) in enumerate(r) if v is not None), default=0) for r in rows)
        out.append(f"<h2>{html.escape(ws.title)}</h2><table>")
        for k, r in enumerate(rows):
            tag = "th" if k == 0 else "td"
            r = r[:width] + [(None, "")] * (width - len(r))
            out.append("<tr>" + "".join(f"<{tag}>{html.escape('' if v is None else _fmt(v, nf))}</{tag}>" for v, nf in r) + "</tr>")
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


def csv_to_html(path):
    import csv
    with open(path, "rb") as f:
        text = _decode(f.read())
    first = re.sub(r'"[^"]*"', "", text.split("\n", 1)[0])     # the headings tell the separator: the
    sep = max(";\t,", key=first.count)                         # figures below may have decimal commas
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=sep))
    return "<table>" + "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in rows) + "</table>"


# ---------------------------------------------------------------- any file
def to_pdf(path, out_path):
    """Convert a file to PDF at out_path. Returns how it was converted."""
    try:
        return _to_pdf(path, out_path)
    except (RuntimeError, FileNotFoundError, PermissionError) as e:
        if type(e) is RuntimeError or not isinstance(e, RuntimeError):
            raise
    except Exception:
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
        html_to_pdf(text_to_html(text, ext == "md"), out_path)
        return "text"
    if ext in OFFICE_EXT:
        if _office_com(path, out_path):
            return "office"
        if _libreoffice(path, out_path):
            return "libreoffice"
        if ext == "docx":
            media = tempfile.mkdtemp(prefix="calamo-word-")
            html_to_pdf(docx_to_html(path, media), out_path, base=media)
            return "builtin"
        if ext == "xlsx":
            html_to_pdf(xlsx_to_html(path), out_path)
            return "builtin"
        if ext == "csv":
            html_to_pdf(csv_to_html(path), out_path)
            return "builtin"
        raise RuntimeError(f"Per convertire i file .{ext} serve Microsoft Office o LibreOffice installato.")
    raise RuntimeError(f"Non so convertire i file .{ext} in PDF.")


def files_to_pdf(paths, out_path):
    """Several files (also mixed: images, Word, pages...) in one PDF, in order."""
    if all(_ext(p) in IMAGE_EXT for p in paths):
        images_to_pdf(paths, out_path)
        return {"path": out_path, "how": ["image"] * len(paths)}
    out, how = fitz.open(), []
    tmp = tempfile.mkdtemp(prefix="calamo-conv-")
    for k, p in enumerate(paths):
        one = os.path.join(tmp, f"{k}.pdf")
        how.append(to_pdf(p, one))
        out.insert_pdf(fitz.open(one))
    out.save(out_path, garbage=gc(out, 3), deflate=True)
    return {"path": out_path, "how": how}


# ---------------------------------------------------------------- PDF to images
def pdf_to_images(doc, pages, folder, base, fmt="png", dpi=150):
    fmt = "jpeg" if fmt in ("jpg", "jpeg") else "png"
    paths = []
    width = len(str(max(pages) + 1)) if pages else 1
    for p in pages:
        pix = doc[p].get_pixmap(dpi=int(dpi), alpha=False)
        path = os.path.join(folder, f"{base} - pagina {str(p + 1).zfill(width)}.{'jpg' if fmt == 'jpeg' else 'png'}")
        if fmt == "jpeg":
            pix.save(path, jpg_quality=90)
        else:
            pix.save(path)
        paths.append(path)
    return {"files": paths, "folder": folder}
