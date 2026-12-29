"""Engine test of the PDF tools: forms, pages, bookmarks, links, properties, security,
grayscale, PDF/A, export, digital signatures, repair and batch. Runs anywhere (no Windows
OCR needed).   python tools/test_pdftools.py"""
import io
import json
import math
import os
import re
import shutil
import sys
import time
import traceback
import urllib.request

# the Windows console (cp1252) cannot print every character of the results
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "build", "pdftools")
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK)
os.environ["CALAMO_DATA"] = os.path.join(WORK, "data")
sys.path.insert(0, os.path.join(ROOT, "app"))
import numpy as np  # noqa: E402
import pymupdf as fitz  # noqa: E402
from engine.document import Session  # noqa: E402
from engine import batch, files, signing  # noqa: E402

failed = 0


def ok(name, cond, extra=""):
    global failed
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra != "" else ""))
    if not cond:
        failed += 1


def check(name, fn):
    try:
        fn()
    except Exception:
        global failed
        failed += 1
        print("FAIL " + name + " (eccezione)")
        traceback.print_exc()


def P(name):
    return os.path.join(WORK, name)


def make_form():
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    p.insert_text((60, 60), "Modulo di iscrizione", fontsize=18)
    p.insert_text((60, 110), "Nome: ____________________", fontsize=11)
    p.insert_text((60, 140), "Cognome: .......................................", fontsize=11)
    p.insert_text((60, 170), "Città", fontsize=11)
    p.draw_line((110, 172), (300, 172), color=(0, 0, 0), width=0.8)
    p.draw_rect((60, 190, 72, 202), color=(0, 0, 0), width=0.8)
    p.insert_text((78, 200), "Accetto le condizioni", fontsize=11)
    # a table must not become fields
    for i in range(3):
        p.draw_line((60, 300 + i * 20), (400, 300 + i * 20), color=(0, 0, 0))
    for x in (60, 230, 400):
        p.draw_line((x, 300), (x, 340), color=(0, 0, 0))
    p.insert_text((65, 315), "Voce", fontsize=10)
    # some text with a heading for bookmarks
    for k in range(3):
        q = d.new_page(width=595, height=842)
        q.insert_text((60, 80), f"Capitolo {k + 1}", fontsize=20)
        q.insert_text((60, 120), "Testo del capitolo con alcune parole di contenuto normale.", fontsize=11)
        q.insert_text((60, 140), "Altro testo del capitolo per avere un corpo del testo.", fontsize=11)
    d.save(P("form.pdf"))


def t_forms():
    s = Session()
    s.open(P("form.pdf"))
    r = s.detect_fields("1")
    names = sorted(f["name"] for f in r["fields"])
    kinds = sorted(f["kind"] for f in r["fields"])
    ok("riconoscimento campi: 4 trovati", r["added"] == 4, f"{names} {kinds}")
    ok("nomi dai testi accanto", "Nome" in names and "Cognome" in names and "Città" in names, names)
    ok("casella di spunta", "checkbox" in kinds)
    f = {x["name"]: x for x in r["fields"]}
    vals = [{"page": 0, "id": f["Nome"]["id"], "value": "Mario"}]
    cb = next(x for x in r["fields"] if x["kind"] == "checkbox")
    vals.append({"page": 0, "id": cb["id"], "value": True})
    r = s.fill_fields(vals)
    f = {x["name"]: x for x in r["fields"]}
    ok("compila testo", f["Nome"]["value"] == "Mario")
    r = s.fill_fields([{"page": 0, "id": f["Nome"]["id"], "value": ""}])
    ok("svuota un campo", next(x for x in r["fields"] if x["name"] == "Nome")["value"] == "" and "Mario" not in s.doc[0].get_text())
    s.fill_fields([{"page": 0, "id": f["Nome"]["id"], "value": "Mario"}])
    ok("compila casella", next(x for x in r["fields"] if x["kind"] == "checkbox")["value"] is True)
    r = s.add_field(0, "combo", [300, 400, 450, 420], "Provincia", ["MI", "RM", "TO"])
    pv = next(x for x in r["fields"] if x["name"] == "Provincia")
    ok("nuovo menu a tendina", pv["kind"] == "combo" and pv["options"] == ["MI", "RM", "TO"] and pv["value"] == "MI")
    s.fill_fields([{"page": 0, "id": pv["id"], "value": "RM"}])
    ok("scelta menu", next(x for x in s.fields() if x["name"] == "Provincia")["value"] == "RM")
    s.add_field(0, "radio", [300, 450, 312, 462], "Sesso")
    r2 = s.add_field(0, "radio", [340, 450, 352, 462], "Sesso")
    rad = [x for x in r2["fields"] if x["kind"] == "radio"]
    ok("gruppo di scelte", len(rad) == 2 and rad[0]["name"] == rad[1]["name"], [x["name"] for x in rad])
    s.fill_fields([{"page": 0, "id": rad[1]["id"], "value": True}])
    rad = [x for x in s.fields() if x["kind"] == "radio"]
    ok("scelta singola", [x["value"] for x in rad] == [False, True], [x["value"] for x in rad])
    s.add_field(0, "signature", [300, 600, 500, 660], "Firma del richiedente")
    s.delete_field(0, pv["id"])
    ok("campo eliminato", not any(x["name"] == "Provincia" for x in s.fields()))
    s.save(P("form-compilato.pdf"))
    d = fitz.open(P("form-compilato.pdf"))
    vals = {w.field_name: w.field_value for w in d[0].widgets()}
    ok("valori salvati nel file", vals.get("Nome") == "Mario", vals)
    s.undo()
    ok("annulla", any(x["name"] == "Provincia" for x in s.fields()))
    s.redo()
    s.flatten(True, False)
    ok("appiattisci moduli", not s.fields() and "Mario" in s.doc[0].get_text())


def t_pages():
    s = Session()
    s.open(P("form.pdf"))
    r = s.crop_pages("1", margins=[10, 10, 10, 10])
    ok("ritaglia margini", abs(r["pages"][0]["w"] - (595 - 20 * 72 / 25.4)) < 1, r["pages"][0])
    s.reset_crop("1")
    ok("annulla ritaglio", abs(s.info()["pages"][0]["w"] - 595) < 0.5)
    s.doc[1].set_rotation(90)
    s.crop_pages("2", rect=[50, 40, 500, 400])
    ok("ritaglia rettangolo su pagina ruotata", abs(s.info()["pages"][1]["w"] - 450) < 1 and abs(s.info()["pages"][1]["h"] - 360) < 1,
       s.info()["pages"][1])
    s.crop_pages("2", rect=[10, 10, 300, 200])          # crop of a cropped page
    ok("ritaglio di una pagina già ritagliata", abs(s.info()["pages"][1]["w"] - 290) < 1, s.info()["pages"][1])
    r = s.crop_pages("3", auto=True)
    ok("ritaglio automatico", r["cropped"] == 1 and r["pages"][2]["w"] < 595)
    r = s.resize_pages("4", "A3")
    ok("ridimensiona in A3", abs(r["pages"][3]["w"] - 841.89) < 1 and "Capitolo 3" in s.doc[3].get_text())
    ok("ridimensiona: stesse pagine", len(s.doc) == 4)
    nup = fitz.open(stream=s.nup_bytes(2, 1, "A4"), filetype="pdf")
    ok("2 pagine per foglio", len(nup) == 2 and nup[0].rect.width > nup[0].rect.height, [len(nup), nup[0].rect])
    ok("4 per foglio", len(fitz.open(stream=s.nup_bytes(2, 2, "A4"), filetype="pdf")) == 1)
    bk = fitz.open(stream=s.booklet_bytes("A4"), filetype="pdf")
    t0 = bk[0].get_text()
    ok("opuscolo", len(bk) == 2 and "Capitolo 3" in t0 and "Modulo" in t0, [len(bk), t0[:60]])


def t_bookmarks_links_props():
    s = Session()
    s.open(P("form.pdf"))
    prop = s.bookmarks_from_headings()
    titles = [b["title"] for b in prop]
    ok("titoli trovati", all(f"Capitolo {k}" in titles for k in (1, 2, 3)), titles)
    s.set_bookmarks(prop + [{"level": 5, "title": "Sotto", "page": 99}])
    bm = s.bookmarks()
    ok("segnalibri salvati e corretti", bm[-1]["level"] <= bm[-2]["level"] + 1 and bm[-1]["page"] == 3, bm[-2:])
    r = s.add_link(0, [60, 40, 260, 65], uri="www.esempio.it")
    ok("link web", r["links"][0]["uri"] == "https://www.esempio.it", r["links"])
    r = s.add_link(0, [60, 95, 260, 115], target_page=2)
    ok("link a pagina", any(l["kind"] == "page" and l["page"] == 2 for l in r["links"]), r["links"])
    r = s.delete_link(0, r["links"][0]["id"])
    ok("link eliminato", len(r["links"]) == 1)
    r = s.set_properties({"title": "Iscrizione", "author": "Ufficio", "lang": "it-IT"})
    ok("proprietà", r["properties"]["title"] == "Iscrizione" and r["properties"]["lang"] == "it-IT")
    r = s.stamp_pages({"footer": "{bates}", "align": "right", "bates_prefix": "CAUSA-", "bates_digits": 5, "bates_start": 7})
    ok("numerazione Bates", "CAUSA-00007" in s.doc[0].get_text() and "CAUSA-00010" in s.doc[3].get_text())
    s.save(P("segnalibri.pdf"))
    d = fitz.open(P("segnalibri.pdf"))
    ok("segnalibri e link nel file", len(d.get_toc()) == 5 and d[0].first_link is not None)


def t_security_color():
    s = Session()
    s.open(P("form.pdf"))
    s.save_protected(P("protetto.pdf"), "segreta", "", True, False, False)
    s2 = Session()
    try:
        s2.open(P("protetto.pdf"))
        ok("serve la password", False)
    except RuntimeError as e:
        ok("serve la password", str(e) == "PASSWORD_REQUIRED")
    s2.open(P("protetto.pdf"), "segreta")
    s2.add_text(0, 300, 500, "Aggiunto", {"family": "Arial", "size": 12, "color": "#000000"})
    s2.save()
    ok("salva mantiene la password", fitz.open(P("protetto.pdf")).needs_pass)
    s2.undo()
    s2.save()
    ok("dopo annulla resta protetto", fitz.open(P("protetto.pdf")).needs_pass)
    s2.save_unlocked(P("sbloccato.pdf"))
    d = fitz.open(P("sbloccato.pdf"))
    ok("copia senza password", not d.needs_pass and not d.is_encrypted and "Modulo" in d[0].get_text())
    s2.remove_password()
    s2.save()
    ok("togli password al documento", not fitz.open(P("protetto.pdf")).needs_pass)
    d = fitz.open()
    p = d.new_page()
    p.draw_rect((50, 50, 200, 200), color=(1, 0, 0), fill=(0, 0.6, 1))
    d.save(P("colori.pdf"))
    s3 = Session()
    s3.open(P("colori.pdf"))
    s3.to_grayscale()
    px = s3.doc[0].get_pixmap()
    c = px.pixel(100, 100)
    ok("scala di grigi", c[0] == c[1] == c[2], c)


def t_pdfa_export():
    d = fitz.open()
    p = d.new_page()
    p.insert_text((72, 100), "Testo in Helvetica non incorporato, àèé", fontsize=13)
    p.insert_text((72, 140), "Times", fontsize=13, fontname="tiro")
    p.insert_text((300, 400), "Ruotato", fontsize=13, rotate=90)
    a = p.add_text_annot((400, 100), "nota")
    d.set_metadata({"title": ""})
    d.save(P("non-pdfa.pdf"))
    s = Session()
    s.open(P("non-pdfa.pdf"))
    pre = s.preflight()
    ok("verifica trova i problemi", not pre["pdfa"] and any(i["label"] == "Caratteri incorporati" and not i["ok"] for i in pre["items"]))
    r = s.save_pdfa(P("archivio.pdf"))
    ok("PDF/A senza problemi residui", r["ok"], r["left"])
    a = fitz.open(P("archivio.pdf"))
    txt = a[0].get_text()
    ok("PDF/A: testo intatto", "Helvetica non incorporato, àèé" in txt and "Times" in txt and "Ruotato" in txt, txt)
    ok("PDF/A: niente caratteri mancanti", not any(f[1] == "n/a" for f in a[0].get_fonts()), a[0].get_fonts())
    ok("PDF/A: metadati", "pdfaid:part>2" in a.get_xml_metadata() and a.metadata["title"] == "archivio")
    s.export_text(P("testo.txt"))
    ok("esporta testo", "Times" in open(P("testo.txt"), encoding="utf-8").read())
    s.export_html(P("pagina.html"))
    ok("esporta HTML", "Helvetica" in open(P("pagina.html"), encoding="utf-8").read())
    s2 = Session()
    s2.open(os.path.join(ROOT, "samples", "esempio.pdf"))
    r = s2.export_pptx(P("slide.pptx"))
    from pptx import Presentation
    prs = Presentation(P("slide.pptx"))
    texts = " ".join(sh.text_frame.text for sl in prs.slides for sh in sl.shapes if sh.has_text_frame)
    ok("esporta PowerPoint", len(prs.slides) == len(s2.doc) and "Relazione" in texts, texts[:80])


def t_signatures():
    c = signing.create_certificate("Mario Rossi", "mario@example.com", "", "prova1234")
    ok("certificato creato", os.path.exists(c["path"]))
    info = signing.certificate_info(c["path"], "prova1234")
    ok("info certificato", info["name"] == "Mario Rossi" and info["selfSigned"])
    try:
        signing.certificate_info(c["path"], "sbagliata")
        ok("password certificato errata", False)
    except RuntimeError as e:
        ok("password certificato errata", "errata" in str(e))
    s = Session()
    s.open(P("form.pdf"))
    s.add_field(0, "signature", [300, 600, 500, 660], "Firma")
    s.save(P("da-firmare.pdf"))
    r = s.sign_digital(P("firmato.pdf"), c["path"], "prova1234", 0, [60, 700, 260, 760], reason="Approvazione", location="Milano")
    ok("firma digitale", os.path.exists(r["path"]) and r["signer"] == "Mario Rossi")
    s2 = Session()
    s2.open(P("firmato.pdf"))
    v = s2.verify_signatures()["signatures"]
    ok("verifica firma", len(v) == 1 and v[0]["intact"] and not v[0]["changedAfter"], v)
    # second signature into the empty field: the first stays valid
    s2.sign_digital(P("firmato2.pdf"), c["path"], "prova1234", field="Firma")
    s3 = Session()
    s3.open(P("firmato2.pdf"))
    v = s3.verify_signatures()["signatures"]
    ok("seconda firma nel campo", len(v) == 2 and all(x["intact"] for x in v), [(x["field"], x["summary"]) for x in v])
    ok("campo firma risulta firmato", any(f["kind"] == "signature" and f["signed"] for f in s3.fields()))
    # tampering
    data = bytearray(open(P("firmato.pdf"), "rb").read())
    k = data.find(b"Modulo di iscrizione")
    if k < 0:                                   # compressed: change a byte inside the first stream
        k = data.find(b"stream") + 20
    data[k] = data[k] ^ 1
    open(P("manomesso.pdf"), "wb").write(data)
    s4 = Session()
    s4.open(P("manomesso.pdf"))
    v = s4.verify_signatures()["signatures"]
    ok("manomissione rilevata", v and not v[0]["intact"], v and v[0]["summary"])


def t_repair_batch():
    data = open(P("form.pdf"), "rb").read()
    cut = data[: data.rfind(b"xref")]               # no cross-reference table
    open(P("rotto.pdf"), "wb").write(cut + b"garbage")
    r = files.repair(P("rotto.pdf"), P("riparato.pdf"))
    ok("ripara", r["repaired"] and r["pages"] == 4 and "Modulo" in fitz.open(P("riparato.pdf"))[0].get_text(), r)
    out = os.path.join(WORK, "lotto")
    os.makedirs(out)
    srcs = [P("form.pdf"), P("colori.pdf"), P("protetto-lotto.pdf")]
    s = Session()
    s.open(P("form.pdf"))
    s.save_protected(srcs[2], "x", "", True, False, False)
    for action, opts in (("compress", {}), ("numbers", {}), ("watermark", {"text": "COPIA"}), ("rotate", {"angle": 90}),
                         ("pdfa", {}), ("grayscale", {}), ("flatten", {}), ("protect", {"newPassword": "pw"}), ("repair", {})):
        r = batch.run(srcs, action, opts, out)
        ok(f"lotto {action}", r["ok"] == 2 and not r["results"][2]["ok"], [(x["name"], x.get("error", x.get("note"))) for x in r["results"]])
    r = batch.run(srcs[2:], "unlock", {"password": "x"}, out)
    ok("lotto rimuovi password", r["ok"] == 1 and not fitz.open(r["results"][0]["out"]).needs_pass)
    r = batch.run(srcs[2:], "repair", {"password": "x"}, out)
    ok("lotto ripara con la password", r["ok"] == 1, r["results"])
    from engine import convert as C
    a, b = (C.pdf_to_images(s.doc, [0], out, "foglio", "png", dpi)["files"][0] for dpi in (20, 30))
    ok("esporta immagini: non sopra quelle di prima", a != b and os.path.getsize(a) != os.path.getsize(b), (a, b))


def t_rotated():
    d = fitz.open()
    d.new_page(width=595, height=842).set_rotation(90)
    d.save(P("ruotata.pdf"))
    s = Session()
    s.open(P("ruotata.pdf"))
    r = s.add_field(0, "text", [100, 50, 300, 80], "T")
    ok("campo su pagina ruotata", [round(v) for v in r["fields"][0]["rect"]] == [100, 50, 300, 80], r["fields"][0]["rect"])
    r = s.add_link(0, [100, 100, 300, 130], uri="a.it")
    ok("collegamento su pagina ruotata", [round(v) for v in r["links"][0]["rect"]] == [100, 100, 300, 130], r["links"][0]["rect"])
    c = signing.create_certificate("Rot", "", "", "abcd1")
    s.sign_digital(P("ruotata-firmata.pdf"), c["path"], "abcd1", 0, [400, 300, 600, 380])
    s2 = Session()
    s2.open(P("ruotata-firmata.pdf"))
    sig = [[round(v) for v in f["rect"]] for f in s2.fields() if f["kind"] == "signature"]
    ok("firma su pagina ruotata dove trascinata", sig == [[400, 300, 600, 380]], sig)


def t_audit():
    """Bugs found by the audit of 1.5.1: they must not come back."""
    s = Session()
    s.open(os.path.join(ROOT, "samples", "esempio.pdf"))
    s.add_shape(0, "rect", [40, 160], [430, 260], "#1e40af")
    s.add_shape(0, "arrow", [480, 300], [420, 230])
    ts = s.tables(0)
    ok("un rettangolo sopra la tabella non la rompe", len(ts) == 1 and len(ts[0]["rows"]) == 4 and len(ts[0]["rows"][0]) == 4,
       [(len(t["rows"]), len(t["rows"][0])) for t in ts])
    d = fitz.open()
    p = d.new_page()
    p.insert_text((72, 72), "Titolo", fontsize=20)
    w = fitz.Widget()
    w.field_type, w.rect, w.field_name, w.field_value = fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(100, 200, 300, 220), "a", "ValoreCampo"
    p.add_widget(w)
    d.save(P("campo.pdf"))
    s2 = Session()
    s2.open(P("campo.pdf"))
    ok("il testo di un campo non è un blocco modificabile", [b["text"] for b in s2.blocks(0)["blocks"]] == ["Titolo"])
    ok("il valore di un campo non è un titolo", all(b["title"] != "ValoreCampo" for b in s2.bookmarks_from_headings()))
    # many sensitive data: fast, and the same datum is found once
    d = fitz.open()
    for i in range(60):
        q = d.new_page()
        for k in range(40):
            q.insert_text((40, 60 + k * 18), f"IBAN IT60X0542811101000000123456 tel 3331234567 m{k}@example.com", fontsize=9)
    d.save(P("sensibili.pdf"))
    s3 = Session()
    s3.open(P("sensibili.pdf"))
    import time
    t = time.time()
    hits = s3.find_sensitive(["iban", "email", "phone"])
    dt = time.time() - t
    ok("dati sensibili: 7200 trovati in pochi secondi", len(hits) == 7200 and dt < 10, f"{len(hits)} in {dt:.1f}s")
    # undo of a page keeps the bookmarks; the undo copies stay within their memory
    s3.set_bookmarks([{"level": 1, "title": "Inizio", "page": 0}, {"level": 1, "title": "Pagina 3", "page": 2}])
    s3.add_text(2, 100, 800, "x", {"family": "Arial", "size": 12, "color": "#000000"})
    ok("modifica di una pagina: annulla salva solo la pagina", s3.undo_stack[-1][0] == "page")
    s3.undo()
    ok("annulla di una pagina tiene i segnalibri", [b["title"] for b in s3.bookmarks()] == ["Inizio", "Pagina 3"])
    s3.MAX_UNDO_BYTES = 200 * 1024
    for k in range(6):
        s3.stamp_pages({"footer": f"giro {k}"})
    ok("memoria dell'annulla limitata", sum(Session._snap_size(x) for x in s3.undo_stack) <= 200 * 1024 or len(s3.undo_stack) == 1,
       len(s3.undo_stack))
    sc = fitz.open()
    pg = sc.new_page()
    from PIL import Image as Im
    buf = io.BytesIO()
    Im.new("RGB", (800, 1100), (200, 200, 190)).save(buf, "JPEG")
    pg.insert_image(pg.rect, stream=buf.getvalue())
    sc.save(P("scan1.pdf"))
    s4 = Session()
    s4.open(P("scan1.pdf"))
    ok("formato automatico: scansione in JPEG, testo in PNG", s4.render(0, 1, "auto").startswith("data:image/jpeg")
       and s2.render(0, 1, "auto").startswith("data:image/png"))


def t_conversions():
    """Files of other programs to PDF, and PDF cells to Excel: nothing is lost on the way."""
    import datetime
    from PIL import Image
    from engine import convert as C, export as X
    office = C._office_com, C._libreoffice
    C._office_com = C._libreoffice = lambda *a: False             # the built-in conversion
    T = "Perché città però più"

    def text(name, raw=None):
        if raw is not None:
            with open(P(name), "wb") as f:
                f.write(raw)
        C.to_pdf(P(name), P(name + ".pdf"))
        with fitz.open(P(name + ".pdf")) as d:
            return " ".join(" ".join(p.get_text() for p in d).split())
    try:
        for enc in ("utf-8", "utf-8-sig", "utf-16", "cp1252"):
            for name, raw in (("e.txt", T), ("e.csv", f"Nome;Costo\r\n{T};1,50\r\n"), ("e.html", f"<p>{T}</p>")):
                got = text(name, raw.encode(enc))
                ok(f"accenti da {name} {enc}", T in got, got)
        got = text("largo.csv", "\n".join(";".join(f"Col{r}x{k}" for k in range(25)) for r in range(3)).encode())
        ok("tabella larga tutta nel foglio", "Col0x24" in got.replace(" ", ""), got[:80])
        import docx
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        w = docx.Document()
        p = w.add_paragraph("Vedi ")
        p._p.append(parse_xml(f'<w:hyperlink {nsdecls("w")}><w:r><w:t>il sito</w:t></w:r></w:hyperlink>'))
        b = io.BytesIO()
        Image.new("RGBA", (40, 20), (0, 0, 0, 0)).save(b, "PNG")
        w.add_picture(b)
        t = w.add_table(2, 2)
        t.cell(0, 0).merge(t.cell(0, 1)).text = "Unita"
        w.save(P("w.docx"))
        got = text("w.docx")
        ok("Word: link e celle unite", "Vedi il sito" in got and got.count("Unita") == 1, got)
        with fitz.open(P("w.docx.pdf")) as d:
            ok("Word: immagini", len(d[0].get_images()) == 1)
        import openpyxl
        wb = openpyxl.Workbook()
        wb.active.append([datetime.time(9, 30), datetime.date(2026, 3, 1), True, 0.225, 2026])
        wb.active["D1"].number_format = "0.0%"
        wb.save(P("x.xlsx"))
        got = text("x.xlsx")
        ok("Excel: ore, date, percentuali", all(x in got for x in ("09:30", "01/03/2026", "VERO", "22,5%", "2026")), got)
        Image.new("RGBA", (80, 60), (0, 0, 0, 0)).save(P("t.png"))
        px = C.images_to_pdf([P("t.png")])[0].get_pixmap()
        ok("immagine trasparente su bianco", px.pixel(px.width // 2, px.height // 2) == (255, 255, 255))
        try:
            ok("file rotto", False, text("rotto.docx", b"no"))
        except RuntimeError as e:
            ok("file rotto: messaggio chiaro", "rotto.docx" in str(e), e)
    finally:
        C._office_com, C._libreoffice = office
    ok("indirizzi con accenti", C.ascii_url("https://perché.it/città 1?a=b") == "https://xn--perch-fsa.it/citt%C3%A0%201?a=b")
    for s, v in {"00123": "00123", "333 1234567": "333 1234567", "4111111111111111": "4111111111111111", "=2+2": "=2+2",
                 "1.234,50 €": 1234.5, "22,5 %": .225, "1.234.567": 1234567, "1,234.50": 1234.5, "01.02.2026": "01.02.2026"}.items():
        ok(f"cella Excel “{s}”", X._cell(s)[0] == v, X._cell(s))


def t_exports():
    """A page exported to the web, PowerPoint and Word keeps its place, its fields and its paragraphs."""
    import re
    import docx
    from pptx import Presentation
    from engine import export as X
    d = fitz.open()
    p = d.new_page()
    p.insert_text((250, 300), "Dentro il ritaglio", fontsize=12)
    p.set_cropbox(fitz.Rect(200, 200, 500, 600))
    p = d.new_page(width=842, height=595)
    p.insert_text((60, 300), "Dal basso", fontsize=14, rotate=90)
    w = fitz.Widget()
    w.field_name, w.field_type, w.rect, w.field_value = "n", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(300, 45, 500, 65), "Valore scritto"
    p.add_widget(w)
    p = d.new_page()
    p.insert_htmlbox(fitz.Rect(50, 90, 545, 230), "<p>Un paragrafo abbastanza lungo da andare a capo una volta sola, che deve restare "
                     "un paragrafo solo nel documento di Word.</p><ul><li>Primo punto</li><li>Secondo punto</li></ul>")
    d.save(P("esporta.pdf"))
    s = Session()
    s.open(P("esporta.pdf"))
    s.export_html(P("esporta.html"))
    with open(P("esporta.html"), encoding="utf-8") as f:
        h = f.read()
    ok("web: pagina ritagliata con il suo testo", "Dentro il ritaglio" in h)
    m = re.search(r'<p style="left:([\d.]+)pt;top:([\d.]+)pt[^>]*>(?:<[^>]+>)*Dentro', h)
    ok("web: testo al suo posto", bool(m) and abs(float(m.group(1)) - 50) < 2 and 80 < float(m.group(2)) < 100, m and m.groups())
    ok("web: testo in verticale", "rotate(270deg)" in h)
    s.export_pptx(P("esporta.pptx"))
    texts = [sh.text_frame.text.strip() for sh in Presentation(P("esporta.pptx")).slides[1].shapes if sh.has_text_frame]
    ok("PowerPoint: campo compilato", texts.count("Valore scritto") == 1, texts)
    ok("PowerPoint: testo in verticale", any(sh.rotation == 270 for sh in Presentation(P("esporta.pptx")).slides[1].shapes))
    X.to_docx(s, P("esporta.docx"))
    w = docx.Document(P("esporta.docx"))
    pars = [" ".join(q.text.split()) for q in w.paragraphs if q.text.strip()]
    ok("Word: un paragrafo resta uno, ogni punto dell'elenco il suo",
       any(q.startswith("Un paragrafo") and q.endswith("Word.") for q in pars) and sum("punto" in q for q in pars) == 2, pars)
    ok("Word: ogni pagina con la sua misura", [round(x.page_width.pt) for x in w.sections] == [300, 842, 595], [x.page_width.pt for x in w.sections])


def t_frames():
    """Every operation on pages turned, cut, with their origin elsewhere."""
    import page_frames
    bad = page_frames.run()
    ok(f"{len(page_frames.OPS)} operazioni uguali su pagine ruotate e ritagliate", not bad, bad[:6])


def t_erase():
    """A word taken off a scan leaves nothing behind: no halo, no dashes, no lighter patch."""
    import numpy as np
    from PIL import Image
    from engine import letters
    font = fitz.Font("helv")

    def scan(kind, word):
        d = fitz.open()
        p = d.new_page(width=450, height=130)
        p.draw_rect(p.rect, color=None, fill=(0.96, 0.95, 0.92))
        if kind == "righe":
            for y in range(15, 130, 30):
                p.draw_line((0, y), (450, y), color=(0.47, 0.59, 0.78), width=1)
        if kind == "evidenziatore":
            p.draw_rect((85, 38, 250, 66), color=None, fill=(1, 0.94, 0.24))
        tw = fitz.TextWriter(p.rect)
        tw.append((20, 58), "Prima", font, 22)
        tw.append((350, 58), "Dopo", font, 22)
        if word:
            tw.append((110, 58), "parola gigli", font, 22)
        tw.write_text(p, color=(0.1, 0.1, 0.25))
        px = p.get_pixmap(dpi=144)
        a = np.frombuffer(px.samples, np.uint8).reshape(px.height, px.width, 3)
        if kind == "carta granulosa":
            a = np.clip(a + np.random.default_rng(1).normal(0, 5, a.shape[:2])[:, :, None], 0, 255).astype(np.uint8)
        b = io.BytesIO()
        Image.fromarray(a).save(b, "JPEG", quality=60)
        return np.asarray(Image.open(b).convert("RGB"))

    for kind in ("carta liscia", "righe", "evidenziatore", "carta granulosa"):
        a, want = scan(kind, True), scan(kind, False).astype(int)
        patch, n, (x0, y0, x1, y1) = letters.erase_letters(a, (216, 82, 460, 130), 44)
        got = a.copy()
        got[y0:y1, x0:x1] = patch
        there = np.abs(a - want).max(axis=2) > 60            # where the word was
        diff = np.abs(got - want).max(axis=2)
        shift = abs(float((got - want)[there].mean()))
        ok(f"parola cancellata senza tracce: {kind}", int((diff > 40).sum()) < 25 and shift < 3,
           (int((diff > 40).sum()), round(shift, 1)))


def t_whole():
    """What belongs to the whole document survives when its pages are moved, taken, joined."""
    def book(name):
        d = fitz.open()
        for i in range(4):
            p = d.new_page()
            p.insert_text((50, 60), f"{name} pagina {i + 1}")
            w = fitz.Widget()
            w.field_type, w.field_name, w.rect, w.field_value = fitz.PDF_WIDGET_TYPE_TEXT, f"campo{i}", fitz.Rect(50, 100, 200, 120), name
            p.add_widget(w)
        for i in range(4):
            d[i].insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(50, 200, 150, 220), "page": (i + 1) % 4, "to": fitz.Point(0, 50)})
            d[i].insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(50, 230, 150, 250), "uri": "https://esempio.it"})
        d.set_toc([[1, name + " 1", 1], [2, name + " 1.1", 2], [1, name + " 2", 3], [2, name + " 2.1", 4]])
        d.embfile_add("nota.txt", b"ciao")
        d.xref_set_key(d.pdf_catalog(), "Lang", "(it-IT)")
        d.set_page_labels([{"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1}, {"startpage": 2, "prefix": "A-", "style": "D", "firstpagenum": 5}])
        path = os.path.join(WORK, f"libro{name}.pdf")
        d.save(path)
        return path

    def state(d):
        d = fitz.open(stream=d.tobytes(garbage=3)) if not isinstance(d, str) else fitz.open(d)
        af = d.xref_get_key(d.pdf_catalog(), "AcroForm")[0] != "null"
        return (d.embfile_names(), af, d.xref_get_key(d.pdf_catalog(), "Lang")[1], [p.get_label() for p in d],
                [t for _, t, _ in d.get_toc()], [[l["page"] for l in p.get_links() if l["kind"] == fitz.LINK_GOTO] for p in d],
                [sum(l["kind"] == fitz.LINK_URI for l in p.get_links()) for p in d])

    a, b = book("a"), book("b")
    doc = (["nota.txt"], True, "it-IT")
    s = Session()
    s.open(a)
    s.move_page(0, 2)
    got = state(s.doc)
    ok("pagina spostata: allegati, modulo, lingua, numeri", got[:4] == (*doc, ["ii", "A-5", "i", "A-6"]) and got[5] == [[1], [3], [0], [2]], got)
    s.undo()
    s.delete_page(0)
    got = state(s.doc)
    ok("pagina eliminata: il resto rimane", got[:5] == (*doc, ["ii", "A-5", "A-6"], ["a 1.1", "a 2", "a 2.1"]) and s.doc.is_form_pdf == 3, (got, s.doc.is_form_pdf))
    s.undo()
    s.resize_pages("1-2", "A5")
    got = state(s.doc)
    ok("pagine ridimensionate: collegamenti e allegati", got[0] == ["nota.txt"] and got[2:4] == ("it-IT", ["i", "ii", "A-5", "A-6"])
       and got[5] == [[1], [2], [3], [0]] and got[6] == [1] * 4, got)
    s.undo()
    s.extract_pages("2, 4, 3", os.path.join(WORK, "estratto.pdf"))
    got = state(os.path.join(WORK, "estratto.pdf"))
    ok("estrai: segnalibri e collegamenti", got[4] == ["a 1.1", "a 2", "a 2.1"] and got[5] == [[2], [], [1]] and got[1], got)
    s.merge_pdf(b, 1)
    got = state(s.doc)
    ok("aggiungi PDF: i suoi segnalibri", got[4] == ["a 1", "a 1.1", "b 1", "b 1.1", "b 2", "b 2.1", "a 2", "a 2.1"] and got[0] == ["nota.txt", "nota (2).txt"] and got[5][2:6] == [[3], [4], [5], [2]], got)
    res = files.split(a, "libro", WORK, "bookmarks")
    got = [state(p) for p in res["files"]]
    ok("dividi per capitoli: ogni file con i suoi paragrafi", [g[4] for g in got] == [["a 1", "a 1.1"], ["a 2", "a 2.1"]] and got[0][5] == [[1], []], got)
    files.merge([{"src": a, "name": "a.pdf", "pages": "4, 1"}, {"src": b, "name": "b.pdf"}], os.path.join(WORK, "uniti.pdf"))
    got = state(os.path.join(WORK, "uniti.pdf"))
    ok("unisci: segnalibri e collegamenti", got[4] == ["a", "a 1", "a 2.1", "b", "b 1", "b 1.1", "b 2", "b 2.1"] and got[5][0] == [1], got)
    for x in (a, b):
        with fitz.open(x) as d:
            d.embfile_add("dati.xml", os.path.basename(x).encode())
            d.save(x + ".all.pdf")
    files.merge([{"src": x + ".all.pdf", "name": x} for x in (a, b)], os.path.join(WORK, "uniti2.pdf"))
    d = fitz.open(os.path.join(WORK, "uniti2.pdf"))
    ok("unisci: allegati", {n: d.embfile_get(n) for n in d.embfile_names()} .items() >= {"dati.xml": os.path.basename(a).encode(), "dati (2).xml": os.path.basename(b).encode()}.items(), d.embfile_names())
    files.repair(a, os.path.join(WORK, "riparato.pdf"))
    ok("ripara: niente si perde", state(os.path.join(WORK, "riparato.pdf")) == state(a), state(os.path.join(WORK, "riparato.pdf")))


def t_field_looks():
    """Fields filled in are seen as they are filled, in every reader."""
    d = fitz.open()
    d.new_page()
    s = Session()
    s.open_bytes(d.tobytes(), "campi.pdf")
    kinds = (("text", "Łódź, Iași"), ("text", "perché"), ("combo", "Żuk"), ("list", "due"), ("checkbox", True))
    ids = [s.add_field(0, k, [50, 50 + 60 * i, 200, 90 + 60 * i], name=f"c{i}", options=["uno", "due", "Żuk"])["id"] for i, (k, _) in enumerate(kinds)]
    ok("campo nuovo: si sa qual è (resta scelto)", all(ids) and len(set(ids)) == len(ids), ids)
    s.fill_fields([{"page": 0, "id": x, "value": v} for x, (_, v) in zip(ids, kinds)])
    p = s.doc[0]
    seen = [p.get_text(clip=(50, 50 + 60 * i, 200, 90 + 60 * i)).strip() for i in range(3)]
    ok("campi con lettere polacche e rumene: si vedono", seen == ["Łódź, Iași", "perché", "Żuk"], seen)

    def dark(i):
        px = p.get_pixmap(clip=(52, 52 + 60 * i, 198, 88 + 60 * i), colorspace=fitz.csGRAY)
        ys = [y for y in range(px.height) if min(px.samples[y * px.stride:y * px.stride + px.width]) < 120]
        return ys[0], px.height - ys[-1]
    ok("la scritta sta in mezzo al campo", all(min(dark(i)) >= 1 and abs(dark(i)[0] - dark(i)[1]) < 9 for i in (0, 2)), [dark(i) for i in (0, 2)])
    row = p.get_pixmap(clip=(150, 230, 190, 270))
    ok("elenco: la voce scelta è evidenziata", any(row.pixel(20, y)[2] - row.pixel(20, y)[0] > 60 for y in range(row.height)))
    ok("casella: la spunta è un disegno, non un carattere", "3" not in p.get_text(clip=(50, 290, 200, 330)))
    s.save_pdfa(os.path.join(WORK, "campi-a.pdf"))
    a = fitz.open(os.path.join(WORK, "campi-a.pdf"))
    ok("PDF/A: il testo dei campi non è doppio", a[0].get_text().count("perché") == 1, a[0].get_text())
    ok("PDF/A: anche i caratteri dei campi sono nel file", not s._missing_fonts(a) and s._missing_fonts(s.doc), s._missing_fonts(a))


def t_titles():
    """Bookmarks from the titles: from the top down, without the end of a paragraph in bold."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((50, 300), "Secondo titolo", fontsize=16, fontname="hebo")
    p.insert_text((50, 60), "Primo titolo", fontsize=16, fontname="hebo")
    for k, t in enumerate(("Un paragrafo tutto in grassetto che va avanti per tre righe fino a", "riempire tutta la larghezza della pagina e poi finisce con poche", "parole in fondo.")):
        p.insert_text((50, 100 + 14 * k), t, fontsize=11, fontname="hebo")
    for k in range(8):
        p.insert_text((50, 330 + 14 * k), "Testo normale che riempie la riga con parole qualsiasi.", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "titoli.pdf")
    got = [b["title"] for b in s.bookmarks_from_headings()]
    ok("segnalibri dai titoli: in ordine, solo i titoli", got == ["Primo titolo", "Secondo titolo"], got)


def t_follow():
    """What goes with the words follows them (underlines, links), and so do the font of the
    file, the edges of a justified paragraph and of a column of numbers."""
    for rot in (0, 90, 180, 270):
        d = fitz.open()
        p = d.new_page(width=420, height=400)
        p.insert_text((50, 60), "Per i dettagli vedere il sito della ditta, che si trova in", fontsize=12)
        p.insert_text((50, 76), "fondo alla pagina.", fontsize=12)
        x0 = 50 + fitz.get_text_length("Per i dettagli vedere ", fontsize=12)
        x1 = x0 + fitz.get_text_length("il sito", fontsize=12)
        p.draw_rect((x0, 61.5, x1, 62.2), color=None, fill=(0, 0, 1))
        p.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(x0, 49, x1, 64), "uri": "https://esempio.it/"})
        if rot:                                     # the same page, stored turned
            q = fitz.open()
            size = (420, 400) if rot == 180 else (400, 420)
            t = q.new_page(width=size[0], height=size[1])
            t.show_pdf_page(t.rect, d, 0, rotate=rot)
            t.set_rotation(rot)
            r = fitz.Rect(x0, 49, x1, 64) * t.derotation_matrix
            t.insert_link({"kind": fitz.LINK_URI, "from": r, "uri": "https://esempio.it/"})
            d = q
        s = Session()
        s.open_bytes(d.tobytes(), "segue.pdf")

        def where(word):
            pg = s.doc[0]
            w = [fitz.Rect(r) * pg.rotation_matrix for r in pg.search_for(word)]
            rules = [fitz.Rect(g["rect"]) * pg.rotation_matrix for g in pg.get_drawings()]
            links = [fitz.Rect(k["rect"]) for k in s.links(0)]
            on = lambda a, b: abs(a.x0 - b.x0) < 2 and abs(a.x1 - b.x1) < 2 and b.y0 - 2 < (a.y0 + a.y1) / 2 < b.y1 + 2
            return len(w) == len(rules) == len(links) and all(any(on(r, x) for x in w) for r in rules + links), (w, rules, links)
        b = s.blocks(0)["blocks"][0]
        s.edit_block(0, b["bbox"], b["text"].replace("i dettagli", "tutti gli altri"))
        good, info = where("il sito")
        ok(f"sottolineatura e link seguono le parole, pagina a {rot}", good, info)
        b = s.blocks(0)["blocks"][0]
        s.move_block(0, b["bbox"], 10, 90)
        good, info = where("il sito")
        ok(f"e quando il testo si sposta, pagina a {rot}", good, info)
        s.delete_block(0, s.blocks(0)["blocks"][0]["bbox"])
        ok(f"e spariscono con lui, pagina a {rot}", not s.links(0) and not s.doc[0].get_drawings(), (s.links(0), s.doc[0].get_drawings()))
    # a link pushed on two lines is two links
    d = fitz.open()
    p = d.new_page(width=420, height=400)
    p.insert_text((50, 60), "Per i dettagli vedere il sito della ditta, che si trova in", fontsize=12)
    p.insert_text((50, 76), "fondo alla pagina.", fontsize=12)
    x0 = 50 + fitz.get_text_length("Per i dettagli vedere ", fontsize=12)
    p.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(x0, 49, x0 + fitz.get_text_length("il sito della ditta", fontsize=12), 64), "uri": "https://esempio.it/"})
    s = Session()
    s.open_bytes(d.tobytes(), "due.pdf")
    b = s.blocks(0)["blocks"][0]
    s.edit_block(0, b["bbox"], b["text"].replace("i dettagli", "avere tutti i dettagli che servono"))
    ls = s.links(0)
    ok("un link spezzato su due righe resta su tutte e due", len(ls) == 2 and len({round(k["rect"][1]) for k in ls}) == 2, ls)
    # a table: the price stays on the right, a row is added under a heading of merged cells
    d = fitz.open()
    p = d.new_page()
    for y in (100, 124, 148, 172):
        p.draw_line((60, y), (420, y))
    for x in (60, 240, 420):
        p.draw_line((x, 100 if x != 240 else 124), (x, 172))
    p.insert_text((200, 116), "Preventivo", fontsize=11)
    for k, (a, b) in enumerate((("Sedia", "1.250,00"), ("Tavolo", "99,90"))):
        p.insert_text((66, 140 + 24 * k), a, fontsize=11)
        p.insert_text((413 - fitz.get_text_length(b, fontsize=11), 140 + 24 * k), b, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "tabella.pdf")
    s.edit_table(0, 0, [{"r": 1, "c": 1, "text": "7,50"}])
    r = s.doc[0].search_for("7,50")[0]
    ok("una cella allineata a destra resta a destra", abs(r.x1 - 413) < 1, r)
    t = s.table_row(0, 0, 1, "add")
    ok("riga in più sotto un'intestazione unita", len(t["cells"]) == 4 and t["cells"][3][0] == "Tavolo", t["cells"])
    r = s.doc[0].search_for("99,90")[0]
    ok("e i numeri scesi restano a destra", abs(r.x1 - 413) < 1, r)
    # a font of the file without its table of the characters
    from engine import fonts as F
    path = next((f for f in (os.path.join(F.WIN_FONTS, "georgia.ttf"), "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf") if os.path.exists(f)), None)
    if path:
        d = fitz.open()
        p = d.new_page()
        p.insert_font(fontname="F9", fontfile=path)
        p.insert_text((50, 60), "Una riga scritta con il carattere del documento", fontsize=12, fontname="F9")
        x = p.get_fonts(full=True)[0][0]
        down = int(re.search(r"(\d+) 0 R", d.xref_get_key(x, "DescendantFonts")[1]).group(1))
        desc = int(d.xref_get_key(down, "FontDescriptor")[1].split()[0])
        ff = int(d.xref_get_key(desc, "FontFile2")[1].split()[0])
        d.update_stream(ff, d.xref_stream(ff).replace(b"cmap", b"cmaq", 1))
        s = Session()
        s.open_bytes(d.tobytes(), "carattere.pdf")
        b = s.blocks(0)["blocks"][0]
        s.edit_block(0, b["bbox"], b["text"].replace("scritta", "strana"))
        names = {F.family_key(sp["font"]) + sp["font"] for bl in s.doc[0].get_text("dict")["blocks"] for l in bl["lines"] for sp in l["spans"]}
        got = s.doc[0].get_text().strip()
        ok("il carattere del documento resta suo", len(names) == 1 and F.clean_name(b["font"]).lower()[:6] in list(names)[0].lower()
           and got == "Una riga strana con il carattere del documento", (b["font"], names, got))


def t_paragraphs():
    """A paragraph is one paragraph, before and after it is changed: justified, centred, lists."""
    text = ("Il fornitore si impegna a consegnare i prodotti entro i termini stabiliti dal contratto, salvo cause di forza "
            "maggiore comunicate per iscritto con almeno dieci giorni di anticipo rispetto alla data prevista.")
    for name, align in (("a sinistra", 0), ("centrato", 1), ("a destra", 2), ("giustificato", 3)):
        d = fitz.open()
        p = d.new_page()
        p.insert_textbox((60, 60, 330, 300), text, fontsize=11, align=align)
        s = Session()
        s.open_bytes(d.tobytes(), "par.pdf")
        flat = lambda b: " ".join(b["text"].split())
        bs = s.blocks(0)["blocks"]
        ok(f"paragrafo {name}: uno solo", len(bs) == 1 and flat(bs[0]) == text, [b["text"] for b in bs])
        if len(bs) != 1:
            continue
        box = bs[0]["bbox"]
        s.edit_block(0, box, bs[0]["text"].replace("almeno", "un preavviso minimo di almeno"))
        bs = s.blocks(0)["blocks"]
        ok(f"paragrafo {name}: ancora uno dopo una modifica", len(bs) == 1 and flat(bs[0]) == text.replace("almeno", "un preavviso minimo di almeno"),
           [b["text"] for b in bs])
        lines = {}
        for w in s.doc[0].get_text("words"):
            r = lines.setdefault(round(w[3]), [w[0], w[2]])
            r[0], r[1] = min(r[0], w[0]), max(r[1], w[2])
        rows = [lines[k] for k in sorted(lines)]
        good = {0: all(abs(a - rows[0][0]) < 1 for a, _ in rows), 1: all(abs(a + b - rows[0][0] - rows[0][1]) < 3 for a, b in rows),
                2: all(abs(b - rows[0][1]) < 1.5 for _, b in rows),
                3: all(abs(a - rows[0][0]) < 1 for a, _ in rows) and all(abs(b - rows[0][1]) < 1.5 for _, b in rows[:-1])}[align]
        ok(f"paragrafo {name}: resta {name}", good, rows)
        s.move_block(0, bs[0]["bbox"], 0, 200)
        after = {}
        for w in s.doc[0].get_text("words"):
            after.setdefault(round(w[3]), []).append(w)
        moved = [(min(w[0] for w in v), max(w[2] for w in v)) for _, v in sorted(after.items())]
        ok(f"paragrafo {name}: spostato com'era", len(moved) == len(rows) and all(abs(a - c) < 0.5 and abs(b - e) < 0.5 for (a, b), (c, e) in zip(moved, rows)),
           (rows, moved))
    d = fitz.open()
    p = d.new_page()
    for k, t in enumerate(("Una riga con gli spazi unificatori, come escono dai", "caratteri di Windows, va a capo come le altre.")):
        p.insert_text((60, 80 + 14 * k), t.replace(" ", "\xa0"), fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "spazi.pdf")
    b = s.blocks(0)["blocks"][0]
    s.edit_block(0, b["bbox"], b["text"].replace("Una riga", "Una riga abbastanza lunga"))
    words = s.doc[0].get_text("words")
    ok("spazi unificatori: la riga va a capo", "\xa0" not in b["text"] and max(w[2] for w in words) < 330 and len({round(w[3]) for w in words}) >= 2, (b["text"], words))
    d = fitz.open()
    p = d.new_page()
    items = ["1. Consegna entro 30 giorni dalla firma.", "2. Pagamento a 60 giorni fine mese.", "3. Garanzia di due anni su tutti i componenti."]
    for k, t in enumerate(items):
        p.insert_text((60, 80 + 15 * k), t, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "elenco.pdf")
    b = s.blocks(0)["blocks"][0]
    ok("elenco: una voce per riga", b["text"] == "\n".join(items), b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("componenti.", "componenti elettrici e meccanici."))
    ok("elenco: la voce più lunga resta su una riga", "3. Garanzia di due anni su tutti i componenti elettrici e meccanici." in s.doc[0].get_text(), s.doc[0].get_text())


def t_looks():
    """The exports look like the page: order, alignment, lists, colours, tables, lines."""
    from docx import Document
    from engine import export
    from pptx import Presentation
    d = fitz.open()
    p = d.new_page()
    sans, bold = dict(fontsize=11), dict(fontsize=11, fontname="hebo")
    p.insert_text((60, 60), "Titolo", fontsize=20)
    p.draw_line((60, 70), (535, 70), color=(0, 0, 1), width=1.5)
    x = 60
    words = (("Una ", sans, ""), ("sottolineata", bold, "u"), (", una ", sans, ""), ("barrata", sans, "s"), (" e una ", sans, ""),
             ("evidenziata", sans, "h"), (" di fila.", sans, ""))
    for t, how, mark in words:
        w = fitz.get_text_length(t, how.get("fontname", "helv"), 11)
        if mark == "h":
            p.draw_rect((x, 90, x + w, 104), color=None, fill=(1, 1, 0))
        p.insert_text((x, 100), t, **how)
        if mark in ("u", "s"):
            y = 101.5 if mark == "u" else 96.5
            p.draw_rect((x, y, x + w, y + 0.6), color=None, fill=(0, 0, 0))
        x += w
    p.insert_text((60, 120), "10", **sans)
    p.insert_text((72.3, 116), "3", fontsize=7)
    p.insert_textbox((60, 130, 535, 160), "Riga al centro", fontsize=11, align=1)
    for k, t in enumerate(("primo punto", "secondo punto")):
        p.insert_text((60, 180 + 14 * k), "•", **sans)
        p.insert_text((78, 180 + 14 * k), t, **sans)
    for x0, letter in ((60, "s"), (315, "d")):
        p.insert_textbox((x0, 220, x0 + 220, 330), " ".join(f"{letter}{k}" for k in range(60)), fontsize=11)
    for top, name in ((350, "A"), (450, "B")):
        for y in range(4):
            p.draw_line((60, top + 20 * y), (360, top + 20 * y))
        for k, x in enumerate((60, 160, 260, 360)):
            p.draw_line((x, top), (x, top + (60 if k in (0, 2, 3) else 40)))
        for r in range(3):
            p.insert_text((64, top + 14 + 20 * r), f"{name}{r}", **sans)
            t = f"{r}.250,00"
            p.insert_text((356 - fitz.get_text_length(t, "helv", 11), top + 14 + 20 * r), t, **sans)
    d.save(P("aspetto.pdf"))
    s = Session()
    s.open(P("aspetto.pdf"))
    g = next(g for g in s.graphics(0) if g["bbox"][3] - g["bbox"][1] < 2 and g["bbox"][2] - g["bbox"][0] > 400)
    s.move_graphic(0, g, 0, 5)
    ok("una linea si sposta", any(abs(q["bbox"][1] - g["bbox"][1] - 5) < 0.2 and q["bbox"][2] - q["bbox"][0] > 400 for q in s.graphics(0)))
    s.undo()
    export.to_docx(s, P("aspetto.docx"))
    w = Document(P("aspetto.docx"))
    paras = [q for q in w.paragraphs if q.text.strip()]
    find = lambda t: next((q for q in paras if t in q.text), None)
    run = lambda t: next((r for q in paras for r in q.runs if r.text.strip() == t), None)
    ok("Word: riga sotto il titolo", find("Titolo") is not None and "w:pBdr" in find("Titolo")._p.xml, None)
    r = run("sottolineata")
    ok("Word: sottolineato e grassetto", r is not None and r.underline and r.bold, [q.text for q in paras])
    r = run("barrata")
    ok("Word: barrato", r is not None and r.font.strike and not r.underline)
    r = run("evidenziata")
    ok("Word: evidenziato", r is not None and 'w:fill="FFFF00"' in r._r.xml)
    r = run("3")
    ok("Word: apice", r is not None and r.font.superscript and r.font.size.pt == 11)
    ok("Word: al centro", find("Riga al centro").alignment == 1, find("Riga al centro").alignment)
    ok("Word: elenco", [q.text for q in paras if "punto" in q.text] == ["·\tprimo punto", "·\tsecondo punto"], [q.text for q in paras])
    a, b = find("s0 s1"), find("d0 d1")
    ok("Word: una colonna dopo l'altra", a is not None and b is not None and "s59" in a.text and "d59" in b.text and "d" not in a.text, [q.text for q in paras])
    ok("Word: due tabelle restano due", len(w.tables) == 2, len(w.tables))
    if len(w.tables) == 2:
        t = w.tables[0]
        ok("Word: numeri a destra", t.cell(1, 2).paragraphs[0].alignment == 2)
        ok("Word: celle unite", t.cell(2, 0)._tc is t.cell(2, 1)._tc and t.cell(1, 0)._tc is not t.cell(1, 1)._tc)
    s.export_text(P("aspetto.txt"))
    with open(P("aspetto.txt"), encoding="utf-8") as f:
        text = f.read()
    ok("testo: una colonna dopo l'altra", 0 < text.find("s59") < text.find("d0 "), text[:400])
    ok("testo: una riga della pagina su una riga", "·\tprimo punto\n" in text and "\nA1\t1.250,00\n" in text, text)
    s.export_html(P("aspetto.html"))
    with open(P("aspetto.html"), encoding="utf-8") as f:
        html = f.read()
    ok("web: sottolineato, barrato, evidenziato", "text-decoration:underline" in html and "text-decoration:line-through" in html and "background:#ffff00" in html)
    s.export_pptx(P("aspetto.pptx"))
    xml = "".join(sh._element.xml for sh in Presentation(P("aspetto.pptx")).slides[0].shapes)
    ok("PowerPoint: sottolineato, barrato, evidenziato, apice", 'u="sng"' in xml and 'strike="sngStrike"' in xml and "a:highlight" in xml and 'baseline="30000"' in xml)


def t_forms_stay():
    """Copying a page does not touch the document it comes from: PyMuPDF empties the list of its fields."""
    from engine import export, pages as PG
    d = fitz.open()
    for k in range(2):
        d.new_page().insert_text((60, 60), f"Pagina {k + 1}")
        w = fitz.Widget()
        w.field_name, w.field_type, w.rect, w.field_value = f"campo{k}", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(60, 80, 200, 100), f"valore {k}"
        d[k].add_widget(w)
    cat = d.pdf_catalog()                           # its own object, as nearly every program writes it
    x = d.get_new_xref()
    d.update_object(x, d.xref_get_key(cat, "AcroForm")[1])
    d.xref_set_key(cat, "AcroForm", f"{x} 0 R")
    for k in range(2):
        d.xref_set_key(next(d[k].widgets()).xref, "P", f"{d[k].xref} 0 R")
    d.save(P("campi.pdf"))
    s = Session()
    s.open(P("campi.pdf"))
    state = lambda: (s.doc.is_form_pdf, s.doc.xref_get_key(x, "Fields")[1].count("R"), [s.doc.xref_get_key(w.xref, "P") for q in s.doc for w in q.widgets()])
    x = int(s.doc.xref_get_key(s.doc.pdf_catalog(), "AcroForm")[1].split()[0])
    before = state()
    ok("copia di pagine: modulo di partenza", before[:2] == (2, 2), before)
    got = [len(list(PG.take(s.doc, [0, 1])[1].widgets())) for _ in range(3)]
    ok("copia di pagine: i campi ci sono ogni volta", got == [1, 1, 1], got)
    s.export_html(P("campi.html"))
    s.export_pptx(P("campi.pptx"))
    export.to_docx(s, P("campi.docx"))
    ok("copia di pagine: il modulo del documento resta", state() == before, (before, state()))
    s.add_shape(0, "rect", [300, 100], [360, 140], "#ff0000")
    s.resize_pages("1", "A3")
    w = next(s.doc[0].widgets(), None)
    k = 841.89 / 595
    ok("ridimensiona: il campo resta un campo", w is not None and w.field_value == "valore 0" and abs(w.rect.width - 140 * k) < 1
       and abs(w.rect.y0 - 80 * k) < 2, w and (w.rect, w.field_value))
    ok("ridimensiona: il commento resta un commento", [a.type[1] for a in s.doc[0].annots()] == ["Square"], None)
    s.fill_fields([{"page": 0, "id": w.xref, "value": "nuovo"}]) if w else None
    ok("ridimensiona: il campo si compila", "nuovo" in s.doc[0].get_text() or any(w.field_value == "nuovo" for w in s.doc[0].widgets()))


def t_loose():
    """A page that takes its fonts from the page tree, with a comment and a link written inside it."""
    text = b"BT /F1 14 Tf 72 700 Td (Testo della pagina) Tj ET"
    objs = [b"<</Type/Catalog/Pages 2 0 R>>",
            b"<</Type/Pages/Kids[3 0 R 4 0 R]/Count 2/MediaBox[0 0 612 792]/Resources<</Font<</F1 6 0 R>>>>>>",
            b"<</Type/Page/Parent 2 0 R/Contents 5 0 R/Annots[<</Type/Annot/Subtype/Link/Rect[72 690 200 715]/Border[0 0 0]/A<</S/URI/URI(https://a.it)>>>>"
            b"<</Type/Annot/Subtype/Square/Rect[300 600 400 650]/C[1 0 0]/F 4>>]>>",
            b"<</Type/Page/Parent 2 0 R/Contents 5 0 R>>", b"<</Length %d>>stream\n%s\nendstream" % (len(text), text),
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    data, at = b"%PDF-1.7\n", []
    for k, o in enumerate(objs, 1):
        at.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (k, o)
    data += b"xref\n0 7\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % x for x in at) + \
        b"trailer<</Size 7/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % len(data)
    with open(P("albero.pdf"), "wb") as f:
        f.write(data)
    there = lambda d: ("Testo della pagina" in d[0].get_text(), len(d[0].get_links()), [a.type[1] for a in d[0].annots()])
    s = Session()
    s.open(P("albero.pdf"))
    s.doc[0].get_pixmap(dpi=20)
    s.stamp_pages({"header": "INTESTAZIONE"})
    s.insert_picture(0, s.doc[1].get_pixmap(dpi=20).tobytes("png"), 100, 300, 80)
    fitz.TOOLS.mupdf_warnings()
    s.doc[0].get_pixmap(dpi=20)
    ok("caratteri nell'albero delle pagine: timbro", there(s.doc) == (True, 1, ["Square", "Stamp"]) and "Testo della pagina" in s.doc[1].get_text()
       and "syntax" not in fitz.TOOLS.mupdf_warnings(), there(s.doc))
    d = fitz.open(P("albero.pdf"))
    d.xref_set_key(d[0].xref, "UserUnit", "2")
    d.save(P("unita.pdf"))
    s.open(P("unita.pdf"))
    was = s.doc[0].rect
    s.save_pdfa(P("unita-a.pdf"))
    d = fitz.open(P("unita-a.pdf"))
    r = d[0].search_for("Testo della pagina")
    ok("pagina con le sue unità di misura", was == fitz.Rect(0, 0, 1224, 1584) == d[0].rect and r and abs(r[0].x0 - 144) < 3 and there(s.doc) == (True, 1, ["Square"]),
       (was, r))
    files.merge([{"src": P("albero.pdf"), "name": "a"}], P("albero2.pdf"))
    ok("commento scritto nella pagina: unisci", there(fitz.open(P("albero2.pdf"))) == (True, 1, ["Square"]), there(fitz.open(P("albero2.pdf"))))


def t_compare():
    """Two versions: a page added does not make the others different, a picture changed is a change."""
    def make(pages, extra=()):
        d = fitz.open()
        for k in pages:
            p = d.new_page()
            for r in range(6):
                p.insert_text((60, 80 + 20 * r), f"Capitolo {k}, riga {r}: testo del documento numero {k * 7 + r}", fontsize=11)
            if k in extra:
                p.draw_rect((300, 400, 380, 460), fill=(1, 0, 0))
        d.save(P("versione.pdf" if extra or pages != [1, 2, 3, 4] else "base.pdf"))
    make([1, 2, 3, 4])
    s = Session()
    s.open(P("base.pdf"))
    status = lambda: [(p["page"], p["status"], p.get("otherPage")) for p in s.compare_with(P("versione.pdf"))["pages"] if p["status"] != "same"]
    make([1, 9, 2, 3, 4])
    ok("confronto: una pagina aggiunta", status() == [(0, "added", 1)], status())
    make([1, 2, 4])
    ok("confronto: una pagina tolta", status() == [(2, "removed", None)], status())
    make([1, 2, 3, 4], extra=(3,))
    r = s.compare_with(P("versione.pdf"))["pages"][2]
    ok("confronto: un disegno in più", status() == [(2, "changed", None)] and r["look"] and fitz.Rect(r["boxes"][0]).intersects(fitz.Rect(300, 400, 380, 460)), r)
    d = fitz.open(P("base.pdf"))
    d[1].insert_text((60, 300), "Parole nuove", fontsize=11)
    d.delete_page(0)
    d.save(P("versione.pdf"))
    ok("confronto: una tolta e una cambiata", status() == [(0, "removed", None), (1, "changed", None)], status())


def t_crossed():
    """A sentence put down over other text and dragged away leaves that text as it was."""
    from collections import Counter
    letters = lambda s: Counter("".join(s.doc[0].get_text().split()))
    for rot in (0, 270):
        for font in ("helv", "embedded"):
            d = fitz.open()
            p = d.new_page()
            if font == "embedded":
                p.insert_htmlbox((60, 60, 400, 200), "<p>Un paragrafo (con parentesi) che resta com'era, su più righe, sotto un'altra scritta messa per sbaglio.</p>")
            else:
                for k in range(3):
                    p.insert_text((60, 80 + 14 * k), "Un paragrafo (con parentesi) che resta com'era", fontsize=11)
            p.set_rotation(rot)
            d.save(P("sotto.pdf"))
            for how in ("sposta", "ridimensiona", "elimina"):
                s = Session()
                s.open(P("sotto.pdf"))
                under = letters(s)
                r = fitz.Rect(s.blocks(0)["blocks"][0]["bbox"]) if not rot else fitz.Rect(70, s.doc[0].rect.height - 120, 0, 0)
                s.add_text(0, r.x0 + 15, r.y0 + 20, "Sopra", {"size": 13})
                b = [x["bbox"] for x in s.blocks(0)["blocks"] if x["text"].strip() == "Sopra"]
                if not ok(f"scritta sopra un'altra ({font}, {rot})", len(b) == 1, [x["text"] for x in s.blocks(0)["blocks"]]):
                    continue
                if how == "sposta":
                    s.move_block(0, b[0], 60, 180)
                elif how == "ridimensiona":
                    s.resize_block(0, b[0], [b[0][0], b[0][1], b[0][2] + 20, b[0][3] + 8])
                else:
                    s.delete_block(0, b[0])
                want = under if how == "elimina" else under + Counter("Sopra")
                ok(f"{how}: il testo sotto resta ({font}, {rot})", letters(s) == want, (dict(want - letters(s)), dict(letters(s) - want)))


def t_damaged_layers():
    """A file cut short can be changed and saved; hidden layers stay hidden in the copies."""
    from engine import pages as PG
    d = fitz.open()
    for k in range(6):
        p = d.new_page()
        for r in range(30):
            p.insert_text((60, 80 + 14 * r), f"Capitolo {k + 1} riga {r}", fontsize=11)
    data = d.tobytes()
    open(P("tronco.pdf"), "wb").write(data[:int(len(data) * 0.7)])
    s = Session()
    info = s.open(P("tronco.pdf"))
    n = len(info["pages"])
    ok("file tronco: pagine lette e perse", info["repaired"] and 0 < n < 6 and n + len(info["lost"]) >= n, (n, info["lost"]))
    s.rotate_page(0)
    s.flatten(True, True)
    s.save(P("tronco2.pdf"))
    ok("file tronco: modificato e salvato", len(fitz.open(P("tronco2.pdf"))) == n and "Capitolo 1" in fitz.open(P("tronco2.pdf"))[0].get_text())
    files.merge([{"src": P("tronco.pdf")}, {"src": P("tronco2.pdf")}], P("tronco3.pdf"))
    ok("file tronco: unito", len(fitz.open(P("tronco3.pdf"))) == 2 * n)
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 80), "Sempre visibile")
    p.insert_text((60, 120), "Segreto spento", oc=d.add_ocg("Spento", on=False))
    p.insert_text((60, 160), "Livello acceso", oc=d.add_ocg("Acceso", on=True))
    d.save(P("livelli.pdf"))
    files.repair(P("livelli.pdf"), P("liv1.pdf"))
    files.merge([{"src": P("tronco2.pdf")}, {"src": P("livelli.pdf")}, {"src": P("livelli.pdf")}], P("liv2.pdf"))
    PG.take(fitz.open(P("livelli.pdf")), [0]).save(P("liv3.pdf"))
    for f, what in (("liv1.pdf", "ripara"), ("liv2.pdf", "unisci"), ("liv3.pdf", "estrai")):
        t = fitz.open(P(f))[-1].get_text()
        ok(f"livello spento resta spento: {what}", "Segreto" not in t and "acceso" in t, t)


def t_drawings_move():
    """A drawing dragged goes where it is dragged, whole, and takes nothing else with it."""
    def pic(p):
        x = p.get_pixmap(dpi=100, alpha=False)
        return np.frombuffer(x.samples, np.uint8).reshape(x.height, x.width, 3).astype(int)

    def page(draw):
        d = fitz.open()
        draw(d.new_page(width=600, height=800))
        return d
    red = lambda p: p.draw_rect((262, 140, 272, 150), fill=(1, 0, 0))
    cases = {
        "linea obliqua": lambda p: p.draw_line((100, 100), (240, 200), width=2),
        "triangolo": lambda p: p.draw_polyline([(100, 200), (170, 100), (240, 200)], width=6, closePath=True),
        "disegno vicino a uno piccolo": lambda p: (p.draw_line((100, 100), (240, 200), width=6), red(p)),
        "evidenziazione sotto il testo": lambda p: (p.draw_rect((100, 100, 240, 116), fill=(1, 1, 0), color=None), p.insert_text((60, 112), "Una riga lunga che passa sull'evidenziazione e va oltre")),
    }
    for name, draw in cases.items():
        d = page(draw)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        a, n = pic(s.doc[0]), len(s.graphics(0))
        g = max(s.graphics(0), key=lambda g: g["bbox"][2] - g["bbox"][0])
        s.move_graphic(0, g, 60, 300)
        m = [x["bbox"] for x in s.graphics(0)]
        there = [b for b in m if abs(b[0] - g["bbox"][0] - 60) < 1 and abs(b[1] - g["bbox"][1] - 300) < 1]
        ok(f"{name}: spostato, non copiato", len(m) == n and len(there) == 1, m)
        s.move_graphic(0, next(x for x in s.graphics(0) if x["bbox"] == there[0]), -60, -300)
        ok(f"{name}: riportato è come prima", (np.abs(pic(s.doc[0]) - a).max(2) > 90).sum() < 12)
    d = page(lambda p: p.insert_text((60, 60), "Con un commento"))
    d[0].add_rect_annot((100, 200, 200, 260))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    ok("un commento non è un disegno della pagina", s.graphics(0) == [], s.graphics(0))
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    p.insert_htmlbox((60, 200, 400, 300), "Riga del titolo fuori dalla tabella")
    for k in range(4):
        p.draw_line((60, 300 + 20 * k), (400, 300 + 20 * k))
        p.draw_line((60 + 340 * k / 3, 300), (60 + 340 * k / 3, 360))
    for k in range(9):
        p.insert_text((66 + 340 * (k % 3) / 3, 314 + 20 * (k // 3)), f"Cella {k} ufficio", fontsize=9)
    p.set_rotation(90)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    text = sorted(s.doc[0].get_text().split())
    before = [w for w in s.doc[0].get_text("words") if w[4] == "Cella"]
    g = s.graphics(0)[0]
    s.move_graphic(0, g, -50, 30)
    after = [w for w in s.doc[0].get_text("words") if w[4] == "Cella"]
    turn = s.doc[0].rotation_matrix
    gaps = [fitz.Rect(b[:4]) * turn - fitz.Rect(a[:4]) * turn for a, b in zip(sorted(before, key=lambda w: (round(w[1]), w[0])), sorted(after, key=lambda w: (round(w[1]), w[0])))]
    ok("tabella su una pagina ruotata: il testo la segue", len(gaps) == 9 and all(abs(r.x0 + 50) < 1 and abs(r.y0 - 30) < 1 for r in gaps), gaps[:3])
    ok("tabella su una pagina ruotata: nessuna lettera persa", sorted(s.doc[0].get_text().split()) == text)


def t_pictures_move():
    """A picture that is on every page (a logo) is moved and deleted on one page only; one that is
    under the text stays under it; one cut out by a shape stays cut out."""
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (80, 60), (200, 30, 30)).save(buf, "PNG")

    def make(shape=""):
        d = fitz.open()
        for _ in range(2):
            d.new_page(width=600, height=800)
        x = d[0].insert_image((100, 100, 260, 220), stream=buf.getvalue())
        d[1].insert_image((100, 100, 260, 220), xref=x)
        if shape:
            c = d[0].get_contents()[-1]
            d.update_stream(c, b"q " + shape.encode() + d[0].read_contents() + b" Q")
        d[0].insert_text((145, 260), "Sopra", fontsize=14)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        return s

    def red(p, r):
        x = p.get_pixmap(clip=r, alpha=False)
        a = np.frombuffer(x.samples, np.uint8).reshape(x.height, x.width, 3).astype(int)
        return (a[:, :, 0] > 180) & (a[:, :, 1] < 80), a.sum(2) < 120
    for via in ("Modifica", "Oggetti"):
        s = make()
        if via == "Modifica":
            s.move_graphic(0, next(g for g in s.graphics(0) if g["kind"] == "image"), 0, 100)
        else:
            o = s.objects(0)[0]
            r = s.move_object(0, "image", o["id"], [100, 200, 260, 320])
            ok("immagine spostata: resta scelta", r["id"] in [o["id"] for o in r["objects"]], r)
        ok(f"logo di tutte le pagine spostato solo qui ({via})", red(s.doc[0], (100, 200, 260, 320))[0].mean() > 0.8 and not red(s.doc[0], (100, 100, 260, 199))[0].any()
           and red(s.doc[1], (100, 100, 260, 220))[0].mean() > 0.95)
        ok(f"immagine spostata sotto il testo ({via})", red(s.doc[0], (140, 245, 190, 262))[1].any())
        s.delete_object(0, "image", s.objects(0)[0]["id"])
        ok(f"logo eliminato solo qui ({via})", not s.objects(0) and len(s.objects(1)) == 1, (s.objects(0), s.objects(1)))
    s = make("180 700 m 260 640 l 180 580 l 100 640 l h W n ")
    was = red(s.doc[0], (100, 100, 260, 220))[0]
    s.move_graphic(0, next(g for g in s.graphics(0) if g["kind"] == "image"), 200, 300)
    ok("immagine ritagliata a rombo: resta a rombo", (red(s.doc[0], (300, 400, 460, 520))[0] ^ was).sum() < 200 and 0.3 < was.mean() < 0.7, was.mean())
    s = make()
    s.crop_picture(0, s.objects(0)[0]["id"], (0.25, 0, 0, 0))
    ok("immagine della pagina ritagliata", [round(v) for v in s.objects(0)[0]["rect"]] == [140, 100, 260, 220] and len(s.objects(1)) == 1, s.objects(0))


def t_black_comments():
    """Blacking out takes what fields, stamps and notes say too, and is searched in the notes;
    the redaction marks of another program are not carried out by a change to the text."""
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    p.insert_text((100, 100), "Codice riservato pagina")
    p.insert_text((410, 450), "Da tenere")
    p.add_freetext_annot((100, 120, 300, 150), "Codice riservato casella")
    p.add_text_annot((110, 160), "Codice riservato nota")
    a = p.add_highlight_annot((100, 88, 220, 104))
    a.set_info(content="Codice riservato evidenziato")
    a.update()
    w = fitz.Widget()
    w.field_name, w.field_type, w.rect, w.field_value = "codice", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(100, 190, 300, 210), "Codice riservato campo"
    p.add_widget(w)
    p.add_redact_annot((400, 430, 500, 460))
    for rot in (0, 90):
        d[0].set_rotation(rot)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        hits = s.find_sensitive((), "riservato")
        ok(f"dati riservati trovati anche in campi e note ({rot})", len(hits) == 5, [h["bbox"] for h in hits])
        s.redact(hits)
        s.save(P("oscurato.pdf"))
        with open(P("oscurato.pdf"), "rb") as f:            # (left open, Windows would not let it be written again)
            o = fitz.open(stream=f.read(), filetype="pdf")
        raw = b"".join((o.xref_stream(x) or b"") + o.xref_object(x).encode() for x in range(1, o.xref_length()))
        ok(f"oscurato: non resta niente nel file ({rot})", b"riservato" not in raw and "riservato" not in o[0].get_text() and not s.find_sensitive((), "riservato"))
        ok(f"oscurato: il resto resta ({rot})", o[0].get_text().count("Codice") == 2 and "Da tenere" in o[0].get_text(), o[0].get_text())


def t_replace_everywhere():
    """Replace all: in the page, in the filled fields and in the text boxes, each in its own place."""
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    p.insert_text((100, 60), "Un gatto sulla pagina")
    p.add_freetext_annot((100, 120, 300, 150), "Il gatto della casella")
    p.add_text_annot((400, 60), "Nota sul gatto")
    w = fitz.Widget()
    w.field_name, w.field_type, w.rect, w.field_value = "animale", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(100, 190, 300, 210), "gatto"
    p.add_widget(w)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    r = s.replace_all("gatto", "cane")
    p = s.doc[0]
    ok("sostituisci tutto: pagina, casella, nota e campo", r["count"] == 4 and "gatto" not in p.get_text() and p.get_text().count("cane") == 3
       and [w.field_value for w in p.widgets()] == ["cane"] and sorted(a.info["content"] for a in p.annots()) == ["Il cane della casella", "Nota sul cane"], (r["count"], p.get_text()))
    s.undo()
    ok("sostituisci tutto: si annulla", s.doc[0].get_text().count("gatto") == 3 and [w.field_value for w in s.doc[0].widgets()] == ["gatto"])


def t_rows_with_things():
    """A table's rows go up and down with their fields, pictures, comments and bold words."""
    for rot in (0, 90, 270):
        d = fitz.open()
        p = d.new_page(width=600, height=800)
        for r in range(4):
            p.draw_line((60, 100 + 30 * r), (460, 100 + 30 * r))
        for c in range(3):
            p.draw_line((60 + 200 * c, 100), (60 + 200 * c, 190))
        for r in range(3):
            p.insert_htmlbox((72, 104 + 30 * r, 200, 128 + 30 * r), f'<p style="font-size:11px">Voce <b>{r}</b> <i>in corsivo</i></p>')
            w = fitz.Widget()
            w.field_name, w.field_type, w.rect, w.field_value = f"n{r}", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(270, 104 + 30 * r, 450, 126 + 30 * r), f"val{r}"
            p.add_widget(w)
        p.insert_image((210, 167, 250, 187), pixmap=fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 4), False))
        a = p.add_highlight_annot((72, 166, 100, 184))
        a.set_info(content="ev")
        p.insert_text((72, 215), "Sotto", fontsize=11)
        p.add_freetext_annot((300, 204, 400, 222), "casella")
        q = d[0]
        if rot:                                       # the same page, seen upright on a turned sheet
            e = fitz.open()
            n = e.new_page(width=800, height=600)
            n.show_pdf_page(n.rect, d, 0, rotate=rot)
            n.set_rotation(rot)
            w = fitz.Widget()
            w.field_name, w.field_type, w.rect, w.field_value = "n2", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(270, 164, 450, 186) * n.derotation_matrix, "val2"
            n.add_widget(w)
            d = e
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")

        def seen():
            p = s.doc[0]
            t = {"".join(z["text"] for z in l["spans"]).strip()[:6]: (round((l["bbox"] * p.rotation_matrix).x0), round((l["bbox"] * p.rotation_matrix).y0), len(l["spans"]))
                 for b in p.get_text("dict", flags=3)["blocks"] for l in [dict(q, bbox=fitz.Rect(q["bbox"])) for q in b.get("lines", [])]}
            f = {w.field_name: round((w.rect * p.rotation_matrix).y0) for w in p.widgets()}
            return t, f, sorted((o["type"], round(o["rect"][1])) for o in s.objects(0))
        t0, f0, o0 = seen()
        s.table_row(0, 0, 1, "add")
        t1, f1, o1 = seen()
        near = lambda a, b, dy: abs(a[0] - b[0]) <= 1 and abs(b[1] - a[1] - dy) <= 1 and a[2] == b[2]
        ok(f"riga in più, pagina a {rot}°: scritte, campi, immagini e note la seguono", near(t0["Voce 2"], t1["Voce 2"], 30) and near(t0["Voce 1"], t1["Voce 1"], 0)
           and abs(f1["n2"] - f0["n2"] - 30) <= 1 and [(k, y + 30) for k, y in o0] == o1, (t0, t1, f1, o0, o1))
        s.undo()
        s.table_row(0, 0, 1, "delete")
        t2, f2, o2 = seen()
        ok(f"riga tolta, pagina a {rot}°: le altre salgono con tutto", near(t0["Voce 2"], t2["Voce 2"], -30) and "Voce 1" not in t2 and "n1" not in f2
           and abs(f2["n2"] - f0["n2"] + 30) <= 1 and [(k, y - 30) for k, y in o0] == o2 and len(t2) == len(t0) - (1 if rot else 2), (t0, t2, f2, o0, o2))
    d = fitz.open()
    p = d.new_page()
    p.insert_text((72, 100), "Frase evidenziata")
    p.add_highlight_annot((72, 88, 160, 104))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    y = s.objects(0)[0]["rect"][1]
    s.move_block(0, s.blocks(0)["blocks"][0]["bbox"], 0, 50)
    ok("l'evidenziazione segue la frase spostata", abs(s.objects(0)[0]["rect"][1] - y - 50) < 1, s.objects(0))


def t_rows_drawn():
    """Adding or removing a row: each row keeps its height and its colour, nothing stays below;
    also on a page that is turned and cropped."""
    grid = [100, 124, 148, 188, 212]
    for kind in ("celle", "linee"):
        for rot in (0, 90):
            d = fitz.open()
            p = d.new_page(width=600, height=800)
            turn = lambda r: fitz.Rect(r) if not rot else fitz.Rect(r[1], 600 - r[2], r[3], 600 - r[0])     # noqa: E731,B023
            for i in range(4):
                p.draw_rect(turn((60, grid[i], 460, grid[i + 1])), color=None, fill=((0.2, 0.3, 0.6), (0.9, 0.9, 0.9), (1, 0.9, 0.8), (0.8, 1, 0.8))[i])
                for c in range(2):
                    if kind == "celle":
                        p.draw_rect(turn((60 + 200 * c, grid[i], 260 + 200 * c, grid[i + 1])))
                    at = fitz.Point(66 + 200 * c, grid[i] + 15)
                    p.insert_text(at if not rot else (at.y, 600 - at.x), f"R{i}C{c}", fontsize=10, rotate=rot)
            if kind == "linee":
                for y in grid:
                    r = turn((60, y, 460, y))
                    p.draw_line(r.tl, r.br)
                for x in (60, 260, 460):
                    r = turn((x, 100, x, 212))
                    p.draw_line(r.tl, r.br)
            if rot:
                p.set_cropbox(fitz.Rect(20, 30, 590, 580))
                p.set_rotation(90)
            s = Session()
            s.open_bytes(d.tobytes(), "x.pdf")

            def seen(k=0):
                t = s._find_tables(0)[k]
                y0 = t["bbox"].y0
                pix = s.doc[0].get_pixmap()
                x = int(t["bbox"].x0 + 150)
                return ([round(r[0].height) for r in t["rows"]], [pix.pixel(x, int((r[0].y0 + r[0].y1) / 2)) for r in t["rows"]],
                        pix.pixel(x, int(t["bbox"].y1 + 8)), [sorted(l["text"] for l in self_lines(t, r)) for r in t["rows"]], y0)

            def self_lines(t, row):
                sp = s._spans(s.doc[0])
                return [{"text": s._cell_text(sp, c)} for c in row]
            h0, c0, _, t0, _ = seen()
            for op, h, order in (("add", [24, 24, 24, 40, 24], [0, 1, 1, 2, 3]), ("delete", [24, 40, 24], [0, 2, 3])):
                s.table_row(0, 0, 1, op)
                h1, c1, under, t1, _ = seen()
                want = [t0[i] for i in order]
                if op == "add":
                    want[2] = ["", ""]
                ok(f"riga ({op}, {kind}, {rot}°): altezze, colori e testi", h1 == h and c1 == [c0[i] for i in order] and t1 == want and under == (255, 255, 255), (h1, c1, under, t1))
                s.undo()


def t_cell_looks():
    """Changing some words of a cell: the others stay bold, underlined, linked."""
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    for i in range(3):
        p.draw_line((60, 100 + 40 * i), (460, 100 + 40 * i))
    for x in (60, 260, 460):
        p.draw_line((x, 100), (x, 180))
    for i, h in enumerate(("Totale <b>netto</b> da <u>pagare</u>", 'Vedi <a href="http://a.it">il sito</a> ora')):
        p.insert_htmlbox((66, 108 + 40 * i, 258, 138 + 40 * i), f'<p style="font-size:10px;font-family:sans-serif">{h}</p>')
        p.insert_text((270, 124 + 40 * i), f"{i}", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")

    def seen():
        p = s.doc[0]
        words = {w[4]: fitz.Rect(w[:4]) for w in p.get_text("words")}
        under = [fitz.Rect(q["rect"]) for q in p.get_drawings() if fitz.Rect(q["rect"]).height < 2 and fitz.Rect(q["rect"]).width < 100]
        bold = [z["text"].strip() for b in p.get_text("dict")["blocks"] for l in b.get("lines", []) for z in l["spans"] if z["flags"] & 16]
        return words, under, bold
    s.edit_table(0, 0, [{"r": 0, "c": 0, "text": "Totale netto ancora da pagare"}, {"r": 1, "c": 0, "text": "Vedi bene il sito ora"}])
    words, under, bold = seen()
    on = lambda r, w, e: abs(r.x0 - words[w].x0) < 1.5 and abs(r.x1 - words[e].x1) < 1.5 and words[w].y0 < r.y0 < words[w].y1 + 2      # noqa: E731
    ok("cella: grassetto e sottolineato restano sulle loro parole", bold == ["netto"] and len(under) == 2 and any(on(r, "pagare", "pagare") for r in under)
       and any(on(r, "il", "sito") for r in under), (words, under, bold))
    links = [fitz.Rect(l["rect"]) for l in s.links(0)]
    ok("cella: il link segue le sue parole", len(links) == 2 and min(r.x0 for r in links) > words["il"].x0 - 2 and max(r.x1 for r in links) < words["sito"].x1 + 2, (links, words))
    ink = {w: z["color"] for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for z in l["spans"] for w in z["text"].split()}
    ok("parola aggiunta: come quella prima, non come il link dopo", ink["bene"] == ink["Vedi"] != ink["sito"], ink)


def t_text_boxes():
    """The words of a text box: translated with the page, and never cut when they are more."""
    d = fitz.open()
    p = d.new_page(width=600, height=800)
    p.insert_text((100, 100), "Testo della pagina")
    a = p.add_freetext_annot((100, 200, 300, 230), "Casella", fontsize=14)
    d.xref_set_key(a.xref, "RC", "(<p>Casella</p>)")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    s.translate_into("en", lambda texts, _: ["EN " + t for t in texts])
    a = s.objects(0)[0]
    ok("traduzione: anche le caselle di testo", a["content"] == "EN Casella" and s.doc[0].get_text().count("EN ") == 2 and s.doc.xref_get_key(a["id"], "RC")[0] == "null", s.doc[0].get_text())
    long = "Un testo molto più lungo di prima, che va a capo diverse volte e che nel riquadro di prima non ci sta tutto quanto"
    s.edit_object(0, a["id"], content=long)
    ok("casella di testo: si allunga con le parole", "".join(long.split()) in "".join(s.doc[0].get_text().split()) and s.objects(0)[0]["rect"][3] > 260, s.objects(0))


def t_marks_move():
    """Every comment goes where it is dragged, also those made of points, on any page."""
    for rot in (0, 90, 270):
        d = fitz.open()
        p = d.new_page(width=600, height=800)
        for add in (lambda: p.add_highlight_annot((100, 88, 180, 104)), lambda: p.add_underline_annot((200, 88, 260, 104)), lambda: p.add_ink_annot([[(100, 300), (150, 340), (200, 300)]]),
                    lambda: p.add_polygon_annot([(300, 300), (350, 340), (400, 300)]), lambda: p.add_line_annot((100, 400), (200, 440)),
                    lambda: p.add_rect_annot((100, 500, 200, 540)), lambda: p.add_freetext_annot((100, 600, 200, 620), "casella"), lambda: p.add_stamp_annot((300, 600, 400, 640))):
            add()
        if rot:
            p.set_cropbox(fitz.Rect(20, 30, 580, 790))
            p.set_rotation(rot)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        bad = []
        for size in (1.0, 1.4):
            for o in s.objects(0):
                r = fitz.Rect(o["rect"])
                to = fitz.Rect(r.x0 + 20, r.y0 + 30, r.x0 + 20 + r.width * size, r.y0 + 30 + r.height * size)
                if size > 1 and o["type"] in ("FreeText", "Stamp"):
                    continue                            # these keep their shape
                s.move_object(0, "annot", o["id"], list(to))
                now = next((x["rect"] for x in s.objects(0) if x["id"] == o["id"]), None)
                if not now or max(abs(u - v) for u, v in zip(now, to)) > (0.5 if size == 1 else 5):
                    bad.append((o["type"], size, list(to), now))
        ok(f"note e segni spostati e allargati ({rot}°)", not bad, bad)


def t_highlight_follows():
    """A highlight stays on its words; two changes at once leave alone what is between them."""
    for crop in (None, (20, 30, 580, 780)):
        d = fitz.open()
        p = d.new_page(width=600, height=800)
        p.insert_htmlbox((60, 60, 560, 140), '<p style="font-size:12px;font-family:sans-serif">Prima parte con parole segnate poi <b>grassetto</b> e la fine della riga</p>')
        p.add_highlight_annot(p.search_for("parole segnate"))
        if crop:
            p.set_cropbox(crop)
            p.set_rotation(0)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")

        def under():
            p = s.doc[0]
            return [" ".join(w[4] for w in p.get_text("words") if fitz.Rect(w[:4]).get_area() * 0.6 < abs(fitz.Rect(w[:4]) & a.rect)) for a in p.annots()]
        b = s.blocks(0)["blocks"][0]
        s.edit_block(0, b["bbox"], b["text"].replace("Prima parte", "La prima lunga parte").replace("fine", "conclusione"))
        bold = [z["text"].strip() for q in s.doc[0].get_text("dict")["blocks"] for l in q.get("lines", []) for z in l["spans"] if z["flags"] & 16]
        ok("evidenziazione sulle sue parole dopo una modifica", under() == ["parole segnate"], under())
        ok("due modifiche insieme: il grassetto in mezzo resta", bold == ["grassetto"], bold)
        s.move_block(0, s.blocks(0)["blocks"][0]["bbox"], 10, 60)
        ok("evidenziazione sulle sue parole spostate", under() == ["parole segnate"], under())
        q = s.blocks(0)["blocks"][0]["bbox"]
        s.resize_block(0, q, [q[0], q[1], q[0] + (q[2] - q[0]) * 1.1, q[1] + (q[3] - q[1]) * 1.1])
        ok("evidenziazione sulle sue parole ingrandite", under() == ["parole segnate"], under())
        s.delete_block(0, s.blocks(0)["blocks"][0]["bbox"])
        ok("evidenziazione tolta con le parole", under() == [], under())


def t_box_with_notes():
    """A box dragged or stretched takes with it what lies inside: highlights, notes, stamps, text boxes."""
    from engine import pages as PG
    for rot in (0, 90):
        d = fitz.open()
        p = d.new_page(width=600, height=800)
        p.draw_rect((60, 100, 300, 220), fill=(0.9, 0.95, 1))
        p.insert_text((70, 130), "Testo nel riquadro", fontsize=12)
        p.add_highlight_annot(p.search_for("riquadro"))
        p.add_freetext_annot((70, 150, 200, 170), "casella")
        p.add_text_annot((250, 110), "nota")
        p.add_stamp_annot((200, 170, 290, 210))
        p.add_rect_annot((350, 100, 400, 150))
        p.set_rotation(rot)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        box = lambda: fitz.Rect(next(g for g in s.graphics(0) if g["kind"] == "vector")["bbox"])      # noqa: E731,B023
        where = lambda: {a.type[1]: PG.place(s.doc[0], a.xref) for a in s.doc[0].annots()}            # noqa: E731,B023
        w0, b0 = where(), box()
        s.move_graphic(0, next(g for g in s.graphics(0) if g["kind"] == "vector"), -20 if rot else 40, 200)
        w1, b1 = where(), box()
        dx, dy = b1.x0 - b0.x0, b1.y0 - b0.y0
        gone = [k for k in w0 if k != "Square" and max(abs(u - v) for u, v in zip(w1[k], w0[k] + (dx, dy, dx, dy))) > 0.5]
        ok(f"riquadro trascinato con quello che ha dentro ({rot}°)", not gone and dy > 100 and max(abs(u - v) for u, v in zip(w0["Square"], w1["Square"])) < 0.1, (gone, dx, dy))
        s.resize_graphic(0, next(g for g in s.graphics(0) if g["kind"] == "vector"), [b1.x0 - 100, b1.y0, b1.x1, b1.y1 + 60])
        ok(f"riquadro allargato con quello che ha dentro ({rot}°)", all(r in box() + (-2, -2, 2, 2) for k, r in where().items() if k != "Square"), (box(), where()))


def t_centred():
    """A centred paragraph is one and stays centred; words over each other are moved whole; an
    added word looks like the text, not like the bold word beside it."""
    html = ('prato casa prato <u>SOTTO</u> ombra albero stella stella EVID mare foglia casa seme luce casa mare strada prato seme stella '
            '<b>GRASS</b> <a href="http://a.it">LINK</a> mare stella casa luce campo ombra pietra campo')
    for family in ("serif", "sans-serif"):
        d = fitz.open()
        d.new_page(width=600, height=800).insert_htmlbox((60, 60, 300, 400), f'<p style="font-size:13px;font-family:{family};text-align:center">{html}</p>')
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        b = s.blocks(0)["blocks"]
        ok(f"paragrafo centrato in un pezzo ({family})", len(b) == 1, [x["text"][:30] for x in b])
        s.edit_block(0, b[0]["bbox"], b[0]["text"].replace("EVID mare", "EVID ombray").replace("GRASS", "GRASS nuova"))
        lines = [(l["bbox"][0] + l["bbox"][2]) / 2 for q in s.doc[0].get_text("dict")["blocks"] for l in q["lines"]]
        ok(f"paragrafo centrato resta centrato ({family})", max(lines) - min(lines) < 3, lines)
        bold = "".join(z["text"] for q in s.doc[0].get_text("dict")["blocks"] for l in q["lines"] for z in l["spans"] if z["flags"] & 16)
        ok(f"parola aggiunta dopo una in grassetto ({family})", bold.strip() == "GRASS", bold)
        # another text laid over it in one piece, as Calamo does with what it cannot write again
        o = fitz.open()
        o.new_page(width=600, height=800).insert_htmlbox((60, 60, 300, 400), f'<p style="font-size:13px;font-family:{family}">Sopra per sbaglio</p>')
        d = fitz.open()
        p = d.new_page(width=600, height=800)
        p.show_pdf_page(p.rect, o, 0)
        p.insert_htmlbox((64, 64, 300, 400), f'<p style="font-size:13px;font-family:{family}">Altre parole qui e poi ancora</p>')
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        b = next(x for x in s.blocks(0)["blocks"] if x["text"].startswith("Altre"))
        s.move_block(0, b["bbox"], 5, 100)
        text = " ".join(s.doc[0].get_text().split())
        ok(f"parole una sull'altra spostate intere ({family})", "Sopra per sbaglio" in text and "Altre parole qui e poi ancora" in text, text)


def t_two_lines():
    """A justified paragraph of two lines stays justified; one from the left stays so."""
    for align in ("justify", "left"):
        d = fitz.open()
        d.new_page().insert_htmlbox((60, 60, 300, 300), f'<p style="font-size:12px;font-family:serif;text-align:{align}">Una frase giustificata che riempie la prima riga tutta intera e finisce qui.</p>')
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        b = s.blocks(0)["blocks"][0]
        s.edit_block(0, b["bbox"], b["text"].replace("Una frase", "Quella frase"))
        first = sorted((w for w in s.doc[0].get_text("words")), key=lambda w: (round(w[3]), w[0]))
        row = [w for w in first if abs(w[3] - first[0][3]) < 3]
        ok(f"due righe: {align}", (abs(row[-1][2] - b["bbox"][2]) < 1.5) == (align == "justify"), (row[-1][2], b["bbox"]))


def t_lists():
    """A list written larger, or with a longer item, keeps its numbers and its indents."""
    html = ("<ol>" + "".join(f"<li>{t}</li>" for t in ("Primo punto con molte parole che continuano nella riga sotto senza problemi", "Secondo corto", "Terzo punto, lungo anche lui abbastanza da avere una seconda riga")) + "</ol>")
    for what in ("ingrandito", "allungato"):
        d = fitz.open()
        d.new_page(width=600, height=800).insert_htmlbox((60, 60, 300, 400), f'<div style="font-size:11px;font-family:sans-serif">{html}</div>')
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        b = max(s.blocks(0)["blocks"], key=lambda x: len(x["text"]))
        if what == "ingrandito":
            s.edit_block(0, b["bbox"], b["text"], {"size": 15, "bold": True})
        else:
            s.edit_block(0, b["bbox"], b["text"].replace("Secondo corto", "Secondo non più corto, anzi tanto lungo che deve continuare anche lui sotto"))
        rows = sorted((round(w[1]), w[0], w[4]) for w in s.doc[0].get_text("words"))
        starts = {}
        for y, x, w in rows:
            k = next((q for q in starts if abs(q - y) < 4), y)
            starts[k] = min(starts.get(k, (x, w)), (x, w))
        numbers = [x for x, w in starts.values() if w in ("1.", "2.", "3.")]
        others = [x for x, w in starts.values() if w not in ("1.", "2.", "3.")]
        ok(f"elenco {what}: numeri e rientri al loro posto", len(numbers) == 3 and max(numbers) - min(numbers) < 1 and max(others) - min(others) < 1
           and min(others) - max(numbers) > 6, starts)


def t_side_by_side():
    """Two texts on the same row are one block: a longer one goes on along the row, never over
    itself, and the other does not move; what is written very close to a text is not lost with it."""
    d = fitz.open()
    p = d.new_page()
    for y, a, b in ((100, "Nome del cliente", "Mario Rossi"), (130, "Indirizzo", "Via Roma 1"), (160, "Totale", "10,00")):
        p.insert_text((60, y), a, fontsize=11)
        p.insert_text((180, y), b, fontsize=11)
    where = lambda s: {"".join(q["text"] for q in l["spans"]).strip(): [round(v) for v in l["spans"][0]["origin"]]      # noqa: E731
                       for b in s.doc[0].get_text("dict")["blocks"] for l in b["lines"]}
    for old, new, at, warns in (("Mario Rossi", "Mario Rossi e Anna Bianchi", [180, 100], False), ("Via Roma 1", "Piazza lunga del Duomo 15", [180, 130], False),
                                ("Indirizzo", "Residenza", [60, 130], False), ("Nome del cliente", "Nome del cliente e di chi lo rappresenta", [60, 100], True)):
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        was = where(s)
        b = next(x for x in s.blocks(0)["blocks"] if old in x["text"])
        r = s.edit_block(0, b["bbox"], b["text"].replace(old, new))
        now = where(s)
        if warns:
            ok(f"testo affiancato più lungo: avviso, e niente uno sull'altro ({new})", "accanto" in (r["warning"] or "") and "Nome del cliente e" in " ".join(now), (r["warning"], now))
        else:
            ok(f"testo affiancato: gli altri fermi ({new})", now.pop(new, None) == at and was.pop(old) and now == was and not r["warning"], (now, was, r["warning"]))
    d = fitz.open()
    p = d.new_page()
    p.insert_htmlbox((60, 60, 540, 200), '<p style="font-size:9px;font-family:serif">Una riga piccola che sta subito sotto</p>')
    base = p.get_text("dict")["blocks"][0]["lines"][0]
    p.insert_text((55, base["bbox"][1] + 0.5), "Titolo in grande", fontsize=14, fontname="tibo")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    b = next(x for x in s.blocks(0)["blocks"] if "Titolo" in x["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("Titolo in grande", "Titolo"), {"size": 16})
    ok("testo vicinissimo resta", "Una riga piccola che sta subito sotto" in " ".join(s.doc[0].get_text().split()), s.doc[0].get_text())


def t_out_of_the_cell():
    """Words that stick out of a table are exported with their cell, once."""
    from docx import Document
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    p = d.new_page()
    for k in range(3):
        p.draw_line((60, 100 + k * 20), (300, 100 + k * 20))
        p.draw_line((60 + k * 120, 100), (60 + k * 120, 140))
    for (x, y), t in {(65, 114): "Nome", (185, 114): "Totale", (65, 134): "Mario Rossi", (185, 134): "un valore che esce dal bordo della tabella"}.items():
        p.insert_text((x, y), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("esce.docx"))
    w = Document(P("esce.docx"))
    ok("Word: parole che escono dalla cella", w.tables[0].cell(1, 1).text == "un valore che esce dal bordo della tabella" and not "".join(q.text for q in w.paragraphs).strip(),
       [[c.text for c in r.cells] for r in w.tables[0].rows])
    export.to_xlsx(s, P("esce.xlsx"))
    ok("Excel: parole che escono dalla cella", load_workbook(P("esce.xlsx")).worksheets[0].cell(2, 2).value == "un valore che esce dal bordo della tabella")


def t_drawn_highlight():
    """The highlighter of Word is a strip drawn on the page: it goes with its words, under them."""
    from engine import pages as PG
    for how in ("spostata", "modificata", "eliminata", "ingrandita"):
        d = fitz.open()
        p = d.new_page()
        p.insert_htmlbox((60, 60, 300, 300), '<p style="font-size:12px;font-family:serif">Una frase con parole evidenziato e poi altre parole che continuano sotto, fino alla fine.</p>')
        p.draw_rect(p.search_for("evidenziato")[0], color=None, fill=(1, 1, 0), overlay=False)
        p.draw_rect((40, 40, 330, 320), color=None, fill=(0.9, 0.95, 1), overlay=False)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        b = s.blocks(0)["blocks"][0]
        if how == "spostata":
            s.move_block(0, b["bbox"], 40, 200)
        elif how == "modificata":
            s.edit_block(0, b["bbox"], b["text"].replace("Una frase", "Una frase un poco più lunga"))
        elif how == "ingrandita":
            r = b["bbox"]
            s.resize_block(0, r, [r[0], r[1], r[0] + (r[2] - r[0]) * 1.4, r[1] + (r[3] - r[1]) * 1.4])
        else:
            s.delete_block(0, b["bbox"])
        p = s.doc[0]
        strips = [q["rect"] for q in PG.drawings(p) if q.get("fill") == (1.0, 1.0, 0.0)]
        if how == "eliminata":
            ok("evidenziatore disegnato: via con le parole", not strips, strips)
        else:
            w = p.search_for("evidenziato")[0]
            ok(f"evidenziatore disegnato: frase {how}", len(strips) == 1 and max(abs(strips[0][k] - w[k]) for k in (0, 2, 3)) < 2.5, (strips, w))
            ok(f"evidenziatore disegnato: sopra lo sfondo ({how})", p.get_pixmap(clip=(strips[0].x0 + 1, strips[0].y0 + 1, strips[0].x0 + 2, strips[0].y0 + 2)).pixel(0, 0)[2] < 60)


def t_wide_letters():
    """A word set wide (T i t o l o) is a word: found, replaced, exported and edited as one."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 100), "Voci: 1 2 3 4 5 6 7 a b", fontsize=12)
    x = p.get_contents()[-1]
    p.insert_text((60, 140), "Relazione annuale", fontsize=12)
    x = p.get_contents()[-1]
    d.update_stream(x, d.xref_stream(x).replace(b" Tf", b" Tf 4 Tc", 1))
    d = fitz.open("pdf", d.tobytes())
    ok("parole larghe: la prova ha le lettere staccate", "R e l a" in d[0].get_text(), d[0].get_text())
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    texts = lambda: " | ".join(b["text"] for b in s.blocks(0)["blocks"])      # noqa: E731
    ok("parole larghe: lette intere", "Relazione annuale" in texts() and "1 2 3 4 5 6 7 a b" in texts(), texts())
    hits = s.search("relazione")
    ok("parole larghe: trovate", len(hits) == 1 and 55 < hits[0]["bbox"][0] < 65 and 120 < hits[0]["bbox"][2] < 170, hits)
    wide = lambda: max(w[2] for w in s.doc[0].get_text("words") if abs(w[3] - 143) < 6)      # noqa: E731
    was = wide()
    ok("parole larghe: sostituite", s.replace_all("annuale", "mensile")["count"] == 1 and "Relazione mensile" in texts() and abs(wide() - was) < 15, (texts(), was, wide()))
    s.export_text(P("larghe.txt"))
    ok("parole larghe: esportate", "Relazione mensile" in open(P("larghe.txt"), encoding="utf-8").read())


def t_row_of_a_table():
    """A row of a table edited on the page, not in the table window: each text stays in its cell, on its side."""
    d = fitz.open()
    p = d.new_page()
    p.insert_htmlbox((60, 60, 400, 300), "<table>" + "".join('<tr>' + "".join(f'<td style="border:1px solid black;padding:4px;text-align:{a}">{t}</td>' for a, t in zip(("left", "center", "right"), r)) + "</tr>"
                     for r in (("Voce", "Quantità", "Prezzo unitario"), ("Sedie da ufficio", "12", "1.250,00"), ("Tavolo", "1", "99,90"))) + "</table>")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    line = lambda t: next((l["bbox"] for b in s.doc[0].get_text("dict")["blocks"] for l in b["lines"] if "".join(q["text"] for q in l["spans"]).strip() == t), None)      # noqa: E731
    was = {t: line(t) for t in ("Prezzo unitario", "Quantità", "12", "1.250,00")}
    b = next(b for b in s.blocks(0)["blocks"] if "Prezzo" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("Prezzo unitario", "Prezzo").replace("Quantità", "Pezzi"))
    a, c = line("Prezzo"), line("Pezzi")
    ok("riga di tabella: a destra resta a destra", a and abs(a[2] - was["Prezzo unitario"][2]) < 1.5 and abs(a[3] - was["Prezzo unitario"][3]) < 3, (a, was))
    ok("riga di tabella: al centro resta al centro", c and abs((c[0] + c[2]) - (was["Quantità"][0] + was["Quantità"][2])) < 3, (c, was))
    ok("riga di tabella: le altre celle ferme", line("12") == was["12"] and line("1.250,00") == was["1.250,00"])
    s.undo()
    res = s.edit_table(0, 0, [{"r": 1, "c": 1, "text": "12 con molte parole in più"}])
    cell = s._table(0, 0)["rows"][1][1]
    ink = [fitz.Rect(w[:4]) for w in s.doc[0].get_text("words") if w[4] in ("parole", "più")]
    ok("riga di tabella: un testo lungo sta nella sua cella", not res["warning"] and len(ink) == 2 and all((r.y0 + r.y1) / 2 > cell.y0 and (r.y0 + r.y1) / 2 < cell.y1 for r in ink), (res, ink, cell))
    s.undo()
    ok("riga di tabella: un testo che non ci sta è detto", "troppo lungo" in s.edit_table(0, 0, [{"r": 1, "c": 1, "text": "molte parole in più " * 12}])["warning"])
    s.undo()
    ok("riga di tabella: un solo passo da annullare", line("Prezzo unitario") == was["Prezzo unitario"] and line("Quantità") == was["Quantità"])


def t_found_as_typed():
    """What is typed on the keyboard is found as a program writes it: apostrophes, joined letters, capitals, the next line."""
    d = fitz.open()
    d.new_page().insert_htmlbox((60, 60, 400, 400), "<p>L&rsquo;anno di D&rsquo;Angelo: un fiume, l&rsquo;ufficio e il FIUME. Fiume grande.</p>")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    text = lambda: s.blocks(0)["blocks"][0]["text"].replace("\ufb01", "fi").replace("\ufb03", "ffi")       # noqa: E731
    ok("cerca: l'apostrofo della tastiera", len(s.search("d'angelo")) == 1 and len(s.search("l\u2019ufficio")) == 1)
    ok("cerca: una parola copiata da un altro PDF", len(s.search("u\ufb03cio")) == 1 and len(s.search("un\xa0\ufb01ume")) == 1)
    n = len(s.search("fiume"))
    ok("sostituisci: quante ne trova la ricerca", n == 3 and s.replace_all("fiume", "lago")["count"] == 3, n)
    ok("sostituisci: maiuscole e minuscole come prima", "un lago" in text() and "il LAGO. Lago grande" in text(), text())
    s.replace_all("l'ufficio", "l'archivio")
    ok("sostituisci: con l'apostrofo del testo", "L\u2019anno" in text() and "l\u2019archivio" in text(), text())
    d = fitz.open()
    d.new_page().insert_htmlbox((60, 60, 275, 400), '<p style="font-size:11px">Il signor che abita qui vicino, Raffi Offidani, ha il conto IT60 X054 2811 1010 0000 0123 456 e telefono 347 123 4567</p>'
                                '<p>0212<br>345678</p>')
    s.open_bytes(d.tobytes(), "x.pdf")
    got = s.find_sensitive(("iban", "phone"), "Raffi Offidani")
    whole = lambda kind: "".join(h["text"].replace(" ", "") for h in got if h["kind"] == kind)     # noqa: E731
    ok("dati sensibili: anche a cavallo di due righe", whole("term") == "RaffiOffidani" and whole("iban") == "IT60X0542811101000000123456" and whole("phone") == "3471234567", got)
    ok("dati sensibili: la prova va davvero a capo", len(got) > 3, got)


def t_black_leaves_the_rest():
    """Under a black box, or the eraser, only what is there goes: not the lines above and below."""
    words = "casa albero mare monte fiume strada ponte luce ombra vento sole luna".split()
    text = " ".join(words[(k * 7 + k // 5) % 12] for k in range(60)) + " Mario Bianchi " + " ".join(words[(k * 5 + k // 3) % 12] for k in range(60))
    for how in ("nero", "gomma"):
        d = fitz.open()
        d.new_page().insert_htmlbox((60, 60, 400, 500), f'<p style="font-size:11px;font-family:serif">{text}</p>')
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        was = s.doc[0].get_text().split()
        hits = s.find_sensitive((), "Mario Bianchi")
        if how == "nero":
            s.redact(hits)
        else:
            for h in hits:
                s.erase_area(0, h["bbox"])
        now = s.doc[0].get_text().split()
        ok(f"{how}: solo le parole coperte", now == [w for w in was if w not in ("Mario", "Bianchi")], (len(was), len(now)))


def t_letters_as_one_sign():
    """A joined ffi of the page in a line written with a font that has none: its letters, and the space after it."""
    d = fitz.open()
    d.new_page().insert_htmlbox((60, 60, 500, 300), '<p style="font-family:serif">prima mare Raffi D&rsquo;Ascanio e poi</p>')
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    b = s.blocks(0)["blocks"][0]
    s.edit_block(0, b["bbox"], b["text"].replace("prima", "nuovissima"))
    ok("ffi in un altro carattere", "Raffi D\u2019Ascanio e poi" in s.doc[0].get_text().replace("\ufb03", "ffi") and len(s.doc[0].get_fonts()) == 1, (s.doc[0].get_text(), s.doc[0].get_fonts()))


def t_read_in_columns():
    """Three columns are read one after the other, aloud and in the text file; also a column of short paragraphs."""
    d = fitz.open()
    p = d.new_page(width=600)
    p.insert_text((60, 50), "Titolo in alto", fontsize=16)
    for c in range(3):
        p.insert_htmlbox((40 + 180 * c, 80, 200 + 180 * c, 700), "".join(f"<p>c{c}p{k} " + "parole che vanno a capo " * 6 + "</p>" for k in range(3)))
    q = d.new_page(width=600)
    q.insert_htmlbox((60, 60, 285, 700), "".join(f"<p>c0p{k} parole che vanno una volta sola a capo</p>" for k in range(3)))
    q.insert_htmlbox((315, 60, 540, 700), "".join(f"<p>c1p{k} " + "parole che vanno a capo " * 8 + "</p>" for k in range(3)))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    signs = lambda t: re.findall(r"c\dp\d", t)       # noqa: E731
    want = [f"c{c}p{k}" for c in range(3) for k in range(3)]
    ok("lettura ad alta voce: tre colonne", signs(" ".join(o["text"] for o in s.reading_order(0))) == want)
    ok("lettura ad alta voce: colonna di paragrafi corti", signs(" ".join(o["text"] for o in s.reading_order(1))) == want[:6])
    s.export_text(P("colonne.txt"))
    ok("solo testo: colonne una dopo l'altra", signs(open(P("colonne.txt"), encoding="utf-8").read()) == want + want[:6])


def t_form_read_aloud():
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 100), "Nome e cognome")
    w = fitz.Widget()
    w.field_name, w.field_type, w.field_value, w.rect = "nome", fitz.PDF_WIDGET_TYPE_TEXT, "Mario Rossi", fitz.Rect(200, 85, 400, 105)
    p.add_widget(w)
    s = Session()
    s.open_bytes(d.tobytes(), "modulo")
    ok("lettura ad alta voce: anche le risposte di un modulo", "Mario Rossi" in " ".join(o["text"] for o in s.reading_order(0)))


def t_words_to_copy():
    """The words of a page as they are chosen with the mouse: in order, a number for each row."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 100), "Prima riga del testo")
    p.insert_text((60, 116), "seconda riga")
    p.set_rotation(90)
    s = Session()
    s.open_bytes(d.tobytes(), "parole")
    w = s.page_words(0)
    ok("parole da copiare: tutte, in ordine", [x[4] for x in w] == "Prima riga del testo seconda riga".split(), w)
    ok("parole da copiare: una riga, un numero", [x[5] for x in w] == [0] * 4 + [1] * 2, w)
    ok("parole da copiare: nella pagina girata", all(fitz.Rect(x[:4]) in s.doc[0].rect for x in w), w)


def t_from_an_address():
    """An address may be that of a file; what goes wrong on the network is said in Italian."""
    import http.client
    import urllib.error
    from PIL import Image
    from engine import convert
    from engine.handreader import READER
    from engine.storage import friendly
    out = P("web.pdf")
    d = fitz.open()
    d.new_page().insert_text((60, 100), "Un documento vero")
    png = io.BytesIO()
    Image.new("RGB", (60, 40), "red").save(png, "PNG")
    for what, raw, kind, url, good in (
            ("un PDF", d.tobytes(), "application/pdf", "https://a.it/x", lambda p: "documento vero" in p.get_text()),
            ("un'immagine", png.getvalue(), "image/png", "https://a.it/foto", lambda p: len(p.get_images()) == 1),
            ("un testo", b"uno\ndue <b>", "text/plain", "https://a.it/n.txt", lambda p: p.get_text().split() == ["uno", "due", "<b>"])):
        ok(f"indirizzo di {what}", convert._web_file(raw, kind, url, out) and good(fitz.open(out)[0]))
    ok("indirizzo di una pagina", not convert._web_file(b"<p>Ciao", "text/html", "https://a.it/n.docx", out))
    try:
        ok("indirizzo di altro", convert._web_file(b"\0\1\2" * 50, "application/octet-stream", "https://a.it/z", out) is None)
    except RuntimeError as e:
        ok("indirizzo di altro", "indirizzo" in str(e), e)
    for e in (urllib.error.URLError("getaddrinfo failed"), http.client.IncompleteRead(b""), TimeoutError("timed out")):
        ok("rete assente detta in italiano", friendly(e).startswith("La connessione a Internet"), friendly(e))

    class Cut(io.BytesIO):                              # the connection drops: fewer bytes than promised
        headers = {"Content-Length": "5000"}
    real, urllib.request.urlopen = urllib.request.urlopen, lambda *a, **k: Cut(b"x" * 2000)
    try:
        READER._fetch("https://a.it/m", P("modello.bin"), lambda f: None)
        ok("download a metà", False)
    except ConnectionError:
        ok("download a metà", not os.path.exists(P("modello.bin")) and not os.path.exists(P("modello.bin.part")))
    finally:
        urllib.request.urlopen = real


def t_certificate_words():
    """What is wrong in a new certificate, or with the time stamp, is said in Italian."""
    for bad in ("niccolò@posta.it", "anna", "a b@c.it"):
        try:
            ok(f"certificato: email “{bad}”", False, signing.create_certificate("Anna", bad, "", "abcd"))
        except RuntimeError as e:
            ok(f"certificato: email “{bad}”", "email" in str(e), e)
    c = signing.create_certificate("Anna Bò", " anna@posta.it ", "  ", "abcd")["path"]
    ok("certificato: spazi in più", signing.certificate_info(c, "abcd")["expired"] is False)
    d = fitz.open()
    d.new_page()
    for years, old in ((0, True), (3, False)):
        c = signing.create_certificate("Zia", "", "", "abcd", years=years)["path"]
        time.sleep(1.5 if old else 0)                   # (it was good until a moment ago)
        signing.sign(d.tobytes(), P("zia.pdf"), c, "abcd", box=(50, 50, 250, 120))
        r = signing.verify(open(P("zia.pdf"), "rb").read())[0]
        ok(f"certificato {'scaduto' if old else 'valido'}: detto nella verifica", r["intact"] and ("scaduto" in r["summary"]) == old, r["summary"])
    try:
        ok("marca temporale irraggiungibile", False, signing.sign(d.tobytes(), P("marca.pdf"), c, "abcd", box=(50, 50, 250, 120), tsa_url="http://127.0.0.1:9"))
    except RuntimeError as e:
        ok("marca temporale irraggiungibile", "marca temporale" in str(e) and not os.path.exists(P("marca.pdf")), e)


def t_changed_outside():
    """Another program writes the file that is open here: known before writing over it."""
    d = fitz.open()
    d.new_page()
    d.save(P("altrui.pdf"))
    s = Session()
    s.open(P("altrui.pdf"))
    ok("file non toccato da altri", not s.changed_outside())
    s.add_text(0, 60, 100, "Mio", {})
    s.save()
    ok("dopo il salvataggio di Calamo", not s.changed_outside())
    d.new_page()
    d.save(P("altrui.pdf"))
    ok("file cambiato da altri", s.changed_outside())
    os.remove(P("altrui.pdf"))
    ok("file tolto: si può salvare", not s.changed_outside())


def t_stopped():
    """A long work stopped by the user leaves neither files nor half a change."""
    from engine.convert import pdf_to_images
    d = fitz.open()
    for i in range(4):
        d.new_page().insert_text((60, 100), f"Il gatto numero {i}")
    d.save(P("fermato.pdf"))
    s = Session()
    s.open(P("fermato.pdf"))
    text = lambda: [p.get_text() for p in s.doc]        # noqa: E731
    before, folder = text(), P("fermate")
    os.makedirs(folder)

    def stop(i, n):
        if i == 2:
            raise RuntimeError("ferma")
    for what, fn in (("pagina web", lambda: s.export_html(os.path.join(folder, "a.html"), stop)),
                     ("immagini", lambda: pdf_to_images(s.doc, [0, 1, 2, 3], folder, "a", "png", 72, stop)),
                     ("campi", lambda: s.detect_fields("", stop)), ("confronto", lambda: s.compare_with(P("fermato.pdf"), stop)),
                     ("sostituzione", lambda: s.replace_all("gatto", "cane", stop))):
        mark = s.undo_mark()
        try:
            fn()
            ok(f"fermato: {what}", False)
        except RuntimeError as e:
            s.undo_failed(mark)                         # (as main.safe does)
            ok(f"fermato: {what}", str(e) == "ferma" and text() == before and not os.listdir(folder) and not s.undo_stack, [e, os.listdir(folder)])
    ok("non fermato: sostituisce", s.replace_all("gatto", "cane", lambda i, n: None)["count"] == 4)


def t_paper_form():
    """The names of the blanks, and the little boxes that take a letter each."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 60), "Nome: ____________________ Cognome: ____________________", fontsize=11)
    p.insert_text((60, 100), "Telefono", fontsize=11)
    p.draw_rect((200, 87, 430, 105), width=0.8)
    p.insert_text((60, 140), "Codice fiscale", fontsize=11)
    for k in range(16):
        p.draw_rect((150 + 14 * k, 128, 164 + 14 * k, 144), width=0.6)
    p.insert_text((60, 170), "I dati sono trattati secondo la legge 196 e le norme europee, senza eccezioni.", fontsize=11)
    p.insert_text((60, 194), "Provincia", fontsize=11)
    p.draw_rect((200, 181, 430, 199), width=0.8)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    f = {x["name"]: x for x in s.detect_fields()["fields"]}
    ok("modulo di carta: nomi dei campi", set(f) == {"Nome", "Cognome", "Telefono", "Codice fiscale", "Provincia"}, list(f))
    cf = f.get("Codice fiscale") or {}
    ok("modulo di carta: caselle da una lettera", cf.get("kind") == "text" and cf.get("most") == 16, cf)
    r = s.fill_fields([{"page": 0, "id": cf.get("id"), "value": "RSSMRA80A01H501UXYZ"}])
    ok("campo con un massimo di lettere", next(x for x in r["fields"] if x["id"] == cf["id"])["value"] == "RSSMRA80A01H501U")


def t_paper_form_places():
    """The same blanks on a page turned or with its edges cut, boxes drawn side after side, the
    empty cells of a table to be filled in (and not those of a table of data)."""
    for rot in (0, 90, 270):
        d = fitz.open()
        p = d.new_page()
        p.set_rotation(rot)
        m = p.derotation_matrix
        text = lambda x, y, t: p.insert_text(fitz.Point(x, y) * m, t, fontsize=11, rotate=rot)       # noqa: E731,B023
        line = lambda *v: p.draw_line(fitz.Point(v[:2]) * m, fitz.Point(v[2:]) * m)                  # noqa: E731,B023
        text(60, 60, "Nome: ____________________")
        text(60, 100, "Telefono")
        p.draw_polyline([fitz.Point(q) * m for q in ((200, 87), (430, 87), (430, 105), (200, 105), (200, 87))])
        p.draw_rect(fitz.Rect(60, 121, 70, 131) * m)
        text(76, 130, "Accetto")
        for top, cells in ((160, ("Email", "", "Provincia", "")), (260, ("Voce", "Importo", "Mele", ""))):
            for k in range(3):
                line(60, top + 20 * k, 460, top + 20 * k)
            for x in (60, 200, 460):
                line(x, top, x, top + 40)
            for k, t in enumerate(cells):
                text(65 + 140 * (k % 2), top + 14 + 20 * (k // 2), t)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        f = {x["name"]: fitz.Rect(x["rect"]) for x in s.detect_fields()["fields"]}
        ok(f"modulo di carta: posti, pagina ruotata di {rot}", set(f) == {"Nome", "Telefono", "Accetto", "Email", "Provincia"}
           and abs(f["Telefono"].x0 - 202) < 3 and abs(f["Provincia"].y0 - 181) < 3 and f["Email"].x0 > 199, f)


def t_field_in_two_places():
    """A field shown on two pages: what is written in one is in the other too, and goes away from both."""
    d = fitz.open()
    for kind, name in ((fitz.PDF_WIDGET_TYPE_TEXT, "nome"), (fitz.PDF_WIDGET_TYPE_CHECKBOX, "si")):
        for _ in range(2):
            p = d.new_page(width=300, height=100)
            w = fitz.Widget()
            w.field_type, w.field_name, w.rect = kind, name + str(len(d)), fitz.Rect(10, 10, 30 if name == "si" else 200, 30)
            p.add_widget(w)
    ids = [p.annot_xrefs()[0][0] for p in d]
    tops = []
    for name, kind, a, b in (("nome", "Tx", *ids[:2]), ("si", "Btn", *ids[2:])):
        top = d.get_new_xref()
        d.update_object(top, f"<</FT/{kind}/T({name})/DA(/Helv 0 Tf 0 g)/Kids[{a} 0 R {b} 0 R]>>")
        tops.append(f"{top} 0 R")
        for x in (a, b):
            d.xref_set_key(x, "Parent", f"{top} 0 R")
            for k in ("T", "V", "FT", "DA"):
                d.xref_set_key(x, k, "null")
    d.xref_set_key(d.pdf_catalog(), "AcroForm/Fields", f"[{' '.join(tops)}]")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    f = s.fields()
    blank = [s.doc[i].get_pixmap().samples for i in range(4)]
    for text, tick in (("Mario", True), ("", False)):
        r = s.fill_fields([{"page": 1, "id": f[1]["id"], "value": text}, {"page": 2, "id": f[2]["id"], "value": tick}])
        ok(f"campo in due posti: {text or 'vuoto'}", [x["value"] for x in r["fields"]] == [text, text, tick, tick], [x["value"] for x in r["fields"]])
        ok(f"campo in due posti: {text or 'vuoto'}, si vede", s.doc[0].get_text().strip() == s.doc[1].get_text().strip() == text
           and [s.doc[i].get_pixmap().samples != blank[i] for i in (2, 3)] == [tick, tick])


def t_radio_group():
    """Buttons of one choice: none is chosen at first, one at a time after, each with its own
    state in the file (other readers would tick them all), and one name for all."""
    d = fitz.open()
    d.new_page()
    d.new_page()
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    for k in range(3):
        s.add_field(k // 2, "radio", [40 + 30 * k, 40, 52 + 30 * k, 52], "Dati: sesso")
    vals = lambda: [x["value"] for x in s.fields()]                # noqa: E731
    ok("scelta singola: nasce vuota", vals() == [False] * 3, vals())
    for k in (1, 2):
        s.fill_fields([{"page": k // 2, "id": s.fields()[k]["id"], "value": True}])
        ok(f"scelta singola: una alla volta {k}", vals() == [j == k for j in range(3)], vals())
    looks = {s.doc.xref_get_key(x["id"], "AP/N")[1].split("/")[2].split()[0] for x in s.fields()}
    ok("scelta singola: ognuna il suo valore", len(looks) == 3, looks)
    s.edit_field(0, s.fields()[0]["id"], name="Genere")
    ok("scelta singola: il nome cambia a tutte", {x["name"] for x in s.fields()} == {"Genere"} and vals() == [False, False, True])
    s.delete_field(0, s.fields()[0]["id"])
    again = Session()
    again.open_bytes(s.doc.tobytes(garbage=3), "y.pdf")
    ok("scelta singola: dopo il salvataggio", [(x["name"], x["value"]) for x in again.fields()] == [("Genere", False), ("Genere", True)])


def t_copied_form_page():
    """A form page duplicated: fields of its own that the form knows, and the same links."""
    d = fitz.open()
    for k in range(3):
        d.new_page().insert_text((60, 60), f"Pagina {k}")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    s.add_field(1, "text", [60, 100, 200, 120], "Nome")
    s.add_field(1, "radio", [60, 140, 72, 152], "Sesso")
    s.add_field(1, "radio", [90, 140, 102, 152], "Sesso")
    s.add_link(1, [60, 200, 160, 220], None, 2)
    s.fill_fields([{"page": 1, "id": s.fields()[0]["id"], "value": "Ada"}, {"page": 1, "id": s.fields()[1]["id"], "value": True}])
    s.duplicate_page(1)
    ok("pagina di modulo duplicata: nomi", [x["name"] for x in s.fields(2)] == ["Nome 2", "Sesso 2", "Sesso 2"], [x["name"] for x in s.fields(2)])
    s.fill_fields([{"page": 2, "id": s.fields(2)[0]["id"], "value": "Eva"}, {"page": 2, "id": s.fields(2)[2]["id"], "value": True}])
    ok("pagina di modulo duplicata: una non cambia l'altra", [[x["value"] for x in s.fields(i)] for i in (1, 2)] == [["Ada", True, False], ["Eva", False, True]])
    listed = s.doc.xref_get_key(s.doc.pdf_catalog(), "AcroForm")[1]
    ok("pagina di modulo duplicata: il modulo la conosce", all(f"{s._holder(x['id'])} 0 R" in listed for x in s.fields()), listed)
    s.insert_from(s, [1], 0)
    ok("pagina copiata: i collegamenti restano", [[l["page"] for l in s.links(i)] for i in (0, 2, 3)] == [[4], [4], [4]], [s.links(i) for i in range(5)])


def t_pdfa_same_look():
    """The PDF/A copy of a page in the usual fonts is drawn the same: what was covered stays
    covered, the text is in the same order, the fields keep their font."""
    d = fitz.open()
    p = d.new_page(width=300, height=300)
    p.insert_text((20, 50), "Coperto da un riquadro", fontsize=12)
    p.draw_rect((15, 35, 200, 58), fill=(1, 1, 1), color=(1, 1, 1))
    p.insert_htmlbox((20, 70, 280, 100), "scritta con il suo carattere")
    p.insert_text((20, 120), "Perché così", fontname="tibo", fontsize=12)
    p.insert_text((20, 150), "Ultima riga", fontname="cour", fontsize=12)
    w = fitz.Widget()
    w.field_type, w.field_name, w.rect = fitz.PDF_WIDGET_TYPE_TEXT, "a", fitz.Rect(20, 180, 200, 200)
    w.text_font, w.text_fontsize, w.field_value = "TiRo", 12, "Campo"
    p.add_widget(w)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    r = s.save_pdfa(P("uguale.pdf"))
    a = fitz.open(P("uguale.pdf"))
    ok("PDF/A: stesso aspetto", r["ok"] and a[0].get_pixmap().samples == s.doc[0].get_pixmap().samples, r["left"])
    ok("PDF/A: stesso ordine del testo", a[0].get_text() == s.doc[0].get_text(), a[0].get_text())


def t_group_after_delete():
    """A page goes: the choice spread over several pages keeps its other buttons, and the page
    can be duplicated. A link is added right after a field is removed."""
    d = fitz.open()
    for k in range(3):
        d.new_page()
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    for k in range(3):
        s.add_field(k, "radio", [60, 100, 72, 112], "Sesso")
        s.add_field(k, "text", [60, 140, 200, 160], f"T{k}")
    s.delete_page(1)
    ids = [x["id"] for x in s.fields() if x["kind"] == "radio"]
    kids = s.doc.xref_get_key(s._holder(ids[0]), "Kids")[1]
    ok("pagina eliminata: il gruppo resta", kids == "[%s]" % " ".join(f"{x} 0 R" for x in ids), kids)
    s.duplicate_page(0)
    ok("pagina eliminata: poi si duplica", len(s.fields()) == 6)
    for k in range(3):
        text = next(x for x in s.fields(k) if x["kind"] == "text")
        s.delete_field(k, text["id"])
        s.add_link(k, [200, 20, 300, 40], "a.it")
    ok("campo tolto e collegamento aggiunto", [len(s.links(k)) for k in range(3)] == [1, 1, 1])


def t_word_without_office():
    """The conversion of Calamo itself: numbers of the lists, header, notes, page breaks and looks of
    a Word file; nothing hidden from Excel, formulas without a result written as they are."""
    import docx
    import openpyxl
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    from docx.shared import Pt, RGBColor
    from engine import convert as C
    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = "Intestazione"
    d.sections[0].footer.paragraphs[0].text = "Fondo"
    for t in ("uno", "due"):
        d.add_paragraph(t, style="List Number")
    d.add_paragraph("punto", style="List Bullet")
    d.add_paragraph("tre", style="List Number")
    q = d.add_paragraph("prima")
    q.paragraph_format.element.get_or_add_pPr().append(parse_xml(f'<w:jc {nsdecls("w")} w:val="start"/>'))
    q.add_run().add_break(docx.enum.text.WD_BREAK.PAGE)
    r = q.add_run("dopo")
    r.font.size, r.font.color.rgb = Pt(20), RGBColor(200, 0, 0)
    q.add_run("nascosto").font.hidden = True
    path = P("elenchi.docx")
    d.save(path)
    media = P("elenchi")
    os.makedirs(media, exist_ok=True)
    out = C.html_to_pdf(C.docx_to_html(path, media), base=media)
    text = [p.get_text().split("\n") for p in out]
    ok("elenchi di Word con i loro numeri", len(out) == 2 and [x for x in text[0] if x] == ["Intestazione", "1. uno", "2. due", "• punto", "3. tre", "prima"], text)
    ok("interruzione di pagina in un paragrafo, niente testo nascosto", [x for x in text[1] if x] == ["dopo", "Fondo"], text)
    span = out[1].get_text("dict")["blocks"][0]["lines"][0]["spans"][0]
    ok("colore e dimensione di Word", span["size"] == 20 and span["color"] == 0xC80000, span)
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in (["A", "B", "C"], [1, 2, "=A2+B2"], ["segreta", 0, 0]):
        ws.append(row)
    ws.row_dimensions[3].hidden = ws.column_dimensions["B"].hidden = True
    path = P("nascoste.xlsx")
    wb.save(path)
    text = C.html_to_pdf(C.xlsx_to_html(path))[0].get_text().split()
    ok("celle nascoste di Excel, formula senza risultato", text == ["Sheet", "A", "C", "1", "=A2+B2"], text)


def t_stamps_on_the_page():
    """A long watermark is all on the page, large headers too, also on a page cut wider than its sheet."""
    d = fitz.open()
    d.new_page(width=300, height=400)
    d.new_page(width=300, height=400)
    d.xref_set_key(d[1].xref, "MediaBox", "[-20 -30 280 370]")
    d.xref_set_key(d[1].xref, "CropBox", "[10 20 270 390]")
    for size in (10, 40):
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        s.stamp_pages({"header": "Sopra", "footer": "Sotto", "size": size, "watermark": "RISERVATO PER USO INTERNO E NON DIVULGABILE"})
        for page in s.doc:
            seen = {w[4]: fitz.Rect(w[:4]) for w in page.get_text("words")}
            low = fitz.Rect(0, -size * 0.3, page.rect.width, page.rect.height + size * 0.3)
            ok(f"filigrana e margini nella pagina {page.number} ({size})", {"Sopra", "Sotto", "RISERVATO", "DIVULGABILE"} <= set(seen)
               and all(low.contains(r) for r in seen.values()) and seen["Sotto"].y1 > page.rect.height - 30, seen)


def t_square_picture():
    """A square picture stays square on its page (PyMuPDF stretches it to the box)."""
    from PIL import Image
    from engine import convert as C
    for w, h in ((200, 200), (300, 200), (200, 300)):
        Image.new("RGB", (w, h), "red").save(P("forma.png"))
        page = C.images_to_pdf([P("forma.png")])[0]
        r = fitz.Rect(page.get_image_info()[0]["bbox"])
        ok(f"immagine {w}x{h} con le sue proporzioni", abs(r.width / r.height - w / h) < 0.01 and page.rect.contains(r), r)


def t_crop_picture():
    """A cropped picture leaves the text under it out, keeps its colours, its side and its shape."""
    from PIL import Image
    img = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    img.paste((220, 0, 0, 255), (0, 0, 100, 50))
    img.save(P("ritaglio.png"))
    png = open(P("ritaglio.png"), "rb").read()
    for rot, turn in ((0, None), (90, None), (0, 0), (0, 90), (270, 0)):      # turn: a picture of the page itself
        s = Session()
        s.new_blank()
        page = s.doc[0]
        for y in range(40, 700, 14):
            page.insert_text((20, y), "testo sotto la figura " * 5, fontsize=11)
        page.set_rotation(rot)
        if turn is None:
            s.insert_picture(0, png, 100, 300, 200)
        else:                                                               # stretched too
            page.insert_image(fitz.Rect(100, 300, 300, 500) * page.derotation_matrix, stream=png, keep_proportion=False, rotate=turn)
        o = s.objects(0)[0]
        r = fitz.Rect(o["rect"])
        was = s.doc[0].get_pixmap(dpi=72)
        res = s.crop_picture(0, o["id"], (0, 0, 0.25, 0.25))
        want = fitz.Rect(r.x0, r.y0, r.x1 - r.width / 4, r.y1 - r.height / 4)
        got = fitz.Rect(next(x["rect"] for x in res["objects"] if x["id"] == res["id"]))
        ok(f"ritaglio al suo posto {rot} {turn}", max(abs(a - b) for a, b in zip(got, want)) < 1.5, (got, want))
        now = s.doc[0].get_pixmap(dpi=72)
        same = all(max(abs(u - v) for u, v in zip(was.pixel(int(want.x0 + want.width * i / 7), int(want.y0 + want.height * j / 7)),
                                                 now.pixel(int(want.x0 + want.width * i / 7), int(want.y0 + want.height * j / 7)))) < 60
                   for i in range(1, 7) for j in range(1, 7))
        ok(f"ritaglio uguale a prima {rot} {turn}", same)
        s.delete_object(0, "annot", res["id"])
        reds = s.doc[0].get_pixmap(dpi=72)
        ok(f"il testo sotto non è nel ritaglio {rot} {turn}", "testo sotto" in s.doc[0].get_text() and reds.color_count() < 400)


def t_bookmark_places():
    """Bookmarks and links keep where they arrive, whatever is done to the document: also those
    that go to a named place, to a web address or nowhere, on turned and cropped pages."""
    for rot, crop in ((0, False), (90, False), (180, True), (270, True)):
        d = fitz.open()
        for i in range(3):
            p = d.new_page()
            p.insert_text((60, 90), f"Pagina {i}")
            if crop:
                p.set_cropbox(fitz.Rect(20, 30, 560, 800))
            p.set_rotation(rot)
        pg = [d.page_xref(i) for i in range(3)]
        d.xref_set_key(d.pdf_catalog(), "Dests", f"<</cap1[{pg[1]} 0 R/XYZ 60 500 null]>>")
        rows = [("Diretto", f"/Dest[{pg[1]} 0 R/XYZ 60 500 null]"), ("Con nome", "/Dest/cap1"), ("Sito", "/A<</S/URI/URI(https://a.it)>>"),
                ("Parte", ""), ("Fine", f"/Dest[{pg[2]} 0 R/Fit]")]
        xs = [d.get_new_xref() for _ in range(6)]
        d.update_object(xs[0], f"<</Type/Outlines/First {xs[1]} 0 R/Last {xs[5]} 0 R/Count 5>>")
        for k, (t, x) in enumerate(rows):
            d.update_object(xs[k + 1], f"<</Title({t})/Parent {xs[0]} 0 R{x}" + (f"/Prev {xs[k]} 0 R" if k else "") + (f"/Next {xs[k + 2]} 0 R" if k < 4 else "") + ">>")
        d.xref_set_key(d.pdf_catalog(), "Outlines", f"{xs[0]} 0 R")
        s = Session()
        s.open_bytes(d.tobytes(), "segnalibri.pdf")

        def where():
            return [(b["title"], b["page"], (b.get("out") or {}).get("uri"), s.doc.xref_get_key(x, "A")[1].split("/XYZ ")[-1][:7])
                    for b, x in zip(s.bookmarks(), s.doc.get_outline_xrefs())]
        s.set_bookmarks(s.bookmarks())
        w = where()
        ok(f"segnalibri: posto {rot}", w[0][1:] == (1, None, "60 500 ") and w[1][1:] == (1, None, "60 500 "), w)
        ok(f"segnalibri: sito e titolo senza pagina {rot}", w[2][1:3] == (-1, "https://a.it") and w[3][1:3] == (-1, None) and w[4][1] == 2, w)
        s.add_note(1, 100, 100, "nota")
        s.undo()
        ok(f"segnalibri: come prima dopo annulla {rot}", where() == w, where())
        s.move_page(2, 0)
        ok(f"segnalibri: seguono la pagina {rot}", [(x[0], x[1], x[3]) for x in where()] == [(x[0], {-1: -1, 1: 2, 2: 0}[x[1]], x[3]) for x in w], where())
        r = s.add_link(0, [100, 200, 180, 220], uri="www.a.it")["links"]
        ok(f"collegamento dove lo si traccia {rot}", len(r) == 1 and max(abs(a - b) for a, b in zip(r[0]["rect"], (100, 200, 180, 220))) < 0.6, r)
        ok(f"collegamento alla sua stessa pagina {rot}", len(s.add_link(0, [100, 300, 180, 320], target_page=0)["links"]) == 2)
        s.save_signature("prova", fitz.Pixmap(fitz.csRGB, (0, 0, 60, 30), 0).tobytes("png"), clean=False)
        o = s.place_signature(0, "prova", 3, 3)["objects"]
        ok(f"firma dentro il foglio {rot}", all((s.doc[0].rect + (-1, -1, 1, 1)).contains(fitz.Rect(q["rect"])) for q in o), o)
        s.delete_signature("prova")


def t_sign_protected():
    """A PDF with a password is signed and stays protected; its signatures are checked on the
    file as it is; a sheet with units of its own gets the signature where it was drawn."""
    cert = signing.create_certificate("Anna Bianchi", "", "", "abcd1")
    cert = cert["path"] if isinstance(cert, dict) else cert
    for pw, unit in (("segreta", 1), (None, 2), ("segreta", 2)):
        d = fitz.open()
        p = d.new_page()
        p.set_cropbox(fitz.Rect(20, 40, 560, 800))
        p.set_rotation(90)
        if unit != 1:
            d.xref_set_key(p.xref, "UserUnit", str(unit))
        d.save(P("dafirmare.pdf"), **(dict(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=pw, owner_pw="p") if pw else {}))
        for change in (False, True):
            s = Session()
            s.open(P("dafirmare.pdf"), pw)
            if change:
                s.add_note(0, 30, 30, "nota")
            s.sign_digital(P("firmato-pw.pdf"), cert, "abcd1", 0, [100, 200, 300, 260])
            t = Session()
            t.open(P("firmato-pw.pdf"), pw)
            v = t.verify_signatures()["signatures"]
            w = next(t.doc[0].widgets())
            r = fitz.Rect(w.rect) * t.doc[0].rotation_matrix
            ok(f"firma valida {pw} {unit} {change}", len(v) == 1 and v[0]["intact"] and v[0]["whole"], v)
            ok(f"resta protetto {pw} {unit} {change}", bool(fitz.open(P("firmato-pw.pdf")).needs_pass) == bool(pw))
            ok(f"firma al suo posto {pw} {unit} {change}", max(abs(a - b) for a, b in zip(r, (100, 200, 300, 260))) < 2.5, r)


def t_new_text_in_the_page():
    """New text goes to a new line before the edge of the page and never ends outside it."""
    long = "Una frase lunga che arriva fino in fondo alla riga e continua ancora"
    for rot in (0, 90):
        for x, y, text in ((400, 100, long), (590, 300, "Firma"), (300, 835, "Mario Rossi"), (580, 300, "abcdefghi" * 20), (570, 500, "  rientrato")):
            s = Session()
            s.new_blank()
            s.doc[0].set_rotation(rot)
            s.add_text(0, x, y, text, {"family": "Arial", "size": 14})
            page = s.doc[0]
            chars = [(c["c"], fitz.Rect(c["bbox"]) * page.rotation_matrix) for b in page.get_text("rawdict", clip=fitz.INFINITE_RECT())["blocks"]
                     for l in b.get("lines", []) for sp in l["spans"] for c in sp["chars"] if c["c"].strip()]
            ok(f"testo nuovo dentro la pagina {rot} {text[:9]}", "".join(c for c, _ in chars) == "".join(text.split())
               and all((page.rect + (-1, -1, 1, 1)).contains(r) for _, r in chars), chars[-1:])
    for align, side in (("center", 0.5), ("right", 1), (None, 0)):
        s = Session()
        s.new_blank()
        s.add_text(0, 100, 100, "Una riga lunga\ncorta", {"size": 14, "align": align})
        a, b = (s.doc[0].search_for(t)[0] for t in ("Una riga lunga", "corta"))
        ok(f"testo nuovo allineato {align}", abs(a.x0 + a.width * side - b.x0 - b.width * side) < 1.5 and abs(a.x0 - 100) < 2, (a, b))
    for rot, x, y, style in ((0, 540, 830, {}), (90, 780, 585, {}), (0, 540, 830, {"size": 60})):       # a page number that grows
        d = fitz.open()
        page = d.new_page()
        page.set_rotation(rot)
        page.insert_text(fitz.Point(x, y) * page.derotation_matrix, "Pag. 1", fontsize=11, rotate=rot)
        s = Session()
        s.open_bytes(d.tobytes(), "a")
        text = "Pag. 1" if style else "Pagina 1 di 20, " + long
        s.edit_block(0, s.blocks(0)["blocks"][0]["bbox"], text, style)
        b = s.blocks(0)["blocks"]
        ok(f"testo cresciuto dentro la pagina {rot} {style}", len(b) == 1 and " ".join(b[0]["text"].split()) == text
           and (s.doc[0].rect + (0, -2, 0, 2)).contains(fitz.Rect(b[0]["bbox"])), b)
    for x, y in ((590, 300), (300, 838)):
        s = Session()
        s.new_blank()
        s.add_hand(0, x, y, "Firma Mario Rossi", 24)
        r = [fitz.Rect(l["bbox"]) for l in s.ink[0]]
        ok("scritta a mano dentro la pagina", r and all(s.doc[0].rect.contains(b) and b.width > 15 for b in r), r)


def t_translated_copy():
    """A longer translation stays in its place, off the text under it; long texts go to the services
    in pieces, and a warning of the service is no translation."""
    from engine import extras as EX
    d = fitz.open()
    p = d.new_page()
    for top in (100, 160, 220):
        for k in range(4):
            p.insert_text((60, top + 13 * k), " ".join(["parole", "della", "riga", str(top + k), "del", "paragrafo"] * 3), fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    done = s.translate_into("de", lambda texts, _: [re.sub(r"[a-z]+", lambda m: m.group() + "en", t) for t in texts])
    words = [w for w in s.doc[0].get_text("words")]
    over = [(a[4], b[4]) for k, a in enumerate(words) for b in words[k + 1:]
            if min(a[2], b[2]) - max(a[0], b[0]) > 2 and min(a[3], b[3]) - max(a[1], b[1]) > 5]
    ok("traduzione più lunga: nel suo posto", done == (3, 0) and not over and len(words) == 216, (done, len(words), over[:3]))

    asked = []

    def service(text, target):
        asked.append(len(text.encode("utf-8")))
        return text.upper()
    long = "Però la città è più bella. " * 60 + "Fine"
    ok("traduzione: testi lunghi a pezzi", EX._in_pieces(service, long, "en", 480) == long.upper() and max(asked) <= 480 and len(asked) > 3, asked)
    was = urllib.request.urlopen
    urllib.request.urlopen = lambda *a, **k: io.BytesIO(json.dumps({"responseStatus": "429", "responseDetails": "LIMIT",
                                                                     "responseData": {"translatedText": "MYMEMORY WARNING"}}).encode())
    try:
        said = EX._mymemory("ciao", "en")
    except OSError:
        said = None
    finally:
        urllib.request.urlopen = was
    ok("traduzione: un avviso del servizio non è una traduzione", said is None, said)


def t_same_picture_twice():
    """Two pictures that look the same on a page (a logo above and below), written once or twice in
    the file, also cut by a shape: what is done to one is not done to the other, and none is lost."""
    from PIL import Image as Im
    buf = io.BytesIO()
    im = Im.new("RGB", (60, 40), (40, 120, 200))
    im.paste((255, 220, 0), (5, 5, 25, 20))
    im.save(buf, "PNG")
    tops = lambda s: sorted((round(o["rect"][0]), round(o["rect"][1])) for o in s.objects(0) if o["src"] == "image")       # noqa: E731
    for how in ("una nel file", "due nel file", "ritagliate"):
        d = fitz.open()
        p = d.new_page()
        for y in (100, 300):
            x = p.insert_image(fitz.Rect(100, y, 175, y + 50), stream=buf.getvalue())
            if how == "ritagliate":
                c = p.get_contents()[-1]
                d.update_stream(c, d.xref_stream(c).replace(b"cm", b"cm\n0 0 m 1 0 l .5 1 l h W n", 1))
        if how == "due nel file":
            y = d.get_new_xref()
            d.update_object(y, d.xref_object(x))
            d.update_stream(y, d.xref_stream(x))
            d.xref_set_key(int(d.xref_get_key(p.xref, "Resources")[1].split()[0]), "XObject/fzImg1", f"{y} 0 R")
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        first, low = sorted(s.objects(0), key=lambda o: o["rect"][1])
        ok(f"immagini uguali, {how}: due oggetti", first["id"] != low["id"], (first["id"], low["id"]))
        s.delete_object(0, "image", low["id"])
        ok(f"immagini uguali, {how}: elimina quella scelta", tops(s) == [(100, 100)], tops(s))
        s.undo()
        look = lambda s: s.doc[0].get_pixmap(clip=(100, 100, 175, 150)).samples                  # noqa: E731,B023
        was = look(s)
        low = next(o for o in s.objects(0) if o["rect"][1] > 200)
        s.move_object(0, "image", low["id"], [200, 300, 275, 350])
        s.arrange(0, [{"kind": "obj", "src": "image", "id": o["id"], "rect": o["rect"], "dx": 0, "dy": 50} for o in s.objects(0) if o["rect"][1] > 200])
        ok(f"immagini uguali, {how}: sposta quella scelta, due volte", tops(s) == [(100, 100), (200, 350)] and look(s) == was, tops(s))


def t_folder_gone():
    """The folder to save in is no longer there, or the file is open elsewhere: said in Italian, by its name."""
    from engine import convert, storage
    s = Session()
    s.new_blank()
    there = P(os.path.join("non c'e'", "x.pdf"))
    with open(P("nota.txt"), "w") as f:
        f.write("ciao")
    for what, fn in (("salva", lambda: s.save(there)), ("proteggi", lambda: s.save_protected(there, "abc")),
                     ("converti", lambda: convert.to_pdf(P("nota.txt"), there))):
        try:
            fn()
            said = "niente"
        except Exception as e:
            said = storage.friendly(e)
        ok(f"cartella che non c'è più: {what}", said.startswith("La cartella") and "FzError" not in said, said)
    busy = type("FzErrorSystem", (RuntimeError,), {})("code=2: cannot open file 'C:\\\\x\\\\conto.pdf': Permission denied")
    ok("file aperto altrove", "aperto in un altro programma" in storage.friendly(busy) and "conto.pdf" in storage.friendly(busy), storage.friendly(busy))


def t_long_password():
    s = Session()
    s.new_blank()
    try:
        s.save_protected(P("lunga.pdf"), "a" * 41)
        said = ""
    except RuntimeError as e:
        said = str(e)
    ok("password troppo lunga: si dice", "40 caratteri" in said, said)


def t_text_and_links():
    """Markdown as it is meant to look; tabs and page ends of a text; links and pictures of a web page."""
    from PIL import Image
    from engine import convert as C

    def words(page):
        return " ".join(page.get_text().replace("\ufb01", "fi").split())

    md = """# Titolo

Testo **grassetto**, *corsivo*, `x*y*z` e nome_file_uno
[sito](https://a.it/b_c_d) 2 * 3 * 4

| A | B |
|:--|--:|
| 1 | a\\|b |

3. tre
4. quattro
   - sotto

```
codice <b>
```

> detto

![logo ditta](manca.png)
"""
    out = C.html_to_pdf(C.text_to_html(md, True), base=WORK)
    want = "Titolo Testo grassetto, corsivo, x*y*z e nome_file_uno sito 2 * 3 * 4 A B 1 a|b 3. tre 4. quattro • sotto codice <b> detto logo ditta"
    ok("Markdown", words(out[0]) == want, words(out[0]))
    ok("collegamento di Markdown", [k["uri"] for k in out[0].get_links()] == ["https://a.it/b_c_d"], out[0].get_links())
    fonts = {w["text"].strip(): w["font"] for b in out[0].get_text("dict")["blocks"] for l in b.get("lines", []) for w in l["spans"]}
    ok("grassetto e corsivo di Markdown", "Bold" in fonts["grassetto"] and re.search("Oblique|Italic", fonts["corsivo"]), fonts)
    out = C.html_to_pdf(C.text_to_html("a\tb\nccccccc\td\x0cdue\n"))
    x = {w[4]: round(w[0]) for w in out[0].get_text("words")}
    ok("tabulazioni e pagine di un testo", len(out) == 2 and words(out[1]) == "due" and x["b"] == x["d"], x)
    Image.new("RGB", (60, 40), "red").save(P("una foto.webp"))
    many = "parola " * 6000
    page = f'<img src="una%20foto.webp"><img src="http://x.it/y.png" alt="logo"><table><tr><td>{many}<a href="https://a.it/?x=1&amp;y=2">nella tabella</a></td></tr></table>'
    out = C.html_to_pdf(page, base=WORK)
    links = [(k["uri"], p.get_textbox(k["from"]).strip()) for p in out for k in p.get_links()]
    ok("collegamenti di una pagina web", " ".join(t for _, t in links) == "nella tabella" and {u for u, _ in links} == {"https://a.it/?x=1&y=2"}, links)
    ok("immagini di una pagina web", len(out[0].get_image_info()) == 1 and "logo" in out[0].get_text() and "[image]" not in out[0].get_text())
    ok("righe dentro una cella", "<td>a<br>b</td>" in C.csv_to_html(_csv('x;y\n"a\nb";c\n')))


def t_copies_stay_locked():
    """A lighter copy, some pages, the parts of a protected document ask for its password too."""
    from engine import files
    s = Session()
    s.new_blank()
    s.insert_blank(0)
    s.save_protected(P("segreto.pdf"), "abc")
    s = Session()
    s.open(P("segreto.pdf"), "abc")
    s.save_optimized(P("segreto1.pdf"))
    s.extract_pages("1", P("segreto2.pdf"))
    parts = files.split(("segreto", s.doc.tobytes()), "segreto", WORK, "single", None, s._crypt())["files"]
    got = []
    for path in [P("segreto1.pdf"), P("segreto2.pdf"), *parts]:
        d = fitz.open(path)
        got.append(bool(d.needs_pass and d.authenticate("abc") and len(d)))
    ok("copie di un PDF protetto: protette", got == [True] * 4, got)
    s = Session()
    s.new_blank()
    for k, t in enumerate(("cf rssmra80a01h501u", "RSS MRA 80A01 H501 U", "tel 335 12 34 567", "06 12 34 56 78", "ore 08.30 09.15 10.00 del 01.02.2026")):
        s.doc[0].insert_text((60, 100 + 40 * k), t)
    got = [h["text"] for h in s.find_sensitive(["cf", "phone"])]
    ok("dati sensibili: come si scrivono a mano", got == ["rssmra80a01h501u", "RSS MRA 80A01 H501 U", "335 12 34 567", "06 12 34 56 78"], got)


def t_pdfa_hidden():
    """In a PDF/A what was hidden does not come to light, and every link and field is to be printed.
    The hour of a document is the one of the clock here."""
    import time
    s = Session()
    s.new_blank()
    page = s.doc[0]
    a = page.add_rect_annot(fitz.Rect(60, 200, 200, 260))
    a.set_flags(fitz.PDF_ANNOT_IS_HIDDEN)
    b = page.add_highlight_annot(fitz.Rect(60, 300, 200, 320))
    b.set_flags(0)
    s.add_link(0, [60, 90, 120, 104], 'https://a.it/x"y')
    ok("PDF/A: si dice cosa non si stampa", any("3 non stampabili" in i["detail"] for i in s.preflight()["items"]))
    done = s.save_pdfa(P("nascosti.pdf"))
    d = fitz.open(P("nascosti.pdf"))
    got = {d.xref_get_key(x, "Subtype")[1]: d.xref_get_key(x, "F")[1] for x, *_ in d[0].annot_xrefs()}
    ok("PDF/A: niente di nascosto, tutto stampabile", done["ok"] and got == {"/Highlight": "4", "/Link": "4"}, got)
    s.export_html(P("virgolette.html"))
    with open(P("virgolette.html"), encoding="utf-8") as f:
        ok("indirizzo con virgolette nella pagina web", 'x&quot;y"' in f.read())
    s.doc.set_metadata({"creationDate": "D:20260701110000+00'00'", "modDate": "D:20260701110000"})
    here = time.strftime("%d/%m/%Y %H:%M", time.localtime(1782903600))
    p = s.properties()
    ok("ora locale nelle proprietà", (p["created"], p["modified"]) == (here, "01/07/2026 11:00"), (p["created"], p["modified"], here))


def t_reading_left_right():
    """What a scan says right stays as written: amounts, dots, lists, short names, apostrophes.
    The usual misreadings are still put right."""
    from engine import ocr as O
    from engine.lexicon import LEXICON
    good = [
        "Totale 1210,50 €", "IVA 1112,30", "n. 1012.50", "pagine 10, 11, 12", "Art. 3.2.10 del contratto",
        "il 12.11.2024 alle 9", "12-11-2024", "l'11 marzo", "dell'8 marzo", "l'80% dei casi", "gli anni '90",
        "mezz'ora di pausa", "senz'altro sì", "trent'anni fa", "nient'altro", "dev'essere", "neanch'io", "sott'acqua",
        "S.p.A., con sede in Milano", "libri, penne, ecc.; e altro", "disse 'ciao' a tutti", "un po' di pane",
        "D'Angelo Mario", "c'è l'uomo dell'anno", "tel. 02.12.34.56", "192.168.10.12", "ore 12:30",
        "www.sito.it/pagina", "mario.rossi@posta.it", "(vedi nota 3)", "A4 e B5", "CO2 e H2O", "3x4 m", "1° piano",
        "Mario & Figli S.r.l.", "p.es. questo", "euro 1.234,56", "IT60X0542811101000000123456", "RSSMRA80A01H501U",
        "via Roma, 12/B", "Windows 11", "2a rata", "COVID19", "G8", "C5", "iPhone", "30/06/2025", "2/3 dei voti",
        "ab. 5 int. 12", "a.C. 1.200", "19, 20 e 21", "5/7", "3-4 giorni", "dalle 8 alle 10", "lunedi' 5",
        "citta' di Roma", "perche' no?", "Allegato 1, 2, 3", "lotto 12, 10, 25", "quell'altro", "che c'entra",
        "dà l'idea", "all'IVA", "n° 12", "TV 4K", "SOS", "IBAN", "ISBN 88-12-34567", "B2B", "l'1%", "A1", "MP3",
        "Fa freddo...", "la 5B", "5l di latte", "12b", "10s", "500g", "via Po 123/B", "scala B12", "S1", "ok", "1.2.3",
        "12-3-25", "sig.ra", "P.IVA 01234567890", "C.F. RSSMRA80A01H501U", "Rag. D'Amico", "si', certo", "6,5 kg",
        "Fatt. n. 12/2025", "12/2025 e 1/2026", "15.30 - 18.30"]
    noise = {
        "'Gil ha detto": "Gil ha detto", "12/05/2O2S": "12/05/2025", "1S.2O0,00": "15.200,00", "12:3O": "12:30",
        "l5/O3": "15/03", "(27 ( 12 , 2025)": "(27/12/2025)", "Gil , domani": "Gil, domani", "( GET": "(GET",
        "l ' utente": "l'utente", "27 ( 12 , 2025": "27/12/2025", "1812 , 2025": "18/12/2025", "I'utente": "l'utente",
        "05 / 01": "05/01", "2O24": "2024", "Firmat0": "Firmato", "da+i": "dati", "27 / 12 I 25": "27/12/25",
        "po ' di": "po' di"}

    def read(t):
        t = O.tidy(" ".join(O.fix_letters(O.fix_numbers(w)) for w in t.split()))
        return LEXICON.correct_text(t, None)[0]
    wrong = [(t, read(t)) for t in good if read(t) != t]
    ok("lettura: il testo giusto resta com'è", not wrong, wrong)
    wrong = [(t, read(t)) for t, w in noise.items() if read(t) != w]
    ok("lettura: i segni letti male si correggono", not wrong, wrong)
    wrong = [(w, LEXICON.correct(w)) for w in """Bolzano Pesaro Pescara Mantova Sassari Forlì aliquota quietanza geometra mappale voltura rateale fattura IBAN ISBN INPS avv int artt""".split() if LEXICON.correct(w)]
    ok("lettura: città, sigle e parole d'ufficio sono parole", not wrong, wrong)
    ok("lettura: una parola letta male si corregge", LEXICON.correct("fattvra") == "fattura", LEXICON.correct("fattvra"))


def t_small_label_big_value():
    """A small label and its bigger value stand on one line: the label is read first, wherever
    on the page the line falls."""
    from engine import layout
    wrong = []
    for k in range(5):
        d = fitz.open()
        page = d.new_page()
        for n in range(6):
            page.insert_text((60, 100 + k * 0.9 + n * 37), f"Nome{n}:", fontname="tiro", fontsize=9)
        for n in range(6):
            page.insert_text((200, 100 + k * 0.9 + n * 37), f"Mario{n}", fontname="hebo", fontsize=11 + k * 2)
        s = Session()
        s.open_bytes(d.tobytes(), "etichette.pdf")
        want = [w for n in range(6) for w in (f"Nome{n}:", f"Mario{n}")]
        items = layout.page_items(s, 0)[0]
        for got in (["".join(z["text"] for l in it["block"]["lines"] for z in l["spans"]).strip() for it in items],
                    [o["text"] for o in s.reading_order(0)]):
            if " ".join(got).split() != want:
                wrong.append(got)
    ok("etichetta piccola e valore grande: nell'ordine giusto", not wrong, wrong[:1])


def t_word_full_pages():
    """Pages full to the edge stay as many in Word (no empty page between them), a cover does not
    decide the margins of the others, and the lines of a cell ended by hand stay lines."""
    import docx
    import openpyxl
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((220, 260), "RELAZIONE", fontsize=30)
    for n in range(2):
        page = d.new_page()
        for k in range(65):
            page.insert_text((30, 40 + k * 12), f"Pagina {n} riga {k} " + "parole della riga " * 5, fontsize=10)
    page = d.new_page(-1, 842, 595)
    xs, ys = (50, 200, 350), (80, 150, 220)
    for x in xs:
        page.draw_line((x, 80), (x, 220))
    for y in ys:
        page.draw_line((50, y), (350, y))
    for r in range(2):
        for x, lines in ((55, ["Lavori di manu-", "tenzione"]), (205, ["Mario Rossi", "Via Roma 12", "20100 Milano"])):
            for k, t in enumerate(lines):
                page.insert_text((x, ys[r] + 15 + k * 13), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "piene.pdf")
    export.to_docx(s, P("piene.docx"))
    w = docx.Document(P("piene.docx"))
    ok("Word: nessun paragrafo in più tra le pagine", all(q.text.strip() or q.paragraph_format.line_spacing is not None
                                                        and q.paragraph_format.line_spacing < 13 * 12700 for q in w.paragraphs))
    ok("Word: una pagina nuova per ogni pagina", sum(bool(q.paragraph_format.page_break_before) for q in w.paragraphs) == 2 and len(w.sections) == 2)
    ok("Word: la copertina non decide i margini", w.sections[0].top_margin.pt < 40 and w.sections[0].left_margin.pt < 40, w.sections[0].top_margin.pt)
    want = ["Lavori di manutenzione", "Mario Rossi\nVia Roma 12\n20100 Milano"]
    ok("Word: le righe di una cella", [c.text for c in w.tables[0].rows[0].cells] == want, [c.text for c in w.tables[0].rows[0].cells])
    export.to_xlsx(s, P("piene.xlsx"))
    row = [c.value for c in openpyxl.load_workbook(P("piene.xlsx")).worksheets[-1][1]]
    ok("Excel: le righe di una cella", row == want, row)


def t_nothing_to_read():
    """A page of digital text has nothing for the OCR: it is not read. One with a picture, a
    signature or letters drawn as shapes is."""
    from engine import ocr as O
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 80), "Solo testo digitale")
    page.draw_rect((50, 60, 300, 100))
    ok("lettura: solo testo digitale, niente da leggere", O.prepare_page(page) is None and O.read_page(None, None) == [])
    ok("lettura: ma se chiesto si legge", O.prepare_page(page, True) is not None)
    for what in ("firma", "immagine", "commento"):
        page = d.new_page()
        page.insert_text((60, 80), "Testo")
        if what == "firma":
            page.draw_polyline([(100, 300), (140, 280), (150, 310)])
        elif what == "immagine":
            page.insert_image((100, 200, 200, 300), pixmap=fitz.Pixmap(fitz.csGRAY, (0, 0, 20, 20), False))
        else:
            page.add_ink_annot([[(100, 300), (140, 280), (150, 310)]])
        ok(f"lettura: {what} da leggere", O.prepare_page(page) is not None)


def t_word_invoice():
    """The top of an invoice in Word: who writes, to whom and the number are not mixed, the rows of
    the page stay rows, what reaches the margin does not wrap, a dot drawn before an item is a bullet."""
    import docx
    from engine import export
    d = fitz.open()
    page = d.new_page()

    def write(x, y, text, size=10, font="helv"):
        page.insert_text((x, y), text, fontsize=size, fontname=font)
    write(50, 70, "Idraulica Rossi srl", 18, "hebo")
    write(400, 60, "Fattura n. 12/2025", 11)
    write(400, 75, "del 03/02/2025", 11)
    for k, t in enumerate(["Via Roma 12", "20100 Milano", "P.IVA 01234567890"]):
        write(50, 90 + k * 13, t)
    for k, t in enumerate(["Spett.le", "Condominio Aurora", "Via Verdi 8", "20131 Milano"]):
        write(350, 120 + k * 13, t)
    write(50, 230, "Totale imponibile"), write(300, 230, "1.000,00"), write(450, 230, "EUR")
    write(50, 245, "IVA 22%"), write(300, 245, "220,00"), write(450, 245, "EUR")
    page.draw_circle((60, 297), 1.8, fill=(0, 0, 0), color=None)
    write(70, 300, "Sostituzione della pompa")
    write(50, 780, "Pagina 1 di 1"), write(480, 780, "www.rossi.it")
    s = Session()
    s.open_bytes(d.tobytes(), "fattura.pdf")
    export.to_docx(s, P("fattura.docx"))
    w = docx.Document(P("fattura.docx"))
    top = [[[q.text for q in c.paragraphs if q.text.strip()] for c in t.rows[0].cells] for t in w.tables]
    ok("Word: chi scrive e a chi, uno accanto all'altro", [[c for c in t if c] for t in top] == [
        [["Idraulica Rossi srl"], ["Fattura n. 12/2025", "del 03/02/2025"]],
        [["Via Roma 12", "20100 Milano", "P.IVA 01234567890"], ["Spett.le", "Condominio Aurora", "Via Verdi 8", "20131 Milano"]]], top)
    got = [q.text for q in w.paragraphs if q.text.strip()]
    want = ["Totale imponibile\t1.000,00\tEUR", "IVA 22%\t220,00\tEUR",
            "•\tSostituzione della pompa", "Pagina 1 di 1\twww.rossi.it"]
    ok("Word: l'inizio di una fattura", got == want, got)
    last = [q for q in w.paragraphs if "www.rossi.it" in q.text][-1].paragraph_format.tab_stops
    ok("Word: fino al margine, allineato a destra", last[0].alignment == 2, last[0].alignment)
    apart = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("fattura: ogni parte si prende da sola", "Spett.le\nCondominio Aurora\nVia Verdi 8\n20131 Milano" in apart
       and "Via Roma 12\n20100 Milano\nP.IVA 01234567890" in apart, apart)
    told = [o["text"] for o in s.reading_order(0)]
    ok("voce: l'inizio di una fattura", told[0] == "Idraulica Rossi srl" and "Spett.le Condominio Aurora Via Verdi 8 20131 Milano" in told, told)


def t_excel_bank_statement():
    """A table without lines in Excel: amounts lined up on the right stay in one column, however
    long they are, and a title over it does not join its columns."""
    import openpyxl
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((50, 50), "Estratto conto di gennaio, valori in euro come da contratto numero 12", fontsize=12)
    want = [["Data", "Causale", "Dare", "Avere", "Saldo"], ["02/01/2025", "Bonifico da Rossi", None, 1250000, 1250300],
            ["03/01/2025", "POS", 5, None, 1250295], ["10/01/2025", "Addebito Enel", 84.2, None, 9.8], [None, None, None, 7, 16.8]]
    for r, row in enumerate(want):
        for x, v in zip((50, 120, 360, 450, 540), row):
            t = v if isinstance(v, str) else "" if v is None else f"{v:,.2f}".translate(str.maketrans(",.", ".,"))
            page.insert_text((x - (fitz.get_text_length(t, fontsize=10) if x > 200 else 0), 90 + r * 16), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "conto.pdf")
    export.to_xlsx(s, P("conto.xlsx"))
    got = [[c.value for c in r] for r in openpyxl.load_workbook(P("conto.xlsx")).worksheets[0].iter_rows(min_row=2)]
    ok("Excel: tabella senza righe, ogni importo nella sua colonna", got == want, got)


def t_page_with_its_own_scale():
    """A page printed by a recent Chrome or Edge begins with a scale that is never taken back: what
    is edited, added or stamped on it goes where it is seen, as large as it is."""
    def printed():
        d = fitz.open()
        page = d.new_page()
        for k in range(4):
            page.insert_text((60, 100 + k * 40), f"Paragrafo numero {k} del foglio stampato", fontsize=11)
        old = page.read_contents()
        x = d.get_new_xref()
        d.update_object(x, "<<>>")
        d.update_stream(x, b".24 0 0 -.24 0 842 cm\nq\n4.1666667 0 0 -4.1666667 0 3508.3333 cm\n" + old + b"\nQ\n")
        page.set_contents(x)
        s = Session()
        s.open_bytes(d.tobytes(), "stampato.pdf")
        return s

    def words(s, w):
        return [(round(q[0]), round(q[3] - q[1])) for q in s.doc[0].get_text("words") if q[4] == w]
    s = printed()
    b = s.blocks(0)["blocks"][1]
    s.edit_block(0, b["id"], b["text"].replace("numero", "Zeta"))
    got = words(s, "Zeta")
    ok("pagina di un browser: testo cambiato al suo posto", len(got) == 1 and got[0][0] > 90 and got[0][1] > 9, got)
    d = fitz.open()                             # "1" and "1" drawn closer, as browsers do
    page = d.new_page()
    font, x = fitz.Font("helv"), 60
    for n, w in enumerate(["conto", "IT60X0542811101000011111", "intestato"]):
        for i, c in enumerate(w):
            page.insert_text((x, 100), c, fontsize=10)
            x += font.text_length(c, 10) - (0.74 if w[i:i + 2] == "11" else 0)
        x += 2.8
    s = Session()
    s.open_bytes(d.tobytes(), "stretto.pdf")
    was = [round(q[0]) for q in s.doc[0].get_text("words")]
    s.move_block(0, s.blocks(0)["blocks"][0]["bbox"], 0, 200)
    got = [(q[4], round(q[0])) for q in s.doc[0].get_text("words")]
    ok("parole con lettere accostate: spostate restano parole", [q[0] for q in got] == ["conto", "IT60X0542811101000011111", "intestato"]
       and all(abs(a - q[1]) < 2 for a, q in zip(was, got)), got)
    d = fitz.open()
    page = d.new_page()
    for k, t in enumerate(["Via Roma 12", "20100 Milano", "335 1234567", "mario@posta.it"]):
        page.insert_text((60, 100 + k * 13), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "indirizzo.pdf")
    b = s.blocks(0)["blocks"][0]
    ok("indirizzo: ogni riga è una riga", b["text"] == "Via Roma 12\n20100 Milano\n335 1234567\nmario@posta.it", b["text"])
    s = printed()
    s.add_text(0, 100, 600, "Aggiunta", {"size": 12})
    got = words(s, "Aggiunta")
    ok("pagina di un browser: testo aggiunto al suo posto", len(got) == 1 and abs(got[0][0] - 100) < 3 and got[0][1] > 9, got)


def t_rows_over_totals():
    """The table of an invoice, its totals in cells joined side by side: a row is added and taken
    away as in any other. Cells joined one over the other are still refused."""
    def invoice(tall=False):
        d = fitz.open()
        page = d.new_page()
        xs, ys = (50, 250, 330, 420), (100, 125, 150, 175, 200)
        for y in ys:
            page.draw_line((50 if y != 150 or not tall else 250, y), (420, y))
        for x in xs:
            page.draw_line((x, 100), (x, 200 if x in (50, 330, 420) else 175))
        for r, row in enumerate([("Descrizione", "Q.", "Totale"), ("Pompa", "1", "450,00"), ("Tubo", "12", "42,00")]):
            for x, t in zip(xs, row):
                page.insert_text((x + 5, ys[r] + 16), t, fontsize=10)
        page.insert_text((255, 191), "Imponibile", fontsize=10)
        page.insert_text((335, 191), "492,00", fontsize=10)
        page.insert_text((50, 240), "Pagamento a trenta giorni", fontsize=10)
        s = Session()
        s.open_bytes(d.tobytes(), "totali.pdf")
        return s
    at = lambda s, w: round(next(q[1] for q in s.doc[0].get_text("words") if q[4] == w))
    s = invoice()
    was = {w: at(s, w) for w in ("Tubo", "Imponibile", "Pagamento")}
    s.table_row(0, 0, 1, "add")
    ok("riga aggiunta sopra i totali", all(abs(at(s, w) - was[w] - 25) < 4 for w in was) and len(s.tables(0)[0].get("rows", [])) in (0, 5), {w: at(s, w) - was[w] for w in was})
    cells = [[c for c in r if c] for r in s._find_tables(0)[0]["rows"]]
    ok("e la tabella ha ancora i totali uniti", [len(r) for r in cells] == [3, 3, 3, 3, 2], [len(r) for r in cells])
    s = invoice()
    s.table_row(0, 0, 2, "delete")
    ok("riga tolta sopra i totali", "Tubo" not in s.doc[0].get_text() and abs(at(s, "Imponibile") - was["Imponibile"] + 25) < 4, at(s, "Imponibile"))
    s = invoice(True)
    try:
        s.table_row(0, 0, 1, "add")
        ok("celle unite una sopra l'altra: rifiutata", False)
    except RuntimeError as e:
        ok("celle unite una sopra l'altra: rifiutata", "unite" in str(e), e)


def t_word_running_heads():
    """What is written on every page becomes the head and the foot of the pages in Word, with a
    number that counts by itself; the cover has none; the first line of a paragraph stays set in."""
    import docx
    from engine import export
    d = fitz.open()
    for k in range(5):
        page = d.new_page(width=595, height=842 if k < 4 else 700)
        if k and k < 4:
            page.insert_text((60, 40), "Relazione annuale", fontsize=9)
            page.insert_text((270, 815), f"Pagina {k + 10} di 13", fontsize=9)
            page.draw_line((60, 46), (535, 46), width=0.7)
        page.insert_textbox((60, 100, 535, 400), f"Capitolo {k}. " + "Le parole di questo capitolo vanno avanti per molte righe. " * 8, fontsize=11, align=3)
        page.insert_text((82, 500), "La prima riga di questo paragrafo comincia un poco dentro, come nei libri", fontsize=11)
        page.insert_text((60, 515), "e la seconda torna al margine della pagina.", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "relazione.pdf")
    path = P("relazione.docx")
    export.to_docx(s, path)
    w = docx.Document(path)
    a, b = w.sections[0], w.sections[1]
    text = lambda part: "".join(q.text for q in part.paragraphs).strip()
    ok("Word: intestazione della pagina", text(a.header) == "Relazione annuale" and a.different_first_page_header_footer and text(a.first_page_header) == "", text(a.header))
    ok("e la riga sotto", "w:pBdr" in a.header._element.xml)
    ok("numero di pagina che conta da solo", " PAGE " in a.footer._element.xml and 'w:start="10"' in a._sectPr.xml and "di 13" in text(a.footer), text(a.footer))
    ok("niente di questo nel testo", not any("Relazione" in q.text or "di 13" in q.text for q in w.paragraphs))
    ok("la sezione dopo non le ha", len(w.sections) == 2 and text(b.header) == text(b.footer) == "" and not b.different_first_page_header_footer and "pgNumType" not in b._sectPr.xml)
    ok("prima riga rientrata", [round(q.paragraph_format.first_line_indent.pt) for q in w.paragraphs if q.text.startswith("La prima riga")] == [22] * 5,
       [q.text[:60] for q in w.paragraphs])


def t_word_columns_of_a_report():
    """A justified column with wide spaces is read word after word, its sentence goes on in the next
    column, the rows of a table without inner lines keep their cells, an index its numbers."""
    import docx
    from engine import export
    d = fitz.open()
    page = d.new_page()
    font = fitz.Font("helv")
    rows = ["Il ponte attraversa il fiume Basento con", "progressivo scalzamento dovuto", "muratura di pietra bianca, e le tre pile", "poggiano su plinti larghi e profondi di"]
    for x0, first in ((50, 0), (320, 1)):
        tw = fitz.TextWriter(page.rect)
        for r, row in enumerate(rows if not first else ["calcestruzzo non armato, come negli anni", *rows[1:3], "fino alla riva."]):
            words = row.split()
            wide = sum(font.text_length(w, 10) for w in words)
            step = (200 - wide) / (len(words) - 1) if row != "fino alla riva." else 3
            x = x0
            for w in words:
                tw.append((x, 700 + r * 13 if not first else 100 + r * 13), w, font, 10)
                x += font.text_length(w, 10) + step
        tw.write_text(page)
    page.insert_text((50, 60), "1. Premessa " + "." * 60 + " 12", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "colonne.pdf")
    export.to_docx(s, P("colonne.docx"))
    w = [q.text for q in docx.Document(P("colonne.docx")).paragraphs]
    ok("Word: la frase va avanti nella colonna dopo", any("con progressivo scalzamento dovuto muratura" in q and "profondi di calcestruzzo non armato" in q for q in w), w)
    ok("indice con il numero al margine", "1. Premessa\t12" in w, w)
    s.export_text(P("colonne.txt"))
    ok("testo: la riga larga resta una riga", open(P("colonne.txt"), encoding="utf-8").read().count("progressivo scalzamento dovuto") == 2)
    ok("lettura: le parole in ordine", sum("con progressivo scalzamento dovuto muratura" in o["text"] for o in s.reading_order(0)) == 1, [o["text"] for o in s.reading_order(0)])
    d = fitz.open()
    page = d.new_page()
    for r in range(5):
        page.draw_line((50, 100 + r * 20), (410, 100 + r * 20))
        for x, t in zip((55, 175, 295), (("Mezzo", "Volte", "Prezzo") if not r else (f"Autocarro {r}", str(r), f"{r}50,00")) if r < 4 else ()):
            page.insert_text((x, 114 + r * 20), t, fontsize=10)
    for x in (50, 410):
        page.draw_line((x, 100), (x, 180))
    for x in (170, 290):
        for y in (100, 120, 160):
            page.draw_line((x, y), (x, y + 20))
    s = Session()
    s.open_bytes(d.tobytes(), "righe.pdf")
    export.to_docx(s, P("righe.docx"))
    t = docx.Document(P("righe.docx")).tables
    ok("tabella: riga senza linee interne", len(t) == 1 and [c.text for c in t[0].rows[2].cells] == ["Autocarro 2", "2", "250,00"], [[c.text for c in r.cells] for q in t for r in q.rows])
    s.table_row(0, 0, 2, "delete")
    ok("e si toglie come le altre", "Autocarro 2" not in s.doc[0].get_text() and "Autocarro 3" in s.doc[0].get_text())


def t_word_from_scans():
    """Scanned pages, read, become a Word document as digital ones do: paragraphs, two columns one
    after the other, the head and the foot of the pages; a coloured title is print; a table with
    coloured rows has its cells; what is in a frame stays in it."""
    import docx
    from engine import export, layout, ocr
    paper = fitz.open()
    body = ["Il ponte attraversa il fiume con tre archi", "in pietra bianca, costruiti molti anni fa", "da una squadra di operai della zona, che", "lavorarono per due estati senza fermarsi", "fino alla posa della prima pietra."]
    more = ["Le pile poggiano su plinti larghi due", "metri, e sono state consolidate da poco", "con iniezioni di cemento fino a dodici", "metri di fondo, dove comincia la roccia", "che regge tutto il peso."]
    for k in range(2):
        page = paper.new_page()
        page.insert_text((60, 40), "Relazione sul ponte vecchio", fontsize=9)
        page.insert_text((270, 810), f"Pagina {k + 1} di 2", fontsize=9)
        page.insert_text((60, 90), "Stato dei luoghi", fontsize=15, color=(0.2, 0.4, 0.75))
        for x, rows in ((60, body), (320, more)):
            for r, t in enumerate(rows):
                page.insert_text((x, 130 + r * 13), t, fontsize=10)
        for r in range(6):
            page.draw_rect((60, 300 + r * 20, 480, 320 + r * 20), color=(0.3, 0.5, 0.75), fill=(0.82, 0.87, 0.94) if r % 2 else None, width=0.7)
            for c in range(3):
                page.insert_text((66 + c * 140, 314 + r * 20), f"cella {r}{c}", fontsize=10)
        for x in (200, 340):
            page.draw_line((x, 300), (x, 420), color=(0.3, 0.5, 0.75), width=0.7)
        page.draw_rect((60, 500, 480, 560), width=1)
        page.insert_text((70, 530), "Avviso: il ponte resta chiuso ai camion", fontsize=10)
    d, ink = fitz.open(), {}
    for k, page in enumerate(paper):
        pix = page.get_pixmap(dpi=150)
        d.new_page(width=page.rect.width, height=page.rect.height).insert_image(page.rect, stream=pix.tobytes("jpg", jpg_quality=85))
        ink[k] = [{"bbox": list(l["bbox"]), "text": "".join(q["text"] for q in l["spans"]).strip(), "raw": "", "kind": "print", "source": "ocr", "words": [], "doubt": 0.0,
                   "feat": {"ink": [40, 40, 40] if l["spans"][0]["size"] < 14 else [50, 100, 190]}} for b in page.get_text("dict")["blocks"] for l in b["lines"]]
    pix = paper[0].get_pixmap(dpi=200)
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    title = next(l for l in ink[0] if l["text"].startswith("Stato"))
    ok("titolo colorato: stampato", ocr.hand_score(ocr._crop(rgb, title["bbox"], 200 / 72), title["text"]) < ocr.PRINT_BELOW)
    pix = paper[0].get_pixmap(matrix=fitz.Matrix(2, 2))
    found = layout.scan_tables(np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3))
    ok("tabella con righe colorate", [(len(t["h"]), len(t["v"])) for t in found] == [(7, 4)], [(len(t["h"]), len(t["v"])) for t in found])
    s = Session()
    s.open_bytes(d.tobytes(), "scansione.pdf")
    s.ink = ink
    export.to_docx(s, P("scansione.docx"))
    w = docx.Document(P("scansione.docx"))
    text = [q.text for q in w.paragraphs]
    ok("Word da scansione: paragrafi e colonne", " ".join(body) in text and " ".join(more) in text and text.index(" ".join(body)) < text.index(" ".join(more)), text)
    ok("intestazione e numero di pagina", "Relazione sul ponte vecchio" in w.sections[0].header.paragraphs[0].text and " PAGE " in w.sections[0].footer._element.xml, w.sections[0].header.paragraphs[0].text)
    ok("tabella e riquadro", [[len(t.rows), len(t.columns)] for t in w.tables] == [[6, 3], [1, 1]] * 2 and w.tables[1].cell(0, 0).text.startswith("Avviso"), [[len(t.rows), len(t.columns)] for t in w.tables])
    s.export_text(P("scansione.txt"))
    said = open(P("scansione.txt"), encoding="utf-8").read()
    ok("testo da scansione: una colonna dopo l'altra", said.index(body[4]) < said.index(more[0]) and "cella 11\tcella 12" in said)


def t_edits_of_articles_and_lists():
    """A longer text beside the big first letter of an article does not run over it; the item of a
    list written again stays an item, and the next one does not take its number; a row more in a
    table with underlined words under it."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 118), "D", fontsize=38, color=(0.7, 0, 0))
    for k, t in enumerate(("a lunedì si torna a passare sulla", "provinciale. Il cantiere, aperto dopo", "la frana di due anni fa, è costato quasi", "quattro milioni di euro.")):
        page.insert_text((92 if k < 2 else 60, 102 + k * 14), t, fontsize=10)
    items = (("1.", "Approvazione del rendiconto;"), ("2.", "Lavori della facciata: scelta della ditta;"), ("3.", "Varie ed eventuali."))
    tw = fitz.TextWriter(page.rect)
    for k, (n, t) in enumerate(items):
        tw.append((60, 220 + k * 14), n, fontsize=10)
        tw.append((78, 220 + k * 14), t, fontsize=10)
    tw.write_text(page)
    for k in range(4):
        page.draw_line((60, 300 + k * 20), (300, 300 + k * 20))
    for x in (60, 180, 300):
        page.draw_line((x, 300), (x, 360))
    for k in range(3):
        page.insert_text((64, 314 + k * 20), f"voce {k}", fontsize=10)
        page.insert_text((184, 314 + k * 20), str(k + 10), fontsize=10)
    page.insert_text((60, 385), "Il bilancio viene approvato oggi", fontsize=10)
    page.draw_line((130, 387), (184, 387), width=0.6)
    raw = d.tobytes()
    s = Session()
    s.open_bytes(raw, "a.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "provinciale" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("si torna", "finalmente si torna"))
    cap = next(fitz.Rect(w[:4]) for w in s.doc[0].get_text("words") if w[4] == "D")
    over = [w[4] for w in s.doc[0].get_text("words") if w[4] != "D" and 95 < (w[1] + w[3]) / 2 < 119 and w[0] < cap.x1 - 1]
    ok("articolo: il testo non va sopra la lettera grande", not over, over)
    s = Session()
    s.open_bytes(raw, "a.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "rendiconto" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("rendiconto", "rendiconto annuale"))
    got = [b["text"] for b in s.blocks(0)["blocks"] if "Lavori" in b["text"]]
    ok("elenco: la voce dopo non prende il numero di quella cambiata", got and not got[0].startswith("1."), got)
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 80), ["Laboratorio Analisi Lucano"], fontsize=14)
    page.insert_text((60, 93), ["Via Pretoria 88, 85100 Potenza (PZ)"], fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "t.pdf")
    got = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("un titolo e la riga sotto non diventano una frase", not any("Lucano Via" in t for t in got), got)
    s = Session()
    s.open_bytes(raw, "a.pdf")
    s.table_row(0, 0, 1, "add")
    y = [w[1] for w in s.doc[0].get_text("words") if w[4] == "viene"]
    ok("tabella: riga in più sopra parole sottolineate", len(s.table_cells(0, 0)["cells"]) == 4 and y[0] > 390, y)


def t_fields_and_titles_of_printed_pages():
    """What looks like a place to write in and is not (an index, a shape, the rows of a table, a rule),
    boxes with round corners, the names of a signature; titles on two lines and their levels."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 60), "Premessa ........................ 3", fontsize=11)
    page.draw_line((40, 80), (555, 80))
    sh = page.new_shape()
    sh.draw_polyline([(60, 100), (200, 100), (230, 130), (200, 160), (60, 160), (90, 130), (60, 100)])
    sh.finish(fill=(0.9, 0.9, 0.6), color=(0, 0, 0), closePath=False)
    sh.commit()
    for k, t in enumerate(("Glicemia", "Creatinina", "Piastrine")):
        page.insert_text((62, 200 + k * 20), t, fontsize=10)
        page.insert_text((262, 200 + k * 20), str(90 + k), fontsize=10)
        for x in (60, 160, 260, 360):
            page.draw_line((x, 205 + k * 20), (x + 100, 205 + k * 20))
    page.draw_rect((100, 300, 110, 310), radius=0.2)
    page.insert_text((62, 309), "Nuoto", fontsize=10)
    page.insert_text((80, 400), "Il Presidente", fontsize=10)
    page.insert_text((70, 416), "____________________", fontsize=10)
    for y in (500, 514, 550):
        page.draw_line((60, y), (300, y))
    for x, t in ((62, "Regime"), (160, "Acqua"), (250, "Resa")):
        page.insert_text((x, 511), t, fontsize=9)
        page.insert_text((x, 526), "34,0", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "campi.pdf")
    s.detect_fields()
    got = [(f["name"], f["kind"]) for f in s.fields()]
    ok("campi: solo i posti da compilare", sorted(got) == [("Il Presidente", "text"), ("Nuoto", "checkbox")], got)
    d = fitz.open()
    page = d.new_page()
    y = 60
    page.insert_text((400, 700), "\u20ac 2.653,86", fontsize=18)
    for t, size in (("CONTRATTO DI LOCAZIONE AD USO", 18), ("ABITATIVO", 18), ("Oggetto del contratto", 13), ("", 10), ("La durata del contratto e il modo di", 13), ("rinnovarlo", 13), ("", 10), ("Canone", 13), ("", 10)):
        for r in ("Il locatore concede in locazione alla conduttrice, che accetta,", "l'immobile di via Marconi.") if not t else (t,):
            page.insert_text((60, y), r, fontsize=size)
            y += size * 1.25
        y += 6 if not t else 0
    s = Session()
    s.open_bytes(d.tobytes(), "titoli.pdf")
    got = [(b["level"], b["title"]) for b in s.bookmarks_from_headings()]
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((60, 60), "Lettera di vettura", fontsize=20, fontname="hebo")
    for k, line in enumerate(("Giulia Sabatelli", "Via dei Mille 40, int. 6", "70126 BARI")):
        pg.insert_text((60, 110 + 17 * k), line, fontsize=14, fontname="hebo")
    pg.insert_text((60, 200), "Totale documento", fontsize=11, fontname="hebo")
    pg.insert_text((400, 200), "EUR 3.452,60", fontsize=11, fontname="hebo")
    for k in range(6):
        pg.insert_text((60, 240 + 14 * k), "Il collo si ritira in filiale entro dieci giorni dalla consegna mancata.", fontsize=10)
    s2 = Session()
    s2.doc = d
    ok("titoli: non un indirizzo, non un totale", [b["title"] for b in s2.bookmarks_from_headings()] == ["Lettera di vettura"], s2.bookmarks_from_headings())
    ok("titoli: su due righe e livelli uguali", got == [(1, "CONTRATTO DI LOCAZIONE AD USO ABITATIVO"), (2, "Oggetto del contratto"), (2, "La durata del contratto e il modo di rinnovarlo"), (2, "Canone")], got)


def t_boxes_to_tick():
    """An empty form in Word: the boxes to tick are there, before their word and in a table."""
    import docx
    from engine import export
    d = fitz.open()
    page = d.new_page()
    for k, t in enumerate(("Nuoto", "Pilates")):
        page.draw_rect((60, 90 + k * 20, 70, 100 + k * 20), width=0.7)
        page.insert_text((76, 99 + k * 20), t, fontsize=11)
        page.insert_text((66, 214 + k * 20), t, fontsize=11)
        page.draw_rect((205, 205 + k * 20, 215, 215 + k * 20), width=0.7)
    for y in (200, 220, 240):
        page.draw_line((60, y), (300, y))
    for x in (60, 180, 300):
        page.draw_line((x, 200), (x, 240))
    page.draw_rect((58, 300, 118, 316), fill=(1, 1, 1), color=None)
    page.insert_text((62, 312), "AVVISO", fontsize=11, color=(0.6, 0.6, 0.6))
    page.insert_text((128, 312), "Le iscrizioni chiudono presto", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "modulo.pdf")
    export.to_docx(s, P("caselle.docx"))
    ok("il fondo di una parola non è un disegno", not docx.Document(P("caselle.docx")).inline_shapes)
    w = docx.Document(P("caselle.docx"))
    text = [q.text.replace("\t", " ") for q in w.paragraphs if q.text.strip()]
    ok("caselle da spuntare in Word", [t.split() for t in text][:2] == [["☐", "Nuoto"], ["☐", "Pilates"]], text)
    ok("caselle da spuntare nelle celle", w.tables and [c.text for c in w.tables[0].columns[1].cells] == ["☐", "☐"], [[c.text for c in r.cells] for t in w.tables for r in t.rows])


def t_raised_numbers_stay_raised():
    """50 m2 and the number of a note, in a text and in a cell that are changed; a row of a table that
    is read in another way after the first translation loses nothing."""
    d = fitz.open()
    page = d.new_page()
    def line(x, y, pieces):
        for t, size, up in pieces:
            page.insert_text((x, y - up), t, fontsize=size)
            x += fitz.get_text_length(t, fontsize=size)
    line(60, 80, [("1", 6.5, 4), (" Le parcelle di 50 m", 10, 0), ("2", 6.5, 4), (" ciascuna sono assegnate a caso ai", 10, 0)])
    line(60, 93, [("tre regimi della prova di quest'anno.", 10, 0)])
    line(64, 214, [("Area m", 10, 0), ("2", 6.5, 4), (" utile", 10, 0)])
    page.insert_text((184, 214), "120", fontsize=10)
    for x in (60, 180, 300):
        page.draw_line((x, 200), (x, 240))
    for y in (200, 220, 240):
        page.draw_line((60, y), (300, y))
    s = Session()
    s.open_bytes(d.tobytes(), "apici.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "parcelle" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("ciascuna", "ognuna"))
    tid = s.tables(0)
    s.edit_table(0, 0, [{"r": 0, "c": 0, "text": "Area m2 netta"}])
    got = [(q["text"].strip(), round(q["size"], 1), round(q["origin"][1])) for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for q in l["spans"] if q["size"] < 8 and q["text"].strip()]
    ok("apici: restano in alto dopo una modifica", sorted(got) == [("1", 6.5, 76), ("2", 6.5, 76), ("2", 6.5, 210)], (got, bool(tid)))
    b = next(b for b in s.blocks(0)["blocks"] if "parcelle" in b["text"])
    try:
        s.edit_block(0, b["bbox"], "x", was="un altro testo")
        ok("un testo cambiato nel frattempo non si sovrascrive", False)
    except RuntimeError as e:
        ok("un testo cambiato nel frattempo non si sovrascrive", "cambiato" in str(e), str(e))


def t_menu_and_payslip():
    """Notes under a name in italics, what is small in a cell, amounts on the right, a chart in two
    drawings, the rows of a table beside a column of text."""
    import docx
    from engine import export
    d = fitz.open()
    page = d.new_page()
    for k, (a, n, c) in enumerate((("Tagliere di salumi e formaggi del posto", "pezzente, caciocavallo e mostarda di fichi", "14"), ("Baccalà mantecato con cialde di pane caldo", "contiene pesce e latte", "11"))):
        page.insert_text((60, 80 + k * 32), a, fontsize=12, fontname="tiro")
        page.insert_text((300, 80 + k * 32), c, fontsize=12, fontname="tiro")
        page.insert_text((60, 92 + k * 32), n, fontsize=9.5, fontname="tiit")
    for x in (60, 200, 340):
        page.draw_line((x, 200), (x, 240))
    for y in (200, 240):
        page.draw_line((60, y), (340, y))
    for x, t, v in ((62, "TOTALE COMPETENZE", "3.596,82"), (202, "NETTO DEL MESE", "2.653,86")):
        page.insert_text((x, 209), t, fontsize=6.5)
        page.insert_text((x + 134 - fitz.get_text_length(v, fontsize=10), 230), v, fontsize=10)
    page.draw_line((100, 300), (100, 380))
    page.draw_line((100, 380), (300, 380))
    page.draw_polyline([(110, 370), (160, 340), (220, 320), (290, 310)], color=(0, 0.4, 0.8), width=2)
    for k in range(3):
        page.insert_text((80, 306 + k * 37), str(40 - k * 10), fontsize=9)
        page.insert_text((110 + k * 60, 392), str(50 + k * 20), fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "vari.pdf")
    export.to_docx(s, P("vari.docx"))
    w = docx.Document(P("vari.docx"))
    text = [q.text for q in w.paragraphs if q.text.strip()]
    ok("menu: la nota resta sotto il suo piatto", any(t.startswith("Baccalà") for t in text), text)
    cell = w.tables[0].cell(0, 0) if w.tables else None
    ok("cedolino: l'importo a destra sotto il suo nome", cell and [(q.text, q.alignment) for q in cell.paragraphs] == [("TOTALE COMPETENZE", None), ("3.596,82", 2)], cell and [(q.text, q.alignment) for q in cell.paragraphs])
    ok("grafico: assi e linea in una sola immagine", len(w.inline_shapes) == 1 and not any(t.strip() in ("40", "50", "70") for t in text), (len(w.inline_shapes), text))


def t_two_lists_side_by_side():
    """A recipe: the ingredients, then what to do with them, also with wide spaces between the lines;
    a picture whose caption touches it is there."""
    import docx
    from engine import export, looks
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((150, 100, 400, 190), fill=(0.9, 0.75, 0.6), color=None)
    page.draw_circle((275, 145), 35, fill=(0.5, 0.2, 0.2), color=None)
    page.insert_text((195, 197), "La crostata appena sfornata", fontsize=9)
    left = ["Ingredienti", "300 g di farina", "150 g di burro", "2 uova", "400 g di fichi maturi"]
    right = ["Preparazione", "1. Impastate la farina con il burro", "   poi aggiungete le uova", "2. Lasciate riposare in frigo", "3. Stendete la pasta e copritela", "   con i fichi a fette"]
    for x, y, rows in ((60, 220, left), (260, 215, right)):
        for k, t in enumerate(rows):
            page.insert_text((x + (12 if t[0] == " " else 0), y + k * 19), t.strip(), fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "ricetta.pdf")
    text = looks.page_text(s.doc[0])
    ok("due elenchi affiancati: uno dopo l'altro", text.find("sfornata") < text.find("Ingredienti") < text.find("maturi") < text.find("Preparazione") < text.find("fette"), text)
    export.to_docx(s, P("ricetta.docx"))
    ok("disegno con la didascalia attaccata: c'è", len(docx.Document(P("ricetta.docx")).inline_shapes) == 1)


def t_newspaper():
    """An article: the big first letter is in its word, the hyphens of a browser go away, a title
    with wide spaces stays in its column."""
    import docx
    from engine import export, looks
    from engine import pages as PG
    d = fitz.open()
    page = d.new_page()
    cols = [["a lunedì si torna a passare sulla", "provinciale. Il cantiere, aperto dopo", "la frana di due anni fa, è costato quat\u2010", "tro milioni e ha tenuto lontani tutti", "i pendolari."],
            ["al prossimo sabato i banchi vanno", "in viale Europa, più largo e con molti", "parcheggi vicini. Gli ambulanti sono di\u2010", "visi: qualcuno teme di perdere tutti", "i clienti del centro."]]
    font = fitz.Font("cjk")
    for k, rows in enumerate(cols):
        x = 50 + k * 260
        for t, at in ((("La", x), ("strada", x + 70), ("riapre", x + 170)) if k else (("Il mercato si sposta", x),)):
            page.insert_text((at, 90), t, fontsize=15)
        page.insert_text((x, 107), "e la piazza cambia", fontsize=15)
        page.insert_text((x, 142), "D", fontsize=36, color=(0.7, 0, 0))
        tw = fitz.TextWriter(page.rect)
        for r, t in enumerate(rows):
            tw.append((x + (28 if r < 2 else 0), 126 + r * 13), t, font=font, fontsize=10)
        PG.write_text(tw, page)
    s = Session()
    s.open_bytes(d.tobytes(), "giornale.pdf")
    export.to_docx(s, P("giornale.docx"))
    text = [q.text for q in docx.Document(P("giornale.docx")).paragraphs if q.text.strip()]
    said = " ".join(text)
    ok("giornale: la prima lettera grande nella sua parola", "Da lunedì" in said and "Dal prossimo" in said and "Da lunedì" in looks.page_text(s.doc[0]) and not any(len(t.strip()) == 1 for t in text), text)
    ok("giornale: parole spezzate dal browser", "quattro milioni" in said and "divisi:" in said, text)
    ok("giornale: una colonna dopo l'altra", said.find("pendolari") < said.find("strada") < said.find("al prossimo"), text)
    b = next(b for b in s.blocks(0)["blocks"] if "provinciale" in b["text"])
    ok("giornale: parola spezzata intera nella modifica", "costato quattro" in b["text"], b["text"])


def t_text_of_close_cells():
    """Text only: two cells close to each other, a line of the table between them, stay two cells."""
    from engine import looks
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 100), "Totale ore 8.25", fontsize=10)
    page.insert_text((136, 100), "recupero", fontsize=10)
    near = looks.page_text(page)
    page.draw_line((133, 85), (133, 110))
    for x, t in ((206, "Rossi"), (250, "8.25"), (274, "recupero")):
        page.insert_text((x, 200), t, fontsize=10)
    page.draw_line((272.2, 180), (272.2, 220))
    s = Session()
    s.open_bytes(d.tobytes(), "ore.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "Rossi" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("8.25", "8"))
    at = {w[4]: round(w[0]) for w in s.doc[0].get_text("words") if w[1] > 180}
    ok("celle vicine: cambiare una non sposta l'altra", b["text"].split("\n")[-2:] == ["8.25", "recupero"] and at.get("recupero") == 274 and at.get("8") == 250, (b["text"], at))
    ok("celle vicine: una tabulazione", "\t" not in near and "8.25\trecupero" in looks.page_text(page), (near, looks.page_text(page)))


def t_word_from_slides():
    """The page of a presentation in Word: a chart keeps its numbers around it, the shadow of a shape
    is no black spot, the items of a list are lined up, the lines of a big text stay apart."""
    import docx
    import io as _io
    from PIL import Image
    from engine import export
    d = fitz.open()
    page = d.new_page(width=960, height=540)
    for k in range(6):
        page.draw_line((95, 150 + k * 40), (473, 150 + k * 40), color=(0.5, 0.5, 0.5))
        page.insert_text((65, 156 + k * 40), str(500 - k * 100), fontsize=14)
    for k in range(3):
        page.draw_rect((120 + k * 120, 200 - k * 20, 150 + k * 120, 350), fill=(0.3, 0.5, 0.75), color=None)
        page.draw_rect((150 + k * 120, 230 - k * 20, 180 + k * 120, 350), fill=(0.75, 0.3, 0.3), color=None)
        page.insert_text((135 + k * 120, 372), str(2024 + k), fontsize=14)
    page = d.new_page(width=960, height=540)
    buf = _io.BytesIO()
    Image.new("RGB", (60, 30), (0, 0, 0)).save(buf, "PNG")
    page.insert_image((82, 162, 302, 282), stream=buf.getvalue(), keep_proportion=False)
    page.draw_rect((80, 160, 300, 280), fill=(0.2, 0.5, 0.2), color=None)
    page.insert_text((110, 225), "Semina", fontsize=16, color=(1, 1, 1))
    y = 340
    for t in (["Nuovo punto vendita in paese"], ["Bollette leggere: un impianto sul tetto del capannone, pagato", "con il risparmio dei primi sette anni"]):
        page.insert_text((80, y), "\u2022", fontsize=24, fontname="helv")
        for r in t:
            page.insert_text((104, y), r, fontsize=24)
            y += 30
    s = Session()
    s.open_bytes(d.tobytes(), "piano.pdf")
    export.to_docx(s, P("piano.docx"))
    w = docx.Document(P("piano.docx"))
    text = [q.text for q in w.paragraphs if q.text.strip()]
    ok("Word: il grafico tiene i suoi numeri", not any(t.strip() in ("500", "2024") for t in text) and len(w.inline_shapes) == 2, (text, len(w.inline_shapes)))
    shade = Image.open(_io.BytesIO([r.target_part.blob for r in w.part.rels.values() if "image" in r.reltype][-1])).convert("RGB")
    ok("l'ombra non è una macchia nera", shade.getpixel((shade.width // 2, shade.height // 5))[1] > 90, shade.getpixel((shade.width // 2, shade.height // 5)))
    items = [q for q in w.paragraphs if q.text[:1] in ("\u2022", "\xb7")]
    ok("elenco: testo allineato dopo il segno", len(items) == 2 and all("\t" in q.text and q.paragraph_format.first_line_indent.pt < -10 for q in items) and "pagato con il" in items[1].text, [q.text for q in items])
    ok("spazi grandi come il testo", all(r.font.size and r.font.size.pt > 20 for q in items for r in q.runs if r.text.strip()), [(r.text, r.font.size) for q in items for r in q.runs])


def t_form_born_and_notes():
    """In a paper form: the two letters of the province between brackets, and a tall box for the
    notes, that takes more lines."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((50, 100), "nato a ______________ (__) il __________", fontsize=11)
    page.insert_text((50, 140), "nato a", fontsize=11)
    page.draw_line((90, 142), (250, 142))
    page.insert_text((255, 140), "(", fontsize=11)
    page.draw_line((260, 142), (282, 142))
    page.insert_text((284, 140), ") il", fontsize=11)
    page.draw_line((305, 142), (400, 142))
    page.insert_text((50, 180), "Note", fontsize=11)
    page.draw_rect((50, 186, 500, 286))
    s = Session()
    s.open_bytes(d.tobytes(), "carta.pdf")
    s.detect_fields()
    got = sorted((round(q["rect"][1] / 40), round(q["rect"][0]), q["name"], q["multiline"]) for q in s.fields())
    ok("modulo di carta: provincia, data e note", [(q[2].split(" 2")[0].split("_2")[0], q[3]) for q in got]
       == [("nato a", False), ("Provincia", False), ("il", False)] * 2 + [("Note", True)], got)


def t_locked_office():
    """An Office file with a password is said to be so, not damaged. A CSV is read by Calamo also
    where there is an office suite, that would leave all of it in one column."""
    import zipfile
    from engine import convert as C
    with open(P("chiuso.docx"), "wb") as f:
        f.write(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(900) + "EncryptedPackage".encode("utf-16-le") + bytes(900))
    with zipfile.ZipFile(P("chiuso.odt"), "w") as z:
        z.writestr("META-INF/manifest.xml", "<manifest:file-entry><manifest:encryption-data/></manifest:file-entry>")
    for name in ("chiuso.docx", "chiuso.odt"):
        try:
            C.to_pdf(P(name), P("chiuso.pdf"))
            ok(f"{name} con password", False)
        except RuntimeError as e:
            ok(f"{name} con password", "password" in str(e), e)
    how = C.to_pdf(_csv("Nome;Costo;Città\nPerù;1,50;Forlì\n"), P("celle.pdf"))
    got = fitz.open(P("celle.pdf"))[0].get_text().split()
    ok("CSV a colonne", how == "text" and got == ["Nome", "Costo", "Città", "Perù", "1,50", "Forlì"], (how, got))


def _csv(text):
    with open(P("celle.csv"), "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return P("celle.csv")


def t_web_page_whole():
    """Every word of a web page is on its sheets, whatever its style, and the conversion ends."""
    from engine import convert as C
    many = " ".join(f"w{i}" for i in range(2500))
    some = " ".join(f"w{i}" for i in range(80))
    new = "page-break-before:always"
    for name, page, sheets in (
            ("riga più alta del foglio", f"<p>a</p><table><tr><td>{many}</td><td>z</td></tr></table><p>fine</p>", None),
            ("tabella dentro una tabella", f"<table><tr><td><table><tr><td>{many}</td></tr></table></td></tr></table>", 3),
            ("interruzione all'inizio", f'<div style="{new}"><p>uno</p></div><p style="{new}">due</p>', 2),
            ("interruzione in una tabella", f'<table><tr><td><p style="{new}">uno</p></td><td>due</td></tr></table><p>tre</p>', 1),
            ("riga senza fine", f'<p style="white-space:nowrap">{some}</p>', 1),
            ("più larga del foglio", f'<div style="width:1500px"><p style="margin-left:-60px">{some}</p></div>', 1),
            ("testi uno sull'altro", '<p style="position:absolute;top:5px">uno</p><p style="position:absolute;top:5px">due</p>', 1),
            ("margine enorme", '<p style="margin-top:900pt">uno</p><p>due</p>', None),
            ("lettere enormi", '<p style="font-size:900pt">AB</p><p>due</p>', None),
            ("contenuto più alto del foglio", '<p>uno</p><div style="height:3000pt">due</div><p>tre</p>', None)):
        out = C.html_to_pdf(C._strip_scripts(page))
        words = re.sub(r"<[^>]*>", " ", page).split()
        got = " ".join(p.get_text() for p in out).replace("\ufb01", "fi").split()
        ok("pagina web: " + name, sorted(words) == sorted(got) and (sheets is None or len(out) == sheets), (len(out), len(words), len(got)))
        boxes = [w[:4] for p in out for w in p.get_text("words") if not p.rect.contains(fitz.Rect(w[:4]) & p.rect) or w[2] > p.rect.x1 or w[0] < 0]
        ok("pagina web nel foglio: " + name, not boxes, boxes[:3])


def t_table_on_its_side():
    """A table on a page seen sideways: its rows are the ones of its text, for the table editor
    and in Excel, and what is written there lies as the rest. A picture beside is not under it."""
    from engine import export
    import openpyxl
    d = fitz.open()
    p = d.new_page(width=400, height=500)
    for y in range(3):
        for x in range(3):
            p.draw_rect((20 + 80 * x, 200 + 20 * y, 100 + 80 * x, 220 + 20 * y), width=0.7)
            p.insert_text((24 + 80 * x, 214 + 20 * y), f"r{y}c{x}", fontsize=9)
    p.draw_circle((340, 290), 15, color=(0, 0, 1))
    want = [[f"r{y}c{x}" for x in range(3)] for y in range(3)]
    for rot in (0, 90, 180, 270):
        d[0].set_rotation(rot)
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        ok(f"tabella girata {rot}: celle", s.table_cells(0, 0)["cells"] == want, s.table_cells(0, 0)["cells"])
        export.to_xlsx(s, P("girata.xlsx"))
        ok(f"tabella girata {rot}: Excel", [[c.value for c in r] for r in openpyxl.load_workbook(P("girata.xlsx")).worksheets[0].iter_rows()] == want)
        s.edit_table(0, 0, [{"r": 1, "c": 1, "text": "Nuovo"}])
        r = s.table_row(0, 0, 1, "add")
        ok(f"tabella girata {rot}: riga in più", [x[1] for x in r["cells"]] == ["r0c1", "Nuovo", "", "r2c1"] and s.doc[0].rotation == rot, r["cells"])
        dirs = {tuple(round(v) for v in l["dir"]) for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", [])}
        ok(f"tabella girata {rot}: il testo nello stesso verso", dirs == {(1, 0)}, dirs)
        s.undo()
        s.undo()
        ok(f"tabella girata {rot}: annulla", s.table_cells(0, 0)["cells"] == want and s.doc[0].rotation == rot)


def t_empty_comment():
    """A note can be emptied; nothing of a highlight's own words is left under a black box."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 100), "Codice segreto 12345 da coprire", fontsize=12)
    p.add_highlight_annot(p.search_for("Codice segreto 12345 da coprire")[0]).set_info(content="segreto 12345")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    s.add_note(0, 300, 300, "una nota")
    note = next(o for o in s.objects(0) if o["type"] == "Text")
    s.edit_object(0, note["id"], "")
    ok("nota svuotata", next(c["text"] for c in s.comments() if c["id"] == note["id"]) == "")
    s.redact([{"page": 0, "bbox": list(s.doc[0].search_for("12345")[0])}])
    ok("oscurare: niente resta nel commento", not any("12345" in (a.info["content"] or "") for a in s.doc[0].annots()))


def t_long_header():
    """A header longer than the page is wide stays on the page, all of it."""
    d = fitz.open()
    d.new_page(width=300, height=400)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    text = "Relazione annuale del consiglio di amministrazione sulla gestione dell'anno 2026 e sulle prospettive"
    s.stamp_pages({"header": text, "footer": text, "align": "center", "size": 10})
    p = s.doc[0]
    ok("intestazione lunga: tutta nella pagina", " ".join(p.get_text().split()) == f"{text} {text}" and all(p.rect.contains(w[:4]) for w in p.get_text("words")), p.get_text())


def t_compare_columns():
    """Two versions of a page in columns: only the words that changed, in whatever order they are written."""
    def page(order, word="ultima"):
        d = fitz.open()
        p = d.new_page()
        for c, r in order:
            p.insert_text((60 + 250 * c, 100 + 14 * r), f"colonna {c} riga {r} " + (word if (c, r) == (1, 7) else "parola"), fontsize=10)
        return d
    rows = [(c, r) for c in range(2) for r in range(20)]
    s = Session()
    s.open_bytes(page(rows).tobytes(), "x.pdf")
    page(rows).save(P("colonne1.pdf"))
    page(rows[::-1]).save(P("colonne2.pdf"))
    page(rows[::-1], "nuova").save(P("colonne3.pdf"))
    ok("confronto, due colonne: uguale a se stesso", s.compare_with(P("colonne1.pdf"))["changed"] == 0)
    ok("confronto, due colonne: scritte in altro ordine", s.compare_with(P("colonne2.pdf"))["changed"] == 0)
    q = s.compare_with(P("colonne3.pdf"))["pages"][0]
    ok("confronto, due colonne: solo la parola cambiata", q["added"] == ["nuova"] and q["removed"] == ["ultima"] and len(q["boxes"]) == 1, q)
    d = fitz.open()
    d.new_page().insert_htmlbox((60, 60, 400, 200), "<p>Un fiume e un fiore in fondo al campo finito.</p>")
    e = fitz.open()
    e.new_page().insert_text((62, 74), "Un fiume e un fiore in fondo al campo finito.", fontsize=11)
    e.save(P("legate.pdf"))
    s.open_bytes(d.tobytes(), "x.pdf")
    q = s.compare_with(P("legate.pdf"))["pages"][0]
    ok("confronto: fi scritto come un segno solo", not q["added"] and not q["removed"], q)


def t_word_side_by_side_boxes():
    """In Word: a coloured column beside the text, a framed card with a shaded picture, the blanks of a
    form after their words, a box ticked in the cell of a table, white words on a photograph."""
    import docx
    from engine import export
    d = fitz.open()
    p = d.new_page()
    p.draw_rect((0, 40, 180, 400), color=None, fill=(0.14, 0.2, 0.3))
    for k, t in enumerate(("Contatti", "Via Pretoria 88", "85100 Potenza", "rocco@posta.example")):
        p.insert_text((20, 80 + k * 13), t, fontsize=10, color=(1, 1, 1))
    for k, t in enumerate(("Rocco Santoro", "Geometra di cantiere", "Direttore di lavori stradali dal 2014")):
        p.insert_text((210, 74 + k * 19), t, fontsize=12)
    p.insert_text((60, 450), "Data", fontsize=10)
    p.draw_line((85, 451), (160, 451), width=0.6)
    p.insert_text((300, 450), "Firma", fontsize=10)
    p.draw_line((330, 451), (460, 451), width=0.6)
    for x in (60, 200, 340):
        p.draw_line((x, 500), (x, 560))
    for y in (500, 530, 560):
        p.draw_line((60, y), (340, y))
    p.draw_rect((66, 511, 73.5, 518.5), color=(0, 0, 0), fill=(0.2, 0.2, 0.2), width=0.7)
    p.insert_text((77, 518), "svolta a destra", fontsize=10)
    p.draw_rect((206, 511, 213.5, 518.5), color=(0, 0, 0), width=0.7)
    p.insert_text((217, 518), "in sosta", fontsize=10)
    p.insert_text((66, 548), "altro", fontsize=10), p.insert_text((206, 548), "niente", fontsize=10)
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 20))
    pix.set_rect(pix.irect, (30, 90, 40))
    p.insert_image((60, 600, 300, 680), pixmap=pix)
    p.insert_text((80, 645), "Offerta di Natale", fontsize=16, color=(1, 1, 1))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("riquadri.docx"))
    w = docx.Document(P("riquadri.docx"))
    side = w.tables[0].rows[0].cells
    said = [[q.text for q in c.paragraphs if q.text.strip()] for c in side]
    ok("Word: la colonna colorata resta di fianco al testo", said[0][:1] == ["Contatti"] and said[-1][:1] == ["Rocco Santoro"], said)
    ok("Word: con il suo colore", 'w:fill="24334D"' in side[0]._tc.xml.replace("24334C", "24334D"), re.findall('w:fill="[^"]+"', side[0]._tc.xml))
    line = next((q.text for q in w.paragraphs if "Firma" in q.text), "")
    ok("Word: le righe da riempire dopo le parole", re.fullmatch(r"Data _{8,}\tFirma _{15,}", line), line)
    cells = [c.text for t in w.tables for r in t.rows for c in r.cells]
    ok("Word: caselle nelle celle", "■ svolta a destra" in cells and "☐ in sosta" in cells, cells)
    white = next(q for q in w.paragraphs if "Offerta" in q.text)
    ok("Word: le parole bianche su una foto si leggono", "w:shd" in white._p.xml)


def t_cards_of_a_catalogue():
    """The cards of a catalogue: read one after the other, their names are titles, a name written again
    stays in the middle; a chart is no field, the rows of a table bigger than small print no titles."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((200, 50), "CATALOGO INVERNO", fontsize=20)
    for k, name in enumerate(("Vaso Basento", "Ciotola Vulture", "Piatto Sirino", "Tazza Melfi", "Brocca Lagopesole", "Vassoio", "Lampada Venosa", "Portacandela", "Zuppiera Agri")):
        x, y = 40 + k % 3 * 180, 70 + k // 3 * 110
        p.draw_rect((x, y, x + 165, y + 95), color=(0.8, 0.8, 0.8), width=0.7)
        for t, dy, size, f in ((name, 40, 11, "hebo"), ("Ceramica smaltata a mano", 54, 8, "helv"), (f"Cod. CL-{100 + k}", 68 + k % 3 * 3, 8, "helv")):
            p.insert_text((x + 82.5 - fitz.get_text_length(t, f, size) / 2, y + dy), t, fontsize=size, fontname=f)
    p.draw_line((60, 560), (250, 560), width=0.7)
    for k, h in enumerate((40, 60, 52, 70)):
        p.draw_rect((70 + k * 40, 560 - h, 95 + k * 40, 560), color=None, fill=(0, 0.6, 0.4))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    from engine import looks
    text = looks.page_text(s.doc[0]).split("\n")
    ok("catalogo: una scheda dopo l'altra", text[1:7] == ["Vaso Basento", "Ceramica smaltata a mano", "Cod. CL-100", "Ciotola Vulture", "Ceramica smaltata a mano", "Cod. CL-101"], text)
    told = [o["text"] for o in s.reading_order(0)]
    ok("catalogo: anche ad alta voce", " ".join(told).startswith("CATALOGO INVERNO Vaso Basento Ceramica smaltata a mano Cod. CL-100 Ciotola"), told)
    ok("catalogo: i nomi sono titoli", [b["title"] for b in s.bookmarks_from_headings()][1:4] == ["Vaso Basento", "Ciotola Vulture", "Piatto Sirino"])
    ok("grafico: nessun campo", not s._detect_on(0), s._detect_on(0))
    b = next(b for b in s.blocks(0)["blocks"] if "Vaso Basento" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("Vaso Basento", "Vaso grande Basento"))
    r = s.doc[0].search_for("Vaso grande Basento")[0]
    ok("catalogo: un nome più lungo resta in mezzo", abs((r.x0 + r.x1) / 2 - 122.5) < 1, r)


def t_certificate_manual_homework():
    """Frames around a page, names under the lines to sign on, rows with a colour every other one, code,
    lines to write on, letters set wide."""
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export
    from engine import marks as MK
    from engine import pages as PG
    out = P("attestato.docx")

    def word(d):
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        export.to_docx(s, out)
        return s, Document(out)
    d = fitz.open()                                 # a certificate
    p = d.new_page(width=842, height=595)
    p.draw_rect((29, 29, 813, 555), color=(0.5, 0.4, 0.1), width=1.5)
    p.draw_rect((32, 32, 810, 552), color=(0.5, 0.4, 0.1), width=1.5)
    x = 300
    for c, step in zip("ATTESTATO", (28.7, 29.4, 29.4, 29.4, 25.4, 26.7, 28.7, 28.7, 0)):
        p.insert_text((x, 115), c, fontsize=36, fontname="tibo")
        x += step
    for y, t in ((250, "ha frequentato il corso di formazione sulla sicurezza nei cantieri"), (266, "della durata di 40 ore, tenuto a Potenza a novembre,"), (282, "superando la prova finale.")):
        p.insert_text((421 - fitz.get_text_length(t, "tiro", 13) / 2, y), t, fontsize=13, fontname="tiro")
    for mid, a, b in ((203, "Il direttore del corso", "ing. Aldo Vietri"), (639, "Il presidente", "dott.ssa Rita Coviello")):
        p.draw_line((mid - 99, 482), (mid + 99, 482), width=0.7)
        for y, t in ((495, a), (508, b)):
            p.insert_text((mid - fitz.get_text_length(t, "tiro", 11) / 2, y), t, fontsize=11, fontname="tiro")
    s, w = word(d)
    said = [q.text for q in w.paragraphs]
    assert "ATTESTATO" in said and "superando la prova finale." in said, said
    border = w.sections[0]._sectPr.find(qn("w:pgBorders"))
    assert border is not None and border.find(qn("w:top")).get(qn("w:val")) == "double"
    names = [c.text.split() for t in w.tables for c in t._cells if c.text.strip()]
    assert names == ["Il direttore del corso ing. Aldo Vietri".split(), "Il presidente dott.ssa Rita Coviello".split()], names

    d = fitz.open()                                 # a table with a coloured row and one without
    p = d.new_page()
    rows = [("Potenza", "0,75 kW"), ("Tensione", "230 V"), ("Portata", "5,4 mc/h"), ("Prevalenza", "68 m"), ("Diametro", "98 mm"), ("Peso", "13,2 kg")]
    for k, (a, b) in enumerate(rows):
        y = 100 + k * 18
        if k % 2 == 0:
            for r in ((40, y, 270, y + 18), (270, y, 550, y + 18)):
                p.draw_rect(r, color=None, fill=(0.92, 0.95, 0.98))
        p.insert_text((45, y + 13), a, fontsize=11)
        p.insert_text((275, y + 13), b, fontsize=11)
    # a picture with a frame, and a coloured notice right under it: no table
    p.draw_rect((347, 300, 544, 390), color=(0.6, 0.6, 0.6), width=0.75)
    p.draw_circle((445, 345), 30, color=None, fill=(0, 0.4, 0.8))
    p.draw_rect((51, 394, 544, 430), color=None, fill=(1, 0.96, 0.9))
    p.draw_rect((51, 394, 55, 430), color=None, fill=(1, 0.6, 0))
    p.insert_text((51, 320), "Collegate il cavo grigio alla presa sul retro.", fontsize=10)
    p.insert_text((64, 414), "Attenzione. Usate solo il cavo fornito con il prodotto.", fontsize=10)
    code = ("$ ssh admin@192.168.1.1", 'admin:~$ set wifi password "nuova-password"', "admin:~$ save && reboot")
    for k, t in enumerate(code):
        p.insert_text((58, 470 + k * 10), t, fontsize=9, fontname="cour")
    p.insert_text((51, 540), "Descrivi con parole tue il ciclo dell'acqua.", fontsize=10)
    for y in (570, 590, 610):
        p.draw_line((51, y), (544, y), color=(0.6, 0.6, 0.6), width=0.75)
    s, w = word(d)
    assert [t.row_count for t in MK.tables(PG.table_page(s.doc[0])[0])] == [6]
    assert [[c.text for c in r.cells] for r in w.tables[0].rows] == [list(r) for r in rows], [[c.text for c in r.cells] for r in w.tables[0].rows]
    assert w.tables[0].style is None or "Grid" not in w.tables[0].style.name
    said = [q.text for q in w.paragraphs]
    assert all(t in said for t in code) and len(w.inline_shapes) == 1, said
    assert sum(q._p.pPr is not None and q._p.pPr.find(qn("w:pBdr")) is not None for q in w.paragraphs) == 3
    assert "\n".join(code) in [b["text"] for b in s.blocks(0)["blocks"]]

    d = fitz.open()                                 # a blank in the middle of a line, a dot drawn before each item
    p = d.new_page()
    p.insert_text((45, 100), "3. Completa la formula: H2", fontsize=11, fontname="tibo")
    p.insert_text((255, 100), "e dell'anidride carbonica:", fontsize=11, fontname="tibo")
    for x in (182, 385):
        p.draw_line((x, 101), (x + 68, 101), width=0.7)
    for y, t in ((150, "che il computer sia collegato alla rete di casa;"), (165, "che il cavo non sia danneggiato in alcun punto;")):
        p.draw_circle((75, y - 3), 1.5, color=None, fill=(0, 0, 0))
        p.insert_text((85, y), t, fontsize=10)
    s, w = word(d)
    assert sum(q.text.count("____") > 0 for q in w.paragraphs) == 1 and re.search(r"H2 ?_+ *e dell'anidride carbonica: ?_+", w.paragraphs[0].text or w.paragraphs[1].text), [q.text for q in w.paragraphs]
    assert "che il computer sia collegato alla rete di casa;\nche il cavo non sia danneggiato in alcun punto;" in [b["text"] for b in s.blocks(0)["blocks"]]


def t_policy_slides_application():
    """Boxes with an arrow between stay a row of boxes, cards in a row are read one after the other, the
    little boxes for a tax code are in Word, the cells with a small name at their top are fields."""
    from docx import Document
    from engine import export, looks
    d = fitz.open()
    p = d.new_page(width=842, height=595)
    p.draw_rect((0, 0, 26, 595), color=None, fill=(0.2, 0.5, 0.8))
    p.insert_text((60, 60), "Antincendio", fontsize=26)
    for x, t in ((60, "Allarme"), (200, "Evacuazione"), (360, "Appello")):
        p.draw_rect((x, 100, x + 105, 140), color=None, fill=(0.1, 0.2, 0.35))
        p.insert_text((x + 14, 124), t, fontsize=12, color=(1, 1, 1))
    for x in (174, 324):
        p.insert_text((x, 124), ">", fontsize=16)
    for x, t in ((60, "42"), (320, "6"), (580, "18")):
        p.draw_rect((x, 200, x + 230, 290), color=None, fill=(0.92, 0.95, 0.97))
        p.insert_text((x + 14, 235), t, fontsize=26)
        for y, w in ((256, "persone presenti in"), (272, "media ogni giorno")):
            p.insert_text((x + 14, y), w, fontsize=12)
    p.insert_text((60, 330), "Obiettivo: scendere sotto i tre minuti.", fontsize=14)
    p.insert_text((780, 570), "4 / 18", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    t = looks.page_text(s.doc[0])
    assert t.index("42") < t.index("6\n") < t.index("18\n") < t.index("Obiettivo"), t
    export.to_docx(s, P("corso.docx"))
    w = Document(P("corso.docx"))
    fills = re.findall(r'w:fill="(\w+)"', w.element.xml)
    assert fills.count("1A3359") == 3 and fills.count("EBF2F7") == 3, fills
    d = fitz.open()
    p = d.new_page()
    for y in (100, 122, 144):
        p.draw_line((50, y), (500, y), width=0.7)
    for x in (50, 250, 500):
        p.draw_line((x, 100), (x, 144), width=0.7)
    for x, y, t in ((54, 107, "Cognome"), (254, 107, "Nome"), (54, 129, "Comune di nascita"), (254, 129, "Cittadinanza")):
        p.insert_text((x, y), t, fontsize=7)
    p.insert_text((50, 190), "Codice fiscale", fontsize=10)
    for k in range(16):
        p.draw_rect((130 + k * 15, 177, 145 + k * 15, 194), width=0.7)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("domanda.docx"))
    assert "\u2610" * 16 in "".join(q.text for q in Document(P("domanda.docx")).paragraphs)
    names = {f["name"] for f in s.detect_fields()["fields"]}
    assert {"Cognome", "Nome", "Comune di nascita", "Cittadinanza", "Codice fiscale"} <= names, names


def t_recipe_and_ward_chart():
    """A title that by chance ends where the smaller one under it does, or is in a frame, stays in the
    middle when it grows; letters set wide stay so though A and T are nearer to each other."""
    s = Session()
    d = fitz.open()
    p = d.new_page()
    small, big = "FRITTATA DI RAFANO E PATATE", "Rafanata lucana"
    font = fitz.Font("helv")
    wide = lambda t: font.text_length(t, 8.5) + sum(1.6 if t[k:k + 2] in ("AT", "TA") else 2.25 for k in range(len(t) - 1))       # noqa: E731
    end = (595.3 + wide(small)) / 2 - 1.2
    size = 26 * (wide(small) - 2.4) / fitz.get_text_length(big, "tibo", 26)
    p.insert_text((end - wide(small) + 2.4, 66), big, fontname="tibo", fontsize=size)
    x = end - wide(small)
    for k, c in enumerate(small):
        p.insert_text((x, 84), c, fontsize=8.5)
        x += font.text_length(c, 8.5) + (1.6 if small[k:k + 2] in ("AT", "TA") else 2.25)
    head = "DIARIO CLINICO"
    w = fitz.get_text_length(head, "hebo", 12)
    p.draw_rect((50, 120, 545, 142))
    p.insert_text((297.5 - w / 2, 135), head, fontname="hebo", fontsize=12)
    for y in (300, 320, 340):
        p.insert_text((297.5 - w / 2, y), "150/90")
    s.open_bytes(d.tobytes(), "x.pdf")
    find = lambda t: next(b for b in s.blocks(0)["blocks"] if b["text"].startswith(t))      # noqa: E731
    for old, new in ((small, "FRITTATA DI RAFANO E CIPOLLE"), (head, "DIARIO CLINICO DEL REPARTO")):
        s.edit_block(0, find(old[:8])["id"], new)
        box = find(new)["bbox"]
        assert abs(box[0] + box[2] - 595) < 5, (new, box)
    assert find("FRITTATA")["bbox"][2] - find("FRITTATA")["bbox"][0] > wide("FRITTATA DI RAFANO E CIPOLLE") - 8


def t_poster_and_thesis_page():
    """Words set wide are words though MuPDF breaks them only here and there; the line over the notes
    that touches the first one goes in the Word file, before it."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    font, x, said = fitz.Font("helv"), 60, "COMUNE DI PIETRAGALLA E PRO LOCO"
    for k, c in enumerate(said):
        p.insert_text((x, 60), c, fontsize=10)
        x += font.text_length(c, 10) + (0.9 if said[k:k + 2] in ("AT", "PA", "A ") else 1.5)
    p.insert_textbox((60, 100, 535, 200), "Le parlate conservano tratti di sicura origine medievale, come mostra la nota. " * 4, fontsize=11)
    p.draw_rect((60, 300.6, 200, 301.3), fill=(0, 0, 0), color=None)
    p.insert_text((60, 309), "14 Cfr. Rohlfs 1931, pp. 249-279; Fanciullo 1996, passim.", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    assert s.blocks(0)["blocks"][0]["text"] == said, s.blocks(0)["blocks"][0]["text"]
    out = P("note.docx")
    export.to_docx(s, out)
    paras = Document(out).paragraphs
    k = next(k for k, q in enumerate(paras) if q.text.startswith("14 Cfr"))
    assert any("pBdr" in q._p.xml for q in paras[k - 2:k]), "manca la linea sopra le note"


def t_payslip_and_catalogue():
    """The amounts of a payslip, with lines between its columns only and other tables above it, stay on the
    row of their name; the photographs of a price list are in their cells; a code cut at its hyphen is one."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    for x in (50, 200, 300, 400, 545):
        p.draw_line((x, 80), (x, 220))
    for x in (50, 300, 545):
        p.draw_line((x, 50), (x, 80))
    for y in (50, 80, 96, 220):
        p.draw_line((50, y), (545, y))
    p.insert_text((55, 70), "OLEARIA BRADANO", fontsize=9)
    p.insert_text((305, 70), "Novembre 2026", fontsize=9)
    for x, t in zip((55, 205, 305, 405), ("Voce", "Ore", "Trattenute", "Competenze")):
        p.insert_text((x, 91), t, fontsize=9)
    for k, row in enumerate((("Ordinaria", "26,00", "", "2.357,75"), ("Festiva", "1,00", "", "90,68"), ("Contributo", "7,00", "235,91", ""), ("Imposta", "3,00", "534,38", ""))):
        for x, t in zip((55, 205, 305, 405), row):
            p.insert_text((x, 110 + 14 * k), t, fontsize=9)
    pix = fitz.Pixmap(fitz.csRGB, (0, 0, 30, 20), False)
    pix.set_rect(pix.irect, (200, 120, 60))
    for y in (300, 320, 360, 400):
        p.draw_line((50, y), (545, y))
    for x in (50, 130, 200, 545):
        p.draw_line((x, 300), (x, 400))
    for x, t in zip((55, 135, 205), ("Foto", "Codice", "Articolo")):
        p.insert_text((x, 314), t, fontsize=9)
    for y, n, t in ((320, "1001", "Seghetto"), (360, "1014", "Disco")):
        p.insert_image((60, y + 5, 105, y + 35), pixmap=pix)
        p.insert_text((135, y + 17), "Utensile-", fontsize=9)
        p.insert_text((135, y + 29), n, fontsize=9)
        p.insert_text((205, y + 22), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("paga.docx"))
    one, two = Document(P("paga.docx")).tables
    rows = [[c.text for c in r.cells] for r in one.rows]
    assert any(r[0] == "Contributo" and "235,91" in r for r in rows), rows
    assert [r.cells[1].text for r in two.rows][1:] == ["Utensile-1001", "Utensile-1014"], [r.cells[1].text for r in two.rows]
    assert all("pic:pic" in r.cells[0]._tc.xml for r in two.rows[1:]), "mancano le fotografie"


def t_minutes_and_invoice():
    """Who signs a paper side by side: each name under its office. The address of who writes, against the
    right margin, keeps its lines when it is corrected."""
    from engine import looks as LK
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 80), "Null'altro essendovi da deliberare, la seduta termina alle ore 20:30.", fontsize=11)
    dots = "." * 28
    for y, a, b in ((150, "Il Presidente", "La Segretaria"), (166, "Vito Laurino", "Anna Pace"), (182, dots, dots)):
        for x, t in ((180, a), (410, b)):
            p.insert_text((x - fitz.get_text_length(t, fontsize=11) / 2, y), t, fontsize=11)
    who = ("Brightwater Studio LLC", "48 Harbor Street, Suite 210", "Portland, ME 04101")
    for k, t in enumerate(who):
        p.insert_text((540 - fitz.get_text_length(t, "hebo" if not k else "helv", 10), 300 + 14.4 * k), t, fontname="hebo" if not k else "helv", fontsize=10)
    text = LK.page_text(p).split("\n")
    assert next(k for k, t in enumerate(text) if "Anna Pace" in t) > next(k for k, t in enumerate(text) if "La Segretaria" in t), text
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    assert "\n".join(who) in said, said


def t_timetable_cells():
    """In a cell of a timetable the teacher under a subject as long as the name stays in the middle when it
    changes; an hour cut after its dash is one."""
    from engine import looks as LK
    d = fitz.open()
    p = d.new_page()
    for x in (50, 90, 250, 410):
        p.draw_line((x, 100), (x, 160))
    for y in (100, 130, 160):
        p.draw_line((50, y), (410, y))
    mid = lambda x, y, t, k: p.insert_text((x - fitz.get_text_length(t, fontsize=k) / 2, y), t, fontsize=k)      # noqa: E731
    mid(70, 112, "10:25\u2013", 8)
    mid(70, 124, "11:25", 8)
    mid(170, 112, "Inglese", 9.5)
    mid(170, 124, "Coppolaro", 7.5)
    mid(330, 112, "Storia", 9.5)
    mid(330, 124, "Santoro", 7.5)
    mid(170, 148, "Musica", 9.5)
    assert LK.join("10:25\u2013", "11:25") == ("10:25\u2013", ""), LK.join("10:25\u2013", "11:25")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "Coppolaro" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("Coppolaro", "Coppolaro Annamaria"))
    q = fitz.Rect(s.doc[0].search_for("Coppolaro Annamaria")[0])
    assert abs(q.x0 + q.x1 - 340) < 3, q


def t_amounts_after_dots():
    """Amounts at the end of a row of dots: each row stays one, also in Word, the amount is a cell of its own
    in Excel, and it stays under the others when what is before the dots changes."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 80), "Il mio assistito ha già versato i seguenti acconti:", fontsize=11)
    said = [("15 marzo 2026", "12.000,00"), ("2 maggio 2026", "18.500,00"), ("Totale", "30.500,00")]
    w = lambda t: fitz.get_text_length(t, fontsize=11)        # noqa: E731
    for k, (a, b) in enumerate(said):
        dots = "." * int((255 - w(a) - w(b)) / w("."))
        p.insert_text((100, 110 + 14 * k), a + dots + b, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("acconti.docx"))
    rows = [q.text for q in Document(P("acconti.docx")).paragraphs if ",00" in q.text]
    assert rows == [a + "\t" + b for a, b in said], rows
    export.to_xlsx(s, P("acconti.xlsx"))
    from openpyxl import load_workbook
    cells = [[c for c in r if c is not None] for r in load_workbook(P("acconti.xlsx")).active.iter_rows(values_only=True)]
    assert ["15 marzo 2026", 12000] in cells, cells
    b = next(b for b in s.blocks(0)["blocks"] if "maggio" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("2 maggio 2026", "2 maggio 2026, bonifico"))
    ends = [r.x1 for r in s.doc[0].search_for("500,00")] + [s.doc[0].search_for("12.000,00")[0].x1]
    assert max(ends) - min(ends) < 7, ends


def t_labels_are_no_titles():
    """The name of a thing with what it is beside it, "Total" and its amount, an address of the web are not
    proposed as bookmarks; the tax number of a firm is not a telephone."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 60), "Capitolato tecnico", fontname="hebo", fontsize=16)
    p.insert_text((60, 90), "Demolizioni", fontname="hebo", fontsize=12)
    for k, (a, b) in enumerate((("Pavimento", "Rimozione di piastrelle e massetto fino a otto centimetri."), ("Rivestimento", "Rimozione fino a due metri di altezza dal pavimento."), ("Sanitari", "Smontaggio con recupero del lavabo della committente."))):
        p.insert_text((60, 120 + 30 * k), a, fontname="hebo", fontsize=10)
        p.insert_text((170, 120 + 30 * k), b, fontsize=10)
    p.insert_text((330, 260), "Totale", fontname="hebo", fontsize=12)
    p.insert_text((480, 260), "1.163,20", fontname="hebo", fontsize=12)
    p.insert_text((60, 300), "www.esempio.example", fontname="hebo", fontsize=13)
    p.insert_text((60, 330), "C.F. 01234560776, tel. 0971 445566", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    got = [b["title"] for b in s.bookmarks_from_headings()]
    assert got == ["Capitolato tecnico", "Demolizioni"], got
    got = [h["text"] for h in s.find_sensitive(kinds=("phone",))]
    assert got == ["0971 445566"], got


def t_places_to_write_only():
    """The dots before an amount, the line over the footnotes, the lines of a chart, the borders of the rows drawn
    a cell at a time and a framed drawing are no fields; the name under the line of a signature is its label."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 50), "Totale" + "." * 60 + " 30.500,00", fontsize=11)
    for k, v in enumerate(("70", "45", "20")):                                       # a chart
        p.insert_text((55, 103 + 30 * k), v, fontsize=7)
        p.draw_line((72, 100 + 30 * k), (340, 100 + 30 * k), width=0.5)
    for y in (230, 270, 310):                                                        # rows of cells, some narrow
        p.insert_text((62, y - 6), "Voce", fontsize=9)
        for a, b in ((60, 400), (400, 440), (440, 480), (480, 540)):
            p.draw_rect((a, y, b, y + 0.75), color=None, fill=(0.9, 0.9, 0.9))
    p.draw_rect((60, 340, 250, 420), color=(0.5, 0.5, 0.5), fill=(0.87, 0.87, 0.93))
    p.draw_circle((150, 380), 25, color=None, fill=(0, 0.4, 0.8))
    p.insert_text((60, 470), "Classe ____ sez.", fontsize=8)
    p.draw_line((60, 540), (220, 540), width=0.5)
    p.insert_text((115, 552), "Il Contraente", fontsize=9)
    p.draw_line((380, 540), (540, 540), width=0.5)
    p.insert_text((443, 552), "L'Agente", fontsize=9)
    p.draw_line((60, 700), (210, 700), width=0.5)
    p.insert_text((60, 710), "1", fontsize=5)
    p.insert_text((66, 713), "Pec: studio@pec.example", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    got = sorted(f["name"] for f in s.detect_fields()["fields"])
    assert got == ["Classe", "Il Contraente", "L'Agente"], got


def t_compare_word_in_place():
    """A word put in the place of another is marked once, where it is, not also at the end of the page."""
    d = fitz.open()
    p = d.new_page()
    for k, t in enumerate(("Catalogo dei fichi", "Piante da frutto", "Fico bianco del Cilento", "Gelso nero 16,00")):
        p.insert_text((60, 80 + 40 * k), t, fontsize=14)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    s.replace_all("Piante", "Alberi")
    s.save(P("nuovo.pdf"))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    g = s.compare_with(P("nuovo.pdf"))["pages"][0]
    assert g["added"] == ["Alberi"] and g["removed"] == ["Piante"], g
    assert len(g["boxes"]) == 1 and 100 < g["boxes"][0][1] < 125, g["boxes"]


def t_fields_and_their_names():
    """A date in three parts, the name in the cell beside a far one, a coloured box under its name, a line in a frame,
    the name at the left under a line, a question with its number: each has its field and its name."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 60), "nato/a il ....../....../............", fontsize=12)
    for k, t in enumerate(("Codice fiscale", "Note")):
        p.insert_text((63, 113 + 16 * k), t, fontsize=10)
        for x0, x1 in ((60, 300), (300, 520)):
            p.draw_rect((x0, 100 + 16 * k, x1, 116 + 16 * k), width=0.7)
    p.insert_text((60, 170), "Indirizzo", fontsize=8)
    p.draw_rect((60, 175, 300, 195), color=None, fill=(0.94, 0.96, 0.95), radius=0.1)
    p.draw_rect((50, 230, 550, 320), width=0.7)
    p.draw_rect((60, 246, 68, 254), width=0.7)
    p.insert_text((74, 253), "Non si autorizza per il seguente motivo", fontsize=10)
    p.draw_line((60, 285), (540, 285), width=0.7)
    p.insert_text((60, 380), "3. Contatto di emergenza: ______________", fontsize=10)
    p.draw_line((60, 440), (260, 440), width=0.7)
    p.insert_text((60, 451), "Firma del richiedente", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    got = sorted((round(f["rect"][1]), round(f["rect"][0]), f["name"]) for f in s.detect_fields()["fields"])
    assert [n for _, _, n in got] == ["nato/a il", "nato/a il (mese)", "nato/a il (anno)", "Codice fiscale", "Note", "Indirizzo", "Non si autorizza per il seguente motivo",
                                      "Non si autorizza per il seguente motivo 2", "Contatto di emergenza", "Firma del richiedente"], got


def t_form_in_word():
    """The boxes to tick written after the words go back among them; the blanks of a form keep their place in Word
    and do not go to a new line; the line drawn after a label is a blank too."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 60), "Il sottoscritto" + "_" * 50, fontsize=12)
    p.insert_text((60, 86), "nato a" + "_" * 25 + "il" + "_" * 28 + " ", fontsize=12)
    p.insert_text((60, 140), "Matricola", fontsize=12)
    p.draw_line((130, 143), (300, 143), width=0.7)
    w = fitz.TextWriter(p.rect)
    w.append((74, 200), "originale        copia conforme        copia semplice", fontsize=12)
    w.write_text(p)
    x = [74 - 13] + [74 + fitz.get_text_length(t, fontsize=12) - 14 for t in ("originale        ", "originale        copia conforme        ")]
    for a in x:                                     # after the words, in another font
        w = fitz.TextWriter(p.rect)
        w.append((a, 200), "\u2610", font=fitz.Font("cjk"), fontsize=10)
        w.write_text(p)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    got = [b["text"] for b in s.blocks(0)["blocks"]]
    assert any(re.fullmatch(r"\u2610\s*originale\s+\u2610\s*copia conforme\s+\u2610\s*copia semplice", t) for t in got), got
    b = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("Il sott"))
    s.edit_block(0, b["bbox"], b["text"].replace("Il sottoscritto", "La persona sottoscritta"))      # the blank gives its room
    c = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("La pers"))
    assert abs(c["bbox"][2] - b["bbox"][2]) < 8, (b["bbox"], c["bbox"])
    s.undo()
    export.to_docx(s, P("modulo.docx"))
    word = Document(P("modulo.docx"))
    said = [q.text for q in word.paragraphs if q.text.strip()]
    assert any(re.fullmatch("Il sottoscritto_+", t) for t in said) and any(re.fullmatch("nato a\til_+", t) for t in said), said
    leaders = [len(q.paragraph_format.tab_stops) for q in word.paragraphs if q.text.startswith("nato")]
    assert leaders == [1], leaders
    assert any(re.match(r"Matricola\s+_+", t) for t in said), said


def t_signatures_under_columns():
    """The lines to sign on under a text in two columns stay side by side in Word; two rows of a table with lines of
    another colour and thickness under them keep each its own."""
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export
    d = fitz.open()
    p = d.new_page()
    p.insert_text((60, 60), "Quota fissa      53,20", fontsize=10)
    p.draw_line((60, 66), (535, 66), width=0.75, color=(0.8, 0.8, 0.8))
    p.insert_text((60, 78), "IVA 10%      11,68", fontsize=10)
    p.draw_line((60, 84), (535, 84), width=1.5, color=(0.2, 0.2, 0.2))
    text = "Il pagamento può essere effettuato presso gli sportelli postali oppure con addebito diretto sul conto. In caso di ritardo si applicano gli interessi. "
    p.insert_textbox((60, 120, 285, 220), text + "Per i guasti", fontsize=9, align=3)
    p.insert_textbox((310, 120, 535, 220), "è attivo un numero verde tutti i giorni. " + text, fontsize=9, align=3)
    for x, who in ((60, "Timbro dell'ufficio"), (310, "Il responsabile")):
        p.draw_line((x, 260), (x + 225, 260), width=0.7)
        p.insert_text((x + 75, 271), who, fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("firme.docx"))
    word = Document(P("firme.docx"))
    rows = [[c.text.strip() for c in r.cells if c.text.strip()] for t in word.tables for r in t.rows]
    assert ["Timbro dell'ufficio", "Il responsabile"] in rows, rows
    lines = [q._p.pPr.find(qn("w:pBdr")) for q in word.paragraphs if q.text.startswith(("Quota", "IVA"))]
    assert len(lines) == 2 and all(b is not None and b.find(qn("w:between")) is None for b in lines), lines


def t_numbers_stay_when_text_goes():
    """A text that begins where its drawing does (reportlab writes so) is not moved when the one before is rewritten."""
    d = fitz.open()
    pg = d.new_page()
    pg.insert_font(fontname="helv")
    x = d.get_new_xref()
    d.update_object(x, "<<>>")
    d.update_stream(x, b"q 1 0 0 1 60 600 cm BT 0 4 Td /helv 14 Tf (Lavori eseguiti) Tj ET Q q 1 0 0 1 60 580 cm BT /helv 12 Tf (1) Tj ET Q "
                       b"q 1 0 0 1 80 580 cm BT /helv 10 Tf 0 2 Td (sostituzione della pompa e della sua tenuta con prova di) Tj 0 -12 Td (funzionamento;) Tj ET Q")
    pg.set_contents(x)
    d.save(P("numeri.pdf"))
    s = Session()
    s.open(P("numeri.pdf"))
    assert s.translate_into("de", lambda texts, to: [t.replace("Lavori", "Arbeiten").replace("pompa", "pompaeren").replace("tenuta", "tenutaeren") for t in texts])
    words = {w[4]: w for w in s.doc[0].get_text("words")}
    assert abs(words["1"][0] - 60) < 1 and "Arbeiten" in words, words.get("1")
    assert abs(words["sostituzione"][0] - 80) < 1 and max(w[2] for w in words.values()) < 345, max(w[2] for w in words.values())


def t_pie_label_and_total():
    """A pie chart with the names on its slices, the bar code of a label as large as its page, the line over a total."""
    from docx import Document
    from engine import export
    from engine.layout import page_items
    d = fitz.open()
    pg = d.new_page()
    c = fitz.Point(200, 200)
    ends = [fitz.Point(200, 130), fitz.Point(270, 200), fitz.Point(200, 270), fitz.Point(130, 200), fitz.Point(200, 130)]
    for a, b, col in zip(ends, ends[1:], ((0, .5, .5), (.5, .1, .8), (0, 0, 1), (0, 1, 1))):
        m = a + b - c
        sh = pg.new_shape()
        sh.draw_line(c, a)
        sh.draw_curve(a, m, b)
        sh.draw_line(b, c)
        sh.finish(fill=col, color=None)
        sh.commit()
    pg.insert_text((235, 160), "Vino 45%", fontsize=10)
    pg.insert_text((120, 250), "Olio 30%", fontsize=10)
    pg.insert_text((60, 400), "Manodopera", fontsize=10)
    pg.insert_text((380, 400), "42,00", fontsize=10)
    pg.insert_text((480, 400), "199,50", fontsize=10)
    pg.insert_text((345, 400), "4.75", fontsize=10)
    pg.draw_line((370, 405), (515, 405), width=1)
    pg.insert_text((480, 418), "340,00", fontsize=10)
    d.save(P("torta.pdf"))
    s = Session()
    s.open(P("torta.pdf"))
    items = page_items(s, 0)[0]
    assert any(it["kind"] == "image" and fitz.Rect(it["bbox"]).contains(fitz.Rect(140, 140, 260, 260)) for it in items), [(it["kind"], it["bbox"]) for it in items]
    export.to_docx(s, P("torta.docx"))
    text = "\n".join(p.text for p in Document(P("torta.docx")).paragraphs)
    assert "Vino" not in text and "__" not in text and "199,50" in text, text

    d = fitz.open()
    pg = d.new_page(width=284, height=425)
    pg.draw_rect((11, 11, 273, 414), width=1.2)
    for y in (91, 193, 312):
        pg.draw_line((11, y), (273, y), width=1.2)
    pg.insert_text((23, 60), "CORRIERE", fontsize=22)
    pg.insert_text((23, 110), "Azienda Agricola Rotondaro", fontsize=10)
    pg.insert_text((23, 220), "Giulia Sabatelli", fontsize=14)
    for k in range(30):
        pg.draw_rect((40 + k * 5, 329, 42 + k * 5 + k % 3, 380), color=None, fill=(0, 0, 0))
    pg.insert_text((90, 397), "PK 0098 1234 56 IT", fontsize=10)
    d.save(P("strisce.pdf"))
    s = Session()
    s.open(P("strisce.pdf"))
    assert sum(it["kind"] == "image" for it in page_items(s, 0)[0]) == 1        # the bars are one picture, also without a table
    pg.draw_line((183, 11), (183, 91), width=1.2)
    pg.insert_text((205, 65), "24", fontsize=40)
    d.save(P("etichetta.pdf"))
    s = Session()
    s.open(P("etichetta.pdf"))
    export.to_docx(s, P("etichetta.docx"))
    w = Document(P("etichetta.docx"))
    assert len(w.inline_shapes) == 1 or "pic:pic" in w.element.xml, "bar code"
    assert "pgBorders" not in w.element.xml and w.sections[0].top_margin.pt < 14, w.sections[0].top_margin.pt
    assert export._cell("+20,9%")[0] == 0.209 and export._cell("+39 0971 123")[0] == "+39 0971 123"


def t_other_makers():
    """How other programs draw: a border as a box behind a narrow opening, the numbers of a list after its text, a chart on its grid."""
    from docx import Document
    from engine import export, fonts
    from engine.layout import page_items
    d = fitz.open()
    pg = d.new_page()
    pg.insert_font(fontname="helv")
    x = d.get_new_xref()
    d.update_object(x, "<<>>")
    items = ("comprare un furgone;", "aprire la mensa il sabato;", "formare i nuovi volontari.")
    text = "".join("BT /helv 11 Tf 90 %d Td (%s) Tj ET " % (640 - 16 * k, t) for k, t in enumerate(items))
    text += "".join("BT /helv 11 Tf 74 %d Td (%d.) Tj ET " % (640 - 16 * k, k + 1) for k in range(3))
    d.update_stream(x, ("q 60 700 460 3 re W n 0.5 0.1 0.2 rg 60 700 460 32 re f Q BT /helv 20 Tf 60 710 Td (Bilancio sociale 2026) Tj ET " + text).encode())
    pg.set_contents(x)
    for k in range(6):                              # the grid of a chart with its line
        pg.draw_line((100 + k * 40, 300), (100 + k * 40, 450), color=(.7, .7, .7), width=.8)
        pg.draw_line((100, 300 + k * 30), (300, 300 + k * 30), color=(.7, .7, .7), width=.8)
        pg.insert_text((80, 303 + k * 30), str(900 - k * 100), fontsize=8)
        pg.insert_text((94 + k * 40, 462), ("gen", "feb", "mar", "apr", "mag", "giu")[k], fontsize=8)
    pg.draw_polyline([(100, 310), (140, 330), (180, 390), (220, 410), (260, 440), (300, 445)], color=(0, .4, .7), width=1.5)
    for k, row in enumerate((("Prova", "L (m)", "T (s)", "g (m/s)"), ("Prima", "0,50", "1,42", "9,79"), ("Terza", "1,20", "2,20", "9,81"))):
        for at, t in zip((100, 172, 204, 244), row):
            pg.insert_text((at - (fitz.get_text_length(t, fontsize=10) if at > 100 else 0), 550 + k * 18), t, fontsize=10)
    d.save(P("altri.pdf"))
    s = Session()
    s.open(P("altri.pdf"))
    got = [b["text"] for b in s.blocks(0)["blocks"]]
    assert all(any(re.search(rf"{k + 1}\.\s{t}", b) for b in got) for k, t in enumerate(items)), got
    kinds = [it["kind"] for it in page_items(s, 0)[0]]
    assert "table" not in kinds and "image" in kinds, kinds
    export.to_docx(s, P("altri.docx"))
    w = Document(P("altri.docx"))
    text = [q.text for q in w.paragraphs]
    assert "Bilancio sociale 2026" in text and "w:shd" not in w.element.xml, text
    s.edit_block(0, next(b["bbox"] for b in s.blocks(0)["blocks"] if "furgone" in b["text"]), next(t for t in got if "furgone" in t).replace("furgone", "furgoncino"))
    at = {q[4]: q for q in s.doc[0].get_text("words")}
    assert abs(at["comprare"][0] - 90) < 1 and abs(at["comprare"][3] - at["1."][3]) < 2 and at["furgoncino;"][3] < at["aprire"][1] + 4, at["comprare"]
    line = next(g for g in s.graphics(0) if abs(g["bbox"][2] - g["bbox"][0] - 460) < 2)
    assert line["bbox"][3] - line["bbox"][1] < 5, line      # the border alone, without the title over it
    d = fitz.open()
    pg = d.new_page()
    for k, t in enumerate(("Spett.le", "Officine Grieco S.n.c.", "Zona industriale 7")):
        pg.insert_text((540 - fitz.get_text_length(t, fontsize=10), 60 + 14 * k), t, fontsize=10)
    d.save(P("indirizzo.pdf"))
    a = Session()
    a.open(P("indirizzo.pdf"))
    a.translate_into("de", lambda texts, to: [t.replace("Officine Grieco", "Mechanische Werkstatt Grieco") for t in texts])
    words = [q for q in a.doc[0].get_text("words")]
    assert len({round(q[1]) for q in words}) == 3 and abs(max(q[2] for q in words) - 540) < 1.5, words
    sizes = {round(x["size"], 1) for b in a.doc[0].get_text("dict")["blocks"] for l in b["lines"] for x in l["spans"] if x["text"].strip()}
    assert sizes == {10.0}, sizes
    assert fonts.family_key("DejaVuSansMono") == "courier" and fonts.family_key("MonotypeCorsiva") != "courier"
    assert export._cell("\u2212\u20ac 9.120")[0] == -9120
    rows = [r for r in export._layout_rows(s.doc[0], []) if r and "0,50" in r]
    assert rows and "1,42" in rows[0], rows


def t_faces_and_formulas():
    """A sign beyond the first 65536 (a face, the letter of a formula) is found and copied as it was written."""
    from engine import convert
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((60, 80), "Ci vediamo alle otto", fontsize=12)
    d.save(P("faccina.pdf"))
    s = Session()
    s.open(P("faccina.pdf"))
    s.edit_block(0, s.blocks(0)["blocks"][0]["bbox"], "Ci vediamo alle nove \U0001f600 \U0001d454")
    said = s.doc[0].get_text()
    assert "\U0001d454" in said and "\U0001f600" in said, ascii(said)
    s.save_copy(P("faccina2.pdf")) if hasattr(s, "save_copy") else s.doc.save(P("faccina2.pdf"))
    assert "\U0001d454" in fitz.open(P("faccina2.pdf"))[0].get_text()
    with open(P("faccina.html"), "w", encoding="utf-8") as f:
        f.write("<meta charset=utf-8><p>ciao \U0001f600 \U0001d454 a tutti</p>")
    out = convert.html_to_pdf(open(P("faccina.html"), encoding="utf-8").read())
    out = out if isinstance(out, fitz.Document) else fitz.open(stream=out, filetype="pdf") if isinstance(out, bytes) else fitz.open(out)
    assert "\U0001f600 \U0001d454" in out[0].get_text(), ascii(out[0].get_text())


def t_ticked_boxes():
    """The boxes ticked and the choices made on a form are still so in the other formats."""
    from engine import export
    import docx, openpyxl
    d = fitz.open()
    pg = d.new_page()
    blue, gray = (0, 0.46, 1), (0.46, 0.46, 0.46)
    def box(x, y, on):
        pg.draw_rect(fitz.Rect(x, y, x + 10, y + 10), color=gray, fill=blue if on else (1, 1, 1), width=0.7)
        if on:
            pg.draw_polyline([(x + 2, y + 5), (x + 4, y + 7.5), (x + 8, y + 2.5)], color=(1, 1, 1), width=1.5)
    def ring(x, y, on):
        pg.draw_circle((x + 5, y + 5), 4.5, color=gray, width=0.7)
        if on:
            pg.draw_circle((x + 5, y + 5), 2.8, color=None, fill=blue)
    box(60, 91, True); pg.insert_text((75, 100), "Accetto le condizioni")
    box(60, 121, False); pg.insert_text((75, 130), "Desidero la newsletter")
    pg.insert_text((60, 160), "Pagamento:")
    for x, t, on in ((130, "contanti", False), (200, "carta", True), (260, "bonifico", False)):
        ring(x, 151, on)
        pg.insert_text((x + 14, 160), t)
    for x in (60, 80, 160, 260):
        pg.draw_line((x, 200), (x, 240))
    for y in (200, 220, 240):
        pg.draw_line((60, y), (260, y))
    for k, t in enumerate(("Vaccini", "Allergie")):
        box(65, 205 + 20 * k, k == 0)
        pg.insert_text((85, 214 + 20 * k), t)
        ring(170, 205 + 20 * k, k == 0); pg.insert_text((184, 214 + 20 * k), "no")
        ring(210, 205 + 20 * k, k == 1); pg.insert_text((224, 214 + 20 * k), "boh")
    pg.insert_text((60, 300), "[1] Allen, Crop evapotranspiration, 1998.", fontsize=9)
    pg.insert_text((60, 311), "[2] Rossi, La vite in Basilicata, 2019.", fontsize=9)
    d.save(P("spunte.pdf"))
    q = Session()
    q.open(P("spunte.pdf"))
    q.export_text(P("spunte.txt"))
    with open(P("spunte.txt"), encoding="utf-8") as f:
        said = f.read()
    for t in ("☑ Accetto le condizioni", "☐ Desidero la newsletter", "○ contanti", "● carta", "○ bonifico", "● no", "● boh"):
        assert t in said, (t, said)
    export.to_docx(q, P("spunte.docx"))
    w = docx.Document(P("spunte.docx"))
    said = [p.text for p in w.paragraphs]
    assert any(re.fullmatch(r"☑\sAccetto le condizioni", t) for t in said) and any(re.fullmatch(r"☐\sDesidero la newsletter", t) for t in said), said
    assert any(re.search(r"○\s*contanti\s+●\s*carta\s+○\s*bonifico", t) for t in said), said
    assert any(t.startswith("[1]") for t in said) and any(t.startswith("[2]") for t in said), said
    rows = [[c.text for c in r.cells] for t in w.tables for r in t.rows]
    assert [r[:2] for r in rows] == [["☑", "Vaccini"], ["☐", "Allergie"]] and re.search(r"●\s*no\s+○\s*boh", rows[0][2]) and re.search(r"○\s*no\s+●\s*boh", rows[1][2]), rows
    export.to_xlsx(q, P("spunte.xlsx"))
    said = [str(c) for ws in openpyxl.load_workbook(P("spunte.xlsx")) for r in ws.iter_rows(values_only=True) for c in r if c]
    assert "☑" in said and any("●" in t and "boh" in t for t in said), said


def t_letter_by_turns():
    """Who a letter is for, on the right between who writes and the subject, stays there and stays on the right."""
    from engine import export
    import docx
    d = fitz.open()
    pg = d.new_page()
    def right(x, y, t, size=11, font="tiro"):
        pg.insert_text((x - fitz.get_text_length(t, font, size), y), t, fontsize=size, fontname=font)
    for k, t in enumerate(("Cooperativa Agrumi del Metaponto", "Contrada Pizzica 12", "75025 Policoro (MT)")):
        pg.insert_text((71, 80 + 14.7 * k), t, fontname="tiro")
    right(524, 80, "Policoro, 14 dicembre 2026")
    for k, (t, out) in enumerate((("Alla cortese attenzione di", 0), ("dott.ssa Carmela Viggiano", 0), ("Direzione Acquisti", 0), ("Mercati del Sud S.p.A.", 2.5), ("Via Napoli 200, 70123 Bari", 0))):
        right(524 + out, 157 + 14.7 * k, t)
    pg.insert_text((71, 266), "Oggetto: clementine per gennaio", fontname="tibo")
    for k, t in enumerate(("facciamo seguito al nostro incontro di Matera per confermare la disponibilit\u00e0 di 18 tonnellate di", "clementine della variet\u00e0 Comune, raccolte tra il 7 e il 20 gennaio. La merce \u00e8 certificata IGP.")):
        pg.insert_text((71, 300 + 14.7 * k), t, fontname="tiro", fontsize=10.6)
    right(524, 400, "Il presidente")
    right(524, 414.7, "Nicola Cospito", font="tiit")
    d.save(P("lettera.pdf"))
    q = Session()
    q.open(P("lettera.pdf"))
    b = next(b for b in q.blocks(0)["blocks"] if "Carmela" in b["text"])
    assert b["text"].count("\n") == 4, b["text"]
    export.to_docx(q, P("lettera.docx"))
    ps = docx.Document(P("lettera.docx")).paragraphs
    said = [p.text for p in ps]
    k = {t: next(n for n, s in enumerate(said) if t in s) for t in ("Policoro (MT)", "Carmela", "Oggetto")}
    assert k["Policoro (MT)"] < k["Carmela"] < k["Oggetto"] and int(ps[k["Carmela"]].alignment or 0) == 2, said
    q.edit_block(0, b["bbox"], b["text"].replace("Alla cortese attenzione di", "Alla cortese attenzione della gentile"))
    b = next(b for b in q.blocks(0)["blocks"] if "Cospito" in b["text"])
    q.edit_block(0, b["bbox"], b["text"].replace("Nicola", "Nicola Maria"))
    words = q.doc[0].get_text("words")
    ends = {w[4]: w[2] for w in words}
    assert len({round(w[3]) for w in words if w[4] in ("Alla", "gentile")}) == 1 and 522 < ends["gentile"] < 528 and 522 < ends["Cospito"] < 526, ends


def t_space_with_its_size():
    """The space after a big letter stays as wide when another word is blacked out; a word cut at the end of a line is not a change."""
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((60, 300), "Corso a Melfi", fontsize=14)
    pg.insert_text((60, 340), "una prova di dodici ton-", fontsize=12)
    pg.insert_text((60, 356), "nellate di frutta scelta.", fontsize=12)
    x = d.get_new_xref()
    d.update_object(x, "<<>>")
    d.update_stream(x, pg.read_contents() + b"\nBT /helv 40 Tf 1 0 0 1 100 700 Tm [(A) -900] TJ /helv 20 Tf (TTES) Tj [-100 (TATO) 300] TJ ET\n")
    pg.set_contents(x)
    d.save(P("spazio.pdf"))
    q = Session()
    q.open(P("spazio.pdf"))
    at = lambda: [[round(c[2][0], 1) for c in t["chars"]] for t in q.doc[0].get_texttrace() if t["size"] > 15]       # noqa: E731
    was = sum(at(), [])
    q.redact([{"page": h["page"], "bbox": h["bbox"]} for h in q.find_sensitive(term="Melfi")])
    now = sum(at(), [])
    assert len(was) == 9 and all(abs(a - b) < 0.2 for a, b in zip(was, now)), (was, now)
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((60, 300), "Corso a Matera", fontsize=14)
    pg.insert_text((60, 340), "una prova di dodici", fontsize=12)
    pg.insert_text((60, 356), "tonnellate di frutta scelta.", fontsize=12)
    d.save(P("spazio2.pdf"))
    q = Session()
    q.open(P("spazio2.pdf"))
    e = fitz.open()
    pg = e.new_page()
    pg.insert_text((60, 300), "Corso a Melfi", fontsize=14)
    pg.insert_text((60, 340), "una prova di dodici ton-", fontsize=12)
    pg.insert_text((60, 356), "nellate di frutta scelta.", fontsize=12)
    e.save(P("spazio3.pdf"))
    got = q.compare_with(P("spazio3.pdf"))["pages"][0]
    assert got["added"] == ["Melfi"] and got["removed"] == ["Matera"], got


def t_newspaper_page():
    """A page of a newspaper: the strip under all the columns is read last, the big first letter stays with its
    paragraph, a dotted line stays dotted in Word; a line with a triangle before it is an item of its own."""
    from engine import layout, looks
    d = fitz.open()
    pg = d.new_page()
    words = ["prima", "seconda", "terza"]
    for k, x in enumerate((50, 220, 390)):
        for n in range(8):
            pg.insert_text((x, 120 + n * 12), f"riga {n} della {words[k]} colonna qui", fontsize=9)
        if k:
            pg.draw_line((x - 12, 110), (x - 12, 208), color=(.6, .6, .6), width=.5)
    pg.draw_rect((50, 222, 540, 250), color=None, fill=(.93, .93, .93))
    pg.insert_text((58, 239), "Meteo: sabato sereno, domenica pioggia", fontsize=9)
    pg.draw_line((50, 300), (540, 300), dashes="[1 2] 0", width=1)
    pg.insert_text((50, 340), "Analisi delle liste di attesa.", fontsize=10)
    pg.insert_text((50, 353), "> riduzione dei tempi", fontsize=10)
    d.save(P("giornale.pdf"))
    s = Session()
    s.open(P("giornale.pdf"))
    text = looks.page_text(s.doc[0])
    assert text.index("riga 7 della terza") < text.index("Meteo") < text.index("Analisi"), text
    rules = [i for i in layout.page_items(s, 0)[0] if i["kind"] == "rule"]
    assert any(i.get("dots") for i in rules), rules
    look = {"size": 9.5, "flags": 4, "color": 0, "font": "Times"}
    big = {"spans": [dict(look, text="L", size=28), dict(look, text="a sagra della castagna")]}
    assert looks.MARK.match("\u25b7 riduzione") and not looks.odd(big, {"spans": [dict(look, text="torna in paese")]})


def t_quiz_and_data_sheet():
    """The questions of a quiz in two columns are read down; labels and values row by row; a phone number is a line of
    its own; C with a small 9 nearly as large stays so; the line to sign on in Word is as wide as on the page."""
    from engine import looks, zones
    d = fitz.open()
    pg = d.new_page()
    for k, x in enumerate((50, 320)):
        for n in range(2):
            pg.insert_text((x, 100 + n * 70), f"{k * 2 + n + 1}. Domanda numero {'abcd'[k * 2 + n]}?", fontsize=11, fontname="hebo")
            for i in range(3):
                pg.insert_text((x + 12, 116 + n * 70 + i * 15), f"Risposta {'xyz'[i]}", fontsize=11)
    for i, (a, b) in enumerate((("Nome commerciale", "Lucido 5 L"), ("Codice prodotto", "LP-0500"), ("Fornitore", "Chimica del Sele Srl, 84025 Eboli (SA)"), ("Tel. emergenza", "+39 089 000000 (24 ore)"))):
        pg.insert_text((50, 300 + i * 13.5), a, fontsize=9.5)
        pg.insert_text((180, 300 + i * 13.5), b, fontsize=9.5)
    pg.insert_text((50, 400), "Alcol etossilato C", fontsize=9.5)
    pg.insert_text((50 + fitz.get_text_length("Alcol etossilato C", fontsize=9.5), 404.5), "9", fontsize=9)
    d.save(P("quiz.pdf"))
    s = Session()
    s.open(P("quiz.pdf"))
    text = looks.page_text(s.doc[0])
    assert [text.index(f"{n}. Domanda") for n in (1, 2, 3, 4)] == sorted(text.index(f"{n}. Domanda") for n in (1, 2, 3, 4)), text
    assert "Fornitore\tChimica" in text and "Tel. emergenza\t+39" in text, text
    pieces = [(sp["text"], sp, None) for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for sp in l["spans"] if l["bbox"][1] > 380]
    assert [k for k, _ in looks.script(pieces)] == ["", "sub"], pieces
    assert tuple(zones._whole([{"bbox": [115, 404, 180, 418]}, {"bbox": [51, 454, 235, 454]}])) == (51, 404, 235, 454)


def t_heads_over_paragraphs():
    """A title in bold right over its paragraph is a title also when they are one block; no field on the line from a
    dish to its price, in a chart, on the day without a turn of a table that is all written."""
    d = fitz.open()
    pg = d.new_page()
    y = 80
    for name in ("A - Finalita", "B - Beneficiari", "C - Termini"):
        pg.insert_text((60, y), name, fontsize=10, fontname="hebo")
        for k in range(3):
            pg.insert_text((60, y + 12 + k * 11.5), "La Regione sostiene le microimprese del territorio con dei contributi"[:69 - k], fontsize=9.5)
        y += 70
    for i, (a, b) in enumerate((("Strascinati", "11,00"), ("Lagane e ceci", "9,50"))):
        pg.insert_text((60, 320 + i * 24), a, fontsize=11)
        pg.insert_text((400, 320 + i * 24), b, fontsize=11)
        pg.draw_line((64 + fitz.get_text_length(a, fontsize=11), 321 + i * 24), (396, 321 + i * 24), width=.6)
    pg.insert_text((60, 390), "Importo", fontsize=11)
    pg.draw_line((104, 391), (200, 391))
    pg.draw_rect((60, 420, 270, 520))
    pg.insert_text((60, 416), "Uffici", fontsize=9)
    for k in range(3):
        pg.draw_rect((60, 430 + k * 30, 120 + k * 40, 450 + k * 30), color=None, fill=(.1, .4, .7))
    for r in range(4):
        for c in range(5):
            box = fitz.Rect(60 + c * 90, 560 + r * 22, 150 + c * 90, 582 + r * 22)
            pg.draw_rect(box)
            if (r, c) != (2, 3):
                pg.insert_text(box.tl + (4, 15), "Riposo", fontsize=9)
    d.save(P("titoli_corpo.pdf"))
    s = Session()
    s.open(P("titoli_corpo.pdf"))
    got = [o["title"] for o in s.bookmarks_from_headings()]
    assert got == ["A - Finalita", "B - Beneficiari", "C - Termini"], got
    got = [f["name"] for f in s.detect_fields()["fields"]]
    assert got == ["Importo"], got


def t_two_tables_abreast():
    """Two tables side by side are read one after the other; a line written upwards is one cell in Excel; what is under
    two columns, one after the other in Word, does not go to a second page; a label before a large name is not raised."""
    from docx import Document
    from openpyxl import load_workbook

    from engine import export, looks
    d = fitz.open()
    pg = d.new_page()
    for x, rows in ((50, [("Ora", "Partita"), ("15:00", "Lauria - Rivello"), ("16:00", "Trecchina - Nemoli"), ("17:00", "Maratea - Lagonegro")]),
                    (330, [("N", "Squadra"), ("1", "Lagonegro"), ("2", "Lauria"), ("3", "Trecchina"), ("4", "Nemoli")])):
        for r, (a, b) in enumerate(rows):
            if not r:
                for u, v in ((0, 55), (55, 220)):
                    pg.draw_rect((x + u, 100, x + v, 118), color=(1, 1, 1), fill=(.1, .35, .1), width=.5)
            pg.insert_text((x + 4, 113 + r * 18), a, fontsize=10, color=(1, 1, 1) if not r else (0, 0, 0))
            pg.insert_text((x + 60, 113 + r * 18), b, fontsize=10, color=(1, 1, 1) if not r else (0, 0, 0))
            for u, v in ((0, 55), (55, 220)):
                pg.draw_rect((x + u, 100 + r * 18, x + v, 118 + r * 18), width=.5)
    d.save(P("due_tabelle.pdf"))
    s = Session()
    s.open(P("due_tabelle.pdf"))
    text = looks.page_text(s.doc[0])
    assert text.index("Maratea - Lagonegro") < text.index("Squadra") and "1\tLagonegro" in text, text
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((50, 60), "Condizioni generali", fontsize=14)
    pg.insert_text((560, 500), "Lucania Viaggi - licenza 12/2004", fontsize=7, rotate=90)
    for x in (50, 310):
        for k in range(3):
            pg.insert_text((x, 100 + k * 100), f"{k + 1}. Oggetto", fontsize=9, fontname="hebo")
            pg.insert_textbox((x, 104 + k * 100, x + 235, 190 + k * 100), "Il Fornitore si impegna a somministrare energia elettrica presso il punto di prelievo indicato dal Cliente, secondo le condizioni qui riportate e nel rispetto della normativa vigente.", fontsize=9, align=3)
    pg.insert_text((290, 815), "1/1", fontsize=8)
    d.save(P("condizioni.pdf"))
    s = Session()
    s.open(P("condizioni.pdf"))
    export.to_xlsx(s, P("condizioni.xlsx"))
    cells = [c for w in load_workbook(P("condizioni.xlsx")) for r in w.iter_rows(values_only=True) for c in r if c]
    assert "Lucania Viaggi - licenza 12/2004" in cells, cells
    export.to_docx(s, P("condizioni.docx"))
    last = next(q for q in Document(P("condizioni.docx")).paragraphs if q.text.strip() == "1/1")
    assert last.paragraph_format.space_before.pt < 380, last.paragraph_format.space_before.pt
    look = lambda size, y: {"size": size, "origin": (0, y), "flags": 0}                        # noqa: E731
    got = [k for k, _ in looks.script([("Nome", look(10, 51.7), None), (" ", look(16, 51.7), None), ("Franca Lauria", look(16, 57), None)])]
    assert got == ["", "super", ""] or got == ["", "", ""], got


def t_index_voices_and_request():
    """An index with the numbers of the chapters set apart and "\u2060" before those of the pages; a list of names in bold
    with what they do; whom a request is for, beside the box of the stamp; the names of the columns on a dark strip."""
    from docx import Document

    from engine import export, looks
    assert looks.shown("a . . . \u20602") == "a . . . 2" and looks.LED.search("Sede . . . . . . . \u20602")
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((230, 60), "dell'associazione di promozione", fontsize=14)
    pg.insert_text((250, 78), "Radici Lucane", fontsize=14)
    for k, (n, x, t) in enumerate((("I", 50, "Disposizioni generali"), ("I.1", 68, "Denominazione e sede"), ("II", 50, "Soci"))):
        dots, y = " . ", 120 + k * 14.5
        while fitz.get_text_length(t + dots, fontsize=10) < 520 - x - 25:
            dots += ". "
        pg.insert_text((x, y), n, fontsize=10)
        pg.insert_text((x + 22, y), t + dots, fontsize=10)
        pg.insert_text((535, y), "2", fontsize=10)
    pg.insert_text((50, 300), "Il consiglio e composto da cinque membri e resta in carica tre anni. Elegge tra i suoi soci piu anziani:", fontsize=10)
    for k, (n, t) in enumerate((("Presidente", "rappresenta l'associazione di fronte ai terzi."), ("Segretario", "tiene il libro dei soci e i verbali."), ("Tesoriere", "cura la cassa e prepara il bilancio."))):
        pg.insert_text((50, 314 + k * 14), n, fontsize=10, fontname="hebo")
        pg.insert_text((50 + fitz.get_text_length(n, "hebo", 10) + 6, 314 + k * 14), t, fontsize=10)
    d.save(P("statuto.pdf"))
    s = Session()
    s.open(P("statuto.pdf"))
    export.to_docx(s, P("statuto.docx"))
    said = [p.text for p in Document(P("statuto.docx")).paragraphs]
    assert "I.1\tDenominazione e sede\t2" in said and "II\tSoci\t2" in said, said
    assert any(t.startswith("Presidente") for t in said) and any(t.startswith("Tesoriere") for t in said), said
    assert any("anziani:\nPresidente" in b["text"] for b in s.blocks(0)["blocks"]), s.blocks(0)["blocks"]
    assert not any("Radici" in t["title"] for t in s.bookmarks_from_headings())
    d = fitz.open()
    pg = d.new_page()
    pg.draw_rect((50, 40, 140, 120), width=.7)
    pg.insert_text((68, 80), "Marca da bollo", fontsize=8)
    for k, t in enumerate(("Al Comune di Pisticci", "Ufficio Tributi", "75015 Pisticci (MT)")):
        pg.insert_text((545 - fitz.get_text_length(t, "tiro", 11), 60 + k * 17), t, fontsize=11, fontname="tiro")
    pg.insert_text((50, 200), "nato il ..../..../........ a Matera", fontsize=11, fontname="tiro")
    pg.insert_text((50, 220), "[ ] doppio versamento", fontsize=11, fontname="tiro")
    d.save(P("istanza.pdf"))
    s = Session()
    s.open(P("istanza.pdf"))
    got = [(f["name"], f["kind"]) for f in s.detect_fields()["fields"]]
    assert ("nato il", "text") in got and ("nato il (anno)", "text") in got and ("doppio versamento", "checkbox") in got, got
    export.to_docx(s, P("istanza.docx"))
    row = Document(P("istanza.docx")).tables[0].rows[0].cells
    wide = next(c.width.pt for c in row if "Pisticci" in c.text)
    assert wide > fitz.get_text_length("Al Comune di Pisticci", "tiro", 11) + 15, wide
    d = fitz.open()
    for n in range(3):
        pg = d.new_page(width=842, height=595)
        pg.insert_text((50, 35), "Inventario di magazzino", fontsize=13)
        pg.draw_rect((50, 54, 792, 72), color=None, fill=(.2, .28, .31))
        for k in range(12):
            for x, t in ((56, "Codice"), (156, "Descrizione"), (500, "Giacenza"), (700, "Valore")):
                pg.insert_text((x, 67 + k * 18), t if not k else f"{t[:3]}-{n}{k:02}", fontsize=8, color=(1, 1, 1) if not k else (0, 0, 0))
            pg.draw_line((50, 72 + k * 18), (792, 72 + k * 18), width=.4, color=(.8, .8, .8))
    d.save(P("inventario.pdf"))
    s = Session()
    s.open(P("inventario.pdf"))
    export.to_docx(s, P("inventario.docx"))
    word = Document(P("inventario.docx"))
    heads = [c for t in word.tables for c in t._cells if "Giacenza" in c.text]
    assert len(heads) == 3 and all("33474F" in c._tc.xml for c in heads) and "Inventario" in word.sections[0].header.paragraphs[0].text, len(heads)


def t_song_script_and_register():
    """The chords over the words of a song, how something is said in a script, two framed boxes side by side with a line
    along both, names and values line after line, a row of marks: each in its place in Word and in the plain text."""
    from docx import Document

    from engine import export, looks, storage
    d = fitz.open()
    pg = d.new_page()
    for k, (c, t) in enumerate((("G           D", "Scende la strada verso il mare"), ("Em          C", "tra le ginestre e il vento lieve"), ("G    D    Em7    (x2)", "porta con me un vecchio amore"))):
        pg.insert_text((50, 60 + k * 25), c, fontsize=10, fontname="cobo", color=(.7, .1, .1))
        pg.insert_text((50, 71 + k * 25), t, fontsize=10, fontname="cour")
    pg.insert_text((250, 200), "ROSA", fontsize=11, fontname="tiro")
    pg.insert_text((210, 212), "(senza voltarsi)", fontsize=11, fontname="tiro")
    for k, t in enumerate(("Il pane esce tra venti minuti,", "e tu sei sempre arrivato qui", "quando era ancora caldo.")):
        pg.insert_text((160, 224 + k * 12), t, fontsize=11, fontname="tiro")
    pg.insert_text((50, 280), "Luca guarda l'orologio, poi la sedia accanto alla credenza. Si siede e aspetta.", fontsize=10, fontname="tiro")
    for x in (50, 300):
        pg.draw_rect((x, 320, x + 250, 420), width=.8)
        for k, t in enumerate(("Denominazione: Edil Basento S.r.l.", "Indirizzo: Zona Industriale lotto 7", "Comune: Tito", "Cap: 85050")):
            pg.insert_text((x + 6, 336 + k * 15), t, fontsize=10)
    for y in (320, 420):
        pg.draw_line((50, y), (550, y), width=.8)
    d.save(P("canzone.pdf"))
    s = Session()
    s.open(P("canzone.pdf"))
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    assert not any("(x2) porta" in t or "voltarsi) Il" in t for t in texts), texts
    export.to_docx(s, P("canzone.docx"))
    word = Document(P("canzone.docx"))
    said = [p.text for p in word.paragraphs]
    assert "Scende la strada verso il mare" in said and "(senza voltarsi)" in said, said
    talk = next(p for p in word.paragraphs if p.text.startswith("Il pane"))
    assert talk.paragraph_format.right_indent and talk.paragraph_format.right_indent.pt > 150, said
    row = next(t for t in word.tables if "Basento" in t._tbl.xml).rows[0].cells
    assert len({id(c._tc) for c in row if "Basento" in c.text}) == 2 and "Comune: Tito" in [p.text for p in row[0].paragraphs], [c.text for c in row]
    d = fitz.open()
    pg = d.new_page(width=842, height=595)
    for r in range(4):
        for k in range(31):
            if k % 7 != 5:
                pg.insert_text((190 + k * 19, 100 + r * 18), "PAR"[(k * 5 + r * r) % 11 % 3], fontsize=8)
        pg.insert_text((50, 100 + r * 18), f"{r + 1}", fontsize=8)
        pg.insert_text((70, 100 + r * 18), "Carlomagno Sofia", fontsize=8)
        pg.insert_text((790, 100 + r * 18), "3", fontsize=8)
        pg.insert_text((809, 100 + r * 18), "2", fontsize=8)
    rows = looks.page_text(pg).split("\n")
    assert len(rows) == 4 and all(len(t.split("\t")) == 31 for t in rows), rows
    assert "IndexError" not in storage.friendly(IndexError("page 1 not in document"))


def t_two_lines_in_the_middle_of_a_box():
    """The name and the job in a box of a chart stay in the middle when they change; a text that begins before the
    margin of the page keeps its place in Word."""
    from docx import Document

    from engine import export
    d = fitz.open()
    pg = d.new_page(width=600, height=290)
    pg.draw_rect((200, 100, 330, 136), width=1)
    for t, y, f in (("Anna Cirigliano", 115, "hebo"), ("Direttrice generale", 127, "helv")):
        pg.insert_text((265 - fitz.get_text_length(t, f, 9) / 2, y), t, fontsize=9, fontname=f)
    pg.insert_text((9, 40), "IMPORTO IN LETTERE", fontsize=7)
    pg.insert_text((9, 60), "Il versamento va fatto entro il 31 dicembre in un ufficio postale o in tabaccheria, portando con se questo bollettino gia compilato.", fontsize=9)
    d.save(P("riquadro.pdf"))
    s = Session()
    s.open(P("riquadro.pdf"))
    b = next(b for b in s.blocks(0)["blocks"] if "Cirigliano" in b["text"])
    s.edit_block(0, b["id"], "Anna Ciriglianeren\nDirettriceren generaleren")
    box = [w for w in s.doc[0].get_text("words") if w[1] > 90]
    for word in ("Ciriglianeren", "generaleren"):
        row = [w for w in box if abs(w[3] - next(v for v in box if v[4] == word)[3]) < 3]
        assert abs(min(w[0] for w in row) + max(w[2] for w in row) - 530) < 2, row
    export.to_docx(s, P("riquadro.docx"))
    para = next(p for p in Document(P("riquadro.docx")).paragraphs if "IMPORTO" in p.text)
    assert para.paragraph_format.left_indent and para.paragraph_format.left_indent.pt < -5, para.paragraph_format.left_indent
    d = fitz.open()                                 # the boxes of a code, that a browser draws as many lines
    pg = d.new_page()
    pg.insert_text((50, 74), "Codice fiscale", fontsize=10)
    for k in range(16):
        pg.draw_rect((130 + k * 12, 60, 130.7 + k * 12, 78), color=None, fill=(.5, .5, .5))
        for y in (60, 77.3):
            pg.draw_rect((130 + k * 12, y, 142 + k * 12, y + .7), color=None, fill=(.5, .5, .5))
    d.save(P("codice.pdf"))
    s = Session()
    s.open(P("codice.pdf"))
    got = s.detect_fields()["fields"]
    assert len(got) == 1 and got[0]["name"] == "Codice fiscale" and got[0]["rect"][2] > 318, got


def t_strip_and_watermark():
    """The line at the foot of a coloured strip is a side of it, and a watermark is as wide in Word as on the page."""
    from docx import Document

    from engine import export
    d = fitz.open()
    pg = d.new_page()
    pg.insert_text((60, 60), "Prima riga di un testo qualsiasi, che apre la pagina del documento.", fontsize=11)
    pg.draw_rect((60, 90, 535, 110), color=None, fill=(.88, .94, .98))
    pg.draw_rect((60, 110, 535, 110.7), color=None, fill=(.3, .5, .7))
    pg.insert_text((66, 104), "Dati del cliente", fontsize=11, fontname="hebo")
    pg.insert_text((60, 140), "Testo sotto la striscia, che continua per quasi tutta la larghezza.", fontsize=11)
    pg.insert_text((250, 420), "BOZZA", fontsize=80, fontname="hebo", color=(.96, .85, .85), morph=(fitz.Point(250, 420), fitz.Matrix(35)))
    d.save(P("striscia.pdf"))
    s = Session()
    s.open(P("striscia.pdf"))
    export.to_docx(s, P("striscia.docx"))
    w = Document(P("striscia.docx"))
    para = next(p for p in w.element.iter() if p.tag.endswith("}p") and "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t")).strip() == "Dati del cliente")
    cell = next((a for a in para.iterancestors() if a.tag.endswith("}tc")), None)
    assert "<w:bottom" in (para if cell is None else cell).xml, "striscia senza riga al piede"
    path = next(e for e in w.element.iter() if e.tag.endswith("}textpath") and e.get("string"))
    wide = float(re.search(r"width:([\d.]+)pt", path.getparent().get("style"))[1])
    real = fitz.get_text_length("BOZZA", "hebo", 80)
    assert abs(wide - real) < real * 0.05, (wide, real)


def t_timetable_and_filled_form():
    """The names over a timetable are its first row and its hours stay as they are written; the lines under what has been
    filled in, a thick side and dashes are kept in Word; a title as long as what is under it stays in the middle."""
    import openpyxl
    from docx import Document

    from engine import export
    d = fitz.open()
    pg = d.new_page()
    for t, y, size in (("Condominio Le Querce", 60, 16), ("viale Dante 88, Potenza (secondo piano)", 80, 8.62)):
        wide = fitz.get_text_length(t, "helv", size)
        pg.insert_text((297.5 - wide / 2, y), t, fontsize=size)
    for x, name, value in ((60, "Alunno", "Pietro Colangelo"), (300, "Classe", "2 B")):
        pg.insert_text((x, 120), name, fontsize=10)
        pg.insert_text((x + 45, 120), value, fontsize=10)
        for k in range(100):
            pg.draw_rect((x + 45 + k * 1.5, 123, x + 45.75 + k * 1.5, 123.75), color=None, fill=(0, 0, 0))
    pg.draw_rect((60, 140, 530, 180), color=None, fill=(1, .97, .88))       # a warning, thicker on the left
    sh = pg.new_shape()
    for a in (((60, 140), (530, 140), (530, 180), (60, 180)), ((64.5, 140.75), (64.5, 179.25), (529.25, 179.25), (529.25, 140.75))):
        for p, q in zip(a, a[1:] + a[:1]):
            sh.draw_line(p, q)
    sh.finish(color=None, fill=(.9, .4, 0), even_odd=True, closePath=False)
    sh.commit()
    pg.insert_text((74, 163), "Attenzione: telefonare prima di partire.", fontsize=10)
    xs = [60, 180, 250, 320, 390]
    for x, t in zip(xs, ("Fermata", "F", "S", "F", "F6")):
        pg.insert_text((x + (4 if x == 60 else 30), 216), t, fontsize=8, fontname="hebo")
    pg.draw_rect((60, 220, 460, 221.5), color=None, fill=(.8, .1, .1))
    for r, stop in enumerate(("Potenza", "Tiera", "Avigliano", "Possidente")):
        y = 221.5 + r * 20
        for k, x in enumerate(xs):
            pg.draw_rect((x, y, x + (120 if not k else 70), y + 20), color=None, fill=(.98, .98, .98) if r % 2 else (.94, .94, .94))
            pg.insert_text((x + (4 if not k else 22), y + 14), stop if not k else f"{5 + 2 * k}.{10 + 9 * r}", fontsize=10)
        for x in (180, 250, 320, 390, 460):
            pg.draw_rect((x - .75, y, x, y + 20), color=None, fill=(.8, .8, .8))
    d.save(P("orario.pdf"))
    s = Session()
    s.open(P("orario.pdf"))
    export.to_xlsx(s, P("orario.xlsx"))
    rows = [[c.value for c in r] for r in openpyxl.load_workbook(P("orario.xlsx")).worksheets[0].iter_rows()]
    assert rows[:2] == [["Fermata", "F", "S", "F", "F6"], ["Potenza", "7.10", "9.10", "11.10", "13.10"]], rows[:2]
    export.to_docx(s, P("orario.docx"))
    w = Document(P("orario.docx"))
    cells = [c for t in w.tables for r in t.rows for c in r.cells]
    assert all('w:val="dotted"' in next(c for c in cells if c.text.strip() == v)._tc.xml for v in ("Pietro Colangelo", "2 B")), [c.text for c in cells]
    assert 'w:left w:val="single" w:sz="36"' in next(c for c in cells if "Attenzione" in c.text)._tc.xml
    b = next(b for b in s.blocks(0)["blocks"] if "Querce" in b["text"])
    s.edit_block(0, b["bbox"], "Condominio Le Querce e Le Rose")
    b = next(b for b in s.blocks(0)["blocks"] if "Querce" in b["text"])
    assert abs(b["bbox"][0] + b["bbox"][2] - 595) < 3, b["bbox"]


def t_ruled_tables():
    """A table with only a line under each row, drawn a piece for each cell as browsers do, a coloured mark before a name
    and a stamp on a slant elsewhere: read as a table, its rows added and taken away; the two cells of a numbered row."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page()
    cols = (60, 110, 330, 420, 480)
    rows = (("Cod.", "Articolo", "Prezzo", "Importo"), ("A1", " Risma carta", "4,20", "168,00"), ("P2", " Pennarelli", "6,90", "172,50"), ("Q3", " Quaderni", "1,15", "124,20"))
    for k, row in enumerate(rows):
        y = 200 + 24 * k
        for c, (a, b) in enumerate(zip(cols, cols[1:])):
            wide = fitz.get_text_length(row[c], fontsize=10)
            page.insert_text((b - 4 - wide if c > 1 else a + 4 + (12 if c == 1 and k else 0), y), row[c], fontsize=10)
            page.draw_rect((a, y + 7, b, y + 7.75), color=None, fill=(0.7, 0.7, 0.7) if k else (0, 0, 0))
        if k:
            page.draw_rect((114, y - 9, 126, y + 3), color=None, fill=(0.1, 0.5, 0.9))
    page.insert_text((60, 330), "Consegna al piano terra.", fontsize=10)
    page.draw_rect((400, 600, 500, 630), color=(0.8, 0, 0), morph=(fitz.Point(450, 615), fitz.Matrix(12)))
    data = d.tobytes()

    def fresh():
        s = Session()
        s.open_bytes(data, "righe.pdf")
        return s
    s = fresh()
    ts = s.tables(0)
    ok("righe: tabella con sole linee sotto le righe", len(ts) == 1 and len(ts[0]["rows"]) == 4, ts and len(ts[0]["rows"]))
    path = P("righe.xlsx")
    export.to_xlsx(s, path)
    got = [[c.value for c in r] for r in load_workbook(path).active]
    ok("righe: in Excel", got[0] == ["Cod.", "Articolo", "Prezzo", "Importo"] and got[1] == ["A1", "Risma carta", 4.2, 168], got[:2])
    ok("righe: nessun campo", not s.detect_fields()["fields"])
    before = len(s.doc[0].get_drawings())
    s.table_row(0, 0, 1, "add")
    y = {sp["text"].strip().split(" ")[0]: sp["origin"][1] for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for sp in l["spans"]}
    sides = [q for q in s.doc[0].get_drawings() if q["rect"].height > 20 and q["rect"].width < 3]
    ok("righe: una in più", len(s.tables(0)[0]["rows"]) == 5 and abs(y["Quaderni"] - y["Risma"] - 72) < 1 and y["Consegna"] > 335 and not sides, (y["Quaderni"] - y["Risma"], len(sides), before))
    s.edit_table(0, 0, [{"r": 2, "c": 3, "text": "9,00"}])
    ok("righe: la nuova si scrive come le altre", abs(max(w[2] for w in s.doc[0].get_text("words") if w[4] == "9,00") - 476) < 1.5)
    s = fresh()
    s.table_row(0, 0, 2, "delete")
    said = s.doc[0].get_text()
    ok("righe: una in meno", len(s.tables(0)[0]["rows"]) == 3 and "Pennarelli" not in said and "Quaderni" in said)
    s = fresh()
    s.edit_table(0, 0, [{"r": 1, "c": 1, "text": "Carta riciclata"}, {"r": 2, "c": 3, "text": "1.172,50"}])
    w = {w[4]: w for w in s.doc[0].get_text("words")}
    ok("righe: il testo resta dopo il segno colorato", w["Carta"][0] > 126 and abs(w["1.172,50"][2] - 476) < 1.5, (w["Carta"][0], w["1.172,50"][2]))

    d = fitz.open()
    page = d.new_page()
    for x in (60, 84, 500):
        page.draw_line((x, 100), (x, 140))
    for y in (100, 140):
        page.draw_line((60, y), (500, y))
    page.insert_text((68, 115), "2", fontsize=10)
    page.insert_text((90, 115), "In caso di nebbia si vietano i proiettori abbaglianti, che riducono la visibilità", fontsize=10)
    page.insert_text((90, 128), "e possono disturbare chi viene incontro", fontsize=10)
    page.insert_image((400, 300, 540, 420), pixmap=fitz.Pixmap(fitz.csRGB, (0, 0, 20, 20), False))
    page.insert_text((60, 250), "Un testo largo come tutta la pagina che continua su due righe piene, da un margine al", fontsize=12)
    page.insert_text((60, 265), "margine opposto, e finisce qui.", fontsize=12)
    page.insert_text((60, 320), "Scendiamo per il versante nord, più dolce, e arriviamo", fontsize=12)
    page.insert_text((60, 335), "al paese verso le due, stanchi e contenti.", fontsize=12)
    s = Session()
    s.open_bytes(d.tobytes(), "celle.pdf")
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("righe: il numero e il testo sono due celle", "2" in texts and any(t.startswith("In caso") and t.endswith("incontro") for t in texts), texts[:3])
    b = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("Scendiamo"))
    s.edit_block(0, b["bbox"], b["text"].replace("contenti", "molto contenti di essere finalmente arrivati"))
    ok("righe: un testo accanto a una foto non ci finisce sopra", all(w[2] < 400 for w in s.doc[0].get_text("words") if w[1] > 300))


def t_leaflet_and_stamps():
    """A discount stuck on the corner of a picture is not a table; a stamp on a slant with its frame, the colours of a
    legend, an emblem over the title in Word; who signs, under the line."""
    from docx import Document
    from engine import export
    from engine import looks as LK
    from engine import marks as MK
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((50, 95, 201, 155), color=None, fill=(0.95, 0.95, 0.95))
    page.draw_rect((95, 110, 130, 140), color=None, fill=(0.1, 0.5, 0.8))
    page.draw_rect((177, 89, 206, 102), color=None, fill=(0.75, 0.2, 0.15))
    page.insert_text((180, 98), "-25%", fontsize=8, color=(1, 1, 1))
    ok("volantino: il bollino dello sconto non è una tabella", not MK.tables(page))

    d = fitz.open()
    page = d.new_page()
    page.draw_circle((297, 60), 18, color=(0, 0, 0), fill=(0.8, 0.7, 0.1))
    page.insert_text((230, 105), "COMUNE DI TITO", fontsize=16)
    for k, paint in enumerate(((0.9, 0.5, 0.1), (0.1, 0.6, 0.3))):
        page.draw_rect((60 + 90 * k, 141, 69 + 90 * k, 150), color=None, fill=paint)
        page.insert_text((73 + 90 * k, 149), ("uffici", "campi")[k], fontsize=10)
    page.insert_text((60, 200), "Si rilascia in carta libera per gli usi consentiti dalla legge.", fontsize=11)
    page.insert_text((60, 300), "Tito, 23 dicembre 2026", fontsize=11)
    page.insert_text((60, 330), "Diritti di segreteria: 0,26 euro", fontsize=11)
    turn = (fitz.Point(320, 300), fitz.Matrix(14))
    page.insert_text((297, 303), "COMUNE", fontsize=9, color=(0, 0.6, 0.2), morph=turn)
    page.draw_circle((320, 300), 33, color=(0, 0.6, 0.2), width=1.5)
    page.draw_line((400, 400), (560, 400))
    page.insert_text((480 - fitz.get_text_length("firma del medico", fontsize=10) / 2, 413), "firma del medico", fontsize=10)
    page.insert_text((60, 460), "Cetirizina 10 mg", fontname="hebo", fontsize=10)
    page.insert_text((143, 460), ", compresse rivestite - 1 scatola", fontsize=10)
    page.insert_text((60, 474), "1 compressa la sera per 30 giorni di seguito", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "certificato.pdf")
    export.to_docx(s, P("certificato.docx"))
    word = Document(P("certificato.docx"))
    xml = word.element.xml
    ok("timbro in Word: con la sua cornice, accanto al testo", 'descr="COMUNE"' in xml and 'relativeFrom="line"' in xml, xml.count("wp:anchor"))
    ok("Word: i colori di una legenda", len({c for c in re.findall(r'w:color w:val="(\w{6})"', xml)} & {"E6801A", "E5801A", "E58019", "E57F19", "E67F19", "1A994D", "19994C"}) == 2, set(re.findall(r'w:color w:val="(\w{6})"', xml)))
    ok("Word: la pagina comincia dallo stemma", word.sections[0].top_margin.pt < 45, word.sections[0].top_margin.pt)
    text = LK.page_text(s.doc[0])
    ok("solo testo: il timbro dopo il testo", text.strip().endswith("COMUNE"), text[-60:])
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("la medicina e come si prende: due righe", any("scatola\n1 compressa" in t for t in texts), texts)
    b = next(b for b in s.blocks(0)["blocks"] if b["text"] == "firma del medico")
    s.edit_block(0, b["bbox"], "firma e timbro del medico curante")
    w = [w for w in s.doc[0].get_text("words") if 402 < w[3] < 420]
    ok("chi firma resta in mezzo sotto la riga", abs(w[0][0] + max(q[2] for q in w) - 2 * (b["bbox"][0] + b["bbox"][2]) / 2) < 3 and len({round(q[1]) for q in w}) == 1, w[:2])


def t_labels_poster_and_notes_of_fees():
    """Labels with dashed borders and a number in the corner (Word, only text); a poster whose rows are translated one
    after the other; who a letter is for, with the name in bold; sums taken away in Excel; a program in the text."""
    from docx import Document
    from engine import export
    from engine import looks as LK
    d = fitz.open()
    page = d.new_page()
    names = ("Farina 00", "Zucchero", "Lievito", "Burro", "Uova", "Miele")
    for k, name in enumerate(names):
        x, y = 23 + 183 * (k % 3), 30 + 96 * (k // 3)
        page.draw_rect((x, y, x + 183, y + 96), color=(0.6, 0.6, 0.6), width=0.7)
        for n, t in enumerate((f"Scaffale {k + 1}", name, "sacchi", f"Lotto 26{k}0 - scad. 01/2027")):
            page.insert_text((x + 12, y + 20 + 12 * n), t, fontsize=9)
        page.insert_text((x + 171 - fitz.get_text_length(str(12 + k), fontsize=16), y + 84), str(12 + k), fontsize=16)
    s = Session()
    s.open_bytes(d.tobytes(), "etichette.pdf")
    text = LK.page_text(s.doc[0]).split("\n")
    ok("etichette: il numero dopo la sua", text.index("12") == text.index("Farina 00") + 3 and text.index("13") == text.index("Zucchero") + 3, text[:8])
    export.to_docx(s, P("etichette.docx"))
    cell = Document(P("etichette.docx")).tables[0].cell(0, 0)
    ok("etichette in Word: a sinistra, il numero a destra", [q.alignment for q in cell.paragraphs][0] in (None, 0) and cell.paragraphs[-1].alignment == 2, [(q.text, q.alignment) for q in cell.paragraphs])
    ok("Excel: un importo tolto", export._cell("\u2013 € 874,00")[0] == -874 and export._cell("\u2013 5")[0] == "\u2013 5" and export._cell("\u2013")[0] == "\u2013")

    d = fitz.open()
    page = d.new_page()
    for k, (a, b) in enumerate((("Donna Rita", "Franca Lauria"), ("Il notaio Pace", "Dino Coviello"), ("Aldo, il nipote", "Luca Vietri"), ("La postina", "Rosa Telesca"))):
        page.insert_text((45, 148 + 14.3 * k), a, fontsize=10)
        page.insert_text((288 - fitz.get_text_length(b, fontname="hebo", fontsize=10), 148 + 14.3 * k), b, fontsize=10, fontname="hebo")
    for k, (t, font) in enumerate((("Gent.ma Sig.ra", "tiro"), ("Franca Lauria", "tibo"), ("via San Vito 28", "tiro"), ("85050 Tito (PZ)", "tiro"))):
        page.insert_text((482, 400 + 13 * k), t, fontsize=11, fontname=font)
    page.insert_text((60, 500), "for posto in posti:", fontsize=9, fontname="cour")
    page.insert_text((60, 511), "    print(posto)", fontsize=9, fontname="cour")
    s = Session()
    s.open_bytes(d.tobytes(), "locandina.pdf")
    ok("solo testo: un programma con i suoi rientri", "\n    print(posto)" in LK.page_text(s.doc[0]))
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("destinatario con il nome in neretto: una riga ciascuno", "Gent.ma Sig.ra\nFranca Lauria\nvia San Vito 28\n85050 Tito (PZ)" in texts, texts)
    done = s.translate_into("de", lambda ts, to: ["\n".join(l + "en" for l in t.split("\n")) for t in ts])
    ok("locandina: tradotte tutte le righe", done[1] == 0 and all(t in s.doc[0].get_text() for t in ("Paceen", "Covielloen", "nipoteen", "Vietrien", "Telescaen")), done)


def t_register_and_steps():
    """An act of a register: words on dotted lines (many little squares), a line down the margin of the notes; the big
    numbers of some steps; two paragraphs near to each other, the first now a line longer."""
    from docx import Document
    from engine import export
    from engine import looks as LK
    d = fitz.open()
    page = d.new_page()
    page.draw_line((156, 68), (156, 400), color=(0, 0, 0), width=0.7)
    for k, t in enumerate(("Con atto n. 12, parte II", "del 2025, il minore ha", "acquistato la cittadinanza")):
        page.insert_text((42, 80 + 10 * k), t, fontsize=8.5, fontname="tiro")
    pen = page.new_shape()
    x, y = 174, 81
    for k, (t, font) in enumerate((("L'anno duemilatredici, nella casa comunale davanti a me ", "tiro"), ("Rosa Pace", "cour"), (", ufficiale", "tiro"))):
        page.insert_text((x, y), t, fontsize=11, fontname=font)
        wide = fitz.get_text_length(t, fontname=font, fontsize=11)
        if font == "cour":
            for n in range(int(wide / 1.5)):
                pen.draw_rect((x + 1.5 * n, y + 2.6, x + 1.5 * n + 0.75, y + 3.35))
                pen.finish(color=None, fill=(0, 0, 0), width=0)
            named = fitz.Rect(x, y - 8, x + wide, y + 2)
        x += wide
    pen.commit()
    page.insert_text((174, 101), "dello stato civile, sono comparsi i genitori e hanno dichiarato quanto segue.", fontsize=11, fontname="tiro")
    raw = d.tobytes()
    s = Session()
    s.open_bytes(raw, "atto.pdf")
    looks = {c[0]: c[3][0] for l in LK.page_lines(s.doc[0]) for c in l["chars"] if named.contains(fitz.Point(c[1].x0 + 1, c[1].y1 - 4))}
    ok("parole su una riga di puntini: sottolineate", looks.get("R") is True, looks)
    export.to_docx(s, P("atto.docx"))
    xml = Document(P("atto.docx")).element.xml
    ok("la riga fra le note e il testo", "<w:right w:val=\"single\"" in xml and "<w:u w:val=\"single\"/>" in xml)
    b = next(b for b in s.blocks(0)["blocks"] if "Rosa Pace" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("L'anno duemilatredici", "Nell'anno di grazia duemila"))
    now = s.doc[0].search_for("Rosa Pace")[0]
    dots = [q for q in LK.rows_of_dots(s.doc[0], 3)]
    ok("i puntini seguono le parole", len(dots) == 1 and abs(dots[0][0].x0 - now.x0) < 2 and abs(dots[0][0].x1 - now.x1) < 3 and now.x0 > named.x0 + 5, (dots, now))

    d = fitz.open()
    page = d.new_page()
    for k, t in enumerate(("Scegliete il percorso adatto al gruppo", "Dite a qualcuno dove andate", "Riportate a valle quello che avete portato")):
        page.insert_text((60, 140 + 34 * k), str(k + 1), fontsize=26, fontname="hebo")
    page.insert_text((84, 196), "Riportate a valle quello che avete portato", fontsize=9.5)
    for k, t in enumerate(("Contatto con gli occhi: lavare con molta acqua per almeno", "15 minuti tenendo aperte le palpebre e poi andare dal medico.", "Contatto con la pelle: togliere gli indumenti sporchi e lavare", "con acqua e sapone.")):
        head = t.split(":")[0] + ":" if ":" in t else ""
        y = 400 + 11 * k + (2 if k > 1 else 0)
        page.insert_text((60, y), head, fontsize=9, fontname="hebo")
        page.insert_text((60 + fitz.get_text_length(head, fontname="hebo", fontsize=9), y), t[len(head):], fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "passi.pdf")
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("i numeri dei passi non sono del testo accanto", "Riportate a valle quello che avete portato" in texts, texts)
    b = next(b for b in s.blocks(0)["blocks"] if "Contatto" in b["text"])
    ok("una riga che comincia con un numero", "per almeno 15 minuti" in b["text"], b["text"])
    ok("due paragrafi vicini in un blocco", "\nContatto con la pelle" in b["text"], texts)
    s.edit_block(0, b["id"], b["text"].replace("dal medico.", "dal medico più vicino, con questa scheda in mano."))
    ys = sorted({round(l["spans"][0]["origin"][1], 1) for q in s.doc[0].get_text("dict")["blocks"] for l in q["lines"] if l["bbox"][1] > 380})
    ok("fra due paragrafi resta il loro spazio", [round(b - a) for a, b in zip(ys, ys[1:])] == [11, 11, 13, 11], ys)


def t_web_page_with_dotted_tables():
    """A page of the web with its own white behind all: two tables alike, a header in colour and dotted lines, many little
    squares a cell; a dashed box; the row of the total without a line; the filled blanks of a form under each other."""
    from docx import Document
    from engine import export
    from engine import looks as LK
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((43, 40, 553, 802), color=None, fill=(1, 1, 1))
    cols = (43, 189, 278, 373, 553)
    pen = page.new_shape()
    for y in (100, 240):
        page.insert_text((43, y - 8), "Luned\u00ec" if y == 100 else "Gioved\u00ec", fontsize=12, fontname="hebo")
        for a, b, t in zip(cols, cols[1:], ("Esercizio", "Serie", "Recupero", "Carico")):
            page.draw_rect((a, y, b, y + 17), color=None, fill=(0.99, 0.92, 0.82))
            page.insert_text((a + 5, y + 12), t, fontsize=8.5, fontname="hebo")
        for k, row in enumerate((("Riscaldamento", "10 min", "", "tapis roulant"), ("Panca piana", "4 x 10", "90 s", "30 kg"), ("Squat", "3 x 12", "2 min", "40 kg"))):
            low = y + 17 + 19.5 * (k + 1)
            for a, b, t in zip(cols, cols[1:], row):
                page.insert_text((a + 5, low - 6), t, fontsize=10)
                for n in range(int((b - a) / 1.5)):
                    pen.draw_rect((a + 1.5 * n, low - 0.75, a + 1.5 * n + 0.75, low))
                    pen.finish(color=None, fill=(0.6, 0.6, 0.6), width=0)
                pen.draw_rect((b - 0.75, low - 0.75, b, low))
                pen.finish(color=None, fill=(0.6, 0.6, 0.6), width=0)
    pen.commit()
    for a, b in (((43, 380), (553, 380)), ((43, 410), (553, 410)), ((43, 380), (43, 410)), ((553, 380), (553, 410))):
        page.draw_line(a, b, color=(0.8, 0.2, 0.2), width=1.5, dashes="[4 3] 0")
    page.insert_text((53, 398), "Attenzione: fermarsi in caso di dolore.", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "scheda.pdf")
    found = s._find_tables(0)
    ok("pagina web: due tabelle con righe di puntini", len(found) == 2 and all(fitz.Rect(t["bbox"]).height < 90 for t in found), [t["bbox"] for t in found])
    export.to_docx(s, P("scheda.docx"))
    doc = Document(P("scheda.docx"))
    grids = [[[c.text.strip() for c in r.cells] for r in t.rows] for t in doc.tables if len(t.columns) == 4]
    ok("in Word con le loro colonne", len(grids) == 2 and grids[0][1] == ["Riscaldamento", "10 min", "", "tapis roulant"] and len(grids[0]) == 4, grids)
    ok("riquadro tratteggiato in Word", "<w:top w:val=\"dashed\"" in doc.element.xml)

    d = fitz.open()
    page = d.new_page()
    cols = (43, 220, 330, 440, 553)
    for k, row in enumerate((("Garanzia", "Massimale", "Franchigia", "Premio"), ("Furto", "9.500,00", "nessuna", "88,15"), ("Incendio", "7.500,00", "nessuna", "312,40"), ("Assistenza", "-", "-", "18,00"), ("Totale annuo", "", "", "418,55"))):
        y = 100 + 18 * k
        for n, (a, b, t) in enumerate(zip(cols, cols[1:], row)):
            page.insert_text((a + 5 if n == 0 else b - 5 - fitz.get_text_length(t, fontsize=9), y), t, fontsize=9)
            if k < 4:
                page.draw_rect((a, y + 5, b, y + 5.75), color=None, fill=(0.8, 0.8, 0.8))
    for y, name, value in ((300, "Alunno", "Rosa"), (315, "Sez.", "B")):
        page.insert_text((43, y), name, fontsize=10)
        page.insert_text((92, y), value, fontsize=10, fontname="hebo")
        page.draw_rect((92, y + 2.5, 300, y + 3.2), color=None, fill=(0, 0, 0))
    s = Session()
    s.open_bytes(d.tobytes(), "polizza.pdf")
    t = s._find_tables(0)
    ok("la riga del totale \u00e8 della tabella", len(t) == 1 and t[0]["bbox"][3] > 173, [q["bbox"] for q in t])
    page = s.doc[0]
    ok("righe da riempire una sotto l'altra", len(LK.blanks(page, LK.page_lines(page), [])) == 2, LK.blanks(page, LK.page_lines(page), []))


def t_catalogue_and_test():
    """Plain shapes in a card with words are a picture; a box that touches a table is no row of it; boxes to tick begin
    their line; an underline as long as its word, now longer; the date of a notice against the margin."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((43, 77, 207, 214), color=(0.8, 0.8, 0.8), width=0.75)
    page.draw_rect((61, 78, 189, 149), color=None, fill=(0.83, 0.86, 0.86))
    page.draw_rect((93, 102, 157, 126), color=None, fill=(1, 1, 1))
    page.draw_rect((97, 126, 102, 142), color=None, fill=(0.2, 0.2, 0.2))
    page.draw_rect((148, 126, 153, 142), color=None, fill=(0.2, 0.2, 0.2))
    page.insert_text((50, 176), "Tavolo Pino", fontsize=10.5, fontname="hebo")
    page.insert_text((50, 190), "legno massello, 180 x 90 cm", fontsize=8.5)
    for r in range(2):
        for c in range(6):
            page.draw_rect((60 + 82 * c, 300 + 20 * r, 142 + 82 * c, 320 + 20 * r), color=(0, 0, 0), width=0.7)
            page.insert_text((95 + 82 * c, 314 + 20 * r), str(r * 6 + c), fontsize=10)
    page.draw_rect((511.5, 283.5, 552, 300), color=(0, 0, 0), width=0.7)
    page.insert_text((520, 295), "_ / 3", fontsize=10)
    page.insert_text((60, 295), "2. Completa la tabella.", fontsize=10)
    page.insert_text((60, 420), "Diagnosi alla dimissione", fontsize=11, fontname="hebo")
    wide = fitz.get_text_length("Diagnosi alla dimissione", fontname="hebo", fontsize=11)
    page.draw_line((60, 421.5), (60 + wide, 421.5), width=0.7)
    s = Session()
    s.open_bytes(d.tobytes(), "scheda.pdf")
    t = s._find_tables(0)
    ok("un riquadro sopra la tabella non ne fa parte", len(t) == 1 and t[0]["bbox"][1] > 298, [q["bbox"] for q in t])
    export.to_docx(s, P("catalogo.docx"))
    ok("la figura disegnata nella scheda", Document(P("catalogo.docx")).element.xml.count("<pic:pic") == 1)
    b = next(b for b in s.blocks(0)["blocks"] if "Diagnosi" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("dimissione", "dimissioneren"))
    word = s.doc[0].search_for("dimissioneren")[0]
    line = [x["rect"] for x in s.doc[0].get_drawings() if x["rect"].height < 2 and 415 < x["rect"].y0 < 428]
    ok("la sottolineatura arriva alla fine della parola", len(line) == 1 and abs(line[0].x1 - word.x1) < 2, (line, word))
    ln = lambda text, y: {"bbox": fitz.Rect(60, y, 60 + 5 * len(text), y + 11), "text": text, "flows": False, "item": False,       # noqa: E731
                          "spans": [{"text": text, "size": 10, "flags": 0, "font": "Arial", "color": 0, "origin": (60, y + 9)}]}
    said = Session._paragraph([ln("4. Vero o falso? Segna una sola casella", 10), ln("\u2610 V \u2610 F  Il moto \u00e8 uniforme in questo caso", 22), ln("\u2610 V \u2610 F  La pendenza \u00e8 lo spazio percorso", 34)], fitz.Rect(60, 10, 290, 46))[0]
    ok("ogni casella comincia la sua riga", said.count("\n") == 2, said)


def t_poem_and_who_signs():
    """The verses of a poem stay verses; the number of a verse is beside it; the line between two stanzas is no field;
    two lines to sign on with the names right under them."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    verses = ["Cade la neve sopra i tetti rossi,", "sopra la vigna e l'orto addormentato;", "il cane dorme accanto ai ciocchi grossi", "e il fuoco parla piano nel camino."]
    page.insert_text((395, 181), "4", fontsize=8, fontname="tiit")
    for k, t in enumerate(verses):
        page.insert_text((197, 130 + 18 * k), t, fontsize=12, fontname="tiro")
    page.draw_line((267, 204), (328, 204), width=0.7)
    page.insert_text((197, 236), "Domani, forse, torner\u00e0 la strada;", fontsize=12, fontname="tiro")
    page.insert_text((197, 254), "stanotte resta qui, che il pane \u00e8 caldo.", fontsize=12, fontname="tiro")
    s = Session()
    s.open_bytes(d.tobytes(), "poesia.pdf")
    export.to_docx(s, P("poesia.docx"))
    out = Document(P("poesia.docx"))
    cells = [[p for p in c.paragraphs if p.text] for t in out.tables for c in t._cells]
    ok("ogni verso resta un verso", [p.text for p in cells[0]] == verses, [[p.text for p in c] for c in cells])
    four = next(p for c in cells for p in c if p.text.strip() == "4")
    ok("il numero accanto al quarto verso", four.paragraph_format.space_before.pt > 45, four.paragraph_format.space_before)
    ok("la riga tra due strofe non \u00e8 un campo", not s.detect_fields()["fields"])
    d = fitz.open()
    page = d.new_page()
    page.insert_text((43, 365), "Esito:  risolto   Garanzia:  no", fontsize=9)
    tw = fitz.TextWriter(page.rect)
    for x, t in ((125, "Firma del tecnico"), (396, "Firma del cliente")):
        tw.append((x, 395.5), t, fontsize=9)
    tw.write_text(page)
    page.draw_line((43, 386.6), (283, 386.6), width=0.75)
    page.draw_line((313, 386.6), (553, 386.6), width=0.75)
    s = Session()
    s.open_bytes(d.tobytes(), "rapporto.pdf")
    export.to_docx(s, P("rapporto.docx"))
    out = Document(P("rapporto.docx"))
    ok("chi firma, uno accanto all'altro", len(out.tables) == 1 and [c.text.strip() for c in out.tables[0]._cells if c.text.strip()] == ["Firma del tecnico", "Firma del cliente"], [p.text for p in out.paragraphs])
    got = [q["name"] for q in s.detect_fields()["fields"]]
    ok("ogni riga prende il nome di chi firma", got == ["Firma del tecnico", "Firma del cliente"], got)


def t_phone_book_and_time_sheet():
    """The two columns of a telephone book, with a line between them; the numbers whole in Excel; the empty cells of a time
    sheet are no fields; a sentence with a blank filled in goes on; two foods in a cell."""
    import openpyxl
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.draw_line((298, 84), (298, 330), color=(0.8, 0.8, 0.8), width=0.75)
    for x, n in ((43, 12), (309, 9)):
        for k in range(n):
            y = 100 + 19 * k + (9 if x > 300 and k > 5 else 0)
            page.insert_text((x, y), f"Persona {'abcdefghilmn'[k]}", fontsize=9.5)
            page.insert_text((x + 180, y), f"0971 22{x + k:04d}", fontsize=9.5, fontname="cour")
            page.draw_line((x, y + 4), (x + 244, y + 4), color=(0.6, 0.6, 0.6), width=0.75)
    s = Session()
    s.open_bytes(d.tobytes(), "rubrica.pdf")
    export.to_docx(s, P("rubrica.docx"))
    out = Document(P("rubrica.docx"))
    sides = [[p.text for q in c.iter_inner_content() for p in ([q] if hasattr(q, "runs") else []) if "Persona" in p.text] for t in out.tables[:1] for c in t._cells]
    ok("due colonne, ognuna con i suoi nomi", len(out.tables) == 1 and [len(q) for q in sides if q] == [12, 9], sides)
    export.to_xlsx(s, P("rubrica.xlsx"))
    row = [c for c in next(r for r in openpyxl.load_workbook(P("rubrica.xlsx")).worksheets[0].iter_rows(values_only=True) if "Persona a" in r) if c]
    ok("il numero di telefono in una cella", row == ["Persona a", "0971 220043", "Persona a", "0971 220309"], row)
    d = fitz.open()
    page = d.new_page()
    for r in range(12):
        for c in range(6):
            cell = fitz.Rect(43 + 80 * c, 100 + 18 * r, 123 + 80 * c, 118 + 18 * r)
            page.draw_rect(cell, color=(0.5, 0.5, 0.5), fill=(0.95, 0.9, 0.82) if r % 5 == 3 else None, width=0.6)
            if r % 5 != 3 and c < 5 or c == 0:
                page.insert_text((50 + 80 * c, 113 + 18 * r), f"8:{r}{c}" if r else f"Nome {c}", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "cartellino.pdf")
    got = [q["name"] for q in s.detect_fields()["fields"]]
    ok("le celle vuote di un cartellino non sono campi", not got, got)
    d = fitz.open()
    page = d.new_page()
    tw = fitz.TextWriter(page.rect)
    for x, y, t in ((43, 80, "Il giorno "), (95, 80, "12/12/2026 "), (155, 80, "alle ore "), (209, 80, "10:30"), (249, 80, ", in Potenza, via Pretoria n. 118, interno 7, si sono incontrati il"), (43, 96.5, "locatore sig. Donato Lopez e la conduttrice sig.ra Miriam Sabia per la consegna dell'immobile locato"),
                    (43, 111.5, "registrato il 04/12/2026 al n. 2231 serie 3T.")):
        tw.append((x, y), t, fontsize=11, font=fitz.Font("tiro"))
    tw.write_text(page)
    page.draw_line((86, 82), (152, 82), width=0.7)
    page.draw_line((194, 82), (248, 82), width=0.7)
    s = Session()
    s.open_bytes(d.tobytes(), "verbale.pdf")
    export.to_docx(s, P("verbale.docx"))
    said = [p.text for p in Document(P("verbale.docx")).paragraphs if p.text.strip()]
    ok("la frase con uno spazio riempito va avanti", len(said) == 1 and "incontrati il locatore" in said[0] and "12/12/2026" in said[0], said)
    box = fitz.Rect(280, 260, 366, 300)
    row = lambda text, y: [(c, fitz.Rect(284 + 4.2 * k, y, 288.2 + 4.2 * k, y + 9), {"size": 8.5}, (False, False, None)) for k, c in enumerate(text)]          # noqa: E731
    from engine import looks
    ok("due cibi in una cella", looks._cell_joins([row("Frittata (2 uova)", 265), row("Bieta 200 g", 277)], box) == ["", "\n"])


def t_bars_caps_and_names_under_lines():
    """The bars of a chart, each between its name and its value; a card with a coloured edge at its top; the line to sign
    on over the name, beside a date; the room between two paragraphs; who signs in the middle."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((43, 40, 207, 110), color=None, fill=(0.99, 0.95, 0.91))
    page.draw_rect((43, 40, 207, 44), color=None, fill=(0.9, 0.49, 0.13))
    page.insert_text((50, 75), "42 %", fontsize=20)
    page.insert_text((50, 95), "persa nella rete", fontsize=10)
    for k, (name, w) in enumerate((("Doccia e bagno", 205), ("Bucato", 63), ("Piatti", 52), ("Altro", 68))):
        y = 200 + 17 * k
        page.draw_rect((125, y, 125 + w, y + 10.5), color=None, fill=(0.18, 0.52, 0.76))
        tw = fitz.TextWriter(page.rect)
        tw.append((43, y + 9), name + " ", fontsize=10)
        tw.append((129 + w, y + 9), f"{w // 5} %", fontsize=10)
        tw.write_text(page)
    for k, (left, right) in enumerate((("Potenza, 14 dicembre 2026", "Il proponente"), ("Per accettazione", "Il venditore"))):
        y = 456 + 34 * k
        page.draw_line((418, y), (553, y), width=0.75)
        tw = fitz.TextWriter(page.rect)
        tw.append((43, y + 9), left, fontsize=10)
        tw.append((485 - fitz.get_text_length(right, fontsize=9) / 2, y + 9), right, fontsize=9)
        tw.write_text(page)
    s = Session()
    s.open_bytes(d.tobytes(), "infografica.pdf")
    export.to_docx(s, P("infografica.docx"))
    out = Document(P("infografica.docx"))
    xml = out.element.xml
    ok("le barre del grafico", xml.count("<pic:pic") == 4, xml.count("<pic:pic"))
    ok("il bordo in alto della scheda", 'w:top w:val="single" w:sz="32"' in xml)
    order = [("line" if "<w:pBdr" in p._p.xml else p.text) for t in out.tables for c in t._cells if any("Il proponente" in p.text for p in c.paragraphs) for p in c.paragraphs]
    ok("la riga sopra chi firma", order.index("line") < order.index("Il proponente"), order)
    got = [q["name"] for q in s.detect_fields()["fields"]]
    ok("due firme una sotto l'altra", got == ["Il proponente", "Il venditore"], got)
    s = Session()
    s.open_bytes(d.tobytes(), "infografica.pdf")
    s.translate_into("en", lambda texts, _: [t.replace("Doccia e bagno", "Doccia e bagno gr") for t in texts])
    end = max(w[2] for w in s.doc[0].get_text("words") if 198 < w[1] < 206 and w[0] < 120)
    ok("la parola si ferma prima della barra", 100 < end < 126 and "bagno gr" in s.doc[0].get_text(), end)


def t_days_in_squares():
    """The number of a day in a coloured square: a square in Word too, and what is beside it stays there when it is
    translated; the first item of a list with some words in bold, longer than before."""
    from engine import export, zones
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((43, 104, 83, 145), color=None, fill=(0.28, 0.79, 0.69))
    tw = fitz.TextWriter(page.rect, color=(1, 1, 1))
    tw.append((58, 123), "1", fontsize=18)
    tw.append((47, 135), "GIORNO", fontsize=7.5)
    tw.write_text(page)
    page.insert_text((94, 115), "Arrivo e Sasso Caveoso", fontsize=12, fontname="hebo")
    page.insert_text((94, 128), "Ritrovo ore 15:00, piazza Vittorio Veneto", fontsize=8.5)
    tw = fitz.TextWriter(page.rect)
    first = "1. presentarsi in uniforme, con giubbotto ad alta visibilit\u00e0, "
    end = tw.append((62, 307), first, fontsize=10)[1]
    end = tw.append(end, "15 minuti prima", fontsize=10, font=fitz.Font("hebo"))[1]
    tw.append(end, " del turno;", fontsize=10)
    tw.append((62, 321), "2. segnalare alla centrale (tel. 0972 729111) l'apertura e la chiusura dei varchi;", fontsize=10)
    tw.write_text(page)
    s = Session()
    s.open_bytes(d.tobytes(), "viaggio.pdf")
    ok("il quadrato del giorno in Word", any(abs(p["bbox"].width - 40) < 1 and p["fill"] for p in zones.panels(s.doc[0], [])))
    export.to_docx(s, P("viaggio.docx"))
    s.translate_into("en", lambda texts, _: [t.replace("GIORNO", "GIORNATA").replace("Arrivo", "Prossimo arrivo").replace("uniforme", "uniforme completa") for t in texts])
    at = {w[4]: w[0] for w in s.doc[0].get_text("words")}
    ok("il titolo resta accanto al quadrato", abs(at["Prossimo"] - 94) < 1.5, at["Prossimo"])
    ok("la voce comincia dopo il suo numero", at["presentarsi"] < 78, at["presentarsi"])


def t_balance_sheet_and_flyer():
    """A balance sheet with lines only over its totals: one table, each entry set in as it was, and the sums in brackets
    are below zero in Excel. A flyer: its round button, the short lines between three words, the strips to tear off."""
    import openpyxl
    from engine import export, marks, zones
    d = fitz.open()
    page = d.new_page()
    cuts, y = (43, 298, 362, 426, 554), 91
    rows = [("A) Valore della produzione", "412.850", "388.120", "6,4", 0), ("1) Ricavi delle vendite", "398.200", "371.900", "7,1", 12), ("5) Altri ricavi", "14.650", "16.220", "-9,7", 12),
            ("B) Costi della produzione", "(371.480)", "(359.015)", "3,5", 0), ("6) Per materie prime", "(118.300)", "(121.440)", "-2,6", 12), ("7) Per servizi", "(84.120)", "(79.905)", "5,3", 12),
            ("9) Per il personale", "(141.700)", "(131.250)", "8,0", 12), ("a) salari e stipendi", "(104.900)", "(97.300)", "7,8", 24), ("b) oneri sociali", "(29.100)", "(26.950)", "8,0", 24),
            ("10) Ammortamenti", "(27.360)", "(26.420)", "3,6", 12), ("Differenza", "41.370", "29.105", "42,1", 0)]
    for k, row in enumerate(rows):
        if k in (0, 3, 10):
            for a, b in zip(cuts, cuts[1:]):
                page.draw_rect((a, y, b, y + 0.75), color=None, fill=(0, 0, 0))
        page.insert_text((47 + row[4], y + 13), row[0], fontsize=9)
        for x, t in zip(cuts[2:], row[1:4]):
            page.insert_text((x - 4 - fitz.get_text_length(t, "helv", 9), y + 13), t, fontsize=9)
        y += 18
    for a, b in zip(cuts, cuts[1:]):
        page.draw_rect((a, y, b, y + 0.75), color=None, fill=(0, 0, 0))
    ok("il conto economico è una tabella sola", [t.row_count for t in marks.tables(page)] == [11], [t.row_count for t in marks.tables(page)])
    s = Session()
    s.open_bytes(d.tobytes(), "conto.pdf")
    export.to_xlsx(s, P("conto.xlsx"))
    got = [c.value for w in openpyxl.load_workbook(P("conto.xlsx")) for r in w.iter_rows() for c in r]
    ok("gli importi tra parentesi sono negativi in Excel", -371480 in got and -104900 in got and 41370 in got, got)
    ok("un numero di nota tra parentesi resta scritto", export._cell("(1)")[0] == "(1)")

    d = fitz.open()
    page = d.new_page()
    shape = page.new_shape()
    r, k = fitz.Rect(205, 239, 391, 269), 15 * 0.5523
    at = fitz.Point(r.x0, 254)
    for n in range(4):                              # (each end in eight pieces, as a browser draws them)
        turn = ((r.x0 + 15, r.y0 + 15, 180), (r.x1 - 15, r.y0 + 15, 270), (r.x1 - 15, r.y1 - 15, 0), (r.x0 + 15, r.y1 - 15, 90))[n]
        arc = [fitz.Point(turn[0] + 15 * math.cos(math.radians(turn[2] + g)), turn[1] + 15 * math.sin(math.radians(turn[2] + g))) for g in range(0, 91, 10)]
        if n:
            shape.draw_line(at, arc[0])
        for a, b in zip(arc, arc[1:]):
            shape.draw_bezier(a, a + (b - a) * (1 / 3), a + (b - a) * (2 / 3), b)
        at = arc[-1]
    shape.finish(color=None, fill=(0.07, 0.07, 0.07), closePath=True)
    shape.commit()
    page.insert_text((225, 259), "Prenota: 347 220 9081", fontsize=13, fontname="hebo", color=(1, 1, 1))
    for x, big, small in ((99, "6 serate", "il gioved\u00ec, 19.30"), (273, "max 10", "persone per gruppo"), (450, "120 euro", "ingredienti inclusi")):
        page.insert_text((x, 139), big, fontsize=13, fontname="hebo")
        page.insert_text((x - 12, 152), small, fontsize=8)
    for x in (212.25, 383.25):
        page.draw_rect((x, 126, x + 0.75, 154.5), color=None, fill=(0.66, 0.66, 0.66))
    for k in range(3):
        page.insert_text((100 + 64 * k, 308), "Corso di pane", fontsize=8, rotate=270)
        page.insert_text((91 + 64 * k, 308), "347 220 9081", fontsize=8, rotate=270)
    s = Session()
    s.open_bytes(d.tobytes(), "volantino.pdf")
    page = s.doc[0]
    boxes = zones.panels(page, [])
    ok("il pulsante arrotondato resta un riquadro", any(abs(p["bbox"].width - 186) < 1 and p["fill"] for p in boxes), boxes)
    ok("le righe corte tra tre scritte", len(zones.uprights(page, [])) == 2, zones.uprights(page, []))
    export.to_docx(s, P("volantino.docx"))
    export.to_xlsx(s, P("volantino.xlsx"))
    got = [c.value for w in openpyxl.load_workbook(P("volantino.xlsx")) for r in w.iter_rows() for c in r]
    ok("le strisce da strappare in Excel", got.count("Corso di pane 347 220 9081") == 3, got)


def t_fine_and_label():
    """The report of a fine and the label of some food: boxes to tick with a space or an X written inside, lines between
    three amounts in a box, the order in which they are read, a sentence with an IBAN, an address on two lines."""
    import openpyxl
    from docx import Document
    from engine import export, looks
    d = fitz.open()
    page = d.new_page()
    tw = fitz.TextWriter(page.rect)
    for x, sign, words in ((112.9, "\u00a0", "art. 7 c. 1"), (170.6, "X", "art. 158 c. 2 lett. d"), (262.9, "\u00a0", "art. 157 c. 6")):
        page.draw_rect((x, 182.6, x + 7.5, 190.1), color=(0, 0, 0), width=0.75)
        tw.append((x + 1.1, 189), sign + " ", fontsize=9)
        tw.append((x + 11.2, 189), words, fontsize=9)
    tw.append((42.75, 189), "Articolo violato:", fontsize=9)
    page.draw_rect((43.5, 240.7, 552.7, 281.2), color=(0, 0, 0), width=1.5)
    for x in (215.2, 381):
        page.draw_rect((x, 247.5, x + 0.75, 274.5), color=None, fill=(0.07, 0.07, 0.07))
    for x, name, much in ((106, "entro 5 giorni", "\u20ac 60,90"), (260, "dal 6\u00b0 al 60\u00b0 giorno", "\u20ac 87,00"), (436, "oltre 60 giorni", "\u20ac 173,00")):
        tw.append((x, 255.8), name, fontsize=9)
        tw.append((x + 3, 270.8), much, fontsize=14, font=fitz.Font("hebo"))
    said = "a) pagoPA, codice avviso 3010 0000 2026 0138 84; b) bonifico: IBAN IT60 X054 2811 1010 0000 0123 456; c) ufficio"
    x = 42.75
    for word in said.split(" "):                    # (justified: wider spaces, all alike)
        x = tw.append((x, 320), word, fontsize=9)[1].x + 6
    tw.append((50, 420), "Energia", fontsize=11, font=fitz.Font("hebo"))
    tw.append((217, 413), "1846 kJ", fontsize=11)
    tw.append((214, 427), "440 kcal", fontsize=11)
    tw.append((286, 500), "Prodotto e confezionato da Forno Santochirico s.n.c., C.da", fontsize=9)
    tw.append((286, 514), "Serra Paducci, 75100 Matera", fontsize=9)
    tw.write_text(page)
    s = Session()
    s.open_bytes(d.tobytes(), "verbale.pdf")
    text = looks.page_text(s.doc[0])
    ok("nome e importi si leggono riga per riga", "\u20ac 60,90\t\u20ac 87,00\t\u20ac 173,00" in text, text)
    ok("il nome prima del suo valore su due righe", "Energia\t1846 kJ\n440 kcal" in text, text)
    ok("un indirizzo su due righe \u00e8 un testo solo", any("C.da Serra Paducci" in b["text"] for b in s.blocks(0)["blocks"]))
    export.to_docx(s, P("verbale.docx"))
    word = Document(P("verbale.docx"))
    said_ = " ".join(t.text or "" for t in word.element.body.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"))
    ok("caselle vuote e spuntate in Word", said_.count("\u2610") == 2 and said_.count("\u2611") == 1 and " X " not in said_, said_)
    export.to_xlsx(s, P("verbale.xlsx"))
    got = [str(c.value) for w in openpyxl.load_workbook(P("verbale.xlsx")) for r in w.iter_rows() for c in r]
    ok("una frase con un IBAN in una cella sola", said in got, got)
    s.translate_into("en", lambda texts, _: [t.replace("Articolo violato", "Articolo che \u00e8 stato violato") for t in texts])
    row = [w[4] for w in s.doc[0].get_text("words") if 180 < w[1] < 186]
    ok("tradotte, le voci delle caselle non si ripetono", row.count("158") == 1 and row.count("157") == 1, row)


def t_parcel_label_and_stock():
    """The label of a parcel: its barcode is not taken for the sides of cells, the code under it is read with its spaces,
    the town stays on its own line. A list of goods: a note across the columns is one cell. Opening hours, a day a line."""
    import openpyxl
    from engine import export, looks, marks
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48.8, 45.8, 291.8, 237.8), color=(0, 0, 0), width=1.5)
    for box in ((49.5, 88.5, 291, 90), (49.5, 149.2, 291, 150), (49.5, 174.8, 291, 176.2), (238.5, 46.5, 240, 88.5), (110.2, 150, 111, 174.8), (170.2, 150, 171, 174.8), (231, 150, 231.8, 174.8)):
        page.draw_rect(box, color=None, fill=(0, 0, 0))
    page.insert_text((55, 57), "MITTENTE", fontsize=7)
    page.insert_text((55, 68), "Oleificio Bradano, C.da Rondinelle", fontsize=9.5)
    page.insert_text((55, 79), "75100 Matera MT", fontsize=9.5)
    page.insert_text((250, 77), "N1", fontsize=26, fontname="hebo")
    page.insert_text((55, 110), "Serena Colombo", fontsize=12, fontname="hebo")
    page.insert_text((55, 140), "20132 MILANO MI", fontsize=12, fontname="hebo")
    for x, t in ((54, "1/2"), (115, "6,4 kg"), (175, "21/12/26"), (236, "nessuno")):
        page.insert_text((x, 169), t, fontsize=9)
    x = 66
    for k in range(70):
        wide = (1.2, 1.2, 2.3, 3.4)[k * k * 7 % 4]
        page.draw_rect((x, 183, x + wide, 217), color=None, fill=(0, 0, 0))
        x += wide + (1.2, 1.2, 2.3)[k * 5 % 3]
    x = 106.5
    for c in "IT26 0417 8830 01":
        page.insert_text((x, 228), c, fontsize=10, fontname="cour")
        x += 7.5
    for k, t in enumerate(("lun-ven 8:30-19:30", "sab 9:00-13:00")):
        page.insert_text((320, 60 + 11 * k), t, fontsize=9)
    cuts, y = (48, 119, 287, 358, 420), 300
    for row in (("Codice", "Articolo", "Ubicazione", "Giacenza"), ("FR-0012", "Filtro olio", "A-03-2", "148"), ("", "Compatibile con i motori 1.2 e 1.4, fornitore Ricambi Lucani di Matera", "", ""),
                ("FR-0045", "Pastiglie freno", "A-04-1", "12"), ("", "Ordine n. 311 in arrivo", "", "")):
        for a, b, t in zip(cuts, cuts[1:], row):
            page.draw_rect((a, y + 17, b, y + 17.75), color=None, fill=(0.8, 0.8, 0.8))
            page.insert_text((a + 5, y + 12), t, fontsize=9 if len(t) < 30 else 7)
        y += 17.75
    s = Session()
    s.open_bytes(d.tobytes(), "pacco.pdf")
    found = marks.tables(s.doc[0])
    ok("il codice a barre non divide la tabella", max(len([c for c in r.cells if c]) for r in found[0].rows) == 4 and found[0].col_count < 7, found[0].col_count)
    text = looks.page_text(s.doc[0])
    ok("il codice sotto le barre si legge con i suoi spazi", "IT26 0417 8830 01" in text, text)
    ok("la nota su pi\u00f9 colonne \u00e8 una cella sola", len(found[1].rows) == 4 and [bool(c) for c in found[1].rows[2].cells][1:] == [True, False, True], [r.cells for r in found[1].rows])
    export.to_xlsx(s, P("pacco.xlsx"))
    cells = [str(c.value) for w in openpyxl.load_workbook(P("pacco.xlsx")) for r in w.iter_rows() for c in r]
    ok("la citt\u00e0 resta sulla sua riga", any("Rondinelle\n75100 Matera MT" in c for c in cells), cells)
    ok("ogni giorno di apertura sulla sua riga", any("19:30\nsab" in b["text"] for b in s.blocks(0)["blocks"]), [b["text"] for b in s.blocks(0)["blocks"]][:9])


def t_fees_and_pet_card():
    """The totals of a bill of fees: a row whose words come up to its amount does not mix the rows around it. The card
    of a cat, with its initial in a circle and two lists: one list after the other. Three bars side by side in Word."""
    from docx import Document
    from engine import export, looks
    d = fitz.open()
    page = d.new_page()
    tw, y = fitz.TextWriter(page.rect), 60
    for name, much in (("Compenso", "\u20ac 1.445,70"), ("Imponibile", "\u20ac 1.729,06"), ("IVA 22 %", "\u20ac 380,39"), ("Ritenuta d'acconto 20 % su \u20ac 1.662,56", "\u2013 \u20ac 332,51"),
                       ("Bollo (art. 15)", "\u20ac 2,00"), ("Netto da pagare", "\u20ac 1.778,94")):
        tw.append((275.75, y), name, fontsize=12)
        tw.append((544.5 - fitz.Font("helv").text_length(much, 12), y), much, fontsize=12)
        y += 18
    page.draw_rect((48, 245, 547, 327), color=(0.94, 0.7, 0.48), fill=(1, 0.96, 0.9), width=0.75)
    tw.append((78, 296), "N", fontsize=30, font=fitz.Font("hebo"))
    tw.append((131, 270), "Nebbia", fontsize=17, font=fitz.Font("hebo"))
    for x, top, rows in ((131, 283.5, (("Specie", "gatto, europeo"), ("Sesso", "femmina, sterilizzata"), ("Nascita", "12/04/2021"))),
                         (340, 263.5, (("Microchip", "380 260 100 473 915"), ("Proprietario", "Teresa Guarino"), ("Telefono", "349 118 2204"), ("Allergie", "penicillina")))):
        for k, (name, what) in enumerate(rows):
            tw.append((x, top + 13.5 * k), name, fontsize=10)
            tw.append((x + 68, top + 13.5 * k), what, fontsize=10)
    tw.append((48, 360), "Peso 4,35 kg, temperatura 38,4 gradi, tartaro sui premolari superiori: si consiglia una visita entro tre mesi", fontsize=9.6)
    tw.write_text(page)
    for x in (48, 218.5, 389):
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 318, 44))
        pix.set_rect(pix.irect, (220, int(x) % 255, 51))
        page.insert_image((x, 400, x + 159, 422), pixmap=pix)
    s = Session()
    s.open_bytes(d.tobytes(), "parcella.pdf")
    blocks = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("ogni importo con il suo nome", not any("380,39" in b and "Bollo" in b for b in blocks), blocks)
    text = looks.page_text(s.doc[0])
    ok("le due liste della scheda una dopo l'altra", text.index("Specie") < text.index("12/04/2021") < text.index("Microchip") < text.index("penicillina"), text)
    export.to_docx(s, P("parcella.docx"))
    word = Document(P("parcella.docx"))
    ok("tre barre nella stessa riga in Word", any(p._p.xml.count("<a:blip ") == 3 for p in word.paragraphs), [p._p.xml.count("<a:blip ") for p in word.paragraphs])


def t_food_label_and_minutes():
    """The nutrition facts of a label: a frame with a title, a thick line and a table of two columns with a line under
    each row. Two titles side by side, each with a bar at its side. The minutes of a meeting: a title of two lines, and
    paragraphs of two lines that end together."""
    from docx import Document
    from engine import export, marks
    d = fitz.open()
    page = d.new_page()
    black, rows = (0, 0, 0), (("medi per", "100 g"), ("Grassi", "12 g"), ("Carboidrati", "73 g"), ("Fibre", "2,4 g"), ("Proteine", "8,6 g"), ("Sale", "0,35 g"))
    page.draw_rect((223, 66, 394, 200), color=black, width=1.5)
    page.insert_text((228, 80), "Valori nutrizionali", fontsize=10, fontname="hebo")
    page.draw_rect((228, 83.2, 389, 87), color=None, fill=black)
    for k, (name, much) in enumerate(rows):
        y = 99 + 18 * k
        page.insert_text((228, y), name, fontsize=11)
        page.insert_text((389 - fitz.get_text_length(much, fontsize=11), y), much, fontsize=11)
        for a, b in ((228, 348), (348, 389)):
            if k < len(rows) - 1:
                page.draw_rect((a, y + 4, b, y + 4.7), color=None, fill=black)
    page.insert_text((240, 212), "IT 17 0342", fontsize=7)
    for x, name, some in ((48, "Compreso", ("Sopralluogo e progetto", "Smaltimento imballi")), (305, "Non compreso", ("Ponteggio oltre 6 m di altezza", "Opere murarie"))):
        page.draw_rect((x, 240, x + 3, 254), color=None, fill=(0.1, 0.5, 0.3))
        page.insert_text((x + 9, 251), name, fontsize=11.5, fontname="hebo")
        for k, text in enumerate(some):
            page.insert_text((x, 270 + 14 * k), text, fontsize=9.6)
    s = Session()
    s.open_bytes(d.tobytes(), "etichetta.pdf")
    found = marks.tables(s.doc[0])
    ok("la tabella di due colonne con una riga sotto ogni voce", len(found) == 1 and (found[0].row_count, found[0].col_count) == (6, 2), [(t.bbox, t.row_count, t.col_count) for t in found])
    export.to_docx(s, P("etichetta.docx"))
    word = Document(P("etichetta.docx"))
    xml = word.element.xml
    ok("la cornice intorno al titolo e alla tabella", any("Valori nutrizionali" in t.cell(0, 0).text and t.cell(0, 0).tables and "w:tcBorders" in t.cell(0, 0)._tc.xml for t in word.tables), [t.cell(0, 0).text for t in word.tables])
    ok("la riga spessa sotto il titolo", 'w:sz="30"' in xml, xml.count("w:sz="))
    ok("una barra per ciascuno dei due titoli", xml.count('<w:left w:val="single" w:sz="24"') == 2, re.findall("<w:left [^>]*>", xml))

    d = fitz.open()
    page = d.new_page()
    for y, text in ((60, "VERBALE DI ASSEMBLEA CONDOMINIALE"), (79, "Condominio Le Ginestre, Via Dante 80, Matera")):
        page.insert_text((297.5 - fitz.get_text_length(text, "hebo", 13) / 2, y), text, fontsize=13, fontname="hebo")
    y = 110
    for one, two in (("Il giorno 14 dicembre, alle ore 19, in seconda convocazione, presso la sala parrocchiale di San", "Giacomo, si \u00e8 riunita la assemblea ordinaria per discutere e deliberare quanto segue"),
                     ("Punto 1. Chi amministra illustra il rendiconto, che chiude con un avanzo di 418 euro. La assemblea,", "con il voto favorevole di 452 millesimi, approva"),
                     ("Punto 3. Vengono esaminate tre offerte per i lavori di rifacimento del tetto, tutte oltre IVA. Si", "delibera di affidare i lavori alla seconda ditta della lista")):
        words = one.split()
        gap = (499 - sum(fitz.get_text_length(w, "tiro", 11) for w in words)) / (len(words) - 1)
        x = 48
        for w in words:
            page.insert_text((x, y), w + " ", fontsize=11, fontname="tiro")
            x += fitz.get_text_length(w, "tiro", 11) + gap
        page.insert_text((48, y + 14.5), two, fontsize=11, fontname="tiro")
        y += 40
    s = Session()
    s.open_bytes(d.tobytes(), "verbale.pdf")
    export.to_docx(s, P("verbale.docx"))
    paras = [p for p in Document(P("verbale.docx")).paragraphs if p.text.strip()]
    ok("il titolo resta su due righe", [p.text.strip() for p in paras][:2] == ["VERBALE DI ASSEMBLEA CONDOMINIALE", "Condominio Le Ginestre, Via Dante 80, Matera"], [p.text for p in paras])
    ok("tre paragrafi di due righe giustificati", [p.alignment for p in paras[2:]] == [3, 3, 3], [(p.alignment, p.text[:20]) for p in paras[2:]])


def t_checks_and_invitation():
    """Two tables of a check list, one under the other: each of them once. The name of a group inside a table of
    results. An invitation: a day between two lines, two addresses side by side. A price list with its names in boxes."""
    from docx import Document
    from engine import export, looks, marks
    gray, dark = (0.93, 0.93, 0.93), (0.05, 0.33, 0.58)
    d = fitz.open()
    page = d.new_page()
    cuts, tops = (48, 205, 282, 368, 548), []
    y = 100
    for name, rows in (("A motore spento", ("Pneumatici", "Forche", "Cintura")), ("A motore acceso", ("Freno", "Avvisatore", "Sollevamento"))):
        page.draw_rect((48, y, 548, y + 17), color=None, fill=gray)
        page.insert_text((58, y + 12), name, fontsize=10, fontname="hebo")
        y += 20
        tops.append(y)
        for k, row in enumerate(("Controllo", *rows)):
            for a, b, text in zip(cuts, cuts[1:], (row, "OK" if not k else "si", "NO" if not k else "no", "Note" if not k else "")):
                page.draw_rect((a, y, b, y + 20), color=(0.6, 0.6, 0.6), fill=gray if not k else None, width=0.75)
                page.insert_text((a + 5, y + 14), text, fontsize=9.5)
            y += 20
        y += 10
    y += 20                                         # the results of a laboratory
    for a, b, text in zip(cuts, cuts[1:], ("Esame", "Risultato", "Misura", "Riferimento")):
        page.draw_rect((a, y, b, y + 14), color=None, fill=dark)
        page.insert_text((a + 5, y + 10), text, fontsize=8.5, fontname="hebo", color=(1, 1, 1))
    y += 14
    for name, *more in (("EMATOLOGIA",), ("Emoglobina", "12,9", "g/dL", "12,0 - 16,0"), ("Piastrine", "412", "mila", "150 - 400"), ("CHIMICA CLINICA",), ("Trigliceridi", "98", "mg/dL", "150"), ("TSH", "2,08", "mUI/L", "0,27 - 4,20")):
        if not more:
            page.draw_rect((48, y, 548, y + 17), color=None, fill=(0.86, 0.9, 0.95))
        for a, b, text in zip(cuts, cuts[1:], (name, *more)):
            page.insert_text((a + 5, y + 12), text, fontsize=9.5)
        for a, b in zip(cuts, cuts[1:]) if more else ():
            page.draw_rect((a, y + 16.5, b, y + 17), color=None, fill=(0.6, 0.6, 0.7))
        y += 17
    s = Session()
    s.open_bytes(d.tobytes(), "controllo.pdf")
    export.to_docx(s, P("controllo.docx"))
    said = " ".join(c.text for t in Document(P("controllo.docx")).tables for r in t.rows for c in r.cells)
    ok("ogni tabella una volta sola", said.count("Avvisatore") == 1 and said.count("Forche") == 1, (said.count("Avvisatore"), said.count("Forche")))
    groups = [t for t in marks.tables(s.doc[0]) if t.bbox[1] > 300]
    ok("i nomi dei gruppi su una riga loro", len(groups) == 1 and [sum(map(bool, r.cells)) for r in groups[0].rows] == [4, 1, 4, 4, 1, 4, 4], [[sum(map(bool, r.cells)) for r in t.rows] for t in groups])

    d = fitz.open()
    page = d.new_page()
    middle = lambda x, y, text, size=11, font="tiro": page.insert_text((x - fitz.get_text_length(text, font, size) / 2, y), text, fontsize=size, fontname=font)      # noqa: E731
    middle(297.5, 100, "hanno la gioia di annunciare il loro matrimonio")
    for x, text in ((218, "SABATO"), (377, "GIUGNO 2027")):
        for y in (183, 206):
            page.draw_rect((x - 49, y, x + 49, y + 0.75), color=None, fill=(0.69, 0.55, 0.34))
        middle(x, 198.5, text)
    middle(297.5, 205, "12", 34)
    for x, rows in ((186, ("CERIMONIA", "Chiesa di San Pietro Caveoso", "Piazza San Pietro Caveoso 1", "Matera")), (409, ("RICEVIMENTO", "Masseria Fontana di Vite", "Contrada Fontana di Vite 12", "Matera"))):
        for k, text in enumerate(rows):
            middle(x, 270 + 15 * k, text)
    s = Session()
    s.open_bytes(d.tobytes(), "nozze.pdf")
    text = looks.page_text(s.doc[0])
    ok("un indirizzo dopo l'altro", text.index("Chiesa") < text.index("Piazza") < text.index("RICEVIMENTO") < text.index("Masseria") < text.index("Contrada"), text)
    ok("nessun campo tra le due linee del giorno", not s._detect_on(0), s._detect_on(0))
    export.to_docx(s, P("nozze.docx"))
    xml = Document(P("nozze.docx")).element.xml
    ok("una linea sopra e una sotto il giorno e il mese", len(re.findall(r"<w:tcBorders>\s*<w:top w:val=.single[^>]*>\s*<w:bottom w:val=.single[^>]*>\s*</w:tcBorders>", xml)) == 2, re.findall("<w:tcBorders>.*?</w:tcBorders>", xml, re.S)[:3])
    one = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("hanno"))
    s.edit_block(0, one["bbox"], "hanno la grande gioia di annunciare a tutti il loro matrimonio")
    box = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("hanno"))["bbox"]
    ok("la riga cambiata resta in mezzo", abs(box[0] + box[2] - 595) < 6, box)

    d = fitz.open()
    page = d.new_page()
    cuts = (48, 217, 313, 430, 547)
    for a, b, name in zip(cuts[1:], cuts[2:], ("Base", "Plus", "Premium")):
        page.draw_rect((a, 72, b, 105), color=None, fill=(0.42, 0.2, 0.51))
        middle((a + b) / 2, 92, name, 12, "hebo")
    for k, row in enumerate((("", "29", "45", "62"), ("Sala pesi", "si", "si", "si"), ("Corsi", "no", "tre a settimana", "illimitati"), ("Piscina", "no", "no", "si"), ("Sospensione", "no", "30 giorni", "60 giorni"))):
        for a, b, text in zip(cuts, cuts[1:], row):
            page.draw_rect((a, 105 + 25 * k + 24.3, b, 105 + 25 * k + 25), color=None, fill=(0.8, 0.75, 0.85))
            middle((a + b) / 2, 121 + 25 * k, text) if a > 48 else page.insert_text((53, 121 + 25 * k), text, fontsize=11)
    page.draw_rect((48, 104.3, 217, 105), color=None, fill=(0.8, 0.75, 0.85))
    s = Session()
    s.open_bytes(d.tobytes(), "listino.pdf")
    found = marks.tables(s.doc[0])
    ok("i nomi nelle caselle colorate sono la prima riga", len(found) == 1 and found[0].row_count == 6 and abs(found[0].bbox[1] - 72) < 1, [(t.bbox, t.row_count) for t in found])
    ok("nessun campo nell'angolo vuoto", not s._detect_on(0), s._detect_on(0))


def t_ticket_and_final_amount():
    """A ticket: a colour over most of the page and a white stub beside it, whose words keep their lines. A box with
    round ends keeps its border. The words before the box of the final amount grow to the left."""
    from docx import Document
    from engine import export, zones
    d = fitz.open()
    page = d.new_page(width=595, height=281)
    page.draw_rect((0, 0, 420, 277), color=None, fill=(0.1, 0.14, 0.49))
    for y, text, size in ((40, "Festival della Murgia", 10), (65, "Orchestra Sinfonica Lucana", 22), (130, "sab 17 lug", 14)):
        page.insert_text((26, y), text, fontsize=size, color=(1, 1, 1))
    for y, text, size in ((35, "INGRESSO", 11), (150, "MRG-7-012034", 10), (161, "Intero 28,00 euro + prev. 2,00", 8.5), (171, "Nicoletta Bruno", 8.5)):
        page.insert_text((508 - fitz.get_text_length(text, fontsize=size) / 2, y), text, fontsize=size)
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 80, 80))
    pix.set_rect(pix.irect, (0, 90, 0))
    page.insert_image((468, 50, 548, 130), pixmap=pix)
    s = Session()
    s.open_bytes(d.tobytes(), "biglietto.pdf")
    boxes = zones.panels(s.doc[0], [])
    ok("il colore sotto quasi tutta la pagina", len(boxes) == 1 and boxes[0]["bbox"].width == 420, boxes)
    export.to_docx(s, P("biglietto.docx"))
    xml = Document(P("biglietto.docx")).element.xml
    ok("in Word il fondo e' di tutta la parte", 'w:fill="1A247D"' in xml or 'w:fill="19247D"' in xml or 'w:fill="1A247C"' in xml, re.findall('w:fill="[^"]*"', xml))

    d = fitz.open()
    page = d.new_page()
    page.draw_rect((127, 141, 262, 173), color=(0.07, 0.48, 0.4), fill=(0.91, 0.96, 0.95), width=0.75, radius=0.15)
    page.insert_text((150, 160), "Marco Paternoster", fontsize=10)
    page.draw_rect((433, 341, 546, 365), color=(0.1, 0.3, 0.5), width=1.5)
    page.insert_text((429 - fitz.get_text_length("SALDO FINALE EURO", "hebo", 11), 357), "SALDO FINALE EURO", fontsize=11, fontname="hebo")
    page.insert_text((498, 357), "2.001,40", fontsize=11)
    page.insert_text((48, 384), "Data 16/12/2026 Firma ______________________", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "saldo.pdf")
    boxes = zones.panels(s.doc[0], [])
    ok("il bordo di una casella con gli angoli tondi", any(p["fill"] and p["line"] for p in boxes), boxes)
    ok("il nome del campo senza la data prima", any(f[2] == "Firma" for f in s._detect_on(0)), s._detect_on(0))
    one = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("SALDO"))
    s.edit_block(0, one["bbox"], one["text"].replace("SALDO FINALE", "SALDO FINALE COMPLESSIVO"))
    words = [w for w in s.doc[0].get_text("words") if w[4] == "EURO"]
    ok("le parole prima della casella crescono a sinistra", words and words[0][2] < 432, words)


def t_set_in_and_dated():
    """A paragraph of two lines in a narrow column, the first one set in and both full: not two lines against the right
    side. The appointments of a month: each day on a line of its own."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()

    def full(x, y, text, wide):
        words = text.split()
        gap = (wide - sum(fitz.get_text_length(w, "tiro", 9.5) for w in words)) / (len(words) - 1)
        for w in words:
            page.insert_text((x, y), w + " ", fontsize=9.5, fontname="tiro")
            x += fitz.get_text_length(w, "tiro", 9.5) + gap
    y = 100
    for one in (("Sabato scorso il parco torna alle", "famiglie. Nuovi giochi, un campetto in", "erba sintetica e quaranta alberi portati", "dagli alunni della scuola media."),
                ("I lavori, partiti nel 2024, sono costati", "410 mila euro, per meta coperti da fondi")):
        for k, text in enumerate(one):
            if len(one) == 4 and k == 3:
                page.insert_text((48, y), text, fontsize=9.5, fontname="tiro")
            else:
                full(48 if k else 58, y, text, 158 if k else 148)
            y += 13
        y += 8
    for k, text in enumerate(("Appuntamenti", "19 dicembre, ore 18: concerto del coro", "parrocchiale", "28 dicembre, ore 16: tombola in sede", "6 gennaio, ore 10: arriva la Befana al", "parco")):
        page.insert_text((300, 100 + 10.5 * k), text, fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "voce.pdf")
    export.to_docx(s, P("voce.docx"))
    word = Document(P("voce.docx"))
    paras = [p for p in word.paragraphs] + [p for t in word.tables for r in t.rows for c in r.cells for p in c.paragraphs]
    one = next((p for p in paras if p.text.startswith("I lavori")), None)
    ok("due righe rientrate sono un paragrafo", one is not None and "costati 410 mila" in one.text and one.alignment != 2, [(p.text, p.alignment) for p in paras])
    ok("ogni appuntamento comincia una riga", any(p.text.startswith("6 gennaio") for p in paras) and any(p.text.startswith("28 dicembre") for p in paras), [p.text for p in paras])
    blocks = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("anche nel testo da cambiare", any("\n6 gennaio" in b and "coro parrocchiale" in b for b in blocks), blocks)
    b = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("I lavori"))
    s.edit_block(0, b["bbox"], b["text"].replace("sono costati", "sono costati in tutto quasi"))
    rows = [l["bbox"] for o in s.doc[0].get_text("dict")["blocks"] for l in o.get("lines", []) if l["bbox"][1] > 145 and l["bbox"][0] < 200]
    ok("cambiato, resta un paragrafo rientrato", len(rows) > 2 and abs(min(r[0] for r in rows) - 48) < 1 and sum(abs(r[0] - 48) < 1 for r in rows) > 1, rows)


def t_receipt_and_programme():
    """A receipt, written up to its sides: as wide in Word, and the lines of its foot stay one each. In a programme
    the line under an hour is as far from it as on the page."""
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export
    d = fitz.open()
    page = d.new_page(width=227, height=400)
    y = 30
    for text, price in (("PANE DI MATERA IGP", "4,20"), ("FOCACCIA", "3,60"), ("TOTALE EURO", "7,80")):
        page.insert_text((11, y), text, fontsize=10, fontname="cour")
        page.insert_text((216 - fitz.get_text_length(price, "cour", 10), y), price, fontsize=10, fontname="cour")
        y += 16
    y += 20
    for text in ("23-12-2026 11:42", "DOCUMENTO N. 0417-0036", "RT 88MKN004512"):
        page.insert_text((113.5 - fitz.get_text_length(text, "cour", 9) / 2, y), text, fontsize=9, fontname="cour")
        y += 10.4
    s = Session()
    s.open_bytes(d.tobytes(), "scontrino.pdf")
    foot = "\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("in fondo allo scontrino ogni riga resta una riga", "0417-0036\nRT 88" in foot and "11:42\nDOC" in foot, foot)
    export.to_docx(s, P("scontrino.docx"))
    sec = Document(P("scontrino.docx")).sections[0]
    ok("lo scontrino arriva ai suoi margini in Word", 8 <= sec.left_margin.pt < 12 and sec.right_margin.pt < 12, (sec.left_margin.pt, sec.right_margin.pt))

    d = fitz.open()
    page = d.new_page()
    page.insert_text((50, 80), "Programma", fontsize=16)
    for k, text in enumerate(("9:00  Registrazione dei partecipanti", "10:15  Pausa")):
        page.insert_text((50, 120 + 24 * k), text, fontsize=10)
        page.draw_line((50, 131 + 24 * k), (545, 131 + 24 * k), width=0.75, color=(0.8, 0.8, 0.8))
    s = Session()
    s.open_bytes(d.tobytes(), "programma.pdf")
    export.to_docx(s, P("programma.docx"))
    rules = [e for p in Document(P("programma.docx")).paragraphs if p.text.strip() for e in p._p.iter(qn("w:bottom"))]
    ok("la riga sotto un orario sta alla sua distanza", rules and all(6 <= int(e.get(qn("w:space"))) <= 10 for e in rules), [e.get(qn("w:space")) for e in rules])


def t_letterhead_and_who_signs():
    """The street under what a doctor does, and the name in italics under the office of who signs, are lines of
    their own; a street in the middle of a sentence is not."""
    d = fitz.open()
    page = d.new_page()
    for k, text in enumerate(("Dott. Egidio Santarsiero", "Specialista in Medicina Legale", "via Pretoria 118, 85100 Potenza")):
        page.insert_text((50, 60 + 15.7 * k), text, fontsize=11, fontname="tiro")
    page.insert_text((250, 200), "Il Dirigente scolastico", fontsize=10, fontname="tiro")
    page.insert_text((249, 211.5), "prof. Nicola Trombetta", fontsize=10, fontname="tiit")
    page.insert_text((50, 300), "Il sottoscritto dichiara di essere residente a Potenza in", fontsize=11, fontname="tiro")
    page.insert_text((50, 315), "via Pretoria 118, con la propria famiglia", fontsize=11, fontname="tiro")
    s = Session()
    s.open_bytes(d.tobytes(), "relazione.pdf")
    said = "\n\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("la via sotto la professione resta sulla sua riga", "Legale\nvia Pretoria" in said, said)
    ok("il nome di chi firma resta sulla sua riga", "scolastico\nprof. Nicola" in said, said)
    ok("una via dentro una frase non la divide", "Potenza in via Pretoria" in said, said)


def t_notes_with_their_bar():
    """Two notes side by side, each with a coloured bar on its left: side by side in Word too, with both bars."""
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((50, 60), "Piano alimentare settimanale", fontsize=16)
    for x, rows in ((50, ("Consigli", "Bere almeno 1,5 litri d'acqua. Usare olio extraverg. 2", "cucchiai al giorno, a crudo.")), (306, ("Da evitare", "Bibite zuccherate, insaccati, fritti. Il sale va limitato", "a 5 g al giorno."))):
        page.draw_rect((x, 98, x + 3, 134), color=None, fill=(0.18, 0.49, 0.2))
        for k, text in enumerate(rows):
            page.insert_text((x + 11, 108 + 11 * k), text, fontsize=9, fontname="hebo" if not k else "helv")
    page.insert_text((250, 200), "L'Amministratore", fontsize=11)
    page.insert_text((247, 215), "rag. Lucia Petrone", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "piano.pdf")
    export.to_docx(s, P("piano.docx"))
    cells = [c for t in Document(P("piano.docx")).tables for r in t.rows for c in r.cells if c.text.strip()]
    sides = [c for c in cells if any(e.get(qn("w:color")) == "2E7D33" for e in c._tc.iter(qn("w:left")))]
    ok("due note affiancate restano affiancate, con la loro barra", len(cells) == 2 and len(sides) == 2, [(c.text, c._tc.xml.count("2E7D33")) for c in cells])
    said = "\n\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("la carica e il nome di chi firma su due righe", "Amministratore\nrag. Lucia" in said, said)


def t_card_statement_and_gauges():
    """The first row of a striped table is white, between the names of the columns (with a line under them) and the first
    coloured one: names and row are of the table. The bars of a gauge are drawn once in Word. Names in a list stay apart."""
    from engine import export
    d = fitz.open()
    page = d.new_page()
    cols, x = [(50, 100), (100, 260), (260, 400), (400, 540)], lambda c: c[0] + 5
    for c, t in zip(cols, ("Data", "Descrizione", "Luogo", "Importo")):
        page.insert_text((x(c), 110), t, fontsize=9, fontname="hebo")
        page.draw_rect((c[0], 114.5, c[1], 115.2), color=None, fill=(0.1, 0.2, 0.4))
    for k, row in enumerate((("02/11", "Supermercato", "Potenza", "64,20"), ("05/11", "Libreria", "Matera", "23,99"), ("09/11", "Hotel", "Lisbona", "312,00"),
                             ("11/11", "Farmacia", "Tito", "18,75"), ("14/11", "Treno", "Roma", "89,00"), ("19/11", "Ristorante", "Melfi", "42,00"))):
        for c, t in zip(cols, row):
            if k % 2:
                page.draw_rect((c[0], 115.2 + 16.5 * k, c[1], 131.7 + 16.5 * k), color=None, fill=(0.95, 0.96, 0.98))
            page.insert_text((x(c), 127 + 16.5 * k), t, fontsize=9)
    for k, (text, wide) in enumerate((("1.500 kWh", 120), ("2.700 kWh", 180), ("4.200 kWh", 260))):
        page.insert_text((50, 300 + 28 * k), text, fontsize=10)
        page.draw_rect((50, 306 + 28 * k, 370, 315 + 28 * k), color=None, fill=(0.87, 0.87, 0.87))
        page.draw_rect((50, 306 + 28 * k, 50 + wide, 315 + 28 * k), color=None, fill=(0.9, 0.32, 0))
    page.insert_text((50, 450), "Fortunato Paolo (ATA), giustificato", fontsize=9)
    page.insert_text((50, 460.5), "Guida Marta (genitore)", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "carta.pdf")
    t = s._find_tables(0)
    said = [[s.doc[0].get_textbox(c).strip() for c in r] for r in t[0]["rows"]] if t else []
    ok("la tabella a righe alterne ha i nomi e la prima riga", len(t) == 1 and len(said) == 7 and "Data" in said[0][0] and "02/11" in said[1][0], said)
    export.to_docx(s, P("carta.docx"))
    import zipfile
    x = zipfile.ZipFile(P("carta.docx")).read("word/document.xml").decode()
    ok("ogni barra di percentuale una volta sola", x.count("<pic:pic") == 3, x.count("<pic:pic"))
    said = "\n\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("due nomi in elenco restano su due righe", "giustificato\nGuida" in said, said)


def t_curriculum_and_museum_guide():
    """The heading of a curriculum against the right of its narrow column, the lines of an address, the prices of a
    ticket, and the title after a number in a disc, that keeps its distance when it is changed."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    right = lambda y, t, f="hebo", z=12: page.insert_text((160 - fitz.get_text_length(t, f, z), y), t, fontsize=z, fontname=f, color=(0, 0, 0.6))      # noqa: E731
    right(60, "Curriculum Vitae")
    right(74, "Europass")
    page.insert_text((185, 60), "Serena Glionna", fontsize=15, fontname="hebo")
    page.insert_text((185, 72), "via Appia 71, 85100 Potenza - 347 000 1122 - serena.glionna@example.it", fontsize=9.5)
    page.insert_text((185, 83), "Data di nascita 14/02/1994 | Italiana", fontsize=9.5)
    right(110, "2016 - 2019", "helv", 9.5)
    page.insert_text((185, 110), "Laurea magistrale in Biotecnologie", fontsize=9.5, fontname="hebo")
    page.insert_text((185, 121), "Universita degli Studi della Basilicata", fontsize=9.5)
    page.draw_circle((56, 194), 7.5, color=None, fill=(0.36, 0.25, 0.2))
    page.insert_text((53.5, 197.5), "1", fontsize=9, fontname="hebo", color=(1, 1, 1))
    page.insert_text((70, 198), "Sala dei reperti", fontsize=12, fontname="tibo", color=(0.36, 0.25, 0.2))
    for k, t in enumerate(("Biglietti", "intero 6,00 $", "ridotto 4,00 $")):
        page.insert_text((290, 312 + 11 * k), t, fontsize=9, fontname="tibo" if not k else "tiro")
    s = Session()
    s.open_bytes(d.tobytes(), "curriculum.pdf")
    said = "\n\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("indirizzo, laurea e prezzi una riga ciascuno", all(t in said for t in ("example.it\nData", "Biotecnologie\nUniversita", "6,00 $\nridotto")), said)
    export.to_docx(s, P("curriculum.docx"))
    word = Document(P("curriculum.docx"))
    paras = [p for p in word.paragraphs] + [p for t in word.tables for r in t.rows for c in r.cells for p in c.paragraphs]
    head = next(p for p in paras if p.text.startswith("Curriculum"))
    ok("l'intestazione resta lontana dal nome", head.alignment != 2 or (head.paragraph_format.right_indent and head.paragraph_format.right_indent.pt > 6), (head.alignment, head.paragraph_format.right_indent))
    b = next(b for b in s.blocks(0)["blocks"] if "Sala dei" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("reperti", "ritrovamenti"))
    w = [w for w in s.doc[0].get_text("words") if w[4] == "Sala"]
    ok("il titolo dopo il numero nel disco resta al suo posto", len(w) == 1 and abs(w[0][0] - 70) < 1, w)


def t_appeal_timetable_invoice():
    """A sentence goes on after "avv.", also where MuPDF sees two paragraphs; the signs explained under a timetable are
    a line each; an address of three lines against the right margin grows towards the left."""
    d = fitz.open()
    page = d.new_page()
    for k, t in enumerate(("Per la sig.ra Carmela Ruggieri (C.F. RGGCML79T51F052Q), rappresentata e difesa dall'avv.",
                           "Pasquale Dilena, elettivamente domiciliata presso il suo studio in Matera, vico Lombardi 3, PEC", "p.dilena@pec.example,")):
        page.insert_text((48, 125 + 20.4 * k), t, fontsize=12, fontname="tiro")
    for k, t in enumerate(("S prosegue fino a Rione Lucania", "| la corsa non ferma")):
        page.insert_text((302, 300 + 9.2 * k), t, fontsize=8)
    for k, t in enumerate(("14 Harbour Lane", "Bristol BS1 4RW", "VAT GB 294 5518 02")):
        page.insert_text((547 - fitz.get_text_length(t, "helv", 10), 400 + 11.2 * k), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "ricorso.pdf")
    said = "\n\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("dopo avv. la frase continua", "dall'avv. Pasquale" in said, said)
    ok("i segni di un orario una riga ciascuno", "Lucania\n| la corsa" in said, said)
    b = next(b for b in s.blocks(0)["blocks"] if "Harbour" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("Harbour", "Old Harbour").replace("Bristol", "Bristol City"))
    rows = [l["bbox"] for q in s.doc[0].get_text("dict")["blocks"] for l in q["lines"] if l["bbox"][1] > 380]
    ok("l'indirizzo a destra resta contro il margine", len(rows) == 3 and all(abs(q[2] - 547) < 1 for q in rows), rows)


def t_office_and_its_street():
    """The name of an office in capitals, what it does and its street are a line each, in Word too."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    for k, t in enumerate(("AGENZIA DELLE ENTRATE-RISCOSSIONE", "Agente della riscossione per la provincia di Potenza", "via del Gallitello 89 \u2013 85100 Potenza")):
        page.insert_text((48, 60 + 10.4 * k), t.replace("\u2013", "-"), fontsize=9, fontname="hebo" if not k else "helv")
    page.insert_text((320, 60), "Destinatario", fontsize=9)
    page.insert_text((48, 140), "Il responsabile del procedimento di emissione ha disposto la notifica della cartella entro sessanta giorni dalla data.", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "cartella.pdf")
    said = "\n\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("ufficio, attivita e via una riga ciascuno", "RISCOSSIONE\nAgente" in said and "Potenza\nvia del" in said, said)
    export.to_docx(s, P("cartella.docx"))
    word = Document(P("cartella.docx"))
    said = [p.text for p in word.paragraphs] + [p.text for t in word.tables for r in t.rows for c in r.cells for p in c.paragraphs]
    ok("ufficio, attivita e via una riga ciascuno anche in Word", any(t.startswith("Agente della") and "via" not in t for t in said) and any(t.startswith("via del") for t in said), said)


def t_two_photographs_and_dots_in_cells():
    """Two fading pictures drawn one after the other are two, side by side in Word; the dots of a list in a cell stay."""
    from docx import Document
    from engine import export, pages as PG
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 60), "Il restauro della fontana", fontsize=16)
    x = d.get_new_xref()
    d.update_object(x, "<</ShadingType 2/ColorSpace/DeviceRGB/Coords[0 640 0 740]/Extend[true true]/Function<</FunctionType 2/Domain[0 1]/C0[.1 .4 .8]/C1[.7 .9 1]/N 1>>>>")
    kind, own = d.xref_get_key(page.xref, "Resources")
    d.xref_set_key(int(own.split()[0]) if kind == "xref" else page.xref, "Shading" if kind == "xref" else "Resources/Shading", f"<</S1 {x} 0 R>>")
    c = page.get_contents()[-1]
    d.update_stream(c, d.xref_stream(c) + b" q 48 640 245 100 re W n /S1 sh Q q 302 640 245 100 re W n /S1 sh Q")
    page.insert_text((60, 218), "Abbiamo ritrovato sotto l'intonaco i colori originali del 1884, dice chi ha guidato il restauro", fontsize=10)
    for x in (48, 302):
        for n, t in enumerate(("I lavori sono durati venti mesi, quattro in", "di quanto era previsto, perche durante gli", "scavi si trova una cisterna medievale e poi", "le vasche sono state rifatte in pietra qui")):
            page.insert_text((x, 250 + 13 * n), t, fontsize=11.8)
    d = fitz.open("pdf", d.tobytes())
    page = d[0]
    ok("due figure sfumate accanto", [round(r.x0) for r in PG.shades(page)] == [48, 302], PG.shades(page))
    s = Session()
    s.open_bytes(d.tobytes(), "foto.pdf")
    export.to_docx(s, P("foto.docx"))
    shown = [p._p.xml.count("<w:drawing>") for p in Document(P("foto.docx")).paragraphs]
    ok("due fotografie accanto anche in Word", 2 in shown, shown)
    d = fitz.open()
    page = d.new_page()
    for x in (60, 160, 300, 400):
        page.draw_line((x, 100), (x, 190))
    for y in (100, 120, 150, 190):
        page.draw_line((60, y), (400, y))
    for x, y, t in ((66, 114, "Fase"), (166, 114, "Materiali"), (306, 114, "Tempo"), (66, 132, "Stimolo"), (180, 132, "cartellone"), (180, 143, "pennarelli"), (306, 132, "1 ora"),
                    (66, 162, "Ricerca"), (180, 162, "bottiglie"), (180, 173, "sabbia, ghiaia"), (180, 184, "carbone attivo"), (306, 162, "3 ore")):
        page.insert_text((x, y), t, fontsize=9)
        if x == 180:
            page.draw_circle((170, y - 3), 1.5, color=None, fill=(0, 0, 0))
    s = Session()
    s.open_bytes(d.tobytes(), "materiali.pdf")
    export.to_docx(s, P("materiali.docx"))
    said = [c.text for r in Document(P("materiali.docx")).tables[0].rows for c in r.cells]
    ok("i punti di un elenco in una cella", "\u2022 cartellone\n\u2022 pennarelli" in said and "\u2022 bottiglie\n\u2022 sabbia, ghiaia\n\u2022 carbone attivo" in said, said)


def t_total_without_a_line_and_boxes_to_write():
    """The total of a table with lines at its head and foot only is a row; lines side by side under some words stay at one height."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    for y in (90, 106, 166):
        for a, b in zip((48, 184, 304, 418), (184, 304, 418, 548)):
            page.draw_rect((a, y, b, y + 1), color=None, fill=(0, 0, 0))
    for n, row in enumerate((("Elemento", "Spessore", "Peso", "Carico"), ("Tavolato", "3,0", "5,0", "0,15"), ("Isolante", "12,0", "1,6", "0,19"), ("Coppi", "4,0", "2,0", "0,60"), ("Totale G", "", "", "0,94"))):
        for x, t in zip((52, 270, 390, 520), row):
            page.insert_text((x, 102 + 15 * n), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "carichi.pdf")
    export.to_docx(s, P("carichi.docx"))
    rows = [[c.text for c in r.cells] for r in Document(P("carichi.docx")).tables[0].rows]
    ok("il totale senza una linea sopra ha la sua riga", len(rows) == 5 and rows[-1][0] == "Totale G" and rows[-1][-1] == "0,94", rows)
    d = fitz.open()
    page = d.new_page()
    for x, name, said in ((48, "Data dell'incidente", "18/12/2026"), (217, "Ora", "17:35"), (386, "Luogo", "Potenza, via Appia 210")):
        page.insert_text((x, 74), name, fontsize=7)
        page.insert_text((x, 85), said, fontsize=10)
        page.draw_rect((x, 88, x + 163, 88.7), color=None, fill=(0.6, 0.6, 0.6))
    page.insert_text((48, 120), "Il veicolo B usciva da un parcheggio senza dare la precedenza, il veicolo A procedeva a bassa velocita", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "sinistro.pdf")
    export.to_docx(s, P("sinistro.docx"))
    word = Document(P("sinistro.docx"))
    lined = [[c._tc.xml.count("<w:pBdr>") for c in r.cells] for t in word.tables for r in t.rows]
    ok("tre linee accanto alla stessa altezza", not any("<w:pBdr>" in p._p.xml for p in word.paragraphs) and any(sum(r) == 3 for r in lined), lined)


def t_totals_marks_and_times():
    """The totals under a table without a line at their foot; numbers in circles; a time with its text set in beside it."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    cols = ((48, 142), (142, 283), (283, 400), (400, 547))
    for a, b in cols:
        page.draw_rect((a, 80, b, 96), color=None, fill=(0.15, 0.2, 0.22))
    for y in (111, 127, 142):
        for a, b in cols:
            page.draw_rect((a, y - 0.7, b, y), color=None, fill=(0.8, 0.8, 0.8))
    for n, row in enumerate((("Nome", "Mill.", "Totale", "Saldo"), ("Abiusi", "112,40", "1.165,70", "34,30"), ("Cerone", "98,15", "1.019,15", "19,15"), ("D'Andrea", "131,00", "1.095,10", "10,00"), ("TOTALE", "341,55", "3.279,95", "63,45"))):
        for x, t in zip((51, 240, 350, 510), row):
            page.insert_text((x, 91 + 15.4 * n), t, fontsize=8.5, color=(1, 1, 1) if not n else (0, 0, 0))
    page.insert_text((48, 180), "Attenzione: i saldi vanno versati entro il 31 gennaio 2027 sul conto del condominio.", fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "riparto.pdf")
    rows = [[" ".join(page.get_textbox(c).split()) if c else None for c in r] for r in s._find_tables(0)[0]["rows"]]
    ok("i totali senza linea sotto sono della tabella", len(rows) == 5 and rows[-1][0] == "TOTALE", rows)
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 100), "Valutazione:", fontsize=10)
    for k in range(5):
        page.draw_circle((120 + 17 * k, 96.5), 5.6, width=0.7)
        page.insert_text((117.8 + 17 * k, 99.4), str(k + 1), fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "voti.pdf")
    export.to_docx(s, P("voti.docx"))
    said = [p.text for p in Document(P("voti.docx")).paragraphs if p.text.strip()]
    ok("numeri nei cerchi su una riga in Word", len(said) == 1 and "\u25cb" not in said[0] and said[0].split() == ["Valutazione:", "1", "2", "3", "4", "5"], said)
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 100), "10:00", fontsize=10, fontname="hebo", color=(0, 0.4, 0.7))
    page.insert_text((87, 100), "Visita guidata al centro storico: Spaccanapoli, Santa Chiara,", fontsize=10)
    page.insert_text((87, 111.5), "Cappella Sansevero (biglietto a parte)", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "gita.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "Visita" in b["text"])
    if b["text"].startswith("10:00"):
        s.edit_block(0, b["bbox"], b["text"].replace("Visita guidata", "Lunga visita con la guida"))
        got = {w[4]: round(w[0]) for w in s.doc[0].get_text("words")}
        ok("l'orario e il testo accanto restano dove sono", got["10:00"] == 48 and got["Lunga"] == 87, got)


def t_deed_and_item_after_its_dot():
    """The far lines of a deed go on after "via" and "n."; an item alone at the head of a column stays after its dot when it grows."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((63, 134), "L'anno duemilaventisei, il giorno ventidue del mese di dicembre, nel mio studio in via", fontsize=12, fontname="tiro")
    page.insert_text((63, 155), "Ridola n. 40.", fontsize=12, fontname="tiro")
    page.insert_text((63, 200), "- OKAFOR Daniel, nato a Lagos (Nigeria) il 17 luglio 1989, residente qui, in via Lucana n.", fontsize=12, fontname="tiro")
    page.insert_text((63, 221), "220, codice fiscale KFR DNL 89L17 Z335 P.", fontsize=12, fontname="tiro")
    s = Session()
    s.open_bytes(d.tobytes(), "rogito.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("via e n. a fine riga, con le righe lontane", any("in via Ridola" in t for t in said) and any("n. 220," in t for t in said), said)
    d = fitz.open()
    page = d.new_page()
    page.draw_circle((216, 39), 1.3, color=None, fill=(0, 0, 0))
    page.insert_text((222, 42), "negli ultimi tre mesi di gravidanza.", fontsize=8)
    for n, t in enumerate(("Avvertenza: medicinali come questo", "possono essere associati a un modesto", "aumento del rischio di infarto.")):
        x = 342.6 - fitz.get_text_length(t, fontsize=8)
        page.insert_text((x, 62 + 10 * n), t, fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "foglio.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "negli" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("negli ultimi", "durante gli ultimi"))
    got = {w[4]: round(w[0]) for w in s.doc[0].get_text("words")}
    ok("la voce resta dopo il suo punto", got.get("durante") == 222, got)


def t_newsletter_and_who_signed():
    """A line across the page over a short foot, a small button; who signed, in bold under "Signed"; a line to sign on under a ticked box."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((164, 60, 212, 77), color=None, fill=(0.96, 0.5, 0.09))
    page.insert_text((175, 71), "Iscriviti", fontsize=8.5, color=(1, 1, 1))
    page.draw_rect((48, 267, 547, 268.5), color=None, fill=(0.1, 0.37, 0.12))
    page.insert_text((112, 281), "Ricevi questa lettera perche sei socio. Orto in Comune APS, via Verrastro 9, 85100 Potenza, tel. 0971 1", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "lettera.pdf")
    export.to_docx(s, P("lettera.docx"))
    word = Document(P("lettera.docx"))
    ok("la linea larga dice il margine", 46 < word.sections[0].left_margin.pt < 50, word.sections[0].left_margin.pt)
    ok("un pulsante piccolo resta un pulsante", any("Iscriviti" in c.text for t in word.tables for r in t.rows for c in r.cells))
    d = fitz.open()
    page = d.new_page()
    page.insert_text((468, 300), "Firmato digitalmente", fontsize=8.5)
    page.insert_text((466, 309.7), "dr. Pietro Cancellara", fontsize=8.5, fontname="hebo")
    s = Session()
    s.open_bytes(d.tobytes(), "referto.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("chi ha firmato ha la sua riga", any("digitalmente\ndr." in t for t in said) or "dr. Pietro Cancellara" in said, said)
    d = fitz.open()
    page = d.new_page()
    tw = fitz.TextWriter(page.rect)
    tw.append((48, 260), "\u2610", font=fitz.Font("cjk"), fontsize=9)
    tw.append((59, 260), "Acconsento alla ricezione di offerte", fontsize=9)
    tw.write_text(page)
    for x, t in ((48, "Luogo e data"), (222, "Firma del cliente"), (396, "Firma dell'addetto")):
        page.draw_line((x, 280), (x + 152, 280))
        page.insert_text((x + 50, 290), t, fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "contratto.pdf")
    got = [q["name"] for q in s.detect_fields()["fields"]]
    ok("la linea della firma ha il nome scritto sotto", "Luogo e data" in got, got)


def t_prescription_chart_and_dishes():
    """How to take a medicine and where it was written are lines of their own; who directs comes before the offices; dots up to a price."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    for y, t in ((100, "Amoxicillina 875 mg compresse, n. 1 scatola"), (111, "S: 1 compressa ogni 12 ore per 7 giorni, dopo i pasti"),
                 (150, "Sig.ra Di Lucchio Teresa, nata il 04/08/1975"), (161, "Melfi, 22/12/2026")):
        page.insert_text((50, y), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "ricetta.pdf")
    said = "\n".join(b["text"] for b in s.blocks(0)["blocks"]).split("\n")
    ok("come si prende una medicina ha la sua riga", any(t.startswith("S: 1") for t in said), said)
    ok("luogo e data hanno la loro riga", "Melfi, 22/12/2026" in said, said)
    d = fitz.open()
    page = d.new_page(width=842, height=595)
    for k, (x, y, a, b) in enumerate(((357, 63, "Presidente", "Loredana Viggiani"), (357, 110, "Direttore", "Kwame Mancusi"), (63, 173, "Uffici", "Gina Telesca"),
                                      (259, 173, "Scuole", "Luca Bochicchio"), (455, 173, "Assistenza", "Fatima Lorusso"), (651, 173, "Lavoro", "Piero Grippo"))):
        page.draw_rect((x, y, x + 127, y + 31), color=(0.2, 0.2, 0.6), fill=(0.9, 0.9, 0.96))
        for t, dy in ((a, 13), (b, 24)):
            page.insert_text((x + 63.5 - fitz.get_text_length(t, fontsize=9) / 2, y + dy), t, fontsize=9)
        for n in range(3 if k > 1 else 0):
            page.insert_text((x + 6, 217 + 10 * n), "compito %d dell'ufficio %d" % (n + 1, k), fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "organigramma.pdf")
    s.export_text(P("organigramma.txt"))
    said = open(P("organigramma.txt"), encoding="utf-8").read()
    ok("chi dirige viene prima degli uffici", said.index("Presidente") < said.index("Direttore") < said.index("Uffici"), said)
    d = fitz.open()
    page = d.new_page()
    for y, a, b in ((100, "Margherita", "5,50"), (130, "Marinara", "4,50"), (160, "Diavola", "7,00")):
        page.insert_text((50, y), a, fontsize=10)
        page.insert_text((300, y), b, fontsize=10)
        x = 52 + fitz.get_text_length(a, fontsize=10)
        while x < 296:
            page.draw_rect((x, y - 1, x + 0.75, y - 0.25), color=None, fill=(0, 0, 0))
            x += 1.5
    s = Session()
    s.open_bytes(d.tobytes(), "menu.pdf")
    export.to_docx(s, P("menu_puntini.docx"))
    xml = Document(P("menu_puntini.docx")).element.xml
    ok("i puntini arrivano fino al prezzo", 'w:leader="dot"' in xml)


def t_payment_notice_and_columns():
    """Low strips with a name in them, a button far from the title; what is over a line from side to side comes first; two lines against both sides."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 70), "Mensa scolastica", fontsize=16)
    page.draw_rect((448, 45, 548, 67.5), color=None, fill=(0, 0.4, 0.8))
    t = "COMUNE DI MELFI"
    page.insert_text((498 - fitz.get_text_length(t, fontsize=8.5) / 2, 59), t, fontsize=8.5, color=(1, 1, 1))
    for x, t in ((48, "ENTE CREDITORE"), (304, "DESTINATARIO")):
        page.draw_rect((x, 83, x + 243, 95), color=None, fill=(0.07, 0.07, 0.07))
        page.insert_text((x + 5, 92), t, fontsize=8, color=(1, 1, 1))
        for k in range(3):
            page.insert_text((x, 105 + 10 * k), "riga %d di %s" % (k + 1, t.lower()), fontsize=9)
    for x, t in ((48, "SITO"), (306, "TERRITORIO")):
        for k in range(4):
            page.insert_text((x, 200 + 10 * k), "%s riga %d: paga con le carte o dal conto corrente" % (t, k + 1), fontsize=9)
    page.draw_rect((48, 250, 548, 250.75), color=None, fill=(0, 0, 0))
    for x, t in ((48, "BANCHE"), (306, "RATA")):
        for k in range(4):
            page.insert_text((x, 265 + 10 * k), "%s riga %d: codice dell'avviso e importo" % (t, k + 1), fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "avviso.pdf")
    export.to_docx(s, P("avviso.docx"))
    word = Document(P("avviso.docx"))
    ok("il pulsante e le strisce restano in Word", all('w:fill="%s"' % c in "".join(t._tbl.xml for t in word.tables) for c in ("0066CC", "121212")),
       re.findall('w:fill="[^"]*"', word.element.xml))
    s.export_text(P("avviso.txt"))
    said = open(P("avviso.txt"), encoding="utf-8").read()
    ok("il tagliando viene dopo quello che sta sopra la sua linea", said.index("TERRITORIO riga 4") < said.index("BANCHE riga 1") < said.index("RATA riga 1"), said)
    d = fitz.open()
    page = d.new_page()
    tw = fitz.TextWriter(page.rect)
    font, x = fitz.Font("helv"), 50
    for w in "Togliete un colore dal mazzo e a ogni turno fate tre azioni invece di".split():
        tw.append((x, 100), w + " ", font=font, fontsize=9)
        x += font.text_length(w, 9) + 4
    tw.append((50, 111), "due, ma si costruisce una volta sola.", font=font, fontsize=9)
    tw.append((50, 160), "Togliete un colore dal mazzo e a ogni turno fate tre azioni invece di", font=font, fontsize=9)
    tw.append((50, 171), "tre, ma si costruisce una volta sola.", font=font, fontsize=9)
    tw.write_text(page)
    s = Session()
    s.open_bytes(d.tobytes(), "gioco.pdf")
    export.to_docx(s, P("gioco.docx"))
    how = [str(p.alignment) for p in Document(P("gioco.docx")).paragraphs if p.text.strip()]
    ok("due righe fino al margine, solo se gli spazi sono larghi", len(how) == 2 and "JUSTIFY" in how[0] and "JUSTIFY" not in how[1], how)
    d = fitz.open()
    page = d.new_page()
    for k, t in enumerate(("Direzione Provinciale", "Ufficio di Potenza", "Servizi", "Sportello 4")):
        page.insert_text((48, 53 + 9 * k), t, fontsize=7)
    page.insert_text((232, 68), "Visura per soggetto", fontsize=14, fontname="hebo")
    for k, t in enumerate(("Data: 24/12/2026 - Ora:", "10.14.52", "Visura n.: T104482", "Pag: 1")):
        page.insert_text((547 - fitz.get_text_length(t, fontsize=7), 53 + 9 * k), t, fontsize=7)
    s = Session()
    s.open_bytes(d.tobytes(), "visura.pdf")
    s.export_text(P("visura.txt"))
    said = open(P("visura.txt"), encoding="utf-8").read()
    ok("il titolo non sta in mezzo alle righe a destra", "T104482\nPag: 1" in said, said)


def t_register_forecast_and_expenses():
    """A title in the middle of a wide cell; a firm and its town; a coloured box beside the text, read after it; the lines of who signs under a long row."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    for x0, x1 in ((40, 135), (135, 460), (460, 555)):
        page.draw_rect((x0, 40, x1, 74), color=(0, 0, 0), width=0.75)
    for y, t in ((52, "Panificio Grippo snc"), (62, "Rionero in Vulture")):
        page.insert_text((47, y), t, fontsize=8.5)
    t = "Registro delle temperature"
    page.insert_text((300 - fitz.get_text_length(t, "hebo", 12) / 2, 60), t, fontsize=12, fontname="hebo")
    page.insert_text((467, 57), "Mese: dicembre", fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "registro.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("la ditta e il suo paese su due righe", "Panificio Grippo snc\nRionero in Vulture" in said, said)
    export.to_docx(s, P("registro_haccp.docx"))
    cell = next(c for t in Document(P("registro_haccp.docx")).tables for r in t.rows for c in r.cells if "Registro" in c.text)
    ok("titolo in mezzo a una cella larga", str(cell.paragraphs[0].alignment).startswith("CENTER"), cell.paragraphs[0].alignment)
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((385, 94, 548, 208), color=None, fill=(0.88, 0.96, 1))
    for y, t in ((108, "Allerta"), (124, "Gialla: Vulture"), (140, "Arancione: costa"), (156, "Verde: Metapontino")):
        page.insert_text((393, y), t, fontsize=9)
    page.insert_text((48, 112), "Situazione", fontsize=12, fontname="hebo")
    for k in range(5):
        page.insert_text((48, 130 + 11 * k), "Riga %d: una perturbazione raggiunge la regione nel pomeriggio" % (k + 1), fontsize=9.5)
    page.insert_text((48, 230), "Previsioni", fontsize=12, fontname="hebo")
    for k, row in enumerate((("Localita", "Cielo", "Vento"), ("Potenza", "neve", "45 km/h"), ("Matera", "nubi", "30 km/h"))):
        for x, t in zip((48, 230, 450), row):
            page.insert_text((x, 250 + 16 * k), t, fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "meteo.pdf")
    s.export_text(P("meteo.txt"))
    said = open(P("meteo.txt"), encoding="utf-8").read()
    ok("il riquadro a destra viene dopo il testo", said.index("Situazione") < said.index("Riga 5") < said.index("Allerta") < said.index("Verde") < said.index("Previsioni"), said)
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 228), "Allegati: n. 5 scontrini, n. 2 ricevute di pedaggio. Rimborso con bonifico insieme allo stipendio di dicembre.", fontsize=9.5)
    for x, t in ((48, "Il dipendente"), (223, "Il responsabile"), (398, "L'amministrazione")):
        page.draw_line((x, 258), (x + 150, 258))
        page.insert_text((x + 75 - fitz.get_text_length(t, fontsize=8) / 2, 268), t, fontsize=8)
    page.insert_text((48, 400), "Nato a", fontsize=9)
    page.draw_line((84, 402), (300, 402))
    page.insert_text((310, 400), "Prov.", fontsize=9)
    x = 310 + fitz.get_text_length("Prov.", fontsize=9) + 7.5
    page.draw_line((x, 402), (x + 45, 402))
    s = Session()
    s.open_bytes(d.tobytes(), "spese.pdf")
    got = [q["name"] for q in s.detect_fields()["fields"]]
    ok("chi firma, e la provincia", {"Il dipendente", "Il responsabile", "L'amministrazione", "Prov"} <= set(got), got)


def t_power_of_attorney_and_days():
    """Two lines against both sides, the first set in; "n. CA48" is no item of a list; the boxes of the days, with strips as wide as they are."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    font, tw = fitz.Font("tiro"), fitz.TextWriter(page.rect)

    def row(x, y, words, end=None):
        words = words.split()
        free = font.text_length(" ", 11) if end is None else (end - x - sum(font.text_length(w, 11) for w in words)) / (len(words) - 1)
        for w in words:
            tw.append((x, y), w + " ", font=font, fontsize=11)
            x += font.text_length(w, 11) + free
    row(68, 100, "suo procuratore speciale la sig.ra Gina Telesca, nata a Potenza il giorno 19 giugno 1984, codice", 547)
    row(50, 119, "TLSGNI84H59G942Q, perche in suo nome possa firmare.")
    row(50, 200, "Attesto che la firma e stata apposta in mia presenza dal sig. Piero Grippo, con carta di identita", 547)
    row(50, 214, "n. CA48210KL rilasciata dal Comune di Melfi.")
    tw.write_text(page)
    s = Session()
    s.open_bytes(d.tobytes(), "procura.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("la frase va avanti nella riga dopo", len(said) == 2 and "codice TLSGNI" in said[0] and "identita n. CA48" in said[1], said)
    export.to_docx(s, P("procura.docx"))
    how = [str(p.alignment) for p in Document(P("procura.docx")).paragraphs if p.text.strip()]
    ok("giustificati anche in Word", len(how) == 2 and all("JUSTIFY" in h for h in how), how)
    d = fitz.open()
    page = d.new_page()
    for k, (day, what) in enumerate((("Lunedi", ("Umido",)), ("Martedi", ("Plastica", "Metalli")), ("Mercoledi", ("Umido", "Carta")), ("Giovedi", ("Vetro",)))):
        x = 40 + 130 * k
        page.draw_rect((x, 100, x + 124, 172), color=(0.18, 0.49, 0.2), width=0.75)
        page.draw_rect((x, 100, x + 124, 115), color=None, fill=(0.18, 0.49, 0.2))
        page.insert_text((x + 62 - fitz.get_text_length(day, fontsize=9) / 2, 111), day, fontsize=9, color=(1, 1, 1))
        for n, t in enumerate(what):
            page.draw_rect((x + 6, 122 + 18 * n, x + 118, 135 + 18 * n), color=None, fill=(0.99, 0.85, 0.2))
            page.insert_text((x + 62 - fitz.get_text_length(t, fontsize=8) / 2, 131.5 + 18 * n), t, fontsize=8)
    for x, t in ((40, "Umido"), (300, "Plastica")):
        page.insert_text((x, 200), t, fontsize=10)
        for n in range(3):
            page.insert_text((x, 214 + 11 * n), "riga %d di quello che si mette in %s" % (n + 1, t), fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "rifiuti.pdf")
    s.export_text(P("rifiuti.txt"))
    said = open(P("rifiuti.txt"), encoding="utf-8").read()
    ok("prima i giorni, poi che cosa si mette", said.index("Martedi") < said.index("Giovedi") < said.index("riga 1 di quello che si mette in Umido"), said)
    export.to_docx(s, P("rifiuti.docx"))
    xml = Document(P("rifiuti.docx")).element.xml
    paras = [p for t in Document(P("rifiuti.docx")).tables for r in t.rows for c in r.cells for p in c.paragraphs if p.text in ("Lunedi", "Plastica", "Metalli")]
    ok("le strisce sono larghe come nella pagina", len(paras) == 3 and all("w:shd" in p._p.pPr.xml and "w:shd" not in p.runs[0]._r.xml for p in paras), re.findall("w:shd[^/]*", xml))


def t_wedding_menu_and_warranty():
    """The dishes under a title are one a line; three equal lines, each with its name over it; a coloured strip that touches a table; the longest line of a centred page."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page(width=420, height=595)
    y, grey, ink = 60, (0.55, 0.43, 0.39), (0.3, 0.2, 0.18)
    for t, size, color, font in (("Primi", 12, grey, "helv"), ("Strascinati con peperone crusco e mollica", 11, ink, "tiro"), ("Risotto agli asparagi selvatici", 11, ink, "tiro"),
                                 ("Greco di Matera 2025", 9, grey, "tiit"), ("Dolce", 12, grey, "helv"), ("Torta nuziale alle mandorle e fichi", 11, ink, "tiro"),
                                 ("Avvisateci di allergie e intolleranze: la cucina ha pronte alternative per ogni portata", 9, grey, "tiit")):
        page.insert_text((210 - fitz.get_text_length(t, font, size) / 2, y), t, fontname=font, fontsize=size, color=color)
        y += 15 if size > 9 else 27
    s = Session()
    s.open_bytes(d.tobytes(), "menu.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("ogni piatto sulla sua riga", not any("mollica Risotto" in t for t in said), said)
    export.to_docx(s, P("menu.docx"))
    last = next(p for p in Document(P("menu.docx")).paragraphs if p.text.startswith("Avvisateci"))
    ok("la riga piu lunga resta in centro", "CENTER" in str(last.alignment), last.alignment)
    d = fitz.open()
    page = d.new_page()
    page.insert_text((70, 100), "Da spedire al produttore", fontname="hebo", fontsize=8)
    page.insert_text((70, 109), "Matricola LU9-2026-00418", fontsize=8)
    for x, t in ((187, "Cognome e nome"), (304, "Indirizzo"), (420, "Firma")):
        page.insert_text((x, 100), t, fontsize=8)
        page.draw_line((x, 115.5), (x + 104, 115.5), color=(0.3, 0.3, 0.3), width=0.75)
    s = Session()
    s.open_bytes(d.tobytes(), "garanzia.pdf")
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("i nomi sopra le righe da riempire", names == ["Cognome e nome", "Indirizzo", "Firma"], names)
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48, 200, 548, 218.6), color=None, fill=(0.27, 0.15, 0.63))
    page.insert_text((54, 213), "Primo anno", fontname="hebo", fontsize=11, color=(1, 1, 1))
    page.insert_text((507, 213), "36 CFU", fontname="hebo", fontsize=11, color=(1, 1, 1))
    for r in range(5):
        page.draw_line((48, 218 + 17 * r), (548, 218 + 17 * r), color=(0.82, 0.77, 0.91), width=0.75)
    for r, cells in enumerate((("Insegnamento", "SSD", "CFU"), ("Matematica", "MAT/05", "9"), ("Ecologia", "BIO/07", "12"), ("Fisica", "FIS/07", "9"))):
        for x, t in zip((54, 380, 480), cells):
            page.insert_text((x, 230 + 17 * r), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "piano.pdf")
    export.to_docx(s, P("piano.docx"))
    box = next((t for t in Document(P("piano.docx")).tables if "Primo anno" in t.cell(0, 0).text), None)
    ok("la fascia che tocca la tabella resta una fascia", box is not None and re.search('w:tcPr.{0,400}w:fill="45', box._tbl.xml, re.S), box and re.findall("w:shd.*", box._tbl.xml))


def t_notice_of_competition_and_ticket():
    """The item of a list goes on in another block that holds the next item too; who signs, in the middle of three lines; a ticket with its stub."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    size = 11
    for x, y, t in ((57, 100, "a. cittadinanza italiana o di uno Stato dell'Unione europea;"), (56.5, 113, "b. eta non inferiore a 18 anni;"),
                    (57, 126, "c. diploma di istruzione secondaria di secondo grado, conseguito al termine di un percorso di cinque anni")):
        page.insert_text((x, y), t, fontname="tiro", fontsize=size)
    page.insert_text((67.5, 138.8), "presso un istituto statale o paritario;", fontname="tiro", fontsize=size)
    page.insert_text((56.5, 151.5), "d. assenza di condanne penali.", fontname="tiro", fontsize=size)
    for y, t, name, big in ((300, "La responsabile del Settore", "tiro", 11), (312.7, "dott.ssa Agnese Traficante", "tibo", 10.8), (323.5, "(firmato digitalmente ai sensi del D.Lgs. 82/2005)", "tiro", 8.5)):
        page.insert_text((435 - fitz.get_text_length(t, name, big) / 2, y), t, fontname=name, fontsize=big)
    s = Session()
    s.open_bytes(d.tobytes(), "bando.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("la voce c. va avanti e la d. comincia dopo", any("cinque anni presso un istituto statale o paritario;\nd. assenza" in t for t in said), said)
    s.translate_into("de", lambda texts, _: ["\n".join(r.replace("Settore", "Settoreren").replace("Traficante", "Traficanteren").replace("firmato", "firmatoreren") for r in t.split("\n")) for t in texts])
    mids = [round((fitz.Rect(l["bbox"]).x0 + fitz.Rect(l["bbox"]).x1) / 2) for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) if l["bbox"][1] > 280]
    ok("chi firma resta in centro", len(mids) == 3 and all(abs(m - 435) < 3 for m in mids), mids)
    d = fitz.open()
    page = d.new_page(width=595, height=281)
    pink, wine = (0.99, 0.89, 0.93), (0.53, 0.05, 0.31)
    page.draw_rect((23, 23, 437, 247), color=None, fill=pink)
    page.draw_rect((23, 23, 571, 247), color=wine, width=0.75)
    page.insert_text((38, 70), "La locandiera", fontname="tibi", fontsize=24, color=wine)
    page.insert_text((38, 90), "di Carlo Goldoni, regia di Assunta Colucci", fontsize=10)
    for y, t, big in ((44, "Ingresso", 10), (70, "F 12", 26), (90, "Platea", 10), (110, "22,00 euro", 10)):
        page.insert_text((504 - fitz.get_text_length(t, fontsize=big) / 2, y), t, fontsize=big)
    s = Session()
    s.open_bytes(d.tobytes(), "biglietto.pdf")
    export.to_docx(s, P("biglietto.docx"))
    doc = Document(P("biglietto.docx"))
    cells = [c.text for t in doc.tables[:1] for c in t.rows[0].cells]
    ok("il biglietto e il suo tagliando, senza spazi dalla cornice", len(cells) == 2 and "locandiera" in cells[0] and "Ingresso" in cells[1]
       and "pgBorders" not in doc.element.xml and doc.tables[0].rows[0].height.pt > 200, cells)


def t_rent_receipt_and_ranking():
    """The lines under what is filled in, with room at their ends, go with the words; the coloured marks beside some rows of a table."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    x, lines = 60, []
    for t, font, room in (("Ricevo da ", "helv", 0), ("Amina Diallo", "cour", 6), (" la somma di euro ", "helv", 0), ("465,00", "cour", 6), (" per il canone.", "helv", 0)):
        w = fitz.get_text_length(t, font, 10)
        page.insert_text((x + room, 100), t, fontname=font, fontsize=10)
        if room:
            lines.append((x, x + w + 2 * room))
        x += w + 2 * room
    for a, b in lines:
        page.draw_rect((a, 103, b, 103.75), color=None, fill=(0, 0, 0))
    s = Session()
    s.open_bytes(d.tobytes(), "ricevuta.pdf")
    b = s.blocks(0)["blocks"][0]
    s.edit_block(0, b["bbox"], b["text"].replace("Ricevo", "Ho ricevuto"), {})
    now = sorted((r["rect"] for r in s.doc[0].get_drawings() if r["rect"].height < 2), key=lambda r: r.x0)
    word = next(fitz.Rect(w[:4]) for w in s.doc[0].get_text("words") if w[4] == "Amina")
    ok("la linea segue quello che e scritto sopra", len(now) == 2 and abs(word.x0 - now[0].x0 - 6) < 1.5 and now[0].x0 > lines[0][0] + 15, [now, lines, word])
    d = fitz.open()
    page = d.new_page()
    ends = (49.5, 80, 340, 470, 546)
    for a, b in zip(ends, ends[1:]):
        page.draw_rect((a, 90, b, 108), color=None, fill=(0.05, 0.28, 0.63))
    for r in range(6):
        y = 108 + 19.5 * r
        for a, b in zip(ends, ends[1:]) if r % 2 else ():
            page.draw_rect((a, y, b, y + 19.5), color=None, fill=(0.89, 0.95, 0.99))
        if r < 2 or r > 3:
            page.draw_rect((48, y, 51, y + 19.5), color=None, fill=(0.18, 0.49, 0.2) if r < 2 else (0.78, 0.16, 0.16))
    for r, cells in enumerate((("#", "Squadra", "Vinte", "Punti"), ("1", "Atletico Vulture", "5", "16"), ("2", "Real Gaudiano", "4", "13"), ("3", "Barrata FC", "3", "10"),
                               ("4", "Nuova Rendina", "2", "8"), ("5", "Olimpia 2004", "1", "4"), ("6", "Dopolavoro", "0", "0"))):
        for x, t in zip((60, 90, 350, 480), cells):
            page.insert_text((x, 102 + 19.5 * r), t, fontsize=9, color=(1, 1, 1) if not r else (0, 0, 0))
    s = Session()
    s.open_bytes(d.tobytes(), "classifica.pdf")
    export.to_docx(s, P("classifica.docx"))
    tables = Document(P("classifica.docx")).tables
    left = [re.search('<w:left [^>]*w:color="2E7D33"|<w:left [^>]*w:color="C72929"', row.cells[0]._tc.xml) is not None for row in tables[0].rows] if tables else []
    ok("i segni colorati accanto alle righe", left == [False, True, True, False, False, True, True], [left, tables and re.findall("<w:left[^>]*>", tables[0]._tbl.xml)])


def t_water_bill_and_price_list():
    """The amounts beside a chart are not of the chart; the title over the last table comes after both columns; two columns with a line between them."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    blue = (0.01, 0.47, 0.74)
    page.insert_text((48, 179), "La tua fornitura", fontname="hebo", fontsize=11, color=blue)
    page.insert_text((303, 179), "I tuoi consumi", fontname="hebo", fontsize=11, color=blue)
    for a, b, y in ((48, 292, 182), (303, 548, 182), (48, 548, 302)):
        page.draw_rect((a, y, b, y + 0.75), color=None, fill=blue)
    for k, (t, v) in enumerate((("Codice utenza", "40018823"), ("Matricola contatore", "H-778120"), ("Lettura iniziale", "1.204 mc"), ("Lettura finale", "1.241 mc"), ("Consumo", "37 mc"))):
        page.insert_text((48, 196 + 15.75 * k), t, fontsize=9)
        page.insert_text((292 - fitz.get_text_length(v, "hebo", 9), 196 + 15.75 * k), v, fontname="hebo", fontsize=9)
    for k, (v, t) in enumerate(((29, "dic-feb"), (31, "mar-mag"), (40, "giu-ago"), (37, "set-nov"))):
        x = 303 + 63 * k
        page.draw_rect((x, 270 - v * 1.65, x + 55, 270), color=None, fill=(0.31, 0.76, 0.97))
        page.insert_text((x + 23, 267 - v * 1.65), str(v), fontsize=7.5)
        page.insert_text((x + 15, 278), t, fontsize=7.5)
    page.draw_rect((303, 270, 548, 270.75), color=None, fill=(0.5, 0.6, 0.6))
    page.insert_text((48, 299), "Dettaglio degli importi", fontname="hebo", fontsize=11, color=blue)
    for k, (t, v) in enumerate((("Acquedotto", "29,74"), ("Fognatura", "7,94"))):
        page.insert_text((50, 316 + 14 * k), t, fontsize=9)
        page.insert_text((520, 316 + 14 * k), v, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "bolletta.pdf")
    s.export_text(P("bolletta.txt"))
    said = open(P("bolletta.txt"), encoding="utf-8").read()
    ok("il titolo dopo le due colonne", said.index("I tuoi consumi") < said.index("Dettaglio degli importi") < said.index("Acquedotto"), said)
    export.to_docx(s, P("bolletta.docx"))
    words = Document(P("bolletta.docx")).element.xml
    ok("gli importi accanto al grafico restano testo", all(v in words for v in ("H-778120", "1.204 mc", "1.241 mc", "37 mc")), [v for v in ("H-778120", "1.204 mc", "1.241 mc", "37 mc") if v not in words])
    d = fitz.open()
    page = d.new_page()
    page.insert_text((240, 70), "Salone Iride", fontname="tiit", fontsize=22)
    page.draw_rect((298, 100, 298.75, 260), color=None, fill=(0.95, 0.56, 0.69))
    for x, end, rows in ((69, 284, (("DONNA", None), ("Piega capelli corti", "14"), ("Taglio e piega", "32"), ("Frangia", "5"), None, ("COLORE", None), ("Ricrescita", "28"), ("Tonalizzante", "15"))),
                         (311, 526, (("UOMO", None), ("Taglio", "16"), None, ("TRATTAMENTI", None), ("Maschera", "12"), ("Cheratina", "80")))):
        y = 112
        for row in rows:
            if row and row[1] is None:
                page.insert_text((x, y), row[0], fontname="hebo", fontsize=11)
            elif row:
                page.insert_text((x, y), row[0], fontsize=9.5)
                page.insert_text((end - fitz.get_text_length(row[1], "hebo", 9.5), y), row[1], fontname="hebo", fontsize=9.5)
                a = x + fitz.get_text_length(row[0], fontsize=9.5) + 4
                while a < end - 22:
                    page.draw_rect((a, y - 0.7, a + 0.75, y + 0.05), color=None, fill=(0.6, 0.6, 0.6))
                    a += 1.5
            y += 13 if row else 8
    s = Session()
    s.open_bytes(d.tobytes(), "listino.pdf")
    s.export_text(P("listino.txt"))
    said = open(P("listino.txt"), encoding="utf-8").read()
    order = [said.index(t) for t in ("DONNA", "Frangia", "COLORE", "Tonalizzante", "UOMO", "Taglio\t16", "TRATTAMENTI", "Cheratina")]
    ok("prima una colonna e poi l'altra", order == sorted(order), said)
    s.translate_into("de", lambda texts, _: [t.replace("Taglio", "Haarschnitt").replace("Piega capelli corti", "Kurze Haare legen") for t in texts])
    sizes = {round(sp["size"], 1) for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for sp in l["spans"] if "Haarschnitt" in sp["text"] or "Kurze" in sp["text"]}
    ok("i puntini verso il prezzo non rimpiccioliscono la voce", sizes == {9.5}, sizes)


def t_certificate_and_reading_sheet():
    """A thick frame with a thin one inside; the name of a course in bold over the law it is held by; the lines around a quotation are not lines to write on, and every line of an answer has its name."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page(width=842, height=595)
    grey = (0.22, 0.28, 0.31)
    page.draw_rect((43, 43, 799, 515), color=grey, width=6)
    page.draw_rect((50.5, 50.5, 791.5, 507.5), color=grey, width=0.75)
    for y, t, font, size in ((110, "ATTESTATO", "tiro", 30), (180, "Ngozi Santoro", "tibi", 24), (220, "per aver superato il corso", "helv", 11.5),
                             (237, "Addetto antincendio in attivita a rischio medio", "hebo", 11.5), (254, "ai sensi del D.M. 2 settembre 2021", "helv", 11.5)):
        page.insert_text((421 - fitz.get_text_length(t, font, size) / 2, y), t, fontname=font, fontsize=size)
    s = Session()
    s.open_bytes(d.tobytes(), "attestato.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("il corso e la legge non si uniscono", not any("medio ai sensi" in t for t in said), said)
    export.to_docx(s, P("attestato.docx"))
    xml = Document(P("attestato.docx")).element.xml
    sides = [re.search("<w:pgBorders.*?<w:%s w:val=\"(\\w+)\"" % k, xml, re.S) for k in ("top", "left", "bottom", "right")]
    ok("la cornice grossa con il filo dentro", [m and m.group(1) for m in sides] == ["thinThickSmallGap"] * 2 + ["thickThinSmallGap"] * 2, [m and m.group(1) for m in sides])
    d = fitz.open()
    page = d.new_page()
    for y in (213, 244):
        page.draw_line((70, y), (525, y), color=(0.6, 0.6, 0.6), width=0.75)
    t = "Noi non siamo cristiani, essi dicono, Cristo si e fermato a Eboli."
    page.insert_text((297.5 - fitz.get_text_length(t, "tiit", 13) / 2, 232.5), t, fontname="tiit", fontsize=13)
    page.insert_text((51, 290), "1. Scegli un personaggio.", fontname="tiro", fontsize=11)
    for k in range(3):
        page.draw_line((64, 315 + 15 * k), (548, 315 + 15 * k), color=(0.6, 0.6, 0.6), width=0.75)
    s = Session()
    s.open_bytes(d.tobytes(), "scheda.pdf")
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("tre righe per la risposta, nessuna per la citazione", len(names) == 3 and all(n.startswith("Scegli un personaggio") for n in names), names)


def t_bank_statement_and_labels():
    """A statement whose first white row has two lines is one table, with nothing to fill in; the thick line over a heading stays in Word; what is written in a label is not read with the next one."""
    from engine import export
    from openpyxl import load_workbook
    d = fitz.open()
    page = d.new_page()
    cols = (48, 91.5, 135, 468, 504, 547.5)
    rows = [(131, 147, None, ("Data", "Valuta", "Descrizione", "Dare", "Avere")), (147, 162.8, (0.91, 0.92, 0.965), ("01/10/26", "", "Saldo iniziale", "", "1.204,18")),
            (162.8, 186.8, None, ("05/10/26", "05/10/26", "Bonifico da Oleificio\nstipendio settembre", "", "1.482,00")), (186.8, 201.8, (0.953, 0.957, 0.984), ("09/10/26", "08/10/26", "Pagamento carta", "63,72", "")),
            (201.8, 216.8, None, ("02/11/26", "02/11/26", "Addebito diretto", "118,40", "")), (216.8, 231.8, (0.953, 0.957, 0.984), ("16/11/26", "16/11/26", "Prelievo", "150,00", "")),
            (231.8, 246.8, None, ("21/12/26", "21/12/26", "Imposta di bollo", "8,55", "")), (246.8, 261.8, (0.91, 0.92, 0.965), ("23/12/26", "", "Saldo finale", "", "2.345,51"))]
    for top, low, fill, cells in rows:
        for a, b in zip(cols, cols[1:]):
            if fill:
                page.draw_rect((a, top, b, low), color=None, fill=fill)
    for a, b in zip(cols, cols[1:]):
        page.draw_rect((a, 146.2, b, 147.7), color=None, fill=(0.1, 0.14, 0.49))
    for top, low, _, cells in rows:
        for k, t in enumerate(cells):
            for n, one in enumerate(t.split("\n")):
                many = t.count("\n")
                x = cols[k + 1] - 3.8 - fitz.get_text_length(one, "helv", 8.5) if k > 2 else cols[k] + 3.8
                page.insert_text((x, (top + low) / 2 + 3 - 4.9 * many + 9.8 * n), one, fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "estratto.pdf")
    ok("nessun campo in un estratto conto", not s.detect_fields()["fields"], [f["name"] for f in s.fields()])
    export.to_xlsx(s, P("estratto.xlsx"))
    said = [[c.value for c in r] for r in load_workbook(P("estratto.xlsx")).worksheets[0].iter_rows()]
    ok("l'estratto conto intero in Excel", len(said) == 8 and "Saldo iniziale" in said[1] and "Saldo finale" in said[7], said)
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48, 45, 547.5, 48), color=None, fill=(0.72, 0.11, 0.11))
    page.insert_text((48, 62), "COMUNICATO STAMPA", fontname="hebo", fontsize=11)
    page.insert_text((48, 90), "Da pubblicare subito il testo che segue, senza modifiche.", fontsize=10)
    for k, (name, many) in enumerate((("A-01-3", "24 pz"), ("A-01-4", "18 pz"), ("A-02-1", "6 pz"))):
        x = 28 + 181.5 * k
        page.draw_rect((x, 228, x + 175, 340), color=(0, 0, 0), width=0.75)
        page.insert_text((x + 7, 253), name, fontname="hebo", fontsize=20)
        page.insert_text((x + 7, 270), "Viti autofilettanti " + str(k), fontsize=9)
        page.insert_text((x + 50, 320), "8001223340" + str(k), fontname="cour", fontsize=8)
        page.draw_rect((x + 137, 235, x + 168, 249), color=None, fill=(0, 0, 0))
        page.insert_text((x + 141, 245), many, fontname="hebo", fontsize=9, color=(1, 1, 1))
    s = Session()
    s.open_bytes(d.tobytes(), "etichette.pdf")
    s.export_text(P("etichette.txt"))
    said = open(P("etichette.txt"), encoding="utf-8-sig").read()
    ok("ogni etichetta per conto suo", all(f"{a}\t{b}\n" in said for a, b in (("A-01-3", "24 pz"), ("A-01-4", "18 pz"), ("A-02-1", "6 pz"))), said)
    export.to_docx(s, P("etichette.docx"))
    from docx import Document
    xml = Document(P("etichette.docx")).element.xml
    ok("la linea grossa sopra il titolo", "B81C1C" in xml.upper().split("COMUNICATO")[0], xml[:1500])


def t_register_and_guide():
    """The square days of a register are not boxes to tick; a box under its coloured title keeps its frame, as thin as it is; the dots before a price keep their colour."""
    from engine import export, looks as LK
    from docx import Document
    d = fitz.open()
    page = d.new_page(width=842, height=595)
    at = [34, 54, 148] + [148 + 14.25 * k for k in range(1, 32)]
    for n in range(9):
        y = 70 + 14.25 * n
        for k, (a, b) in enumerate(zip(at, at[1:])):
            grey = None if n and (k - 1) % 7 not in (2, 3) else 0.93 if (k - 1) % 7 in (2, 3) else 0.867
            if grey:
                page.draw_rect((a, y, b, y + 14.25), color=None, fill=(grey,) * 3)
            t = (("N.", "Nome") + tuple(map(str, range(1, 32))))[k] if not n else str(n) if not k else "Bianchi Elia" if k == 1 else "P" if 7 < k < 20 and (k - 1) % 7 not in (2, 3) else ""
            page.insert_text((a + 3, y + 10), t, fontsize=7)
    for x in at:
        page.draw_line((x, 70), (x, 70 + 14.25 * 9), color=(0.27,) * 3, width=0.75)
    for n in range(10):
        page.draw_line((at[0], 70 + 14.25 * n), (at[-1], 70 + 14.25 * n), color=(0.27,) * 3, width=0.75)
    s = Session()
    s.open_bytes(d.tobytes(), "registro.pdf")
    ok("i giorni di un registro non sono quadratini", not [q for q in LK.drawn_bullets(s.doc[0]) if q[1] in "☐■"], LK.drawn_bullets(s.doc[0])[:3])
    found = s.detect_fields()["fields"]
    ok("nessuna casella da spuntare in un registro", not found, [f["name"] for f in found][:6])
    d = fitz.open()
    page = d.new_page()
    orange = (0.937, 0.42, 0)
    page.draw_rect((48, 45, 547.5, 100.5), color=None, fill=orange)
    page.insert_text((60, 78), "Benvenuti nel rione", fontname="hebo", fontsize=20, color=(1, 1, 1))
    for r in ((48, 100.5, 49.5, 326), (546, 100.5, 547.5, 326), (48, 324.5, 547.5, 326)):
        page.draw_rect(r, color=None, fill=orange)
    for x, lines in ((61.5, ("Spostarsi", "Gli autobus passano ogni venti minuti.", "Il biglietto si compra al bar.")), (306, ("Rifiuti", "Si raccolgono porta a porta.", "La carta passa il giovedi."))):
        for k, t in enumerate(lines):
            page.insert_text((x, 122 + 16 * k + (6 if k else 0)), t, fontname="helv" if k else "hebo", fontsize=9.5 if k else 11.5)
    for y, name, price in ((380, "Aglianico del Vulture 2021", "24,00"), (398, "Primitivo di Matera 2022", "19,00")):
        page.insert_text((48, y), name, fontname="hebo", fontsize=11)
        page.insert_text((520, y), price, fontsize=11)
        page.insert_text((48, y + 9), "Cantina di Barile, prugna e pepe nero.", fontname="heit", fontsize=8)
        for k in range(210):
            page.draw_rect((200 + 1.5 * k, y - 1, 200.75 + 1.5 * k, y - 0.25), color=None, fill=(0.6, 0.6, 0.6))
    s = Session()
    s.open_bytes(d.tobytes(), "guida.pdf")
    export.to_docx(s, P("guida.docx"))
    xml = Document(P("guida.docx")).element.xml
    under = xml.split("Benvenuti")[1].split("Aglianico")[0].upper()
    ok("la cornice sotto il titolo colorato", all(re.search('<W:%s [^>]*W:COLOR="EF6B00"' % k, under) for k in ("LEFT", "RIGHT", "BOTTOM")) and "W:PBDR" not in under, under[:1500])
    ok("i puntini del loro colore", 'w:val="999999"' in xml.split("Aglianico")[1], xml.split("Aglianico")[1][:900])


def t_trip_and_rates():
    """The number of the day comes before what is done that day; three boxes side by side are read one by one; a name goes with the list under it; two lines in the middle of a box stay there."""
    d = fitz.open()
    page = d.new_page()
    blue = (0.05, 0.28, 0.63)
    for k, (title, text) in enumerate((("Potenza - Amalfi", "Partenza alle 7:00, pranzo libero a Vietri sul Mare."), ("Ravello", "Villa Rufolo e il sentiero dei limoni."), ("Positano", "Battello delle 9:30, poi ritorno."))):
        y = 60 + 60 * k
        page.draw_rect((48, y, 547, y + 50), color=(0.7, 0.9, 0.99), width=0.75)
        page.draw_rect((48.5, y + 0.5, 104, y + 49.5), color=None, fill=(0.01, 0.53, 0.82))
        page.insert_text((60, y + 16), "GIORNO", fontsize=8.5, color=(1, 1, 1))
        page.insert_text((72, y + 36), str(k + 1), fontname="hebo", fontsize=18, color=(1, 1, 1))
        page.insert_text((113, y + 15), title, fontname="hebo", fontsize=10, color=blue)
        page.insert_text((113, y + 30), text, fontsize=10)
    for x, name, items in ((48, "La quota comprende", ("pullman e pedaggi", "due notti con colazione", "una cena")), (303, "Non comprende", ("supplemento singola", "ingressi", "tassa di soggiorno"))):
        page.insert_text((x, 270), name, fontname="hebo", fontsize=9)
        for k, t in enumerate(items):
            page.insert_text((x + 12, 284 + 11 * k), t, fontsize=9)
    for x, name, lines in ((84, "Biglietto perso?", ("Si paga la giornata.", "Suonate al citofono.")), (230, "Disabili", ("Quattro posti gratuiti", "vicino all'ascensore.")), (377, "Assistenza", ("0971 41 55 02, sempre", "attivo"))):
        page.draw_rect((x, 384, x + 135, 439), color=blue, width=1.5)
        page.insert_text((x + 67.5 - fitz.get_text_length(name, "hebo", 13) / 2, 404), name, fontname="hebo", fontsize=13, color=blue)
        for k, t in enumerate(lines):
            size = 10 if name != "Disabili" or not k else 10 * fitz.get_text_length(lines[0], "helv", 10) / fitz.get_text_length(t, "helv", 10)
            page.insert_text((x + 67.5 - fitz.get_text_length(t, "helv", size) / 2, 417 + 11 * k), t, fontsize=size)
    s = Session()
    s.open_bytes(d.tobytes(), "viaggio.pdf")
    s.export_text(P("viaggio.txt"))
    said = open(P("viaggio.txt"), encoding="utf-8-sig").read()
    ok("il giorno prima di quello che si fa", all(f"GIORNO\n{k}\n{t}\n" in said for k, t in ((1, "Potenza - Amalfi"), (2, "Ravello"), (3, "Positano"))), said)
    ok("ogni nome con il suo elenco", "La quota comprende\npullman" in said and "Non comprende\nsupplemento" in said, said)
    ok("un riquadro dopo l'altro", "citofono.\nDisabili\nQuattro" in said and "ascensore.\nAssistenza\n0971" in said, said)
    b = next(b for b in s.blocks(0)["blocks"] if "Quattro" in b["text"])
    s.edit_block(0, b["id"], "Quattro posti riservati e gratuiti vicino all'ascensore del primo piano.", {})
    lines = [fitz.Rect(l["bbox"]) for q in s.doc[0].get_text("dict")["blocks"] for l in q.get("lines", []) if l["bbox"][1] > 405 and 230 < l["bbox"][0] < 365]
    ok("resta in mezzo al riquadro", len(lines) > 1 and all(abs(r.x0 + r.x1 - 595) < 3 for r in lines), [tuple(r) for r in lines])


def t_shifts_and_flyer():
    """The coloured squares of a legend keep their colours and are nothing to tick; two buttons side by side stay two; rows with a line under each are as far apart as on the page."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    x = 40
    for t, color in (("M = mattina", (1, 0.96, 0.616)), ("P = pomeriggio", (1, 0.8, 0.502)), ("N = notte", (0.565, 0.792, 0.976))):
        page.draw_rect((x, 76, x + 9, 85), color=None, fill=color)
        page.draw_rect((x + 0.4, 76.4, x + 8.6, 84.6), color=(0.53,) * 3, width=0.75)
        page.insert_text((x + 13, 84), t, fontsize=9)
        x += 90
    for k, (a, b) in enumerate((("Marcia trionfale", "G. Verdi"), ("Danza ungherese", "J. Brahms"), ("Marcia di Radetzky", "J. Strauss"))):
        page.insert_text((96, 257 + 21.7 * k), a, fontsize=11)
        page.insert_text((500 - fitz.get_text_length(b, "heit", 11), 257 + 21.7 * k), b, fontname="heit", fontsize=11)
        page.draw_rect((95, 264 + 21.7 * k, 500, 264.75 + 21.7 * k), color=None, fill=(0.867,) * 3)
    for a, b, t in ((205, 303, "Ingresso libero"), (315, 390, "Posti: 240")):
        page.draw_rect((a, 368, b, 390), color=None, fill=(0.13,) * 3, radius=0.49)
        page.insert_text(((a + b) / 2 - fitz.get_text_length(t, "hebo", 10) / 2, 382.5), t, fontname="hebo", fontsize=10, color=(1, 1, 1))
    s = Session()
    s.open_bytes(d.tobytes(), "turni.pdf")
    export.to_docx(s, P("turni.docx"))
    w = Document(P("turni.docx"))
    xml = w.element.xml
    ok("i quadratini della legenda con i loro colori", all(c in xml for c in ("FFF59D", "FFCC80", "90CAF9")) and "\u2610" not in xml, [p.text for p in w.paragraphs][:3])
    ok("due bottoni restano due", [[c.text.strip() for c in r.cells if c.text.strip()] for t in w.tables for r in t.rows] == [["Ingresso libero", "Posti: 240"]], [[c.text for c in r.cells] for t in w.tables for r in t.rows])
    ok("una riga sotto ogni voce, senza altro spazio", "w:between" not in xml and xml.count("<w:pBdr>") == 3 and len(set(re.findall('<w:bottom [^>]*w:color="(DDDDD.)"', xml))) == 2, re.findall("<w:pBdr>.*?</w:pBdr>", xml, re.S))
    found = s.detect_fields()["fields"]
    ok("una legenda non si spunta", not any(f.get("kind") == "checkbox" for f in found), [f["name"] for f in found])


def t_delivery_and_masses():
    """Some boxes to tick close to their words go to Word as they are; a frame that opens the page keeps its height, with the short line in its middle; names set to the right stay there when they are translated."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    lines = ("Elmetto di protezione", "Guanti antitaglio", "Scarpe antinfortunistiche")
    w = fitz.TextWriter(page.rect)
    for k, t in enumerate(lines):
        page.draw_rect((60, 100 + 13 * k, 68, 108 + 13 * k), color=(0, 0, 0), width=0.7)
        w.append((71, 108 + 13 * k), t, fontsize=11)
    w.write_text(page)
    s = Session()
    s.open_bytes(d.tobytes(), "consegna.pdf")
    export.to_docx(s, P("consegna.docx"))
    said = " ".join(p.text for p in Document(P("consegna.docx")).paragraphs)
    ok("le caselle vicine alle parole vanno in Word", all(t in said for t in lines) and said.count("\u2610") == 3, said)

    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48, 45, 547, 348), color=(0.43, 0.3, 0.25), width=0.75)
    mid = lambda y, t, f, k: page.insert_text((297.5 - fitz.get_text_length(t, f, k) / 2, y), t, fontname=f, fontsize=k)       # noqa: E731
    mid(80, "Parrocchia di San Gerardo", "hebo", 20)
    mid(96, "Muro Lucano", "helv", 11)
    page.draw_rect((275, 108, 320, 108.75), color=None, fill=(0.43, 0.3, 0.25))
    mid(131, "Sante Messe", "hebo", 13)
    for k, (a, b) in enumerate((("Feriali", "ore 8:30 e 18:00"), ("Festivi", "ore 18:00 (sera)"), ("Festiva", "ore 8:00, 10:30 e 18:30"))):
        page.insert_text((257 - fitz.get_text_length(a, "hebo", 12), 151 + 18 * k), a, fontname="hebo", fontsize=12)
        page.insert_text((278, 151 + 18 * k), b, fontsize=12)
    s = Session()
    s.open_bytes(d.tobytes(), "messe.pdf")
    export.to_docx(s, P("messe.docx"))
    w = Document(P("messe.docx"))
    bars = re.findall("<w:pBdr>.*?</w:pBdr>.*?</w:pPr>", w.element.xml, re.S)
    ok("la cornice comincia dove comincia nella pagina", abs(w.sections[0].top_margin.pt - 45) < 1.5, w.sections[0].top_margin.pt)
    ok("la lineetta in mezzo resta corta", len(bars) == 1 and all(int(v) > 2000 for v in re.findall('w:(?:left|right)="([0-9]+)"', bars[0])) and "w:left=" in bars[0], bars)
    s.translate_into("de", lambda texts, _: [re.sub("(Ferial|Festiv)[ia]", r"\1eren", t) for t in texts])
    ends = [round(x["bbox"][2], 1) for b in s.doc[0].get_text("dict")["blocks"] for l in b["lines"] for x in l["spans"] if x["text"].endswith("eren")]
    ok("i nomi a destra finiscono insieme anche tradotti", len(ends) == 3 and max(ends) - min(ends) < 0.6, ends)


def t_consent_and_tournament():
    """The boxes to tick are as large in Word as on the page; a name in bold and what it is stay on two lines; two boxes one under the other are two, read column by column; the bars of a legend keep their colours."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    for k, (a, b) in enumerate((("Dati sanitari", "necessario per le cure"), ("Fotografie per scopi didattici", "facoltativo, sempre in forma anonima"))):
        y = 100 + 40 * k
        page.insert_text((55, y), a, fontname="hebo", fontsize=12)
        page.insert_text((55, y + 13.5), b, fontsize=12)
        for x, t in ((367, "acconsento"), (447, "non acconsento")):
            page.draw_rect((x, y - 7.5, x + 7, y - 0.5), color=(0, 0, 0), width=0.75)
            page.insert_text((x + 11, y), t, fontsize=12)
        page.draw_line((48, y + 22), (547, y + 22), color=(0.8,) * 3, width=0.75)
    s = Session()
    s.open_bytes(d.tobytes(), "consenso.pdf")
    export.to_docx(s, P("consenso.docx"))
    w = Document(P("consenso.docx"))
    cells = [p for t in w.tables for r in t.rows for c in r.cells for p in c.paragraphs] or w.paragraphs
    said = [p.text for p in cells]
    ok("il nome in grassetto e la sua spiegazione su due righe", "Fotografie per scopi didattici" in said and "facoltativo, sempre in forma anonima" in said, said)
    ok("le caselle grandi come nella pagina", {r.font.size.pt for p in cells for r in p.runs if "\u2610" in r.text} == {9.0}, {r.font.size.pt for p in cells for r in p.runs if "\u2610" in r.text})

    d = fitz.open()
    page = d.new_page()
    gray, pale, red = (0.6,) * 3, (1, 0.95, 0.88), (0.72, 0.11, 0.11)

    def box(x, y, rows):
        page.draw_rect((x, y, x + 153, y + 35), color=gray, width=0.75)
        page.draw_rect((x + 1, y + 17, x + 152, y + 17.75), color=None, fill=(0.867,) * 3)
        for k, (t, n) in enumerate(rows):
            page.insert_text((x + 7, y + 13 + 17 * k), t, fontsize=9)
            page.insert_text((x + 142, y + 13 + 17 * k), n, fontsize=9)
    for x, y, t in ((48, 91, "Semifinali"), (221, 98, "Finale")):
        page.draw_rect((x, y, x + 153, y + 17), color=None, fill=red)
        page.insert_text((x + 55, y + 12), t, fontname="hebo", fontsize=10, color=(1, 1, 1))
    box(48, 115, (("Falchi", "4"), ("Lupi", "2")))
    box(48, 157, (("Real Tito", "1"), ("Invincibili", "3")))
    box(221, 122, (("Falchi", "2"), ("Invincibili", "5")))
    page.insert_text((48, 224), "Girone A", fontname="hebo", fontsize=11)
    x = 48
    for t, color in (("Impresa", (0.31, 0.765, 0.97)), ("Edil", (0.68, 0.835, 0.506)), ("Coperture", (1, 0.718, 0.302))):
        page.draw_rect((x, 246, x + 16.5, 252.75), color=None, fill=color)
        page.insert_text((x + 20, 252.5), t, fontsize=8.5)
        x += 80
    s = Session()
    s.open_bytes(d.tobytes(), "torneo.pdf")
    s.export_text(P("torneo.txt"))
    text = open(P("torneo.txt"), encoding="utf-8").read()
    ok("il tabellone si legge colonna per colonna", re.findall("Semifinali|Real Tito|Finale|Girone A", text) == ["Semifinali", "Real Tito", "Finale", "Girone A"], text)
    export.to_docx(s, P("torneo.docx"))
    w = Document(P("torneo.docx"))
    each = {tuple(p.text for p in q.iter() if p.tag.endswith("}t")) for q in w.element.iter() if q.tag.endswith("}tc") and not any(k.tag.endswith("}tbl") for k in q.iter())}
    ok("due riquadri uno sotto l'altro restano due", not any("Lupi" in c and "Real Tito" in c for c in each), each)
    xml = w.element.xml
    ok("le strisce della legenda con i loro colori", all(f'w:fill="{c}"' in xml for c in ("4FC3F7", "ADD581", "FFB74D")), re.findall('w:fill="(.*?)"', xml))


def t_fault_form_and_diet():
    """A form with its lines in rows and columns goes to Word a row on a line, also where it is filled in, and each blank has the name beside it; a big price beside two small lines stays in the middle; the corner of a table is no field; an article in two columns is read one after the other."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    for k, row in enumerate((("Nome e cognome", "Tommaso Grieco", "Telefono", "340 118 27 60"), ("Via e numero", "", "Comune", ""))):
        y = 83 + 15.75 * k
        for x, t, up in zip((48, 151.5, 315.8, 389.2), row, (0, 1, 0, 1)):
            page.insert_text((x, y - up), t, fontsize=9.5)
        for a, b in ((151.5, 309.8), (389.2, 547.5)):
            page.draw_rect((a, y + 1.8, b, y + 2.5), color=None, fill=(0, 0, 0))
    page.draw_rect((48, 310, 547, 347), color=(1, 0.44, 0), width=1.5)
    page.insert_text((60, 326), "Prezzo di lancio", fontsize=10)
    page.insert_text((60, 337.5), "2.390,00 euro", fontsize=10)
    page.insert_text((455, 334), "1.990,00", fontname="hebo", fontsize=17)
    s = Session()
    s.open_bytes(d.tobytes(), "guasto.pdf")
    export.to_docx(s, P("guasto.docx"))
    w = Document(P("guasto.docx"))
    said = [p.text for p in w.paragraphs]
    ok("una riga compilata resta una riga", any(re.match(r"Nome e cognome\t\s*Tommaso Grieco[\s_]*Telefono\t\s*340 118 27 60", t) for t in said) and any("Via e numero" in t and "Comune" in t and t.count("_") > 30 for t in said), said)
    found = [f["name"] for f in s.detect_fields()["fields"]]
    ok("ogni riga da scrivere con il nome che ha accanto", found == ["Via e numero", "Comune"], found)
    cells = [[p.text for p in c.paragraphs if p.text.strip()] for c in _leaf_cells(w)]
    ok("il prezzo grande accanto alle due righe piccole", ["Prezzo di lancio", "2.390,00 euro"] in cells and ["1.990,00"] in cells, cells)

    d = fitz.open()
    page = d.new_page()
    for r, row in enumerate((("", "Lunedi", "Martedi", "Venerdi"), ("Pranzo", "Pasta", "Riso", "Farro"), ("Cena", "Orata", "Uova", "Pollo"))):
        for c, t in enumerate(row):
            box = fitz.Rect(48 + 100 * c, 100 + 20 * r, 148 + 100 * c, 120 + 20 * r)
            page.draw_rect(box, color=(0.6, 0.8, 0.6), fill=(0.91, 0.96, 0.91) if not r or not c else None, width=0.75)
            page.insert_text((box.x0 + 6, box.y1 - 6), t, fontsize=9)
    for x, y, lines in ((48, 250, ("Condimenti. Olio extravergine, quattro cucchiai al giorno,", "da usare a crudo; il sale va ridotto e sostituito con le", "spezie.")),
                        (48, 286, ("Spuntini. A meta mattina e a meta pomeriggio un frutto", "oppure venti grammi di frutta secca.")),
                        (305, 250, ("Pasto libero. Uno a settimana, di solito il sabato sera.",)),
                        (305, 265, ("Controllo. Il prossimo appuntamento e martedi nove marzo", "alle 15:40: portare il diario."))):
        for k, t in enumerate(lines):
            page.insert_text((x, y + 10.3 * k), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "dieta.pdf")
    found = [f["name"] for f in s.detect_fields()["fields"]]
    ok("l'angolo vuoto di una tabella non si compila", not found, found)
    s.export_text(P("dieta.txt"))
    text = open(P("dieta.txt"), encoding="utf-8").read()
    ok("una colonna dopo l'altra", re.findall("Condimenti|Spuntini|Pasto|Controllo", text) == ["Condimenti", "Spuntini", "Pasto", "Controllo"], text)


def _leaf_cells(w):
    """The cells of the tables of a Word file that hold no other table."""
    from docx.table import _Cell
    return [_Cell(q, None) for q in w.element.iter() if q.tag.endswith("}tc") and not any(k.tag.endswith("}tbl") for k in q.iter())]


def t_workshop_card_and_notice():
    """The coloured names of some data keep their ground in Word; checks side by side over a dotted line are a row each; the line at the foot of a notice, between two texts in the middle, is not to write on."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    for x in (48, 327):
        for k in range(2):
            page.draw_rect((x, 88 + 15 * k, x + 85, 103 + 15 * k), color=None, fill=(1, 0.95, 0.88))
    for k, row in enumerate((("Cliente", "Omar Benali", "Targa", "GF 482 KL"), ("Veicolo", "Panda 1.2", "Km", "96.410"))):
        for x, t, f in zip((53, 137, 332, 416), row, ("hebo", "helv") * 2):
            page.insert_text((x, 98.5 + 15 * k), t, fontname=f, fontsize=9.5)
    for k, (a, b) in enumerate((("Pneumatici", "Batteria"), ("Liquido dei freni", "Fari"))):
        for x, t in ((48, a), (306, b)):
            page.insert_text((x, 220 + 14 * k), t, fontsize=9.5)
            page.insert_text((x + 226, 220 + 14 * k), "OK", fontname="hebo", fontsize=9.5)
            page.draw_line((x, 223.5 + 14 * k), (x + 241, 223.5 + 14 * k), color=(0.6,) * 3, width=0.75, dashes="[1 1] 0")
    s = Session()
    s.open_bytes(d.tobytes(), "officina.pdf")
    export.to_docx(s, P("officina.docx"))
    w = Document(P("officina.docx"))
    xml = w.element.xml
    names = [[p.text for p in c.paragraphs] for c in _leaf_cells(w) if 'w:fill="FFF2E0"' in c._tc.xml.split("<w:p>")[0]]
    ok("i nomi dei dati sul loro fondo", names == [["Cliente", "Veicolo"], ["Targa", "Km"]], names)
    rows = [[c.text.strip() for c in _leaf_cells(w) if "OK" in c.text]]
    ok("ogni controllo con la sua riga di puntini", rows == [["Pneumatici\tOK", "Batteria\tOK", "Liquido dei freni\tOK", "Fari\tOK"]] and xml.count("<w:pBdr>") == 4, (rows, xml.count("<w:pBdr>")))

    d = fitz.open()
    page = d.new_page()
    mid = lambda y, t, k: page.insert_text((297.5 - fitz.get_text_length(t, "tiro", k) / 2, y), t, fontname="tiro", fontsize=k)       # noqa: E731
    mid(120, "Filomena Carlucci", 26)
    mid(314, "Non fiori ma opere di bene.", 12)
    page.draw_line((99, 330), (496, 330), width=0.75)
    mid(346, "Avigliano, 20 gennaio 2027 - Onoranze funebri Summa, tel. 0971 81 000", 10)
    s = Session()
    s.open_bytes(d.tobytes(), "annuncio.pdf")
    found = [f["name"] for f in s.detect_fields()["fields"]]
    ok("la riga al piede di un annuncio non si compila", not found, found)


def t_bus_hours_and_totals():
    """The hours of a desk are a line of their own; the cell that a row of totals leaves empty asks for nothing."""
    d = fitz.open()
    page = d.new_page()
    for k, (t, f) in enumerate((("Informazioni", "hebo"), ("Numero verde 800 11 72 40", "helv"), ("luned\u00ec-venerd\u00ec, 8:00-18:00", "helv"))):
        page.insert_text((388, 206 + 13 * k), t, fontname=f, fontsize=9)
    rows = [("Voce", "Totale", "Millesimi", "Quota"), ("Pulizia", "3.240,00", "64,20", "208,01"), ("Ascensore", "1.980,00", "71,50", "141,57"), ("Totale", "5.220,00", "", "349,58")]
    for i, row in enumerate(rows):
        for j, t in enumerate(row):
            page.draw_rect((48 + 100 * j, 300 + 18 * i, 148 + 100 * j, 318 + 18 * i), color=(0.5,) * 3, width=0.75)
            page.insert_text((54 + 100 * j, 312 + 18 * i), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "orario.pdf")
    say = [b["text"] for b in s.blocks(0)["blocks"] if "verde" in b["text"]]
    ok("gli orari di uno sportello nella loro riga", say and say[0].endswith("40\nluned\u00ec-venerd\u00ec, 8:00-18:00"), say)
    found = [f["name"] for f in s.detect_fields()["fields"]]
    ok("la cella vuota dei totali non si compila", not found, found)


def t_groups_of_a_report_and_test():
    """The coloured strip with the name of some analyses is a row of the table; when and where, small and grey, is a line of its own; so is what a question asks to fill in."""
    from engine import export
    d = fitz.open()
    page = d.new_page()
    cols = (48, 200, 290, 370, 548)
    rows = [("Esame", "Risultato", "Unit\u00e0", "Riferimento"), "Emocromo", ("Globuli rossi", "4,52", "mil/uL", "4,00 - 5,20"), ("Emoglobina", "11,4", "g/dL", "12,0 - 16,0"),
            "Metabolismo del ferro", ("Ferritina", "9", "ng/mL", "13 - 150"), ("Transferrina", "382", "mg/dL", "200 - 360")]
    y = 114
    for k, row in enumerate(rows):
        if isinstance(row, str):
            page.draw_rect((48, y, 548, y + 15), color=None, fill=(0.89, 0.95, 0.99))
            page.insert_text((52, y + 11), row, fontname="hebo", fontsize=9)
        else:
            for a, b, t in zip(cols, cols[1:], row):
                page.insert_text((a + 4, y + 11), t, fontsize=9)
                page.draw_rect((a, y + 15.5, b, y + 16.2), color=None, fill=(0.1, 0.4, 0.75) if not k else (0.89,) * 3)
        y += 15 if isinstance(row, str) else 16.2
    for a, b, t in zip(cols, cols[1:], ("Vitamina B12", "< 1.500", "pg/mL", "")):
        page.insert_text((a + 4, y + 17), t, fontsize=9)
        page.draw_rect((a, y + 27, b, y + 27.7), color=None, fill=(0.89,) * 3)
    page.insert_text((374, y + 11.5), "> 200 (sufficiente)", fontsize=9)
    page.insert_text((374, y + 22), "< 150 (carenza)", fontsize=9)
    page.insert_text((48, 400), "Caldarroste e prodotti del Vulture in quaranta stand lungo il corso.", fontsize=10)
    page.insert_text((48, 412.5), "dalle 16:00 alle 24:00 - corso Garibaldi, centro storico", fontsize=9, color=(0.47,) * 3)
    page.insert_text((48, 460), "4. Completa la frase. (4 punti)", fontname="hebo", fontsize=10.5)
    page.insert_text((58.5, 474.5), "La Pianura Padana \u00e8 attraversata dal fiume Po e confina a nord con le Alpi.", fontsize=10.5)
    s = Session()
    s.open_bytes(d.tobytes(), "referto.pdf")
    export.to_xlsx(s, P("referto.xlsx"))
    import openpyxl
    first = [r[0].value for r in openpyxl.load_workbook(P("referto.xlsx")).worksheets[0].iter_rows()]
    ok("il nome di un gruppo di esami ha la sua riga", first[:8] == ["Esame", "Emocromo", "Globuli rossi", "Emoglobina", "Metabolismo del ferro", "Ferritina", "Transferrina", "Vitamina B12"], first)
    s.export_text(P("referto.txt"))
    with open(P("referto.txt"), encoding="utf-8") as f:
        said = f.read()
    ok("un valore su due righe dopo il nome", "Vitamina B12\t< 1.500\tpg/mL\t> 200 (sufficiente)\n< 150 (carenza)" in said, said)
    say = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("quando e dove restano a capo", any("corso.\ndalle" in t for t in say) or any(t.startswith("dalle") for t in say), say)
    ok("la frase da completare resta a capo", any("punti)\nLa Pianura" in t for t in say) or any(t.startswith("La Pianura") for t in say), say)


def t_letter_and_two_counts():
    """Who a letter is for stays at the right in Word, under who sends it; two tables side by side, each with its title over all its columns, are read one after the other."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    for x, y, rows in ((48, 56, ("Avv. Teresa Ambrosio", "via del Popolo 9", "85100 Potenza")), (322.7, 102.5, ("Spett.le", "Edil Sud S.r.l.", "zona industriale, lotto 12", "85050 Tito (PZ)"))):
        for k, t in enumerate(rows):
            page.insert_text((x, y + 15.4 * k), t, fontname="tiro", fontsize=11)
    page.insert_text((48, 176), "Oggetto: diffida ad adempiere ai sensi dell'art. 1454 c.c., lavori del tetto di via Appia 108 a Potenza, primo sollecito", fontname="tibo", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "diffida.pdf")
    export.to_docx(s, P("diffida.docx"))
    far = [round(p.paragraph_format.left_indent.pt) if p.paragraph_format.left_indent else 0 for p in Document(P("diffida.docx")).paragraphs if p.text.strip()]
    ok("a chi \u00e8 la lettera resta a destra", max(far[:3]) == 0 and min(far[3:7]) > 200 and far[7] == 0, far)

    d = fitz.open()
    page = d.new_page()
    def table(xs, y, step, title, rows):
        page.draw_rect((xs[0], y, xs[-1], y + step), color=(0.6,) * 3, fill=(0.93,) * 3, width=0.75)
        page.insert_text((xs[0] + 20, y + step / 2 + 3), title, fontname="hebo", fontsize=9)
        for i, row in enumerate(rows, 1):
            for a, b, t in zip(xs, xs[1:], row):
                page.draw_rect((a, y + step * i, b, y + step * (i + 1)), color=(0.6,) * 3, width=0.75)
                page.insert_text((a + 5, y + step * i + step / 2 + 3), t, fontsize=9)
    table((48, 150, 200, 292), 190, 18, "Conta delle banconote", [("50 euro", "6", "300,00"), ("20 euro", "15", "300,00"), ("10 euro", "12", "120,00"), ("5 euro", "9", "45,00"), ("Totale", "42", "765,00")])
    table((304, 450, 548), 190, 27, "Controllo", [("Contato", "765,00"), ("Atteso", "765,00"), ("Differenza", "0,00")])
    s = Session()
    s.open_bytes(d.tobytes(), "cassa.pdf")
    s.export_text(P("cassa.txt"))
    with open(P("cassa.txt"), encoding="utf-8") as f:
        said = f.read().splitlines()[1:]
    ok("due tabelle affiancate lette una dopo l'altra", said == ["Conta delle banconote", "50 euro\t6\t300,00", "20 euro\t15\t300,00", "10 euro\t12\t120,00", "5 euro\t9\t45,00", "Totale\t42\t765,00",
                                                               "Controllo", "Contato\t765,00", "Atteso\t765,00", "Differenza\t0,00"], said)


def t_recipes_contract_and_library():
    """The list of what a dish needs is no formula; the points i. and ii. of an item are items; the number under the name of each day; two titles on a row, each with its own list; the boxes to sign in touch."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48, 45, 547, 141), color=(0.73,) * 3, width=0.75)
    needed = (("Ceci", "200 g"), ("Fagioli", "200 g"), ("Grano", "150 g"), ("Patate novelle", "300 g"))
    for k, (a, _) in enumerate(needed):
        page.insert_text((83, 91 + 13.8 * k), a, fontsize=10)
    for k, (_, b) in enumerate(needed):
        page.insert_text((195.7 - fitz.get_text_length(b, fontsize=10), 91 + 13.8 * k), b, fontsize=10, color=(0.2, 0.41, 0.12))
        page.draw_rect((83.2, 94.2 + 13.8 * k, 195.7, 95 + 13.8 * k), color=None, fill=(0.93,) * 3)
    for k, t in enumerate(("Metti a bagno i legumi e il grano la sera prima. Cuocili in una pentola di", "coccio con acqua fredda e una foglia di alloro. Dopo un'ora e mezza unisci", "le patate con la buccia, sala e lascia sul fuoco.")):
        page.insert_text((204.8, 90 + 11.2 * k), t, fontsize=9.5)
    for x, y, t in ((54, 195, "a) presso la sede del committente;"), (54, 208.5, "b) in otto incontri di due ore ciascuno, da concordare:"), (69, 222, "i. quattro entro il 31 marzo;"), (69, 235, "ii. quattro entro il 31 maggio;"),
                    (54, 248.5, "c) con gli strumenti messi a disposizione dal committente, che ne cura la manutenzione e risponde dei danni"), (64.5, 259.7, "non dovuti a colpa del prestatore.")):
        page.insert_text((x, y), t, fontsize=10)
    for x0, who in ((48, "Il committente"), (298, "Il prestatore")):
        page.draw_rect((x0, 327, x0 + 250, 402), color=(0, 0, 0), width=0.75)
        page.insert_text((x0 + 7, 341), "Potenza, ______________", fontsize=11)
        page.insert_text((x0 + 7, 368), who, fontsize=11)
        page.insert_text((x0 + 7, 395), "________________________", fontsize=11)
    page.insert_text((507, 422), "Pag. 1 di 1", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "contratto.pdf")
    export.to_docx(s, P("contratto.docx"))
    w = Document(P("contratto.docx"))
    from docx.oxml.ns import qn
    said = ["".join("\t" if e.tag == qn("w:tab") else e.text or "" for r in p.iter(qn("w:r")) for e in r) for p in w.element.iter(qn("w:p"))]
    ok("gli ingredienti restano testo", "Patate novelle\t300 g" in said and "Ceci\t200 g" in said and not w.inline_shapes, said)
    xml = w.element.xml
    wide = [int(v) for v in re.findall(r'<w:gridCol w:w="(\d+)"', xml)]
    ok("i riquadri delle firme si toccano", wide[-2:] == [5000, 5000], wide)
    say = "\n".join(b["text"] for b in s.blocks(0)["blocks"])
    ok("i punti i. e ii. sono voci", "marzo;\nii. quattro" in say and "maggio;\nc) con" in say and "dei danni non dovuti" in say, say)
    b = next(b for b in s.blocks(0)["blocks"] if "Patate" in b["text"])
    s.edit_block(0, b["bbox"], "Kichererbsen\nBohnen\nWeizen\nNeue Kartoffeln", {"size": 7})
    at = {w[4]: w[3] for w in s.doc[0].get_text("words")}
    ok("voci pi\u00f9 piccole restano nella loro riga", abs(at["Weizen"] - at["150"]) < 3.5, (at["Weizen"], at["150"]))

    d = fitz.open()
    page = d.new_page()
    cols = (48, 150, 200, 250, 310)
    for i, row in enumerate((("Volontario", "Lun/2", "Mar/3", "Dom/8"), ("Amina Diallo", "M", "R", "P"), ("Sofia Nguyen", "N", "M", "R"))):
        y0, y1 = (45, 73) if not i else (55 + 18 * i, 73 + 18 * i)
        for j, (a, b, t) in enumerate(zip(cols, cols[1:], row)):
            page.draw_rect((a, y0, b, y1), color=(0.5,) * 3, width=0.75)
            for k, x in enumerate(t.split("/")):
                page.insert_text((a + 5 if not j else (a + b) / 2 - fitz.get_text_length(x, fontsize=9) / 2, y0 + 12 + 10.5 * k), x, fontsize=9)
    for x, title, rows in ((48, "Prestiti per genere", (("Romanzi", "1.820"), ("Bambini", "1.304"), ("Saggi", "668"), ("Fumetti", "426"))), (303, "I pi\u00f9 richiesti", (("Il piccolo principe", "38"), ("L'amica geniale", "35"), ("Il gattopardo", "31")))):
        page.insert_text((x, 160), title, fontname="hebo", fontsize=11)
        for k, (a, b) in enumerate(rows):
            page.insert_text((x, (176 + 14.2 * k if x < 100 else 180 + 15.8 * k)), a, fontsize=9.5)
            page.insert_text((x + 150, (176 + 14.2 * k if x < 100 else 180 + 15.8 * k)), b, fontsize=9.5)
            if x > 100:
                page.insert_text((x + 200, 180 + 15.8 * k), f"{k} giorni", fontsize=9.5)
                for a, b in ((x, x + 140), (x + 140, x + 190), (x + 190, x + 245)):
                    page.draw_rect((a, 184 + 15.8 * k, b, 184.7 + 15.8 * k), color=None, fill=(0.87,) * 3)
    s = Session()
    s.open_bytes(d.tobytes(), "biblioteca.pdf")
    export.to_xlsx(s, P("turni.xlsx"))
    import openpyxl
    first = [c.value for c in openpyxl.load_workbook(P("turni.xlsx")).worksheets[0][1]]
    ok("il numero sotto il nome di ogni giorno", first == ["Volontario", "Lun\n2", "Mar\n3", "Dom\n8"], first)
    s.export_text(P("biblioteca.txt"))
    with open(P("biblioteca.txt"), encoding="utf-8") as f:
        said = f.read().splitlines()
    ok("ogni titolo con il suo elenco", [t.split("\t")[0] for t in said[-9:]] == ["Prestiti per genere", "Romanzi", "Bambini", "Saggi", "Fumetti", "I pi\u00f9 richiesti", "Il piccolo principe", "L'amica geniale", "Il gattopardo"], said)


def t_music_school_and_newspaper():
    """The name beside one wide cell of a form in rows of colour; the hours in the names of the boxes to choose; a "!" in a red square; a sentence between two lines in an article in columns."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    cols = (58, 178, 298, 418, 538)
    grid = lambda y, xs, h=17, tint=(): [page.draw_rect((a, y, b, y + h), color=(0.6,) * 3, fill=(0.88, 0.91, 0.97) if k in tint else None, width=0.75) for k, (a, b) in enumerate(zip(xs, xs[1:]))]      # noqa: E731
    for k, row in enumerate((("Cognome", "", "Nome", ""), ("Data di nascita", "", "Luogo", ""), ("Indirizzo", ""), ("Telefono", "", "E-mail", ""))):
        grid(117 + 17 * k, cols if len(row) == 4 else (58, 178, 538), tint=(0, 2) if len(row) == 4 else (0,))
        for x, t in zip(cols, row):
            page.insert_text((x + 5, 129 + 17 * k), t, fontsize=9)
    for k, row in enumerate((("", "luned\u00ec", "mercoled\u00ec", "venerd\u00ec"), ("14:30-16:00", "", "", ""), ("16:00-17:30", "", "", ""))):
        grid(250 + 17 * k, cols)
        for x, t in zip(cols, row):
            page.insert_text((x + 5, 262 + 17 * k), t, fontsize=9)
    for k, t in enumerate(("Irrita la pelle e gli occhi.", "A contatto con acidi libera gas tossici.")):
        page.draw_rect((148.7, 352 + 13.5 * k, 158.7, 362 + 13.5 * k), color=None, fill=(0.85, 0.26, 0.08))
        page.insert_text((152.4, 360 + 13.5 * k), "!", fontname="hebo", fontsize=8, color=(1, 1, 1))
        page.insert_text((163, 361 + 13.5 * k), t, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "musica.pdf")
    got = {f["name"]: f["rect"] for f in s.detect_fields()["fields"]}
    ok("un campo per ogni cella vuota", {"Cognome", "Nome", "Luogo", "Indirizzo", "E-mail"} <= set(got) and got["Indirizzo"][2] > 530, got)
    ok("le caselle di un orario hanno giorno e ora nel nome", any(k.startswith("mercoled\u00ec 16") for k in got), list(got))
    b = next(b for b in s.blocks(0)["blocks"] if "Irrita" in b["text"])
    ok("un segno in un quadrato non \u00e8 un punto di elenco", "\u25a0" not in b["text"], b["text"])
    s.translate_into("de", lambda texts, to: [t.replace("Irrita", "Irritierend").replace("contatto", "Kontakt") for t in texts])
    at = {w[4]: w for w in s.doc[0].get_text("words")}
    ok("la traduzione resta accanto al suo segno", "Irritierend" in at and abs(at["Irritierend"][3] - at["Kontakt"][3] + 13.5) < 1 and at["Irritierend"][3] - at["Irritierend"][1] > (at["Kontakt"][3] - at["Kontakt"][1]) * 0.95, at.get("Irritierend"))

    d = fitz.open()
    page = d.new_page()

    def full(x, y, words, wide=158, size=9):        # a line from side to side
        words = words.split(" ")
        room = (wide - sum(fitz.get_text_length(w, "tiro", size) for w in words)) / (len(words) - 1)
        for k, w in enumerate(words):
            page.insert_text((x, y), w + " " * (k < len(words) - 1), fontname="tiro", fontsize=size)
            x += fitz.get_text_length(w, "tiro", size) + room
    for k, t in enumerate(("Dopo quattro anni di lavori la stazione", "superiore torna ad accogliere i nostri", "viaggiatori. Il primo treno \u00e8 partito ieri", "mattina alle 6:12, con a bordo studenti,", "pendolari, giornalisti e qualche curioso.")):
        full(48, 180 + 13.5 * k, t)
    full(58, 247.5, "I lavori hanno riguardato i binari, le", 148)
    full(48, 261, "pensiline e il sottopasso, che ora ha due")
    full(218.5, 180, "ascensori. \u00abEra ora\u00bb, dice Donato, che")
    page.insert_text((218.5, 193.5), "prende il treno per Tito da trent'anni.", fontname="tiro", fontsize=9)
    for y in (199, 248):
        page.draw_rect((218.5, y, 376.5, y + 1.5), color=None, fill=(0.72, 0.11, 0.11))
    for y, t in ((219, "\u00abIl sottopasso adesso \u00e8 per"), (237, "tutti\u00bb")):
        page.insert_text((297.5 - fitz.get_text_length(t, "tiit", 12.5) / 2, y), t, fontname="tiit", fontsize=12.5)
    full(228.5, 260, "Il nuovo orario prevede un treno", 148)
    full(218.5, 273.5, "ogni mezz'ora nei giorni feriali, dalle")
    for k, t in enumerate(("6:12 alle 21:42, e uno ogni ora la", "domenica. Il biglietto costa 1,40 euro e", "vale anche sugli autobus urbani e nei", "giorni di festa pure sulle scale mobili,", "come ha deciso il Comune ieri sera.")):
        full(389, 180 + 13.5 * k, t)
    s = Session()
    s.open_bytes(d.tobytes(), "giornale.pdf")
    say = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("una frase tra virgolette \u00e8 un testo solo", any("per" in t and "tutti\u00bb" in t for t in say), say)
    export.to_docx(s, P("giornale.docx"))
    from docx.oxml.ns import qn
    pars = [("".join(t.text or "" for t in p.iter(qn("w:t"))), p.xml if hasattr(p, "xml") else "") for p in Document(P("giornale.docx")).element.iter(qn("w:p"))]
    said = " ".join(t for t, _ in pars)
    ok("le righe intorno a una frase non sono da riempire", "__" not in said and said.index("pensiline") < said.index("ascensori") < said.index("sottopasso adesso"), said)
    ok("un capoverso che continua nella colonna dopo resta giustificato", any("nuovo orario" in t and 'w:val="both"' in x for t, x in pars), [x for t, x in pars if "nuovo orario" in t])


def t_ranking_and_declaration():
    """A ranking whose first places have a colour in one column alone; a paragraph that goes on under a word underlined; a ticked item of two lines; a cell on two lines beside one that goes down over two rows."""
    from engine import export
    from docx import Document
    d = fitz.open()
    page = d.new_page()
    cols = (48, 83, 144, 244, 334, 375, 420)
    rows = (("Pos.", "N. velico", "Timoniere", "Circolo", "P1", "Netto"), ("1", "ITA 7421", "Nour El Amrani", "CV Lucano", "1", "4"), ("2", "ITA 6990", "Tommaso Ferri", "LNI Metaponto", "2", "6"),
            ("3", "ITA 7105", "Mei Ling Chen", "CV Lucano", "3", "8"), ("4", "ITA 7388", "Kwame Boateng", "YC Maratea", "5", "9"))
    for i, row in enumerate(rows):
        for j, (a, b, t) in enumerate(zip(cols, cols[1:], row)):
            y = 140 + 20 * i
            tint = (0, 0.34, 0.6) if not i else ((1, 0.84, 0.31), (0.81, 0.85, 0.86), (1, 0.67, 0.57))[i - 1] if not j and i < 4 else None
            if tint:
                page.draw_rect((a, y, b, y + 20), color=None, fill=tint)
            page.insert_text((a + 4, y + 14), t, fontsize=9.5, color=(1, 1, 1) if not i else (0, 0, 0))
        for a, b in zip(cols, cols[1:]):
            page.draw_rect((a, y + 19.3, b, y + 20), color=None, fill=(0.7, 0.9, 0.99))
    s = Session()
    s.open_bytes(d.tobytes(), "regata.pdf")
    export.to_xlsx(s, P("regata.xlsx"))
    import openpyxl
    got = [[str(c) for c in r] for r in openpyxl.load_workbook(P("regata.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("una classifica con i primi posti colorati", got[:5] == [list(r) for r in rows], got)

    d = fitz.open()
    page = d.new_page()
    page.insert_font(fontname="dv", fontbuffer=fitz.Font("cjk").buffer)
    x = 48
    for font, t in (("helv", "Il sottoscritto "), ("hebo", "Nikola Petrovic"), ("helv", ", titolare della impresa individuale "), ("hebo", "Petrovic Impianti"), ("helv", " con sede legale in "), ("hebo", "Tito"), ("helv", ", in via")):
        page.insert_text((x, 90), t, fontname=font, fontsize=10)
        x += fitz.get_text_length(t, font, 10)
    page.insert_text((52.5, 105.8), "dell'Industria", fontname="hebo", fontsize=10)
    page.insert_text((52.5 + fitz.get_text_length("dell'Industria", "hebo", 10), 105.8), ", iscritta al registro delle imprese di Potenza dal 2009 con il n. 184220,", fontname="helv", fontsize=10)
    page.insert_text((48, 126.8), "esecutrice dell'impianto elettrico inteso come:", fontname="helv", fontsize=10)
    for y, sign, t in ((150, "\u2612", "installato componenti adatti al luogo;"), (164.3, "\u2612", "controllato l'impianto ai fini della sicurezza e della funzionalit\u00e0 con esito positivo, avendo eseguito le verifiche")):
        page.insert_text((48, y), sign, fontname="dv", fontsize=10)
        page.insert_text((61.5, y), t, fontname="helv", fontsize=10)
    page.insert_text((61.5, 175.8), "richieste dalle norme e dalle disposizioni di legge.", fontname="helv", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "conforme.pdf")
    say = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("la riga dopo comincia con una parola sottolineata", any("in via dell'Industria, iscritta" in t and "esecutrice" not in t for t in say) and any(t.startswith("esecutrice") for t in say), say)
    ok("la voce spuntata continua sotto", any("le verifiche richieste dalle" in t for t in say), say)

    d = fitz.open()
    page = d.new_page()
    cols = (48, 142, 264, 346, 416, 491, 542)
    page.draw_rect((48, 100, 542, 226), color=(0.8, 0.58, 0.85), width=0.75)
    for x in cols[1:-1]:
        page.draw_line((x, 120 if x == 346 or x == 416 else 100), (x, 226), color=(0.8, 0.58, 0.85), width=0.75)
    for y, a, b in ((120, 264, 491), (140, 48, 542), (172, 142, 491), (204, 48, 542)):
        page.draw_line((a, y), (b, y), color=(0.8, 0.58, 0.85), width=0.75)
    for x, y, t in ((52, 123, "Insegnamento"), (146, 123, "Docente"), (350, 114, "Appelli"), (268, 134, "I"), (350, 134, "II"), (420, 134, "III"), (495, 123, "Aula"), (52, 175, "Mineralogia"), (495, 175, "B12"),
                    (146, 159, "H. Yilmaz (scritto)"), (268, 159, "07/06, ore 9"), (350, 153, "28/06, ore"), (350, 165, "9"), (420, 159, "19/07, ore 9"),
                    (146, 191, "H. Yilmaz (orale)"), (268, 191, "10/06, ore 10"), (350, 185, "01/07, ore"), (350, 197, "10"), (420, 191, "22/07, ore 9"),
                    (52, 218, "Fisica I"), (146, 218, "L. Okonkwo"), (268, 218, "14/06, ore 9"), (350, 218, "05/07"), (420, 218, "annullato"), (495, 218, "A3")):
        page.insert_text((x, y), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "esami.pdf")
    s.export_text(P("esami.txt"))
    with open(P("esami.txt"), encoding="utf-8") as f:
        said = f.read()
    ok("una riga accanto a una cella alta due righe", "H. Yilmaz (scritto)\t07/06, ore 9\t28/06, ore 9\t19/07, ore 9\n" in said, said)


def t_choices_estimate_and_path():
    """The circle filled in among some empty ones; a cell of five lines beside numbers; an hour written in the file after what happens then; three rows under a strip with their title."""
    from engine import export
    from docx import Document
    import openpyxl
    d = fitz.open()
    page = d.new_page()
    cols = (48, 300, 380, 460, 547)
    for x, t in zip(cols, ("Competenza", "da migliorare", "buono", "ottimo")):
        page.insert_text((x + 4 if x == 48 else x + 40 - fitz.get_text_length(t, fontsize=8) / 2, 112), t, fontsize=8)
    for i, (a, b, full) in enumerate((("Precisione", "Controlla prima di spedire", 2), ("Squadra", "Aiuta i colleghi", 1), ("Sicurezza", "Usa sempre i guanti", 0))):
        page.insert_text((52, 133 + 37 * i), a, fontname="hebo", fontsize=11)
        page.insert_text((52, 146 + 37 * i), b, fontsize=11)
        for j in range(3):
            page.draw_circle((340 + 80 * j, 138.5 + 37 * i), 4.5, color=(0, 0.41, 0.36), fill=(0, 0.41, 0.36) if j == full else None, width=1)
    for i in range(4):
        for a, b in zip(cols, cols[1:]):
            page.draw_rect((a, 119.2 + 37 * i, b, 120 + 37 * i), color=None, fill=(0.7, 0.87, 0.86))
    s = Session()
    s.open_bytes(d.tobytes(), "valuta.pdf")
    export.to_xlsx(s, P("valuta.xlsx"))
    got = [list(r) for r in openpyxl.load_workbook(P("valuta.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("il cerchio pieno \u00e8 la risposta scelta", [r[1:] for r in got[:4]] == [["da migliorare", "buono", "ottimo"], ["\u25cb", "\u25cb", "\u25cf"], ["\u25cb", "\u25cf", "\u25cb"], ["\u25cf", "\u25cb", "\u25cb"]], got)
    s.export_text(P("valuta.txt"))
    with open(P("valuta.txt"), encoding="utf-8") as f:
        said = f.read()
    ok("i cerchi nella loro riga del testo", "spedire\t\u25cb\t\u25cb\t\u25cf" in said, said)
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("i campi hanno il nome della colonna, e la scelta fatta non lo \u00e8", len(names) == 6 and "buono 1" in names and "ottimo 1" not in names, names)
    export.to_docx(s, P("valuta.docx"))
    ok("in Word il cerchio pieno ha il suo colore", "\u25cf" in Document(P("valuta.docx")).element.xml and "00695C" in Document(P("valuta.docx")).element.xml)

    d = fitz.open()
    page = d.new_page()
    cols = (48, 69, 126, 345, 435, 547)
    rows = ((85, 105, ("N.", "Codice", "Descrizione", "Quantit\u00e0", "Importo")), (105, 125, ("A. Demolizioni",)),
            (125, 189, ("1", "B.02.014", ("Rimozione del manto di tegole,", "compreso l'accatastamento del", "materiale riutilizzabile.", "Falda nord 18,40 x 7,20", "Falda sud 18,40 x 7,20"), "264,96", "2.994,05")),
            (189, 222, ("2", "B.02.031", ("Trasporto a discarica autorizzata,", "oneri inclusi."), "9,50", "361,00")))
    for y0, y1, row in rows:
        xs = cols if len(row) > 1 else (48, 547)
        for a, b, t in zip(xs, xs[1:], row):
            page.draw_rect((a, y0, b, y1), color=(0.56, 0.64, 0.68), width=0.75)
            for k, x in enumerate(t if isinstance(t, tuple) else (t,)):
                page.insert_text((a + 4, y0 + 13 + 11.5 * k), x, fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "computo.pdf")
    s.export_text(P("computo.txt"))
    with open(P("computo.txt"), encoding="utf-8") as f:
        said = f.read()
    ok("ogni voce di un computo su una riga", "\t264,96\t2.994,05\n2\tB.02.031\tTrasporto a discarica autorizzata, oneri inclusi.\t9,50\t361,00" in said, said)

    d = fitz.open()
    page = d.new_page()
    for k, (h, a) in enumerate((("0:00", "Lago Laudemio. Si parte dalla sbarra e si segue la strada bianca fino al bivio."), ("2:45", "Cima del Papa. Panorama sui due mari, con un tratto esposto."), ("4:30", "Santuario. Rifugio non gestito."))):
        page.insert_text((96, 150 + 24 * k), a, fontsize=10)
        page.insert_text((67, 150 + 24 * k), h, fontname="hebo", fontsize=10)
    page.draw_rect((48, 300, 547.5, 318), color=None, fill=(1, 0.95, 0.88))
    page.insert_text((54, 313), "Condizioni economiche", fontname="hebo", fontsize=10)
    for y in (353.2, 375, 397):
        for a, b in ((48, 175.5), (175.5, 547.5)):
            page.draw_rect((a, y, b, y + 0.8), color=None, fill=(1, 0.88, 0.7))
    for x, y, t, f, z in ((54, 333, "Prezzo della materia", "hebo", 11.5), (54, 346.5, "energia", "hebo", 11.5), (181.5, 340.5, "0,1492", "hebo", 20), (246, 340.5, "euro per kWh", "helv", 11), (54, 368, "Costo fisso annuo", "hebo", 11.5),
                          (181.5, 368, "108,00 euro", "helv", 11.5), (54, 390, "Sconti", "hebo", 11.5), (181.5, 390, "24 euro il primo anno", "helv", 11.5)):
        page.insert_text((x, y), t, fontname=f, fontsize=z)
    s = Session()
    s.open_bytes(d.tobytes(), "sentiero.pdf")
    say = [b["text"].replace("\n", " ") for b in s.blocks(0)["blocks"]]
    ok("l'ora prima di quello che succede", sum(t.startswith(("0:00 Lago", "2:45 Cima", "4:30 Santuario")) for t in say) == 3, say)
    export.to_docx(s, P("sentiero.docx"))
    w = Document(P("sentiero.docx"))
    ok("l'ora e il suo testo in due colonne", any(p.text.startswith("2:45\tCima") for p in w.paragraphs), [p.text for p in w.paragraphs])
    ok("tre righe sotto il loro titolo colorato sono una tabella", any("Prezzo della materia energia" in c.text.replace("\n", " ") for t in w.tables for r in t.rows for c in r.cells), [[c.text for c in r.cells] for t in w.tables for r in t.rows])
    s.translate_into("de", lambda texts, to: [t.replace("Prezzo della materia", "Preis des gelieferten Stroms") for t in texts])
    at = {w[4]: w for w in s.doc[0].get_text("words")}
    ok("la traduzione non finisce sul numero accanto", at["Stroms"][2] < at["0,1492"][0] + 0.5, (at["Stroms"], at["0,1492"]))


def t_cards_over_a_table_and_who_signs():
    """Three cards over a table in stripes are not its first row; a blank after the end of the line above has the name written there; who signs, in the middle of two lines, grows towards the left."""
    d = fitz.open()
    page = d.new_page()
    for x0, x1, a, b in ((48, 209, "Incasso", "84.210"), (216.8, 378.8, "Scontrini", "3.947"), (386.2, 547.5, "Resi", "112")):
        for r in ((x0, 81.8, x1, 84.8), (x0, 138.8, x1, 139.5), (x0, 81.8, x0 + 0.8, 139.5), (x1 - 0.8, 81.8, x1, 139.5)):
            page.draw_rect(r, color=None, fill=(0.8, 0.85, 0.86))
        page.insert_text((x0 + 60, 98), a, fontsize=9)
        page.insert_text((x0 + 55, 120), b, fontname="hebo", fontsize=16)
    cols = (48, 160, 230, 320, 405, 547.5)
    rows = (("Reparto", "Ottobre", "Novembre", "Dicembre", "Trimestre"), ("Calzature", "9.120", "8.340", "12.775", "30.235"), ("Abbigliamento", "11.480", "12.905", "18.360", "42.745"), ("Accessori", "2.950", "3.110", "5.170", "11.230"),
            ("Totale", "23.550", "24.355", "36.305", "84.210"))
    for i, row in enumerate(rows):
        for a, b, t in zip(cols, cols[1:], row):
            if i in (1, 3):
                page.draw_rect((a, 146.7 + 20.4 * i, b, 167.1 + 20.4 * i), color=None, fill=(0.96, 0.97, 0.97))
            page.draw_rect((a, 166.4 + 20.4 * i, b, 167.1 + 20.4 * i), color=None, fill=(0.81, 0.85, 0.86))
            page.insert_text((a + 6 if a == 48 else b - 6 - fitz.get_text_length(t, fontsize=11), 161 + 20.4 * i), t, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "negozio.pdf")
    from engine import export
    import openpyxl
    export.to_xlsx(s, P("negozio.xlsx"))
    got = [[c for c in r if c is not None] for r in openpyxl.load_workbook(P("negozio.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("le schede sopra una tabella non sono le sue righe", got[0] == list(rows[0]) and got[1] == ["Calzature", 9120, 8340, 12775, 30235] and len(got) == 5, got)

    d = fitz.open()
    page = d.new_page()
    for x, t in ((48, "Il/La"), (84, "sottoscritto/a"), (158, "_" * 30), (340, ","), (366, "socio/a"), (418, "n."), (436, "_" * 8), (500, ","), (518.5, "delega")):
        page.insert_text((x, 397), t, fontsize=10)
    page.insert_text((48, 410.5), "_" * 30 + " a rappresentarlo/a nell'assemblea del 27 marzo 2027, approvandone fin", fontsize=10)
    page.insert_text((48, 424), "d'ora l'operato.", fontsize=10)
    for y, t, f in ((320, "La presidente", "helv"), (333, "Giulia Santoro", "heit")):
        w = fitz.get_text_length("Giulia Santoro", "heit", 10)
        page.insert_text((547.3 - w / 2 - fitz.get_text_length(t, f, 10) / 2, y), t, fontname=f, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "delega.pdf")
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("lo spazio a capo ha il nome che lo precede", "delega" in names, names)
    b = next(b for b in s.blocks(0)["blocks"] if "Santoro" in b["text"])
    s.edit_block(0, b["bbox"], "La vicepresidente vicaria\nMaria Giulia Santorelli")
    at = {w[4]: w for w in s.doc[0].get_text("words")}
    ok("chi firma cresce verso sinistra", at["vicaria"][2] < 549 and at["Santorelli"][2] < 549 and abs(at["Maria"][3] - at["Santorelli"][3]) < 1, (at["vicaria"], at["Maria"], at["Santorelli"]))


def t_articles_numbered_and_return_form():
    """The articles of a rule, "1.1" and its text set in beside it, stay one paragraph in Word; a form to send goods back: each box named after its row, the empty columns to fill in, the small line under a name on its own."""
    d = fitz.open()
    page = d.new_page()
    y = 117
    for n, one, two in (("1.1", "La biblioteca è aperta a tutti e per il prestito serve la tessera, gratuita, che si chiede con un", "documento valido."), ("1.2", "I minori di 14 anni hanno bisogno della firma di un genitore o di chi ne fa le veci; nei giorni di", "laboratorio entrano solo gli iscritti.")):
        page.insert_text((48, y), n, fontname="hebo", fontsize=10)
        page.insert_text((75, y), one, fontsize=10)
        page.insert_text((75, y + 14), two, fontsize=10)
        y += 34
    s = Session()
    s.open_bytes(d.tobytes(), "regole.pdf")
    from engine import export
    import docx
    export.to_docx(s, P("regole.docx"))
    got = [p for p in docx.Document(P("regole.docx")).paragraphs if p.text.strip()]
    ok("gli articoli 1.1 e 1.2 restano paragrafi interi, rientrati", len(got) == 2 and all(p.paragraph_format.first_line_indent and p.paragraph_format.first_line_indent.pt < -20 for p in got) and got[1].text.endswith("iscritti."), [p.text for p in got])

    d = fitz.open()
    page = d.new_page()
    cols, tops = (48, 96, 294, 346, 418, 487, 547), (120, 140, 173, 206)
    for x in cols:
        page.draw_line((x, tops[0]), (x, tops[-1]), color=(0.8, 0.8, 0.8))
    for y in tops:
        page.draw_line((cols[0], y), (cols[-1], y), color=(0.8, 0.8, 0.8))
    for x, t in zip(cols, ("Reso", "Articolo", "Taglia", "Prezzo", "Quantità", "Motivo")):
        page.insert_text((x + 5, 133), t, fontname="hebo", fontsize=9)
    for y, a, b, c, e in ((140, "Maglione in lana merino", "art. 40211, blu notte", "M", "59,90"), (173, "Pantaloni a coste", "art. 38754, senape", "44", "45,00")):
        page.draw_rect((54, y + 11, 66, y + 23), color=(0.85, 0.1, 0.4), width=1.2)
        page.insert_text((101, y + 14), a, fontsize=11)
        page.insert_text((101, y + 26), b, fontsize=9)
        page.insert_text((299, y + 20), c, fontsize=11)
        page.insert_text((351, y + 20), e, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "reso.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("la riga piccola sotto un articolo sta per conto suo", any(t.startswith("Maglione in lana merino\nart. 40211") for t in said), said)
    names = {(f["name"], f["kind"]) for f in s.detect_fields()["fields"]}
    want = {("Maglione in lana merino", "checkbox"), ("Pantaloni a coste", "checkbox")} | {(f"{n} {k}", "text") for n in ("Quantità", "Motivo") for k in (1, 2)}
    ok("un modulo di reso ha tutti i suoi campi", names == want, names)


def t_bands_of_two_rows_and_dotted_signatures():
    """Coloured bands of two rows each, with white ones between: one table with all its rows, and no field in the line that closes the page; the dots to sign on are fields."""
    d = fitz.open()
    page = d.new_page()
    cols = (48, 79, 284, 331, 390, 451, 547)
    for a, b, t in zip(cols, cols[1:], ("N.", "Rischio", "Prob.", "Impatto", "Livello", "Responsabile")):
        page.draw_rect((a, 70, b, 88), color=None, fill=(0.12, 0.23, 0.54))
        page.insert_text((a + 5, 82), t, fontname="hebo", fontsize=9, color=(1, 1, 1))
    y = 88
    for n, (name, much, how, level, who, what) in enumerate((("Ritardo dei permessi", "60%", "4", "alto", "L. Ferrante", "Risposta: presentare la domanda in anticipo."), ("Aumento dei prezzi", "40%", "3", "medio", "S. Okafor", "Risposta: bloccare i prezzi con due fornitori."),
                                                             ("Pioggia durante gli scavi", "20%", "2", "basso", "M. Russo", "Risposta: tenere pronta una pompa."))):
        if n != 1:
            for a, b in zip(cols, cols[1:]):
                page.draw_rect((a, y, b, y + 18), color=None, fill=(0.94, 0.96, 1))
            for a, b in ((48, 79), (79, 547)):
                page.draw_rect((a, y + 18, b, y + 30.7), color=None, fill=(0.94, 0.96, 1))
        for a, t in zip(cols, (f"R{n + 1}", name, much, how, level, who)):
            page.insert_text((a + 5, y + 12), t, fontsize=9)
        page.insert_text((84, y + 25), what, fontsize=8.5)
        y += 30.7
    page.draw_line((48, y + 9), (547.5, y + 9), width=0.8)
    page.insert_text((48, y + 22), "Il registro si rivede il primo lunedì del mese. Ultima revisione: 05/04/2027.", fontsize=8.5)
    for x, who in ((180, "Per l'Associazione"), (360, "L'Allievo")):
        for k in range(100):
            page.draw_rect((x + 1.5 * k, 375, x + 1.5 * k + 0.75, 375.75), color=None, fill=(0.2, 0.2, 0.2))
        page.insert_text((x + 75 - fitz.get_text_length(who, fontsize=10) / 2, 350), who, fontsize=10)
        page.insert_text((x + 75 - fitz.get_text_length("(firma)", "heit", 8) / 2, 384), "(firma)", fontname="heit", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "rischi.pdf")
    tables = s._find_tables(0)
    ok("le fasce di due righe sono una tabella sola", [len(t["rows"]) for t in tables] == [7], [len(t["rows"]) for t in tables])
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("i puntini della firma sono campi, la riga di chiusura no", names == ["Per l'Associazione", "L'Allievo"], names)


def t_letterhead_beside_address_and_foot():
    """Who writes and who it is for side by side stay so in Word, a street on a line of its own; the number of the page in the foot grows towards the left; short large words over their names are columns in Excel."""
    d = fitz.open()
    page = d.new_page()
    for x, lines in ((48, (("Studio legale Pace & Nardi", "hebo"), ("corso XVIII Agosto 40", "helv"), ("85100 Potenza", "helv"))),
                     (317.7, (("Spett.le", "helv"), ("Edilizia Vulture S.r.l.", "hebo"), ("contrada Gaudo snc", "helv"), ("85025 Melfi (PZ)", "helv")))):
        for k, (t, f) in enumerate(lines):
            page.insert_text((x, 56 + 15.75 * k), t, fontname=f, fontsize=10.5)
    page.insert_text((317.7, 135), "a mezzo PEC", fontsize=10.5)
    page.insert_text((48, 161), "Potenza, 8 marzo 2027", fontsize=10.5)
    page.insert_textbox((48, 200, 547.5, 232), "Scrivo per conto della sig.ra Chiara Laurita, che mi ha dato incarico di seguire la questione dei lavori terminati il 30 novembre 2026, e dei difetti che ne sono seguiti.", fontsize=10.5, align=3)
    page.draw_line((48, 459), (547.5, 459), width=0.8)
    page.insert_text((48, 469), "P. IVA 01234567890", fontsize=8)
    page.insert_text((547.5 - fitz.get_text_length("pagina 1 di 1", fontsize=8), 469), "pagina 1 di 1", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "lettera.pdf")
    from engine import export
    import docx
    export.to_docx(s, P("lettera.docx"))
    w = docx.Document(P("lettera.docx"))
    said = [p.text for p in w.paragraphs if p.text]
    ok("mittente e destinatario restano affiancati in Word", said[:4] == ["Studio legale Pace & Nardi\tSpett.le", "corso XVIII Agosto 40\tEdilizia Vulture S.r.l.", "85100 Potenza\tcontrada Gaudo snc", "85025 Melfi (PZ)"], said)
    b = next(b for b in s.blocks(0)["blocks"] if "pagina 1" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("pagina 1 di 1", "numero di pagina 1 di 1"))
    foot = [x for x in s.doc[0].get_text("words") if x[1] > 455]
    ok("il numero di pagina cresce verso sinistra", len({round(x[1]) for x in foot}) == 1 and max(x[2] for x in foot) < 549 and foot[0][0] < 49, foot)

    d = fitz.open()
    page = d.new_page()
    for mid, a, b in ((78, "20 min", "tempo"), (128, "facile", "difficoltà"), (176, "6 min", "spesa")):
        page.insert_text((mid - fitz.get_text_length(a, "hebo", 13) / 2, 90), a, fontname="hebo", fontsize=13)
        page.insert_text((mid - fitz.get_text_length(b, "helv", 9) / 2, 102), b, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "scheda.pdf")
    import openpyxl
    export.to_xlsx(s, P("scheda.xlsx"))
    rows = [list(r) for r in openpyxl.load_workbook(P("scheda.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("parole grandi e vicine, ognuna sopra il suo nome", [len([c for c in r if c is not None]) for r in rows] == [3, 3], rows)


def t_programme_and_contacts():
    """The hours of a day stay hours in Excel, and what happens at each keeps its place when it grows; three contacts side by side are read one after the other, each line on its own; "C.F." is a field called CF."""
    d = fitz.open()
    page = d.new_page()
    rows = (("9.30", "Passeggiata con la guida"), ("11.00", "Laboratorio di aquiloni"), ("13.00", "Pranzo insieme, 12 euro"), ("16.30", "Torneo di briscola"))
    for k, (h, t) in enumerate(rows):
        page.insert_text((54, 95 + 20 * k), h, fontname="hebo", fontsize=11)
        page.insert_text((90, 95 + 20 * k), t, fontsize=11)
        page.draw_line((48, 101 + 20 * k), (345, 101 + 20 * k), width=0.6, color=(0.6, 0.6, 0.6))
        for x in (48, 86, 345):
            page.draw_line((x, 81), (x, 161), width=0.6, color=(0.6, 0.6, 0.6))
    page.draw_line((48, 81), (345, 81), width=0.6, color=(0.6, 0.6, 0.6))
    s = Session()
    s.open_bytes(d.tobytes(), "festa.pdf")
    from engine import export
    import openpyxl
    export.to_xlsx(s, P("festa.xlsx"))
    got = [r[0] for r in openpyxl.load_workbook(P("festa.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("le ore di un programma restano ore in Excel", got == [h for h, _ in rows], got)

    d = fitz.open()
    page = d.new_page()
    for x, lines in ((48, ("Prenotare", "0971 415 111", "dal lunedì al venerdì", "dalle 9 alle 12.30")), (217, ("Sportello", "piazza Matteotti 1", "piano terra, stanza 4")), (386, ("Scrivere", "anagrafe@comune.example", "risposta in due giorni"))):
        for k, t in enumerate(lines):
            page.insert_text((x, 346 + 13.5 * k + (0.8 if k > 1 else 0)), t, fontname="hebo" if not k else "helv", fontsize=9.5)
    page.insert_text((54, 200), "C.F.", fontsize=10)
    page.draw_line((78, 202), (300, 202), width=0.8)
    s = Session()
    s.open_bytes(d.tobytes(), "contatti.pdf")
    s.export_text(P("contatti.txt"))
    said = [t for t in open(P("contatti.txt"), encoding="utf-8").read().split("\n") if t.strip()][2:]
    ok("i contatti affiancati si leggono uno dopo l'altro", said[:10] == ["Prenotare", "0971 415 111", "dal lunedì al venerdì", "dalle 9 alle 12.30", "Sportello", "piazza Matteotti 1", "piano terra, stanza 4", "Scrivere", "anagrafe@comune.example", "risposta in due giorni"], said)
    blocks = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("giorni e orari ognuno sulla sua riga", any("dal lunedì al venerdì\ndalle 9" in t for t in blocks), blocks)
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("un campo per il C.F. si chiama CF", names == ["CF"], names)


def t_lists_with_numbers_side_by_side():
    """Three lists of telephone numbers close to each other: a column for each name and each number in Excel; the title in a strip of colour stays at its beginning when it is translated."""
    d = fitz.open()
    page = d.new_page()
    lists = ((48, ("Emergenze", ("Numero unico", "112"), ("Guardia medica", "0971 612 700"), ("Centro antiveleni", "06 305 4343"))), (218.2, ("Comune", ("Centralino", "0971 415 111"), ("Vigili", "0971 415 754"), ("Rifiuti", "800 276 541"))),
             (389.2, ("Salute", ("Pronto socc", "0971 612 111"), ("Farmacia", "0971 21 148"), ("Pediatra", "0971 34 902"))))
    for x, (title, *some) in lists:
        page.draw_rect((x, 79, x + 158.3, 94), color=None, fill=(0.99, 0.9, 0.54))
        page.insert_text((x + 4.5, 90), title, fontname="hebo", fontsize=10.5)
        for k, (a, b) in enumerate(some):
            page.insert_text((x, 105 + 12.5 * k), a, fontsize=9.5)
            page.insert_text((x + 158.3 - fitz.get_text_length(b, "hebo", 9.5), 105 + 12.5 * k), b, fontname="hebo", fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "numeri.pdf")
    from engine import export
    import openpyxl
    export.to_xlsx(s, P("numeri.xlsx"))
    got = [list(r) for r in openpyxl.load_workbook(P("numeri.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("elenchi affiancati, ogni nome e ogni numero nella sua colonna", got[1:] == [["Numero unico", 112, "Centralino", "0971 415 111", "Pronto socc", "0971 612 111"], ["Guardia medica", "0971 612 700", "Vigili", "0971 415 754", "Farmacia", "0971 21 148"],
                                                                                ["Centro antiveleni", "06 305 4343", "Rifiuti", "800 276 541", "Pediatra", "0971 34 902"]], got)
    s.translate_into("de", lambda texts, to: [t.replace("Salute", "Gesundheit") for t in texts])
    at = next(w for w in s.doc[0].get_text("words") if w[4] == "Gesundheit")
    ok("il titolo su una striscia resta al suo inizio", abs(at[0] - 393.7) < 1, at)


def t_code_to_scan_and_notes_at_the_foot():
    """The squares of a code to scan are no signs of a list; the line over the notes, under a table as wide as the page, is not a line to write on."""
    d = fitz.open()
    page = d.new_page()
    for k in range(49):
        if k % 3 == 2 or k % 5 == 0:
            page.draw_rect((56 + 6 * (k % 7), 247 + 6 * (k // 7), 62 + 6 * (k % 7), 253 + 6 * (k // 7)), color=None, fill=(0, 0, 0))
    for k, t in enumerate(("Mostra questo codice al ritiro.", "I capi non ritirati entro 60 giorni vengono dati in", "beneficenza.")):
        page.insert_text((105, 262 + 9 * k), t, fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "ricevuta.pdf")
    from engine import export
    import docx
    export.to_docx(s, P("ricevuta.docx"))
    said = " ".join(t.text or "" for t in docx.Document(P("ricevuta.docx")).element.body.iter() if t.tag.endswith("}t"))
    ok("i quadratini di un codice non sono punti elenco", "Mostra questo codice" in said and not set(said) & set("\u25a0\u25aa\u2022"), said)

    d = fitz.open()
    page = d.new_page()
    for y in (300, 317, 368):                       # (a piece for each column, as the browsers draw them)
        for a, b in zip((48, 220, 330, 440), (220, 330, 440, 547.5)):
            page.draw_rect((a, y - 0.4, b, y + 0.4), color=None, fill=(0, 0, 0))
    for k, row in enumerate((("Genere", "1920", "1935", "1950"), ("Sartorie", "14", "11", "5"), ("Alimentari", "9", "12", "17"), ("Altro", "21", "20", "23"))):
        for x, t in zip((58, 230, 340, 450), row):
            page.insert_text((x, 312 + 17 * k), t, fontname="hebo" if not k else "helv", fontsize=11)
    page.draw_line((48, 384), (547.5, 384), width=0.8)
    page.insert_text((48, 396), "1. ASPz, Camera di commercio, bb. 112-140.", fontsize=8.5)
    page.insert_text((48, 408), "2. Lettera di V. Riviello al sindaco, 3 maggio 1946.", fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "botteghe.pdf")
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("la riga sopra le note non e' un campo", not names, names)


def t_bars_on_a_long_line():
    """The bars of a chart that stand on a line much longer than them are a drawing in Word; a sentence that goes on with a date is one."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "I tuoi consumi", fontname="hebo", fontsize=12)
    for k, (high, t) in enumerate(((46, "25"), (52, "28"), (73, "39"), (58, "31"))):
        x = 48 + 43.5 * k
        page.draw_rect((x, 160 - high, x + 33, 160), color=None, fill=(0.22, 0.74, 0.97))
        page.insert_text((x + 12, 169 - high), t, fontsize=8)
        page.insert_text((x + 9, 170), ("I/26", "II/26", "III/26", "I/27")[k], fontsize=8)
    page.draw_line((48, 160), (548, 160), width=0.8)
    page.insert_text((48, 220), "Guasti: chiamare il numero verde a tutte le ore del giorno.", fontsize=10)
    page.insert_text((302, 260), "Chiusura.", fontname="hebo", fontsize=9)
    page.insert_text((347, 260), "Il magazzino resta chiuso sabato, domenica e il", fontsize=9)
    page.insert_text((302, 271), "15 agosto.", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "bolletta.pdf")
    from engine import export
    import docx
    export.to_docx(s, P("bolletta.docx"))
    doc = docx.Document(P("bolletta.docx"))
    ok("le barre di un grafico restano un disegno", len(doc.inline_shapes) == 1 and not any(p.text.strip() == "39" for p in doc.element.body.iter() if hasattr(p, "text") and p.text), len(doc.inline_shapes))
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("una frase che va a capo su una data resta intera", any("domenica e il 15 agosto." in t for t in said), said)


def t_page_of_paragraphs_in_excel():
    """A page of paragraphs with titles in the middle is one column in Excel, not two at random."""
    d = fitz.open()
    page = d.new_page()
    rows = ((275, "STATUTO"), (48, "Art. 1. La costituzione dell'associazione di promozione sociale"), (48, "con sede in Melfi."), (260, "Nome, sede e scopi"),
            (48, "Art. 2. L'associazione, senza fini di lucro, si propone di curare la torre e il giardino"), (48, "e basta."))
    for k, (x, t) in enumerate(rows):
        page.insert_text((x, 60 + 16 * k), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "statuto.pdf")
    from engine import export
    import openpyxl
    export.to_xlsx(s, P("statuto.xlsx"))
    got = [list(r) for r in openpyxl.load_workbook(P("statuto.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("i paragrafi stanno tutti nella prima colonna", [r[0] for r in got] == [t for _, t in rows] and all(len(r) == 1 for r in got), got)


def t_chart_lying_down_and_glossary():
    """The bars of a chart lying down are drawn once in Word, their amounts are one column in Excel; two columns of short paragraphs are read one after the other."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Che mezzo usi di più?", fontname="hebo", fontsize=12)
    for k, (t, v) in enumerate((("Auto", 51.2), ("A piedi", 22.8), ("Autobus", 14.1), ("Bicicletta", 8.7), ("Altro", 3.2))):
        y = 80 + 16 * k
        page.insert_text((152 - fitz.get_text_length(t, "helv", 9), y + 9), t, fontsize=9)
        page.draw_rect((160, y, 160 + v * 4.5, y + 12), color=None, fill=(0.05, 0.58, 0.53))
        page.insert_text((165 + v * 4.5, y + 9), f"{v}%".replace(".", ","), fontsize=9)
    page.insert_text((48, 200), "Le risposte sono state raccolte per telefono.", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "sondaggio.pdf")
    from engine import export
    import docx
    import openpyxl
    export.to_docx(s, P("sondaggio.docx"))
    ok("le barre distese non si raddoppiano in Word", len(docx.Document(P("sondaggio.docx")).element.body.findall(".//{*}drawing")) == 5)
    export.to_xlsx(s, P("sondaggio.xlsx"))
    got = [[c for c in r] for r in openpyxl.load_workbook(P("sondaggio.xlsx")).worksheets[0].iter_rows(values_only=True)]
    at = {next(k for k, c in enumerate(r) if isinstance(c, float)) for r in got if any(isinstance(c, float) for c in r)}
    ok("i valori di un grafico stanno in una colonna", len(at) == 1 and sum(any(isinstance(c, float) for c in r) for r in got) == 5, got)

    d = fitz.open()
    page = d.new_page()
    left = ((83, "A"), (103, "Autolisi"), (116, "Riposo di farina e acqua prima di aggiungere lievito", "e sale. Rende l'impasto elastico."), (147, "B"), (167, "Biga"),
            (180, "Preimpasto asciutto, con poco lievito, che matura", "da 16 a 24 ore."), (210, "Banneton"), (223, "Cestino di giunco in cui la pagnotta lievita e", "prende forma."), (254, "F"),
            (274, "Forza"), (287, "Misura quanto la farina assorbe acqua e trattiene i gas", "suoi: da 90 (biscotti) a oltre 350."))
    right = ((79, "I"), (99, "Idratazione"), (111, "Rapporto tra acqua e farina, in percentuale: 700 g", "d'acqua su un chilo fanno il 70%."), (143, "P"), (162, "Pirlatura"),
             (175, "Movimento che arrotonda e tende la superficie", "dell'impasto."), (206, "Poolish"), (219, "Preimpasto liquido, metà acqua e metà farina.", "Vedi anche: biga."), (249, "Puntata"),
             (261, "Prima lievitazione, con l'impasto intero."))
    for x, side in ((48, left), (307, right)):
        for y, *ls in side:
            for k, t in enumerate(ls):
                page.insert_text((x + (9 if t[-1:] in ".:" or len(ls) > 1 or len(t) > 30 else 0), y + 9 + 12.5 * k), t, fontname="hebo" if len(t) < 13 else "helv", fontsize=14 if len(t) == 1 else 9.3)
    s = Session()
    s.open_bytes(d.tobytes(), "glossario.pdf")
    s.export_text(P("glossario.txt"))
    text = open(P("glossario.txt"), encoding="utf-8").read()
    ok("il piede della prima colonna si legge prima della seconda", text.index("oltre 350") < text.index("Idratazione"), text)
    export.to_docx(s, P("glossario.docx"))
    tables = docx.Document(P("glossario.docx")).tables
    ok("un glossario a due colonne resta a due colonne", len(tables) == 1 and tables[0].cell(0, 0).text.startswith("A\nAutolisi") and "oltre 350" in tables[0].cell(0, 0).text, [c.text[:30] for t in tables for c in t.rows[0].cells])


def t_evenings_at_the_cinema():
    """The date on its colour is read before its film; who made it, small and grey, is not joined to what it is about; the box behind a word is no side of a cell; a line to sign on has the name over it."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Cineforum del giovedì", fontname="hebo", fontsize=16)
    for k, (g, t, who, what) in enumerate((("7", "La stagione dei fichi", "di Leyla Aydin, Turchia 2026", "Due sorelle tornano nel villaggio della nonna."),
                                           ("28", "Il peso dell'acqua", "di Ana Lucia Ferreira, Brasile 2024, 124 min", "La lotta di un quartiere contro la diga."))):
        y = 90 + 60 * k
        page.draw_line((48, y - 6), (547.5, y - 6), color=(0.8, 0.84, 0.88), width=0.75)
        page.draw_rect((48, y, 94, y + 42), color=None, fill=(0.12, 0.23, 0.54))
        page.insert_text((61, y + 17), "OTT", fontsize=10, color=(1, 1, 1))
        page.insert_text((65, y + 35), g, fontname="hebo", fontsize=17, color=(1, 1, 1))
        page.insert_text((105, y + 14), t, fontname="hebo", fontsize=12)
        page.insert_text((105, y + 27), who, fontsize=9, color=(0.33, 0.33, 0.33))
        page.insert_text((105, y + 39.5), what, fontsize=10)
        if not k:
            page.insert_text((105, y + 51), "e trovano la casa abitata da qualcun altro.", fontsize=10)
        page.insert_text((514, y + 14), "€ 6,00", fontname="tibo", fontsize=12)
        page.insert_text((502, y + 27), "ridotto 4,50", fontsize=9)
    page.insert_text((280, 330), "Olena Kovalenko", fontsize=11)
    page.insert_text((280, 368), "______________________", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "cineforum.pdf")
    s.export_text(P("cineforum.txt"))
    text = open(P("cineforum.txt"), encoding="utf-8").read()
    ok("la data si legge prima del suo film", text.index("OTT") < text.index("La stagione") < text.index("28") < text.index("Il peso"), text)
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("autori e trama di un film non si uniscono", not any("min La lotta" in t for t in said) and any("La lotta" in t for t in said), said)
    names = [f["name"] for f in s.detect_fields()["fields"]]
    ok("la riga della firma prende il nome scritto sopra", names == ["Olena Kovalenko"], names)

    d = fitz.open()
    page = d.new_page()
    for y in (160, 177, 194):
        page.draw_line((48, y), (547, y), color=(0.8, 0.84, 0.88), width=0.75)
        for x in (48, 149, 210, 328, 547):
            page.draw_line((x, 160), (x, 194), color=(0.8, 0.84, 0.88), width=0.75)
    page.draw_rect((382.5, 179.2, 438.7, 191.2), color=None, fill=(0.945, 0.96, 0.976))
    for y, row in ((172, ("Parametro", "Tipo", "Obbligatorio", "Descrizione")), (188.5, ("giorno", "data", "si", "Nel formato"))):
        for x, t in zip((54, 155, 216, 334), row):
            page.insert_text((x, y), t, fontsize=9)
    page.insert_text((334 + fitz.get_text_length("Nel formato ", "helv", 9), 188.5), "AAAA-MM-GG", fontname="cour", fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "api.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("il riquadro dietro una parola non divide la cella", any("Nel formato AAAA-MM-GG" in t for t in said), said)


def t_letter_date_and_food_label():
    """The number and the date of a letter, against the margin, move to the left when they get longer; the thick lines of a food label are in Word, its two values two cells in Excel."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((480.5, 55), "Circolare n. 142", fontsize=9.2)
    page.insert_text((480.5, 68), "4 maggio 2027", fontsize=9.2)
    for k in range(4):
        page.insert_text((48, 110 + 14 * k), "Care famiglie, le classi quarte andranno in gita al parco archeologico; ecco le cose da sapere.", fontsize=11)
    wide = max(b[2] for b in page.get_text("blocks"))
    s = Session()
    s.open_bytes(d.tobytes(), "circolare.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "142" in b["text"])
    s.edit_block(0, b["bbox"], "Circolare ministeriale n. 142\n4 maggio 2027")
    rows = [l for q in s.doc[0].get_text("dict")["blocks"] for l in q.get("lines", []) if l["bbox"][1] < 75]
    ok("numero e data di una lettera crescono verso sinistra", len(rows) == 2 and max(l["bbox"][2] for l in rows) < wide + 2 and abs(rows[0]["bbox"][0] - rows[1]["bbox"][0]) < 0.5, [l["bbox"] for l in rows])

    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48, 45, 272, 180), color=(0, 0, 0), width=1.5)
    page.insert_text((56, 64), "Valori nutrizionali", fontname="hebo", fontsize=14)
    for y, high in ((70.5, 5.2), (89.2, 3), (105.8, 0.7), (120, 0.7), (134.2, 0.7), (148.5, 0.7)):
        page.draw_rect((56.2, y, 264.8, y + high), color=None, fill=(0, 0, 0))
    page.insert_text((56, 86), "Porzione: 40 g", fontsize=9)
    page.insert_text((200, 86), "Porzioni: circa 9", fontsize=9)
    for y, name, one, two in ((102, "Grassi", "11 g", "4,4 g"), (117, "Fibre", "9,1 g", "3,6 g"), (131, "Proteine", "12 g", "4,8 g"), (145, "Sale", "0,12 g", "0,05 g")):
        at = 264 - fitz.get_text_length(two, "helv", 9)
        page.insert_text((56, y), name, fontname="hebo", fontsize=9)
        page.insert_text((at - 5.6 - fitz.get_text_length(one, "helv", 9), y), one, fontsize=9)
        page.insert_text((at, y), two, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "etichetta.pdf")
    from engine import layout
    thick = sorted(round(it["width"], 1) for z in [layout.page_items(s, 0)[0]] for it in z if it["kind"] == "rule" and it["width"] > 2)
    ok("le righe spesse di un'etichetta restano", thick == [3.0, 5.2], thick)
    from engine import export
    import openpyxl
    export.to_xlsx(s, P("etichetta.xlsx"))
    got = [[c for c in r if c is not None] for r in openpyxl.load_workbook(P("etichetta.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("due valori vicini sono due celle", ["Sale", "0,12 g", "0,05 g"] in got and ["Grassi", "11 g", "4,4 g"] in got, got)


def t_poem_running_order_and_bank_form():
    """A table with rows of several colours is one; a poem beside its translation stays verse by verse; the circles and the little boxes of a bank form are fields."""
    from engine import export
    import openpyxl
    d = fitz.open()
    page = d.new_page()
    fills = [(0.12, 0.2, 0.35), None, (1, 0.96, 0.75), None, (0.86, 0.92, 1), None, (1, 0.96, 0.75), None]
    said = [("Ora", "Che cosa", "Chi", "Durata"), ("08:00", "Sigla e saluti", "Ngozi", "2'30"), ("08:02", "Musica: Lune", "regia", "3'45"), ("08:06", "Notizie dal quartiere", "Ivo", "8'00"),
            ("08:14", "Pubblicit\u00e0", "regia", "2'00"), ("08:16", "Rubrica del vicino", "Paolina", "4'00"), ("08:20", "Musica: Alba", "regia", "3'10"), ("08:23", "Totale", "tutti", "23'25")]
    for k, (fill, row) in enumerate(zip(fills, said)):
        y = 80 + 20 * k
        for x0, x1, t in zip((48, 120, 340, 440), (120, 340, 440, 548), row):
            if fill:
                page.draw_rect((x0, y, x1, y + 20), color=None, fill=fill)
            page.draw_rect((x0, y + 19.4, x1, y + 20), color=None, fill=(0.8, 0.8, 0.8))
            page.insert_text((x0 + 6, y + 13), t, fontsize=9, color=(1, 1, 1) if not k else (0, 0, 0))
    s = Session()
    s.open_bytes(d.tobytes(), "scaletta.pdf")
    export.to_xlsx(s, P("scaletta.xlsx"))
    got = [[c for c in r if c is not None] for w in openpyxl.load_workbook(P("scaletta.xlsx")).worksheets for r in w.iter_rows(values_only=True)]
    ok("una tabella con righe di pi\u00f9 colori \u00e8 una sola", [r[1] for r in got if len(r) == 4] == [r[1] for r in said], got)

    d = fitz.open()
    page = d.new_page()
    here = ["Il mattino sa di pane", "e la strada si sveglia piano;", "la nonna conta le stelle", "rimaste sulla teglia."]
    there = ["Morning smells of bread", "and the street wakes slowly;", "grandma counts the stars", "left on the baking tray."]
    more = ["Il fuoco parla sottovoce", "con la legna di un anno:", "niente si perde, dice,", "quello che brucia nutre."]
    much = ["The fire speaks in a whisper", "with the wood of a year:", "nothing is lost, it says,", "whatever burns will feed."]
    for x, one, two in ((48, here, more), (322, there, much)):
        for k, t in enumerate(one + two):
            page.insert_text((x, 100 + 15.5 * k + (10 if k > 3 else 0)), t, fontsize=10.5)
    s = Session()
    s.open_bytes(d.tobytes(), "poesia.pdf")
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("i versi restano su righe loro", any("pane\ne la strada" in t for t in texts), texts)
    s.translate_into("de", lambda texts, to: [t.replace("feed", "feed us all") for t in texts])
    left = [round(l["bbox"][0]) for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) if l["bbox"][0] > 200]
    ok("la seconda colonna non si sposta", len(left) == 8 and set(left) == {322}, left)

    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 130), "IBAN", fontsize=8)
    for k in range(27):
        page.draw_rect((48.4 + 14.25 * k, 137, 59.6 + 14.25 * k, 151), color=(0.4, 0.45, 0.55), width=0.75)
    for x, t in ((48.4, "ordinario"), (197, "istantaneo"), (359, "periodico")):
        page.draw_circle((x + 3.4, 197), 3.4, color=(0.3, 0.3, 0.3), width=0.75)
        page.insert_text((x + 11, 200), t, fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "bonifico.pdf")
    fields = [(f["name"], f["kind"]) for f in s.detect_fields()["fields"]]
    ok("i cerchietti e le caselle dell'IBAN sono campi", {("IBAN", "text"), ("ordinario", "checkbox"), ("istantaneo", "checkbox"), ("periodico", "checkbox")} <= set(fields) and len(fields) == 4, fields)


def t_title_grown_past_the_margins():
    """A title that grows wider than the text under it changes nothing in the paragraphs: a line filled in by hand still goes on in the next."""
    d = fitz.open()
    page = d.new_page()
    title = "DICHIARAZIONE DI CONFORMIT\u00c0 DELL'IMPIANTO ALLA REGOLA DELL'ARTE ESEGUITO"
    page.insert_text(((595 - fitz.get_text_length(title, "hebo", 13)) / 2, 57), title, fontname="hebo", fontsize=13)

    def row(y, x, parts):
        for font, t in parts:
            page.insert_text((x, y), t, fontname=font, fontsize=10)
            x += fitz.get_text_length(t, font, 10)
        return x
    end = row(91, 48, [("helv", "Il sottoscritto "), ("hebo", "Nikola Petrovic"), ("helv", " , titolare dell'impresa "), ("hebo", "Petrovic Impianti S.r.l."), ("helv", " con sede in "), ("hebo", "Tito Scalo (PZ)"), ("helv", " , nella via")])
    row(106.8, 52.5, [("hebo", "dell'Industria"), ("helv", " n. "), ("hebo", "14"), ("helv", " , iscritta al registro delle imprese di "), ("hebo", "Potenza"), ("helv", " con il n. "), ("hebo", "PZ-184220")])
    s = Session()
    s.open_bytes(d.tobytes(), "conforme.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("un titolo pi\u00f9 largo del testo non divide i paragrafi", end > 500 and len(said) == 2 and "nella via dell'Industria" in said[1], (end, said))
    out = s.translate_into("de", lambda texts, to: [t.replace("iscritta", "inscritta") for t in texts])
    ok("il paragrafo \u00e8 tradotto", out == (1, 0) and "inscritta" in s.doc[0].get_text(), out)


def t_title_under_two_columns():
    """The title of a table under an article in two columns is read after the article, not in the middle of it."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Quanto pesa uno zaino", fontname="hebo", fontsize=15)
    left = ["Abbiamo pesato gli zaini in dodici scuole", "della provincia, per una settimana intera,", "senza avvisare nessuno: il peso medio va", "oltre gli otto chili."]
    right = ["Alcune scuole hanno messo degli armadietti;", "altre chiedono agli insegnanti di mettersi", "d'accordo, per non portare tutti i volumi", "nello stesso giorno."]
    for x, rows in ((48, left), (310, right)):
        for k, t in enumerate(rows):
            page.insert_text((x, 100 + 14 * k), t, fontsize=10)
    page.insert_text((48, 170), "I pesi per classe", fontname="hebo", fontsize=11.5)
    for k, row in enumerate((("Classe", "Zaini", "Media"), ("Prima", "104", "8,9"), ("Seconda", "110", "8,3"), ("Terza", "98", "7,9"))):
        for x, t in zip((130, 260, 390), row):
            page.insert_text((x, 192 + 18 * k), t, fontsize=10)
        page.draw_line((123, 197 + 18 * k), (473, 197 + 18 * k), color=(0.6, 0.6, 0.6), width=0.75)
    s = Session()
    s.open_bytes(d.tobytes(), "zaino.pdf")
    s.export_text(P("zaino.txt"))
    with open(P("zaino.txt"), encoding="utf-8") as f:
        said = f.read()
    from engine import layout
    items = "\n".join("".join(sp["text"] for l in it["block"]["lines"] for sp in l["spans"]) for it in layout.page_items(s, 0)[0] if it["kind"] == "text")
    for name, t in (("nel testo", said), ("in Word", items)):
        at = [t.find(w) for w in ("Abbiamo pesato", "Alcune scuole", "I pesi per classe")]
        ok("il titolo sotto due colonne viene dopo, " + name, -1 < at[0] < at[1] < at[2], (at, t))


def t_list_with_lines_under():
    """The ingredients of a dish, a dotted line under each, are a line each also when translated; text that fills ruled paper is a paragraph."""
    d = fitz.open()
    page = d.new_page()
    rows = ["1 rotolo di pasta sfoglia", "250 ml di latte intero", "125 g di zucchero", "20 g di farina", "4 tuorli", "1 stecca di cannella", "scorza di mezzo limone"]
    for k in range(len(rows)):
        for n in range(100):
            page.draw_rect((48 + 1.5 * n, 121.5 + 15.7 * k, 48.75 + 1.5 * n, 122.25 + 15.7 * k), color=None, fill=(0.8, 0.8, 0.8))
    page.insert_text((48, 118), rows, fontsize=10.5, lineheight=15.7 / 10.5)
    page.insert_text((230, 118), ["Scaldare il latte con la cannella e la scorza, senza farlo bollire;", "lasciarlo riposare dieci minuti e poi filtrarlo con un colino.", "Cuocere lo zucchero con poca acqua e versarlo a filo nella crema."] * 3, fontsize=10)
    page = d.new_page()
    full = ["Siamo arrivati al rifugio dopo sei ore di cammino", "sotto la pioggia, e il custode ci ha dato subito una", "minestra calda e delle coperte asciutte; la mattina", "dopo il cielo era limpido e si vedeva il mare."]
    for k, t in enumerate(full):
        page.insert_text((48, 400 + 15.7 * k), t, fontsize=10)
        page.draw_line((48, 403.5 + 15.7 * k), (292, 403.5 + 15.7 * k), color=(0.6, 0.6, 0.6), width=0.5)
    s = Session()
    s.open_bytes(d.tobytes(), "ricetta.pdf")
    texts = [b["text"] for n in (0, 1) for b in s.blocks(n)["blocks"]]
    ok("gli ingredienti su righe punteggiate sono una riga ognuno", "\n".join(rows) in texts, texts)
    ok("il testo che riempie un foglio a righe resta un paragrafo", any("cammino sotto la pioggia" in t for t in texts), texts)


def t_table_in_parts_and_true_or_false():
    """The names of the parts of a table, coloured and of fewer cells, do not take away the columns of the other rows, nor is its total left out in Excel; the questions of a test are a line each."""
    from engine import export
    import openpyxl
    d = fitz.open()
    page = d.new_page()
    xs = (48, 112, 298, 425, 498, 547.5)
    said = [("DATA", "VOCE", "GIUSTIFICATIVO", "VALUTA", "EURO"), ("Viaggio", "318,40"), ("12/03", "Volo Bari-Berlino", "biglietto n. 220-4471", "-", "246,00"), ("12/03", "Treno Berlino-Lipsia", "ricevuta DB", "-", "36,20"),
            ("15/03", "Treno Lipsia-Berlino", "ricevuta DB", "-", "36,20"), ("Vitto e alloggio", "401,15"), ("12-15/03", "Hotel Am Ring, 3 notti", "fattura 88/2028", "-", "327,00"), ("13/03", "Cena con il cliente", "scontrino", "-", "74,15"),
            ("Altro", "22,60"), ("14/03", "Stampa di cataloghi", "scontrino", "CHF 21,50", "22,60")]
    for k, row in enumerate(said):
        y = 82 + 20.25 * k
        if len(row) == 2:
            for a, b in ((48, 498), (498, 547.5)):
                page.draw_rect((a, y, b, y + 20.25), color=None, fill=(0.945, 0.96, 0.976))
        for a, b in zip(xs, xs[1:]):
            last = k == len(said) - 1
            page.draw_rect((a, y + (18.75 if last else 19.5), b, y + 20.25), color=None, fill=(0.11, 0.3, 0.85) if last else (0.886, 0.91, 0.94))
    for k, row in enumerate([*said, ("Totale da rimborsare", "742,15")]):
        y, font = 82 + 20.25 * k, "hebo" if len(row) == 2 else "helv"
        for n, t in enumerate(row):
            right = n >= len(row) - 2 and n > 0
            x = 543 if n == len(row) - 1 else 493.5 if n == 3 else xs[n] + 4.5
            page.insert_text((x - fitz.get_text_length(t, font, 9.5) if right and n > 2 or n == len(row) - 1 else x, y + 13.5), t, fontname=font, fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "trasferta.pdf")
    export.to_xlsx(s, P("trasferta.xlsx"))
    got = [list(r) for w in openpyxl.load_workbook(P("trasferta.xlsx")).worksheets for r in w.iter_rows(values_only=True)]
    ok("le righe di sezione non uniscono le colonne", [r[1] for r in got if r[1]][1:] == [r[1] for r in said if len(r) == 5][1:] and all(len(r) == 5 for r in got), got)
    ok("il totale di una tabella \u00e8 in Excel", got[-1][0] == "Totale da rimborsare" and got[-1][-1] == 742.15, got[-1])

    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 80), ["I patrizi potevano sposare i plebei fin dalla fondazione.   V   F", "Le leggi delle XII Tavole furono scritte nel 451-450 a.C.   V   F"], fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "verifica.pdf")
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("le domande vero o falso sono una riga ognuna", "F\nLe leggi" in "\n".join(texts), texts)


def t_members_in_three_columns():
    """The members of a club in three columns, a coloured letter over some of them, are read a column after the other; the letter in a key of an instruction is no box to tick."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Elenco dei soci del gruppo escursionisti, aggiornato ad aprile", fontname="hebo", fontsize=12)
    cols = [["A", "Abate, Rosaria", "Amato, Vito", "B", "Bakare, Tunde"], ["Bochicchio, Ada", "C", "Carbone, Irma", "Costa Lima, Ivo", "D"], ["D'Andrea, Sergio", "Di Lucchio, Pina", "F", "Fernandez, Ines", "Fusco, Donato"]]
    for x, names in zip((48, 218, 389), cols):
        y = 81
        for n in names:
            if len(n) == 1:
                page.draw_rect((x, y, x + 158, y + 16), color=None, fill=(0.2, 0.33, 0.08))
                page.insert_text((x + 5, y + 12.5), n, fontname="hebo", fontsize=12, color=(1, 1, 1))
                y += 20
            else:
                for k, (t, font) in enumerate(((n, "hebo"), ("via Roma " + str(len(n)) + ", Melfi", "helv"), ("347 555 01" + str(10 + len(n)), "helv"))):
                    page.insert_text((x, y + 9 + 10.3 * k), t, fontname=font, fontsize=9)
                y += 36
    page.insert_text((48, 262), "I dati sono riservati ai soci e non vanno dati ad altri.", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "soci.pdf")
    s.export_text(P("soci.txt"))
    with open(P("soci.txt"), encoding="utf-8") as f:
        said = f.read().split("\n")
    names = [n for c in cols for n in c]
    ok("un elenco a tre colonne si legge una colonna alla volta", [t for t in said if t in names] == names, said)

    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 80), ["Contatore matricola 0077-3312", "letture: 418 e poi 487"], fontsize=9.5)
    page.insert_text((300, 80), ["Gradita la conferma entro il 20 maggio", "Yasmine 340 555 0191, Lorenzo 349 555 0128"], fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "righe.pdf")
    texts = "\n".join(b["text"] for b in s.blocks(0)["blocks"])
    page = d.new_page()
    page.insert_text((48, 80), "2. Premere            e poi            finche si accende la spia.", fontsize=10)
    page.insert_text((102, 80), "ON", fontname="cour", fontsize=9)
    page.insert_text((155, 80), "P", fontname="cour", fontsize=9)
    page.draw_rect((98, 71, 116, 83), color=(0.4, 0.4, 0.4), width=0.75, radius=0.2)
    page.draw_rect((152, 71, 163.5, 82.5), color=(0.4, 0.4, 0.4), width=0.75, radius=0.2)
    s = Session()
    s.open_bytes(d.tobytes(), "tasti.pdf")
    fields = s.detect_fields()["fields"]
    page = d.new_page()
    for k, row in enumerate((("Chiave", "Copie", "Note"), ("Portone", "2", "elettronica"), ("Appartamento", "3", "due serrature"), ("Cantina", "1", ""), ("Posta", "2", "una graffiata"))):
        for x, t in zip((60, 220, 380), row):
            if k % 2:
                page.draw_rect((x, 80 + 18 * k, x + 160, 98 + 18 * k), color=None, fill=(0.83, 0.88, 0.94))
            page.draw_rect((x, 80 + 18 * k, x + 160, 98 + 18 * k), color=(0.3, 0.5, 0.8), width=0.75)
            page.insert_text((x + 5, 92.5 + 18 * k), t, fontsize=10)
    page.insert_text((74, 300), "Durata", fontname="hebo", fontsize=10)
    page.insert_text((116, 300), "2 ore e 14 minuti, dalle 7 alle 9", fontsize=10)
    b = d.tobytes()
    s = Session()
    s.open_bytes(b, "chiavi.pdf")
    ok("la sola nota vuota di una tabella non \u00e8 un campo", not [f for f in s.detect_fields()["fields"] if f["page"] == 2 or f["page"] == d.page_count - 1], s.detect_fields()["fields"])
    ok("un tasto con la sua lettera non \u00e8 una casella", not fields, fields)
    ok("le letture e i telefoni sono su righe loro", "3312\nletture" in texts and "maggio\nYasmine" in texts, texts)


def t_ticket_stub_and_near_title():
    """A title a little larger than the quoted words under it is not one sentence with them; the coloured stub of a ticket is read after the ticket."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 220), "Se qualcosa non va", fontname="hebo", fontsize=11)
    page.insert_text((48, 233.5), '"No space left"', fontname="hebo", fontsize=10)
    page.insert_text((160, 233.5), "Il disco nuovo è pieno.", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "nota.pdf")
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    d.new_page().insert_text((48, 118), ["via dei Pescatori 6, Maratea", "389 555 0177", "olu.marchetti@posta.example"], fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "contatti.pdf")
    met = "\n".join(b["text"] for b in s.blocks(1)["blocks"])
    ok("il telefono sotto l'indirizzo resta su una sua riga", "389 555 0177" in met.split("\n"), met)
    ok("un titolo poco più grande non continua sotto", any("Se qualcosa non va" in t.split("\n") for t in texts), texts)

    d = fitz.open()
    page = d.new_page()
    page.draw_rect((350, 46, 547, 158), color=None, fill=(0.94, 0.99, 0.98))
    page.draw_rect((350, 46, 351.5, 158), color=None, fill=(0.06, 0.46, 0.43))
    page.insert_text((58, 64), "Teatro Comunale", fontname="hebo", fontsize=15)
    page.insert_text((58, 79), ["La locandiera", "regia di Ngozi Adeyemi"], fontsize=10)
    ticket = [("DATA", "14 feb 2029", 58, 107), ("ORE", "20:45", 154, 107), ("PREZZO", "24,00", 251, 107), ("SETTORE", "Platea", 58, 134), ("FILA", "G", 154, 134), ("POSTO", "17", 251, 134)]
    for name, value, x, y in ticket:
        page.insert_text((x, y), name, fontsize=7.5)
        page.insert_text((x, y + 12), value, fontname="hebo", fontsize=12)
    page.insert_text((361, 60), ["TAGLIANDO"], fontsize=7.5)
    page.insert_text((361, 71), "G 17", fontname="hebo", fontsize=12)
    page.insert_text((361, 83), ["14 feb 2029, ore 20:45", "Biglietto n. 118"], fontsize=10)
    page.insert_text((361, 118), ["Intero", "Emesso il 2 febbraio"], fontsize=10)
    page.insert_text((48, 190), "Le porte aprono mezz'ora prima e chiudono all'inizio dello spettacolo.", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "biglietto.pdf")
    s.export_text(P("biglietto.txt"))
    with open(P("biglietto.txt"), encoding="utf-8") as f:
        said = f.read().split("\n")
    d = fitz.open()
    page = d.new_page()
    for k, (n, y, lines) in enumerate(((1, 100, ["Mantieni la calma", "Lascia borse e computer."]), (2, 140, ["Esci dalle scale", "Mai dall'ascensore. Segui le frecce verdi fino al cortile; chi è in carrozzina aspetta", "del secondo piano, accanto alla porta B."]))):
        page.insert_text((58, y + 12.5), str(n), fontname="hebo", fontsize=16)
        page.insert_text((100, y + (3 if n == 1 else 0)), lines, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "passi.pdf")
    s.export_text(P("passi.txt"))
    with open(P("passi.txt"), encoding="utf-8") as f:
        steps = f.read().split("\n")
    ok("il numero di un passo prima del suo titolo", -1 < "\n".join(steps).find("\n2") < "\n".join(steps).find("Esci dalle scale"), steps)
    ok("il tagliando si legge dopo il biglietto", "17" in said and "TAGLIANDO" in said and "Intero" in said and said.index("17") < said.index("TAGLIANDO") < said.index("Intero"), said)


def t_accounts_with_coloured_parts():
    """The accounts of a club, a line under each row and some rows on a colour: one table, from its heads to the last row."""
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    cuts = [48, 260.25, 339.75, 417.75, 492, 547.5]
    rows = [("Entrate",), ("Quote dei soci", "1.920,00", "1.830,00", "-90,00", "-4,7"), ("Concerti", "2.400,00", "3.115,50", "+715,50", "+29,8"), ("Contributo", "1.500,00", "1.500,00", "0,00", "0,0"),
            ("Totale entrate", "5.820,00", "6.445,50", "+625,50", "+10,7"), ("Uscite",), ("Maestro", "2.700,00", "2.700,00", "0,00", "0,0"), ("Strumenti", "900,00", "1.284,20", "+384,20", "+42,7"),
            ("Affitto", "1.200,00", "1.200,00", "0,00", "0,0"), ("Totale uscite", "4.800,00", "5.184,20", "+384,20", "+8,0"), ("Avanzo", "1.020,00", "1.261,30", "+241,30", "+23,7")]
    blue, gray = (0.878, 0.906, 1), (0.796, 0.835, 0.882)
    page.insert_text((48, 60), "Rendiconto di cassa", fontname="hebo", fontsize=15)
    top = 97.5
    for k, row in enumerate(rows):
        y = top + 18.75 * k
        if len(row) == 1:
            page.draw_rect((48, y, 547.5, y + 18.75 + 0.75 * (not k)), color=None, fill=blue)
        elif k in (4, 9, 10):
            for a, b in zip(cuts, cuts[1:]):
                page.draw_rect((a, y, b, y + 18.75), color=None, fill=blue)
    for k in range(len(rows) + 1):
        y = top + 18.75 * k
        for a, b in zip(cuts, cuts[1:]):
            page.draw_rect((a, y - 0.75, b, y + (0.75 if not k else 0)), color=None, fill=gray if k else (0.12, 0.23, 0.54))
    for y, row in [(top - 6, ("Voce", "Previsto", "Reale", "Scarto", "%")), *((top + 18.75 * k + 12.5, row) for k, row in enumerate(rows))]:
        for n, t in enumerate(row):
            page.insert_text((53 if not n else cuts[n + 1] - 5 - fitz.get_text_length(t, "helv", 9.5), y), t, fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "cassa.pdf")
    from openpyxl import load_workbook

    from engine import export
    export.to_xlsx(s, P("cassa.xlsx"))
    said = [str(c) for w in load_workbook(P("cassa.xlsx")) for r in w.iter_rows(values_only=True) for c in r if c is not None]
    ok("il rendiconto con le parti colorate è una tabella sola", len(s.tables(0)) == 1 and all(t in said for t in ("Voce", "Entrate", "Concerti", "Affitto", "Avanzo")), said)


def t_excel_keeps_the_rows_near_a_table():
    """The total of a stock, two sums under two of the columns, is under the last line of the table: Excel has it too. A sentence near the table is not a row of it."""
    d = fitz.open()
    page = d.new_page()
    cuts = [48, 110, 250, 330, 430, 540]
    rows = [("CODICE", "ARTICOLO", "POSTO", "GIACENZA", "VALORE"), ("FR-12", "Filtro olio", "A-03", "148", "621,60"), ("FR-45", "Pastiglie freno", "A-04", "12", "226,80"), ("EL-20", "Batteria", "B-01", "9", "549,00")]
    for k in range(5):
        page.draw_line((48, 100 + 20 * k), (540, 100 + 20 * k))
    for x in cuts:
        page.draw_line((x, 100), (x, 180))
    put = lambda y, row: [page.insert_text((cuts[n] + 4 if n < 3 else cuts[n + 1] - 4 - fitz.get_text_length(t, "helv", 9), y), t, fontsize=9) for n, t in enumerate(row) if t]       # noqa: E731
    for k, row in enumerate(rows):
        put(114 + 20 * k, row)
    put(194, ("Totale (3 articoli)", "", "", "169", "1.397,40"))
    page.insert_text((52, 212), "Contati il 30 novembre da 2 persone, prima della chiusura delle ore 18.", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "scorte.pdf")
    from openpyxl import load_workbook

    from engine import export
    export.to_xlsx(s, P("scorte.xlsx"))
    said = [list(r) for r in load_workbook(P("scorte.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("Excel: il totale sotto l'ultima linea", said[-1] == ["Totale (3 articoli)", None, None, 169, 1397.4] and len(said) == 5, said)


def t_small_circles_in_a_table():
    """The small circles to choose from, in the columns of a table, are kept in Word and Excel and are fields; the answers on a row are one text, without the question over them."""
    d = fitz.open()
    page = d.new_page()
    ring = lambda x, y, r: page.draw_circle((x, y), r, color=(0.2, 0.2, 0.2), width=0.75)          # noqa: E731
    page.insert_text((48, 91), "1. Quante volte alla settimana tuo figlio mangia in mensa?", fontname="hebo", fontsize=10)
    for x, t in ((48, "mai"), (92.5, "1 o 2"), (143.5, "3 o 4"), (194.5, "tutti i giorni")):
        ring(x + 4, 101, 3.75)
        page.insert_text((x + 12, 104.5), t, fontsize=10)
    page.insert_text((48, 124), "2. Quanto sei d'accordo?", fontname="hebo", fontsize=10)
    cuts = [48, 237.75, 331.5, 384, 491.25, 547.5]
    for a, b, t in zip(cuts[1:], cuts[2:], ("Per niente", "Poco", "Abbastanza", "Molto")):
        page.insert_text(((a + b - fitz.get_text_length(t, "hebo", 11)) / 2, 142), t, fontname="hebo", fontsize=11)
    for k, t in enumerate(("Il cibo è buono", "Le porzioni bastano", "Il menu cambia spesso", "")):
        y = 148.5 + 20.25 * k
        for a, b in zip(cuts, cuts[1:]):
            page.draw_rect((a, y, b, y + 0.75), color=None, fill=(0.87, 0.87, 0.87))
            if t and a > 48:
                ring((a + b) / 2, y + 10.5, 3.05)
        page.insert_text((51, y + 14), t, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "mensa.pdf")
    from openpyxl import load_workbook

    from engine import export
    export.to_xlsx(s, P("mensa.xlsx"))
    said = [list(r) for r in load_workbook(P("mensa.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("i cerchietti piccoli di una tabella restano", ["Il cibo è buono", *"○○○○"] in said and len(s.detect_fields()["fields"]) == 16, said)
    texts = [b["text"].split("\n") for b in s.blocks(0)["blocks"]]
    ok("le risposte di una riga stanno insieme", ["mai", "1 o 2", "3 o 4", "tutti i giorni"] in texts, texts)


def t_reading_order_of_a_menu_and_a_curriculum():
    """A menu that goes on over three columns, the years on the left of a curriculum, a notice at the right of a table: each is read in its order."""
    def read(d, name):
        s = Session()
        s.open_bytes(d.tobytes(), name + ".pdf")
        s.export_text(P(name + ".txt"))
        with open(P(name + ".txt"), encoding="utf-8") as f:
            return f.read()

    def follow(said, words):
        at = [said.find(w) for w in words]
        return -1 not in at and at == sorted(at)
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 58), "Osteria del Ponte", fontname="hebo", fontsize=15)
    cols = [(48, [(76, ["ANTIPASTI"]), (91, ["Crostini al cardoncello 7", "pane di Matera, funghi"]), (119, ["Baccalà mantecato 9", "con peperone crusco"]), (146, ["PRIMI"])]),
            (218, [(76, ["Strascinati alla mollica 11", "acciughe, mollica tostata", "cacioricotta"]), (115, ["Zuppa di cicerchie 10", "sedano, olio nuovo"]), (141, ["SECONDI"])]),
            (389, [(76, ["Agnello alla contadina 16", "patate, lampascioni"]), (104, ["Melanzane ripiene 12", "senza carne"]), (131, ["DOLCI"]), (146, ["Torta di noci 6", "della nonna"])])]
    for x, parts in cols:
        for y, lines in parts:
            page.insert_text((x, y), lines, fontname="hebo", fontsize=9)
    page.insert_text((48, 180), "Coperto 2 euro. Il pane è fatto in casa ogni mattina, con farina di grano duro.", fontsize=9)
    said = read(d, "osteria")
    ok("un menu su tre colonne si legge in ordine", follow(said, ["ANTIPASTI", "Crostini", "Baccal", "PRIMI", "Strascinati", "Zuppa", "SECONDI", "Agnello", "Melanzane", "DOLCI", "Torta", "Coperto"]), said)

    d = fitz.open()
    page = d.new_page()
    right = lambda y, t: page.insert_text((160 - fitz.get_text_length(t, "helv", 9), y), t, fontsize=9)         # noqa: E731
    for y, year, lines in ((50, "Curriculum", ["Serena Glionna", "via Appia 71, 85100 Potenza, serena@example.it", "Nata il 14/02/1994"]), (98, "ESPERIENZA", []),
                           (118, "2021 - oggi", ["Tecnica di laboratorio, Istituto Zooprofilattico di Foggia", "Analisi microbiologiche su alimenti e mangimi", "Gestione dei campioni e dei registri di qualità"]),
                           (171, "2019 - 2021", ["Tirocinante", "ARPAB, Potenza", "Campionamento delle acque superficiali e relazione mensile."]), (210, "ISTRUZIONE", []),
                           (230, "2016 - 2019", ["Laurea magistrale in Biotecnologie, 110/110 e lode", "Università degli Studi della Basilicata"]), (258, "COMPETENZE", []), (278, "Lingua madre", ["Italiano"])):
        right(y, year)
        page.insert_text((185, y), lines, fontsize=9)
    said = read(d, "europeo")
    ok("gli anni di un curriculum restano con il loro lavoro", follow(said, ["Serena", "ESPERIENZA", "2021 - oggi", "Tecnica", "Gestione", "2019 - 2021", "Tirocinante", "Campionamento", "ISTRUZIONE", "2016 - 2019", "Laurea", "COMPETENZE"]), said)

    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 58), "Energia Chiara Casa", fontname="hebo", fontsize=14)
    page.draw_rect((384, 78, 547, 215), color=None, fill=(1, 0.95, 0.88))
    page.draw_rect((48, 85, 372, 104), color=None, fill=(1, 0.85, 0.7))
    for y, row in ((97, ("Voce", "Valore", "Durata")), (116, ("Prezzo energia", "0,1180 €/kWh", "12 mesi")), (135, ("Quota fissa", "96,00 €/anno", "12 mesi")), (153, ("Sconto digitale", "-12,00 €/anno", "sempre"))):
        for x, t in zip((52, 220, 315), row):
            page.insert_text((x, y), t.replace("€", "EUR"), fontsize=9)
    page.insert_text((394, 103), ["Il tuo risparmio", "118 euro", "rispetto alla tutela"], fontsize=9)
    page.insert_text((394, 172), ["Nessun deposito", "Recesso gratuito"], fontsize=9)
    page.insert_text((48, 178), ["Spesa annua stimata", "1.500 kWh: 512 euro"], fontsize=9)
    page.insert_text((48, 240), "Il prezzo resta fermo per dodici mesi, poi cambia con il mercato ogni tre mesi.", fontsize=9)
    said = read(d, "offerta")
    ok("l'avviso accanto a una tabella dopo le sue righe", follow(said, ["Voce", "Prezzo", "Quota", "Sconto", "Il tuo risparmio", "Recesso", "Il prezzo resta"]), said)


def t_name_of_a_part_with_a_space_on_the_side():
    """The programme of a trip: the day over its hours is one cell, also where a space of it falls on the side of a column."""
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    left, mid, right, high, yellow, gray = 48.4, 100.9, 547.2, 19.25, (0.992, 0.902, 0.541), (0.6, 0.6, 0.6)
    rows = [("Venerdì 4 maggio - Trani",), ("8:00", "Partenza da piazza Matteotti"), ("10:30", "Visita della cattedrale"), ("Sabato 5 maggio - Alberobello",),
            ("9:30", "Passeggiata tra i trulli"), ("12:30", "Pranzo in masseria"), ("Domenica 6 maggio - Ostuni",), ("17:00", "Rientro")]
    for k, row in enumerate(rows):
        y = 66.5 + high * k
        if len(row) == 1:
            for a, b in ((left, right),) if k else ((left, mid - 0.05), (mid, right)):
                page.draw_rect((a, y, b, y + high), color=None, fill=yellow)
        else:
            page.draw_line((mid, y), (mid, y + high), color=gray, width=0.75)
        page.draw_line((left, y), (right, y), color=gray, width=0.75)
    low = 66.5 + high * len(rows)
    page.draw_line((left, low), (right, low), color=gray, width=0.75)
    for x in (left, right):
        page.draw_line((x, 66.5), (x, low), color=gray, width=0.75)
    first = mid - 0.4 - fitz.get_text_length("Venerdì", "hebo", 10.5)        # (its space is where the columns meet)
    for k, row in enumerate(rows):
        for x, t in zip((first if len(row) == 1 else 53, 105.5), row):
            page.insert_text((x, 66.5 + high * k + 13), t, fontname="hebo" if len(row) == 1 else "helv", fontsize=10.5)
    s = Session()
    s.open_bytes(d.tobytes(), "gita.pdf")
    from openpyxl import load_workbook

    from engine import export
    export.to_xlsx(s, P("gita.xlsx"))
    said = [[str(c) for c in r if c is not None] for w in load_workbook(P("gita.xlsx")) for r in w.iter_rows(values_only=True)]
    ok("il giorno sopra le sue ore resta in una cella", [r[0] for r in said if len(r) == 1] == [r[0] for r in rows if len(r) == 1], said)


def t_total_over_two_boxes_and_long_item():
    """The total of a table is read before the two boxes under it, and an item of a list that stands in the middle
    of it by chance stays under the others when its text grows."""
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    for y, row in ((100, ("Massetto alleggerito", "84 m2", "1.890,00")), (120, ("Gres porcellanato, posa compresa", "84 m2", "4.032,00")), (140, ("", "Totale senza IVA", "5.922,00"))):
        for x, t in zip((52, 380, 503), row):
            page.insert_text((x, y), t, fontname="hebo" if y == 140 else "helv", fontsize=10)
    for x, name, more in ((55, "Pagamento", ("30% all'ordine, 40% a metà lavori,", "saldo alla consegna", "con bonifico.")), (310, "Tempi", ("Inizio entro 20 giorni dalla firma;", "durata 5 settimane", "salvo pioggia."))):
        for k, t in enumerate((name, *more)):
            page.insert_text((x, 170 + 11 * k), t, fontname="helv" if k else "hebo", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "preventivo.pdf")
    s.export_text(P("preventivo.txt"))
    said = open(P("preventivo.txt"), encoding="utf-8").read()
    ok("il totale si legge prima dei riquadri sotto", 0 < said.find("Totale") < said.find("Pagamento") < said.find("bonifico") < said.find("Tempi"), said)
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    for k, (x, t) in enumerate(((66.3, "1. Aprire il sito e scegliere i certificati."), (66.3, "2. Scegliere il tipo di certificato:"), (108, "residenza"), (108, "stato di famiglia"),
                                (108, "nascita, matrimonio o morte"), (66.3, "3. Controllare i dati e premere Invia richiesta."))):
        page.insert_text((x, 200 + 15 * k), t, fontsize=10.5)
        if x > 100:
            page.draw_circle((99, 196.5 + 15 * k), 1.6, color=(0, 0, 0), width=0.7)
    s = Session()
    s.open_bytes(d.tobytes(), "guida.pdf")
    s.translate_into("de", lambda texts, to: [t.replace("nascita, matrimonio o", "Geburt, Eheschließung oder") for t in texts])
    at = [q["origin"][0] for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for q in l["spans"] if q["text"].startswith("Geburt")]
    ok("la voce lunga di un elenco resta sotto le altre", at and abs(at[0] - 108) < 1, at)


def t_side_strip_prices_and_blanks():
    """The coloured strip down the side of a curriculum is read by itself, the prices at the right of some cards keep
    their size when translated, and the lines to write on stay in Word after the words that ask for them."""
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    page.draw_rect((48, 45, 175.5, 258), color=None, fill=(0.12, 0.16, 0.23))
    for y, lines in ((63, ("Contatti", "via Mazzini 14, Matera", "347 000 5521", "samira@example.it")), (118, ("Lingue", "Italiano: madrelingua", "Arabo: ottimo", "Inglese: buono")),
                     (172, ("Strumenti", "AutoCAD, Revit", "QGIS", "Pacchetto Office")), (227, ("Patente", "B, automunita"))):
        for k, t in enumerate(lines):
            page.insert_text((57, y + 11 * k), t, fontname="helv" if k else "hebo", fontsize=9, color=(1, 1, 1))
    for y, t, size in ((62, "Samira Di Lucca", 18), (74, "Geometra, 9 anni di esperienza", 9), (96, "Esperienza", 11.5), (111, "Studio Tecnico Andriulli, Matera", 9), (124, "rilievi e pratiche catastali per 140 immobili", 9),
                       (135, "contabilità di tre cantieri pubblici", 9), (151, "Edilscavi Bradano, Irsina", 9), (164, "assistente di cantiere", 9), (175, "rapporti con i fornitori", 9),
                       (194, "Studi", 11.5), (209, "Diploma di geometra", 9), (220, "Votazione 94/100; progetto sul recupero dei Sassi.", 9), (238.5, "Altro", 11.5), (253, "Corso sulla sicurezza di 120 ore.", 9)):
        page.insert_text((200 if t[:2] in ("ri", "co", "as", "ra") else 188, y), t, fontname="hebo" if size > 10 else "helv", fontsize=size)
    for y, t in ((111, "2023 - oggi"), (151, "2019 - 2023"), (209, "2018")):
        page.insert_text((547 - fitz.get_text_length(t, "helv", 9), y), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "curriculum.pdf")
    s.export_text(P("curriculum.txt"))
    said = open(P("curriculum.txt"), encoding="utf-8").read()
    ok("la colonna colorata di un curriculum si legge da sola", 0 < said.find("Contatti") < said.find("Lingue") < said.find("automunita") < said.find("Samira Di Lucca") < said.find("Esperienza") < said.find("Altro"), said)
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    for k, (name, lines, price) in enumerate((("Fotografia", ("Mercoledì, 20:30", "10 incontri dal 7 marzo", "Serve una macchina digitale."), "\u20ac 120"), ("Scacchi", ("Venerdì, 17:00", "Tutto l'anno", "Dai 7 anni in su."), "gratis"),
                                              ("Cucito", ("Giovedì, 16:00", "6 incontri dall'8 marzo", "Macchine a disposizione."), "\u20ac 80"))):
        x = 48 + 169 * k
        page.draw_rect((x, 149, x + 161, 220), color=(0.8, 0.84, 0.88), width=0.75)
        font = fitz.Font("hebo")
        w = fitz.TextWriter(page.rect)
        w.append((x + 153 - font.text_length(price, 10), 211), price, font=font, fontsize=10)
        w.write_text(page)
        page.insert_text((x + 8, 166), name, fontname="hebo", fontsize=11)
        for n, t in enumerate(lines):
            page.insert_text((x + 8, 177 + 11.25 * n), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "corsi.pdf")
    longer = {"Fotografia": "Fotografieren", "10 incontri dal": "10 Kurstreffen ab dem", "gratis": "kostenlos"}

    def german(texts, to):
        for a, b in longer.items():
            texts = [t.replace(a, b) for t in texts]
        return texts
    s.translate_into("de", german)
    sizes = {q["text"].strip(): (round(q["size"], 1), round(q["bbox"][2])) for b in s.doc[0].get_text("dict")["blocks"] for l in b.get("lines", []) for q in l["spans"]}
    ok("i prezzi nei riquadri restano grandi e a destra", sizes.get("\u20ac 120") == (10, 201) and sizes.get("kostenlos", (0, 0))[0] == 10 and abs(sizes["kostenlos"][1] - 370) < 2, sizes)
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    for y, t in ((154, "[ ] nessuna richiesta particolare"), (168, "[ ] senza carne di maiale"), (182, "[ ] allergia (allegare il certificato): "), (290, "Data ")):
        page.insert_text((56, y), t, fontsize=10)
    page.insert_text((140, 290), "\xa0\xa0\xa0\xa0Firma del genitore ", fontsize=10)
    end = 56 + fitz.get_text_length("[ ] allergia (allegare il certificato):", "helv", 10)
    sign = page.search_for("genitore")[0].x1 + 3
    for x0, x1, y in ((end - 0.8, end + 130, 184.5), (81, 139, 292.5), (sign, sign + 140, 292.5)):
        page.draw_rect((x0, y, x1, y + 0.75), color=None, fill=(0, 0, 0))
    s = Session()
    s.open_bytes(d.tobytes(), "mensa.pdf")
    from docx import Document

    from engine import export
    export.to_docx(s, P("mensa.docx"))
    said = "\n".join(p.text for p in Document(P("mensa.docx")).paragraphs)
    ok("le righe da compilare restano in Word", "certificato): ___" in said.replace("\t", " ") and "genitore ___" in said.replace("\t", " "), said)


def t_menu_with_lines_under_the_names():
    """A menu in two columns, a line under the name of each part: one column after the other. So are two names on a row,
    each over what it says."""
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    page.insert_text((48, 60), "Trattoria del Porto", fontname="hebo", fontsize=16)
    red = (0.5, 0.11, 0.11)
    for x, w, parts in ((48, 243, ((112, "Antipasti", (("Cruschi e caciocavallo", "7,00"), ("Alici marinate", "8,50"))), (164, "Primi", (("Cavatelli con cime di rapa", "10,00"), ("Lagane e ceci", "9,00"))))),
                        (303, 243, ((112, "Secondi", (("Baccala alla lucana", "15,00"), ("Agnello al forno", "16,50"))), (158, "Contorni", (("Cicoria ripassata", "5,00"),)), (191, "Dolci", (("Crostata di fichi", "5,50"), ("Sorbetto al limone", "4,00")))))):
        for y, name, rows in parts:
            page.insert_text((x, y), name, fontname="hebo", fontsize=11, color=red)
            page.draw_rect((x, y + 5, x + w, y + 5.75), color=None, fill=red)
            for k, (dish, price) in enumerate(rows):
                page.insert_text((x, y + 17 + 13 * k), dish, fontsize=9)
                page.insert_text((x + w - fitz.get_text_length(price, "hebo", 9), y + 17 + 13 * k), price, fontname="hebo", fontsize=9)
    page.insert_text((48, 260), "Coperto 2,00 euro. Per gli allergeni chiedere al personale il registro, che si trova sempre alla cassa del locale.", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "menu.pdf")
    s.export_text(P("menu.txt"))
    said = open(P("menu.txt"), encoding="utf-8").read()
    at = [said.find(t) for t in ("Trattoria", "Antipasti", "Alici", "Primi", "Lagane", "Secondi", "Contorni", "Dolci", "Sorbetto", "Coperto")]
    ok("il menu con una riga sotto ogni nome si legge a colonne", min(at) >= 0 and at == sorted(at), said)
    d = fitz.open()
    page = d.new_page(width=594.96, height=841.92)
    page.insert_text((48, 60), "Casa in vendita a Maratea", fontname="hebo", fontsize=16)
    for x, name, lines in ((48, "Descrizione", ("Trilocale al secondo piano, con", "vista sul mare e due balconi.")), (310, "Dotazioni", ("Riscaldamento autonomo, cantina", "e posto auto coperto."))):
        page.insert_text((x, 110), name, fontname="hebo", fontsize=11)
        for k, t in enumerate(lines):
            page.insert_text((x, 126 + 12 * k), t, fontsize=9.5)
    s = Session()
    s.open_bytes(d.tobytes(), "casa.pdf")
    s.export_text(P("casa.txt"))
    said = open(P("casa.txt"), encoding="utf-8").read()
    at = [said.find(t) for t in ("Casa", "Descrizione", "Trilocale", "Dotazioni", "Riscaldamento")]
    ok("due titoli affiancati, ognuno col suo testo", min(at) >= 0 and at == sorted(at), said)


def t_who_signs_beside_another():
    """Two who sign, side by side, each centred under the office: one of them in one text, the other in two."""
    from engine import looks
    d = fitz.open()
    page = d.new_page()
    page.insert_text((62, 100), "La riunione finisce alle 20:40. Letto e approvato.", fontsize=10.5)
    for x, office, name in ((175, "La presidente", "Tiziana Ielpo"), (410, "Il segretario", "Omar Bruno")):
        for y, t in ((125, office), (138.9, name)):
            page.insert_text((x - fitz.get_text_length(t, "helv", 10.5) / 2, y), t, fontsize=10.5)
    real = looks.page_text(page).splitlines()
    class Apart:
        """The page as it is when its maker writes the first of the two in two texts."""
        def __getattr__(self, name):
            return getattr(page, name)
        def get_text(self, kind="text", **how):
            found = page.get_text(kind, **how)
            if kind == "dict":
                blocks = []
                for b in found["blocks"]:
                    two = len(b.get("lines", [])) == 2 and b["bbox"][0] < 200
                    blocks += [{**b, "lines": [l], "bbox": l["bbox"]} for l in b["lines"]] if two else [b]
                found["blocks"] = blocks
            return found
    said = looks.page_text(Apart()).splitlines()
    ok("chi firma accanto a un altro resta sotto la sua carica", said[1:] == ["La presidente", "Tiziana Ielpo", "Il segretario", "Omar Bruno"], (said, real))


def t_notice_beside_a_centred_head():
    """A notice at the right of a table whose first column has a name in its middle: after the rows of the table."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Acquedotto Valdagri", fontname="hebo", fontsize=14)
    rows = (("Voce", "m3", "Euro"), ("Fascia agevolata", "18", "7,42"), ("Fascia base", "24", "21,50"), ("Fognatura", "42", "8,02"), ("Depurazione", "42", "19,91"))
    for k, row in enumerate(rows):
        for x0, x1, t in zip((48, 250, 310), (250, 310, 372), row):
            page.draw_rect((x0, 176 + 19 * k, x1, 195 + 19 * k), color=(0.6, 0.6, 0.7), fill=None if k else (0.88, 0.95, 1), width=0.75)
            wide = fitz.get_text_length(t, "helv", 9)
            page.insert_text(((x0 + x1 - wide) / 2 if not k else x0 + 4 if x0 == 48 else x1 - 4 - wide, 189 + 19 * k), t, fontsize=9)
    page.draw_rect((385, 176, 548, 271), color=None, fill=(0.95, 0.96, 0.98))
    for y, t, size in ((190, "Da pagare entro", 9), (206, "30 aprile 2029", 15), (230, "Numero verde guasti", 9), (241, "800 555 010", 9)):
        page.insert_text((391, y), t, fontsize=size)
    page.insert_text((48, 300), "Hai consumato 467 litri al giorno.", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "bolletta.pdf")
    s.export_text(P("bolletta.txt"))
    said = open(P("bolletta.txt"), encoding="utf-8").read()
    at = [said.find(t) for t in ("Voce", "Fascia agevolata", "Depurazione", "Da pagare", "800 555", "Hai consumato")]
    ok("un riquadro a destra di una tabella si legge dopo le sue righe", min(at) >= 0 and at == sorted(at), said)


def t_short_blanks_on_a_row():
    """"residente in via ______ n. __ tel. ____" in Word: each blank after its word, on one row."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Richiesta di certificato", fontname="hebo", fontsize=14)
    for x, t in ((48, "residente in via"), (293, "n."), (337, "tel.")):
        page.insert_text((x, 128), t, fontsize=10)
    for x0, x1 in ((117.75, 290.25), (304.5, 334.5), (353.25, 435.75)):
        page.draw_rect((x0, 127.5, x1, 128.25), color=None, fill=(0, 0, 0))
    page.insert_text((48, 160), "Allega copia del documento.", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "modulo.pdf")
    from engine import export
    export.to_docx(s, P("modulo_blanks.docx"))
    from docx import Document
    said = [p.text for p in Document(P("modulo_blanks.docx")).paragraphs]
    row = next((t for t in said if "residente" in t), "")
    ok("le righe da riempire stanno dopo la loro parola anche in Word", re.fullmatch(r"residente in via\s*_+\s*n\.\s*_+\s*tel\.\s*_+\s*", row) is not None, said)


def t_points_of_a_question():
    """A question, its points at the end of the row and three circles to choose from; and four evenings in rows and columns."""
    from docx import Document
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 58), "Verifica di scienze", fontname="hebo", fontsize=14)
    for y, ask, answers in ((93, "1. Dove avviene la fotosintesi?", ("nelle radici", "nelle foglie", "nel fusto")), (146, "2. Quale gas danno le piante?", ("ossigeno", "azoto", "elio"))):
        page.insert_text((523, y - 1.5), "punti 1", fontsize=8)
        page.insert_text((48, y), ask, fontname="hebo", fontsize=10)
        for k, t in enumerate(answers):
            page.draw_circle((63.4, y + 9.6 + 11 * k), 3.3, color=(0.2, 0.2, 0.2), width=0.75)
            page.insert_text((71.4, y + 13.2 + 11 * k), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "verifica.pdf")
    s.export_text(P("verifica_punti.txt"))
    said = open(P("verifica_punti.txt"), encoding="utf-8").read()
    ok("i punti di una domanda si leggono accanto a lei", "fotosintesi?\tpunti 1\n○ nelle radici\n○ nelle foglie" in said and "piante?\tpunti 1\n○ ossigeno" in said, said)
    export.to_docx(s, P("verifica_punti.docx"))
    row = next((p for p in Document(P("verifica_punti.docx")).paragraphs if "fotosintesi" in p.text), None)
    ok("e in Word restano sulla sua riga", row is not None and "punti 1" in row.text and (row.paragraph_format.left_indent or 0) < 60 * 12700, row and (row.text, row.paragraph_format.left_indent))
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 58), "Cinema sotto le stelle", fontname="hebo", fontsize=14)
    for x, y, day, about in ((48, 87, "3 luglio - La bicicletta blu", "Un postino di montagna perde la vista e insegna la strada a"), (306, 87, "10 luglio - Terra battuta", "Tre fratelli si dividono un campo e una partita a tennis lunga"),
                             (48, 140, "17 luglio - Notte in farmacia", "Commedia. In una sola notte passano dal bancone un ladro,"), (306, 140, "24 luglio - Il sale", "Documentario sulle ultime saline a mano del Mediterraneo.")):
        page.insert_text((x, y), day, fontname="hebo", fontsize=10.5)
        page.insert_text((x, y + 13), about, fontsize=9)
        page.insert_text((x, y + 23), "una bambina che ancora non lo conosce.", fontsize=9)
    page.insert_text((48, 200), "Biglietto 5 euro, ridotto 3", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "cinema.pdf")
    s.export_text(P("cinema_giorni.txt"))
    said = open(P("cinema_giorni.txt"), encoding="utf-8").read()
    at = [said.find(t) for t in ("3 luglio", "postino", "10 luglio", "fratelli", "17 luglio", "ladro", "24 luglio", "saline")]
    ok("le serate di un programma si leggono un giorno dopo l'altro", min(at) >= 0 and at == sorted(at), said)


def t_code_cut_in_a_cell():
    """A code cut after its hyphen in a narrow cell ("88-" and "410)"), and a longer word at the end of a table."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Registro degli interventi", fontname="hebo", fontsize=14)
    xs = (48, 120, 280, 346, 420, 547)
    rows = ((("Data",), ("Guasto",), ("Pezzi",), ("Tecnico",), ("Esito",)), (("04/02/2029",), ("Porta che si riapre",), ("nessuno",), ("P. Kowalska",), ("a posto",)),
            (("19/02/2029",), ("Cabina ferma tra", "il piano 1 e il 2"), ("rele K3", "(codice 88-", "410)"), ("D. Sileo",), ("a posto",)), (("02/03/2029",), ("Rumore in salita",), ("grasso",), ("D. Sileo",), ("a posto",)))
    y = 80
    for row in rows:
        high = 8 + 12 * max(map(len, row))
        for x0, x1, lines in zip(xs, xs[1:], row):
            page.draw_rect((x0, y, x1, y + high), color=(0.5, 0.5, 0.6), width=0.75)
            for k, t in enumerate(lines):
                page.insert_text((x0 + 4, y + 13 + 12 * k), t, fontsize=10)
        y += high
    s = Session()
    s.open_bytes(d.tobytes(), "registro.pdf")
    s.export_text(P("registro_codice.txt"))
    said = open(P("registro_codice.txt"), encoding="utf-8").read()
    ok("un codice diviso dopo il trattino resta intero nel testo", "(codice 88-410)" in said, said)
    text = next((b["text"] for b in s.blocks(0)["blocks"] if "88-" in b["text"]), "")
    ok("e quando lo si modifica", "88-410" in text, text)


def t_profit_alone_in_excel():
    """The accounts of a year and, further down between two lines of its own, the profit: Excel has it too."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page()
    cuts = [48, 300, 370, 440, 547]
    rows = (("Costi", "2028", "2027", "Variazione"), ("Materie prime", "148,3", "131,7", "+12,6%"), ("Personale", "231,0", "226,4", "+2,0%"), ("Totale costi", "379,3", "358,1", "+5,9%"))
    for k in range(5):
        page.draw_line((48, 100 + 20 * k), (547, 100 + 20 * k))
    for x in cuts:
        page.draw_line((x, 100), (x, 180))

    def put(y, row):
        for n, t in enumerate(row):
            page.insert_text((cuts[n] + 4 if not n else cuts[n + 1] - 4 - fitz.get_text_length(t, "helv", 9), y), t, fontsize=9)
    for k, row in enumerate(rows):
        put(114 + 20 * k, row)
    page.insert_text((48, 222), "Risultato", fontname="hebo", fontsize=11)
    page.draw_line((48, 230), (547, 230))
    put(243, ("Utile prima delle imposte", "34,9", "26,4", "+32,2%"))
    page.draw_line((48, 249), (547, 249))
    page.insert_text((48, 270), "Importi in migliaia di euro, approvati il 30 aprile.", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "conto.pdf")
    export.to_xlsx(s, P("conto_utile.xlsx"))
    said = [list(r) for ws in load_workbook(P("conto_utile.xlsx")).worksheets for r in ws.iter_rows(values_only=True)]
    ok("Excel: una riga di importi da sola, lontana dalla tabella", ["Utile prima delle imposte", 34.9, 26.4, 0.322] in said, said)


def t_slide_box_and_total_of_a_sheet():
    """A box with round corners beside the points of a slide: read after them. The total under a sheet, one amount only: in Excel too."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page(width=720, height=405)
    page.insert_text((190, 60), "Un orto a scuola", fontsize=36)
    for y, t in ((133, "- I bambini mangiano la verdura se la"), (155, "  coltivano"), (185, "- Si impara ad aspettare"), (215, "- Costa poco: 340 euro in un anno")):
        page.insert_text((48, y), t, fontsize=16)
    page.draw_rect((397, 113, 666, 255), color=(0.1, 0.3, 0.5), fill=(0.09, 0.4, 0.2), radius=0.16)
    page.insert_text((411, 184), "72%", fontsize=40, color=(1, 1, 1))
    page.insert_text((411, 207), "dei genitori aiuterebbe un sabato al mese", fontsize=12, color=(1, 1, 1))
    s = Session()
    s.open_bytes(d.tobytes(), "orto.pdf")
    s.export_text(P("orto.txt"))
    said = open(P("orto.txt"), encoding="utf-8").read()
    at = [said.find(t) for t in ("Un orto", "coltivano", "Costa poco", "72%", "dei genitori")]
    ok("il riquadro di una diapositiva si legge dopo il testo accanto", min(at) >= 0 and at == sorted(at) and "\t72%" not in said, said)
    d = fitz.open()
    page = d.new_page()
    cuts = [55, 190, 230, 270, 310]
    rows = (("Nome", "Lun", "Mar", "Ore"), ("Adele Pugliese", "M", "P", "42"), ("Hamza Lotito", "N", "R", "38"), ("Teresa Vukovic", "P", "M", "40"))
    for k in range(5):
        page.draw_line((55, 100 + 15 * k), (310, 100 + 15 * k))
    for x in cuts:
        page.draw_line((x, 100), (x, 160))
    for k, row in enumerate(rows):
        for n, t in enumerate(row):
            page.insert_text((cuts[n] + 2 if not n else (cuts[n] + cuts[n + 1] - fitz.get_text_length(t, "helv", 9)) / 2, 111 + 15 * k), t, fontsize=9)
    page.insert_text((57, 171), "Totale ore", fontname="hebo", fontsize=9)
    page.insert_text((308 - fitz.get_text_length("120", "hebo", 9), 171), "120", fontname="hebo", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "turni.pdf")
    export.to_xlsx(s, P("turni_totale.xlsx"))
    said = [list(r) for r in load_workbook(P("turni_totale.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("Excel: il totale di una sola colonna sotto la tabella", said[-1] == ["Totale ore", None, None, 120], said)


def t_heading_away_from_its_amounts():
    """A sheet without lines: a heading on the left of its column, the amounts on the right. In Excel they are one column."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page()
    rows = (("Data", "Causale", "Entrate", "Uscite", "Saldo"), ("02/04", "Incasso giornaliero", "436,50", "", "1.248,90"), ("02/04", "Rotoli per la cassa", "", "18,90", "1.230,00"),
            ("03/04", "Incasso giornaliero", "512,00", "", "1.742,00"), ("04/04", "Versamento in banca", "", "900,00", "842,00"))
    for k, row in enumerate(rows):
        for n, t in enumerate(row):
            at = (50, 100, 300, 368, 436)[n]
            page.insert_text((at if not k or n < 2 else at + 66 - fitz.get_text_length(t, "helv", 9), 100 + 15 * k), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "cassa.pdf")
    export.to_xlsx(s, P("cassa_uscite.xlsx"))
    said = [list(r) for r in load_workbook(P("cassa_uscite.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("Excel: gli importi stanno sotto la loro intestazione", said[0] == list(rows[0]) and said[2][3] == 18.9 and said[4][3] == 900, said)


def t_cell_of_three_lines_and_powers():
    """A table without lines: the limits of a value on three lines, after its name. A small number above one is not a digit of it."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page()
    rows = ((100, "Globuli rossi", "4,82", "g/L", "4,50 - 5,90"), (120, "Emoglobina", "14,1", "g/dL", "13,5 - 17,5"), (140, "Glucosio", "112", "mg/dL", "70 - 100"),
            (172, "Colesterolo totale", "188", "mg/dL", ""), (204, "Creatinina", "0,94", "mg/dL", "0,70 - 1,20"))
    for y, *row in rows:
        for x, t in zip((52, 207, 304, 368), row):
            page.insert_text((x, y), t, fontsize=10)
    for y, t in ((159, "desiderabile: < 200"), (172, "limite: 200 - 239"), (185, "alto: oltre 240")):
        page.insert_text((368, y), t, fontsize=10)
    page.insert_text((52, 240), "Piastrine 142 x 10", fontsize=10)
    x = 52 + fitz.get_text_length("Piastrine 142 x 10", "helv", 10)
    page.insert_text((x, 236), "3", fontsize=6)
    page.insert_text((x + 3.4, 240), "/L", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "referto.pdf")
    s.export_text(P("referto.txt"))
    said = open(P("referto.txt"), encoding="utf-8").read()
    ok("i valori di riferimento su tre righe stanno dopo il loro esame", "Colesterolo totale\t188\tmg/dL\tdesiderabile: < 200\nlimite: 200 - 239\nalto: oltre 240\nCreatinina" in said, said)
    ok("un esponente non diventa una cifra", "10\u00b3/L" in said and "103/L" not in said, ascii(said))
    export.to_xlsx(s, P("referto.xlsx"))
    said = " ".join(str(v) for ws in load_workbook(P("referto.xlsx")).worksheets for r in ws.iter_rows(values_only=True) for v in r if v)
    ok("Excel: un esponente non diventa una cifra", "10\u00b3/L" in said, ascii(said))


def t_table_under_a_question_and_wide_cell():
    """The words over a table are not of its first cell; a wide cell is not cut at the space between two words, where a line of
    the rows over it ends; the notices beside an article, under a coloured strip with its name, come after it."""
    from engine import marks
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 100), "3. Completa la tabella con lo stato dell'acqua.\nTemperatura", fontname="tiro", fontsize=11, lineheight=1.35)
    for y in (103.5, 120, 137):
        page.draw_line((47, y), (300, y))
    for x in (47, 150, 300):
        page.draw_line((x, 103.5), (x, 137))
    page.insert_text((200, 115), "20 °C", fontname="tiro", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "verifica.pdf")
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    ok("la domanda sopra una tabella non si unisce alla prima cella", "Temperatura" in said and "3. Completa la tabella con lo stato dell'acqua." in said, said)
    d = fitz.open()
    page = d.new_page()
    a = 53 + fitz.get_text_length("8 cartoni su ", "helv", 10)
    cuts = (50, a - 2, 300, 380)
    for k in range(5):
        page.draw_line((50, 100 + 18 * k), (380, 100 + 18 * k))
    for x in cuts:
        page.draw_line((x, 100), (x, 154))
    for x in (50, 300, 380):
        page.draw_line((x, 154), (x, 172))
    for k, row in enumerate((("Codice", "Descrizione", "Peso"), ("OL-500", "Olio, bottiglia", "98,4"), ("OV-01", "Olive al forno", "19,1"))):
        for x, t in zip((53, a, 303), row):
            page.insert_text((x, 113 + 18 * k), t, fontsize=10)
    page.insert_text((53, 167), "8 cartoni su 1 pedana", fontsize=10)
    page.insert_text((303, 167), "vettore", fontsize=10)
    t = marks.tables(page)[0]
    ok("una cella larga non si divide allo spazio fra due parole", sum(c is not None for c in t.rows[-1].cells) == 2, [list(r.cells) for r in t.rows])
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48, 45, 548, 100), color=None, fill=(0.12, 0.25, 0.7))
    page.insert_text((63, 70), "Il foglio del quartiere", fontsize=20, color=(1, 1, 1))
    page.insert_text((63, 90), "Numero 41, ottobre 2029", fontsize=9, color=(1, 1, 1))
    page.draw_rect((384, 111, 548, 260), color=None, fill=(0.93, 0.96, 1))
    for y, z, t in ((124, 14, "Riapre il lavatoio"), (147, 10, "Dopo undici anni di lavori il lavatoio torna alle famiglie."), (159, 10, "Sabato alle 10 il taglio del nastro, con la merenda."),
                    (194, 10, "Qui ho imparato a nuotare, dice Teodoro Abate."), (206, 10, "Il Comune ha speso 212.000 euro, in due anni."), (242, 14, "Cercasi maestro di scacchi"), (258, 10, "Il circolo ha venti ragazzi e nessuno che insegni.")):
        page.insert_text((48, y), t, fontsize=z)
    for y, t in ((130, "Appuntamenti"), (152, "3 ottobre"), (163, "Donazione del sangue"), (181, "12 ottobre"), (192, "Mercatino dei libri"), (223, "Numeri utili"), (239, "Vigili: 0971 415 754")):
        page.insert_text((396, y), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "giornale.pdf")
    s.export_text(P("giornale_lato.txt"))
    said = open(P("giornale_lato.txt"), encoding="utf-8").read()
    at = [said.find(t) for t in ("Il foglio", "Riapre", "Dopo undici", "Qui ho", "Cercasi", "Il circolo", "Appuntamenti", "3 ottobre", "Numeri utili", "Vigili")]
    ok("gli avvisi accanto a un articolo si leggono dopo", min(at) >= 0 and at == sorted(at), said)


def t_amount_as_wide_as_its_cell():
    """An amount in a font narrower than the one it gets in Word fills its cell: the room beside it is less, and it stays on a line."""
    from engine import export
    long = {"font": "Libertinus", "flags": 4, "size": 9.5, "color": 0}
    line = [(ch, fitz.Rect(103 + 4 * k, 10, 107 + 4 * k, 20), long, (False, False, None)) for k, ch in enumerate("350,00")]
    cell = {"bbox": fitz.Rect(100, 5, 130, 25), "lines": [line]}
    side = export._narrow([cell])
    ok("un importo non si divide in due nella sua cella di Word", 2 * side + fitz.get_text_length("350,00", "tiro", 9.5) < 30, side)


def t_right_side_of_the_first_table():
    """Two tables one under the other, the second some points wider: the first keeps its right side where it is drawn."""
    from engine import marks
    d = fitz.open()
    page = d.new_page()
    for top, end, n in ((100, 524.7, 3), (200, 527.5, 4)):
        for k in range(n + 1):
            page.draw_line((57, top + 16 * k), (end, top + 16 * k), width=0.5)
        for x in (57, 184.5, end):
            page.draw_line((x, top), (x, top + 16 * n), width=0.5)
        for k in range(n):
            page.insert_text((62, top + 12 + 16 * k), f"Voce {k}", fontsize=10)
            page.insert_text((190, top + 12 + 16 * k), "da ottobre a maggio", fontsize=10)
    ends = [round(t.bbox[2], 1) for t in marks.tables(page)]
    ok("ogni tabella ha il lato destro dove è disegnato", len(ends) == 2 and abs(ends[0] - 524.7) < 0.6 and abs(ends[1] - 527.5) < 0.6, ends)


def t_thousands_with_a_comma():
    """1,650 over 550 is one thousand six hundred and fifty; the prices of a litre, 1,650 and 0,980, are not."""
    from openpyxl import load_workbook
    from engine import export

    def sheet(rows):
        d = fitz.open()
        page = d.new_page()
        for k, row in enumerate(rows):
            for x, t in zip((50, 200, 280, 360), row):
                page.insert_text((x if x == 50 else x + 50 - fitz.get_text_length(t, "helv", 10), 100 + 16 * k), t, fontsize=10)
        s = Session()
        s.open_bytes(d.tobytes(), "conti.pdf")
        export.to_xlsx(s, P("migliaia.xlsx"))
        return [v for r in load_workbook(P("migliaia.xlsx")).worksheets[0].iter_rows(values_only=True) for v in r if isinstance(v, (int, float))]
    said = sheet((("Stipendio", "1,650", "1,650", "3,300"), ("Affitto", "550", "550", "1,100"), ("Spesa", "480", "455", "935")))
    ok("Excel: le migliaia scritte con la virgola", said == [1650, 1650, 3300, 550, 550, 1100, 480, 455, 935], said)
    said = sheet((("Benzina", "1,650", "1,712", "1,680"), ("Metano", "0,980", "1,015", "1,001"), ("Litri", "550", "480", "515")))
    ok("Excel: i prezzi con tre decimali restano tali", said[:6] == [1.65, 1.712, 1.68, 0.98, 1.015, 1.001], said)


def t_cards_with_a_picture_set_in():
    """The cards of a catalogue, each with a picture set in from its sides, are no table; the line of an IBAN is its own."""
    import docx
    from engine import export, marks
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 60), "Conto 1004/772190 intestato a: Gianluca e Fatou Mastrangelo\nIBAN IT12 K051 5642 9900 0010 0477 219", fontsize=10)
    for y in (95, 216):
        for x in (48, 218, 387):
            for a, b, c, e in ((x, y, x + 160, y + 0.75), (x, y + 112, x + 160, y + 112.75), (x, y, x + 0.75, y + 112.75), (x + 159.25, y, x + 160, y + 112.75)):
                page.draw_rect((a, b, c, e), color=None, fill=(0.87, 0.87, 0.87))
            page.draw_rect((x + 8, y + 8, x + 152, y + 60), color=None, fill=(0.89, 0.91, 0.94))
            page.insert_text((x + 8, y + 80), "Astuccio tre zip\ncon 24 pastelli", fontsize=9)
    page.insert_text((48, 345), "Sconto del 5% in più per chi porta la tessera della biblioteca. I libri si ordinano entro il 5.", fontsize=9)
    ok("le schede di un catalogo non sono una tabella", not marks.tables(page), [t.bbox for t in marks.tables(page)])
    s = Session()
    s.open_bytes(d.tobytes(), "catalogo.pdf")
    export.to_docx(s, P("catalogo_schede.docx"))
    said = [p.text for p in docx.Document(P("catalogo_schede.docx")).paragraphs]
    ok("Word: la riga dell'IBAN resta da sola", "IBAN IT12 K051 5642 9900 0010 0477 219" in said, said)


def t_receipt_in_excel():
    """A receipt in letters all as wide: the words of a thing stay in one cell, though others begin under them."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page(width=226, height=300)
    rows = (("Chiodi 40 mm", "2,80"), ("Colla vinilica 500 g", "6,50"), ("3 x Lampadina LED 9W", "11,70"), ("Nastro isolante", "1,90"), ("TOTALE EURO", "22,90"), ("Resto", "27,10"))
    for y, t in ((30, "via Nazionale 88 - Lauria"), (42, "P.IVA 01122330768"), (170, "12/10/2029 17:41   doc. 0088-0112"), (182, "Cassa 2 - Yasmine"), (194, "Cambi entro 14 giorni con lo scontrino")):
        page.insert_text((113 - 2.7 * len(t), y), t, fontname="cour", fontsize=9)
    for k, (a, b) in enumerate(rows):
        page.insert_text((12, 70 + 13 * k), a, fontname="cour", fontsize=9)
        page.insert_text((214 - 5.4 * len(b), 70 + 13 * k), b, fontname="cour", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "scontrino.pdf")
    export.to_xlsx(s, P("scontrino.xlsx"))
    said = [[v for v in r if v is not None] for r in load_workbook(P("scontrino.xlsx")).worksheets[0].iter_rows(values_only=True)]
    ok("Excel: le parole di uno scontrino restano in una cella", ["Chiodi 40 mm", 2.8] in said and ["Colla vinilica 500 g", 6.5] in said and ["via Nazionale 88 - Lauria"] in said, said)


def t_last_word_under_the_initial():
    """A tale whose first letter is large and has an apostrophe, its lines far from each other: the last
    word, alone under the letter, goes on with the paragraph; the letter is one with its word."""
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 132), "C'", fontname="tiro", fontsize=40, color=(0.5, 0.2, 0.9))
    for y, x, t in ((114, 88, "era una volta, sopra il paese, un lupo che non riusciva a dormire. Ogni notte"),
                    (134.5, 88, "saliva sulla roccia alta e contava le stelle, ma arrivato a trecento perdeva il"), (155.5, 48, "conto.")):
        page.insert_text((x, y), t, fontname="tiro", fontsize=13)
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    got = [b["text"].replace("\n", " ") for b in s.blocks(0)["blocks"]]
    ok("lettera grande: l'ultima parola va col paragrafo", any(t.startswith("era una") and t.endswith("perdeva il conto.") for t in got), got)
    from engine import looks
    said = looks.page_text(s.doc[0])
    ok("lettera grande con l'apostrofo: una parola sola", "C'era una volta" in str(said), str(said)[:200])


def t_small_amounts_in_brackets_and_price():
    """A balance sheet in Excel: "(58)" is a number less than zero as "(1.201)" is. The price of a card, over
    two items as long as it is by chance, stays at its left when it grows."""
    from engine import export
    from openpyxl import load_workbook
    d = fitz.open()
    page = d.new_page()
    rows = (("Voce", "2029", "Differenza"), ("Costi", "(1.201)", "(58)"), ("merci", "(690)", "(26)"), ("Utile", "83", "36"))
    for k, row in enumerate(rows):
        for j, t in enumerate(row):
            page.insert_text((64 + j * 120, 114 + k * 20), t, fontsize=10)
    for k in range(5):
        page.draw_line((60, 100 + k * 20), (420, 100 + k * 20))
    for j in range(4):
        page.draw_line((60 + j * 120, 100), (60 + j * 120, 180))
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    export.to_xlsx(s, P("bilancio.xlsx"))
    got = [c.value for ws in load_workbook(P("bilancio.xlsx")) for row in ws.iter_rows() for c in row]
    ok("Excel: anche (58) è un numero negativo", all(v in got for v in (-1201, -58, -690, -26, 36)), got)
    d = fitz.open()
    page = d.new_page()
    page.draw_rect((48, 100, 218, 180), color=(0.8, 0.8, 0.8))
    page.insert_text((56, 115), "Singolo", fontname="hebo", fontsize=11)
    page.insert_text((56, 138), "6 euro a testa", fontsize=12)
    mid = 56 + fitz.get_text_length("6 euro a testa", fontsize=12) / 2
    for y, t in ((157, "tutte le sale"), (168, "audioguide")):
        page.insert_text((mid - fitz.get_text_length("tutte le sale", fontsize=9) / 2, y), t, fontsize=9)
    page.insert_text((mid + 1 - fitz.get_text_length("Come arrivare", "hebo", 12) / 2, 189), "Come arrivare", fontname="hebo", fontsize=12)
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    b = next(b for b in s.blocks(0)["blocks"] if "6 euro" in b["text"])
    s.edit_block(0, b["bbox"], b["text"] + "!!")
    at = [w[0] for w in s.doc[0].get_text("words") if w[4] == "6"]
    ok("prezzo di una scheda: cresce verso destra", at and abs(at[0] - 56) < 1.5, at)


def t_title_under_the_columns():
    """The matches of a tournament, a column for each round, and under them a title with its list: the
    title is not read with the first column."""
    d = fitz.open()
    page = d.new_page()
    for x, y, t, bold in ((100, 88, "Semifinali", 1), (55, 111, "Bar Centrale", 0), (188, 111, "5", 0), (55, 129, "Vigili del Fuoco", 0), (188, 129, "3", 0), (55, 155, "I Cugini", 0), (188, 155, "2", 0),
                          (55, 173, "Real Pignola", 0), (188, 173, "4", 0), (282, 111, "Finale", 1), (228, 134, "Bar Centrale", 0), (361, 134, "6", 0), (228, 152, "Real Pignola", 0), (361, 152, "5", 0),
                          (447, 117, "Vincitore", 1), (426, 137, "Bar Centrale", 0), (426, 156, "secondo titolo", 0), (48, 208, "Marcatori", 1), (67, 230, "1. Youssef Amrani (Bar Centrale), 9 gol", 0), (67, 241, "2. Gerardo Pace (Real Pignola), 7 gol", 0)):
        page.insert_text((x, y), t, fontname="hebo" if bold else "helv", fontsize=10)
    for x, y in ((48, 98), (48, 142), (221, 121)):
        page.draw_rect((x, y, x + 154, y + 36))
        page.draw_line((x, y + 18), (x + 154, y + 18))
    from engine import looks
    said = [t for t in str(looks.page_text(page)).split("\n") if t.strip()]
    ok("tabellone: il titolo sta con il suo elenco", said[said.index("Marcatori") + 1].startswith("1. Youssef"), said)


def t_signs_in_excel():
    """The dots of a list written with a font of signs are dots in Excel too, not empty boxes."""
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((60, 100), "Ingredienti", fontsize=11)
    page.insert_font(fontname="F0", fontbuffer=fitz.Font("helv").buffer)
    for k, t in enumerate(("500 g di farina", "320 ml di acqua")):
        page.insert_text((60, 120 + k * 14), "\u2022", fontname="F0", fontsize=11)
        page.insert_text((78, 120 + k * 14), t, fontsize=11)
    was = page.get_text
    page.get_text = lambda *a, **k: [(*w[:4], w[4].replace("\u2022", "\uf0b7"), *w[5:]) for w in was(*a, **k)] if a[:1] == ("words",) else was(*a, **k)
    got = str(export._layout_rows(page, []))
    ok("Excel: i punti di un elenco restano punti", "\u2022" in got and "\uf0b7" not in got, got)


def t_long_name_near_its_amount():
    """A small table without lines: the longest name nearly touches its first amount, that is in the cell of the amounts all the same."""
    from engine import export
    d = fitz.open()
    page = d.new_page()
    for k, row in enumerate((("Merce", "1753", "1761"), ("Mulo", "38", "44"), ("Tela, canna", "0,60", "0,75"), ("Sale, tomolo", "1,20", "1,90"))):
        page.insert_text((60, 100 + k * 16), row[0], fontsize=9)
        for x, t in zip((136, 166), row[1:]):
            page.insert_text((x - fitz.get_text_length(t, fontsize=9), 100 + k * 16), t, fontsize=9)
    got = [[v for v in r if v] for r in export._layout_rows(page, [])]
    ok("Excel: l'importo vicino a un nome lungo ha la sua cella", got[-1] == ["Sale, tomolo", "1,20", "1,90"], got)


def t_barcodes_in_word():
    """The bars of a code in the frame of a label, some of them longer between the figures: a picture in Word, the
    figures text; so are bars drawn as thick lines."""
    from engine import layout
    for thick in (False, True):
        d = fitz.open()
        page = d.new_page()
        page.draw_rect((50, 40, 380, 200))
        page.insert_text((62, 90), "Ornella Vaccaro", fontsize=15)
        x = 220.0
        for k in range(30):
            wide = (1, 2, 3)[k * 7 % 3]
            low = 170 if k in (0, 1, 14, 15, 28, 29) and not thick else 160
            if thick:
                page.draw_line((x + wide / 2, 130), (x + wide / 2, low), width=wide)
            else:
                page.draw_rect((x, 130, x + wide, low), color=None, fill=(0, 0, 0))
            x += wide + 1.5
        if not thick:
            page.insert_text((230, 170), "001234", fontsize=9)
            page.insert_text((280, 170), "567897", fontsize=9)
        s = Session()
        s.open_bytes(d.tobytes(), "a.pdf")
        items = layout.page_items(s, 0)[0]
        shots = [fitz.Rect(it["bbox"]) for it in items if it["kind"] == "image"]
        ok("codice a barre in Word" + (", fatto di linee" if thick else ""), len(shots) == 1 and shots[0].width > 90 and 25 < shots[0].height < 36, [str(r) for r in shots])


def t_dark_ticket():
    """A dark ticket with a white box and a number in it: in Word the number keeps some white behind it."""
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export
    d = fitz.open()
    page = d.new_page(width=420, height=200)
    page.draw_rect(page.rect, color=None, fill=(0.12, 0.16, 0.35))
    page.insert_text((20, 40), "Notte bianca", fontsize=20, color=(1, 1, 1))
    page.insert_text((20, 60), "sabato 27 luglio, ore 20:30", fontsize=11, color=(1, 1, 1))
    page.draw_rect((300, 90, 405, 160), color=None, fill=(1, 1, 1))
    page.insert_text((320, 150), "NB-0114-7731", fontsize=8)
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    export.to_docx(s, P("notte.docx"))
    runs = [r for r in Document(P("notte.docx")).element.body.iter(qn("w:r")) if "0114" in "".join(t.text or "" for t in r.iter(qn("w:t")))]
    light = [h.get(qn("w:fill")) for r in runs for h in r.iter(qn("w:shd"))]
    ok("biglietto scuro: il numero nel riquadro bianco si legge", runs and light[:1] and light[0].upper() == "FFFFFF", light)


def t_long_title_near_the_heads():
    """A long title just over the names of the columns: the names stay in the table (they were lost in Excel)."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((40, 60), "Partitario dei fornitori, gennaio e febbraio 2030", fontsize=13, fontname="hebo")
    rows = [("Data", "Fornitore", "Gennaio", "Febbraio"), ("07/01/30", "Molino Tandoi", "2.310,00", "12,50"), ("15/01/30", "Dileo", "418,50", "418,50"),
            ("02/02/30", "Energia Sud", "77,10", "1.206,33"), ("Totali", "", "2.805,60", "1.637,33")]
    for k, row in enumerate(rows):
        y = 72 + k * 14
        for x, word in zip((42, 130, 250, 340), row):
            page.insert_text((x, y), word, fontsize=9, fontname="hebo" if k in (0, 4) else "helv")
        for x0, x1 in ((40, 125), (125, 245), (245, 335), (335, 420)):
            page.draw_rect((x0, y + 3.5, x1, y + 4), color=None, fill=(0.5, 0.5, 0.5))
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    export.to_xlsx(s, P("partitario.xlsx"))
    said = [[c.value for c in r] for r in load_workbook(P("partitario.xlsx")).active.iter_rows()]
    ok("Excel: i nomi delle colonne sotto un titolo lungo", ["Data", "Fornitore", "Gennaio", "Febbraio"] in said, said)


def t_slide_shapes_lists_and_totals():
    """The boxes of a slide with arrows between them and their shadows, one picture in Word; two lists side by side, copied
    one after the other; the line over the totals is not a place to write on."""
    import io
    import numpy as np
    from docx import Document
    from docx.oxml.ns import qn
    from PIL import Image
    from engine import export, looks
    d = fitz.open()
    page = d.new_page(width=720, height=405)
    shade = np.zeros((40, 80, 4), np.uint8)
    shade[4:36, 4:76, 3] = 255
    png = io.BytesIO()
    Image.fromarray(shade, "RGBA").save(png, "PNG")
    page.insert_text((40, 60), "Come nasce una segnalazione", fontsize=24)
    for k in range(4):
        x = 34 + k * 167
        page.insert_image(fitz.Rect(x - 4, 112, x + 146, 181), stream=png.getvalue(), keep_proportion=False)
        page.draw_rect((x, 113, x + 142, 176), color=None, fill=(0.76, 0.25, 0.05))
        page.insert_text((x + 10, 150), f"{k + 1}. Passo", fontsize=18, color=(1, 1, 1))
        if k < 3:
            page.insert_image(fitz.Rect(x + 141, 134, x + 168, 158), stream=png.getvalue(), keep_proportion=False)
            page.draw_rect((x + 145, 136, x + 164, 153), color=None, fill=(1, 0.73, 0.45))
    page.insert_text((40, 330), "Tempo medio: 2 giorni", fontsize=16)
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    export.to_docx(s, P("schema.docx"))
    w = Document(P("schema.docx"))
    ok("Word: uno schema con le frecce è un'immagine sola", len(list(w.element.body.iter(qn("w:drawing")))) == 1, len(list(w.element.body.iter(qn("w:drawing")))))
    d = fitz.open()
    page = d.new_page(width=720, height=405)
    for x, rows in ((43, (("\u2022 Treno", 0, 24), ("- 2 ore e 10 da Potenza a", 36, 19), ("Salerno", 58, 19), ("- 11,40 euro", 36, 19), ("- si lavora", 36, 19))),
                    (373, (("\u2022 Autobus", 0, 24), ("- 1 ora e 35", 36, 19), ("- 9 euro, 7 se prenotato", 36, 19), ("- fermata davanti", 36, 19), ("all'ufficio", 58, 19)))):
        y = 150
        for n, (word, far, size) in enumerate(rows):
            page.insert_text((x + far, y), word, fontsize=size, fontname="helv")
            y += 38 if n == 0 else 22 if rows[n + 1:] and rows[n + 1][1] == 58 else 31
    said = looks.page_text(page).split("\n")
    ok("copia: due elenchi affiancati, uno dopo l'altro", "Salerno" in said and said.index("Salerno") < min(k for k, l in enumerate(said) if "Autobus" in l) and "Salerno" == said[2], said)
    d = fitz.open()
    page = d.new_page()
    for k, row in enumerate((("05/04", "Versamento in banca", "", "900.00"), ("", "", "", ""), ("", "Totali", "1,390.55", "1,494.90"))):
        for x, word in zip((40, 104, 330, 400), row):
            page.insert_text((x, 200 + k * 14), word, fontsize=9)
    page.draw_line((104, 218), (448, 218), width=0.6)
    page.draw_line((104, 219.5), (448, 219.5), width=0.6)
    s = Session()
    s.open_bytes(d.tobytes(), "b.pdf")
    got = [f["name"] for f in s.detect_fields()["fields"]]
    ok("moduli: la linea sopra i totali non è un campo", not got, got)


def t_price_list_with_pictures():
    """Goods in boxes with a picture each, one with a coloured notice: not a table (Excel lost the third column of goods)."""
    from openpyxl import load_workbook
    from engine import export
    d = fitz.open()
    page = d.new_page()
    page.insert_text((48, 55), "Ceramiche, listino 2030", fontsize=14)
    names = ("Tazza Basento", "Piatto Vulture", "Brocca Agri", "Ciotola Sinni", "Vaso Bradano", "Portauovo Noce")
    for k, name in enumerate(names):
        x, y = 48 + k % 3 * 169, 68 + k // 3 * 100
        page.draw_rect((x, y, x + 161, y + 92), color=(0.84, 0.83, 0.82), width=0.75, radius=0.05)
        page.draw_rect((x + 6.5, y + 6.5, x + 154, y + 44), color=None, fill=(0.9, 0.9, 0.89))
        if k in (1, 5):
            page.draw_rect((x + 128, y + 6.5, x + 154, y + 17), color=None, fill=(0.86, 0.15, 0.15))
            page.insert_text((x + 131, y + 15), "-20%", fontsize=7, color=(1, 1, 1))
        page.insert_text((x + 6.5, y + 57), name, fontsize=8, fontname="hebo")
        page.insert_text((x + 6.5, y + 78), "14,00 euro", fontsize=11)
        if k == 1:
            page.draw_rect((x + 6.5, y + 78.5, x + 37, y + 79.3), color=None, fill=(0.47, 0.44, 0.42))        # (the old price, crossed out)
    page.insert_text((48, 273), "Spedizione 7,90 euro in Italia, gratis sopra 80 euro. Le crepe del gres sono naturali.", fontsize=7)
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    export.to_xlsx(s, P("listino.xlsx"))
    said = " ".join(str(c.value) for ws in load_workbook(P("listino.xlsx")) for r in ws.iter_rows() for c in r if c.value is not None)
    ok("Excel: un listino con le foto, tutti i prodotti", all(n in said for n in names), said)


def t_roots_fractions_plan_and_glossary():
    """A root whose sign hangs over the line stays with its number; a fraction of two figures is one picture in Word; the
    plan of a flat is as high as it is; two columns with a line under each name are read one after the other."""
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export, looks
    d = fitz.open()
    page = d.new_page()
    many = fitz.Font(ordering=0)
    def put(x, y, word, size=11):
        w = fitz.TextWriter(page.rect)
        w.append((x, y), word, font=many, fontsize=size)
        w.write_text(page)
        return x + many.text_length(word, size)
    put(57, 97, "1. Calcola:")
    put(122, 93, "3", 7)
    put(122, 101, "4", 7)
    page.draw_line((122, 94), (126.4, 94), width=0.5)
    put(130, 97, "+ 2 =")
    put(57, 150, "4. Vero o falso?")
    x = put(150, 141, "\u221a")
    y = put(x, 150, "50")
    put(y + 3, 150, "vale di certo pi\u00f9 di sette.")
    page.draw_line((x, 140.5), (y, 140.5), width=0.5)
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    ok("copia: la radice con il suo numero", "\u221a50 vale" in looks.page_text(s.doc[0]), looks.page_text(s.doc[0]))
    export.to_docx(s, P("compito.docx"))
    body = Document(P("compito.docx")).element.body
    said = "".join(t.text or "" for t in body.iter(qn("w:t")))
    ok("Word: la frazione e la radice sono immagini", len(list(body.iter(qn("w:drawing")))) == 2 and "3" not in said and "50" not in said, said)
    b = next(b for b in s.blocks(0)["blocks"] if "sette" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("sette", "otto"))
    raw = "".join(c for c in s.doc[0].get_text() if c.strip())
    ok("testo: riscritta una riga con la radice, resta una volta sola", raw.count("50") == 1 and raw.count("\u221a") == 1 and "otto" in raw and "sette" not in raw, raw)

    d = fitz.open()
    page = d.new_page()
    page.insert_text((57, 180), "Il periodo del pendolo vale", fontsize=11)
    x = put(270, 231, "T = 2\u03c0")                 # (the root of a fraction: two lines beside the same sign)
    x = put(x + 1, 230, "\u221a")
    page.draw_line((x, 211), (x + 10, 211), width=0.5)
    put(x + 1.5, 223, "L")
    page.draw_line((x + 1, 228), (x + 9, 228), width=0.5)
    put(x + 1.5, 239, "g")
    put(57, 300, "a) 3x + 25x = 8")                 # (an equation close over a fraction)
    put(76, 317, "2x", 7)
    put(77, 325, "3", 7)
    page.draw_line((75, 318.5), (86, 318.5), width=0.5)
    put(90, 321, "= 4")
    page.insert_text((57, 380), "Consegnare entro le dieci.", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "a.pdf")
    export.to_docx(s, P("pendolo.docx"))
    body = Document(P("pendolo.docx")).element.body
    said = "".join(t.text or "" for t in body.iter(qn("w:t")))
    ok("Word: la radice di una frazione è una sola immagine", len(list(body.iter(qn("w:drawing")))) == 2 and "T =" not in said and "g" not in said.replace("Consegnare", "") and "= 4" not in said, said)

    d = fitz.open()
    page = d.new_page(width=595, height=420)
    page.draw_rect((40, 60, 360, 330), width=3)
    for a, b in (((200, 60), (200, 330)), ((40, 190), (200, 190)), ((200, 220), (360, 220))):
        page.draw_line(a, b, width=2)
    for x, y, word in ((95, 125, "Soggiorno"), (103, 262, "Cucina"), (260, 142, "Camera"), (264, 277, "Bagno")):
        page.insert_text((x, y), word, fontsize=11)
    for k, word in enumerate(("Altezza: 2,85 m", "Classe energetica: D", "Esposizione: sud-est", "Cantina: 8 m")):
        page.insert_text((390, 98 + k * 15), word, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "b.pdf")
    export.to_docx(s, P("pianta.docx"))
    high = [int(h.get(qn("w:val"))) / 20 for h in Document(P("pianta.docx")).element.body.iter(qn("w:trHeight"))]
    ok("Word: la pianta di una casa, alta quanto è", 250 < sum(high) < 275, high)
    b = next(b for b in s.blocks(0)["blocks"] if "Classe" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("Classe", "La classe"))
    at = [w[0] for w in s.doc[0].get_text("words") if w[4] == "La"]
    ok("testo: la voce di un elenco comincia dove cominciava", at and abs(at[0] - 390) < 1, at)

    d = fitz.open()
    page = d.new_page()
    page.insert_text((63, 85), "Glossario del vino", fontsize=17)
    for x, y, word in ((63, 126, "A"), (63, 228, "B"), (305, 137, "C"), (305, 228, "T")):
        page.insert_text((x, y), word, fontsize=14, fontname="hebo")
        page.draw_rect((x, y + 3, x + 227, y + 3.7), color=None, fill=(0.4, 0.1, 0.6))
    for x, y, word, bold in ((63, 149, "Affinamento", 1), (79, 161, "Il tempo passato in botte.", 0), (63, 190, "Allegagione", 1), (79, 202, "Dal fiore al frutto, a giugno.", 0), (63, 251, "Barrique", 1),
                             (79, 263, "Botte piccola di rovere.", 0), (63, 280, "Rimontaggio", 1), (321, 112, "Rimescolare le fecce con un bastone.", 0), (305, 161, "Cru", 1), (321, 173, "Un singolo vigneto.", 0),
                             (305, 190, "Miscela", 1), (321, 202, "Vini di vigne diverse.", 0), (305, 251, "Tannino", 1), (321, 263, "Asciuga la bocca.", 0)):
        page.insert_text((x, y), word, fontsize=10, fontname="hebo" if bold else "helv")
    said = looks.page_text(page).split("\n")
    ok("copia: due colonne di un glossario, una dopo l'altra", said.index("Rimontaggio") + 1 == said.index("Rimescolare le fecce con un bastone.") and said.index("C") > said.index("B"), said)


def t_gray_form_and_heads():
    """A form in black and white has no colours in its fields; the names of the columns are not titles."""
    d = fitz.open()
    pg = d.new_page()
    w = fitz.Widget()
    w.field_name, w.field_type, w.rect = "nome", fitz.PDF_WIDGET_TYPE_TEXT, fitz.Rect(60, 60, 260, 80)
    w.fill_color, w.border_color, w.text_color, w.field_value = (0.8, 0.85, 1), (1, 0, 0), (0, 0, 1), "Anna (1 0 0 rg)"
    pg.add_widget(w)
    pg.insert_text((60, 120), "Numeri utili", fontsize=24, fontname="hebo")
    for k, row in enumerate((("Chi", "Telefono"), ("Emergenze", "112"), ("Capocantiere", "333 1234567"), ("Medico competente del cantiere", "0971 445566"))):
        for x in (60, 260, 400):
            pg.draw_line((x, 150 + 24 * k), (x, 174 + 24 * k))
        for y in (150 + 24 * k, 174 + 24 * k):
            pg.draw_line((60, y), (400, y))
        for x, t in zip((66, 266), row):
            pg.insert_text((x, 167 + 24 * k), t, fontsize=14, fontname="helv" if k else "hebo")
    q = Session()
    q.doc = fitz.open("pdf", d.tobytes())
    assert [b["title"] for b in q.bookmarks_from_headings()] == ["Numeri utili"], q.bookmarks_from_headings()
    q.to_grayscale()
    px = q.doc[0].get_pixmap()
    a = np.frombuffer(px.samples, np.uint8).reshape(px.h, px.w, px.n).astype(int)
    assert (a.max(2) - a.min(2)).max() < 4
    pg = q.doc[0]
    w = next(pg.widgets())
    assert w.field_value == "Anna (1 0 0 rg)"
    w.field_value = "Ugo"                           # written again: still no colour
    w.update()
    px = pg.get_pixmap()
    a = np.frombuffer(px.samples, np.uint8).reshape(px.h, px.w, px.n).astype(int)
    assert (a.max(2) - a.min(2)).max() < 4


def t_court_act_and_web_page():
    """Lines one and a half apart are one paragraph, also with the number of a note or after a colon; dots drawn before
    items keep them apart; a line under some words is no obstacle for a translation."""
    from engine.looks import page_text
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    put = lambda x, y, t, size=12: p.insert_text((x, y), t, fontname="tiro", fontsize=size)              # noqa: E731
    wide = lambda t: fitz.get_text_length(t, "tiro", 12)                         # noqa: E731
    first = "1. in data 3 marzo la ricorrente ha venduto e consegnato alla ditta di Mario materiale da "
    put(78, 100, first)
    put(92, 120.7, "costruzione, come da fatture dal numero 12 al numero 21")
    a, b, c = "insieme con la ditta, difesa dalla procura che si trova alla fine di questo atto e", "dalla dottoressa del foro di Potenza", " con studio in centro"
    put(57, 160, "La cooperativa di produzione e lavoro, con sede legale in Potenza, rappresentata e difesa,")
    put(57, 180.7, a)
    put(57, 204.9, b)
    put(57 + wide(b), 200.4, "1", 9.6)
    put(57 + wide(b) + 5, 204.9, c)
    put(57, 240, "Ogni settembre, nel cortile di mia nonna, comparivano le lunghe collane rosse, le serte:")
    put(57, 257, "erano fatte di peperoni appesi al sole. Oggi le facciamo sul balcone, e funzionano lo stesso.")
    for k, t in enumerate(("due chili di peperoni lunghi senza macchie e un ago", "un posto asciutto e ventilato, lontano dalla cucina")):
        p.draw_circle((66, 296 + k * 16.6), 1.9, color=None, fill=(0, 0, 0))
        put(74, 300 + k * 16.6, t)
    put(57, 400, "Vedi la pagina")
    p.draw_line((57, 401.5), (57 + wide("Vedi la pagina"), 401.5), width=0.6)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    texts = [q["text"] for q in s.blocks(0)["blocks"]]
    assert first + "costruzione, come da fatture dal numero 12 al numero 21" in texts, texts
    assert any(t.startswith("La cooperativa") and t.endswith("in centro") for t in texts), texts
    assert any(t.startswith("Ogni settembre") and t.endswith("lo stesso.") for t in texts), texts
    assert not any("ago un posto" in t for t in texts), texts
    s.translate_into("de", lambda ts, to: [t.replace("Vedi la pagina", "Vedi la pagina seguente") for t in ts])
    size = next(q["size"] for q in s.blocks(0)["blocks"] if "seguente" in q["text"])
    assert size > 11.9, size
    # the row over a line from side to side is read before the columns
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    for x, y, t in ((30, 40, "Orto"), (420, 40, "Ricette"), (500, 40, "Cerca")):
        p.insert_text((x, y), t, fontsize=10)
    p.draw_line((30, 48), (560, 48), width=0.7)
    for k in range(5):
        p.insert_text((30, 80 + k * 14), "Una riga lunga di testo dell'articolo della pagina", fontsize=10)
        p.insert_text((420, 85 + k * 13), "Una nota a lato, breve", fontsize=9)
    assert page_text(p).split("\n")[0].split() == ["Orto", "Ricette", "Cerca"], page_text(p)


def t_questionnaire():
    """Boxes from 1 to 10 are cells as wide as each other; a wide cell of a form is one text; the name of a thing and what is under it."""
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    for k in range(10):
        x = 60 + k * 20
        p.draw_rect((x, 60, x + 17.2, 74.3), color=(0.5, 0.5, 0.5), width=0.75)
        t = str(k + 1)
        p.insert_text((x + 8.6 - fitz.get_text_length(t, "helv", 9) / 2, 71), t, fontsize=9)
    x1 = 56 + fitz.get_text_length("Via del Gallitello 215, scala B, interno 7, Potenza", "helv", 9) + 1.2
    for r in ((50, 120, x1, 145), (x1, 120, 540, 145), (50, 145, 540, 170), (50, 170, x1, 195), (x1, 170, 540, 195)):
        p.draw_rect(r, color=(0, 0.3, 0.5), width=0.75)
    for x, y, t in ((56, 135, "LACAVA ROSA"), (x1 + 6, 135, "LCVRSO70A41G942X"), (56, 160, "Via del Gallitello 215, scala B, interno 7, Potenza (PZ)"), (56, 185, "1 gennaio"), (x1 + 6, 185, "Annuale")):
        p.insert_text((x, y), t, fontsize=9)
    p.insert_text((56, 260), "Incendio del fabbricato", fontname="hebo", fontsize=9)
    p.insert_text((56, 272), "valore a nuovo", fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    row = next(t["rows"][0] for t in s._find_tables(0) if t["bbox"][1] < 100)
    assert len(row) == 10 and max(c[2] - c[0] for c in row) - min(c[2] - c[0] for c in row) < 3, row
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    assert "Via del Gallitello 215, scala B, interno 7, Potenza (PZ)" in texts, texts
    assert "Incendio del fabbricato\nvalore a nuovo" in texts or "Incendio del fabbricato" in texts, texts


def t_cards_names_and_dictionary():
    """The text of a card stays in it when it grows; what is beside two names is two lines; the entries of a dictionary."""
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    for k in range(3):
        x = 50 + k * 165
        p.draw_rect((x, 60, x + 155, 110), color=(0.8, 0.8, 0.8))
        p.insert_text((x + 8, 78), str(k + 1), fontname="hebo", fontsize=9)
        p.insert_text((x + 30, 78), "Riempire", fontname="hebo", fontsize=9)
        p.insert_text((x + 8, 90), "Togliere la vasca e riempirla", fontsize=9)
        p.insert_text((x + 8, 102), "fino alla tacca.", fontsize=9)
    for k, (a, b) in enumerate((("Tasto tazzina", "caffe ristretto, circa quaranta millilitri; tenere premuto tre secondi"), ("Tasto tazza", "caffe lungo, circa cento"), ("Luce", "vasca vuota"))):
        p.insert_text((50, 150 + k * 16), a, fontname="hebo", fontsize=10)
        p.insert_text((140, 150 + k * 16), b, fontsize=10)
    y = 250
    for w in ("accattare", "ammucciare", "appezzecare", "cazzarola"):
        p.insert_text((50, y), w + " v. tr. cercare con cura qualcosa di", fontsize=10)
        p.insert_text((58, y + 13), "vecchio in casa.", fontsize=10)
        y += 34
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    texts = [b["text"] for b in s.blocks(0)["blocks"]]
    assert "accattare v. tr. cercare con cura qualcosa di vecchio in casa." in texts, texts
    assert not any("secondi caffe" in t for t in texts), texts
    b = next(b for b in s.blocks(0)["blocks"] if "Togliere" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("Togliere la vasca", "Togliere adesso la grande vasca bianca"))
    words = [w for w in s.doc[0].get_text("words") if 60 < w[1] < 125 and w[4] in ("adesso", "grande", "bianca", "riempirla", "tacca.")]
    first = [w for w in words if w[0] < 205 and w[2] < 205]
    assert {"adesso", "grande", "bianca"} <= {w[4] for w in first}, words


def t_bank_statement():
    """A table whose first row has a cell over more columns; amounts to the right; addresses line by line."""
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    xs = [46, 85, 124, 156, 195, 550]
    for a, b in zip(xs, xs[1:]):
        p.draw_rect((a, 107, b, 124), fill=(0, 0.3, 0.25), color=None)
    right = lambda x, y, t: p.insert_text((x - fitz.get_text_length(t, "helv", 8), y), t, fontsize=8)              # noqa: E731
    for x, t in zip(xs, ("Data", "Valuta", "Dare", "Avere", "Descrizione")):
        p.insert_text((x + 3, 118), t, fontsize=8, color=(1, 1, 1))
    y = 124
    for k, v in enumerate(("", "84,20", "150,00", "1,10", "51,37")):
        for a, b in zip(xs, xs[1:]):
            p.draw_rect((a, y + 15.3, b, y + 16), fill=(0.8, 0.8, 0.8), color=None)
        if k:
            p.insert_text((49, y + 11), f"0{k}/10/26", fontsize=8)
            p.insert_text((88, y + 11), f"0{k}/10/26", fontsize=8)
            right(153, y + 11, v)
            p.insert_text((198, y + 11), "Pagamento al supermercato", fontsize=8)
        else:
            p.insert_text((49, y + 11), "Saldo iniziale del conto", fontsize=8)
            right(192, y + 11, "4.210,55")
        y += 16
    right(550, 50, "Estratto conto n. 4/2026")
    right(550, 61, "dal 01/10/2026 al 31/12/2026")
    for k, t in enumerate(("12 Example Street", "Edinburgh EH1 0XX", "+44 131 000 0000", "laura@mail.example", "portfolio.example/laura")):
        p.insert_text((46, 300 + k * 12), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("estratto.docx"))
    doc = Document(P("estratto.docx"))
    t = next(t for t in doc.tables if t.rows[0].cells[0].text == "Data")
    assert len(t.rows) == 6 and [c.text for c in t.rows[1].cells] == ["Saldo iniziale del conto"] * 3 + ["4.210,55", ""], [c.text for c in t.rows[1].cells]
    assert [int(r.cells[2].paragraphs[0].alignment or 0) for r in t.rows[2:]] == [2] * 4
    texts = ["".join(x.text or "" for x in q.iter(qn("w:t"))) for q in doc.element.body.iter(qn("w:p"))]
    assert all(v in texts for v in ("Estratto conto n. 4/2026", "dal 01/10/2026 al 31/12/2026", "Edinburgh EH1 0XX", "portfolio.example/laura")), texts


def t_name_of_a_column_written_upwards():
    """In Word too the name of a narrow column goes upwards (or down) as on the page."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    for k, (t, a, b, c) in enumerate((("Disciplina", "Voto", "Assenze", "Ritardi"), ("Italiano", "7", "12", "1"), ("Storia", "8", "4", "0"))):
        y, high = (60, 60) if k == 0 else (100 + 20 * k, 20)
        for x, w, v in ((50, 120, t), (170, 80, a), (250, 30, b), (280, 30, c)):
            p.draw_rect((x, y, x + w, y + high), width=0.7)
            if k or x < 250:
                p.insert_text((x + 5, y + 13), v, fontsize=9)
            else:
                p.insert_text((x + 18, y + 52) if x == 250 else (x + 12, y + 8), v, fontsize=9, rotate=90 if x == 250 else 270)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("verticale.docx"))
    cells = Document(P("verticale.docx")).tables[0].rows[0].cells
    ways = [re.findall(r'textDirection w:val="(\w+)"', c._tc.xml) for c in cells]
    assert ways == [[], [], ["btLr"], ["tbRl"]] and [c.text for c in cells][2:] == ["Assenze", "Ritardi"], ways


def t_two_languages_and_dotted_lines():
    """A contract in two languages keeps each article beside its translation in Word; the lines of dots to write
    on are there too, and the circles to tick stay in the middle of their cells."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    y = 80
    for a, b in ((("Art. 1. Il Collaboratore si impegna a tradurre", "il catalogo, composto da 84 pagine, entro la", "fine del mese di aprile dell'anno in corso."), ("Art. 1. The Contractor undertakes to translate", "the catalogue, consisting of 84 pages, by the", "end of the month of April of this same year.")),
                 (("Art. 2. Il compenso pattuito tra le parti e'", "di duemila euro, da versare alla consegna."), ("Art. 2. The fee agreed between the parties is", "two thousand euros, payable upon delivery.")),
                 (("Art. 3. In caso di ritardo si applica una", "penale di venti euro per ogni giorno, salvo i", "casi di forza maggiore previsti dalla legge."), ("Art. 3. In the event of delay, a penalty of", "twenty euros per day shall apply, except in", "cases of force majeure as provided by law."))):
        for x, rows in ((56, a), (306, b)):
            for k, t in enumerate(rows):
                p.insert_text((x, y + 13 * k), t, fontsize=10, fontname="tiro")
        y += 13 * len(a) + 12
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("lingue.docx"))
    pairs = [[c.text for c in t.rows[0].cells if c.text.strip()] for t in Document(P("lingue.docx")).tables]
    assert len(pairs) == 3 and all(a[:6] == b[:6] for a, b in pairs), pairs

    d = fitz.open()
    p = d.new_page(width=595, height=842)
    p.insert_text((50, 60), "Suggerimenti", fontsize=11, fontname="hebo")
    for y in (90, 112):
        for k in range(300):
            p.draw_rect((50 + 1.5 * k, y, 50.75 + 1.5 * k, y + 0.75), color=None, fill=(0.4, 0.4, 0.4))
    for k, t in enumerate(("colazione", "camera")):
        for a, b in ((50, 300), (300, 400), (400, 500)):
            p.draw_rect((a, 150 + 22 * k, b, 172 + 22 * k), width=0.7)
            if a > 50:
                p.draw_circle(((a + b) / 2, 161 + 22 * k), 4.5, width=0.7)
        p.insert_text((55, 164 + 22 * k), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("puntini.docx"))
    w = Document(P("puntini.docx"))
    assert w.element.body.xml.count('<w:bottom w:val="dotted"') == 2
    assert [c.paragraphs[0].alignment for c in w.tables[0].rows[0].cells][1:] == [1, 1]


def t_programme_on_two_colours():
    """A page in two colours side by side keeps both in Word; a line under its title, as long as its column by
    chance, begins under the title."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page(width=595, height=420)
    p.draw_rect((0, 0, 199, 420), color=None, fill=(0.48, 0.12, 0.17))
    p.draw_rect((199, 0, 595, 420), color=None, fill=(0.98, 0.96, 0.93))
    p.insert_text((22, 60), "Festa del vino", fontsize=20, fontname="hebo", color=(1, 1, 1))
    p.insert_text((225, 45), "Il programma", fontsize=12, fontname="hebo")
    p.draw_line((225, 50), (570, 50), width=0.8)
    said = (("Apertura delle cantine", "Dodici produttori aprono le porte."), ("Pranzo in piazza", "Rafanata, peperoni cruschi e castagne, a 18 euro."))
    for k, (a, b) in enumerate(said):
        p.insert_text((225, 80 + 50 * k), ("ven 6", "dom 8")[k], fontsize=9, fontname="hebo")
        p.insert_text((288, 80 + 50 * k), a, fontsize=9, fontname="hebo")
        p.insert_text((288, 92 + 50 * k), b, fontsize=282 / fitz.get_text_length(said[1][1], fontsize=1) if k else 9)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("festa.docx"))
    xml = Document(P("festa.docx")).element.body.xml
    assert "FAF5ED" in xml and "7A1F2B" in xml, sorted(set(re.findall(r'w:fill="(\w+)"', xml)))
    q = next(q for q in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S) if "Rafanata" in q and "<w:tbl" not in q)
    assert 'w:jc w:val="right"' not in q, q


def t_tax_form_and_keys():
    """A form made of tables with other columns each: the boxes of a tax code are one cell, a total with only its
    amount framed is a row, the sides are where they are drawn. The keys to press drawn in a sentence stay around
    their words when it changes."""
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    def row(y, xs, words, high=15):
        for a, b, t in zip(xs, xs[1:], words):
            p.draw_rect((a, y, b, y + high), width=0.7)
            p.insert_text((a + 4, y + 10.5), t, fontsize=8)
        return y + high
    y = row(60, (34, 561), ("CONTRIBUENTE",))
    row(y, (34, 125), ("CODICE FISCALE",))
    p.draw_rect((125, y, 561, y + 15), width=0.7)
    for k, c in enumerate("RSSXXX00A00F000X"):
        p.draw_rect((131 + 9 * k, y + 1.5, 140 + 9 * k, y + 13.5), width=0.5)
        p.insert_text((133 + 9 * k, y + 10.5), c, fontsize=8, fontname="cour")
    y = row(y + 15, (34, 561), ("SEZIONE ERARIO",))
    one, two = (34, 113, 221, 285, 411, 561), (34, 97, 168, 206, 281.2, 354, 396, 477, 561)
    y = row(y, one, ("codice tributo", "mese rif.", "anno", "a debito", "a credito"))
    y = row(y, one, ("4001", "0101", "2025", "1.245,00", ""))
    p.draw_rect((507, y, 561, y + 15), width=0.7)
    p.insert_text((420, y + 10.5), "SALDO (A-B)", fontsize=8)
    p.insert_text((515, y + 10.5), "937,15", fontsize=8)
    y = row(y + 15, (34, 561), ("SEZIONE IMU",))
    y = row(y, two, ("codice ente", "Acc.", "Saldo", "immobili", "tributo", "anno", "a debito", "a credito"))
    y = row(y, two, ("F052", "X", "", "1", "3918", "2026", "418,00", ""))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    t = s._find_tables(0)
    assert len(t) == 1, t
    said = [[(c, s.doc[0].get_text("text", clip=c).split()) for c in r if c] for r in t[0]["rows"]]
    assert [len(r) for r in said] == [1, 2, 1, 5, 5, 2, 1, 8, 8], [len(r) for r in said]
    assert "".join(said[1][1][1]) == "RSSXXX00A00F000X" and said[5][0][1][0] == "SALDO", said
    assert abs(said[8][4][0].x0 - 281.2) < 1 and abs(said[4][3][0].x0 - 285) < 1, said

    d = fitz.open()
    p = d.new_page(width=595, height=842)
    x, frames = 60, []
    for t, key in (("Premi ", 0), ("Win", 1), (" e poi il tasto ", 0), ("Invio", 1), (". Copia queste righe.", 0)):
        w = fitz.get_text_length(t, fontname="helv" if key else "tiro", fontsize=9 if key else 11)
        if key:
            sh = p.new_shape()
            sh.draw_rect((x, 90, x + w + 8, 103), radius=0.2)
            sh.finish(color=(0.5, 0.5, 0.5), width=0.6)
            sh.commit()
            x += 4
        p.insert_text((x, 100), t, fontsize=9 if key else 11, fontname="helv" if key else "tiro")
        x += w + (4 if key else 0)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    found = s.blocks(0)
    b = next(b for b in (found if isinstance(found, list) else found["blocks"]) if "Premi" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("il tasto", "subito dopo anche il tasto"))
    frames = sorted((d["rect"] for d in s.doc[0].get_drawings()), key=lambda r: r.x0)
    words = {w[4].strip("."): w for w in s.doc[0].get_text("words")}
    assert len(frames) == 2, frames
    for r, t in zip(frames, ("Win", "Invio")):
        w = words[t]
        assert abs(w[0] - r.x0 - 4) < 1 and abs(r.x0 + (r.x1 - r.x0) - (w[0] + fitz.get_text_length(t, fontsize=9)) - 4) < 1, (t, r, w)


def t_laboratory_report_and_paper():
    """A table with the names of its groups in coloured rows is whole; in a paper with two columns the table and
    the references do not go side by side in Word, and a first line with an index is of its paragraph."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    cols, y = (49, 206, 282, 397, 547), 170
    grey, dark = (0.8, 0.8, 0.87), (0.2, 0.33, 0.47)
    def row(words, foot, fill=None, whole=False):
        nonlocal y
        for a, b in zip(cols, cols[1:]):
            if fill and not whole:
                p.draw_rect((a, y, b, y + 18), color=None, fill=fill)
            p.draw_rect((a, y + 18, b, y + 18.7), color=None, fill=foot)
        if whole:
            p.draw_rect((cols[0], y, cols[-1], y + 18), color=None, fill=fill)
        for a, t in zip(cols, words):
            p.insert_text((a + 5, y + 12.5), t, fontsize=10)
        y += 18
    row(("Esame", "Risultato", "Unit\u00e0", "Valori"), dark, (0.87, 0.91, 0.95))
    for name, tests in (("EMATOLOGIA", (("Emoglobina", "11,4", "g/dL", "12,0 - 16,0"), ("Piastrine", "245", "10", "150 - 400"))),
                        ("CHIMICA CLINICA", (("Glicemia", "92", "mg/dL", "70 - 100"), ("Creatinina", "0,78", "mg/dL", "0,50 - 0,95")))):
        row((name,), grey, (0.95, 0.97, 0.98), True)
        for t in tests:
            row(t, grey)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    t = s.tables(0)
    assert len(t) == 1 and len(t[0]["rows"]) == 7, t

    d = fitz.open()
    p = d.new_page(width=595, height=842)
    size = lambda t, z=9.5, f="tiro": fitz.get_text_length(t, fontname=f, fontsize=z)
    def lines(x, y, rows, z=9.5, first=0, full=234.0):
        for k, t in enumerate(rows):
            a = x + (first if k == 0 else 0)
            last, words = k == len(rows) - 1, t.split(" ")
            gap = size(" ", z) if last else (full - (a - x) - sum(size(w, z) for w in words)) / (len(words) - 1)
            for w in words:
                p.insert_text((a, y + k * z * 1.32), w + " ", fontsize=z, fontname="tiro")
                a += size(w, z) + gap
    body = ["Clay slopes change quickly after rain, and direct sampling", "is slow. Capacitive sensors are cheap, but their response", "depends on salinity and temperature. This work asks",
            "how much accuracy can be recovered with a simple model."]
    lines(54, 200, body, first=11)
    lines(54, 262, ["Table I lists the sites. Each one had four probes at depths", "of ten, twenty, forty and sixty centimetres, all the year."], first=11)
    lines(54, 302, ["Errors grew when salinity exceeded four units, which agrees", "with earlier findings. A second calibration after six", "months gave no significant change to the three models."], first=11)
    lines(308, 200, ["The quadratic model was the best at two sites out of three.", "The figure shows one storm: the reading rose within twelve", "minutes and fell slowly over the next two days of work."], first=11)
    lines(308, 250, ["A quadratic calibration is enough for most uses. Future", "work will add a correction for salinity and, for the sites", "with more sand than clay, one for the depth of the probe."], first=11)
    p.insert_text((400, 330), "References", fontsize=9.5, fontname="tibo")
    lines(308, 352, ["[1] A. Author, Landslides in clay, J. Example Geol., vol. 12, no. 3,", "pp. 201-215, 2019.", "[2] B. Writer and C. Penn, Salinity and capacitive probes, Sample", "Sens., vol. 7, pp. 44-52, 2021."], z=8.3)
    p.draw_line((54, 360), (288, 360), width=0.9)
    for k, r in enumerate((("Site", "Linear", "Quadratic"), ("Aliano", "5.8", "2.2"), ("Craco", "6.4", "2.5"))):
        for x, t in zip((70, 150, 220), r):
            p.insert_text((x, 371 + 12.5 * k), t, fontsize=8.3, fontname="tiro")
    p.draw_line((54, 374), (288, 374), width=0.6)
    p.draw_line((54, 401), (288, 401), width=0.9)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("articolo.docx"))
    w = Document(P("articolo.docx"))
    said = [q.text for q in w.paragraphs]
    at = lambda t: next(k for k, q in enumerate(said) if t in q)       # noqa: E731
    assert not w.tables and at("Clay slopes") < at("Craco") < at("The quadratic") < at("[1] A. Author"), said
    found = s.blocks(0)
    b = next(b for b in (found if isinstance(found, list) else found["blocks"]) if "Clay slopes" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("Capacitive", "Modern capacitive"))
    left = {w[4]: w[0] for w in s.doc[0].get_text("words") if w[0] < 70 and 185 < w[1] < 250}
    assert "Clay" in left and sum(abs(v - 54) < 1 for v in left.values()) > 2, left


def t_long_lines_and_right_margins():
    """Two long lines that end together by chance are no justified or right-set paragraph; what ends at the right
    margin (a date under a rule, a line under the others of a sender) stays there when it grows."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page(width=595, height=842)
    size = lambda t, z, f="tiro": fitz.get_text_length(t, fontname=f, fontsize=z)
    p.draw_line((63, 105), (533, 105), color=(0, 0, 0), width=1)
    p.insert_text((63, 125), "Prot. n. 6412/V.4", fontsize=10, fontname="tiro")
    date = "Matera, 9 dicembre 2026"
    p.insert_text((533 - size(date, 10), 125), date, fontsize=10, fontname="tiro")
    first = "Si comunica che le classi terze della scuola primaria parteciperanno domani all'uscita"
    second = "didattica prevista dal Piano triennale dell'offerta formativa, secondo il programma che segue"
    p.insert_text((63 + size(second, 11) - size(first, 11), 200), first, fontsize=11, fontname="tiro")
    p.insert_text((63, 216), second, fontsize=11, fontname="tiro")
    p.insert_text((55, 300), "Il Dirigente", fontsize=11, fontname="tiro")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("righe.docx"))
    q = next(q for q in Document(P("righe.docx")).paragraphs if "Si comunica" in q.text)
    assert q.alignment in (None, 0), q.alignment
    found = s.blocks(0)
    b = next(b for b in (found if isinstance(found, list) else found["blocks"]) if "Matera" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("dicembre", "dicembre dell'anno"))
    ends = [w[2] for w in s.doc[0].get_text("words") if w[4] == "2026"]
    assert ends and max(ends) < 534.5, ends


def t_page_of_a_book():
    """Some verses keep their lines in Word, the big first letter of a chapter is one with its word in Excel,
    who said a proverb stays against the right margin, and in the web page every piece begins where it should."""
    import openpyxl
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page(width=420, height=595)
    size = lambda t, z, f="tiro": fitz.get_text_length(t, fontname=f, fontsize=z)
    for y, t in ((90, "L'acqua fa male e il vino fa cantare."), (103, "- proverbio")):
        p.insert_text((375 - size(t, 9, "tiit"), y), t, fontsize=9, fontname="tiit")
    p.insert_text((45, 148), "Q", fontsize=32, fontname="tiro")
    p.insert_text((72, 135), "uell'estate non piovve mai. La terra si era aperta in fessure cos\u00ec", fontsize=10.5, fontname="tiro")
    p.insert_text((72, 151), "larghe che i ragazzi ci perdevano le biglie, e mio nonno diceva", fontsize=10.5, fontname="tiro")
    p.insert_text((45, 167), "che di notte si sentiva respirare, e che a noi non credeva nessuno.", fontsize=10.5, fontname="tiro")
    p.insert_text((45, 183), "Poi vennero i carri, uno dopo l'altro, e nessuno pensava pi\u00f9 al pozzo.", fontsize=10.5, fontname="tiro")
    verses = ["Acqua di maggio, acqua d'argento,", "portami via con un filo di vento;", "acqua d'agosto, acqua di fuoco,", "dura la sete, dura per poco."]
    for k, t in enumerate(verses):
        p.insert_text((85, 215 + 16 * k), t, fontsize=10.5, fontname="tiit")
    p.insert_text((45, 300), "Scrivere a ", fontsize=10.5, fontname="tiro")
    x = 45 + size("Scrivere a ", 10.5)
    p.insert_text((x, 300), "ufficio@comune.example", fontsize=10.5, fontname="cour")
    end = x + size("ufficio@comune.example", 10.5, "cour")
    p.insert_text((end, 300), ").", fontsize=10.5, fontname="tiro")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("libro.docx"))
    said = [t for q in Document(P("libro.docx")).paragraphs for t in q.text.split("\n")]
    assert all(v in said for v in verses), said
    export.to_xlsx(s, P("libro.xlsx"))
    cells = [c for r in openpyxl.load_workbook(P("libro.xlsx")).worksheets[0].iter_rows(values_only=True) for c in r if c]
    assert any(str(c).startswith("Quell'estate non") for c in cells), cells
    s.export_html(P("libro.html"))
    page = open(P("libro.html"), encoding="utf-8").read()
    wide = float(re.search(r"width:([\d.]+)pt\">ufficio@", page).group(1))
    assert abs(wide - (end - x)) < 1.5, wide
    found = s.blocks(0)
    b = next(b for b in (found if isinstance(found, list) else found["blocks"]) if "- proverbio" in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("proverbio", "proverbio lucano"))
    assert max(w[2] for w in s.doc[0].get_text("words") if w[4] == "lucano") < 376.5


def t_press_release_and_accounts():
    """Words set very wide stay so in Word and are words in Excel; boxes with a thicker top have their frame in
    Word; the rows set in under the others of a table stay so in Word and when they change."""
    import openpyxl
    from docx import Document
    from docx.oxml.ns import qn
    from engine import export
    d = fitz.open()
    p = d.new_page()
    f, x = fitz.Font("hebo"), 63.0
    for c, then in zip("COMUNICATO STAMPA", "OMUNICATO STAMPA "):
        p.insert_text((x, 68), c, fontsize=10, fontname="hebo")
        x += f.text_length(c, 10) + 2.25 - (0.74 if c + then in ("AT", "TA", "PA") else 0)
    for k, (a, b) in enumerate((("7", "tappe, da 9 a 21 km"), ("1.240", "iscritti nel 2026"), ("12", "euro a tappa"))):
        r = fitz.Rect(63 + 160 * k, 120, 213 + 160 * k, 178)
        for q, c in (((r.x0, r.y0, r.x1, r.y0 + 3), (0.75, 0.07, 0.12)), ((r.x0, r.y1 - 0.75, r.x1, r.y1), (0.86,) * 3), ((r.x0, r.y0, r.x0 + 0.75, r.y1), (0.86,) * 3), ((r.x1 - 0.75, r.y0, r.x1, r.y1), (0.86,) * 3)):
            p.draw_rect(q, color=None, fill=c)
        p.insert_text((r.x0 + 8, 148), a, fontsize=18, fontname="hebo")
        p.insert_text((r.x0 + 8, 166), b, fontsize=8.5)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("comunicato.docx"))
    w = Document(P("comunicato.docx"))
    head = next(q for q in w.paragraphs if "COMUNICATO" in q.text)
    assert head.runs[0]._r.rPr.find(qn("w:spacing")) is not None and head.text.strip() == "COMUNICATO STAMPA", head._p.xml
    tops = [e.get(qn("w:color")) for t in w.tables for b in t._tbl.iter(qn("w:tcBorders")) for e in b.findall(qn("w:top"))]
    assert tops == ["BF121F"] * 3, tops
    export.to_xlsx(s, P("comunicato.xlsx"))
    assert openpyxl.load_workbook(P("comunicato.xlsx")).worksheets[0]["A1"].value == "COMUNICATO STAMPA"
    d = fitz.open()
    p = d.new_page()
    for y in range(80, 161, 20):
        p.draw_line((60, y), (400, y))
    for x in (60, 260, 400):
        p.draw_line((x, 80), (x, 160))
    for k, (x, a, b) in enumerate(((64, "Spese generali", "2.150,00"), (78, "Compenso", "900,00"), (78, "Assicurazione", "1.250,00"), (64, "Totale", "2.150,00"))):
        p.insert_text((x, 94 + 20 * k), a, fontsize=10)
        p.insert_text((396 - fitz.get_text_length(b, fontsize=10), 94 + 20 * k), b, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("conti.docx"))
    cells = [r.cells[0].paragraphs[0].paragraph_format.left_indent for r in Document(P("conti.docx")).tables[0].rows]
    assert [round(c.pt) if c else 0 for c in cells] == [0, 14, 14, 0], cells
    s.edit_table(0, 0, [{"r": 1, "c": 0, "text": "Compenso amministratore"}])
    assert abs(next(w for w in s.doc[0].get_text("words") if w[4] == "Compenso")[0] - 78) < 1


def t_school_notice_and_foreign_invoice():
    """Who a letter is for, on the right, stays there and keeps its lines, the date at the end of a row grows
    towards the left, pounds and dollars are amounts in Excel, the lines around a small table are as long as it."""
    import openpyxl
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    size = lambda t, z: fitz.get_text_length(t, fontsize=z)
    for y, t in ((50, "Via Parini n. 1 - 75100 Matera - Tel. 0835 000000"), (61, "e-mail: scuola@istruzione.example")):
        p.insert_text((297 - size(t, 8.5) / 2, y), t, fontsize=8.5)
    p.insert_text((60, 100), "Prot. n. 6412", fontsize=10)
    date = "Matera, 9 dicembre 2026"
    p.insert_text((535 - size(date, 10), 100), date, fontsize=10)
    for k, t in enumerate(("Ai genitori degli alunni", "delle classi terze", "Ai docenti", "e p.c. al D.S.G.A.")):
        p.insert_text((322, 130 + 14 * k), t, fontsize=10)
    p.insert_text((60, 210), "Si comunica che le classi terze della scuola primaria parteciperanno all'uscita didattica", fontsize=11.7)
    p.insert_text((60, 225), "prevista dal piano dell'offerta formativa, secondo il programma che segue questa pagina.", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("circolare.docx"))
    ps = [q for q in Document(P("circolare.docx")).paragraphs if q.text.strip()]
    to = next(q for q in ps if q.text.startswith("Ai genitori"))
    assert to.text.split("\n")[0] == "Ai genitori degli alunni" and to.paragraph_format.left_indent.pt > 200, [q.text for q in ps]
    assert not any("0835 000000 e-mail" in q.text for q in ps), [q.text for q in ps]
    found = s.blocks(0)
    b = next(b for b in (found if isinstance(found, list) else found["blocks"]) if date in b["text"])
    s.edit_block(0, b["bbox"], b["text"].replace("dicembre", "dicembre dell'anno"))
    assert max(w[2] for w in s.doc[0].get_text("words") if w[4] == "2026") < 536.5
    d = fitz.open()
    p = d.new_page()
    for k, row in enumerate((("Website", "1", "\u00a31,950.00"), ("Photos", "36", "\u00a3450"), ("Hosting", "6", "$42.50"))):
        for x, t in zip((50, 300, 400), row):
            p.insert_text((x, 80 + 20 * k), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_xlsx(s, P("invoice.xlsx"))
    said = [r[-1] for r in openpyxl.load_workbook(P("invoice.xlsx")).worksheets[0].iter_rows(values_only=True)]
    assert said == [1950, 450, 42.5], said


def t_lease_and_data_sheet():
    """The curves of a chart over a grid stay in Word with their numbers, the rows under a coloured header
    (each just a line at its foot) are of its table, the lines to sign on are side by side, a name in bold
    cut by the end of the line does not cut the paragraph."""
    import openpyxl
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    xs, y = (40, 180, 300, 420), 60
    for a, b in zip(xs, xs[1:]):
        p.draw_rect((a, y, b, y + 20), color=None, fill=(0.2, 0.55, 0.76))
    for x, t in zip(xs, ("Modello", "kW", "HP")):
        p.insert_text((x + 6, y + 14), t, fontsize=10, color=(1, 1, 1))
    for k, row in enumerate((("PX-8", "0,55", "0,75"), ("PX-12", "0,75", "1"), ("PX-16", "1,1", "1,5"))):
        for a, b, t in zip(xs, xs[1:], row):
            p.insert_text((a + 6, y + 34 + 20 * k), t, fontsize=10)
            p.draw_rect((a, y + 39.4 + 20 * k, b, y + 40 + 20 * k), color=None, fill=(0.8, 0.85, 0.86))
    sh = p.new_shape()
    for k in range(4):
        sh.draw_line((60, 200 + 30 * k), (400, 200 + 30 * k))
    sh.finish(color=(0.87, 0.87, 0.87))
    sh.draw_bezier((60, 202), (180, 210), (300, 240), (380, 285))
    sh.finish(color=(0.04, 0.23, 0.36), width=1.5, closePath=False)
    sh.commit()
    for k in range(4):
        p.insert_text((42, 203 + 30 * k), str(100 - 25 * k), fontsize=7)
        p.insert_text((60 + 100 * k, 301), str(k), fontsize=7)
    p.insert_text((384, 287), "/16", fontsize=7)
    x = 40
    for t, f in (("Tra il sig. ", "helv"), ("Donato Lacava", "hebo"), (", nato a Pisticci il 4 marzo 1961, di seguito locatore, e la sig.ra ", "helv"), ("Irene", "hebo")):
        p.insert_text((x, 360), t, fontsize=10, fontname=f)
        x += fitz.get_text_length(t, fontname=f, fontsize=10)
    p.insert_text((40, 374), "Montemurro", fontsize=10, fontname="hebo")
    p.insert_text((40 + fitz.get_text_length("Montemurro", fontname="hebo", fontsize=10), 374), ", nata a Matera il 21 luglio 1990, di seguito conduttrice,", fontsize=10)
    for a, t in ((40, "Il locatore"), (320, "La conduttrice")):
        p.draw_line((a, 440), (a + 180, 440))
        p.insert_text((a + 60, 452), t, fontsize=9)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    found = s.blocks(0)
    said = [b["text"] for b in (found if isinstance(found, list) else found["blocks"])]
    assert any("Irene" in t and "Montemurro" in t for t in said), said
    export.to_xlsx(s, P("scheda.xlsx"))
    rows = list(openpyxl.load_workbook(P("scheda.xlsx")).worksheets[0].iter_rows(values_only=True))
    assert len(rows) == 4 and rows[3] == ("PX-16", 1.1, 1.5), rows
    export.to_docx(s, P("scheda.docx"))
    w = Document(P("scheda.docx"))
    assert w.element.xml.count("<pic:pic") == 1 and not any(q.text.strip() in ("100", "75", "/16") for q in w.paragraphs), [q.text for q in w.paragraphs]
    names = [[c.text.strip() for c in r.cells if c.text.strip()] for t in w.tables for r in t.rows]
    assert ["Il locatore", "La conduttrice"] in names, names


def t_payslip_and_menu():
    """Codes with and without zeros in front stay codes in Excel; a longer text starts where the old one did
    in a tall cell; two lists side by side whose rows drift apart are read one after the other."""
    import openpyxl
    from engine import export, looks
    d = fitz.open()
    p = d.new_page()
    xs, ys = (40, 90, 250, 340), (100, 118, 136, 154, 260)
    for y in ys:
        p.draw_line((xs[0], y), (xs[-1], y))
    for x in xs:
        p.draw_line((x, ys[0]), (x, ys[-1]))
    for y, row in zip(ys, (("Voce", "Descrizione", "Importo"), ("0010", "Retribuzione", "1.989,34"), ("4000", "Contributo", "198,23"), ("5210", "Addizionale regionale", "22,16"))):
        for x, t in zip(xs, row):
            p.insert_text((x + 4, y + 13), t, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_xlsx(s, P("busta.xlsx"))
    rows = list(openpyxl.load_workbook(P("busta.xlsx")).worksheets[0].iter_rows(values_only=True))
    assert [r[0] for r in rows[1:]] == ["0010", "4000", "5210"] and rows[2][2] == 198.23, rows
    s.edit_table(0, 0, [{"r": 3, "c": 1, "text": "Addizionale regionale e comunale della Basilicata"}])
    at = [w for w in s.doc[0].get_text("words") if w[4] in ("Addizionale", "5210")]
    assert len(at) == 2 and abs(at[0][1] - at[1][1]) < 2, at
    d = fitz.open()
    p = d.new_page()
    left = [(110 + 14.5 * k, f"Piatto {k + 1}") for k in range(10)]
    right = [(110 + 14.5 * k + (0, 0, 0, 1.9, 2.5, 5, 7, 9, 11.5, 12.3)[k], f"Vino {k + 1}") for k in range(10)]
    for x, side in ((45, left), (314, right)):
        for y, t in side:
            p.insert_text((x, y), t, fontsize=10)
            p.insert_text((x + 200, y), "9,00", fontsize=10)
    said = [q.split("\t")[0] for q in looks.page_text(p).split("\n")]
    assert said == [t for _, t in left + right], said


def t_bill_and_rules():
    """The bars of a chart drawn one by one are a picture with their numbers; an address beside a letterhead
    stays together; highlighted words are written once; two lines near something larger are two rows in Excel."""
    import openpyxl
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    p.insert_text((40, 52), "AcquaViva", fontsize=20, fontname="hebo")
    p.insert_text((40, 66), "Servizio idrico integrato", fontsize=9.5)
    for y, t in ((41, "Gentile cliente"), (52, "GRIECO MARIA"), (63, "Via dei Mulini 7"), (74, "75019 Tricarico (MT)")):
        p.insert_text((555 - fitz.get_text_length(t, fontsize=9.5), y), t, fontsize=9.5)
    p.insert_text((40, 100), "Periodo: 1 agosto - 30 novembre 2026", fontsize=9.5)
    p.insert_text((40, 111), "Codice cliente: 0044 1182 90", fontsize=9.5)
    p.insert_text((470, 111), "\u20ac 87,46", fontsize=22, fontname="hebo")
    for k, (n, h) in enumerate(((36, 40), (44, 52), (31, 34), (50, 60), (41, 48))):
        x = 40 + 100 * k
        p.draw_rect((x, 290 - h, x + 90, 290), color=None, fill=(0.49, 0.72, 0.91))
        p.insert_text((x + 40, 287 - h), str(n), fontsize=7.5)
        p.insert_text((x + 30, 299), f"mese {k + 1}", fontsize=7.5)
    p.draw_rect((38, 290, 532, 290.8), color=None, fill=(0.5, 0.5, 0.5))
    text = "Ogni socio prende in prestito fino a cinque volumi per trenta giorni, e li riporta in orario."
    a, b = (40 + fitz.get_text_length(text[:text.index(q)], fontsize=11) for q in ("cinque", " per"))
    p.draw_rect((a, 340, b, 353), color=None, fill=(1, 0.95, 0.66))
    p.insert_text((40, 350), text, fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("bolletta.docx"))
    w = Document(P("bolletta.docx"))
    said = [q.text for t in w.tables for r in t.rows for c in r.cells for q in c.paragraphs] + [q.text for q in w.paragraphs]
    assert w.element.xml.count("<pic:pic") == 1 and "44" not in said and sum("cinque volumi" in q for q in said) == 1, said
    at = said.index("GRIECO MARIA") if "GRIECO MARIA" in said else -1
    assert at >= 0 and "Via dei Mulini 7" in said[at + 1:at + 3] or any("GRIECO MARIA\nVia dei Mulini 7" in q for q in said), said
    export.to_xlsx(s, P("bolletta.xlsx"))
    rows = [[c for c in r if c is not None] for r in openpyxl.load_workbook(P("bolletta.xlsx")).worksheets[0].iter_rows(values_only=True)]
    assert any("Periodo: 1 agosto - 30 novembre 2026" in r for r in rows) and any("Codice cliente: 0044 1182 90" in r for r in rows), rows


def t_curriculum_timetable():
    """A cell with stripes does not make a scan of its page, a row of cells with two lines each is a line of
    text, the dots drawn before the items follow them, a strip from the top of the page begins there in Word."""
    from docx import Document
    from engine import export, looks
    d = fitz.open()
    p = d.new_page()
    xs, ys = (40, 120, 240, 360), (100, 130, 160, 190)
    for y in ys:
        p.draw_line((40, y), (360, y), width=0.7)
    for x in xs:
        p.draw_line((x, 100), (x, 190), width=0.7)
    for y, row in zip(ys, (("Ora", "Lunedì", "Martedì"), ("8:10", "Italiano/Guida", "Matematica/Rizzi"), ("9:10", "", "Arte/Sole"))):
        for x, t in zip(xs, row):
            for k, q in enumerate(t.split("/")):
                p.insert_text((x + 4, y + 12 + 11 * k), q, fontsize=10 - 2 * k)
    im, pat = d.get_new_xref(), d.get_new_xref()
    d.update_object(im, "<</Type/XObject/Subtype/Image/Width 700/Height 500/ColorSpace/DeviceGray/BitsPerComponent 8>>")
    d.update_stream(im, bytes([200, 255]) * 175000)
    d.update_object(pat, f"<</Type/Pattern/PatternType 1/PaintType 1/TilingType 1/BBox[0 0 595 842]/XStep 595/YStep 842/Resources<</XObject<</I {im} 0 R>>>>>>")
    d.update_stream(pat, b"q 595 0 0 842 0 0 cm /I Do Q")
    kind, val = d.xref_get_key(p.xref, "Resources")
    d.xref_set_key(int(val.split()[0]) if kind == "xref" else p.xref, "Pattern" if kind == "xref" else "Resources/Pattern", f"<</P1 {pat} 0 R>>")
    n = p.get_contents()[0]
    d.update_stream(n, b"q /Pattern cs /P1 scn 121 653 118 28 re f Q\n" + d.xref_stream(n))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    p = s.doc[0]
    assert p.get_image_info() and not s._is_scan(p)
    t = looks.page_text(p).split("\n")
    assert t == ["Ora\tLunedì\tMartedì", "8:10\tItaliano Guida\tMatematica Rizzi", "9:10\t\tArte Sole"], t
    export.to_docx(s, P("orario.docx"))
    w = Document(P("orario.docx"))
    assert len(w.tables) == 1 and not w.inline_shapes, len(w.inline_shapes)

    d = fitz.open()
    p = d.new_page()
    p.draw_rect((0, 0, 170, 842), color=None, fill=(0.14, 0.22, 0.3))
    p.insert_text((20, 60), "CONTATTI", fontsize=11, color=(1, 1, 1))
    for y, t in ((100, "registrazione di tutte le fatture del mese,"), (114, "liquidazioni e rapporti con il commercialista")):
        p.draw_oval((200, y - 5, 203, y - 2), color=None, fill=(0, 0, 0))
        p.insert_text((211, y), t, fontsize=10)
    raw = d.tobytes()
    def dots(change):
        s = Session()
        s.open_bytes(raw, "x.pdf")
        b = next(b for b in s.blocks(0)["blocks"] if b["text"].startswith("registrazione"))
        s.edit_block(0, b["id"], change(b["text"]))
        rows = [round(l["bbox"][3]) for b in s.doc[0].get_text("dict")["blocks"] for l in b["lines"] if l["bbox"][0] > 190]
        return [round(r.y1) for r, _ in looks.drawn_bullets(s.doc[0])], rows
    assert dots(lambda t: t.split("\n")[0])[0] == [98]
    assert sorted(dots(lambda t: t + "\nprima nota")[0])[:2] == [98, 112] and len(dots(lambda t: t + "\nprima nota")[0]) == 3
    at, _ = dots(lambda t: t.replace("mese,", "mese, con il controllo dei pagamenti in arrivo da tutte le banche e degli insoluti,"))
    assert len(at) == 2 and max(at) > 120, at
    s = Session()
    s.open_bytes(raw, "x.pdf")
    export.to_docx(s, P("curriculum.docx"))
    w = Document(P("curriculum.docx"))
    assert w.sections[0].top_margin == 0 and w.tables[0].rows[0].height.pt > 800, w.tables[0].rows[0].height.pt


def t_delivery_note_survey_poster():
    """A tall row without lines between the goods is a row for each; the bar beside a title and the colour of
    the sheet go to Word; a label on a slant stays so; small capitals are what is seen."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    xs = (40, 100, 380, 420, 500)
    for y in (100, 116, 300):
        p.draw_line((40, y), (500, y), width=0.7)
    for x in xs:
        p.draw_line((x, 100), (x, 300), width=0.7)
    for x, t in zip(xs, ("Codice", "Descrizione dei beni", "U.M.", "Quantità")):
        p.insert_text((x + 4, 111), t, fontsize=8, fontname="hebo")
    for y, row in ((130, ("OL-500", "Olio extravergine di oliva, bottiglia da mezzo litro", "pz", "120")), (143, ("", "Lotto M26-11, da consumarsi entro il giugno 2028", "", "")),
                   (160, ("OL-5L", "Olio extravergine di oliva, latta", "pz", "12")), (177, ("OLIVE", "Olive infornate", "pz", "48"))):
        for x, t in zip(xs, row):
            p.insert_text((x + 4, y), t, fontsize=10, fontname="heit" if t.startswith("Lotto") else "helv")
    p.draw_rect((40, 340, 43, 356), color=None, fill=(0.3, 0.3, 0.3))
    p.insert_text((50, 352), "2. Stato dei luoghi", fontsize=12, fontname="hebo")
    p.insert_text((40, 380), "L'edificio, di due piani, sta in fondo alla via.", fontsize=11)
    p.draw_rect((40, 410, 118, 426), color=None, fill=(0.06, 0.46, 0.26))
    p.insert_text((44, 422), "IMPORTANTE", fontsize=11, color=(1, 1, 1))
    p.insert_text((124, 422), "Il ritiro chiude alle 18 in punto.", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    c = s.table_cells(0, 0)["cells"]
    assert [r[3] for r in c] == ["Quantità", "120", "12", "48"] and "Lotto" in c[1][1], c
    t = [b["text"] for b in s.blocks(0)["blocks"]]
    assert not any("litro Lotto" in q for q in t), t
    export.to_docx(s, P("ddt.docx"))
    w = Document(P("ddt.docx"))
    q = next(q for q in w.paragraphs if "Stato dei luoghi" in q.text)
    assert "<w:left " in q._p.xml and "4C4C4C" in q._p.xml.upper().replace("4D4D4D", "4C4C4C"), q._p.xml
    q = next(q for q in w.paragraphs if "IMPORTANTE" in q.text)
    assert "w:shd" in q.runs[0]._r.xml and "w:shd" not in q.runs[-1]._r.xml, q._p.xml

    d = fitz.open()
    p = d.new_page()
    p.draw_rect(p.rect, color=None, fill=(1, 0.96, 0.88))
    lean = fitz.Matrix(1, 0, 0, 1, 0, 0).prerotate(3)
    p.insert_text((150, 200), "12 LUGLIO 2026, ORE 20", fontsize=22, morph=(fitz.Point(150, 200), lean))
    p.draw_circle((200, 300), 30, color=None, fill=(1, 0.7, 0))
    p.insert_text((200 - fitz.get_text_length("ingresso", fontsize=11) / 2, 346), "ingresso", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    for was, new in (("12 LUGLIO", "12 LUGLIO 2026, ORE 21"), ("ingresso", "ingresso libero")):
        s.edit_block(0, next(b for b in s.blocks(0)["blocks"] if b["text"].startswith(was))["id"], new)
    ls = {"".join(q["text"] for q in l["spans"]).strip(): l for b in s.doc[0].get_text("dict")["blocks"] for l in b["lines"]}
    l, m = ls["12 LUGLIO 2026, ORE 21"], ls["ingresso libero"]
    was = fitz.open(stream=d.tobytes())[0].get_text("dict")["blocks"][0]["lines"][0]["dir"]
    assert abs(l["dir"][1]) > 0.04 and abs(l["dir"][1] - was[1]) < 0.002, (l["dir"], was)
    assert abs(m["bbox"][0] + m["bbox"][2] - 400) < 2, m["bbox"]
    export.to_docx(s, P("manifesto.docx"))
    w = Document(P("manifesto.docx"))
    assert 'w:background w:color="FFF5E0"' in w.element.xml and "displayBackgroundShape" in w.settings.element.xml

    d = fitz.open()                                         # as a browser prints small capitals
    p = d.new_page()
    p.insert_text((60, 100), "R", fontsize=15)
    p.insert_text((71, 100), "ELAZIONE", fontsize=10.5)
    n = p.get_contents()[-1]
    at = d.xref_stream(n)
    d.update_stream(n, b"/Span<</ActualText<FEFF" + "elazione".encode("utf-16-be").hex().encode() + b">>>BDC\n" + at + b"\nEMC\n")
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    b = s.blocks(0)["blocks"][0]
    assert "ELAZIONE" in b["text"], b["text"]
    s.edit_block(0, b["id"], b["text"].replace("ELAZIONE", "ELATORE"))
    assert s.doc[0].get_text().split() == ["RELATORE"] or "".join(s.doc[0].get_text().split()) == "RELATORE", s.doc[0].get_text()


def t_shares_programme_declaration():
    """A striped table with lines under its rows only is one table with those lines; a blank filled in is
    underlined; a band whose colour fades is a band; the empty rows of a form are fields."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    xs, head, stripe = (62, 90, 250, 330, 420), (0.2, 0.29, 0.37), (0.95, 0.96, 0.97)
    for x0, x1 in zip(xs, xs[1:]):
        p.draw_rect((x0, 60, x1, 76), color=None, fill=head)
        for y in (96, 136):
            p.draw_rect((x0, y, x1, y + 20), color=None, fill=stripe)
        for y in (96, 116, 136):
            p.draw_line((x0, y), (x1, y), width=0.5, color=(0.7, 0.7, 0.7))
        p.draw_line((x0, 156), (x1, 156), width=1.5, color=head)
    for x, t in zip(xs, ("Int.", "Condomino", "Scale", "Saldo")):
        p.insert_text((x + 4, 71), t, fontsize=8, color=(1, 1, 1))
    for y, row in ((90, ("1", "Abate Maria", "72,00", "103,60")), (110, ("2", "Bruno Vito", "80,40", "5,22")), (130, ("3", "Calciano Rosa", "88,80", "-8,56")),
                   (150, ("4", "Di Lecce Pina", "97,20", "93,36")), (170, ("", "", "338,40", "193,62"))):
        for x, t in zip(xs, row):
            p.insert_text((x + 4, y), t, fontsize=10)
    p.insert_text((66, 170), "Totali", fontsize=10, fontname="hebo")
    p.insert_text((62, 230), "Il sottoscritto", fontsize=11)
    p.insert_text((134, 230), "Rocco Pace", fontsize=11)
    p.draw_line((132, 234), (330, 234), width=0.7)
    for y in (300, 318, 336):
        p.draw_line((62, y), (420, y), width=0.7)
    for x in (62, 90, 300, 420):
        p.draw_line((x, 300), (x, 336), width=0.7)
    for x, t in ((66, "N."), (94, "Cognome e nome"), (304, "Rapporto")):
        p.insert_text((x, 313), t, fontsize=10)
    p.insert_text((66, 331), "1", fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    c = s.table_cells(0, 0)["cells"]
    assert len(s.tables(0)) == 2 and len(c) == 6 and c[1][1] == "Abate Maria" and c[5][0] == "Totali", c
    export.to_docx(s, P("riparto.docx"))
    w = Document(P("riparto.docx"))
    xml = w.tables[0].cell(2, 1)._tc.xml
    assert 'w:fill="F2F5F7"' in xml and '<w:left w:val="nil"/>' in xml and '<w:top w:val="single"' in xml, xml
    runs = [r for q in w.paragraphs for r in q.runs]
    assert any(r.text.strip() == "Rocco Pace" and r.underline for r in runs) and any("____" in r.text for r in runs), [r.text for r in runs]
    names = [f["name"] for f in s.detect_fields()["fields"]]
    assert "Cognome e nome 1" in names and "Rapporto 1" in names, names
    from engine import zones
    d = fitz.open()
    p = d.new_page()
    f = d.get_new_xref()
    d.update_object(f, "<</FunctionType 2/Domain[0 1]/C0[0 .3 .4]/C1[.1 .6 .4]/N 1>>")
    g = d.get_new_xref()
    d.update_object(g, f"<</ShadingType 2/ColorSpace/DeviceRGB/Coords[0 0 595 0]/Function {f} 0 R/Extend[true true]>>")
    p.insert_text((60, 60), "Giornate dell'olio", fontsize=24, color=(1, 1, 1))
    res = d.xref_get_key(p.xref, "Resources")
    d.xref_set_key(int(res[1].split()[0]) if res[0] == "xref" else p.xref, "Shading" if res[0] == "xref" else "Resources/Shading", f"<</S1 {g} 0 R>>")
    n = p.get_contents()[0]
    d.update_stream(n, b"q 0 742 595 100 re W n /S1 sh Q\n" + d.xref_stream(n))
    box = [b for b in zones.panels(d[0], []) if b["fill"]]
    assert len(box) == 1 and box[0]["bbox"].width > 590 and abs(box[0]["bbox"].height - 100) < 3 and box[0]["fill"][1] > box[0]["fill"][0], box


def t_specification_and_formal_notice():
    """The words of an item stay as far from its sign as they were, a paragraph with its first line set in
    is one and keeps its left side, short lines ended by hand stay lines, a table has no row more."""
    d = fitz.open()
    p = d.new_page()
    p.insert_text((62, 80), "Raccomandata a/r", fontsize=11)
    p.insert_text((62, 95), "anticipata via e-mail", fontsize=11)
    p.insert_text((92, 140), "In nome e per conto del mio assistito, che sottoscrive la presente per ratifica,", fontsize=11)
    p.insert_text((62, 160), "espongo quanto segue sui lavori sospesi senza alcuna giustificazione fino a oggi.", fontsize=11)
    for y, sign, t in ((210, "\u2022", "sfalcio dei prati ogni quindici giorni da aprile a ottobre;"),
                       (225, "\u2022", "potatura delle siepi due volte l'anno, con raccolta e trasporto a discarica del"),
                       (240, "", "materiale di risulta;"), (255, "\u2022", "pulizia dei vialetti.")):
        if sign:
            p.insert_text((62, y), sign, fontsize=11)
        p.insert_text((80, y), t, fontsize=11)
    for y in (300, 320, 340):
        p.draw_line((62, y), (400, y), width=0.7)
    for x in (62, 230, 400):
        p.draw_line((x, 300), (x, 340), width=0.7)
    for x, y, t in ((66, 314, "Voce"), (234, 314, "Importo"), (66, 334, "Prati"), (234, 334, "1.200,00")):
        p.insert_text((x, y), t, fontsize=10)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    assert [len(t["rows"]) for t in s.tables(0)] == [2]
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    assert any("Raccomandata a/r\nanticipata" in t for t in said) and any("ratifica, espongo" in t for t in said), said
    b = next(b for b in s.blocks(0)["blocks"] if "ratifica" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("alcuna giustificazione", "motivo"))
    b = next(b for b in s.blocks(0)["blocks"] if "siepi" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("due volte", "tre volte"))
    at = {w[4]: w[0] for w in s.doc[0].get_text("words")}
    assert abs(at["In"] - 92) < 1 and abs(at["espongo"] - 62) < 1, at
    assert abs(at["potatura"] - 80) < 1.5 and abs(at["materiale"] - 80) < 1.5 and "tre" in at, at
    s.edit_table(0, 0, [{"r": 1, "c": 1, "text": "1.350,00"}])
    assert s.table_cells(0, 0)["cells"][1][1] == "1.350,00"      # (what was read before is not said again)


def t_ticket_label_minutes():
    """The square code in the frame of a ticket is a picture, a thick bar a thick line, what a line divides
    is two texts; an amount with its unit grows to the left; "oltre / IVA" is one sentence."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    p.draw_rect((50, 40, 545, 240), color=(0.6, 0.6, 0.6), width=0.8)
    p.insert_text((62, 70), "Biglietto regionale", fontsize=14)
    for x, y in ((0, 0), (3, 0), (1, 1), (4, 1), (0, 2), (2, 2), (4, 3), (1, 4), (3, 4)):
        p.draw_rect((62 + x * 8, 100 + y * 8, 70 + x * 8, 108 + y * 8), color=None, fill=(0, 0, 0))
    p.insert_text((130, 110), "Va mostrato al personale insieme a un documento.", fontsize=9)
    p.insert_text((62, 300), "Valori nutrizionali", fontsize=15)
    p.draw_rect((62, 306, 260, 311), color=None, fill=(0, 0, 0))
    p.insert_text((62, 321), "Valori medi per 100 g", fontsize=8.4)
    p.draw_line((62, 324), (260, 324), width=0.7)
    p.insert_text((62, 334), "Energia", fontsize=10, fontname="hebo")
    for y, t, v in ((350, "Grassi", "0,3 g"), (366, "Carboidrati", "15,4 g"), (382, "Sale", "0,45 g")):
        p.insert_text((62, y), t, fontsize=10)
        p.insert_text((260 - fitz.get_text_length(v, fontsize=10), y), v, fontsize=10)
    p.insert_text((62, 450), "L'assemblea sceglie il preventivo della ditta Edil Basento per 24.800,00 euro, oltre", fontsize=11)
    p.insert_text((62, 467), "IVA, con tre rate.", fontsize=11)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("biglietto.docx"))
    w = Document(P("biglietto.docx"))
    assert len(w.inline_shapes) == 1 and abs(w.inline_shapes[0].width.pt - 40) < 3, [q.width.pt for q in w.inline_shapes]
    assert 'w:sz="40"' in w.element.xml
    said = [b["text"] for b in s.blocks(0)["blocks"]]
    assert "Energia" in said and any("oltre IVA" in t for t in said), said
    b = next(b for b in s.blocks(0)["blocks"] if "0,3 g" in b["text"])
    s.edit_block(0, b["id"], b["text"].replace("0,3 g", "1.210,3 g"))
    q = next(q for q in s.doc[0].get_text("words") if q[4] == "1.210,3")
    assert abs(max(r[2] for r in s.doc[0].get_text("words") if r[4] == "g" and abs(r[1] - q[1]) < 3) - 260) < 1.5, q


def t_receipt_estimate_coupon():
    """What is written across the page or upwards has its place in Word, a pale colour stays pale, a coupon
    drawn with four lines is a box, an amount stays on the row of the first of two lines, wide letters stay wide."""
    from docx import Document
    from engine import export
    d = fitz.open()
    p = d.new_page()
    p.insert_text((62, 80), "Ricevuta n. 37", fontsize=16)
    p.insert_text((500, 80), "450,00", fontsize=12)
    x = 200
    for c in "LOCANDINA":
        p.insert_text((x, 120), c, fontsize=16)
        x += fitz.get_text_length(c, fontsize=16) + 2
    p.insert_text((62, 160), "Finestra in PVC a due ante", fontsize=11)
    p.insert_text((62, 172), "120 x 140 cm, vetro basso emissivo", fontsize=8.8, color=(0.5, 0.5, 0.5))
    p.insert_text((380, 160), "4", fontsize=11)
    p.insert_text((480, 160), "1.368,00", fontsize=11)
    p.insert_text((62, 210), "Nota appena visibile", fontsize=11, fill_opacity=0.4)
    p.insert_text((240, 230), "COPIA", fontsize=50, color=(0.8, 0, 0), fill_opacity=0.2, morph=(fitz.Point(240, 230), fitz.Matrix(20)))
    p.insert_text((40, 500), "BILANCIO 2026", fontsize=14, rotate=90)
    for a, b in (((62, 300), (300, 300)), ((62, 360), (300, 360)), ((62, 300), (62, 360)), ((300, 300), (300, 360))):
        p.draw_line(a, b, width=0.7, dashes="[3 2]")
    p.insert_text((140, 335), "Biglietto 0001", fontsize=12)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("ricevuta.docx"))
    w = Document(P("ricevuta.docx"))
    said, xml = [q.text for q in w.paragraphs], w.element.xml
    assert "Ricevuta n. 37\t450,00" in said and any(t.startswith("Finestra in PVC a due ante\t4\t1.368,00") for t in said), said
    assert 'string="COPIA"' in xml and "rotation:340" in xml and 'vert="vert270"' in xml and not any("COPIA" in t for t in said), said
    assert "LOCANDINA" in said and '<w:spacing w:val="40"/>' in xml, said
    pale = [r.font.color.rgb for q in w.paragraphs for r in q.runs if "appena" in r.text]
    assert pale and min(pale[0]) > 140, pale
    assert any("Biglietto 0001" in c.text for t in w.tables for r in t.rows for c in r.cells) and "w:tcBorders" in xml, said
    lines = s._text_apart(0)[1]
    assert lines[0]["runs"][0][0].strip() in ("COPIA", "Nota appena visibile") and any(q["runs"][0][0] == "COPIA" for q in lines[:2]), [q["runs"][0] for q in lines]


def t_thesis_leaflet_questionnaire():
    """A formula and a scheme with arrows are pictures, the circles to tick are there, coloured parts that
    touch stay side by side on one page, the notes at the foot of a page are a line each."""
    from docx import Document
    from engine import export

    def word(d):
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        export.to_docx(s, P("tesi.docx"))
        return s, Document(P("tesi.docx"))
    long = "La portata che attraversa un terreno dipende dalla sua permeabilità e dal gradiente."
    d = fitz.open()
    p = d.new_page()
    p.insert_text((62, 100), long, fontsize=11)
    p.insert_text((240, 160), "Q = k A", fontsize=12)
    p.insert_text((288, 152), "h", fontsize=12)
    p.insert_text((295, 155), "1", fontsize=8)
    p.draw_line((284, 157), (304, 157), width=0.7)
    p.insert_text((291, 169), "L", fontsize=12)
    p.insert_text((62, 210), long, fontsize=11)
    for y, t in ((250, "Richiesta"), (330, "Controllo")):
        p.draw_rect((200, y, 340, y + 36), color=(0, 0, 0), fill=(0.93, 0.93, 1))
        p.insert_text((235, y + 22), t, fontsize=10)
    p.draw_line((270, 286), (270, 328))
    p.draw_polyline([(267, 322), (273, 322), (270, 329)], color=None, fill=(0, 0, 0), closePath=True)
    for k, t in enumerate(("Il personale", "I tempi di attesa")):
        p.insert_text((62, 430 + k * 24), t, fontsize=11)
        for x in (320, 370, 420):
            p.draw_circle((x, 426 + k * 24), 5.5, color=(0.2, 0.2, 0.2), width=0.75)
    p.draw_line((62, 700), (530, 700), width=0.7)
    for k, t in enumerate((" H. Darcy, Les fontaines publiques, Parigi 1856, p. 590.", " Si veda anche K. Terzaghi, Vienna 1925, alla pagina 12.")):
        p.insert_text((62, 709 + k * 12), str(k + 1), fontsize=6)
        p.insert_text((66, 713 + k * 12), t, fontsize=9)
    s, w = word(d)
    said = [q.text for q in w.paragraphs]
    assert len(w.inline_shapes) == 2 and said.count(long) == 2 and not any("Q =" in t or "Richiesta" in t for t in said), (len(w.inline_shapes), said)
    assert [t.count("○") for t in said if "○" in t] == [3, 3], said
    assert sum("Darcy" in t for t in said) == 1 and not any("Darcy" in t and "Terzaghi" in t for t in said), said
    assert not any("Darcy" in line and "Terzaghi" in line for b in s.blocks(0)["blocks"] for line in b["text"].split("\n"))

    d = fitz.open()                                 # a leaflet folded in three
    p = d.new_page(width=842, height=595)
    p.draw_rect((281, 0, 561, 595), color=None, fill=(0, 0.6, 0.3))
    p.draw_rect((561, 0, 842, 595), color=None, fill=(0.8, 0.9, 1))
    for x, t in ((30, "Chi siamo"), (310, "Escursioni"), (590, "Pollino a piedi")):
        p.insert_text((x, 60), t, fontsize=16)
        p.insert_text((x, 90), "Con guide esperte dal 1998", fontsize=10)
    w = word(d)[1]
    assert [c.text.split("\n")[0] for c in w.tables[0].rows[0].cells if c.text.strip()] == ["Chi siamo", "Escursioni", "Pollino a piedi"]
    sec = w.sections[0]
    assert w.tables[0].rows[0].height < sec.page_height - sec.top_margin - sec.bottom_margin

    d = fitz.open()                                 # the columns of an article, one with a small table in it
    p = d.new_page()
    text = "Il peperone di Senise è coltivato nella valle del Sinni da almeno tre secoli e la scarsità d'acqua degli ultimi anni impone di rivedere le tecniche irrigue finora usate. "
    p.insert_textbox((50, 120, 285, 260), text * 2, fontsize=10)
    p.insert_textbox((310, 120, 545, 200), text, fontsize=10)
    for y in (210, 224, 262):
        p.draw_line((340, y), (510, y), width=0.7)
    for k, (a, b) in enumerate((("Regime", "Resa"), ("Goccia", "34,0"), ("Scorrimento", "28,1"))):
        p.insert_text((345, 220 + k * 16), a, fontsize=9)
        p.insert_text((450, 220 + k * 16), b, fontsize=9)
    p.insert_textbox((310, 275, 545, 360), text, fontsize=10)
    w = word(d)[1]
    said = [q.text for q in w.paragraphs]
    assert not w.tables and [t[:11] for t in said if len(t) > 100] and said.index(next(t for t in said if "Regime" in t)) > 0, said


def t_scan_not_read():
    """A scan with a table that nobody read goes in Word as the picture of the page: the table is not lost."""
    from docx import Document
    from engine import export
    a = fitz.open()
    p = a.new_page()
    p.insert_text((60, 80), "Allegato A, scadenzario delle rate", fontsize=12)
    for k in range(7):
        p.draw_line((60, 120 + k * 22), (520, 120 + k * 22), width=1)
        p.insert_text((70, 135 + k * 22), f"Rata {k + 1}", fontsize=11) if k < 6 else None
    for x in (60, 210, 360, 520):
        p.draw_line((x, 120), (x, 252), width=1)
    d = fitz.open()
    d.new_page().insert_image((0, 0, 595, 842), stream=p.get_pixmap(dpi=150).tobytes("png"))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    export.to_docx(s, P("nonletta.docx"))
    shapes = Document(P("nonletta.docx")).inline_shapes
    assert len(shapes) == 1 and shapes[0].height.pt > 400, [(q.width.pt, q.height.pt) for q in shapes]


def t_mono_font_of_a_browser():
    """A word in a font with letters all as wide, embedded without the widths of the letters not used (as
    Chrome does): written again it has its letters one after the other, not one over the other."""
    import struct
    from engine import fonts as F
    full = F.system_font("Courier New", False, False, False, True)[0]
    buf, used = bytearray(full.buffer), {full.has_glyph(ord(c)) for c in "Invio"} | {0}
    where = {bytes(buf[k:k + 4]): struct.unpack(">I", buf[k + 8:k + 12])[0] for k in range(12, 12 + 16 * struct.unpack(">H", buf[4:6])[0], 16)}
    for k in range(struct.unpack(">H", buf[where[b"hhea"] + 34:where[b"hhea"] + 36])[0] - 1):
        if k not in used:
            buf[where[b"hmtx"] + 4 * k:where[b"hmtx"] + 4 * k + 2] = bytes(2)
    buf[where[b"post"] + 12:where[b"post"] + 16] = struct.pack(">I", 1)
    plain = bytearray(buf)
    plain[where[b"post"] + 12:where[b"post"] + 16] = bytes(4)
    d = fitz.open()
    p = d.new_page()
    p.insert_font(fontname="F0", fontbuffer=bytes(plain))
    p.insert_text((60, 140), "Premete", fontsize=12)
    p.insert_text((112, 140), "Invio", fontname="F0", fontsize=12)
    x = next(f[0] for f in p.get_fonts() if f[4] == "F0")
    for k in d.xref_get_key(x, "DescendantFonts")[1].strip("[]").split(" 0 R")[:1]:        # (the font file as the browser leaves it)
        f = int(d.xref_get_key(int(d.xref_get_key(int(k), "FontDescriptor")[1].split()[0]), "FontFile2")[1].split()[0])
        d.update_stream(f, bytes(buf))
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    s.edit_block(0, s.blocks(0)["blocks"][0]["bbox"], "Premi Invio")
    xs = [c["origin"][0] for b in s.doc[0].get_text("rawdict")["blocks"] for l in b["lines"] for q in l["spans"] for c in q["chars"] if c["c"].strip()][-5:]
    assert s.doc[0].get_text().split() == ["Premi", "Invio"] and all(abs(b - a - 7.2) < 0.2 for a, b in zip(xs, xs[1:])), (xs, s.doc[0].get_text())


def t_plain_hyphens():
    """What is written with a Windows font can be copied as it is: hyphens and spaces, not their invisible twins."""
    d = fitz.open()
    d.new_page().insert_text((60, 140), "Codice AB 12", fontsize=12)
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    s.edit_block(0, s.blocks(0)["blocks"][0]["bbox"], "Codice AB-12 e-mail nuova")
    s.add_text(0, 60, 200, "Tel. 02-1234 da-a", {"family": "Arial", "size": 12})
    t = fitz.open("pdf", s.doc.tobytes())[0].get_text()
    ok("trattini copiabili", "Codice AB-12 e-mail nuova" in t and "Tel. 02-1234 da-a" in t, ascii(t))
    s.add_text(0, 60, 240, "uno; due · 5 µm Ω", {"family": "Arial", "size": 12})
    t = fitz.open("pdf", s.doc.tobytes())[0].get_text()
    ok("punto e virgola copiabile", "uno; due · 5 µm Ω" in t, ascii(t[-30:]))
    every = "".join(chr(c) for c in (*range(0x21, 0x7f), *range(0xa1, 0xad), *range(0xae, 0x100), 0x152, 0x153, 0x160, 0x161, 0x20ac, 0x2013, 0x2014, 0x2018, 0x2019, 0x201c, 0x201d, 0x2022, 0x2026))
    for name in ("Arial", "Times New Roman", "Courier New"):
        s.add_text(0, 30, 300, every[:90] + "\n" + every[90:], {"family": name, "size": 9})
        t = "".join(fitz.open("pdf", s.doc.tobytes())[0].get_text().split())
        ok("lettere copiabili: " + name, every in t, [(ascii(a), ascii(b)) for a, b in zip(every, t[t.find(every[:20]):]) if a != b][:5])
        s.undo()
    ok("trattini trovati", len(s.search("AB-12")) == 1 and len(s.search("02-1234")) == 1)


def t_new_letters():
    """Letters the font of the page does not have: another font, but not set wide, not stretched to
    the edge where the lines were full by chance, and the underline and the link under their word."""
    d = fitz.open()
    p = d.new_page()
    p.insert_htmlbox((60, 60, 300, 400), '<p style="font-size:13px;font-family:serif">ponte ponte stella EVID prato campo ponte radice monte <a href="http://a.it">LINK</a> foglia <b>GRASS</b> '
                     'fiore monte luce pietra mare sole stella stella luna luna vento SOTTO</p>')
    s = Session()
    s.open_bytes(d.tobytes(), "x.pdf")
    b = s.blocks(0)["blocks"][0]
    s.edit_block(0, b["bbox"], b["text"].replace("ponte ponte", "ponte fiorey fiorey").replace("ponte radice", "ponte radicex radice"))
    p = s.doc[0]
    w = p.search_for("LINK")[0]
    got = [l["from"] for l in p.get_links()]
    ok("lettere nuove: il collegamento sta sotto la sua parola", len(got) == 1 and abs(got[0].x0 - w.x0) < 1.5 and abs(got[0].x1 - w.x1) < 1.5, (got, w))
    words = p.get_text("words")
    gaps = [b[0] - a[2] for a, b in zip(words, words[1:]) if a[5:7] == b[5:7]]
    ok("lettere nuove: non larghe e non tirate al margine", "radicex" in [q[4] for q in words] and max(gaps) < 4.5, gaps)


def t_clipped_cells():
    """Cells each with a clipping of its own (as Word writes them): a row added or taken away moves the right words."""
    d = fitz.open()
    p = d.new_page()
    for r in range(4):
        p.draw_line((60, 100 + 30 * r), (460, 100 + 30 * r))
    for c in range(3):
        p.draw_line((60 + 200 * c, 100), (60 + 200 * c, 190))
    p.insert_text((70, 90), "Sopra", fontname="helv")
    p.clean_contents()
    more = "".join(f"\nq {62 + 200 * c} {714 - 30 * r} 196 26 re W* n BT /helv 11 Tf {70 + 200 * c} {723 - 30 * r} Td (R{r}C{c}) Tj ET Q" for r in range(3) for c in range(2))
    x = p.get_contents()[0]
    d.update_stream(x, d.xref_stream(x) + more.encode())
    rows = [[f"R{r}C{c}" for c in range(2)] for r in range(3)]
    for op, r, want in (("add", 0, rows[:1] + [["", ""]] + rows[1:]), ("add", 2, rows + [["", ""]]), ("delete", 0, rows[1:]), ("delete", 1, rows[:1] + rows[2:])):
        s = Session()
        s.open_bytes(d.tobytes(), "x.pdf")
        got = s.table_row(0, 0, r, op)["cells"]
        ok(f"celle ritagliate: {op} {r}", got == want, got)


def t_cells_with_borders():
    """Cells with a border each, as browsers draw them, are one table; a row added or taken away
    leaves the others as they were. The colour behind some words is no cell."""
    rows = [["Voce", "Quantità", "Prezzo"], ["Sedie da ufficio", "12", "1.250,00"], ["Tavolo", "1", "99,90"], ["Lampada", "3", "45,00"]]
    d = fitz.open()
    p = d.new_page()
    p.insert_htmlbox((60, 60, 400, 400), "<table>" + "".join("<tr>" + "".join(f'<td style="border:1px solid black;padding:4px;{"background-color:#ddeeff" if k == 0 else ""}">{c}</td>' for c in r) + "</tr>"
                     for k, r in enumerate(rows)) + "</table><p>Sotto la tabella</p>")
    p.draw_rect(p.search_for("Tavolo")[0], color=None, fill=(1, 1, 0), overlay=False)
    data = d.tobytes()

    def frames(s):
        """The thin lines across, by height."""
        return sorted({round(i[1].y0) for q in s.doc[0].get_drawings() for i in q["items"] if i[0] == "re" and i[1].height < 2 and i[1].width > 20})
    s = Session()
    s.open_bytes(data, "x.pdf")
    cells = lambda: [[" ".join((c or "").split()).replace("ﬁ", "fi").replace("ﬃ", "ffi") for c in r] for r in s.table_cells(0, 0)["cells"]]      # noqa: E731
    ok("celle con il loro bordo: una tabella", len(s.tables(0)["tables"] if isinstance(s.tables(0), dict) else s.tables(0)) == 1 and cells() == rows, cells())
    was = frames(s)
    s.table_row(0, 0, 1, "add")
    ok("celle con il loro bordo: riga aggiunta", cells() == rows[:2] + [["", "", ""]] + rows[2:] and len(frames(s)) == len(was) + 2, (cells(), was, frames(s)))
    s.edit_table(0, 0, [{"r": 2, "c": 0, "text": "Armadio"}])
    ok("celle con il loro bordo: riga scritta", cells()[2] == ["Armadio", "", ""], cells())
    s.table_row(0, 0, 2, "delete")
    ok("celle con il loro bordo: riga tolta, tutto come prima", cells() == rows and max(abs(u - v) for u, v in zip(frames(s), was)) <= 1 and len(frames(s)) == len(was), (cells(), was, frames(s)))


def t_as_drawn():
    """Text that cannot be written again the same is moved as it is drawn, and not changed."""
    d = fitz.open()
    d.new_page().insert_htmlbox((60, 60, 500, 300), "<p dir=rtl>שלום עולם זה טקסט</p><p>中文文本 日本語 mixed</p><p>Riga normale — “virgolette” fine</p>")
    d.save(P("scritture.pdf"))
    for x in range(1, d.xref_length()):
        if d.xref_get_key(x, "ToUnicode")[0] != "null":
            d.xref_set_key(x, "ToUnicode", "null")
    d.save(P("senza-lettere.pdf"))
    ink = lambda s, box: np.frombuffer(s.doc[0].get_pixmap(dpi=144, clip=box, alpha=False).samples, np.uint8).astype(int)
    for name in ("scritture", "senza-lettere"):
        s = Session()
        s.open(P(name + ".pdf"))
        for k in range(3):
            b = s.blocks(0)["blocks"][k]
            r = fitz.Rect([round(v) for v in b["bbox"]]) + (-4, 0, 4, 0)
            was = ink(s, r)
            s.move_block(0, b["bbox"], -40 if k == 0 else 40, 300)
            now = ink(s, r + ((-40, 300, -40, 300) if k == 0 else (40, 300, 40, 300)))
            ok(f"{name}: spostato uguale {k + 1}", was.shape == now.shape and np.abs(was - now).mean() < 1.5, was.shape == now.shape and np.abs(was - now).mean())
            s.undo()
        b = s.blocks(0)["blocks"][0]
        try:
            s.edit_block(0, b["bbox"], b["text"] + " x")
            ok(f"{name}: non si modifica", False)
        except RuntimeError as e:
            ok(f"{name}: non si modifica", b["fixed"] == str(e) and "spostare" in str(e), e)
    s.open(P("scritture.pdf"))
    b = s.blocks(0)["blocks"][1]
    s.edit_block(0, b["bbox"], b["text"] + " ok")
    ok("cinese e latino: gli spazi restano", s.blocks(0)["blocks"][1]["text"].split() == ["中文文本", "日本語", "mixed", "ok"] or
       any(q["text"].split() == ["中文文本", "日本語", "mixed", "ok"] for q in s.blocks(0)["blocks"]), [q["text"] for q in s.blocks(0)["blocks"]])


def t_second_audit():
    """Defects found using the app as a user does (1.7.4)."""
    d = fitz.open()
    p = d.new_page()
    for t in range(2):
        y0 = 100 + t * 200
        for i in range(4):
            p.draw_line((60, y0 + i * 24), (420, y0 + i * 24))
            p.draw_line((60 + i * 120, y0), (60 + i * 120, y0 + 72))
        for r in range(3):
            for c in range(3):
                p.insert_text((66 + c * 120, y0 + 16 + r * 24), f"T{t + 1} {r + 1}{c + 1}", fontsize=10)
    d.save(P("due_tabelle.pdf"))
    s = Session()
    s.open(P("due_tabelle.pdf"))
    top = lambda word: next(b["bbox"][1] for b in s.blocks(0)["blocks"] if word in b["text"])  # noqa: E731
    before = top("T2 11")
    first = min(s.tables(0), key=lambda t: t["bbox"][1])
    s.table_row(0, first["id"], 0, "add")
    ok("una riga in più non sposta il testo della tabella sotto", abs(top("T2 11") - before) < 0.5, (before, top("T2 11")))

    # an operation that fails half way leaves no step in undo and the document as it was
    s = Session()
    s.open(P("due_tabelle.pdf"))
    mark = s.undo_mark()
    s.stamp_pages({"footer": "a metà"})
    s.undo_failed(mark)
    ok("un'operazione fallita non lascia un passo da annullare", not s.undo_stack and not s.dirty
       and "a metà" not in s.doc[0].get_text(), len(s.undo_stack))

    data = open(P("due_tabelle.pdf"), "rb").read()
    open(P("tagliato.pdf"), "wb").write(data[:int(len(data) * 0.9)])
    s.open(P("tagliato.pdf"))
    ok("un file danneggiato viene detto", s.info()["repaired"])
    s.save(P("tagliato2.pdf"))
    ok("salvato, non lo è più", not s.info()["repaired"])

    # a picture renamed .pdf: MuPDF would open it, and fail at the first change
    from PIL import Image as Im
    from engine import storage
    buf = io.BytesIO()
    Im.new("RGB", (60, 40), (200, 0, 0)).save(buf, "PNG")
    open(P("foto.pdf"), "wb").write(buf.getvalue())
    for what, fn in (("aprire", lambda: Session().open(P("foto.pdf"))), ("unire", lambda: files.describe(P("foto.pdf"))),
                     ("inserire", lambda: s.merge_pdf(P("foto.pdf"))), ("confrontare", lambda: s.compare_with(P("foto.pdf")))):
        try:
            fn()
            ok(f"un'immagine chiamata .pdf è rifiutata: {what}", False)
        except Exception as e:
            ok(f"un'immagine chiamata .pdf è rifiutata: {what}", "non è un PDF" in storage.friendly(e), e)
    ok("errori del sistema detti in italiano", "non c'è più" in storage.friendly(FileNotFoundError(2, "No such file", P("a.pdf")))
       and "a.pdf" in storage.friendly(FileNotFoundError(2, "No such file", P("a.pdf"))))

    open(P("finto.p12"), "wb").write(b"non sono un certificato")
    try:
        signing.check_certificate_file(P("finto.p12"))
        ok("un certificato finto è rifiutato", False)
    except RuntimeError as e:
        ok("un certificato finto è rifiutato", "non è un certificato" in str(e), e)
    c = signing.create_certificate("Prova", "", "", "segreta")
    signing.check_certificate_file(c["path"])
    ok("un certificato vero è accettato", True)

    import numpy as np
    from PIL import ImageDraw
    from engine.letters import cell_right
    im = Im.new("RGB", (900, 400), "white")
    dr = ImageDraw.Draw(im)
    for x in (130, 160, 250, 280):                  # tall straight strokes, as in "Il" and "ll"
        dr.line((x, 110, x, 158), fill="black", width=4)
    ok("le lettere alte non sono il bordo di una cella", cell_right(np.array(im), (106, 162), 158, 45) is None)
    for x in (100, 500, 800):
        dr.line((x, 60, x, 340), fill="black", width=3)
    x = cell_right(np.array(im), (106, 162), 158, 45)
    ok("il bordo della cella è riconosciuto", x is not None and abs(x - 499) <= 3, x)

    from engine.editing import parse_pages
    ok("intervalli di pagine", parse_pages("1-3, 5, 8-", 9) == [0, 1, 2, 4, 7, 8] and parse_pages("-2", 9) == [0, 1])
    for bad in ("²", "-", "abc", "1.5"):
        try:
            ok(f"intervallo sbagliato “{bad}”", False, parse_pages(bad, 9))
        except RuntimeError as e:
            ok(f"intervallo sbagliato “{bad}”", "non valido" in str(e), e)
    d = fitz.open()
    d.new_page().insert_text((72, 100), "Una riga da evidenziare", fontsize=12)
    d[0].insert_text((72, 116), "Riga di sotto", fontsize=12)
    d.save(P("riga.pdf"))
    s.open(P("riga.pdf"))
    r = s.mark_text(0, [72, 96, 180, 96], "highlight")
    a = [fitz.Rect(o["rect"]) for o in r["objects"] if o["id"] == r["id"]]
    ok("il commento dice solo le parole segnate", s.comments()[0]["text"] == "Una riga da evidenziare"[:len(s.comments()[0]["text"])]
       and "sotto" not in s.comments()[0]["text"], s.comments()[0]["text"])
    ok("evidenzia trascinando dritto lungo la riga", a and a[0].height > 8 and a[0].width > 70, a)
    for what, fn in (("dove non c'è testo", lambda: s.mark_text(0, [72, 300, 180, 300], "highlight")),
                     ("rettangolo senza altezza", lambda: s.add_shape(0, "rect", [72, 300], [180, 300]))):
        try:
            fn()
            ok(f"trascinamento dritto: {what}", False)
        except RuntimeError as e:
            ok(f"trascinamento dritto: {what}", "Trascina" in str(e), e)


make_form()
_listed = re.findall(r"\bt_\w+", open(__file__, encoding="utf-8").read().rsplit("\nmake_form()", 1)[1])
ok("tutte le prove sono in elenco", {n for n in globals() if n.startswith("t_")} <= set(_listed), {n for n in globals() if n.startswith("t_")} - set(_listed))
for name, fn in (("audit", t_audit), ("secondo audit", t_second_audit), ("conversioni", t_conversions), ("esportazioni", t_exports), ("pagine ruotate e ritagliate", t_frames), ("cancellature", t_erase), ("documento intero", t_whole), ("aspetto dei campi", t_field_looks), ("titoli", t_titles), ("ciò che segue il testo", t_follow), ("paragrafi", t_paragraphs), ("aspetto delle esportazioni", t_looks), ("moduli dopo una copia", t_forms_stay), ("pagine senza le loro risorse", t_loose), ("testo come disegnato", t_as_drawn), ("sostituisci ovunque", t_replace_everywhere), ("righe con campi e immagini", t_rows_with_things), ("righe: disegno", t_rows_drawn), ("celle: stile delle parole", t_cell_looks), ("caselle di testo", t_text_boxes), ("segni spostati", t_marks_move), ("evidenziazione che segue", t_highlight_follows), ("riquadro con note", t_box_with_notes), ("paragrafi centrati", t_centred), ("due righe", t_two_lines), ("elenchi", t_lists), ("testi affiancati", t_side_by_side), ("fuori dalla cella", t_out_of_the_cell), ("evidenziatore disegnato", t_drawn_highlight), ("parole larghe", t_wide_letters), ("riga di tabella", t_row_of_a_table), ("celle con il loro bordo", t_cells_with_borders), ("celle ritagliate", t_clipped_cells), ("lettere nuove", t_new_letters), ("affiancati in Word", t_word_side_by_side_boxes), ("catalogo", t_cards_of_a_catalogue), ("polizza, presentazione e domanda", t_policy_slides_application), ("ricetta e cartella clinica", t_recipe_and_ward_chart), ("locandina e pagina di tesi", t_poster_and_thesis_page), ("busta paga e listino", t_payslip_and_catalogue), ("verbale e fattura inglese", t_minutes_and_invoice), ("celle di un orario", t_timetable_cells), ("importi dopo i puntini", t_amounts_after_dots), ("etichette e non titoli", t_labels_are_no_titles), ("solo dove si scrive", t_places_to_write_only), ("confronto di una parola sostituita", t_compare_word_in_place), ("campi e loro nomi", t_fields_and_their_names), ("modulo in Word", t_form_in_word), ("firme sotto le colonne", t_signatures_under_columns), ("numeri fermi quando il testo cambia", t_numbers_stay_when_text_goes), ("torta, etichetta e totale", t_pie_label_and_total),
    ("faccine e formule", t_faces_and_formulas), ("destinatario a destra", t_letter_by_turns), ("spazio dopo una lettera grande", t_space_with_its_size), ("pagina di giornale", t_newspaper_page), ("quiz e scheda tecnica", t_quiz_and_data_sheet), ("titoli sopra il testo", t_heads_over_paragraphs), ("due tabelle affiancate", t_two_tables_abreast), ("indice, voci e istanza", t_index_voices_and_request), ("canzone, copione e registro", t_song_script_and_register), ("due righe in un riquadro", t_two_lines_in_the_middle_of_a_box), ("striscia e filigrana", t_strip_and_watermark), ("orario e scheda compilata", t_timetable_and_filled_form), ("tabelle con sole righe", t_ruled_tables), ("volantino e timbri", t_leaflet_and_stamps), ("etichette, locandina e notula", t_labels_poster_and_notes_of_fees), ("atto di un registro e passi", t_register_and_steps), ("pagina web con righe di puntini", t_web_page_with_dotted_tables), ("catalogo e verifica", t_catalogue_and_test), ("poesia e chi firma", t_poem_and_who_signs), ("rubrica e cartellino", t_phone_book_and_time_sheet), ("barre, bordi e firme", t_bars_caps_and_names_under_lines), ("giorni nei quadrati", t_days_in_squares), ("conto economico e volantino", t_balance_sheet_and_flyer), ("verbale ed etichetta", t_fine_and_label), ("etichetta di un pacco e magazzino", t_parcel_label_and_stock), ("parcella e scheda di un animale", t_fees_and_pet_card), ("etichetta alimentare e verbale", t_food_label_and_minutes), ("controlli, partecipazione, listino", t_checks_and_invitation), ("biglietto e saldo finale", t_ticket_and_final_amount), ("righe rientrate e appuntamenti", t_set_in_and_dated), ("scontrino e programma", t_receipt_and_programme), ("carta intestata e chi firma", t_letterhead_and_who_signs), ("note con la barra", t_notes_with_their_bar), ("estratto conto di una carta", t_card_statement_and_gauges), ("curriculum e guida di un museo", t_curriculum_and_museum_guide), ("ricorso, orario e fattura inglese", t_appeal_timetable_invoice), ("ufficio e la sua via", t_office_and_its_street), ("due fotografie e punti nelle celle", t_two_photographs_and_dots_in_cells), ("totale senza linea e righe da riempire", t_total_without_a_line_and_boxes_to_write), ("totali, numeri nei cerchi e orari", t_totals_marks_and_times), ("rogito e voce dopo il suo punto", t_deed_and_item_after_its_dot), ("lettera, chi ha firmato e linea sotto una casella", t_newsletter_and_who_signed), ("ricetta, organigramma e menu", t_prescription_chart_and_dishes), ("avviso di pagamento e regolamento", t_payment_notice_and_columns), ("registro, bollettino e nota spese", t_register_forecast_and_expenses), ("procura e giorni della raccolta", t_power_of_attorney_and_days), ("menu di nozze e garanzia", t_wedding_menu_and_warranty), ("bando e biglietto", t_notice_of_competition_and_ticket), ("ricevuta e classifica", t_rent_receipt_and_ranking), ("bolletta e listino", t_water_bill_and_price_list), ("attestato e scheda di lettura", t_certificate_and_reading_sheet), ("estratto conto ed etichette", t_bank_statement_and_labels), ("registro e guida", t_register_and_guide), ("viaggio e tariffe", t_trip_and_rates), ("turni e volantino", t_shifts_and_flyer), ("consegna e orario delle messe", t_delivery_and_masses), ("consenso e torneo", t_consent_and_tournament), ("guasto e dieta", t_fault_form_and_diet), ("officina e annuncio", t_workshop_card_and_notice), ("orario e totali", t_bus_hours_and_totals), ("referto e verifica", t_groups_of_a_report_and_test), ("diffida e cassa", t_letter_and_two_counts), ("ricette, contratto e biblioteca", t_recipes_contract_and_library),
             ("scuola di musica e giornale", t_music_school_and_newspaper), ("classifica e dichiarazione", t_ranking_and_declaration), ("scelte, computo e sentiero", t_choices_estimate_and_path), ("schede sopra una tabella e chi firma", t_cards_over_a_table_and_who_signs), ("articoli numerati e modulo di reso", t_articles_numbered_and_return_form), ("fasce di due righe e firme sui puntini", t_bands_of_two_rows_and_dotted_signatures), ("intestazione, destinatario e piede", t_letterhead_beside_address_and_foot), ("programma e contatti", t_programme_and_contacts), ("elenchi di numeri affiancati", t_lists_with_numbers_side_by_side), ("codice da inquadrare e note a piè di pagina", t_code_to_scan_and_notes_at_the_foot), ("grafico su una riga lunga e frase con una data", t_bars_on_a_long_line), ("pagina di paragrafi in Excel", t_page_of_paragraphs_in_excel), ("grafico disteso e glossario", t_chart_lying_down_and_glossary), ("serate al cinema, comandi e firma", t_evenings_at_the_cinema), ("data di una lettera ed etichetta alimentare", t_letter_date_and_food_label),
         ("poesia a fronte, scaletta e bonifico", t_poem_running_order_and_bank_form),
         ("un titolo oltre i margini", t_title_grown_past_the_margins),
         ("un titolo sotto due colonne", t_title_under_two_columns),
         ("un elenco con le righe sotto", t_list_with_lines_under),
         ("tabella a sezioni e vero o falso", t_table_in_parts_and_true_or_false),
         ("soci in tre colonne", t_members_in_three_columns),
             ("tagliando e titolo vicino", t_ticket_stub_and_near_title), ("rendiconto a parti colorate", t_accounts_with_coloured_parts), ("Excel: righe vicine alla tabella", t_excel_keeps_the_rows_near_a_table), ("cerchietti in una tabella", t_small_circles_in_a_table), ("menu, curriculum e avviso in ordine", t_reading_order_of_a_menu_and_a_curriculum), ("giorno sopra le sue ore", t_name_of_a_part_with_a_space_on_the_side), ("totale sopra due riquadri e voce lunga", t_total_over_two_boxes_and_long_item), ("colonna laterale, prezzi e righe da compilare", t_side_strip_prices_and_blanks), ("menu con le righe sotto i nomi", t_menu_with_lines_under_the_names), ("chi firma accanto a un altro", t_who_signs_beside_another), ("riquadro a destra di una tabella", t_notice_beside_a_centred_head), ("righe corte da riempire", t_short_blanks_on_a_row), ("punti di una domanda", t_points_of_a_question), ("codice diviso in una cella", t_code_cut_in_a_cell), ("Excel: utile da solo", t_profit_alone_in_excel), ("riquadro di una diapositiva e totale di un foglio", t_slide_box_and_total_of_a_sheet),
              ("intestazione lontana dai suoi importi", t_heading_away_from_its_amounts),
              ("cella di tre righe ed esponenti", t_cell_of_three_lines_and_powers),
              ("tabella sotto una domanda, cella larga e avvisi di lato", t_table_under_a_question_and_wide_cell),
              ("importo largo quanto la sua cella", t_amount_as_wide_as_its_cell),
              ("lato destro della prima di due tabelle", t_right_side_of_the_first_table),
              ("migliaia con la virgola", t_thousands_with_a_comma),
              ("schede con una figura rientrata e IBAN", t_cards_with_a_picture_set_in),
              ("scontrino in Excel", t_receipt_in_excel),
         ("radici, frazioni, piante e glossari", t_roots_fractions_plan_and_glossary),
         ("listino con le foto", t_price_list_with_pictures),
         ("schemi, elenchi e totali", t_slide_shapes_lists_and_totals),
         ("titolo lungo sopra le colonne", t_long_title_near_the_heads),
         ("biglietto scuro in Word", t_dark_ticket),
         ("nome lungo e importo in Excel", t_long_name_near_its_amount),
         ("codici a barre in Word", t_barcodes_in_word),
         ("segni di un elenco in Excel", t_signs_in_excel),
         ("titolo sotto le colonne", t_title_under_the_columns),
         ("importi tra parentesi e prezzo di una scheda", t_small_amounts_in_brackets_and_price),
         ("parola sotto la lettera grande", t_last_word_under_the_initial),
                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   ("modulo in grigio", t_gray_form_and_heads), ("caselle spuntate", t_ticked_boxes), ("altri programmi", t_other_makers), ("atto giudiziario e pagina web", t_court_act_and_web_page), ("questionario", t_questionnaire), ("riquadri, nomi e dizionario", t_cards_names_and_dictionary), ("estratto conto", t_bank_statement), ("nome di colonna in verticale", t_name_of_a_column_written_upwards), ("due lingue e righe di puntini", t_two_languages_and_dotted_lines), ("programma su due colori", t_programme_on_two_colours), ("modello di pagamento e tasti", t_tax_form_and_keys), ("referto e articolo scientifico", t_laboratory_report_and_paper), ("righe lunghe e margine destro", t_long_lines_and_right_margins), ("pagina di un libro", t_page_of_a_book), ("comunicato stampa e rendiconto", t_press_release_and_accounts), ("circolare e fattura estera", t_school_notice_and_foreign_invoice), ("contratto e scheda tecnica", t_lease_and_data_sheet), ("busta paga e menu di due colonne", t_payslip_and_menu), ("bolletta e regolamento", t_bill_and_rules), ("curriculum e orario", t_curriculum_timetable), ("documento di trasporto, perizia e manifesto", t_delivery_note_survey_poster), ("riparto, programma e autocertificazione", t_shares_programme_declaration), ("capitolato e diffida", t_specification_and_formal_notice), ("biglietto, etichetta e verbale", t_ticket_label_minutes), ("ricevuta, preventivo e tagliando", t_receipt_estimate_coupon), ("tesi, dépliant e questionario", t_thesis_leaflet_questionnaire), ("scansione non letta", t_scan_not_read), ("carattere a passo fisso", t_mono_font_of_a_browser), ("attestato, manuale e compito", t_certificate_manual_homework), ("trattini", t_plain_hyphens), ("confronto a colonne", t_compare_columns), ("trovato come si scrive", t_found_as_typed), ("nero", t_black_leaves_the_rest), ("ffi", t_letters_as_one_sign), ("intestazione lunga", t_long_header), ("modulo letto ad alta voce", t_form_read_aloud), ("parole da copiare", t_words_to_copy), ("lavori fermati", t_stopped), ("file cambiato da altri", t_changed_outside), ("parole sui certificati", t_certificate_words), ("da un indirizzo", t_from_an_address), ("lettura lasciata com'è", t_reading_left_right), ("etichette e valori", t_small_label_big_value), ("Word: pagine piene", t_word_full_pages), ("niente da leggere", t_nothing_to_read), ("Word: fattura", t_word_invoice), ("Excel: estratto conto", t_excel_bank_statement), ("pagina stampata da un browser", t_page_with_its_own_scale), ("righe sopra i totali", t_rows_over_totals), ("Word: intestazioni e piè di pagina", t_word_running_heads), ("Word: colonne, indice e tabelle di una relazione", t_word_columns_of_a_report), ("Word da scansioni", t_word_from_scans), ("articoli ed elenchi cambiati", t_edits_of_articles_and_lists), ("campi e titoli di pagine stampate", t_fields_and_titles_of_printed_pages), ("caselle da spuntare", t_boxes_to_tick), ("apici", t_raised_numbers_stay_raised), ("menu e cedolino", t_menu_and_payslip), ("ricetta: due elenchi affiancati", t_two_lists_side_by_side), ("giornale", t_newspaper), ("solo testo: celle vicine", t_text_of_close_cells), ("Word da una presentazione", t_word_from_slides), ("modulo di carta: provincia e note", t_form_born_and_notes), ("file con password e CSV", t_locked_office), ("copie protette", t_copies_stay_locked), ("PDF/A: nascosti", t_pdfa_hidden), ("modulo di carta", t_paper_form), ("modulo di carta: posti", t_paper_form_places), ("scelta singola", t_radio_group), ("commenti vuoti", t_empty_comment), ("Word senza Office", t_word_without_office), ("testo, Markdown e collegamenti", t_text_and_links), ("pagina web intera", t_web_page_whole), ("immagine quadrata", t_square_picture), ("ritaglio di un'immagine", t_crop_picture), ("testo nuovo nella pagina", t_new_text_in_the_page), ("password lunga", t_long_password), ("cartella che non c'è più", t_folder_gone), ("copia tradotta", t_translated_copy), ("immagini uguali", t_same_picture_twice), ("firma di un PDF protetto", t_sign_protected), ("dove arrivano i segnalibri", t_bookmark_places), ("scritte sulla pagina", t_stamps_on_the_page), ("tabella girata", t_table_on_its_side), ("gruppo dopo eliminazione", t_group_after_delete), ("PDF/A uguale", t_pdfa_same_look), ("pagina di modulo duplicata", t_copied_form_page), ("campo in due posti", t_field_in_two_places), ("lettura a colonne", t_read_in_columns), ("oscurare campi e note", t_black_comments), ("immagini spostate", t_pictures_move), ("disegni spostati", t_drawings_move), ("file tronchi e livelli", t_damaged_layers), ("scritte sovrapposte", t_crossed), ("confronto", t_compare), ("pagine ruotate", t_rotated), ("moduli", t_forms), ("pagine", t_pages), ("segnalibri/link/proprietà", t_bookmarks_links_props),
                 ("sicurezza/colore", t_security_color), ("pdfa/esporta", t_pdfa_export), ("firme", t_signatures),
                 ("ripara/lotto", t_repair_batch)):
    check(name, fn)
print("TUTTO OK" if not failed else f"{failed} PROBLEMI")
sys.exit(1 if failed else 0)
