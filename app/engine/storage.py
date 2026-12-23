import atexit
import errno
import json
import os
import re
import shutil
import tempfile
import time

APP_DIR = os.environ.get("CALAMO_DATA") or os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "CalamoPDF")


def path(name):
    os.makedirs(APP_DIR, exist_ok=True)
    return os.path.join(APP_DIR, name)


def work_folder(kind):
    """A temporary folder for a conversion or a signature. It holds copies of the user's
    documents, so it goes when Calamo is closed; those left by a crash, a day later."""
    root = tempfile.gettempdir()
    if not _swept:
        _swept.append(True)
        for name in os.listdir(root):
            try:
                old = os.path.join(root, name)
                if name.startswith(_KINDS) and os.path.isdir(old) and not os.path.islink(old) \
                        and time.time() - os.path.getmtime(old) > 86400:
                    shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass
    made = tempfile.mkdtemp(prefix=f"calamo-{kind}-")
    atexit.register(shutil.rmtree, made, ignore_errors=True)
    return made


_swept = []
_KINDS = tuple(f"calamo-{k}-" for k in ("conv", "web", "lo", "word", "firma"))


def load_json(name, default):
    try:
        with open(path(name), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(name, data):
    tmp = path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path(name))


def file_error(e):
    """MuPDF tells in its own words that a file cannot be written: the same error as Python says it."""
    text = str(e)
    if isinstance(e, OSError) or not e.__class__.__name__.startswith("Fz"):
        return e
    code = next((c for c, look in ((errno.ENOENT, "no such file"), (errno.ENOSPC, "no space left"), (errno.EACCES, "permission denied"))
                 if look in text.lower()), None)
    if code is None:
        return e
    name = re.search(r"file '(.+)': ", text)
    return OSError(code, os.strerror(code), name.group(1) if name else None)


def _network(e):
    """The same for what goes wrong while something is fetched from the Internet, or ""."""
    import http.client
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return f"Il sito non dà quello che serve (errore {e.code}): riprova più tardi."
    if isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError, http.client.HTTPException)):
        return "La connessione a Internet manca o si è interrotta: controllala e riprova."
    return ""


def friendly(e):
    """What to tell the user about an error: ours are already sentences in Italian, those of
    Python and of the libraries are not."""
    if type(e) is RuntimeError and str(e):
        return str(e)
    e = file_error(e)
    net = _network(e)
    if net:
        return net
    whole = str(getattr(e, "filename", None) or "")
    name, folder = os.path.basename(whole).removesuffix(".calamo-tmp"), os.path.dirname(whole)
    if isinstance(e, FileNotFoundError):
        if folder and not os.path.isdir(folder):
            return f"La cartella “{folder}” non c'è più: è stata spostata o eliminata, o il disco è stato scollegato."
        return f"Il file “{name}” non c'è più: è stato spostato o eliminato." if name else "Il file non c'è più."
    if isinstance(e, PermissionError):
        return f"Non posso usare “{name or 'il file'}”: è aperto in un altro programma o protetto. Chiudilo e riprova."
    if isinstance(e, OSError) and e.errno == errno.ENOSPC:
        return "Non c'è più spazio sul disco."
    if e.__class__.__name__ == "UnidentifiedImageError":
        return "Il file scelto non è un'immagine che si può leggere."
    if isinstance(e, IndexError) and "not in document" in str(e):         # (asked just before the page went away)
        return "Quella pagina non c'è più nel documento."
    return f"Operazione non riuscita ({e.__class__.__name__}{': ' + str(e)[:140] if str(e) else ''})."


def open_pdf(path):
    """A PDF chosen by the user. MuPDF looks at the content, not at the name: a picture
    renamed .pdf would open, and every page operation on it would fail later."""
    name = os.path.basename(path)
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        raise RuntimeError(f"Il file “{name}” non c'è più: è stato spostato o eliminato.")
    except PermissionError:
        raise RuntimeError(f"Non ho il permesso di leggere “{name}”.")
    return pdf_from(data, name)


def pdf_from(data, name):
    import pymupdf as fitz
    try:
        doc = fitz.open(stream=data, filetype="pdf")
        if not doc.is_pdf:
            raise RuntimeError
    except Exception:
        raise RuntimeError(f"“{name}” non è un PDF valido.")
    return doc


def gc(doc, best=3):
    """How hard to clean a PDF when saving it. Merging duplicate objects (garbage 3 and 4)
    costs MuPDF time that grows with the square of the objects: under a second on a short
    document, minutes on thousands of pages. Big documents get garbage 2 (unused objects
    removed, a few bytes more)."""
    try:
        n = doc.xref_length()
    except Exception:
        return 2
    return best if n < 6000 else 2
