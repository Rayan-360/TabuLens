"""DocumentProcessor: a PDF or an image -> pages ready for table extraction.

Each page has:
  - an image (what the table models look at), and
  - for digital PDFs, the page's own text layer, so cell text can be read
    exactly instead of by OCR. Scanned PDFs and photos have no text layer and
    fall back to TrOCR.

Rendering: pypdfium2. Text layer: pdfplumber. Both permissively licensed.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass

from PIL import Image, ImageOps

MAX_PAGES = 20        # a longer PDF is cut here (annual reports: upload the relevant pages)
RENDER_SCALE = 2.0    # 144 DPI: enough detail for the table models and OCR
PREVIEW_WIDTH = 1100
MIN_WORDS = 5         # fewer words than this on a page = scanned, no usable text layer


@dataclass
class Page:
    number: int                       # 1-based
    image: Image.Image
    words: list[dict] | None = None   # text layer in IMAGE pixels: {text, x0, y0, x1, y1}

    @property
    def has_text(self) -> bool:
        return self.words is not None

    def text_in(self, box: tuple[float, float, float, float]) -> str | None:
        """Text-layer words whose centre lies inside box, in reading order.

        None when the page has no text layer (the caller should OCR instead).
        """
        if self.words is None:
            return None
        x0, y0, x1, y1 = box
        inside = [w for w in self.words
                  if x0 <= (w["x0"] + w["x1"]) / 2 <= x1 and y0 <= (w["y0"] + w["y1"]) / 2 <= y1]
        return reading_order(inside)


def reading_order(words: list[dict]) -> str:
    """Join words line by line (top to bottom), left to right within a line."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["y0"] + w["y1"]) / 2):
        yc = (w["y0"] + w["y1"]) / 2
        if lines and lines[-1][0]["y0"] <= yc <= lines[-1][0]["y1"]:
            lines[-1].append(w)
        else:
            lines.append([w])
    return " ".join(w["text"] for line in lines for w in sorted(line, key=lambda w: w["x0"]))


def preview(image: Image.Image) -> str:
    """A page image as a small JPEG data URL, for showing the page next to its tables."""
    if image.width > PREVIEW_WIDTH:
        image = image.resize((PREVIEW_WIDTH, round(image.height * PREVIEW_WIDTH / image.width)))
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _upright(image: Image.Image) -> Image.Image:
    """Turned the way a phone says it should be, with white behind any see-through parts."""
    image = ImageOps.exif_transpose(image)
    if image.has_transparency_data:
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
    return image.convert("RGB")


def _trimmed(page) -> tuple[float, float]:
    """How much of a PDF page is cropped away on the left and at the top, as it is displayed."""
    mx0, my0, mx1, my1 = page.get_mediabox()
    cx0, cy0, cx1, cy1 = page.get_cropbox()
    left, bottom, right, top = (max(0, x) for x in (cx0 - mx0, cy0 - my0, mx1 - cx1, my1 - cy1))
    return {0: (left, top), 90: (bottom, left), 180: (right, bottom), 270: (top, right)}[page.get_rotation() % 360]


def is_pdf(data: bytes, mime_type: str = "") -> bool:
    return data[:5] == b"%PDF-" or mime_type == "application/pdf"


def load(data: bytes, mime_type: str = "") -> tuple[list[Page], int]:
    """Bytes of a PDF or image -> (pages, total page count in the file)."""
    if not is_pdf(data, mime_type):
        from PIL import UnidentifiedImageError
        try:
            return [Page(1, _upright(Image.open(io.BytesIO(data))))], 1
        except UnidentifiedImageError as e:
            raise ValueError("Unsupported file: upload a PDF or an image (PNG, JPG).") from e

    import pdfplumber
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as e:
        raise ValueError(f"Could not open the PDF ({e}). Is it password-protected or damaged?") from e

    pages: list[Page] = []
    total = len(pdf)
    with pdfplumber.open(io.BytesIO(data)) as plumber:
        for i in range(min(total, MAX_PAGES)):
            image = pdf[i].render(scale=RENDER_SCALE).to_pil().convert("RGB")
            # The picture shows only the cropped page, but pdfplumber places words on the full one.
            corner = plumber.pages[i].mediabox
            left, top = (a + b for a, b in zip(_trimmed(pdf[i]), corner))
            raw = plumber.pages[i].extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)
            words = [{"text": w["text"],
                      "x0": (w["x0"] - left) * RENDER_SCALE, "y0": (w["top"] - top) * RENDER_SCALE,
                      "x1": (w["x1"] - left) * RENDER_SCALE, "y1": (w["bottom"] - top) * RENDER_SCALE} for w in raw]
            words = [w for w in words if 0 < w["x1"] and w["x0"] < image.width and 0 < w["y1"] and w["y0"] < image.height]
            pages.append(Page(i + 1, image, words if len(words) >= MIN_WORDS else None))
    pdf.close()
    return pages, total
