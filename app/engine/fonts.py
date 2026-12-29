"""Font resolution: reuse the PDF's embedded fonts when they can render the new
text, otherwise fall back to the closest installed Windows font."""
import os
import re
import struct

import pymupdf as fitz

WIN_FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

# family keyword -> (regular, bold, italic, bold-italic, css family)
FAMILIES = {
    "times": ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf", "Times New Roman"),
    "arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf", "Arial"),
    "helvetica": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf", "Arial"),
    "calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf", "Calibri"),
    "cambria": ("cambria.ttc", "cambriab.ttf", "cambriai.ttf", "cambriaz.ttf", "Cambria"),
    "georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf", "Georgia"),
    "verdana": ("verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf", "Verdana"),
    "tahoma": ("tahoma.ttf", "tahomabd.ttf", "tahoma.ttf", "tahomabd.ttf", "Tahoma"),
    "trebuchet": ("trebuc.ttf", "trebucbd.ttf", "trebucit.ttf", "trebucbi.ttf", "Trebuchet MS"),
    "courier": ("cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf", "Courier New"),
    "consolas": ("consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf", "Consolas"),
    "segoe": ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf", "Segoe UI"),
    "garamond": ("GARA.TTF", "GARABD.TTF", "GARAIT.TTF", "GARABD.TTF", "Garamond"),
    "bookantiqua": ("BKANT.TTF", "ANTQUAB.TTF", "ANTQUAI.TTF", "ANTQUABI.TTF", "Book Antiqua"),
    "century": ("GOTHIC.TTF", "GOTHICB.TTF", "GOTHICI.TTF", "GOTHICBI.TTF", "Century Gothic"),
    "palatino": ("pala.ttf", "palab.ttf", "palai.ttf", "palabi.ttf", "Palatino Linotype"),
    "candara": ("Candara.ttf", "Candarab.ttf", "Candarai.ttf", "Candaraz.ttf", "Candara"),
    "constantia": ("constan.ttf", "constanb.ttf", "constani.ttf", "constanz.ttf", "Constantia"),
    "corbel": ("corbel.ttf", "corbelb.ttf", "corbeli.ttf", "corbelz.ttf", "Corbel"),
}
# free fonts drawn with the widths of those of Office (LibreOffice, Google Docs, Linux)
ALIKE = {"carlito": "calibri", "caladea": "cambria", "gelasio": "georgia", "liberationserif": "times", "tinos": "times",
         "arimo": "arial", "cousine": "courier"}
# Names offered in the UI font picker
UI_FAMILIES = ["Originale", "Arial", "Times New Roman", "Calibri", "Cambria", "Georgia",
               "Verdana", "Segoe UI", "Courier New", "Garamond", "Palatino Linotype",
               "Century Gothic", "Ink Free", "Segoe Print", "Segoe Script"]
SCRIPT_FONTS = {"Ink Free": "Inkfree.ttf", "Segoe Print": ("segoepr.ttf", "segoeprb.ttf"),
                "Segoe Script": ("segoesc.ttf", "segoescb.ttf")}

_font_cache = {}


def clean_name(name):
    name = re.sub(r"^[A-Z]{6}\+", "", name or "")
    return name


def _bare(name):
    """A font name without what changes from one list to the other ("Georgia Regular", "Georgia")."""
    return re.sub(r"(regular|book|roman|normal|mt|ps)+$", "", re.sub(r"[^a-z0-9]", "", clean_name(name).lower()))


def style_from(name, flags):
    low = name.lower()
    bold = bool(flags & 16) or "bold" in low or "black" in low or "heavy" in low or "semibold" in low
    italic = bool(flags & 2) or "italic" in low or "oblique" in low
    serif = bool(flags & 4)
    mono = bool(flags & 8)
    return bold, italic, serif, mono


def family_key(name, serif=False, mono=False):
    low = re.sub(r"[^a-z]", "", clean_name(name).lower())
    for other, key in ALIKE.items():
        if other in low:
            return key
    for key in FAMILIES:
        if key in low:
            return key
    # the name wins over the flags: text written by PyMuPDF (Nimbus Sans...) is flagged serif
    if re.search(r"mono(?!type)", low):
        return "courier"                            # DejaVu Sans Mono
    if "sans" in low or "grotesk" in low or "gothic" in low:
        return "arial"
    if "roman" in low or "serif" in low and "sans" not in low:
        return "times"
    if mono or "code" in low:
        return "courier"
    if serif or "minion" in low or "baskerville" in low or "book" in low:
        return "times"
    return "arial"


def css_family(name, flags):
    if name in SCRIPT_FONTS or name in [f[4] for f in FAMILIES.values()]:
        return name
    bold, italic, serif, mono = style_from(clean_name(name), flags)
    return FAMILIES[family_key(name, serif, mono)][4]


def _load(path):
    if path not in _font_cache:
        _font_cache[path] = fitz.Font(fontfile=path)
    return _font_cache[path]


def system_font(family_or_name, bold=False, italic=False, serif=False, mono=False):
    """Return (fitz.Font, css family) for a UI family name or a PDF font name."""
    if family_or_name in SCRIPT_FONTS:
        files = SCRIPT_FONTS[family_or_name]
        if isinstance(files, tuple):
            files = files[1] if bold else files[0]
        path = os.path.join(WIN_FONTS, files)
        if os.path.exists(path):
            return _load(path), family_or_name
    key = None
    for k, v in FAMILIES.items():
        if v[4] == family_or_name:
            key = k
    if key is None:
        key = family_key(family_or_name, serif, mono)
    files = FAMILIES[key]
    idx = (1 if bold else 0) + (2 if italic else 0)
    for candidate in (files[idx], files[0]):
        path = os.path.join(WIN_FONTS, candidate)
        if os.path.exists(path):
            return _load(path), files[4]
    # last resort: built-in Base14
    base = {"times": "tiro", "courier": "cour"}.get(key, "helv")
    base = {"tiro": ("tiro", "tibo", "tiit", "tibi"), "cour": ("cour", "cobo", "coit", "cobi"),
            "helv": ("helv", "hebo", "heit", "hebi")}[base][idx]
    return fitz.Font(base), files[4]


def can_write(font, text):
    try:
        return all(font.has_glyph(ord(c)) for c in text if not c.isspace())
    except Exception:
        return False


# ---------------------------------------------------------------------- fonts of a PDF, made usable
def _tounicode(doc, xref):
    """{code: character} from the font's ToUnicode table (one character per code only)."""
    kind, val = doc.xref_get_key(xref, "ToUnicode")
    if kind != "xref":
        return {}
    s = (doc.xref_stream(int(val.split()[0])) or b"").decode("latin-1")
    out = {}

    def put(code, dst):
        try:
            t = bytes.fromhex(dst if len(dst) % 2 == 0 else "0" + dst)
            t = t.decode("utf-16-be") if len(t) > 1 else t.decode("latin-1")
        except (ValueError, UnicodeDecodeError):
            return
        if len(t) == 1 and ord(t) >= 32:
            out[code] = t
    for body in re.findall(r"beginbfchar(.*?)endbfchar", s, re.S):
        for a, b in re.findall(r"<\s*([0-9A-Fa-f]+)\s*>\s*<\s*([0-9A-Fa-f]+)\s*>", body):
            put(int(a, 16), b)
    for body in re.findall(r"beginbfrange(.*?)endbfrange", s, re.S):
        for a, b, lst, dst in re.findall(r"<\s*([0-9A-Fa-f]+)\s*>\s*<\s*([0-9A-Fa-f]+)\s*>\s*(?:\[(.*?)\]|<\s*([0-9A-Fa-f]+)\s*>)", body, re.S):
            lo, hi = int(a, 16), min(int(b, 16), int(a, 16) + 0xFFFF)
            if dst:
                n = len(dst)
                for k in range(hi - lo + 1):
                    put(lo + k, f"{int(dst, 16) + k:0{n}x}")
            else:
                for k, d in enumerate(re.findall(r"<\s*([0-9A-Fa-f]+)\s*>", lst)):
                    put(lo + k, d)
    return out


def _tables(buf):
    n = struct.unpack(">H", buf[4:6])[0]
    out = {}
    for i in range(n):
        tag, _, off, size = struct.unpack(">4sLLL", buf[12 + 16 * i:28 + 16 * i])
        out[tag] = buf[off:off + size]
    return out


def _codes(cmap):
    """{code: glyph} of the tables of a TrueType font for its own codes, (3, 0) and (1, 0)."""
    out = {}
    for i in range(struct.unpack(">H", cmap[2:4])[0]):
        plat, enc, off = struct.unpack(">HHL", cmap[4 + 8 * i:12 + 8 * i])
        if (plat, enc) not in ((3, 0), (1, 0)):
            continue
        t = cmap[off:]
        fmt = struct.unpack(">H", t[:2])[0]
        got = {}
        if fmt == 0:
            got = {c: g for c, g in enumerate(t[6:262]) if g}
        elif fmt == 6:
            first, count = struct.unpack(">HH", t[6:10])
            got = {first + k: g for k, g in enumerate(struct.unpack(f">{count}H", t[10:10 + 2 * count])) if g}
        elif fmt == 4:
            seg = struct.unpack(">H", t[6:8])[0] // 2
            word = lambda at, k: struct.unpack(">H", t[at + 2 * k:at + 2 * k + 2])[0]
            for k in range(seg):
                end, start = word(14, k), word(16 + 2 * seg, k)
                delta, ro = word(16 + 4 * seg, k), word(16 + 6 * seg, k)
                for c in range(start, min(end, 0xFFFE) + 1):
                    if ro:
                        at = 16 + 6 * seg + 2 * k + ro + 2 * (c - start)
                        g = struct.unpack(">H", t[at:at + 2])[0] if at + 2 <= len(t) else 0
                        g = (g + delta) & 0xFFFF if g else 0
                    else:
                        g = (c + delta) & 0xFFFF
                    if g:
                        got[c] = g
        for c, g in got.items():
            out.setdefault(c & 0xFF if (c & 0xFF00) == 0xF000 else c, g)
    return out


def unicode_font(doc, xref, buf, font):
    """Word and LibreOffice put in the PDF pieces of fonts without the table that tells which
    glyph is which letter: the PDF itself tells it. The font with that table added, or None
    when it is not needed or not possible."""
    if buf[:4] not in (b"\0\1\0\0", b"true"):
        return None
    uni = _tounicode(doc, xref)
    if not uni or all(font.has_glyph(ord(c)) for c in uni.values() if not c.isspace()):
        return None
    tables = _tables(buf)
    if b"glyf" not in tables or b"maxp" not in tables:
        return None
    glyphs = struct.unpack(">H", tables[b"maxp"][4:6])[0]
    if doc.xref_get_key(xref, "Subtype")[1] == "/Type0":
        down = re.search(r"(\d+) 0 R", doc.xref_get_key(xref, "DescendantFonts")[1])
        if not down or doc.xref_get_key(xref, "Encoding")[1] != "/Identity-H":
            return None
        kind, val = doc.xref_get_key(int(down.group(1)), "CIDToGIDMap")
        if kind == "xref":
            m = doc.xref_stream(int(val.split()[0])) or b""
            to = lambda c: struct.unpack(">H", m[2 * c:2 * c + 2])[0] if 2 * c + 2 <= len(m) else 0
        else:
            to = lambda c: c
    else:
        codes = _codes(tables[b"cmap"]) if b"cmap" in tables else {}
        to = lambda c: codes.get(c, 0)
    chars = {}
    for code, ch in uni.items():
        g = to(code)
        if 0 < g < glyphs:
            chars.setdefault(ord(ch), g)
    if not chars:
        return None
    groups = b"".join(struct.pack(">LLL", c, c, g) for c, g in sorted(chars.items()))
    tables[b"cmap"] = struct.pack(">HHHHLHHLLL", 0, 1, 3, 10, 12, 12, 0, 16 + len(groups), 0, len(chars)) + groups
    # the same file with the new table
    n = len(tables)
    log = n.bit_length() - 1
    head = struct.pack(">4sHHHH", buf[:4], n, 16 << log, log, 16 * n - (16 << log))
    rows, body, at = b"", b"", 12 + 16 * n
    for tag, data in sorted(tables.items()):
        pad = data + b"\0" * (-len(data) % 4)
        total = sum(struct.unpack(f">{len(pad) // 4}L", pad)) & 0xFFFFFFFF
        rows += struct.pack(">4sLLL", tag, total, at, len(data))
        body += pad
        at += len(pad)
    return head + rows + body


# Arabic, Hebrew, the scripts of India: written from the right, or with letters that change shape
# with their neighbours; and the sign for a letter the PDF does not say which is
HARD = re.compile("[\u0590-\u08ff\u0900-\u0dff\ufb1d-\ufdff\ufe70-\ufeff\ufffd]")


EAST = re.compile("[\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff\U00020000-\U0002ffff]")           # Chinese, Japanese, Korean


def why_not(text):
    """Why Calamo cannot write this text, "" if it can."""
    m = HARD.search(text)
    if not m:
        return ""
    if "\ufffd" in text:
        return "Questo PDF non dice quali lettere sono: il testo si può spostare o eliminare, non modificare."
    return "Calamo non sa scrivere in questo alfabeto: il testo si può spostare o eliminare, non modificare."


def _own_widths(buf, font):
    """A font whose letters are all as wide is written by MuPDF with one width, that browsers may leave
    wrong (they take away the letters not used, with their widths): the letters would be one over the
    other. Said to be a font like the others, each letter has its width."""
    if buf[:4] not in (b"\0\1\0\0", b"true"):
        return font
    where = {buf[k:k + 4]: struct.unpack(">I", buf[k + 8:k + 12])[0] for k in range(12, 12 + 16 * struct.unpack(">H", buf[4:6])[0], 16)}
    post = where.get(b"post")
    if post is None or not any(buf[post + 12:post + 16]):
        return font
    return fitz.Font(fontbuffer=buf[:post + 12] + bytes(4) + buf[post + 16:])


class FontResolver:
    """Per-document font resolver with embedded-font reuse."""

    def __init__(self, doc):
        self.doc = doc
        self._embedded, self._loaded, self._listed = {}, {}, {}

    def note(self, page):
        """Remember the fonts of the page: to be called before text is taken off it. A font
        nobody uses any more leaves the page with the last word written with it, and the words
        that go elsewhere would be written with another one."""
        known = self._listed.setdefault(page.xref, [])
        try:
            new = [f for f in page.get_fonts(full=True) if f[0] not in {k[0] for k in known}]
        except Exception:
            return known
        if new:
            known += new
            for key in [k for k in self._embedded if k[0] == page.xref]:
                del self._embedded[key]
        return known

    def embedded(self, page, fontname, flags=None, text=""):
        """The font of the file called so on this page. More than one may have the same name
        (Chrome calls the italic like the upright, each part of a joined PDF has its own piece of
        Arial): the one of the right kind that has the letters of text."""
        key = (page.xref, clean_name(fontname))
        if key not in self._embedded:
            found = []
            try:
                listed = self.note(page)
                same = sorted((f for f in listed if _bare(f[3]) == _bare(key[1])), key=lambda f: clean_name(f[3]) != key[1])
                for f in same:
                    # a CID-keyed CFF font has no table from characters to glyphs: writing with
                    # it would put the wrong letters in the text (the glyphs look right, the
                    # text copied or searched is garbage)
                    if f[1] not in ("n/a", "", "cid"):
                        font = self._load_embedded(f[0])
                        if font is not None:
                            found.append(font)
            except Exception:
                pass
            self._embedded[key] = found
        fonts = self._embedded[key]
        if len(fonts) > 1 and flags is not None:
            fonts = [f for f in fonts if bool(f.is_italic) == bool(flags & 2)] or fonts
        for f in fonts:
            if can_write(f, text):
                return f
        return fonts[0] if fonts else None

    def _load_embedded(self, xref):
        if xref not in self._loaded:
            font = None
            try:
                buf = self.doc.extract_font(xref)[3]
                if buf:
                    font = fitz.Font(fontbuffer=buf)
                    more = unicode_font(self.doc, xref, buf, font)
                    if more:
                        font = fitz.Font(fontbuffer=more)
                    font = _own_widths(more or buf, font)
            except Exception:
                pass
            self._loaded[xref] = font
        return self._loaded[xref]

    def pieces(self, page, fontname, flags, text, family_override=None, bold=None, italic=None):
        """[(text, font)]: when only some words have letters the font of the file lacks (it
        holds just those the document uses), only those words are in another font."""
        args = (family_override, bold, italic)
        whole = self.resolve(page, fontname, flags, text, *args)
        own = self.embedded(page, fontname, flags, text)
        if own is None or can_write(own, text):
            return [(text, whole)]
        fonts = self._embedded[(page.xref, clean_name(fontname))]
        parts = []
        for t in re.findall(r" +|[^ ]+", text):
            font = self.resolve(page, fontname, flags, t, *args)
            each = [next((f for f in fonts if can_write(f, c)), None) for c in t]
            if can_write(own, t) or font in fonts or None in each:
                parts.append((t, font))
            else:                               # the pieces of the font have it, between them
                parts += zip(t, each)
        words = [(t, f) for t, f in parts if t.strip()]
        if not words:
            return [(text, whole)]
        if sum(len(t) for t, f in words if f in fonts) * 2 < sum(len(t) for t, _ in words):
            return [(text, whole)]
        out = []
        for t, f in parts:
            if out and (not t.strip() or out[-1][1] is f):
                out[-1][0] += t
            else:
                out.append([t, f])
        return [(t, f) for t, f in out]

    def resolve(self, page, fontname, flags, text, family_override=None, bold=None, italic=None):
        b, i, serif, mono = style_from(clean_name(fontname), flags)
        if bold is not None:
            b = bold
        if italic is not None:
            i = italic
        if family_override and family_override != "Originale":
            return system_font(family_override, b, i)[0]
        overridden_style = (bold is not None and bold != style_from(clean_name(fontname), flags)[0]) or \
                           (italic is not None and italic != style_from(clean_name(fontname), flags)[1])
        if not overridden_style:
            font = self.embedded(page, fontname, flags, text)
            if font is not None and can_write(font, text):
                return font
        return system_font(fontname, b, i, serif, mono)[0]
