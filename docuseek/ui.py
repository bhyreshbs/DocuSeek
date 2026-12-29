"""The Streamlit page: upload files, chat, and show each answer with its sources."""

import hashlib

import streamlit as st

from docuseek import config
from docuseek.indexing import DocumentIndex, EmbeddedFile, build_index, embed_file
from docuseek.llm import LLMError
from docuseek.loaders import DocumentError, load_pdf
from docuseek.router import Answer, answer_question


@st.cache_resource(show_spinner=False, max_entries=20)
def embed_cached(file_hash: str, file_name: str, _data: bytes) -> EmbeddedFile:
    """Streamlit reruns the script on every click. The file hash makes sure each file is indexed once."""
    return embed_file(load_pdf(_data, file_name))


def safe_markdown(text: str) -> str:
    """Stop $ from turning into maths, and stop images, which could send data to another site."""
    return text.replace("$", "\\$").replace("![", "!\\[")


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


def show_answer(answer: Answer) -> None:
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


def main() -> None:
    st.set_page_config(page_title=config.APP_NAME, page_icon=":material/search:")
    st.title(config.APP_NAME)
    st.caption("Ask questions about your documents and get answers with sources.")

    index = show_uploads()
    # Each turn is a (question, answer) pair.
    turns: list[tuple[str, Answer]] = st.session_state.setdefault("turns", [])

    for question, answer in turns:
        with st.chat_message("user"):
            st.markdown(safe_markdown(question))
        with st.chat_message("assistant"):
            show_answer(answer)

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
                answer = answer_question(question, index, [(q, a.text) for q, a in turns])
        except LLMError as error:
            st.error(str(error))
            return
        show_answer(answer)
    turns.append((question, answer))
