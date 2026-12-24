"""Digital signatures with a certificate (PAdES, the European standard): sign a PDF with a
.p12 / .pfx certificate, optionally with a trusted timestamp, and check the signatures a
document already has. A personal certificate can be made here too: it proves the file was
not changed after signing, but has no legal value as a qualified signature.

The work is done by pyHanko; signing writes the signature as an incremental update, so the
signatures already in the file stay valid."""
import datetime
import io
import os
import re
import sys

from .storage import path as data_path, work_folder


def cert_dir():
    d = data_path("certificati")
    os.makedirs(d, exist_ok=True)
    return d


def _pw(password):
    return password.encode("utf-8") if password else None


def list_certificates():
    """The certificates made in Calamo or copied into its folder."""
    out = []
    for name in sorted(os.listdir(cert_dir())):
        if name.lower().endswith((".p12", ".pfx")):
            out.append({"name": os.path.splitext(name)[0], "path": os.path.join(cert_dir(), name)})
    return out


def create_certificate(name, email="", org="", password="", years=3):
    """A personal (self-signed) certificate in a .p12 protected by password."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    name, email, org = (name or "").strip(), (email or "").strip(), (org or "").strip()
    if not name:
        raise RuntimeError("Scrivi il tuo nome e cognome.")
    if len(name) > 64 or len(org) > 64:
        raise RuntimeError("Il nome e l'organizzazione possono avere al massimo 64 caratteri.")
    if len(password or "") < 4:
        raise RuntimeError("Scegli una password di almeno 4 caratteri per proteggere il certificato.")
    if email and not re.fullmatch(r"[!-?A-~]+@[A-Za-z0-9.-]+\.[A-Za-z0-9-]+", email):
        raise RuntimeError("L'indirizzo email non è valido: scrivilo senza spazi né lettere accentate, o lascialo vuoto.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    attrs = [x509.NameAttribute(NameOID.COMMON_NAME, name), x509.NameAttribute(NameOID.COUNTRY_NAME, "IT")]
    if org:
        attrs.append(x509.NameAttribute(NameOID.ORGANIZATION_NAME, org))
    if email:
        attrs.append(x509.NameAttribute(NameOID.EMAIL_ADDRESS, email))
    subject = x509.Name(attrs)
    now = datetime.datetime.now(datetime.timezone.utc)
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(minutes=5))
               .not_valid_after(now + datetime.timedelta(days=365 * int(years)))
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=True, key_encipherment=False,
                                            data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                            crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
               .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False))
    if email:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.RFC822Name(email)]), critical=False)
    cert = builder.sign(key, hashes.SHA256())
    data = pkcs12.serialize_key_and_certificates(name.encode("utf-8"), key, cert, None,
                                                 serialization.BestAvailableEncryption(password.encode("utf-8")))
    safe = "".join(c for c in name if c.isalnum() or c in " -_").strip() or "certificato"
    path = os.path.join(cert_dir(), f"{safe}.p12")
    k = 2
    while os.path.exists(path):
        path = os.path.join(cert_dir(), f"{safe} ({k}).p12")
        k += 1
    with open(path, "wb") as f:
        f.write(data)
    return {"path": path, "name": os.path.splitext(os.path.basename(path))[0]}


def _load(path, password):
    from cryptography.hazmat.primitives.serialization import pkcs12
    with open(path, "rb") as f:
        data = f.read()
    try:
        key, cert, extra = pkcs12.load_key_and_certificates(data, _pw(password))
    except ValueError:
        raise RuntimeError("Password del certificato errata.")
    if key is None or cert is None:
        raise RuntimeError("Il file non contiene un certificato con la sua chiave privata.")
    return key, cert, extra or []


def _cn(name):
    from cryptography.x509.oid import NameOID
    v = name.get_attributes_for_oid(NameOID.COMMON_NAME)
    return v[0].value if v else name.rfc4514_string()


def check_certificate_file(path):
    """Refuses a file that is not a .p12/.pfx at all: that can be told without its password."""
    from asn1crypto import pkcs12
    try:
        with open(path, "rb") as f:
            pkcs12.Pfx.load(f.read())["auth_safe"]["content_type"].native
    except Exception:
        raise RuntimeError(f"“{os.path.basename(path)}” non è un certificato digitale (.p12 o .pfx).")


def certificate_info(path, password):
    _, cert, _ = _load(path, password)
    after = cert.not_valid_after_utc
    return {"name": _cn(cert.subject), "issuer": _cn(cert.issuer), "selfSigned": cert.subject == cert.issuer,
            "validTo": after.strftime("%d/%m/%Y"), "expired": after < datetime.datetime.now(datetime.timezone.utc)}


def _text_page(lines, width, height):
    """A small PDF with these lines, in letters of any alphabet: the picture of a signature."""
    import html
    import pymupdf as fitz
    d = fitz.open()
    p = d.new_page(width=width, height=height)
    p.insert_htmlbox(p.rect + (6, 4, -6, -4), "<div style='font-family:sans-serif;font-size:9pt;line-height:1.25'>"
                     + "<br>".join(html.escape(x) for x in lines) + "</div>", scale_low=0)
    path = os.path.join(work_folder("firma"), "firma.pdf")
    d.save(path)
    return path


def _field_turn(data, name, opened=""):
    """How the page of an empty signature field is turned."""
    import pymupdf as fitz
    with fitz.open(stream=data, filetype="pdf") as d:
        if d.needs_pass:
            d.authenticate(opened)
        for p in d:
            if any(x.field_name == name for x in p.widgets() or []):
                return p.rotation
    return 0


def sign(data, out_path, cert_path, password, page=0, box=None, field=None, reason="", location="",
         tsa_url="", show_date=True, page_turn=0, opened=""):
    """Sign the PDF bytes `data` into out_path. box: (x0, y0, x1, y1) in PDF coordinates of
    a new visible signature on `page`; field: the name of an empty signature field to use.
    opened: the password of the PDF, that stays protected by it."""
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.sign import fields, signers
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.crypt import AuthStatus
    from pyhanko.pdf_utils.layout import BoxConstraints
    from pyhanko.stamp import StaticStampStyle, TextStampStyle

    _, cert, _ = _load(cert_path, password)               # a clear error for a wrong password
    signer = signers.SimpleSigner.load_pkcs12(pfx_file=cert_path, passphrase=_pw(password))
    if signer is None:
        raise RuntimeError("Non riesco a usare questo certificato.")
    w = IncrementalPdfFileWriter(io.BytesIO(data), strict=False)
    if w.prev.encrypted:
        if w.encrypt(opened).status == AuthStatus.FAILED:
            raise RuntimeError("Non riesco ad aprire la protezione di questo PDF: togli la password (Sicurezza) e firmalo di nuovo.")
        if not hasattr(w._encrypt, "idnum"):
            w._encrypt.idnum = None     # written inside the trailer, as MuPDF does: pyHanko expects a number
    turn = None
    if not field:
        existing = {f[0] for f in fields.enumerate_sig_fields(w.prev, filled_status=None)}
        k = 1
        while f"Firma{k}" in existing:
            k += 1
        field = f"Firma{k}"
        turn = page_turn
        fields.append_signature_field(w, fields.SigFieldSpec(sig_field_name=field, on_page=int(page),
                                                             box=tuple(int(round(v)) for v in box)))
    meta = signers.PdfSignatureMetadata(field_name=field, reason=reason or None, location=location or None,
                                        subfilter=fields.SigSeedSubFilter.PADES, md_algorithm="sha256",
                                        name=_cn(cert.subject))
    text = "Firmato digitalmente da\n%(signer)s" + ("\nData: %(ts)s" if show_date else "")
    if turn is None:
        turn = _field_turn(data, field, opened)

    class Upright(TextStampStyle):
        """The writing reads straight on a page turned as well."""
        def create_stamp(self, writer, box, text_params):
            if turn in (90, 270):
                box = BoxConstraints(width=box.height, height=box.width)
            try:
                _cn(cert.subject).encode("cp1252")
                stamp = super().create_stamp(writer, box, text_params)
            except UnicodeEncodeError:
                # a Polish, Romanian or Russian name: the stamp's own font does not have its letters
                now = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
                lines = ["Firmato digitalmente da", _cn(cert.subject)] + ([f"Data: {now}"] if show_date else [])
                stamp = StaticStampStyle.from_pdf_file(_text_page(lines, box.width, box.height), border_width=1).create_stamp(writer, box, text_params)
            if turn:
                plain = stamp.as_form_xobject

                def turned():
                    x = plain()
                    m = {90: (0, 1, -1, 0), 180: (-1, 0, 0, -1), 270: (0, -1, 1, 0)}[turn] + (0, 0)
                    x["/Matrix"] = generic.ArrayObject(generic.NumberObject(v) for v in m)
                    return x
                stamp.as_form_xobject = turned
            return stamp
    style = Upright(stamp_text=text, timestamp_format="%d/%m/%Y %H:%M", border_width=1)
    timestamper = None
    if tsa_url:
        from pyhanko.sign.timestamps import HTTPTimeStamper
        timestamper = HTTPTimeStamper(tsa_url.strip(), timeout=15)
    pdf_signer = signers.PdfSigner(meta, signer=signer, stamp_style=style, timestamper=timestamper)
    buf = io.BytesIO()
    try:
        pdf_signer.sign_pdf(w, output=buf)
    except Exception as e:
        if timestamper is None or type(e).__name__ != "TimestampRequestError":
            raise
        raise RuntimeError("Il servizio della marca temporale non risponde: controlla la connessione a Internet, "
                           "oppure togli «Aggiungi marca temporale» e firma di nuovo.")
    tmp = out_path + ".calamo-tmp"
    with open(tmp, "wb") as f:
        f.write(buf.getvalue())
    os.replace(tmp, out_path)
    return {"path": out_path, "field": field, "signer": _cn(cert.subject)}


def verify(data, opened=""):
    """Every signature of the PDF bytes: who signed, when, and whether the file is intact."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext

    import logging
    logging.getLogger("pyhanko").setLevel(logging.CRITICAL)     # a personal certificate is not an error
    logging.getLogger("pyhanko_certvalidator").setLevel(logging.CRITICAL)
    r = PdfFileReader(io.BytesIO(data), strict=False)
    if r.encrypted:
        r.decrypt(opened)
    out = []
    for es in r.embedded_signatures:
        item = {"field": es.field_name, "signer": "", "time": "", "intact": False, "valid": False,
                "trusted": False, "whole": False, "changedAfter": False, "summary": "", "selfSigned": False, "expired": False}
        try:
            cert = es.signer_cert
            nat = cert.subject.native
            item["signer"] = nat.get("common_name") or cert.subject.human_friendly
            item["selfSigned"] = cert.self_signed in ("yes", "maybe")
        except Exception:
            pass
        try:
            st = validate_pdf_signature(es, ValidationContext(allow_fetching=False))
            item["intact"], item["valid"], item["trusted"] = bool(st.intact), bool(st.valid), bool(st.trusted)
            t = st.timestamp_validity.timestamp if st.timestamp_validity else st.signer_reported_dt
            if t:
                item["time"] = t.astimezone().strftime("%d/%m/%Y %H:%M")
                item["timestamped"] = bool(st.timestamp_validity)
                item["expired"] = t > es.signer_cert.not_valid_after
            cov = str(getattr(st, "coverage", ""))
            item["whole"] = "ENTIRE_FILE" in cov
            item["changedAfter"] = not item["whole"]
            mod = str(getattr(st, "modification_level", ""))
            if item["changedAfter"] and any(m in mod for m in ("LTA_UPDATES", "NONE", "FORM_FILLING")):
                item["changedAfter"] = False           # only signatures and filled fields came after it
                item["later"] = True
        except Exception as e:
            print(f"signature: {e!r}", file=sys.stderr, flush=True)
            item["summary"] = "Non verificabile: la firma è danneggiata o di un tipo che Calamo non conosce."
        if not item["summary"]:
            if not item["intact"]:
                item["summary"] = "Non valida: il documento è stato modificato dopo la firma."
            elif not item["valid"]:
                item["summary"] = "Firma integra, ma il certificato non è valido (scaduto o non adatto)."
            elif item["changedAfter"]:
                item["summary"] = "Firma valida per la versione firmata; dopo sono state fatte altre modifiche."
            elif item["trusted"]:
                item["summary"] = "Valida: documento integro, certificato riconosciuto."
            elif item.get("later"):
                item["summary"] = "Integra: dopo questa firma sono state aggiunte solo altre firme o compilati campi."
            else:
                item["summary"] = ("Integra: il documento non è cambiato dopo la firma. Il certificato è personale "
                                   "(non emesso da un ente riconosciuto)." if item["selfSigned"] else
                                   "Integra: il documento non è cambiato dopo la firma. L'ente che ha emesso il "
                                   "certificato non è tra quelli riconosciuti da questo PC.")
        if item["intact"] and item["expired"]:
            item["summary"] += " Quando è stata messa la firma il certificato era già scaduto."
        out.append(item)
    return out
