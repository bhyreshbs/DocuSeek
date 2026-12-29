"""Draw PDF pages as images for the document viewer, and find a quoted sentence on a page."""

import base64

import pymupdf

from docuseek import config
from docuseek.loaders import PDF_LOCK, TEXT_FLAGS


def page_sizes(data: bytes) -> list[tuple[float, float]]:
    """Return the width and height of every page, so the viewer can lay them out before drawing them."""
    with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as doc:
        return [(round(page.rect.width, 1), round(page.rect.height, 1)) for page in doc]


def draw_page(data: bytes, number: int) -> str:
    """Return one page as a JPEG that can be used directly as an image source."""
    with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as doc:
        page = doc[number - 1]
        scale = config.VIEWER_PAGE_WIDTH / page.rect.width
        image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("jpg", jpg_quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(image).decode()


def find_text(data: bytes, number: int, text: str) -> list[tuple[float, float, float, float]]:
    """Find the text on a page and return one box per line: left, top, width and height, as parts of the page (0-1).

    It compares word by word, so line breaks and extra spaces in the PDF don't matter.
    """
    wanted = text.split()
    with PDF_LOCK, pymupdf.open(stream=data, filetype="pdf") as doc:
        page = doc[number - 1]
        words = page.get_text("words", flags=TEXT_FLAGS)  # (x0, y0, x1, y1, word, block, line, position)
        width, height = page.rect.width, page.rect.height

    found = [word[4] for word in words]
    for start in range(len(found) - len(wanted) + 1):
        if wanted and found[start : start + len(wanted)] == wanted:
            break
    else:
        return []

    lines: dict[tuple[int, int], pymupdf.Rect] = {}
    for x0, y0, x1, y1, _, block, line, _ in words[start : start + len(wanted)]:
        box = pymupdf.Rect(x0, y0, x1, y1)
        lines[block, line] = lines[block, line] | box if (block, line) in lines else box
    return [(b.x0 / width, b.y0 / height, b.width / width, b.height / height) for b in lines.values()]
