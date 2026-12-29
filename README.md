# DocuSeek

Ask questions about your documents and get answers with sources.

Answers come from your PDF, CSV and Excel files. If they don't have the answer, DocuSeek searches the web, and every answer shows which one it used.

## Setup

You need Python 3.12 and at least one of these:

- **Cloud mode:** a free [Gemini API key](https://aistudio.google.com/apikey).
- **Private mode:** [Ollama](https://ollama.com/download), then `ollama pull qwen3.5:4b-q4_K_M` (3.3 GB). The model runs on your computer. The app starts in this mode when there is no Gemini key.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

On macOS or Linux, use `python3.12 -m venv .venv`, `source .venv/bin/activate` and `cp .env.example .env`.

Set up both if you can: when Gemini is overloaded or out of free requests, the model on your computer takes over and the answer says so. It never works the other way, so Private questions are never sent to Gemini.

For Cloud mode, add your key to `.env`. Then check the setup. The first run downloads two small models.

```powershell
python scripts/check_setup.py
```

**Windows:** if you get "file not found" errors while installing, Controlled Folder Access may be stopping Python from writing inside `Documents`. Move the project to another folder, or allow Python in Windows Security.

## Run

```powershell
streamlit run app.py
```

Click "Try the sample files" and ask "What is the daily meal allowance?" or "Which region had the highest revenue?". One question can use both kinds of file: "What is the daily meal allowance and how many people work in Sales?" The button beside the logo opens and closes the sidebar. The sample files are made up. Don't use Cloud mode with private files: Google can use free-tier data to improve its products.

## How it works

1. `loaders.py` reads the text of each PDF page, and the rows of each CSV file or Excel sheet.
2. `indexing.py` cuts pages into chunks and builds two indexes: FAISS for meaning and BM25 for keywords.
3. `retrieval.py` searches both, merges the results and reranks them to the best five.
4. `answering.py` asks the LLM to answer from those chunks only, and to say if they don't contain the answer.
5. `llm.py` sends every LLM request, to Gemini or Ollama depending on the switch in the sidebar. Cloud mode tries two Gemini models before it uses Ollama.
6. `router.py` chooses the PDFs, the tables or both, and runs these steps in order. `pipeline.py` offers the whole app as one class with no screen.

Tables take a different path to the same answer step:

1. `columns.py` works out whether a column holds numbers, dates or text. If a value is unclear, such as 03/04/2025, the column stays text.
2. `tables.py` loads the rows into an in-memory DuckDB database.
3. `table_search.py` shows the LLM the column names and example values, and the LLM writes SQL. If the query fails or finds nothing, it gets two chances to correct it.
4. The answer shows the SQL, the rows it returned and, where it fits, a bar chart.

The LLM's SQL is never trusted. Each query must be a single SELECT on your own tables. It runs in a read-only transaction with file and internet access turned off, and stops after 10 seconds or 1 GB of memory. Queries that join two tables and then add up both are refused, because they count rows twice and give wrong totals without an error.

### Web search

`web_search.py` runs only when the documents don't have the answer.

1. It sends the question to public search sites with `ddgs`, which needs no key. If they block the app, it uses Wikipedia's official search.
2. It opens the top three pages, and the reranker picks the parts that fit the question.
3. The LLM may only use those texts, and has to say which page each fact came from.

If the search fails, the app says so and doesn't ask the LLM, so it can't make up an answer. Your document text is never sent to a search site, but the question is, also in Private mode.

The interface is separate:

- `frontend/` is the page: `widgets.js` draws the animated controls and `app.js` connects them to Python.
- `viewer.py` draws PDF pages for the document viewer and finds the cited sentence on the page. Click a citation number to see it highlighted.
- `session.py` runs the work in the background and describes the screen as plain data.
- `ui.py` shows the page in Streamlit and passes messages between the two.

Refreshing the page keeps your files and chat: the browser remembers a random session ID, and the app keeps that session in memory. Nothing is written to disk, so everything is gone when you stop the app.

The pipeline reports progress by calling a function with the stage, the current count and the total. The page shows each stage for at least 0.7 seconds, so small files don't flash past, but it never shows more progress than has really happened.

All settings are in `docuseek/config.py`.

### Rerank threshold

The reranker gives raw scores, not 0 to 1. A low score doesn't prove that the answer is missing: "What is this document about?" scored -11.3 on a test file, about the same as an unrelated question. So the score only decides whether tables are tried first, and the LLM's evidence check decides whether the documents have the answer.

### Questions about a whole file

No passage says "this document is about...", so search can't answer that. `overview.py` recognises these questions and gives the LLM up to eight passages from the start to the end of the file, or the list of columns for tables. Questions about your own files are never sent to the web.

## Tests

```powershell
python -m pytest
```

The tests use the real search models and a fake LLM, so they need no API key.

The interface uses the [Geist](https://github.com/vercel/geist-font) font (SIL Open Font License), stored in `docuseek/frontend/fonts`, so the page loads nothing from the internet.
