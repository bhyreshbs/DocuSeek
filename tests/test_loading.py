"""PDF loading and chunking."""

import pymupdf
import pytest

from docuseek import config
from docuseek.indexing import chunk_pages, get_embedder
from docuseek.loaders import DocumentError, Page, load_pdf
from tests.conftest import SAMPLE_PDF


def make_pdf(text: str = "", **save_options) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text)
    return doc.tobytes(**save_options)


def test_sample_pdf_keeps_page_numbers_and_splits_ligatures():
    pages = load_pdf(SAMPLE_PDF.read_bytes(), "handbook.pdf")
    assert [p.number for p in pages] == [1, 2, 3, 4, 5]
    assert "finance director" in " ".join(pages[2].text.split())


def test_scanned_pdf_gets_a_clear_message():
    with pytest.raises(DocumentError, match="scanned"):
        load_pdf(make_pdf(), "scan.pdf")


@pytest.mark.parametrize("data", [b"", b"this is not a pdf"])
def test_broken_pdf_gets_a_clear_message(data):
    with pytest.raises(DocumentError, match="could not be opened"):
        load_pdf(data, "broken.pdf")


def test_password_protected_pdf_gets_a_clear_message():
    data = make_pdf("secret", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
    with pytest.raises(DocumentError, match="password"):
        load_pdf(data, "locked.pdf")


def test_long_page_is_split_with_overlap_and_nothing_lost():
    words = [f"word{i}" for i in range(600)]
    chunks = chunk_pages([Page("a.pdf", 7, " ".join(words))])
    tokenizer = get_embedder().tokenizer
    assert len(chunks) > 1
    assert all(c.page == 7 for c in chunks)
    assert all(len(tokenizer.tokenize(c.text)) <= config.CHUNK_TOKENS + 5 for c in chunks)
    assert chunks[1].text[:40] in chunks[0].text
    covered = " ".join(c.text for c in chunks)
    assert all(word in covered for word in words)
