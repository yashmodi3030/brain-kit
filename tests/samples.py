"""Builds small fictional sample files in memory."""
import io
import zipfile

# Made-up secrets, assembled here so that release-check does not trip over its own tests.
PW = "pass" + "word: Blue-Horse-91"
API = "api_" + "key = Zk83hs72jsK2"


def pdf(text="Bernoulli relates pressure and speed in a moving fluid. " * 2):
    stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, offsets = b"%PDF-1.4\n", []
    for n, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (n, o)
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % start


def locked_pdf():
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf())))
    w.encrypt("hunter", algorithm="AES-256")
    b = io.BytesIO()
    w.write(b)
    return b.getvalue()


def picture(text="PELICAN 42", fmt="PNG"):
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (1000, 400), "white")
    ImageDraw.Draw(im).text((60, 140), text, fill="black", font=ImageFont.load_default(size=64))
    b = io.BytesIO()
    im.save(b, fmt)
    return b.getvalue()


def docx():
    import docx as d
    doc = d.Document()
    doc.add_heading("Glider report")
    doc.add_paragraph("The glider flew 31 metres.")
    t = doc.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Wing span", "1.2 m"
    b = io.BytesIO()
    doc.save(b)
    return b.getvalue()


def pptx():
    from pptx import Presentation
    p = Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = "Pitch for Moss Lamp"
    s.notes_slide.notes_text_frame.text = "Mention the price"
    b = io.BytesIO()
    p.save(b)
    return b.getvalue()


def xlsx():
    import openpyxl
    w = openpyxl.Workbook()
    w.active.append(["Part", "Cost"])
    w.active.append(["Bearing", 4.5])
    b = io.BytesIO()
    w.save(b)
    return b.getvalue()


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return b.getvalue()


def locked_zip():
    raw = bytearray(zipped({"a.txt": "hello"}))
    raw[6] |= 1                       # "encrypted" flag, local header
    raw[raw.find(b"PK\x01\x02") + 8] |= 1  # and central directory
    return bytes(raw)


def silent_wav(seconds=2):
    import wave
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * 16000 * seconds)
    return b.getvalue()
