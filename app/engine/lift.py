"""Taking some text off a page without touching what is written across it.

MuPDF's redaction removes every letter under a box, also the ones of another sentence that
crosses it: a text put down in the wrong place and dragged away took those with it. Here the
letters are taken out of the drawing instructions themselves; the page is checked afterwards,
and if anything else moved it is left to the redaction as before."""
import re

import fitz

_TOKEN = re.compile(rb"%[^\r\n]*|\((?:[^()\\]|\\.)*\)|<<|>>|<[0-9A-Fa-f\s]*>|\[|\]|/[^\s()<>\[\]{}/%]*|[^\s()<>\[\]{}/%]+|\(", re.S)
_ESC = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}


def _bytes(tok):
    if tok[:1] == b"<":
        h = re.sub(rb"\s", b"", tok[1:-1])
        return bytes.fromhex((h + b"0" * (len(h) % 2)).decode())

    def esc(m):
        e = m.group(1)
        if e[:1].isdigit():
            return bytes([int(e, 8) & 255])
        return b"" if e in (b"\n", b"\r", b"\r\n") else _ESC.get(e, e)
    return re.sub(rb"\\([0-7]{1,3}|\r\n|.)", esc, tok[1:-1], flags=re.S)


def _tokens(data):
    """(token, start, end) of a content stream; a string with brackets inside is one token."""
    i = 0
    while True:
        m = _TOKEN.search(data, i)
        if not m:
            return
        t, a, i = m.group(), m.start(), m.end()
        if t == b"(":
            depth = 1
            while depth and i < len(data):
                c = data[i:i + 1]
                i += 2 if c == b"\\" else 1
                depth += (c == b"(") - (c == b")")
            t = data[a:i]
        elif t == b"ID":                         # a picture written in the stream
            e = re.compile(rb"\sEI(?=\s|$)").search(data, i)
            i = e.end() if e else len(data)
            continue
        elif t[:1] == b"%":
            continue
        yield t, a, i


def _shows(page, data):
    """The instructions that write text: (start, end, operator, [("num", n) | ("code", bytes)], before)."""
    wide = {f[4].encode() for f in page.get_fonts(full=True) if f[2] == "Type0"}
    out, args, size = [], [], 1
    for t, a, b in _tokens(data):
        if t in (b"Tj", b"TJ", b"'", b'"'):
            parts = []
            for u, _, _ in args:
                if u[:1] == b"(" or (u[:1] == b"<" and u != b"<<"):
                    raw = _bytes(u)
                    parts += [("code", raw[k:k + size]) for k in range(0, len(raw), size)]
                elif t == b"TJ" and u not in (b"[", b"]"):
                    parts.append(("num", u))
            before = b""
            if t == b"'":
                before = b"T* "
            elif t == b'"' and len(args) >= 3:
                before = args[-3][0] + b" Tw " + args[-2][0] + b" Tc T* "
            if args:
                out.append((args[0][1], b, parts, before))
            args = []
        elif t[:1] in b"([<]>/" or re.fullmatch(rb"[-+.\d]+", t):
            args.append((t, a, b))
        else:
            if t == b"Tf" and len(args) >= 2:
                size = 2 if args[-2][0][1:] in wide else 1
            args = []
    return out


def _glyphs(page):
    return [(c[0], c[2], c[3], s["size"]) for s in page.get_texttrace() for c in s["chars"] if c[1] >= 0]     # (-1: the rest of "fi")


def _marked(page, glyphs, boxes, shown, flags):
    """Which glyphs belong to the lines with these (displayed) boxes."""
    where = {}
    for b in page.get_text("rawdict", flags=flags)["blocks"]:
        for l in b.get("lines", []):
            r = shown(page, l["bbox"])
            if any(all(abs(u - v) < 0.5 for u, v in zip(r, q)) for q in boxes):
                for s in l["spans"]:
                    for c in s["chars"]:
                        where.setdefault((round(c["origin"][0]), round(c["origin"][1])), []).append((c["c"], c["origin"]))

    def mine(g):
        x, y = g[1]
        for kx in (-1, 0, 1):
            for ky in (-1, 0, 1):
                for c, o in where.get((round(x) + kx, round(y) + ky), ()):
                    if abs(o[0] - x) < 0.2 and abs(o[1] - y) < 0.2 and (ord(c[0]) == g[0] or g[0] in (0xFFFD, 0)):
                        return True
        return False
    return [mine(g) for g in glyphs]


def _take(page, glyphs, gone):
    """Remove the marked glyphs from the instructions of the page. False (nothing changed) when
    it cannot be done exactly."""
    data = page.read_contents()
    shows = [(a, b, parts, before, sum(p[0] == "code" for p in parts)) for a, b, parts, before in _shows(page, data)]
    total, want = sum(s[4] for s in shows), sum(gone)
    # letters of forms, comments and stamps come before, after or in the middle: where the
    # instructions of the page begin among all the letters is found by what fits; layers
    # switched off have instructions and no letters
    fits = []
    for k in range(min(len(glyphs) - total, 0), max(len(glyphs) - total, 0) + 1):
        g = k
        found = cut = 0
        for *_, n in shows:
            m = sum(gone[max(g, 0):max(g + n, 0)])
            found += m
            cut += 0 < m < n
            g += n
        if found == want:
            fits.append((cut, k))
    return any(_cut(page, data, shows, glyphs, gone, k) for _, k in sorted(fits)[:8])


def _cut(page, data, shows, glyphs, gone, k):
    new, last = [], 0
    for a, b, parts, before, n in shows:
        if any(gone[max(k, 0):max(k + n, 0)]):
            arr, g = [], k
            for kind, v in parts:
                if kind == "num":
                    arr.append(v)
                    continue
                if 0 <= g < len(gone) and gone[g]:
                    o, q, size = glyphs[g][1:]
                    nxt = glyphs[g + 1][1] if g + 1 < k + n else None
                    w = abs(nxt[0] - o[0]) + abs(nxt[1] - o[1]) if nxt and not any(p[0] == "num" for p in parts) \
                        else max(q[2] - q[0], 0) if abs(q[3] - q[1]) >= size * 0.9 else q[3] - q[1]
                    arr.append(b"%.3f" % (-w / max(size, 0.01) * 1000))
                else:
                    arr.append(b"<" + v.hex().encode() + b">")
                g += 1
            new += [data[last:a], before, b"[", b" ".join(arr), b"]TJ"]
            last = b
        k += n
    if not new:
        return False
    doc, old = page.parent, page.get_contents()
    _content(page, b"".join(new) + data[last:])
    left, rest = _glyphs(page), [g for g, z in zip(glyphs, gone) if not z]
    if len(left) == len(rest) and all(u[0] == v[0] and abs(u[1][0] - v[1][0]) + abs(u[1][1] - v[1][1]) < 0.4 for u, v in zip(left, rest)):
        return True
    doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
    return False


def lines(page, todo, flags):
    """Remove these lines of text (as _line_list gives them) from the page."""
    from .document import REDACT_KW, Session, _redact, _shown, _to_text
    if not todo:
        return
    areas = [fitz.Rect(_to_text(page, Session._shrink(l["bbox"]))) for l in todo]
    try:
        glyphs = _glyphs(page)
        gone = _marked(page, glyphs, [q for l in todo for q in l["parts"]], _shown, flags)
        others = [fitz.Rect(g[2]) for g, z in zip(glyphs, gone) if not z and chr(g[0]).strip()]
        crossed = any((o & a).width > 0.6 and (o & a).height > 0.6 for a in areas for o in others)
        if crossed and any(gone) and _take(page, glyphs, gone):
            return
    except Exception:
        pass
    for a in areas:
        page.add_redact_annot(a)
    _redact(page, **REDACT_KW)


def _content(page, data):
    """Give the page these instructions."""
    x = page.parent.get_new_xref()
    page.parent.update_object(x, "<<>>")
    page.parent.update_stream(x, data)
    page.set_contents(x)


def only(page, boxes, flags):
    """Leave on the page no other text than the lines with these (displayed) boxes."""
    from .document import _shown

    def tidy():
        glyphs = _glyphs(page)
        mine = _marked(page, glyphs, boxes, _shown, flags)
        return sum(mine), all(mine) or (any(mine) and _take(page, glyphs, [not m for m in mine]))
    try:
        n, done = tidy()
        if done or not n:
            return done
        # what is drawn from elsewhere (forms) goes as a whole, if this text is not in there
        data, args, out, last = page.read_contents(), None, [], 0
        for t, a, b in _tokens(data):
            if t == b"Do" and args is not None:
                out.append(data[last:args])
                last = b
            args = a if t[:1] == b"/" else None
        if not last:
            return False
        _content(page, b"".join(out) + data[last:])
        m, done = tidy()
        if m == n and done:
            return True
        _content(page, data)
    except Exception:
        pass
    return False
