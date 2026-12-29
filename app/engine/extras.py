"""More editing for a Session: a searchable text layer for scans, pages copied between open
documents, tables (cells, rows), several elements moved at once (align / distribute), the
text of a page in reading order (read aloud) and the translation of a document."""
import functools
import json
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pymupdf as fitz

from . import fonts as F
from . import lift as LIFT
from . import looks as LK
from . import marks as MK
from . import pages as PG
from .pages import table_page


def _shown(page, r):
    return fitz.Rect(r) * page.rotation_matrix


class ExtrasMixin:

    # ================================================================== searchable scans
    def make_searchable(self, index):
        """Put an invisible text layer under what Calamo has read on the page (handwriting
        and scanned print): the scan can then be searched, selected and copied. Lines that
        already have text under them (a digital page, an earlier OCR) are left alone."""
        from .document import _append_words, _write_hidden
        with self.lock:
            page = self.doc[index]
            lines = [l for l in self.ink.get(index, [])
                     if (l.get("text") or "").strip() and l.get("source") != "unread" and not l.get("searchable")]
            if not lines:
                return {"written": 0, "page": index}
            present = [_shown(page, w[:4]) for w in page.get_text("words")]
            todo = []
            for l in lines:
                box = fitz.Rect(l["bbox"])
                under = sum(abs(box & r) for r in present)
                if under > abs(box) * 0.35:
                    l["searchable"] = True            # already searchable
                    continue
                todo.append(l)
            if not todo:
                return {"written": 0, "page": index}
            self._checkpoint(index)
            font, _ = F.system_font("Arial")
            tw = fitz.TextWriter(page.rect)
            n = 0
            for l in todo:
                words = [w for w in (l.get("words") or []) if (w.get("text") or "").strip() and w.get("bbox")]
                pieces = [(w["text"], fitz.Rect(w["bbox"])) for w in words] if words else [(l["text"], fitz.Rect(l["bbox"]))]
                for text, r in pieces:
                    h = max(r.height, 4)
                    natural = font.text_length(text, fontsize=1) or 1
                    # as wide as the ink, so a search highlights the right place
                    size = min(max(r.width / natural, h * 0.45), h * 1.3)
                    _append_words(tw, (r.x0, r.y1 - h * 0.22), text, font, size)
                    n += len(text.split())
                l["searchable"] = True
            _write_hidden(page, tw)
            self._touch(index)
            return {"written": n, "page": index}

    # ================================================================== pages between documents
    def insert_from(self, other, pages, at):
        """Copy pages of another open document (or of this one) before position `at`."""
        with self.lock:
            src = fitz.open(stream=other.doc.tobytes(), filetype="pdf") if other is self else other.doc
            n = len(self.doc)
            at = min(max(int(at), 0), n)
            pages = [int(p) for p in pages if 0 <= int(p) < len(src)]
            if not pages:
                raise RuntimeError("Nessuna pagina da copiare.")
            self._checkpoint()
            PG.copy_pages(src, pages, self.doc, at, same=other is self)
            if other is not self:
                PG.add_toc(self.doc, src, pages, at)
            self._name_copies(range(at, at + len(pages)))
            self._reorder(list(range(at)) + [None] * len(pages) + list(range(at, n)))
            return {**self.info(), "added": len(pages), "at": at}

    # ================================================================== several elements at once
    def arrange(self, index, moves):
        """Move several elements in one step (align, distribute): moves = [{kind: 'obj' |
        'blk' | 'ink' | 'gfx', id, src, bbox / rect, dx, dy}] (gfx: an element of graphics()). One undo for all."""
        with self.lock:
            moves = [m for m in moves if abs(float(m.get("dx", 0))) + abs(float(m.get("dy", 0))) > 0.3]
            if not moves:
                return self.blocks(index)
            self._checkpoint(index)
            # pictures and marks last: rewriting text never touches them
            for m in sorted(moves, key=lambda m: {"gfx": 0, "ink": 1, "blk": 2, "obj": 3}.get(m["kind"], 4)):
                dx, dy = float(m["dx"]), float(m["dy"])
                if m["kind"] == "gfx":
                    self.move_graphic(index, {"kind": m.get("gkind"), "bbox": m["bbox"], "xref": m.get("xref")},
                                      dx, dy, checkpoint=False)
                elif m["kind"] == "blk":
                    self.move_block(index, m["bbox"], dx, dy, checkpoint=False)
                elif m["kind"] == "ink":
                    self.move_ink(index, m["id"], dx, dy, checkpoint=False)
                else:
                    r, oid = fitz.Rect(m["rect"]), m["id"]
                    if m["src"] == "image":             # the moves before may have changed its number
                        oid = min((o for o in self.objects(index) if o["src"] == "image"), key=lambda o: sum(abs(u - v) for u, v in zip(o["rect"], r)))["id"]
                    self.move_object(index, m["src"], oid, [r.x0 + dx, r.y0 + dy, r.x1 + dx, r.y1 + dy],
                                     checkpoint=False)
            return self.blocks(index)

    # ================================================================== reading aloud
    def reading_order(self, index):
        """The text of a page as it is read: digital text and what Calamo read of the scan,
        top to bottom; two columns are read one after the other."""
        with self.lock:
            page = self.doc[index]
            other = LK.as_read(self, [index])
            if other is not self:                       # a page lying on its side
                back = ~other.doc[0].rotation_matrix * page.rotation_matrix
                return [{**o, "bbox": list((fitz.Rect(o["bbox"]) * back).normalize())} for o in other.reading_order(0)]
            W = page.rect.width
            from .export import _hidden_rects
            hidden = [_shown(page, r) for r in _hidden_rects(page)]       # the OCR layer: read from the ink lines
            words = [(_shown(page, w[:4]), w[4], w[5], w[6]) for w in page.get_text("words", flags=fitz.TEXT_MEDIABOX_CLIP)]
            ink = [l for l in self.ink.get(index, []) if l.get("source") != "unread" and (l.get("text") or "").strip()]
            if not ink:
                rows = []
                for b in self._text_blocks(page, LK.FLAGS, comments=True):     # (the answers of a form too)
                    lines = [(_shown(page, r), t) for r, t in LK.said(b.get("lines", [])) if t]
                    if b.get("lines") and b["lines"][0]["dir"][0] > 0.99:
                        lines = LK.stretched(lines, lambda l: l[0], lambda row: (row[0][0] | row[-1][0], " ".join(l[1] for l in row)))
                    for part in LK.apart(lines, lambda l: l[0], lambda l: l[1]) if b.get("lines") and b["lines"][0]["dir"][0] > 0.99 and not page.rotation else [lines]:
                        if part:
                            rows.append((functools.reduce(lambda r, l: r | l[0], part, fitz.Rect(part[0][0])), part))
                rows = LK.by_cards(page, rows, lambda b: b[0], lambda b: LK.tall(b[1]))
                return [{"text": re.sub(r"(?<=[^\W\d_])[-\u2010] (?=[a-zà-ÿ])", "", " ".join(q[1] for q in t)), "bbox": list(r), "kind": "text"} for r, t in rows]
            else:            # without a reading, a scanner's own OCR layer is what there is to read
                words = [w for w in words if not any(abs(w[0] & h) > abs(w[0]) * 0.5 for h in hidden)]
        # words of a line, cut where a wide gap separates two columns
        segs = []
        for r, text, block, line in words:
            if segs and segs[-1]["key"] == (block, line) and r.x0 - segs[-1]["bbox"].x1 < max(r.height * 2.5, 18):
                segs[-1]["bbox"] |= r
                segs[-1]["text"] += " " + text
            else:
                segs.append({"key": (block, line), "bbox": fitz.Rect(r), "text": text, "kind": "text"})
        segs += [{"key": None, "bbox": fitz.Rect(l["bbox"]), "text": l["text"], "kind": "ink"} for l in ink]
        mid = W / 2
        left = [s for s in segs if s["bbox"].x1 <= mid + 8]
        right = [s for s in segs if s["bbox"].x0 >= mid - 8]
        cols = len(left) >= 3 and len(right) >= 3 and len(left) + len(right) >= len(segs) * 0.9

        def col(s):
            return 0 if not cols or s["bbox"].x1 <= mid + 8 else 1
        segs = [s for k in (0, 1) for s in PG.by_rows([s for s in segs if col(s) == k], lambda s: s["bbox"])]
        # consecutive lines of one paragraph are read together
        out = []
        for s in segs:
            p = out[-1] if out else None
            if p and p["col"] == col(s) and p["kind"] == s["kind"] == "text" and p["block"] == s["key"][0] \
                    and 0 <= s["bbox"].y0 - p["last"].y1 < s["bbox"].height * 1.2:
                p["text"] += " " + s["text"]
                p["bbox"] |= s["bbox"]
                p["last"] = s["bbox"]
            else:
                out.append({"text": s["text"], "bbox": fitz.Rect(s["bbox"]), "kind": s["kind"], "col": col(s),
                            "block": s["key"][0] if s["key"] else None, "last": s["bbox"]})
        return [{"text": o["text"], "bbox": list(o["bbox"]), "kind": o["kind"]} for o in out]

    def page_words(self, index):
        """The words of a page in the order they are read, to be chosen with the mouse and copied:
        [x0, y0, x1, y1, text, line]. What Calamo read of a scan too, fields and text boxes."""
        with self.lock:
            page = self.doc[index]
            other = LK.as_read(self, [index])
            if other is not self:                       # a page lying on its side
                back = ~other.doc[0].rotation_matrix * page.rotation_matrix
                return [[*(round(v, 2) for v in (fitz.Rect(w[:4]) * back).normalize()), *w[4:]] for w in other.page_words(0)]
            from .export import _hidden_rects
            ink = [l for l in self.ink.get(index, []) if l.get("source") != "unread" and (l.get("text") or "").strip()]
            hidden = [_shown(page, r) for r in _hidden_rects(page)] if ink else []        # (the OCR layer of the same words)
            blocks = []                                 # (box, lines), a line being its words
            for b in PG.together(page.get_text("rawdict", flags=LK.FLAGS))["blocks"]:
                lines = []
                for l in b.get("lines", []):
                    words = [[]]
                    for c in (c for s in l["spans"] for c in s["chars"]):
                        if c["c"].isspace():
                            words.append([])
                        else:
                            words[-1].append(c)
                    words = [(_shown(page, functools.reduce(lambda r, c: r | c["bbox"], w, fitz.Rect(w[0]["bbox"]))),
                              LK.plain("".join(c["c"] for c in w))) for w in words if w]
                    words = [(r, t) for r, t in words if t and not any(abs(r & h) > abs(r) * 0.5 for h in hidden)]
                    if words:
                        lines.append(words)
                around = lambda w: functools.reduce(lambda r, z: r | z[0], w, fitz.Rect(w[0][0]))       # noqa: E731
                if lines and b["lines"][0]["dir"][0] > 0.99:
                    lines = LK.stretched(lines, around, lambda row: [w for l in row for w in l])
                for part in LK.apart(lines, around, lambda w: " ".join(t for _, t in w)) if lines and b["lines"][0]["dir"][0] > 0.99 and not page.rotation else [lines]:
                    if part:
                        blocks.append((around([q for w in part for q in w]), part))
            for l in ink:
                own = [(fitz.Rect(w["bbox"]), w["text"]) for w in l.get("words") or [] if w.get("bbox") and (w.get("text") or "").strip()]
                same = " ".join(t for _, t in own).split() == l["text"].split()          # (not after a correction)
                blocks.append((fitz.Rect(l["bbox"]), [own if same else [(fitz.Rect(l["bbox"]), l["text"].strip())]]))
            out, n = [], 0
            said = lambda b: [(functools.reduce(lambda r, z: r | z[0], w, fitz.Rect(w[0][0])), " ".join(t for _, t in w)) for w in b[1]]       # noqa: E731
            for _, lines in LK.reading_order(blocks, lambda b: b[0], lambda b: LK.tall(said(b))):
                for words in lines:
                    out += [[*(round(v, 2) for v in r), t, n] for r, t in words]
                    n += 1
            return out

    # ================================================================== tables
    def tables(self, index):
        """Tables of the page (digital ones, with lines): their cells and text."""
        with self.lock:
            return [self._table_public(t, k) for k, t in enumerate(self._find_tables(index))]

    def _find_tables(self, index):
        page = self.doc[index]
        state = PG.state(page)                      # (one edit asks some times for the tables of a page that has not changed)
        known = self.__dict__.get("_tables_seen")
        if state and known and known[0] == state:
            return [{"bbox": fitz.Rect(t["bbox"]), "ruled": t["ruled"], "rows": [[c and fitz.Rect(c) for c in row] for row in t["rows"]]} for t in known[1]]
        try:
            alone, _keep = table_page(page)
            found = MK.tables(alone)
        except Exception:
            return []
        out = []
        for t in found:
            rows = []
            for row in t.rows:
                cells = [(fitz.Rect(c) if c else None) for c in row.cells]
                rows.append(cells)
            if len(rows) < 1 or max(len(r) for r in rows) < 2:
                continue
            out.append({"bbox": fitz.Rect(t.bbox), "rows": rows, "ruled": getattr(t, "ruled", False)})
        self._tables_seen = state, [{"bbox": tuple(t["bbox"]), "ruled": t["ruled"], "rows": [[c and tuple(c) for c in row] for row in t["rows"]]} for t in out]
        return out

    def _table_public(self, t, k):
        page_rows = []
        for cells in t["rows"]:
            page_rows.append([{"bbox": list(c) if c else None} for c in cells])
        return {"id": k, "bbox": list(t["bbox"]), "rows": page_rows}

    def _table_turn(self, index, tid):
        """How far the page must be turned for the text of a table to read straight (a table
        lying on its side), and the number the table has then."""
        page = self.doc[index]
        box = self._table(index, tid)["bbox"]
        turn = LK.reading_turn(page, box)
        if not turn:
            return 0, tid
        was, plain = page.rotation, ~page.rotation_matrix
        try:
            page.set_rotation((was + turn) % 360)
            there = (box * plain * page.rotation_matrix).normalize()
            for k, t in enumerate(self._find_tables(index)):
                if all(abs(v - w) < 3 for v, w in zip(t["bbox"], there)):
                    return turn, k
        finally:
            page.set_rotation(was)
        return 0, tid

    def _on_table(self, index, tid, work):
        """work(tid) on a table as its text reads: when it lies on its side the page is turned
        meanwhile. What comes back is for the page as it is seen."""
        turn, k = self._table_turn(index, tid)
        if not turn:
            return work(tid)
        page = self.doc[index]
        was = page.rotation
        page.set_rotation((was + turn) % 360)
        self._seen = index, was
        try:
            res = work(k)
            turned = self.doc[index].rotation_matrix
        finally:
            self._seen = None
            self.doc[index].set_rotation(was)
        if res.get("bbox"):
            box = (fitz.Rect(res["bbox"]) * ~turned * self.doc[index].rotation_matrix).normalize()
            ts = self._find_tables(index)
            res = {**res, "bbox": list(box)}
            if ts:
                res["id"] = min(range(len(ts)), key=lambda j: sum(abs(v - w) for v, w in zip(ts[j]["bbox"], box)))
        return res

    def table_cells(self, index, tid):
        """Text of every cell of a table, for the table editor."""
        with self.lock:
            return self._on_table(index, tid, lambda k: self._table_cells(index, k))

    def edit_table(self, index, tid, changes, checkpoint=True):
        """changes: [{r, c, text}] - new text of some cells, written with the cell's style."""
        with self.lock:
            return self._on_table(index, tid, lambda k: self._edit_table(index, k, changes, checkpoint))

    def table_row(self, index, tid, r, op):
        """Add a row under row r ('add') or delete row r ('delete'). The rows below keep
        their text (moved one row down or up); the table grows or shrinks at the bottom and
        the text under the table follows."""
        with self.lock:
            return self._on_table(index, tid, lambda k: self._table_row(index, k, r, op))

    def _table_cells(self, index, tid):
        with self.lock:
            t = self._table(index, tid)
            page = self.doc[index]
            spans = self._spans(page)
            out = []
            for cells in t["rows"]:
                out.append([self._cell_text(spans, c) if c else None for c in cells])
            return {"id": tid, "bbox": list(t["bbox"]), "cells": out}

    def _table(self, index, tid):
        ts = self._find_tables(index)
        if not (0 <= int(tid) < len(ts)):
            raise RuntimeError("Tabella non trovata: forse la pagina è cambiata.")
        return ts[int(tid)]

    def _spans(self, page):
        """Visible spans of the page in displayed coordinates, by line."""
        self.resolver.note(page)
        out = []
        m = page.rotation_matrix
        for b in PG.text(page, "rawdict", fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]:
            for l in b.get("lines", []):
                chars = [(c["c"], fitz.Rect(c["bbox"]) * m, s, fitz.Point(c["origin"]) * m)
                         for s in l["spans"] if s.get("alpha", 255) > 0 for c in s["chars"]]
                if "".join(c[0] for c in chars).strip():
                    out.append(self._piece(chars))
        return out

    @staticmethod
    def _piece(chars):
        """Characters in a row as a line: {"bbox", "spans", "chars"}."""
        spans, box = [], fitz.Rect(chars[0][1])
        for c, r, s, at in chars:
            box |= r
            if spans and spans[-1]["of"] is s:
                spans[-1]["text"] += c
                spans[-1]["sbbox"] |= r
            else:
                spans.append(dict({k: v for k, v in s.items() if k != "chars"}, text=c, origin=tuple(at), sbbox=fitz.Rect(r), of=s))
        while spans and not spans[0]["text"].strip():
            spans.pop(0)
        while spans and not spans[-1]["text"].strip():
            spans.pop()
        return {"bbox": box, "spans": spans, "chars": chars}

    def _cell_lines(self, spans, cell):
        """The lines of a cell. With narrow columns a line runs over more than one: each has
        its own part of it."""
        out = []
        for l in spans:
            r = l["bbox"]
            if not cell.y0 - 0.5 <= (r.y0 + r.y1) / 2 <= cell.y1 + 0.5 or r.x1 < cell.x0 or r.x0 > cell.x1:
                continue
            if r.x0 >= cell.x0 - 1 and r.x1 <= cell.x1 + 1:
                out.append(l)
                continue
            part = [c for c in l["chars"] if cell.x0 <= (c[1].x0 + c[1].x1) / 2 < cell.x1]
            while part and not part[0][0].strip():
                part.pop(0)
            while part and not part[-1][0].strip():
                part.pop()
            if part:
                out.append(self._piece(part))
        return out

    def _cell_text(self, spans, cell):
        lines = sorted(self._cell_lines(spans, cell), key=lambda l: (round(l["bbox"].y0), l["bbox"].x0))
        return "\n".join("".join(s["text"] for s in l["spans"]).strip() for l in lines)

    def _cell_words(self, spans, cell):
        """(text of a cell, the span each character is of, its lines as marks.find wants them,
        where each begins in the text)."""
        from .document import risen
        text, looks, lines, starts = "", [], [], []
        for l in sorted(self._cell_lines(spans, cell), key=lambda l: (round(l["bbox"].y0), l["bbox"].x0)):
            chars = list(l["chars"])
            while chars and not chars[0][0].strip():
                chars.pop(0)
            while chars and not chars[-1][0].strip():
                chars.pop()
            if not chars:
                continue
            pieces = risen(l["spans"])[0]
            own = [next((s for s in pieces if s["of"] is c[2]), pieces[0]) for c in chars]
            if text:
                text += "\n"
                looks.append(own[0])
            starts.append(len(text))
            words = "".join(c[0] for c in chars)
            text += words
            looks += own
            lines.append({"bbox": l["bbox"], "spans": l["spans"], "text": words, "at": [(c[1].x0, c[1].x1, c[3].x) for c in chars]})
        return text, looks, lines, starts

    def _change_cell(self, page, spans, cell, new, st):
        """New text in a cell: the words that stay keep their look, their underlines and links."""
        old, looks, lines, starts = self._cell_words(spans, cell)
        new = new.strip()
        trace = MK.Trace(old, new)
        if old:
            st = dict(st, looks=trace.styles(looks))
        # (the shade of a narrow cell is not a highlighter)
        marks = [m for m in MK.find(page, lines, fitz.TEXT_PRESERVE_WHITESPACE)
                 if m["kind"] != "band" or m["rect"].width < cell.width * 0.9 and m["rect"].height < cell.height * 0.95]

        def write():
            put = self._write_cell(page, cell, new, st) or []

            def follow(m):
                at = starts[m["line"]]
                a, b = trace.at(at + m["first"], at + m["last"])
                out = []
                for x, y, start, words, k, width in put:
                    i, e = max(a - start, 0), min(b - start, len(words))
                    while i < e and words[i] == " ":
                        i += 1
                    while i < e and words[e - 1] == " ":
                        e -= 1
                    if i < e:
                        r = m["rect"]
                        out.append((x + width(i) + m["left"], y + (r.y0 - m["base"]) * k, x + width(e) + m["right"], y + (r.y1 - m["base"]) * k))
                return out
            MK.place(page, marks, follow)
        return write

    def _cell_style(self, spans, cell, t):
        """Font, size, colour and alignment of the text of a cell (or of its column)."""
        lines = self._cell_lines(spans, cell)
        if not lines:
            # an empty cell writes like the cells of its column, else like the table
            col = [c for row in t["rows"][1:] for c in row if c is not None and abs(c.x0 - cell.x0) < 1.5]
            col.sort(key=lambda c: abs(c.y0 - cell.y0))
            for c in col + [c for row in t["rows"][::-1] for c in row if c is not None]:
                lines = self._cell_lines(spans, c)
                if lines:
                    st = self._cell_style(spans, c, t)
                    return st if abs(c.x0 - cell.x0) < 1.5 else dict(st, align="left", pad=min(st["pad"], 4))
            return {"span": None, "align": "left", "pad": 3, "base": None}
        first = min(lines, key=lambda l: l["bbox"].y0)
        last = max(lines, key=lambda l: l["bbox"].y1)
        s = first["spans"][0]

        def words(l):
            """Its box, without the spaces (after a coloured mark there may be one)."""
            inked = [c[1] for c in l["chars"] if c[0].strip()]
            return fitz.Rect(inked[0].x0, l["bbox"].y0, inked[-1].x1, l["bbox"].y1) if inked else l["bbox"]
        lb = words(first)
        left, right = lb.x0 - cell.x0, cell.x1 - lb.x1
        align = "left"
        if abs(left - right) < 2.5 and (left > 4 or right < 6):
            align = "center" if left > 4 else "left"
            if left <= 12:                              # it fills the cell: the rest of the column tells
                x0, x1, mid = [], [], (lb.x0 + lb.x1) / 2
                for c in (c for row in t["rows"] for c in row if c is not None and c != cell and abs(c.x0 - cell.x0) < 1.5 and abs(c.x1 - cell.x1) < 1.5):
                    for l in self._cell_lines(spans, c):
                        q = words(l)
                        if abs((q.x0 + q.x1) / 2 - mid) > 2:
                            x0.append(abs(q.x0 - lb.x0))
                            x1.append(abs(q.x1 - lb.x1))
                if x0 and max(x1) < 1.5:
                    align = "right"
                elif x0 and max(x0) < 1.5:
                    align = "left"
        elif right < 4 < left:
            align = "right"
        elif right <= 12 and left > right + 6:
            # against the right edge, or a long text that starts far from the left one like the
            # others of its column
            align = "right"
            for row in t["rows"]:
                for c in row:
                    if c is not None and c != cell and abs(c.x0 - cell.x0) < 1.5 and abs(c.x1 - cell.x1) < 1.5:
                        for l in self._cell_lines(spans, c):
                            q = words(l)
                            if abs(q.x0 - lb.x0) < 1 < abs(q.x1 - lb.x1):
                                align = "left"
        return {"span": s, "align": align, "pad": max(min(right if align == "right" else left, 12 if align == "right" else 40 if align == "left" and (right > left or not first["chars"][0][0].strip()) else 8), 2), "base": s["origin"][1] - cell.y0,
                "foot": last["spans"][0]["origin"][1] - cell.y0, "off": (lb.y0 + last["bbox"].y1 - cell.y0 - cell.y1) / 2}

    def _clear_cell(self, page, spans, cell):
        from .document import _to_text
        n = 0
        for l in self._cell_lines(spans, cell):
            page.add_redact_annot(_to_text(page, self._shrink(l["bbox"])))
            n += 1
        return n

    cell_warning = ""

    def _write_cell(self, page, cell, text, st):
        """Text in a cell with the cell's style; it wraps inside the cell and gets smaller
        if it does not fit."""
        from .document import _append_words, _write_upright
        text = (text or "").strip()
        if not text:
            return
        s, looks = st["span"], st.get("looks")
        if looks and len(looks) != len(text):
            looks = None
        if s is not None:
            looks = looks or [s] * len(text)
            size = max(x["size"] for x in looks) if looks else s["size"]
            top, scaled = size, {}

            def runs(i, e, sz):
                """The characters from i to e, at sz where the biggest was top."""
                own = [scaled.setdefault((id(x), sz), dict(x, size=x["size"] * sz / top, rise=x.get("rise", 0) * sz / top)) for x in looks[i:e]]
                return self._runs(text[i:e], own)
            measure = lambda i, e, sz: self._measure(page, runs(i, e, sz), {})
        else:
            font, _ = F.system_font("Arial")
            size = top = min(10.0, cell.height * 0.6)
            measure = lambda i, e, sz: font.text_length(text[i:e], fontsize=sz)
        pad = st["pad"]
        width = max(cell.width - pad - min(pad, 8 if st["align"] == "left" else pad), 6)

        if st["align"] != "center" and "\n" not in text and width < measure(0, len(text), size) <= cell.width - pad - 1.5:
            width = cell.width - pad - 1.5              # a column as wide as its longest amount: a digit more takes some of the margin

        def wrap(sz):
            """The lines, as (start, end) in the text."""
            out, at = [], 0
            for para in text.split("\n"):
                a = b = at
                for w in re.finditer(r"[^ ]+", para):
                    if b > a and measure(a, at + w.end(), sz) > width:
                        out.append((a, b))
                        a = at + w.start()
                    elif b == a:
                        a = at + w.start()
                    b = at + w.end()
                out.append((a, b))
                at += len(para) + 1
            return out
        lines = wrap(size)
        for _ in range(30):
            too_wide = any(measure(a, b, size) > width for a, b in lines)
            if len(lines) * size * 1.18 <= cell.height - 1 and not too_wide:
                break
            if size < 4:                                # smaller than this nobody reads it
                self.cell_warning = "Il testo è troppo lungo per la sua cella: è scritto molto piccolo ed esce dai bordi."
                break
            size *= 0.92
            lines = wrap(size)
        lh = size * 1.18
        if len(lines) == 1 and st["base"] is not None and st["base"] < cell.height:
            y = cell.y0 + st["base"]
        else:
            y = cell.y0 + (cell.height - lh * len(lines)) / 2 + size * 0.9
            # what was at the top of a tall cell stays there, and so what was at its foot
            low = cell.y1 - 1 - size * 0.25 - (len(lines) - 1) * lh
            if st["base"] is not None and st.get("off", 0) < -3 and cell.y0 + st["base"] <= low:
                y = min(y, cell.y0 + st["base"])
            elif st["base"] is not None and st.get("off", 0) > 3:
                y = max(y, min(low, cell.y0 + st["foot"] - (len(lines) - 1) * lh))
        tws, put = [], []
        for k, (a, b) in enumerate(lines):
            w = measure(a, b, size)
            x = {"center": cell.x0 + (cell.width - w) / 2, "right": cell.x1 - pad - w}.get(st["align"], cell.x0 + pad)
            if s is not None:
                self._write_runs(page, tws, x, y + k * lh, runs(a, b, size), {})
            else:
                tws.append(fitz.TextWriter(page.rect, color=(0, 0, 0)))
                _append_words(tws[-1], (x, y + k * lh), text[a:b], font, size)
            put.append((x, y + k * lh, a, text[a:b], size / top, lambda n, a=a, z=size: measure(a, a + n, z)))
        for tw in tws:
            _write_upright(page, tw)
        return put

    def _edit_table(self, index, tid, changes, checkpoint=True):
        from .document import REDACT_KW, _redact
        with self.lock:
            page = self.doc[index]
            t = self._table(index, tid)
            spans = self._spans(page)
            todo = []
            for ch in changes:
                r, c = int(ch["r"]), int(ch["c"])
                if r >= len(t["rows"]) or c >= len(t["rows"][r]) or t["rows"][r][c] is None:
                    continue
                cell = t["rows"][r][c]
                if self._cell_text(spans, cell) == (ch.get("text") or "").strip():
                    continue
                todo.append((cell, ch.get("text") or "", self._cell_style(spans, cell, t)))
            if not todo:
                return self._table_cells(index, tid)
            if checkpoint:
                self._checkpoint(index)
            writers = [self._change_cell(page, spans, cell, text, st) for cell, text, st in todo]
            if sum(self._clear_cell(page, spans, cell) for cell, _, _ in todo):
                _redact(page, **REDACT_KW)
            self.cell_warning = ""
            for write in writers:
                write()
            self._touch(index)
            return {**self._table_cells(index, tid), "warning": self.cell_warning}

    def _table_lines(self, page, t):
        """Colour and width of the table's borders (from the drawing of its lines)."""
        box = t["bbox"]
        color, width = (0, 0, 0), 0.5
        try:
            for d in PG.drawings(page):
                r = _shown(page, d["rect"])
                if d.get("color") and abs(r.y1 - box.y1) < 2 and r.width > box.width * 0.3:
                    color, width = d["color"], d.get("width") or 0.5
                    break
                if d.get("color") and abs(r & box) > 0 and (r.height < 2 or r.width < 2):
                    color, width = d["color"], d.get("width") or 0.5
        except Exception:
            pass
        return color, float(width)

    def _things(self, page):
        """[(displayed box, xref, kind)] of what lies on the page besides text and drawings:
        "image", "solid" (fields, text boxes, stamps), "mark" (the other comments)."""
        out = [(fitz.Rect(o["rect"]) if o["src"] == "image" else PG.place(page, o["id"]), o["id"], "image" if o["src"] == "image" else "solid" if o["type"] in ("FreeText", "Stamp", "signature") else "mark")
               for o in self.objects(page.number)]
        return out + [(_shown(page, w.rect), w.xref, "solid") for w in page.widgets() or []]

    def _own_borders(self, drawn, page, top, bot):
        """(top, bottom) of the rows of a table where every cell has a border of its own, with a
        little room between them (as browsers draw them); None for the others."""
        if len(top) < 2:
            return None
        lines = []
        for d in drawn:
            for i in d["items"]:
                if i[0] not in ("l", "re", "qu"):
                    continue
                q = _shown(page, fitz.Rect(i[1], i[2]).normalize() if i[0] == "l" else i[1] if i[0] == "re" else i[1].rect)
                if q.width > 5:
                    lines += [(q.y0 + q.y1) / 2] if q.height < 2.5 else [q.y0, q.y1] if d.get("color") else []
        first, last = [min(lines, key=lambda y: abs(y - top[0]), default=top[0])], []
        for i in range(1, len(top)):
            near = sorted(y for y in lines if abs(y - (top[i] + bot[i - 1]) / 2) < 5)
            if not near or not 1.4 < near[-1] - near[0] < 7:
                return None
            last.append(near[0])
            first.append(near[-1])
        last.append(min(lines, key=lambda y: abs(y - bot[-1])))
        return first, last

    def _reshape(self, page, t, r, op):
        """How the drawing of a table changes when a row is added under r, or r is taken away:
        (drawings, how each piece changes (lift.bend), height of the row, the rows as they will
        be, True if the drawing of a row goes up or down with its text)."""
        rows, box, tol = t["rows"], t["bbox"], 1.5
        drawn = [(k, d, _shown(page, d["rect"])) for k, d in enumerate(PG.drawings(page))]
        mine = [(k, d, q) for k, d, q in drawn if q.x0 >= box.x0 - 4 and q.x1 <= box.x1 + 4 and q.y0 >= box.y0 - 4 and q.y1 <= box.y1 + 4]
        top, bot = [x[0].y0 for x in rows], [x[0].y1 for x in rows]
        n = len(rows)
        # one row white and one grey: the shades stay, only the text goes up or down
        shade = []
        for i in range(n):
            mid = fitz.Point(rows[i][0].x0 + 3, (top[i] + bot[i]) / 2)
            shade.append(next((tuple(d["fill"]) for _, d, q in reversed(mine) if d.get("fill") and mid in q and q.height < (bot[i] - top[i]) * 1.3), None))
        still = (not t.get("merged") and n >= 4 and max(bot[i] - top[i] for i in range(n)) - min(bot[i] - top[i] for i in range(n)) < 1 and shade[1] != shade[2]
                 and all(shade[i] == shade[i + 2] for i in range(1, n - 2))
                 and not any(top[i] + tol < q.y0 and q.y1 < bot[i] - tol for _, _, q in mine for i in range(n)))
        k = n - 1 if still else r
        ys = lambda pts, f: [[fitz.Point(q.x, f(q.y)) for q in pts]]
        apart = self._own_borders([d for _, d, _ in mine], page, top, bot)
        if apart:
            # every cell has its own border: what is drawn of a row is all between its two lines
            top, bot = apart
            like = 1 if op == "add" and r == 0 and n > 1 else r
            gap = top[1] - bot[0]
            h = bot[like] - top[like] + gap
            at = bot[r] + gap if op == "add" else top[r]
            its = lambda pts, i: min(q.y for q in pts) >= top[i] - gap / 2 and max(q.y for q in pts) <= bot[i] + gap / 2       # noqa: E731

            def how(pts):
                a, b = min(q.y for q in pts), max(q.y for q in pts)
                if op == "delete" and its(pts, r):
                    return []
                line = at - gap / 2 if op == "add" else bot[r] + gap / 2
                if op == "delete" and r == n - 1:
                    line = top[r] - gap / 2
                move = h if op == "add" else -h
                if op == "add" and r == n - 1 and a < top[r] - gap / 2 and b > bot[r]:            # the frame around them all
                    out = ys(pts, lambda y: y + h if y > top[r] else y)
                else:
                    out = ys(pts, lambda y: y + move if y > line else y)
                if op == "add" and its(pts, like):
                    out += ys(pts, lambda y: y + at - top[like])
                return out
            down = lambda row, dy: [fitz.Rect(c.x0, c.y0 + dy, c.x1, c.y1 + dy) for c in row]
            if op == "add":
                after = [list(x) for x in rows[:r + 1]] + [down(rows[like], at - top[like])] + [down(x, h) for x in rows[r + 1:]]
            else:
                after = [list(x) for x in rows[:r]] + [down(x, -h) for x in rows[r + 1:]]
            return [i for i, _, _ in mine], how, h, after, True
        if op == "add":
            like = k - 1 if still else 1 if k == 0 and n > 1 else k
            a0, a1, cut = top[like], bot[like], bot[k]
            h = a1 - a0

            def how(pts):
                a, b = min(q.y for q in pts), max(q.y for q in pts)
                if b <= cut + tol and not (k == n - 1 and a < top[k] - tol and b >= cut - tol):
                    out = [pts]
                elif a >= cut - tol and not (like > k and a <= cut + tol and b > a1 + tol):
                    out = ys(pts, lambda y: y + h)
                else:
                    edge = cut - tol if k == n - 1 else cut + tol
                    out = ys(pts, lambda y: y + h if y >= edge else y)
                if a >= a0 - tol and b <= a1 + tol and b > a0 + tol and (a <= a0 + tol or b >= a1 - tol):
                    out = ys(pts, lambda y: y + cut - a0) + out         # the same for the new row
                return out
            down = lambda row, dy: [fitz.Rect(c.x0, c.y0 + dy, c.x1, c.y1 + dy) for c in row]
            after = [list(x) for x in rows[:k + 1]] + [down(rows[like], cut - a0)] + [down(x, h) for x in rows[k + 1:]]
        else:
            a0, a1 = top[k], bot[k]
            h = a1 - a0

            def how(pts):
                a, b = min(q.y for q in pts), max(q.y for q in pts)
                if b <= a0 + tol:
                    return [pts]
                if b <= a1 + tol and b - a < tol and 0 < k < n - 1:       # the line under it: there is the one over it
                    return []
                if a >= a1 - tol:
                    return ys(pts, lambda y: y - h)
                if a >= a0 - tol and b <= a1 + tol:
                    return []
                return ys(pts, lambda y: y if y <= a0 + tol else y - h if y >= a1 - tol else a0)
            after = [list(x) for x in rows[:k]] + [[fitz.Rect(c.x0, c.y0 - h, c.x1, c.y1 - h) for c in x] for x in rows[k + 1:]]
        return [i for i, _, _ in mine], how, h, after, not still

    def _row_as_it_is(self, page, row, dy, room, along=("rule",)):
        """The text of a row taken dy up or down without writing it again: bold words, sizes
        and places stay. False if the row it goes to is too low for it."""
        self.resolver.note(page)
        lines = []
        for b in PG.text(page, "dict", self.TEXT_FLAGS)["blocks"]:
            for l in b.get("lines", []):
                r = _shown(page, l["bbox"])
                if row[0].y0 - 0.5 <= (r.y0 + r.y1) / 2 <= row[0].y1 + 0.5 and row[0].x0 - 1 <= r.x0 and r.x1 <= row[-1].x1 + 1:
                    own = self._line_list(dict(b, lines=[l], bbox=l["bbox"]), page)
                    if not own and any(s["text"].strip() and s.get("alpha", 255) > 0 for s in l["spans"]):
                        return False                    # it reads upwards
                    lines += own
        if any(l["bbox"].y1 - (l["bbox"].height * 0.15) + dy > room for l in lines):
            return False
        if lines:
            self._shift_lines(page, lines, 0, dy, along=along)
        return True

    def _carry(self, page, things, dy):
        """The pictures, fields and comments of a table's row go up or down with it."""
        from .graphics import _mapping
        PG.shift(page, [x for _, x, kind in things if kind != "image"], 0, dy)
        for r, x, kind in things:
            if kind == "image":
                self._move_image(page, x, r, _mapping(r, r + (0, dy, 0, dy)))

    def _shift_below(self, index, page, t, dy):
        """Move the text under the table by dy (a row added or removed), as far as the first
        drawing or picture: another table, a line, a photo stay where they are and so does
        their text."""
        from .graphics import image_role
        box = t["bbox"]
        stop, what = page.rect.y1 - 6, None
        # what is beside the table, and beside the text under it, stays
        under = sorted((b for b in self.blocks(index)["blocks"] if b["bbox"][1] >= box.y1 - 1), key=lambda b: b["bbox"][1])
        x0, x1, mine = box.x0, box.x1, []
        while True:
            more = [b for b in under if b not in mine and b["bbox"][0] < x1 and b["bbox"][2] > x0]
            if not more:
                break
            mine += more
            x0, x1 = min([x0] + [b["bbox"][0] for b in more]), max([x1] + [b["bbox"][2] for b in more])
        # a line under some words, a coloured band behind them: they go together
        said = [l for b in mine for l in self._raw_block(page, b["bbox"])[1] or ()]
        along = [fitz.Rect(m["rect"]) + (-1, -1, 1, 1) for m in (MK.find(page, said, self.TEXT_FLAGS) if said else ()) if m["kind"] in ("rule", "band")]
        for d in PG.drawings(page):
            r = _shown(page, d["rect"])
            if any(r in m for m in along) or d["type"] == "f" and min(d.get("fill") or (0,)) > 0.98:
                continue                                # (white on the paper: nothing to see)
            if r.y0 >= box.y1 + 1 and r.y0 < stop and r.x0 < x1 and r.x1 > x0:
                stop, what = r.y0, "un disegno"
        for img in LIFT.images(page):
            r = _shown(page, img["bbox"])
            # the paper laid over a row taken away is not a picture
            if r.y0 >= box.y1 - 1 and r.y0 < stop and r.x0 < x1 and r.x1 > x0 and abs(r) < abs(page.rect) * 0.6 \
                    and image_role(self.doc, img["xref"]) != "Cover":
                stop, what = r.y0, "un'immagine"
        below, edge = [], stop
        for b in sorted(mine, key=lambda b: -b["bbox"][3]):
            if b["bbox"][1] >= stop:
                continue
            # on a line, against a picture: it stays with it (and the rows over the total of an order with them)
            if what and b["bbox"][3] > stop - (3 if dy > 0 or stop == edge else (b["bbox"][3] - b["bbox"][1]) * 0.7):
                stop = b["bbox"][1]
                continue
            below.append(b)
        notes = [t for t in self._things(page) if t[2] != "image" and t[0].y0 >= box.y1 - 1 and t[0].x0 < x1 and t[0].x1 > x0]
        if dy > 0 and max([box.y1] + [b["bbox"][3] for b in below] + [r.y1 for r, _, kind in notes if kind == "solid" and r.y1 <= stop + 1]) + dy > stop:
            raise RuntimeError(f"Sotto la tabella c'è {what}: non c'è spazio per una riga in più." if what
                               else "Sotto la tabella non c'è spazio per una riga in più.")
        PG.shift(page, [x for r, x, _ in notes if r.y1 <= stop + 1], 0, dy)
        for b in sorted(below, key=lambda b: -b["bbox"][1] if dy > 0 else b["bbox"][1]):
            self.move_block(index, b["bbox"], 0, dy, checkpoint=False, along=False)

    def _draw_row(self, page, rows, color, lw):
        """A row more at the end of a table, where its drawing could not be changed."""
        from .document import _unrot, _view_matrix
        last = fitz.Rect(rows[-1][0].x0, rows[-1][0].y0, rows[-1][-1].x1, rows[-1][0].y1)
        h = last.height
        # shading of the last row repeats on the new one
        try:
            for d in PG.drawings(page):
                fr = _shown(page, d["rect"])
                if d.get("fill") and fr.y0 >= last.y0 - 1 and fr.y1 <= last.y1 + 1 and fr.width > 3:
                    page.draw_rect(_unrot(page, fitz.Rect(fr.x0, fr.y0 + h, fr.x1, fr.y1 + h)),
                                   color=None, fill=d["fill"], overlay=True)
        except Exception:
            pass
        y0, y1 = last.y1, last.y1 + h
        xs = sorted({round(c.x0, 2) for c in rows[-1]} | {round(rows[-1][-1].x1, 2)})
        shape, back = page.new_shape(), ~_view_matrix(page)
        for x in xs:
            a, b = fitz.Point(x, y0) * back, fitz.Point(x, y1) * back
            shape.draw_line(a, b)
        shape.draw_line(fitz.Point(last.x0, y1) * back, fitz.Point(last.x1, y1) * back)
        shape.finish(color=color, width=lw)
        shape.commit(overlay=True)

    def _table_row(self, index, tid, r, op):
        from .document import REDACT_KW, _redact, _to_text, _unrot, _view_matrix
        with self.lock:
            page = self.doc[index]
            t = self._table(index, tid)
            rows = t["rows"]
            r = int(r)
            if not (0 <= r < len(rows)):
                raise RuntimeError("Riga non trovata.")
            stuck = "Questa tabella ha celle unite: modifica le righe a mano."
            merged = any(c is None for row in rows for c in row) or len({len(x) for x in rows}) != 1
            if merged:                                  # side by side only (the totals of an invoice): a row is still a row
                rows = [[c for c in row if c] for row in rows]
                whole = lambda row: row and max(c.y1 for c in row) - min(c.y1 for c in row) < 1.5 and max(c.y0 for c in row) - min(c.y0 for c in row) < 1.5 \
                    and abs(sum(c.width for c in row) - t["bbox"].width) < 3 + len(row)             # noqa: E731
                if not all(whole(row) for row in rows):
                    raise RuntimeError(stuck)
                t = dict(t, rows=rows, merged=True)
            if op == "delete" and len(rows) < 2:
                raise RuntimeError("La tabella deve avere almeno una riga.")
            spans = self._spans(page)
            texts = [[self._cell_text(spans, c) if c else "" for c in row] for row in rows]
            styles = [[self._cell_style(spans, c, t) if c else None for c in row] for row in rows]
            last = fitz.Rect(rows[-1][0].x0, rows[-1][0].y0, rows[-1][-1].x1, rows[-1][0].y1)
            h = last.height
            box = t["bbox"]
            self._checkpoint(index)
            mine, how, high, after, whole = self._reshape(page, t, r, op)
            old = page.get_contents()
            area = box + (-3, -3, 3, 3)
            bent = bool(mine) and LIFT.bend(page, mine, area, how)
            if mine and not bent and LIFT.unfold(page):         # drawn from elsewhere in one piece
                mine, how, high, after, whole = self._reshape(page, t, r, op)
                old = page.get_contents()
                bent = LIFT.bend(page, mine, area, how)
            if merged and not bent:
                raise RuntimeError(stuck)
            if bent and op == "add":                    # first the room for it
                self.doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{c} 0 R" for c in old) + "]")
            if bent:
                h = high
            along = () if bent and whole else ("rule",)
            links = {j: [m for c in rows[j] for m in MK.links_in(page, c)] for j in range(r if op == "delete" else r + 1, len(rows))}
            inside = {j: [o for o in self._things(page) if rows[j][0].y0 - 2 <= o[0].y0 and o[0].y1 <= rows[j][0].y1 + 2
                          and box.x0 - 2 <= o[0].x0 and o[0].x1 <= box.x1 + 2] for j in range(r, len(rows))}
            if op == "add":
                self._shift_below(index, page, t, h)
                bent = bent and LIFT.bend(page, mine, area, how)
                color, lw = self._table_lines(page, t)
                new_rows = after if bent else [list(x) for x in rows] + [[fitz.Rect(c.x0, c.y0 + h, c.x1, c.y1 + h) for c in rows[-1]]]
                if not bent:
                    self._draw_row(page, rows, color, lw)
                moved = list(range(r + 1, len(rows)))           # these rows go one down
                for j in reversed(moved):
                    down = new_rows[j + 1][0].y0 - rows[j][0].y0
                    MK.place(page, links[j], lambda m: [m["rect"] + (0, down, 0, down)])
                    self._carry(page, inside[j], down)
                    if not self._row_as_it_is(page, rows[j], down, new_rows[j + 1][0].y1, along):
                        if sum(self._clear_cell(page, spans, c) for c in rows[j]):
                            _redact(page, **REDACT_KW)
                        for c, cell in enumerate(new_rows[j + 1]):
                            self._write_cell(page, cell, texts[j][c], styles[j][c])
            else:
                new_rows = after if bent else rows
                moved = list(range(r + 1, len(rows)))           # these rows go one up
                if sum(self._clear_cell(page, spans, c) for c in rows[r]):
                    _redact(page, **REDACT_KW)
                MK.place(page, links[r], lambda m: [])
                for _, x, kind in inside[r]:
                    if kind == "image":
                        self._drop_image(index, x, "Nella riga c'è un'immagine usata anche altrove: togli prima quella.")
                PG.drop(page, [x for _, x, kind in inside[r] if kind != "image"])
                for j in moved:
                    up = new_rows[j - 1][0].y0 - rows[j][0].y0
                    self._carry(page, inside[j], up)
                    MK.place(page, links[j], lambda m: [m["rect"] + (0, up, 0, up)])
                    if not self._row_as_it_is(page, rows[j], up, new_rows[j - 1][0].y1, along):
                        if sum(self._clear_cell(page, spans, c) for c in rows[j]):
                            _redact(page, **REDACT_KW)
                        for c, cell in enumerate(new_rows[j - 1]):
                            self._write_cell(page, cell, texts[j][c], styles[j][c])
                if not bent:
                    # the last row goes: its own lines are removed, what is left of the borders
                    # crossing it is covered with the paper
                    _, lw = self._table_lines(page, t)
                    band = fitz.Rect(box.x0 - lw * 2 - 1, last.y0 + lw * 0.75 + 0.2, box.x1 + lw * 2 + 1, last.y1 + lw * 2 + 0.5)
                    paper = self._paper_colour(page, last)
                    page.add_redact_annot(_to_text(page, band), fill=False)
                    _redact(page, images=fitz.PDF_REDACT_IMAGE_NONE,
                                          graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                                          text=fitz.PDF_REDACT_TEXT_REMOVE)
                    # a picture of the paper, not a filled rectangle: a rectangle would draw the
                    # edges of a new row for whoever looks for the table's lines
                    from PIL import Image
                    import io as _io
                    buf = _io.BytesIO()
                    Image.new("RGB", (2, 2), tuple(int(v * 255) for v in paper)).save(buf, "PNG")
                    xref = page.insert_image(_unrot(page, band), stream=buf.getvalue(), keep_proportion=False, overlay=True)
                    from .graphics import tag_image
                    tag_image(self.doc, xref, "Cover")
                self._shift_below(index, page, t, -h)
            self._touch(index)
            ts = self._find_tables(index)
            # the same table, found again (its id may change if tables moved)
            best = min(range(len(ts)), key=lambda k: abs(ts[k]["bbox"].x0 - box.x0) + abs(ts[k]["bbox"].y0 - box.y0)) \
                if ts else None
            res = self._table_cells(index, best) if best is not None else {"id": None, "cells": []}
            return {**res, "version": self.page_versions.get(index, 0)}

    def _paper_colour(self, page, rect):
        pix = page.get_pixmap(matrix=fitz.Matrix(1, 1), clip=rect & page.rect, alpha=False)
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        if not a.size:
            return (1, 1, 1)
        flat = a.reshape(-1, 3)
        light = flat[flat.mean(axis=1) >= np.percentile(flat.mean(axis=1), 50)]
        return tuple(float(v) / 255 for v in np.median(light, axis=0))

    # ================================================================== translation
    def translate_into(self, target, translator, progress=None, cancelled=None):
        """Translate every text of the document in place (call it on a copy): digital text
        is rewritten in its own box with its font (smaller if the translation is longer),
        writing read on scans is rewritten with the same hand. Returns how many, and how many
        could not be."""
        done = left = 0
        n = len(self.doc)
        for i in range(n):
            if cancelled and cancelled():
                raise RuntimeError("Traduzione interrotta.")
            with self.lock:
                data = self.blocks(i)
            blocks = [b for b in data["blocks"] if re.search(r"[^\W\d_]{2}", b["text"])]
            ink = [l for l in data["ink"] if l.get("source") != "unread" and re.search(r"[^\W\d_]{2}", l.get("text") or "")]
            boxes = [(o["id"], o["content"]) for o in self.objects(i) if o["type"] == "FreeText" and re.search(r"[^\W\d_]{2}", o["content"] or "")]
            texts = [b["text"] for b in blocks] + [l["text"] for l in ink] + [t for _, t in boxes]
            out = translator(texts, target) if texts else []
            for (oid, old), new in zip(boxes, out[len(blocks) + len(ink):]):
                if new and new.strip() != old.strip():
                    with self.lock:
                        page = self.doc[i]              # (kept: a comment does not keep its page)
                        PG.rewrite(self._annot_by_id(page, oid), new)
                        self._touch(i)
                    done += 1
            around = self._around(i, data["blocks"])
            blocks_at = {id(b): k for k, b in enumerate(data["blocks"])}
            for b, new in zip(blocks, out[:len(blocks)]):
                if not new or new.strip() == b["text"].strip():
                    continue
                try:
                    try:
                        res = self._edit_to_fit(i, b, new, around, len(data["blocks"]))
                    except RuntimeError:                # the line above, longer now, took it into its paragraph
                        mid = fitz.Point(b["bbox"][0] + 1, (b["bbox"][1] + b["bbox"][3]) / 2)
                        near = [q for q in self.blocks(i)["blocks"] if fitz.Rect(q["bbox"]).intersects(b["bbox"])]
                        whole = next((q for q in near if mid in fitz.Rect(q["bbox"]) and q["text"].count(b["text"]) == 1), None)
                        if whole:
                            res = self._edit_to_fit(i, whole, whole["text"].replace(b["text"], new), around, len(data["blocks"]))
                        else:                           # or the row above, written again, left its pieces (who plays, and whom) each on its own
                            for part, text in zip(b["text"].split("\n"), new.split("\n"), strict=True):
                                own = next(q for q in self.blocks(i)["blocks"] if q["text"].split("\n").count(part) == 1 and fitz.Rect(q["bbox"]).intersects(b["bbox"]))
                                said = "\n".join(text if t == part else t for t in own["text"].split("\n"))
                                res = self._edit_to_fit(i, own, said, around, len(data["blocks"])) if text != part else {}
                    box = res.get("box")
                    if box:                             # what comes after must not run into it as it is now
                        around[blocks_at[id(b)]] = fitz.Rect(box)
                    done += 1
                except Exception:
                    left += 1
            for l, new in zip(ink, out[len(blocks):len(blocks) + len(ink)]):
                if not new or new.strip() == l["text"].strip():
                    continue
                try:
                    self.edit_ink(i, l["id"], new)
                    done += 1
                except Exception:
                    left += 1
            if progress:
                progress(i, n)
        return done, left

    def _around(self, index, blocks):
        """What a text of the page must not run into: the other texts, pictures, lines and boxes."""
        page = self.doc[index]
        m, out = page.rotation_matrix, [fitz.Rect(b["bbox"]) for b in blocks]
        for d in PG.drawings(page):
            for it in d["items"]:
                r = fitz.Rect(it[1]) if it[0] == "re" else fitz.Rect(it[1], it[2]) if it[0] == "l" else fitz.Rect(d["rect"])
                out.append((r * m).normalize())
        return out + [fitz.Rect(o["rect"]) for o in self.objects(index) if o["src"] == "image"]

    def _edit_to_fit(self, index, b, new, around, texts=0):
        """A block written again in the place it has, its letters smaller only when needed. texts: how many of the
        things around it, the first ones, are texts."""
        from .document import NoRoom
        box, R = fitz.Rect(b["bbox"]), self.doc[index].rect
        right, low = max(R.x1 - 18, box.x1 + 1), max(R.y1 - 18, box.y1 + 1)
        led = any(r.x0 > box.x1 + b["size"] * 2 and abs(r.y1 - box.y1) < 3 for r in around[:texts])
        for k, r in enumerate(around):
            if led and k >= texts and r.height < 2.5 and box.y1 - b["size"] * 0.7 < r.y0 < box.y1 + 1 and r.x0 > box.x1 - 1:
                continue                            # (the dots from a thing to its price)
            if r.height < 2.5 and r.x0 > box.x0 - 1 and r.x1 < box.x1 + 1 and box.y0 < r.y0 < box.y1 + 1.5:
                continue                            # (the line under some words of its own)
            if r.x0 < box.x0 + 1 and r.y0 < box.y0 + 1 and r.x1 > box.x1 - 1 and r.y1 > box.y1 - 1:
                if r != box and k >= texts:             # the box or the coloured band it is in
                    right, low = min(right, r.x1 - 1), min(low, r.y1)
            elif r.y0 > box.y1 - 1.5 and r.x0 < box.x1 and r.x1 > box.x0:
                low = min(low, max(r.y0, box.y1 + 0.5))
            elif r.x0 > box.x1 - 1 and r.y0 < box.y1 - 1 and r.y1 > box.y0 + 1:
                right = min(right, max(r.x0 - b["size"], box.x1 + 0.5))          # (closer than this they would become one text)
        for scale in (None, 0.94, 0.88, 0.82, 0.76, 0.7, 0.65, 0.6):
            try:
                return self.edit_block(index, b["bbox"], new, {"scale": scale}, checkpoint=False, room=(right, low), was=b["text"])
            except NoRoom:
                pass
        return self.edit_block(index, b["bbox"], new, {"scale": scale}, checkpoint=False, was=b["text"])


# ---------------------------------------------------------------- translation service
LANGS = {"it": "Italiano", "en": "Inglese", "fr": "Francese", "de": "Tedesco", "es": "Spagnolo",
         "pt": "Portoghese", "nl": "Olandese", "ro": "Rumeno", "pl": "Polacco", "ru": "Russo",
         "uk": "Ucraino", "ar": "Arabo", "zh-CN": "Cinese", "ja": "Giapponese", "sq": "Albanese",
         "el": "Greco", "tr": "Turco", "hr": "Croato", "sl": "Sloveno", "sv": "Svedese"}


def _google(text, target):
    url = ("https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&dt=t&tl="
           + urllib.parse.quote(target) + "&q=" + urllib.parse.quote(text))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 CalamoPDF"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    return "".join(seg[0] for seg in data[0] if seg and seg[0])


def _mymemory(text, target):
    url = ("https://api.mymemory.translated.net/get?langpair=" + urllib.parse.quote("autodetect|" + target)
           + "&q=" + urllib.parse.quote(text))
    req = urllib.request.Request(url, headers={"User-Agent": "CalamoPDF"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.loads(r.read().decode("utf-8"))
    if str(data.get("responseStatus")) != "200":            # what comes instead of the text is a warning
        raise OSError("MyMemory: " + str(data.get("responseDetails"))[:120])
    return data["responseData"]["translatedText"]


def _in_pieces(fn, text, target, most):
    """fn on a text of any length: these services take only so many bytes at a time. Cut after a
    sentence where possible, or between two words."""
    out = []
    while text:
        n = len(text)
        while len(text[:n].encode("utf-8")) > most:
            n = n * most // len(text[:n].encode("utf-8")) if n > 8 else n - 1
        if n < len(text):
            ends = [m.end() for m in re.finditer(r"[.!?;:]\s+", text[:n])] or [m.end() for m in re.finditer(r"\s+", text[:n])]
            n = ends[-1] if ends else n
        piece, text = text[:n], text[n:]
        words = piece.strip()
        at = piece.index(words) if words else 0
        out.append(piece[:at] + (fn(words, target) if words else "") + piece[at + len(words):])
    return "".join(out)


def translate_texts(texts, target):
    """Translate a list of texts (line breaks kept). Online: Google Translate, MyMemory if
    that does not answer."""
    def one(text):
        parts = text.split("\n")
        out = []
        for p in parts:
            if not p.strip():
                out.append(p)
                continue
            last = None
            for fn, most in ((_google, 1800), (_mymemory, 480)):
                try:
                    out.append(_in_pieces(fn, p, target, most))
                    break
                except Exception as e:      # try the other service
                    last = e
            else:
                raise RuntimeError("Traduzione non disponibile: controlla la connessione a internet. "
                                   f"({last.__class__.__name__})")
        return "\n".join(out)
    with ThreadPoolExecutor(6) as ex:
        return list(ex.map(one, texts))
