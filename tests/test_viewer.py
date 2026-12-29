"""The document viewer: page images, highlights, and the messages behind them."""

import base64

import pytest

from docuseek.answering import excerpt
from docuseek.loaders import load_pdf
from docuseek.pipeline import Workspace
from docuseek.viewer import draw_page, find_text, page_sizes
from tests.conftest import SAMPLE_PDF
from tests.test_session import finish, session  # noqa: F401  (session is a fixture)

DATA = SAMPLE_PDF.read_bytes()


def test_page_is_drawn_as_a_jpeg():
    assert len(page_sizes(DATA)) == 5
    prefix, image = draw_page(DATA, 1).split(",")
    assert prefix == "data:image/jpeg;base64" and base64.b64decode(image)[:2] == b"\xff\xd8"


@pytest.mark.parametrize("page, answer", [
    (2, "You get 24 days of paid annual leave"), (3, "The allowance is $55 for domestic trips"),
    (3, "Trips above $2,500 need approval from the finance director"), (5, "Batch E-417 had a faulty valve seal"),
])
def test_every_cited_sentence_is_found_on_its_page(page, answer):
    text = load_pdf(DATA, "a.pdf")[page - 1].text
    boxes = find_text(DATA, page, excerpt(text, answer)[1])
    assert boxes
    assert all(0 <= value <= 1 for box in boxes for value in box)


def test_missing_text_gives_no_highlight():
    assert find_text(DATA, 1, "this sentence is not there") == []
    assert find_text(DATA, 1, "") == []


def test_open_then_draw_then_drop_images(session):  # noqa: F811
    session.handle([{"n": 1, "type": "sample", "name": "bluepeak_handbook.pdf"}])
    doc_id = finish(session)["documents"][0]["id"]
    session.handle([{"n": 2, "type": "open", "id": doc_id, "page": 3, "text": "Alcohol is not covered."}])
    viewer = session.view()["viewer"]
    assert viewer["page"] == 3 and len(viewer["sizes"]) == 5 and viewer["boxes"]
    session.handle([{"n": 3, "type": "pages", "id": doc_id, "pages": [3, 99]}])
    assert [i["page"] for i in session.view()["parts"]] == [3]
    session.handle([], parts_seen=2)
    assert session.view()["parts"]  # not confirmed yet
    session.handle([], parts_seen=3)
    assert session.view()["parts"] == []


def test_two_files_with_the_same_name_get_different_names():
    workspace = Workspace()
    first = workspace.add(DATA, "report.pdf")
    second = workspace.add(DATA + b"\n", "report.pdf")
    assert [first.name, second.name] == ["report.pdf", "report (2).pdf"]
    assert second.content.chunks[0].file_name == "report (2).pdf"


def test_open_a_table_and_read_its_rows(session):  # noqa: F811
    session.handle([{"n": 1, "type": "sample", "name": "bluepeak_staff.xlsx"}])
    doc_id = finish(session)["documents"][0]["id"]
    session.handle([{"n": 2, "type": "open", "id": doc_id, "sheet": 1}, {"n": 3, "type": "rows", "id": doc_id, "sheet": 1, "offset": 2}])
    view = session.view()
    assert view["viewer"]["kind"] == "TABLE" and [s["rows"] for s in view["viewer"]["sheets"]] == [8, 5]
    assert view["parts"][0]["rows"][0] == ["Finance", "180000"]
    assert view["suggestions"] == ["What is the average salary in each department?"]
