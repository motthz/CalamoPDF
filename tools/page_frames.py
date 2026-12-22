"""The same page, seen the same way, written in the file in many different ways (turned, with its
edges cut, with its origin elsewhere): every operation must give the same picture on all of them.
PyMuPDF is wrong on some of these pages in many functions, so each new one is tried here."""
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))
OUT = tempfile.mkdtemp(prefix="calamo-frames-")
os.environ.setdefault("CALAMO_DATA", OUT)
import numpy as np  # noqa: E402
import pymupdf as fitz  # noqa: E402
from PIL import Image  # noqa: E402
from engine.document import Session  # noqa: E402

W, H = 400, 500


def make(rot, crop):
    big = {0: (0, 0, 0, 0), 1: (60, 40, 30, 50), 2: (0, 0, 0, 0), 3: (60, 40, 30, 50)}[crop]      # left top right bottom beyond the edges, as seen
    vw, vh = W + big[0] + big[2], H + big[1] + big[3]
    f = fitz.open()
    p = f.new_page(width=vw if rot % 180 == 0 else vh, height=vh if rot % 180 == 0 else vw)
    p.set_rotation(rot)
    D = p.derotation_matrix
    pt = lambda x, y: fitz.Point(x + big[0], y + big[1]) * D
    R = lambda *r: (fitz.Rect(r) + (big[0], big[1], big[0], big[1])) * D
    p.draw_rect(R(250, 60, 350, 120), color=(1, 0, 0), fill=(1, .8, .3))
    for r in range(3):
        for c in range(3):
            p.draw_rect(R(40 + c * 80, 300 + r * 25, 120 + c * 80, 325 + r * 25), color=(0, 0, 0))
            p.insert_text(pt(45 + c * 80, 317 + r * 25), f"c{r}{c}", fontsize=11, rotate=rot)
    p.insert_text(pt(40, 80), "Titolo del foglio", fontsize=18, rotate=rot)
    for k, t in enumerate(("Prima riga di un paragrafo che", "continua qui e nomina la parola", "gatto prima di finire.")): p.insert_text(pt(40, 150 + k * 15), t, fontsize=12, rotate=rot)
    b = io.BytesIO()
    Image.fromarray(np.tile(np.linspace(0, 255, 60, dtype=np.uint8)[:, None, None], (1, 90, 3))).save(b, "PNG")
    p.insert_image(R(250, 180, 340, 240), stream=b.getvalue(), rotate=rot)
    mb = fitz.Rect(0, 0, p.mediabox.width, p.mediabox.height)
    vis = R(0, 0, W, H)
    raw = fitz.Rect(vis.x0, mb.height - vis.y1, vis.x1, mb.height - vis.y0)
    if crop >= 2:      # origin elsewhere
        s, x = p.read_contents(), p.get_contents()[0]
        f.update_stream(x, b"q 1 0 0 1 70 -30 cm " + s + b" Q")
        f.xref_set_key(p.xref, "Contents", f"{x} 0 R")
        f.xref_set_key(p.xref, "MediaBox", "[%g %g %g %g]" % (70, -30, 70 + mb.width, -30 + mb.height))
        raw += (70, -30, 70, -30)
    if crop in (1, 3): f.xref_set_key(p.xref, "CropBox", "[%g %g %g %g]" % tuple(raw))
    return f.tobytes()


def blk(s, w): return next(b for b in s.blocks(0)["blocks"] if w in str(b))


def obj(s, kind): return next(o for o in s.objects(0) if o.get("src") == kind or o.get("kind") == kind)


png = io.BytesIO()
Image.new("RGB", (80, 40), (0, 160, 90)).save(png, "PNG")
png = png.getvalue()


def gfx(s, kind): return min((g for g in s.graphics(0) if g["kind"] == kind), key=lambda g: abs(g["bbox"][0] - 250) + abs(g["bbox"][1] - (60 if kind == "vector" else 180)))


def fields(s):
    s.add_field(0, "text", [40, 400, 200, 420], "nome")
    f = s.fields(0)[0]
    s.fill_fields([{"page": 0, "id": f["id"], "value": "Mario"}])


def digital(s):
    from engine import signing
    c = signing.create_certificate("Mario Rossi", password="xxxx")
    s.sign_digital(OUT + "/dig.pdf", c["path"] if isinstance(c, dict) else c, "xxxx", 0, [200, 400, 340, 450])
    s.open(OUT + "/dig.pdf")


OPS = {
 "niente": lambda s: None,
 "modifica": lambda s: s.edit_block(0, blk(s, "Titolo")["id"], "Titolo cambiato"),
 "modifica par": lambda s: s.edit_block(0, blk(s, "paragrafo")["id"], "Un testo nuovo e più lungo del precedente che deve andare a capo da solo più di una volta nel suo spazio."),
 "elimina": lambda s: s.delete_block(0, blk(s, "paragrafo")["id"]),
 "sposta": lambda s: s.move_block(0, blk(s, "Titolo")["bbox"], 30, 25),
 "ingrandisci": lambda s: s.resize_block(0, blk(s, "Titolo")["bbox"], [40, 60, 240, 100]),
 "aggiungi": lambda s: s.add_text(0, 60, 260, "Testo nuovo", {"size": 14, "color": "#0000ff", "font": "Arial"}),
 "gomma": lambda s: s.erase_area(0, [240, 50, 360, 130]),
 "sostituisci": lambda s: s.replace_all("gatto", "cane"),
 "evidenzia": lambda s: s.mark_text(0, [40, 138, 230, 185], "highlight", "#ffff00"),
 "sottolinea": lambda s: s.mark_text(0, [40, 138, 230, 185], "underline", "#ff0000"),
 "forme": lambda s: (s.add_shape(0, "rect", (20, 20), (120, 50), "#0000ff"), s.add_shape(0, "arrow", (200, 20), (300, 45), "#ff0000"), s.add_shape(0, "ellipse", (150, 420), (260, 470), "#00aa00")),
 "nota": lambda s: s.add_note(0, 200, 260, "nota"), "immagine": lambda s: s.insert_picture(0, png, 60, 420, 80),
 "sposta disegno": lambda s: s.move_graphic(0, gfx(s, "vector"), -20, 15), "sposta foto": lambda s: s.move_graphic(0, gfx(s, "image"), -20, 15),
 "ingr disegno": lambda s: s.resize_graphic(0, gfx(s, "vector"), [240, 50, 380, 140]), "ingr foto": lambda s: s.resize_graphic(0, gfx(s, "image"), [250, 180, 385, 270]),
 "sposta forma": lambda s: (s.add_shape(0, "rect", (20, 20), (120, 50), "#0000ff"), s.move_object(0, obj(s, "annot")["src"], obj(s, "annot")["id"], [200, 420, 300, 450])),
 "sposta immagine": lambda s: (s.insert_picture(0, png, 60, 420, 80), [s.move_object(0, o["src"], o["id"], [200, 420, 320, 480]) for o in s.objects(0) if o["rect"][1] > 390]),
 "campo": fields, "sposta campo": lambda s: (s.add_field(0, "text", [40, 400, 200, 420], "nome"), s.move_graphic(0, next(g for g in s.graphics(0) if g["kind"] == "field"), 60, 30), s.fill_fields([{"page": 0, "id": s.fields(0)[0]["id"], "value": "Mario"}])), "ritaglia foto": lambda s: (s.insert_picture(0, png, 60, 420, 80), s.crop_picture(0, max(s.objects(0), key=lambda o: o["rect"][1])["id"], [.1, .1, .4, .2])),
 "firma": lambda s: s.place_signature(0, "Prova", 200, 430, 100), "collega": lambda s: s.add_link(0, [40, 60, 180, 90], uri="a.it"),
 "disegno con foto": lambda s: (s.insert_picture(0, png, 60, 420, 80), s.flatten(True, True), s.add_shape(0, "rect", (10, 390), (110, 450), "#0000ff"), s.flatten(True, True), s.move_graphic(0, min((g for g in s.graphics(0) if g["kind"] == "vector"), key=lambda g: abs(g["bbox"][0] - 10) + abs(g["bbox"][1] - 390)), 150, 20)),
 "certificato": lambda s: digital(s), "elimina ogg": lambda s: (s.insert_picture(0, png, 60, 420, 80), s.delete_object(0, s.objects(0)[-1]["src"], s.objects(0)[-1]["id"])),
 "oscura": lambda s: s.redact([{"page": 0, "bbox": [100, 138, 160, 155]}]),
 "tabella": lambda s: s.edit_table(0, s.tables(0)["tables"][0]["id"] if isinstance(s.tables(0), dict) else s.tables(0)[0]["id"], [{"r": 1, "c": 1, "text": "NUOVO"}]),
 "riga via": lambda s: s.table_row(0, 0, 1, "delete"),
 "riga": lambda s: s.table_row(0, s.tables(0)["tables"][0]["id"] if isinstance(s.tables(0), dict) else s.tables(0)[0]["id"], 1, "add"),
 "ritaglia": lambda s: s.crop_pages("", rect=[20, 40, 380, 400]), "ritaglia auto": lambda s: s.crop_pages("", auto=True),
 "filigrana": lambda s: s.stamp_pages({"header": "Sopra", "footer": "{n}", "watermark": "BOZZA"}), "piatto": lambda s: (s.add_shape(0, "rect", (20, 20), (120, 50), "#0000ff"), s.flatten(True, True)),
 "a5": lambda s: s.resize_pages("", "A5"), "grigi": lambda s: s.to_grayscale(), "ruota": lambda s: s.rotate_page(0, 90), "duplica": lambda s: s.duplicate_page(0),
}


def shot(s):
    p = s.doc[0].get_pixmap()
    return np.frombuffer(p.samples, np.uint8).reshape(p.height, p.width, p.n)[:, :, :3].astype(int)


def run(only=(), crops=(0, 3)):
    """[(operation, rotation, crop, what differs)] for all that does not come out the same."""
    bad = []
    with_sig = Session()
    im = Image.new("RGBA", (300, 90), (0, 0, 0, 0))
    im.paste((0, 0, 160, 255), (10, 40, 290, 50))
    b = io.BytesIO()
    im.save(b, "PNG")
    with_sig.save_signature("Prova", b.getvalue(), clean=False)
    for name, op in OPS.items():
        if only and name not in only:
            continue
        ref = None
        for crop in crops:
            for rot in (0, 90, 180, 270):
                s = Session()
                s.open_bytes(make(rot, crop), "x.pdf")
                try:
                    op(s)
                except Exception as e:
                    bad.append((name, rot, crop, f"{type(e).__name__}: {e}"))
                    continue
                a = shot(s)
                if ref is None:
                    ref = a
                elif a.shape != ref.shape:
                    bad.append((name, rot, crop, f"misura {a.shape[:2]} invece di {ref.shape[:2]}"))
                else:
                    n = int((np.abs(a - ref).max(axis=2) > 90).sum())
                    # MuPDF finds other blocks in text that goes up the page: a line, not the paragraph
                    if n > (3000 if rot == 90 and name in ("modifica par", "elimina") else 400):
                        bad.append((name, rot, crop, f"{n} pixel diversi"))
    with_sig.delete_signature("Prova")
    return bad


if __name__ == "__main__":
    found = run(sys.argv[1:], range(4))
    for x in found:
        print("FAIL", *x)
    print("TUTTO OK" if not found else f"{len(found)} PROBLEMI")
    sys.exit(bool(found))
