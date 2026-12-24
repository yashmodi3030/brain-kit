"""Turn a file into text. Runs in a separate, limited process so a bad file cannot hurt the queue."""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
MEDIA = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".opus", ".aac", ".mp4", ".mkv", ".mov", ".webm", ".avi"}
LINK_FILES = {".url", ".webloc", ".desktop"}
OLD_OFFICE = {".doc", ".xls", ".ppt"}
MAX_CHARS = 1_000_000
MAX_UNPACKED = 300 * 1024 * 1024
MAX_OCR_PAGES = 30
URL_RE = re.compile(r"https?://[^\s<>\"'\])}]+")


class Problem(Exception):
    """The file cannot be read; the message says why."""


def decode(data: bytes) -> str | None:
    """Text if this looks like text, else None."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        odd = sum(b < 32 and b not in (9, 10, 12, 13, 27) for b in data)
        return data.decode("cp1252", "replace") if odd <= len(data) * 0.01 else None


def html_text(html: str) -> str:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "template", "svg", "nav", "footer", "form"]):
        tag.decompose()
    for tag in soup.select("[role=navigation], [hidden], .interlanguage-link, .mw-portlet, .mw-editsection"):
        if not tag.decomposed:
            tag.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    for tag in root.find_all(["h1", "h2", "h3", "h4"]):
        tag.insert_before("\n\n" + "#" * int(tag.name[1]) + " ")
    for tag in root.find_all(["p", "li", "br", "tr", "div", "pre"]):
        tag.insert_before("\n")
    text = re.sub(r"[ \t]+", " ", root.get_text())
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return f"# {title}\n\n{text}" if title and not text.startswith("# ") else text


def ocr_engine():
    """Tesseract if installed, else RapidOCR if installed, else None."""
    if shutil.which("tesseract"):
        def run(path):
            r = subprocess.run(["tesseract", str(path), "stdout"], capture_output=True, text=True, timeout=120)
            return r.stdout.strip()
        return run
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        return None
    engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)

    def run(path):
        found, _ = engine(str(path))
        return "\n".join(line[1] for line in found or [])
    return run


def small_jpeg(src, out: Path) -> str:
    from PIL import Image, ImageOps
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1568, 1568))
        im.save(out, "JPEG", quality=85)
    return str(out)


def read_pdf(path: Path, work: Path) -> dict:
    from pypdf import PdfReader
    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(""):
        raise Problem("password-protected PDF")
    n = len(reader.pages)
    if not n:
        raise Problem("PDF has no pages")
    text = "\n\n".join((p.extract_text() or "").strip() for p in reader.pages).strip()
    meta = {"pages": n}
    if len(text) >= 25 * n:
        return {"text": text, "meta": meta}
    # Almost no text: treat it as a scan.
    shots = []
    if shutil.which("pdftoppm"):
        subprocess.run(["pdftoppm", "-r", "150", "-l", str(MAX_OCR_PAGES), "-jpeg", str(path), str(work / "page")],
                       check=True, capture_output=True, timeout=180)
        shots = sorted(work.glob("page*.jpg"))
    else:
        for i, page in enumerate(reader.pages[:MAX_OCR_PAGES]):
            for img in list(page.images)[:1]:
                out = work / f"page{i:04}.png"
                img.image.convert("RGB").save(out)
                shots.append(out)
    ocr = ocr_engine()
    if ocr:
        text = "\n\n".join(filter(None, [text, *(ocr(s) for s in shots)])).strip()
        meta["read_with"] = "OCR"
        if n > MAX_OCR_PAGES:
            meta["note"] = f"only the first {MAX_OCR_PAGES} of {n} pages were read"
    if not text and not shots:
        raise Problem("PDF has no readable text or images")
    images = [small_jpeg(s, work / f"img{i}.jpg") for i, s in enumerate(shots[:3])]
    return {"text": text, "meta": meta, "images": images}


def check_zip(path: Path) -> None:
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
            raise Problem("unpacks to an unsafe size")


def read_office(path: Path, ext: str) -> dict:
    with open(path, "rb") as fh:
        if fh.read(8) == bytes.fromhex("d0cf11e0a1b11ae1"):
            raise Problem("password-protected or old-format Office file")
    check_zip(path)
    if ext == ".docx":
        import docx
        d = docx.Document(str(path))
        parts = []
        for block in d.iter_inner_content():
            if hasattr(block, "rows"):
                parts += [" | ".join(c.text.strip() for c in row.cells) for row in block.rows]
            else:
                parts.append(block.text)
        return {"text": "\n".join(parts), "meta": {}}
    if ext == ".pptx":
        from pptx import Presentation
        parts = []
        for i, slide in enumerate(Presentation(str(path)).slides, 1):
            parts.append(f"## Slide {i}")
            for shape in slide.shapes:
                if shape.has_text_frame:
                    parts.append(shape.text_frame.text)
                if getattr(shape, "has_table", False) and shape.has_table:
                    parts += [" | ".join(c.text for c in row.cells) for row in shape.table.rows]
            if slide.has_notes_slide:
                parts.append("Notes: " + slide.notes_slide.notes_text_frame.text)
        return {"text": "\n".join(parts), "meta": {}}
    import openpyxl
    book = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    parts = []
    for sheet in book.worksheets:
        parts.append(f"## Sheet: {sheet.title}")
        for r, row in enumerate(sheet.iter_rows(values_only=True)):
            if r >= 500:
                parts.append("(more rows not shown)")
                break
            if any(c is not None for c in row):
                parts.append(" | ".join("" if c is None else str(c) for c in row[:50]))
    return {"text": "\n".join(parts), "meta": {}}


def read_archive(path: Path) -> dict:
    """List contents and read small text files in memory. Nothing is unpacked to disk or run."""
    entries, samples, odd, budget = [], [], [], 400_000
    limit_note = ""

    def consider(name, size, opener):
        nonlocal budget
        entries.append(f"- {name} ({size} bytes)")
        if name.startswith(("/", "\\")) or ".." in re.split(r"[\\/]", name) or re.match(r"^[A-Za-z]:", name):
            odd.append(name)
            return
        if size <= 100_000 and budget > 0:
            with opener() as fh:
                data = fh.read(min(100_000, budget))
            budget -= len(data)
            text = decode(data)
            if text and text.strip():
                samples.append(f"## {name}\n{text}")

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if any(i.flag_bits & 1 for i in infos):
                raise Problem("password-protected archive")
            if sum(i.file_size for i in infos) > MAX_UNPACKED:
                limit_note = "very large when unpacked; only listed"
                budget = 0
            for i in infos[:1000]:
                consider(i.filename, i.file_size, lambda i=i: z.open(i))
            total = len(infos)
    elif tarfile.is_tarfile(path):
        total = seen = 0
        with tarfile.open(path, "r|*") as tf:  # streaming, so a bomb is cut off early
            for m in tf:
                seen += m.size
                if seen > MAX_UNPACKED or total >= 1000:
                    limit_note = "very large; only partly listed"
                    break
                if m.isfile():
                    total += 1
                    consider(m.name, m.size, lambda m=m: tf.extractfile(m))
    else:
        raise Problem("archive type not supported or file is damaged")
    meta = {"files_inside": total}
    if odd:
        meta["warning"] = f"{len(odd)} entries try to escape the folder when unpacked; do not unpack carelessly"
    if limit_note:
        meta["note"] = limit_note
    return {"text": "Archive contents:\n" + "\n".join(entries) + "\n\n" + "\n\n".join(samples), "meta": meta}


def gpu_ready() -> bool:
    """True if an NVIDIA card and the libraries from the [gpu] extra can be used."""
    import ctypes
    from importlib.util import find_spec
    try:
        import ctranslate2
        spec = find_spec("nvidia")
        if not spec or not ctranslate2.get_cuda_device_count():
            return False
        for name in ("cublas", "cudnn"):  # load them by hand: they are not in a system folder
            libs = [p for root in spec.submodule_search_locations for p in sorted((Path(root) / name / "lib").glob("*.so*"))]
            if not libs:
                return False
            for lib in libs:
                try:
                    ctypes.CDLL(str(lib), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass  # optional parts may need other libraries; the main ones are checked by using them
        return True
    except Exception:
        return False


def transcribe(path: Path) -> tuple[str, float, str, str]:
    """(text, seconds, language, device). Uses the graphics card if it works, else the processor."""
    from faster_whisper import BatchedInferencePipeline, WhisperModel
    for device in (["cuda"] if gpu_ready() else []) + ["cpu"]:
        try:
            try:  # downloads about 500 MB the first time, then works offline
                model = WhisperModel("small", device=device, compute_type="int8_float16" if device == "cuda" else "int8",
                                     cpu_threads=min(4, os.cpu_count() or 4))
            except Exception as e:
                if device == "cuda":
                    raise
                raise Problem("speech model could not be loaded; it needs internet the first time") from e
            segments, info = BatchedInferencePipeline(model).transcribe(str(path), batch_size=4, beam_size=1)
            return "\n".join(s.text.strip() for s in segments), info.duration, info.language, device
        except Exception:  # card busy, out of memory, or missing libraries
            if device == "cpu":
                raise


def read_media(path: Path) -> dict:
    """Speech to text on this computer, if the optional [audio] extra is installed."""
    meta = {"size_bytes": path.stat().st_size}
    text = ""
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        meta["note"] = "not transcribed: speech recognition is not installed"
    else:
        import av
        with av.open(str(path)) as media:  # a damaged file fails here
            if not media.streams.audio:
                meta["note"] = "not transcribed: this video has no sound"
        if "note" not in meta:
            text, seconds, language, device = transcribe(path)
            meta |= {"minutes": round(seconds / 60, 1), "language": language, "read_with": "speech recognition",
                     "ran_on": "graphics card" if device == "cuda" else "processor"}
            if not text:
                meta["note"] = "no speech was found"
    return {"text": text or f"Recording named {path.name}. No transcript is available.", "meta": meta}


def extract(path: Path, name: str, work: Path) -> dict:
    ext = os.path.splitext(name)[1].lower()
    if path.stat().st_size == 0:
        raise Problem("empty file")
    if ext == ".pdf":
        return {"kind": "pdf", **read_pdf(path, work)}
    if ext in (".docx", ".pptx", ".xlsx"):
        return {"kind": ext[1:], **read_office(path, ext)}
    if ext in OLD_OFFICE:
        raise Problem("old Office format; save it as docx, xlsx, pptx or pdf and add it again")
    if ext in IMAGES:
        shot = small_jpeg(path, work / "img.jpg")
        ocr = ocr_engine()
        return {"kind": "image", "text": ocr(shot) if ocr else "", "meta": {}, "images": [shot]}
    if ext in MEDIA:
        return {"kind": "recording", **read_media(path)}
    if ext in (".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".rar", ".7z"):
        return {"kind": "archive", **read_archive(path)}
    data = path.read_bytes()
    text = decode(data)
    if text is None:
        if ext == ".webloc":
            import plistlib
            text = plistlib.loads(data).get("URL", "")
        else:
            raise Problem("unknown file type")
    if not text.strip():
        raise Problem("file has no content")
    if ext in LINK_FILES:
        m = re.search(r"(?im)^\s*URL=(\S+)", text) or re.search(r"<string>(.*?)</string>", text)
        urls = [m.group(1)] if m else URL_RE.findall(text)
        if not urls:
            raise Problem("no link found in this file")
        return {"kind": "link", "text": urls[0], "urls": urls[:1], "meta": {}}
    urls = list(dict.fromkeys(u.rstrip(".,;:!?") for u in URL_RE.findall(text)))
    if ext in (".html", ".htm"):
        return {"kind": "web page", "text": html_text(text), "meta": {}}
    if ext in ("", ".txt", ".md") and urls and len(urls) <= 5 and len(text) < 3000:
        only = not re.sub(r"[\s\-*>]+", "", URL_RE.sub("", text))
        return {"kind": "link" if only else "note", "text": text, "urls": urls, "meta": {}}
    return {"kind": "note" if ext in ("", ".txt", ".md") else ext[1:], "text": text, "meta": {}}


def child_main() -> None:
    import resource
    path, name, work = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    if not is_media(name):  # graphics card drivers reserve far more address space than they use
        resource.setrlimit(resource.RLIMIT_AS, (6 * 1024**3, 6 * 1024**3))
    try:
        out = extract(path, name, work)
        out["text"] = out["text"][:MAX_CHARS]
    except Problem as e:
        out = {"problem": str(e)}
    except (Exception, RecursionError) as e:  # any parser failure means the file is unreadable to us
        out = {"problem": f"damaged or unreadable file ({type(e).__name__})"}
    (work / "result.json").write_text(json.dumps(out))


def is_media(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in MEDIA


def time_limit(name: str) -> int:
    """Seconds. Turning hours of speech into text takes far longer than reading a document."""
    return 4 * 3600 if is_media(name) else 420


def run_extract(path: Path, name: str, work: Path, timeout: int | None = None) -> dict:
    """Parent side: run child_main with a time limit and always return a dict."""
    timeout = timeout or time_limit(name)
    work.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")}
    env["OMP_NUM_THREADS"] = "2"
    code = "from brain_kit.extract import child_main; child_main()"
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen([sys.executable, "-I", "-c", code, str(path), name, str(work)], cwd=work, env=env,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err, start_new_session=True)
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
            return {"problem": "took too long to read"}
    result = work / "result.json"
    if not result.exists():
        return {"problem": "damaged or unreadable file (the reader stopped)"}
    return json.loads(result.read_text())
