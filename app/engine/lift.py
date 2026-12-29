"""Taking some text off a page without touching what is written across it.

MuPDF's redaction removes every letter under a box, also the ones of another sentence that
crosses it: a text put down in the wrong place and dragged away took those with it. Here the
letters are taken out of the drawing instructions themselves; the page is checked afterwards,
and if anything else moved it is left to the redaction as before."""
import re
import unicodedata

import pymupdf as fitz

from . import pages as PG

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


def _same(code, c):
    """Is the letter of the trace the one of the text? ("fi" is one sign in the first, or in both)"""
    plain = lambda x: unicodedata.normalize("NFKD", x)[:1]          # noqa: E731
    return code in (0xFFFD, 0, ord(c[0])) or plain(chr(code)) == plain(c) or chr(code).lower() == c[0].lower()      # (small capitals)


def _marked(page, glyphs, boxes, shown, flags):
    """Which glyphs belong to the lines with these (displayed) boxes."""
    where = {}
    for b in page.get_text("rawdict", flags=flags)["blocks"]:
        for l in b.get("lines", []):
            r = shown(page, l["bbox"])
            whole = any(all(abs(u - v) < 0.5 for u, v in zip(r, q)) for q in boxes)
            # (or a piece of it: a line cut in two where a cell, or what is beside a box to tick, begins)
            cut = [] if whole else [q for q in boxes if abs(r.y0 - q[1]) < 0.5 and abs(r.y1 - q[3]) < 0.5 and r.x0 - 0.5 < q[0] and q[2] < r.x1 + 0.5]
            if whole or cut:
                for s in l["spans"]:
                    for c in s["chars"]:
                        if cut:
                            b = shown(page, c["bbox"])
                            if not any(q[0] - 0.1 < (b.x0 + b.x1) / 2 < q[2] + 0.1 for q in cut):
                                continue
                        where.setdefault((round(c["origin"][0]), round(c["origin"][1])), []).append((c["c"], c["origin"]))

    def mine(g):
        x, y = g[1]
        for kx in (-1, 0, 1):
            for ky in (-1, 0, 1):
                for c, o in where.get((round(x) + kx, round(y) + ky), ()):
                    if abs(o[0] - x) < 0.2 and abs(o[1] - y) < 0.2 and _same(g[0], c):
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
    # (text that goes up or down the screen is narrowed the other way)
    thin = lambda l: Session._shrink(l["bbox"] | l["parts"][0]) if not l.get("turned") else fitz.Rect(l["bbox"]) + (l["bbox"].width * 0.18, 0, -l["bbox"].width * 0.18, 0)      # noqa: E731
    areas = [fitz.Rect(_to_text(page, thin(l))) for l in todo]
    try:
        glyphs = _glyphs(page)
        gone = _marked(page, glyphs, [q for l in todo for q in l["parts"]], _shown, flags)
        # (what removes them measures the letters by their font, higher and lower than they are)
        others = [fitz.Rect(g[2]) + (0, -g[3] * 0.35, 0, g[3] * 0.35) for g, z in zip(glyphs, gone) if not z and chr(g[0]).strip()]
        crossed = any((o & a).width > 0.1 and (o & a).height > 0.1 for a in areas for o in others)
        if crossed and any(gone):
            if _take(page, glyphs, gone) or form(page, todo, [], flags):
                return
            if unfold(page):
                glyphs = _glyphs(page)
                if _take(page, glyphs, _marked(page, glyphs, [q for l in todo for q in l["parts"]], _shown, flags)):
                    return
    except Exception:
        pass
    for a in areas:
        page.add_redact_annot(a)
    _redact(page, **REDACT_KW)


_NAMED = {b"Tf": "Font", b"Do": "XObject", b"gs": "ExtGState", b"sh": "Shading", b"cs": "ColorSpace", b"CS": "ColorSpace",
          b"scn": "Pattern", b"SCN": "Pattern", b"BDC": "Properties", b"DP": "Properties"}
_OWN_COLOURS = (b"/DeviceGray", b"/DeviceRGB", b"/DeviceCMYK", b"/Pattern")


def _entries(doc, val):
    """{key: value} of a dictionary, given as xref_get_key gives it."""
    kind, text = val
    if kind == "xref":
        x = int(text.split()[0])
    elif kind == "dict":
        x = doc.get_new_xref()
        doc.update_object(x, text)
    else:
        return {}
    return {k: doc.xref_get_key(x, k) for k in doc.xref_get_keys(x)}


def _value(kind, val):
    return "/" + val.lstrip("/") if kind == "name" else fitz.get_pdf_str(val) if kind == "string" else val


def unfold(page):
    """Write in the page itself what it takes from elsewhere in one piece (forms), so that a
    part of it can be changed without touching the rest. The page looks the same, or nothing is
    changed. True if there was something to write."""
    doc = page.parent
    old, look = page.get_contents(), None
    res = None
    try:
        at = page.xref                                 # the resources may be written higher in the tree
        for _ in range(30):
            res = doc.xref_get_key(at, "Resources")
            if res[0] != "null":
                break
            at = int(doc.xref_get_key(at, "Parent")[1].split()[0])
        kept = doc.xref_get_key(page.xref, "Resources")
        done, count = False, 0
        for _ in range(4):                              # a form may hold others
            here = _entries(doc, res)
            groups = {k: _entries(doc, v) for k, v in here.items() if v[0] in ("dict", "xref") and k in _NAMED.values()}
            data, out, last, args = page.read_contents(), [], 0, None
            for t, a, b in _tokens(data):
                if t != b"Do" or args is None:
                    args = (t, a) if t[:1] == b"/" else None
                    continue
                name, start = args[0][1:].decode("latin-1"), args[1]
                args = None
                kind, val = groups.get("XObject", {}).get(name, ("null", ""))
                if kind != "xref":
                    continue
                x = int(val.split()[0])
                if doc.xref_get_key(x, "Subtype")[1] != "/Form" or doc.xref_get_key(x, "OC")[0] != "null":
                    continue
                own = doc.xref_get_key(x, "Resources")
                if own[0] == "null":
                    return False
                count += 1
                if count > 60:
                    return False
                for key, val in _entries(doc, own).items():
                    if key in _NAMED.values():
                        groups.setdefault(key, {}).update({f"u{x}_{k}": v for k, v in _entries(doc, val).items()})
                inner, piece, end, ops = doc.xref_stream(x) or b"", [], 0, []
                for u, c, d in _tokens(inner):
                    if u[:1] == b"/":
                        ops.append((u, c, d))
                    elif u in _NAMED:
                        n = ops[-1:] if u in (b"BDC", b"DP") else ops[:1] if u == b"Tf" else ops[-1:]
                        if n and not (u in (b"cs", b"CS") and n[0][0] in _OWN_COLOURS) and not (u in (b"BDC", b"DP") and len(ops) != 2):
                            piece += [inner[end:n[0][1]], b"/u%d_" % x, n[0][0][1:]]
                            end = n[0][2]
                        ops = []
                    elif u[:1].isalpha() or u in (b"'", b'"', b"T*"):
                        ops = []
                nums = lambda key: [float(v) for v in re.findall(r"-?\d*\.?\d+", doc.xref_get_key(x, key)[1])]       # noqa: E731,B023
                m, box = nums("Matrix") or [1, 0, 0, 1, 0, 0], nums("BBox")
                head = b"q " + b" ".join(b"%.6f" % v for v in m) + b" cm "
                if len(box) == 4:
                    head += b"%.4f %.4f %.4f %.4f re W n " % (box[0], box[1], box[2] - box[0], box[3] - box[1])
                out += [data[last:start], head, b"\n"] + piece + [inner[end:], b"\nQ "]
                last = b
            if not out:
                break
            if look is None:
                look = page.get_pixmap(dpi=60, annots=False).samples, [g[:2] for g in _glyphs(page)], len(PG.drawings(page))
            text = "<<" + "".join(f"/{k} {_value(*v)}" for k, v in here.items() if k not in groups)
            text += "".join(f"/{k}<<" + "".join(f"/{n} {_value(*v)}" for n, v in g.items()) + ">>" for k, g in groups.items()) + ">>"
            new = doc.get_new_xref()
            doc.update_object(new, text)
            doc.xref_set_key(page.xref, "Resources", f"{new} 0 R")
            res = ("xref", f"{new} 0 R")
            _content(page, b"".join(out) + data[last:])
            done = True
        if not done:
            return False
        now = page.get_pixmap(dpi=60, annots=False).samples
        same = len(now) == len(look[0]) and (now == look[0] or max(abs(u - v) for u, v in zip(now, look[0]) if u != v) < 12)
        if same and [g[:2] for g in _glyphs(page)] == look[1] and len(PG.drawings(page)) == look[2]:
            return True
    except Exception:
        if res is None:
            return False
    doc.xref_set_key(page.xref, "Resources", _value(*kept) if kept[0] != "null" else "null")
    doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
    return False


def _content(page, data):
    """Give the page these instructions."""
    x = page.parent.get_new_xref()
    page.parent.update_object(x, "<<>>")
    page.parent.update_stream(x, data)
    page.set_contents(x)


def _even_sizes(data):
    """These instructions, where the space after the last letter of a piece of text is not written with
    another size than the letters that follow: MuPDF would take it for one of the new size."""
    edits, args, size, tail = [], [], None, None
    for t, a, b in _tokens(data):
        if t in (b"Tj", b"TJ") and args:
            if tail and tail[2] != size and size:
                n = b"%.4f " % (float(data[tail[0]:tail[1]]) * tail[2] / size)
                edits.append((tail[0], tail[1], b""))
                if t == b"TJ":
                    edits.append((args[0][1], args[0][2], b"[" + n))
                else:
                    edits += [(args[-1][1], args[-1][1], b"[" + n), (a, b, b"] TJ")]
            last = args[-2] if t == b"TJ" and len(args) > 2 else None
            tail = (last[1], last[2], size) if last and size and re.fullmatch(rb"[-+.\d]+", last[0]) else None
            args = []
        elif t == b"Tf" and len(args) > 1 and re.fullmatch(rb"[-+.\d]+", args[-1][0]):
            size, args = float(args[-1][0]), []
        elif t in (b"BT", b"ET", b"Tm", b"Td", b"TD", b"T*", b"'", b'"'):
            tail, args = None, []
        elif t[:1] in b"([<]>/" or re.fullmatch(rb"[-+.\d]+", t):
            args.append((t, a, b))
        else:
            args = []
    out, at = [], 0
    for a, b, new in sorted(edits):
        out += [data[at:a], new]
        at = b
    return b"".join(out) + data[at:] if edits else data


def steady(page):
    """Give every piece of text of the page its starting place, also the ones that begin where
    their drawing does and do not say it: when MuPDF removes the text before one of these, it
    moves its first letters by as much as the removed ones took."""
    data = page.read_contents()
    if b"TJ" in data and data.count(b"Tf") > data.count(b"BT"):
        same = _even_sizes(data)
        if same != data:
            _content(page, same)
            data = same
    if not any(not re.search(rb"T[dDm*]", m) for m in re.findall(rb"(?<![^\s\])>])BT(?=[\s/])[^(<\[]*", data)):
        return
    out, last, at = [], 0, None
    for t, a, b in _tokens(data):
        if t == b"BT":
            at = b
        elif at is not None and t in (b"Tm", b"Td", b"TD", b"T*", b"ET"):
            at = None
        elif at is not None and t in (b"Tj", b"TJ", b"'", b'"'):
            out += [data[last:at], b" 1 0 0 1 0 0 Tm "]
            last, at = at, None
    if out:
        _content(page, b"".join(out) + data[last:])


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
        return bool(unfold(page) and tidy()[1])
    except Exception:
        pass
    return False


def _numbers(args):
    return [float(t) for t, _, _ in args]


def _ops(data):
    """(operator, start of its operands, end, the matrix in force) of a content stream."""
    now, stack, args = fitz.Matrix(1, 1), [], []
    for t, a, b in _tokens(data):
        if t[:1] in b"([<]>/" or re.fullmatch(rb"[-+.\d]+", t):
            args.append((t, a, b))
            continue
        yield t, args[0][1] if args else a, b, now
        if t == b"q":
            stack.append(now)
        elif t == b"Q" and stack:
            now = stack.pop()
        elif t == b"cm" and len(args) >= 6:
            now = fitz.Matrix(*_numbers(args[-6:])) * now
        args = []


def _cm(now, page, to):
    """The instruction that, where the matrix in force is `now`, carries what follows as `to`
    carries the points of the screen."""
    seen = PG.ctm(page)
    m = now * seen * to * ~seen * ~now
    return b"q " + b" ".join(b"%.6f" % v for v in m) + b" cm "


def _look(p, to=None):
    r = fitz.Rect(p["rect"])
    if to is not None:
        r = r * to
    return p.get("type"), len(p["items"]), p.get("fill"), p.get("color"), r


def _alike(a, b):
    return len(a) == len(b) and all(x[:4] == y[:4] and max(abs(u - v) for u, v in zip(x[4], y[4])) < 0.15 for x, y in zip(a, b))


def drawings(page, mine, to=None):
    """Remove some drawings - mine: their places in pages.drawings() - and nothing else: their
    paths stay in the instructions, without being painted. With `to` (a matrix on the screen)
    they are moved instead, and stay under or over the rest as they were. False (nothing
    changed) when it cannot be done exactly; MuPDF's redaction takes also the small drawings
    near a thick line."""
    try:
        before = PG.drawings(page)
        own = None if to is None else page.rotation_matrix * to * ~page.rotation_matrix
        gone = [k in mine for k in range(len(before))]
        want = [_look(p, own if g else None) for p, g in zip(before, gone) if to is not None or not g]
        data, old = page.read_contents(), page.get_contents()
        paints, start, cut = [], None, False
        for op, a, b, now in _ops(data):
            if op in (b"m", b"re") and start is None:
                start, cut, at = a, False, now
            elif op in (b"W", b"W*"):
                cut = True
            elif op in (b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"):
                if op != b"n" and start is not None:
                    paints.append((start, a, b, at, cut))
                start = None
        free = len(before) - len(paints)
        for k in sorted(range(min(free, 0), max(free, 0) + 1), key=abs)[:12]:
            out, last, n = [], 0, 0
            for j, (s0, a, b, now, cut) in enumerate(paints):
                if 0 <= j + k < len(gone) and gone[j + k]:
                    if to is None:
                        out += [data[last:a], b"n"]
                    elif not cut:
                        out += [data[last:s0], _cm(now, page, to), data[s0:b], b" Q"]
                    else:
                        break
                    last, n = b, n + 1
            if n != sum(gone):
                continue
            _content(page, b"".join(out) + data[last:])
            if _alike([_look(p) for p in PG.drawings(page)], want):
                return True
            page.parent.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
    except Exception:
        pass
    return False


def bend(page, mine, area, how):
    """Change the shape of some drawings (mine: their places in pages.drawings()), each where it
    is among the others. how(points of one piece, on the screen) gives the pieces it becomes: none,
    one or more lists of as many points. Clippings inside area (on the screen) follow. False,
    and nothing changed, when they are not all drawn by the page itself."""
    before, seen = PG.drawings(page), PG.ctm(page)
    data, old = page.read_contents(), page.get_contents()
    paths, pieces, cut, state = [], [], False, b""
    for op, a, b, now in _ops(data):
        if op in (b"m", b"re", b"l", b"c", b"v", b"y", b"h"):
            v = [float(x) for x in data[a:b].split()[:-1]]
            m = now * seen
            if op == b"re":
                x, y, w, h = v[-4:]
                pts = [fitz.Point(x, y) * m, fitz.Point(x + w, y + h) * m]
            else:
                pts = [fitz.Point(v[i], v[i + 1]) * m for i in range(0, len(v) - 1, 2)]
            if op in (b"m", b"re") or not pieces:
                pieces.append((m, [], []))
            pieces[-1][1].append((op, len(pts)))
            pieces[-1][2].extend(pts)
            if len(pieces) == 1 and len(pieces[0][1]) == 1:
                start = a
        elif op in (b"W", b"W*"):
            cut = op
        elif op in (b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"n"):
            if pieces:
                paths.append((start, b, op, cut, pieces, state))
            pieces, cut, state = [], False, b""
        elif pieces:                                    # a colour given between the path and the paint
            state += data[a:b] + b" "

    def box(ps):
        q = [z for _, _, pts in ps for z in pts]
        return fitz.Rect(min(z.x for z in q), min(z.y for z in q), max(z.x for z in q), max(z.y for z in q))

    def write(m, ops, pts):
        out, i, back = [], 0, ~m
        for op, n in ops:
            q = [z * back for z in pts[i:i + n]]
            i += n
            if op == b"re":
                q[1] = q[1] - q[0]
            out.append(b" ".join([b"%.4f %.4f" % (z.x, z.y) for z in q] + [op]))
        return b" ".join(out)
    try:
        # (a stamp on a slant elsewhere on the page has nothing to do with these)
        slant = {j for j, path in enumerate(paths) for m, ops, _ in path[4] if abs(m.a * m.b) + abs(m.c * m.d) > 1e-6 and any(o == b"re" for o, _ in ops)}
        paints = [k for k, p in enumerate(paths) if p[2] != b"n"]
        shown = [fitz.Rect(d["rect"]) * page.rotation_matrix for d in before]
        room = [2 + (d.get("width") or 0) for d in before]
        free = len(before) - len(paints)
        for off in sorted(range(min(free, 0), max(free, 0) + 1), key=abs)[:12]:
            chosen = {paints[k - off]: k for k in mine if 0 <= k - off < len(paints)}
            if len(chosen) < len(mine) or any(max(abs(u - v) for u, v in zip(box(paths[j][4]), shown[k])) > room[k] for j, k in chosen.items()):
                continue
            out, last, less = [], 0, set()

            def wide(pts):
                """A clipping large enough for before and after: what it holds is moved later."""
                new = (how(pts) or [pts])[0]
                lo, hi = min(q.y for q in pts), max(q.y for q in pts)
                le, ri = min(q.x for q in pts), max(q.x for q in pts)
                side = lambda v, w, a, b: min(v, w) if v - a <= b - v else max(v, w)       # noqa: E731
                return [fitz.Point(side(q.x, z.x, le, ri), side(q.y, z.y, lo, hi)) for q, z in zip(pts, new)]
            for j, (a, b, op, cut, ps, state) in enumerate(paths):
                if j not in chosen and not (op == b"n" and cut and box(ps) in fitz.Rect(area)):
                    continue
                if j in slant:
                    return False
                new = [write(m, ops, q) for m, ops, pts in ps 
                       for q in (how(pts) if not cut else how(pts)[:1] or [pts] if _holds_picture(data, b) else [wide(pts)])]
                if not new:
                    less.add(chosen[j])
                out += [data[last:a], state] + ([b" ".join(new), (b" " + cut if cut else b"") + b" " + op] if new else [])
                last = b
            _content(page, b"".join(out) + data[last:])
            if [_look(d)[2:4] for d in PG.drawings(page)] == [_look(d)[2:4] for k, d in enumerate(before) if k not in less]:
                return True
            page.parent.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
    except Exception:
        page.parent.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
    return False


def _holds_picture(data, at):
    """True if the clipping made just before this place cuts a picture or a shade."""
    deep, data = 0, bytes(data[at:])
    for t, _, _ in _tokens(data):
        deep += (t == b"q") - (t == b"Q")
        if deep < 0:
            return False
        if t in (b"Do", b"sh", b"BI"):
            return True
    return False


def _run(all_, left, same):
    """Where the run of things that went begins and ends, or None."""
    n = len(all_) - len(left)
    k = next((k for k, (a, b) in enumerate(zip(all_, left)) if not same(a, b)), len(left))
    return (k, k + n) if n >= 0 and all(same(a, b) for a, b in zip(all_[k + n:], left[k:])) else None


def form(page, todo, mine, flags, to=None, area=None, pictures=()):
    """These lines of text and these drawings, when they are all and only what one form drawn on
    the page holds (what Calamo itself laid there in one piece): the form is taken off, or moved
    as `to` says. False when they are not. area (on the screen): the form may also hold a little
    less, what is over it by chance stays there. pictures: the ones it holds [(xref, box)]."""
    from .document import _shown
    data = page.read_contents()
    images = {b"/" + im[7].encode() for im in page.get_images()}
    calls = [(a, b, now) for op, a, b, now in _ops(data) if op == b"Do" and data[a:b].split()[0] not in images]
    if not calls or len(calls) > 15:
        return False
    old = page.get_contents()
    try:
        glyphs, drawn = _glyphs(page), [_look(p) for p in PG.drawings(page)]
        gone = _marked(page, glyphs, [q for l in todo for q in l["parts"]], _shown, flags) if todo else [False] * len(glyphs)
        rest = [g[:2] for g, z in zip(glyphs, gone) if not z]
        stay = [d for k, d in enumerate(drawn) if k not in mine]
        shots = [p for p in placed(page) if not any(_same_pictures([p], [q]) for q in pictures)]
        for a, b, now in calls:
            _content(page, data[:a] + data[b:])
            letters, lines = _glyphs(page), [_look(p) for p in PG.drawings(page)]
            fits = [g[:2] for g in letters] == rest and _alike(lines, stay)
            if not fits and area is not None:
                g, d = _run(glyphs, letters, lambda x, y: x[:2] == y[:2]), _run(drawn, lines, lambda x, y: _alike([x], [y]))
                fits = (g and d and d[1] - d[0] >= max(len(mine) * 0.8, 1) and set(range(*d)) <= set(mine)
                        and all(fitz.Point(x[1]) * page.rotation_matrix in area for x in glyphs[g[0]:g[1]]))
            if fits and _same_pictures(placed(page), shots):
                if to is not None:
                    _content(page, data[:a] + _cm(now, page, to) + data[a:b] + b" Q" + data[b:])
                return True
    except Exception:
        pass
    page.parent.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
    return False


def bare(page, ours):
    """Take off a copy of a page the forms that have nothing of ours (what ours() gives stays the same)."""
    want, k = ours(), 0
    while True:
        data, old = page.read_contents(), page.get_contents()
        forms = {b"/" + x[1].encode() for x in page.get_xobjects() if not x[2]}
        calls = [(a, b) for op, a, b, _ in _ops(data) if op == b"Do" and data[a:b].split()[0] in forms]
        if k >= min(len(calls), 40):
            return
        a, b = calls[k]
        _content(page, data[:a] + data[b:])
        if not _same_pictures(ours(), want):
            page.parent.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
            k += 1


def _calls(page):
    """The pictures of the page in the order they are drawn, as numbers in the file."""
    images = {(im[9], b"/" + im[7].encode()): (im[0], im[2:4]) for im in page.get_images(full=True)}
    forms = {(x[2], b"/" + x[1].encode()): x[0] for x in page.get_xobjects()}

    def walk(home, data, deep=0):
        for op, a, b, _ in _ops(data):
            if op == b"Do":
                name = home, data[a:b].split()[0]
                if name in images:
                    yield images[name]
                elif name in forms and deep < 12:
                    yield from walk(forms[name], page.parent.xref_stream(forms[name]) or b"", deep + 1)
    return walk(0, page.read_contents())


def images(page):
    """page.get_image_info(xrefs=True), where two pictures that look the same have each its own
    number (PyMuPDF knows them by their content, and gives the same to all)."""
    page._image_info = None                          # (it remembers the ones of before)
    out = page.get_image_info(xrefs=True)
    sizes = {}
    for im in page.get_images(full=True):
        sizes.setdefault(im[2:4], set()).add(im[0])
    twins = {k for k, v in sizes.items() if len(v) > 1}
    if not twins:
        return out
    try:
        drawn = list(_calls(page))
    except Exception:
        return out
    for size in twins:
        mine, there = [x for x, k in drawn if k == size], [i for i in out if i["xref"] and (i["width"], i["height"]) == size]
        if len(mine) == len(there):
            for i, x in zip(there, mine):
                i["xref"] = x
    page._image_info = None                          # (these are ours)
    return out


def placed(page, xref=0):
    """[(number, box)] of the pictures, without the dots left where one was deleted."""
    return [(i["xref"], fitz.Rect(i["bbox"])) for i in images(page) if i["xref"] == xref or i["width"] > 1 or i["height"] > 1]


def _same_pictures(a, b):
    return len(a) == len(b) and all(x[0] == y[0] and max(abs(u - v) for u, v in zip(x[1], y[1])) < 0.3 for x, y in zip(a, b))



def picture(page, xref, box, to=None):
    """Take this picture (the one at box, on the screen) off the page, or move it as `to` says:
    here only, also when other pages show it too, and under or over the rest as it was. False
    when it is not drawn by the page itself, or where it goes it would be cut."""
    names = {b"/" + im[7].encode() for im in page.get_images(full=True) if im[0] == xref}
    seen = PG.ctm(page)
    data, old = page.read_contents(), page.get_contents()
    before = placed(page, xref)
    calls, clip, stack, points, cuts, plain = [], page.rect + (-1e5, -1e5, 1e5, 1e5), [], [], False, True       # (the page may cut it already)
    for op, a, b, now in _ops(data):
        part = data[a:b].split()
        if op in (b"m", b"l", b"c", b"v", b"y", b"re"):
            v = [float(x) for x in part[:-1]]
            if op == b"re" and len(v) >= 4:
                x, y, w, h = v[-4:]
                points += [fitz.Point(q) * now * seen for q in ((x, y), (x + w, y), (x, y + h), (x + w, y + h))]
            else:
                points += [fitz.Point(v[i], v[i + 1]) * now * seen for i in range(0, len(v) - 1, 2)]
                plain = False
        elif op in (b"W", b"W*"):
            cuts = True
        elif op in (b"n", b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
            if cuts and points:
                r = fitz.Rect(min(q.x for q in points), min(q.y for q in points), max(q.x for q in points), max(q.y for q in points))
                clip = (clip & r) if plain else fitz.Rect(0, 0, 0, 0)
            points, cuts, plain = [], False, True
        elif op == b"q":
            stack.append(fitz.Rect(clip))
        elif op == b"Q" and stack:
            clip = stack.pop()
        elif op == b"Do" and part[0] in names:
            calls.append((a, b, now, fitz.Rect(clip)))
    try:
        order = [k for k, p in enumerate(before) if p[0] == xref]
        if len(order) != len(calls):
            return False
        at = min(range(len(calls)), key=lambda j: sum(abs(u - v) for u, v in zip(before[order[j]][1] * page.rotation_matrix, box)))
        a, b, now, clip = calls[at]
        k = order[at]
        if to is None:
            want = before[:k] + before[k + 1:]
            _content(page, data[:a] + data[b:])
        else:
            goes = before[k][1] * page.rotation_matrix * to
            room = clip + (-0.7, -0.7, 0.7, 0.7)
            if goes not in room or before[k][1] * page.rotation_matrix not in room:
                return False
            want = before[:k] + [(xref, goes * ~page.rotation_matrix)] + before[k + 1:]
            _content(page, data[:a] + _cm(now, page, to) + data[a:b] + b" Q" + data[b:])
        if _same_pictures(placed(page, xref), want):
            return True
    except Exception:
        pass
    page.parent.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
    return False
