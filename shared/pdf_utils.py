from __future__ import annotations
import base64
import io
from dataclasses import dataclass
import pymupdf as fitz  # PyMuPDF
from PIL import Image


@dataclass
class PageData:
    page_number: int  
    text: str
    image_b64: str  
    width: int
    height: int


def load_pdf_pages(pdf_path: str, dpi: int = 150) -> list[PageData]:
    """Render every page of a PDF into a PageData object."""
    doc = fitz.open(pdf_path)
    pages: list[PageData] = []

    zoom = dpi / 72  # PDF default is 72 dpi
    mat = fitz.Matrix(zoom, zoom)

    for i, page in enumerate(doc):
        text = page.get_text("text") or ""

        pix = page.get_pixmap(matrix=mat)
        img_bytes = pix.tobytes("png")

        img = Image.open(io.BytesIO(img_bytes))
        max_dim = 1600
        if max(img.size) > max_dim:
            ratio = max_dim / max(img.size)
            img = img.resize(
                (int(img.size[0] * ratio), int(img.size[1] * ratio)),
                Image.LANCZOS,
            )
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        image_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

        pages.append(
            PageData(
                page_number=i + 1,
                text=text,
                image_b64=image_b64,
                width=img.size[0],
                height=img.size[1],
            )
        )

    doc.close()
    return pages


def get_pdf_page_count(pdf_path: str) -> int:
    """Get total page count of PDF without rendering images."""
    doc = fitz.open(pdf_path)
    count = len(doc)
    doc.close()
    return count


def chunk_pdf_pages(pages: list[PageData], chunk_size: int = 25) -> list[list[PageData]]:
    """Split pages into chunks for batch processing."""
    return [pages[i : i + chunk_size] for i in range(0, len(pages), chunk_size)]


def page_looks_empty_of_products(page: PageData) -> bool:
    """Check if page is empty or cover/index page."""
    text = page.text.strip()
    if len(text) < 15 and not text:
        return True
    return False
