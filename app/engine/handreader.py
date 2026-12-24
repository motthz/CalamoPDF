"""Handwriting recognition with a dedicated model, run locally (offline after the first
download): TrOCR "small handwritten" (Microsoft, MIT licence) in ONNX format.

Windows OCR is made for print and reads handwriting poorly; TrOCR reads a whole line
of handwriting at a time. The model (about 60 MB) is downloaded once, on request, into
%APPDATA%\\CalamoPDF\\modelli; without it the app keeps working with Windows OCR only."""
import json
import os
import sys
import threading
import types
import urllib.request

import numpy as np

from .storage import friendly, path as data_path

REPO = "Xenova/trocr-small-handwritten"
MIRRORS = [f"https://huggingface.co/{REPO}/resolve/main/", f"https://hf-mirror.com/{REPO}/resolve/main/",
           f"https://www.modelscope.cn/models/{REPO}/resolve/master/"]
# (local name, candidates in the repository: the smaller quantized ones first)
FILES = [("config.json", ["config.json"]),
         ("generation_config.json", ["generation_config.json"]),
         ("preprocessor_config.json", ["preprocessor_config.json"]),
         ("tokenizer.json", ["tokenizer.json"]),
         ("encoder.onnx", ["onnx/encoder_model_quantized.onnx", "onnx/encoder_model.onnx"]),
         ("decoder.onnx", ["onnx/decoder_model_quantized.onnx", "onnx/decoder_model.onnx",
                           "onnx/decoder_model_merged_quantized.onnx", "onnx/decoder_model_merged.onnx"])]
UA = "CalamoPDF-handreader"
# the fast encoder (tools/make_fast_model.py), built and published by this project once:
# downloaded after the files above (or in the background by an older installation); a
# reading without it uses encoder.onnx, as before
FAST = ("encoder_fast.onnx", ["https://github.com/motthz/CalamoPDF/releases/download/modello-veloce-1/encoder_fast.onnx"])
# the encoder at full precision, for the graphics card (DirectML): fetched only on a computer
# that has one, and used only when it reads the same as the processor and clearly faster
GPU = ("encoder_fp32.onnx", [m + "onnx/encoder_model.onnx" for m in MIRRORS])


def model_dir():
    d = os.environ.get("CALAMO_MODEL_DIR") or data_path(os.path.join("modelli", "trocr-small-handwritten"))
    os.makedirs(d, exist_ok=True)
    return d


def probe_main():
    """`CalamoPDF.exe --probe-reader`: loads the reader and reads one blank line, in a process
    of its own. If onnxruntime cannot run on a computer (a system library of another
    version, a driver) it can take down the whole process with it; here only this one goes,
    and the app keeps working with Windows OCR alone. Windows OCR is loaded first, as in the
    app (its package carries an old C++ runtime: see cppruntime.load_newest)."""
    from .cppruntime import load_newest
    load_newest()
    try:
        from . import ocr
        ocr.available_languages()
    except Exception:
        pass
    import onnxruntime as ort
    path = os.path.join(model_dir(), "encoder.onnx")
    if os.path.exists(path):
        s = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
        s.run(None, {s.get_inputs()[0].name: np.zeros((1, 3, 384, 384), np.float32)})
    print("ok", ort.__version__, flush=True)


class HandReader:
    def __init__(self):
        self._lock = threading.Lock()
        self._enc = self._dec = self._tok = None
        self._lanes = []
        self.error = None
        self.use_fast = True             # the fast encoder when downloaded (tests compare both)
        self.use_gpu = False             # off: probing DirectML could crash the app on some drivers (1.7.2)
        self._gpu = None                 # the encoder on the graphics card, when chosen
        self._gpu_found = None           # is there a graphics card DirectML can use?
        self._seen = {}                  # line picture -> reading, the most recent 4000
        self._aspects = {}               # line picture -> shape of its cleaned ink
        self._mem = threading.Lock()
        self._safe = None                # did the reader start in a separate process?
        self._probe_lock = threading.Lock()

    # ------------------------------------------------------------------ installation
    def installed(self):
        d = model_dir()
        return all(os.path.exists(os.path.join(d, name)) for name, _ in FILES)

    def runtime_ok(self):
        # looked up, not imported: importing onnxruntime is what safe() tries in another process
        import importlib.util
        try:
            return all(importlib.util.find_spec(m) is not None for m in ("onnxruntime", "tokenizers"))
        except Exception:
            return False

    def safe(self):
        """Can the reader run in this process? Tried once per start in a separate process
        (a second or two, in the background at start): a reader that crashes there is not
        loaded here, and Calamo reads with Windows OCR alone instead of closing."""
        with self._probe_lock:
            if self._safe is None:
                self._safe = self._probe()
        return self._safe

    def ready(self):
        """Like safe(), without waiting: False while the start-up probe has not decided
        (callers holding the document lock must not wait for it)."""
        if self._safe is None and os.environ.get("CALAMO_NO_PROBE"):
            return True
        return self._safe is True

    def _probe(self):
        import subprocess
        if os.environ.get("CALAMO_NO_PROBE"):
            return True
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--probe-reader"]
        else:
            app = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            cmd = [sys.executable, "-c", f"import sys; sys.path.insert(0, {app!r}); "
                   "from engine.handreader import probe_main; probe_main()"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=180,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode == 0 and "ok" in r.stdout:
                return True
            why = f"codice {r.returncode & 0xFFFFFFFF:#x}" if r.returncode else "nessuna risposta"
            tail = (r.stderr or "").strip().splitlines()[-3:]
        except Exception as e:
            why, tail = str(e)[:200], []
        self.error = ("Il lettore della scrittura a mano non riesce a partire su questo computer "
                      f"({why}): Calamo legge con l'OCR di Windows.")
        print("probe-reader:", why, *tail, file=sys.stderr, flush=True)
        return False

    def status(self):
        return {"installed": self.installed(), "runtime": self.runtime_ok(), "error": self.error,
                "device": self.device()}

    def device(self):
        """Where the image part of the reading runs: "gpu" (the graphics card) or "cpu"."""
        return "gpu" if self._gpu is not None else "cpu"

    def remove(self):
        """Deletes the downloaded files (to download them again after an error)."""
        with self._lock:
            self._enc = self._dec = self._tok = None
            self._lanes = []
            self._gpu = None
            self.error = None
            d = model_dir()
            for name, _ in FILES + [FAST, GPU, ("scelta-codificatore.json", []), ("scelta-scheda.json", [])]:
                for f in (name, name + ".part", name + ".new"):
                    try:
                        os.remove(os.path.join(d, f))
                    except OSError:
                        pass

    def fast_installed(self):
        return os.path.exists(os.path.join(model_dir(), FAST[0]))

    def prepare(self):
        """In the background at start: the fast encoder downloaded if missing, and measured
        against the other one on this computer, so the first reading does not wait for it;
        on a computer with a graphics card, its encoder too, measured the same way."""
        if not self.safe():
            return
        import onnxruntime as ort
        d = model_dir()
        try:
            self.download_fast()
            cpu = FAST[0] if self.use_fast and self._fast_wins(ort, d) else "encoder.onnx"
        except Exception:
            cpu = "encoder.onnx"
        if self.use_gpu and self.gpu_found():
            self._download_extra(GPU)
            self._gpu_wins(ort, d, cpu)

    def gpu_found(self):
        """A graphics card DirectML can use (onnxruntime-directml, Windows 10 and later)."""
        if self._gpu_found is None:
            found = False
            try:
                if not self.safe():
                    raise RuntimeError(self.error)
                import onnxruntime as ort
                if "DmlExecutionProvider" in ort.get_available_providers():
                    s = self._gpu_session(ort, os.path.join(model_dir(), "encoder.onnx"))
                    found = "DmlExecutionProvider" in s.get_providers()
            except Exception:
                pass
            self._gpu_found = found
        return self._gpu_found

    @staticmethod
    def _gpu_session(ort, path):
        o = ort.SessionOptions()
        o.enable_mem_pattern = False             # what DirectML asks for
        o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        o.log_severity_level = 3                 # no graphics card: no message, the processor reads
        return ort.InferenceSession(path, o, providers=["DmlExecutionProvider", "CPUExecutionProvider"])

    def download_fast(self, progress=None):
        """Fetch the fast encoder and check it opens; a reading in progress keeps the one it
        has, the next ones use the new one. Returns True when it is there."""
        return self._download_extra(FAST, progress)

    def _download_extra(self, entry, progress=None):
        name, urls = entry
        target = os.path.join(model_dir(), name)
        if os.path.exists(target):
            return True
        last = None
        for url in urls:
            try:
                self._fetch(url, target + ".new", lambda f: progress and progress(f))
                if not self.safe():
                    raise RuntimeError(self.error)
                import onnxruntime as ort
                sess = ort.InferenceSession(target + ".new", providers=["CPUExecutionProvider"])
                if [i.name for i in sess.get_inputs()][:1] != ["pixel_values"]:
                    raise RuntimeError("file non valido")
                del sess
                os.replace(target + ".new", target)
                last = None
                break
            except Exception as e:
                last = e
                try:
                    os.remove(target + ".new")
                except OSError:
                    pass
        if last is not None:
            raise RuntimeError(f"Download del lettore veloce non riuscito. {friendly(last)}")
        with self._lock:                        # the next reading opens the new encoder
            if self._lanes and not any(l.lock.locked() for l in self._lanes):
                self._enc = None
                self._lanes = []
        return True

    def download(self, progress=None):
        """Fetch the model files (resumable per file). progress(fraction)."""
        d = model_dir()
        todo = [(name, cands) for name, cands in FILES if not os.path.exists(os.path.join(d, name))]
        for k, (name, cands) in enumerate(todo):
            last = None
            for base in MIRRORS:
                for cand in cands:
                    try:
                        self._fetch(base + cand, os.path.join(d, name),
                                    lambda f: progress and progress((k + f) / len(todo)))
                        last = None
                        break
                    except Exception as e:     # try the next candidate / mirror
                        last = e
                if last is None:
                    break
            if last is not None:
                print(f"download {name}: {last!r}", file=sys.stderr, flush=True)
                raise RuntimeError(f"Download del lettore non riuscito. {friendly(last)}")
        try:
            self.download_fast()
        except Exception:
            pass                               # the reading works without it, only slower
        if progress:
            progress(1.0)
        return True

    @staticmethod
    def _fetch(url, target, progress):
        part = target + ".part"
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    progress(done / total)
        if total and done != total:               # (a connection cut midway raises nothing)
            os.remove(part)
            raise ConnectionError("file incompleto")
        if done < 64:
            os.remove(part)
            raise RuntimeError("file vuoto")
        os.replace(part, target)

    # ------------------------------------------------------------------ inference
    def _load(self):
        """Opens the model if needed. Returns the readers to use: a list of their own, so a
        new encoder swapped in meanwhile (see _download_extra) does not empty it."""
        if self.error:
            raise RuntimeError(self.error)
        if self._enc is None and not self.safe():
            raise RuntimeError(self.error)
        try:
            return self._open()
        except Exception as e:                  # a broken download: don't retry on every line
            print(f"reader: {e!r}", file=sys.stderr, flush=True)
            self.error = "Il lettore scaricato non si apre: il file è danneggiato. Scaricalo di nuovo."
            self._enc = None
            raise

    def _open(self):
        with self._lock:
            if self._enc is not None and self._lanes:
                return self._lanes
            import onnxruntime as ort
            from tokenizers import Tokenizer
            d = model_dir()
            # the fast encoder when it is there (see FAST) and when it is really faster on
            # this computer: on some processors the encoder of the first download already is
            fast = self.use_fast and os.path.exists(os.path.join(d, FAST[0])) and self._fast_wins(ort, d)
            enc = FAST[0] if fast else "encoder.onnx"
            # one reader per core, each with one thread, read the lines of a page side by side:
            # the model does not use many cores well, and the text of each line is written in
            # Python step by step, so readers of their own overlap that too. Measured on the 8
            # test forms (4 cores): 2 readers x 2 threads 145 s, 4 x 1 111 s, 6 or 8 x 1 about
            # 120 s and 130 MB more memory for each one
            cores = max(1, os.cpu_count() or 2)
            lanes = min(cores, 6)
            new = []
            for _ in range(lanes):
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = max(1, cores // lanes)
                opts.inter_op_num_threads = 1
                prov = ["CPUExecutionProvider"]
                new.append(types.SimpleNamespace(
                    lock=threading.Lock(),
                    enc=ort.InferenceSession(os.path.join(d, enc), opts, providers=prov),
                    dec=ort.InferenceSession(os.path.join(d, "decoder.onnx"), opts, providers=prov)))
            self._enc, self._dec = new[0].enc, new[0].dec
            self._gpu = None
            try:
                if (self.use_gpu and os.path.exists(os.path.join(d, GPU[0]))
                        and "DmlExecutionProvider" in ort.get_available_providers() and self._gpu_wins(ort, d, enc)):
                    self._gpu = types.SimpleNamespace(lock=threading.Lock(),
                                                      enc=self._gpu_session(ort, os.path.join(d, GPU[0])))
            except Exception:
                self._gpu = None                 # the processor reads, as without a graphics card
            self._tok = Tokenizer.from_file(os.path.join(d, "tokenizer.json"))
            cfg = {}
            for name in ("config.json", "generation_config.json"):
                try:
                    with open(os.path.join(d, name), encoding="utf-8") as f:
                        c = json.load(f)
                    cfg.update(c.get("decoder", {}) if isinstance(c.get("decoder"), dict) else {})
                    cfg.update({k: v for k, v in c.items() if not isinstance(v, dict)})
                except Exception:
                    pass
            self._start = int(cfg.get("decoder_start_token_id", 2))
            self._eos = int(cfg.get("eos_token_id", 2))
            try:
                with open(os.path.join(d, "preprocessor_config.json"), encoding="utf-8") as f:
                    pc = json.load(f)
            except Exception:
                pc = {}
            size = pc.get("size", 384)
            self._size = (size.get("height", 384), size.get("width", 384)) if isinstance(size, dict) else (size, size)
            self._mean = np.array(pc.get("image_mean", [0.5, 0.5, 0.5]), np.float32)
            self._std = np.array(pc.get("image_std", [0.5, 0.5, 0.5]), np.float32)
            self._dec_inputs = {i.name: i for i in self._dec.get_inputs()}
            self._logits = [self._dec.get_outputs()[0].name]
            self._enc_in = self._enc.get_inputs()[0].name
            self._lanes = new                    # only now: readers never see it half built
            return new

    @staticmethod
    def _fast_wins(ort, d):
        """Is the fast encoder faster than the one of the first download on this computer?
        Measured once (a second or two) and remembered with the processor and the version
        of onnxruntime; a new processor or onnxruntime measures again."""
        import platform
        what = f"{platform.processor()}|{os.cpu_count()}|{ort.__version__}"
        memo = os.path.join(d, "scelta-codificatore.json")
        try:
            with open(memo, encoding="utf-8") as f:
                m = json.load(f)
            if m.get("what") == what:
                return bool(m.get("fast"))
        except Exception:
            pass
        times = {}
        try:
            x = np.random.default_rng(0).random((1, 3, 384, 384), np.float32)
            import time
            for name in ("encoder.onnx", FAST[0]):
                o = ort.SessionOptions()
                o.intra_op_num_threads = max(1, os.cpu_count() or 2)
                s = ort.InferenceSession(os.path.join(d, name), o, providers=["CPUExecutionProvider"])
                for _ in range(2):
                    s.run(None, {"pixel_values": x})
                t = time.perf_counter()
                for _ in range(5):
                    s.run(None, {"pixel_values": x})
                times[name] = time.perf_counter() - t
            fast = times[FAST[0]] < times["encoder.onnx"] * 0.95       # clearly faster, or not worth it
        except Exception:
            return False
        try:
            with open(memo, "w", encoding="utf-8") as f:
                json.dump({"what": what, "fast": fast, "seconds": times}, f)
        except OSError:
            pass
        return fast

    @staticmethod
    def _gpu_wins(ort, d, cpu_enc):
        """Is the encoder on the graphics card clearly faster than on the processor, and does
        it compute the same? Measured once (a few seconds) and remembered with the processor,
        the version of onnxruntime and the encoder of the processor."""
        import platform
        import time
        what = f"{platform.processor()}|{os.cpu_count()}|{ort.__version__}|{cpu_enc}"
        memo = os.path.join(d, "scelta-scheda.json")
        try:
            with open(memo, encoding="utf-8") as f:
                m = json.load(f)
            if m.get("what") == what:
                return bool(m.get("gpu"))
        except Exception:
            pass
        info = {"what": what, "gpu": False}
        try:
            x = np.random.default_rng(0).random((1, 3, 384, 384), np.float32) * 2 - 1

            def timed(s):
                for _ in range(2):
                    out = s.run(None, {"pixel_values": x})[0]
                t = time.perf_counter()
                for _ in range(5):
                    s.run(None, {"pixel_values": x})
                return (time.perf_counter() - t) / 5, out
            o = ort.SessionOptions()
            o.intra_op_num_threads = max(1, os.cpu_count() or 2)
            cpu_s, _ = timed(ort.InferenceSession(os.path.join(d, cpu_enc), o, providers=["CPUExecutionProvider"]))
            _, ref = timed(ort.InferenceSession(os.path.join(d, GPU[0]), o, providers=["CPUExecutionProvider"]))
            gpu = HandReader._gpu_session(ort, os.path.join(d, GPU[0]))
            if "DmlExecutionProvider" in gpu.get_providers():
                gpu_s, out = timed(gpu)
                # the same numbers as the processor (a driver that computes wrong is not used)
                diff = float(np.abs(out - ref).max() / (np.abs(ref).max() + 1e-6))
                # readers side by side on the processor read about a fifth faster than one
                info.update(cpu=cpu_s, gpu_s=gpu_s, diff=diff, gpu=diff < 0.02 and gpu_s < 0.7 * 0.8 * cpu_s)
        except Exception as e:
            info["error"] = str(e)[:300]
        try:
            with open(memo, "w", encoding="utf-8") as f:
                json.dump(info, f)
        except OSError:
            pass
        return bool(info["gpu"])

    @staticmethod
    def clean(rgb):
        """The model was trained on single lines of dark ink on white paper: whatever the
        pen colour and the paper tone, the line becomes black ink on white, with full
        contrast; table borders and pieces of the lines above and below are removed."""
        from PIL import Image
        a = rgb[:, :, :3].astype(np.float32)
        gray = a.min(axis=2) * 0.5 + a.mean(axis=2) * 0.5      # coloured ink counts as dark
        # the paper's own brightness everywhere (shadows, creases, grain): divide it out
        H0, W0 = gray.shape
        k = max(min(H0, W0) // 3, 4)
        hb, wb = max(H0 // k, 1), max(W0 // k, 1)
        small = gray[:hb * k, :wb * k].reshape(hb, k, wb, k).max(axis=(1, 3)) if H0 >= k and W0 >= k else None
        if small is not None:
            bg = np.asarray(Image.fromarray(small.astype(np.uint8)).resize((W0, H0), Image.BILINEAR), np.float32)
            gray = np.clip(gray / np.maximum(bg, 1) * 255, 0, 255)
        paper = float(np.percentile(gray, 90))
        ink = float(np.percentile(gray, 1))
        if paper - ink < 20:
            return np.full(a.shape[:2] + (3,), 255, np.uint8)
        x = np.clip((gray - ink) / (paper - ink), 0, 1)
        x = np.where(x > 0.85, 1.0, x)                           # paper grain and shading go white
        dark = x < 0.5
        H, W = dark.shape
        # borders: columns dark almost top to bottom, rows dark across most of the width
        from .writers import rules
        cols = dark.mean(axis=0) > 0.9            # a border crosses the whole line; an "l" does not
        rows = dark.mean(axis=1) > 0.5
        line = rules(dark, max(H // 10, 2), chain=9, fill=0.75) | cols[None, :] | rows[:, None]
        for k in (1, 2):                                        # their anti-aliased edges too
            line[:, k:] |= line[:, :-k] & cols[None, :-k]
            line[:, :-k] |= line[:, k:] & cols[None, k:]
        x[line] = 1.0
        dark &= ~line
        # keep the band of text in the middle: what the crop caught of the lines around goes
        prof = dark.sum(axis=1)
        if prof.any():
            on = prof > max(prof.max() * 0.04, 0)
            bands, start = [], None
            for i, v in enumerate(on):
                if v and start is None:
                    start = i
                elif not v and start is not None:
                    bands.append((start, i))
                    start = None
            if start is not None:
                bands.append((start, H))
            if len(bands) > 1:
                main = max(bands, key=lambda b: prof[b[0]:b[1]].sum())
                keep = np.zeros(H, bool)
                keep[main[0]:main[1]] = True
                for b in bands:     # accents and dots just above, tails just below, stay
                    if b != main and min(abs(b[1] - main[0]), abs(b[0] - main[1])) < (main[1] - main[0]) * 0.35 \
                            and prof[b[0]:b[1]].sum() < prof[main[0]:main[1]].sum() * 0.25:
                        keep[b[0]:b[1]] = True
                x[~keep] = 1.0
                dark[~keep] = False
        # crop to the ink, with a margin like the training lines
        ys, xs = np.nonzero(dark)
        if len(xs):
            m = max(int((ys.max() - ys.min()) * 0.15), 3)
            x = x[max(ys.min() - m, 0):ys.max() + m + 1, max(xs.min() - m, 0):xs.max() + m + 1]
        g = (x * 255).astype(np.uint8)
        return np.repeat(g[:, :, None], 3, axis=2)

    def aspect(self, rgb):
        """Width / height of the ink of a line, as the reader saw it (cleaned)."""
        rgb = np.ascontiguousarray(rgb)
        a = self._aspects.get(self._key(rgb, 0))
        if a is None:
            c = self.clean(rgb)
            a = c.shape[1] / max(c.shape[0], 1)
        return a

    def _pixels(self, rgb):
        from PIL import Image
        c = self.clean(rgb)
        with self._mem:
            self._aspects[self._key(rgb, 0)] = c.shape[1] / max(c.shape[0], 1)
            while len(self._aspects) > 4000:
                self._aspects.pop(next(iter(self._aspects)))
        img = Image.fromarray(c)
        img = img.resize((self._size[1], self._size[0]), Image.BILINEAR)
        x = (np.asarray(img, np.float32) / 255.0 - self._mean) / self._std
        return x.transpose(2, 0, 1)[None]

    @staticmethod
    def _key(rgb, max_tokens):
        import hashlib
        return hashlib.blake2b(rgb.tobytes(), digest_size=16).hexdigest() + str(rgb.shape) + str(max_tokens)

    def _remember(self, key, value):
        with self._mem:                         # several readers write at the same time
            self._seen[key] = value
            while len(self._seen) > 4000:
                self._seen.pop(next(iter(self._seen)))

    def read(self, rgb, max_tokens=48):
        """Reads one line image (H x W x 3, uint8). Returns (text, confidence 0..1).
        A line already read (the page read again, a writing marked again, a line read ahead
        by read_ahead) is not read twice."""
        rgb = np.ascontiguousarray(rgb)
        key = self._key(rgb, max_tokens)
        hit = self._seen.get(key)
        if hit is None:
            lanes = self._load()
            hit = self._read(rgb, max_tokens, self._free_lane(lanes))
            self._remember(key, hit)
        return hit

    @staticmethod
    def _free_lane(lanes):
        for lane in lanes:
            if not lane.lock.locked():
                return lane
        return lanes[0]

    def read_ahead(self, crops, max_tokens=48, cancelled=None):
        """Read many lines at once, each reader taking the next one as soon as it is free;
        the results wait in memory for read(). Returns how many were read."""
        lanes = self._load()
        todo, keys = [], set()
        for c in crops:
            c = np.ascontiguousarray(c)
            k = self._key(c, max_tokens)
            if k not in self._seen and k not in keys and c.size:
                keys.add(k)
                todo.append((k, c))
        if not todo:
            return 0
        queue = list(reversed(todo))
        guard = threading.Lock()

        def work(lane):
            while True:
                if cancelled and cancelled():
                    return
                with guard:
                    if not queue:
                        return
                    k, c = queue.pop()
                try:
                    self._remember(k, self._read(c, max_tokens, lane))
                except Exception:
                    return
        threads = [threading.Thread(target=work, args=(lane,), daemon=True) for lane in lanes[1:]]
        for t in threads:
            t.start()
        work(lanes[0])
        for t in threads:
            t.join()
        return len(todo)

    def _read(self, rgb, max_tokens, lane=None):
        lanes = self._load()
        lane = lane or lanes[0]
        px = self._pixels(rgb)
        hidden, gpu = None, self._gpu
        if gpu is not None:                      # the image on the graphics card, one at a time,
            try:                                 # while the other readers write their text
                with gpu.lock:
                    hidden = gpu.enc.run(None, {self._enc_in: px})[0]
            except Exception:
                self._gpu = None                 # a driver error: the processor from now on
        with lane.lock:
            if hidden is None:
                hidden = lane.enc.run(None, {self._enc_in: px})[0]
            return self._decode(lane, hidden, max_tokens)

    def _decode(self, lane, hidden, max_tokens):
        ids, logps = [self._start], []
        for _ in range(max_tokens):
            feeds = {}
            for name, inp in self._dec_inputs.items():
                if name == "input_ids":
                    feeds[name] = np.array([ids], dtype=np.int64)
                elif name == "encoder_hidden_states":
                    feeds[name] = hidden
                elif name == "encoder_attention_mask":
                    feeds[name] = np.ones(hidden.shape[:2], dtype=np.int64)
                elif name == "use_cache_branch":
                    feeds[name] = np.array([False])
                elif name.startswith("past_key_values"):
                    shape = [1 if not isinstance(d, int) else d for d in inp.shape]
                    shape[2] = 0 if ".decoder." in name else hidden.shape[1]
                    feeds[name] = np.zeros(shape, dtype=np.float32)
            logits = lane.dec.run(self._logits, feeds)[0][0, -1]     # only the logits are used
            logits = logits - logits.max()
            p = np.exp(logits)
            p /= p.sum()
            nxt = int(np.argmax(p))
            if nxt == self._eos:
                break
            ids.append(nxt)
            logps.append(float(np.log(p[nxt] + 1e-9)))
        text = self._tok.decode(ids[1:], skip_special_tokens=True).strip()
        conf = float(np.exp(np.mean(logps))) if logps else 0.0
        return text, conf


READER = HandReader()
