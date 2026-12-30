"""The Streamlit page. It shows the interface in frontend/ and passes messages between it and Session."""

from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from docuseek import config
from docuseek.session import get_session

FRONTEND = Path(__file__).parent / "frontend"
page = components.declare_component("docuseek", path=FRONTEND)

# Let the interface fill the window, and hide Streamlit's own header.
FULL_WINDOW = """<style>
[data-testid="stHeader"], [data-testid="stStatusWidget"] {display: none}
iframe[title="docuseek.ui.docuseek"] {position: fixed; inset: 0; width: 100vw; height: 100vh; height: 100dvh;
  border: 0; z-index: 1; opacity: 1 !important}
[data-testid="stElementContainer"], [data-testid="stCustomComponentV1"] {opacity: 1 !important}
</style>"""


def main() -> None:
    st.set_page_config(page_title=config.APP_NAME, page_icon=str(FRONTEND / "icon.png"), layout="wide")
    st.html(FULL_WINDOW)

    # Streamlit reruns this script for every message from the page. The message is already in
    # session_state, so events are handled first and the page always gets the newest screen.
    message = st.session_state.get("page") or {}
    if "session" not in message:  # the page was just opened and hasn't said which session it belongs to
        page(state=None, key="page")
        return
    session = get_session(message["session"])
    session.handle(message.get("events", []), message.get("partsSeen", 0))
    # Streamlit sends nothing when no value has changed. The time makes every reply new, so the page knows it arrived.
    page(state=session.view(), reply_to=message.get("time"), key="page")
