"""The Streamlit page: upload files, chat, and show each answer with its sources."""

import hashlib
from dataclasses import dataclass

import streamlit as st

from docuseek import config
from docuseek.indexing import DocumentIndex, EmbeddedFile, build_index, embed_file
from docuseek.llm import CLOUD, PRIVATE, LLMError, get_provider
from docuseek.loaders import DocumentError, load_pdf
from docuseek.router import Answer, answer_question


@dataclass(frozen=True)
class Turn:
    question: str
    answer: Answer
    mode: str  # the mode that wrote the answer


@st.cache_resource(show_spinner=False, max_entries=20)
def embed_cached(file_hash: str, file_name: str, _data: bytes) -> EmbeddedFile:
    """Streamlit reruns the script on every click. The file hash makes sure each file is indexed once."""
    return embed_file(load_pdf(_data, file_name))


def safe_markdown(text: str) -> str:
    """Stop $ from turning into maths, and stop images, which could send data to another site."""
    return text.replace("$", "\\$").replace("![", "!\\[")


def choose_mode() -> str:
    """Draw the Cloud / Private switch and say what each mode sends to the internet."""
    with st.sidebar:
        mode = st.radio("Answer with", [CLOUD, PRIVATE], horizontal=True, key="mode")
        if mode == CLOUD:
            st.caption("Uses Google Gemini. Your question and the matching document text are sent to Google.")
        else:
            st.caption("Uses a model on this laptop. The first answer can take over a minute while it loads.")
            st.warning("Your documents stay on this laptop, but web searches still go online.")
        try:
            get_provider(mode).check()
        except LLMError as error:
            st.error(str(error))
    return mode


def history_for(mode: str, turns: list[Turn]) -> list[tuple[str, str]]:
    """Return the earlier turns this mode may see. Private turns are never sent to the cloud."""
    return [(t.question, t.answer.text) for t in turns if mode == PRIVATE or t.mode == CLOUD]


def show_uploads() -> DocumentIndex | None:
    """Draw the sidebar and return an index over all readable PDFs."""
    with st.sidebar:
        st.header("Your documents")
        uploads = st.file_uploader("Upload PDF, CSV or Excel files", type=["pdf", "csv", "xlsx"], accept_multiple_files=True)
        files = []
        for upload in uploads:
            if not upload.name.lower().endswith(".pdf"):
                st.info(f"{upload.name}: questions about tables are coming in the next step.")
                continue
            data = upload.getvalue()
            try:
                with st.spinner(f"Reading {upload.name}..."):
                    file = embed_cached(hashlib.sha256(data).hexdigest(), upload.name, data)
            except DocumentError as error:
                st.error(str(error))
                continue
            files.append(file)
            pages = len({chunk.page for chunk in file.chunks})
            st.success(f"{upload.name}: {pages} {'page' if pages == 1 else 'pages'} ready")
    return build_index(files) if files else None


def show_answer(answer: Answer, mode: str) -> None:
    """Draw one answer with its badge and expandable sources."""
    if answer.found:
        st.badge("From your documents", icon=":material/description:", color="green")
    st.markdown(safe_markdown(answer.text))
    if answer.sources:
        with st.expander(f"Sources ({len(answer.sources)})"):
            for source in answer.sources:
                st.markdown(f"**[{source.number}] Page {source.page}**")
                st.text(source.file_name)
                st.text(source.text)
    st.caption(f"Answered in {mode} mode")


def main() -> None:
    st.set_page_config(page_title=config.APP_NAME, page_icon=":material/search:")
    st.title(config.APP_NAME)
    st.caption("Ask questions about your documents and get answers with sources.")

    mode = choose_mode()
    index = show_uploads()
    turns: list[Turn] = st.session_state.setdefault("turns", [])

    for turn in turns:
        with st.chat_message("user"):
            st.markdown(safe_markdown(turn.question))
        with st.chat_message("assistant"):
            show_answer(turn.answer, turn.mode)

    if index is None:
        st.info("Upload a PDF in the sidebar to start.")
    question = st.chat_input("Ask about your documents", disabled=index is None)
    if not question or index is None:
        return

    with st.chat_message("user"):
        st.markdown(safe_markdown(question))
    with st.chat_message("assistant"):
        try:
            with st.spinner("Searching your documents..."):
                answer = answer_question(get_provider(mode), question, index, history_for(mode, turns))
        except LLMError as error:
            st.error(str(error))
            return
        show_answer(answer, mode)
    turns.append(Turn(question, answer, mode))
