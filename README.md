# DocuSeek

Ask questions about your documents and get answers with sources.

Answers come from your PDF, CSV and Excel files. If they don't have the answer, DocuSeek searches the web, and every answer shows which one it used.

![An answer from a PDF, with the cited sentence highlighted on the page](docs/pdf-answer.png)

- **PDFs:** each answer cites the file and page. Click a citation to see the sentence on the page.
- **CSV and Excel:** the LLM writes SQL and DuckDB does the maths. The answer shows the query, so you can check it.
- **Web:** used when your files don't have the answer, or when you ask for it: "What is this file about, and search online for Lisbon". The answer links to the pages it used.
- **Follow-up questions:** after a question about international trips, "And for domestic trips?" is enough.
- **Download the chat:** one button saves every question and answer with its sources as a text file.
- **Edit a question:** the new version replaces the old one and removes what came after it, so an old answer can't mislead the next one.
- **Separate chats:** every chat has its own files and history, so answers never mix. "Add documents" starts a new chat, and the + in the question box puts more files in the open one. The files button lists the files of the chat, to read, switch or delete them. Drag the line beside an open document to resize it. To delete a file or a chat, click its bin and hold for a moment, so nothing disappears by accident.
- **Cloud or Private:** use Gemini, or a model that runs on your own computer. Both are free. Each has its own chats, so a file you add in Private is never sent to the cloud. Private also looks different, plum with a lock instead of blue, so you always know which one you are in. With a paid RapidRouter key, Claude Haiku can answer instead of Gemini.

![An answer from a table, with a bar chart and the SQL query](docs/table-answer.png)

| Cloud | Private |
|---|---|
| ![The start screen in Cloud mode, in blue](docs/cloud.png) | ![The start screen in Private mode, in plum with a padlock](docs/private.png) |

## Built with

| Part | Choice |
|---|---|
| Page | Streamlit, showing a custom HTML, CSS and JavaScript interface |
| Cloud model | Gemini 3.5 Flash-Lite, then 3.8 Flash (free), or Claude Haiku 5.5 through RapidRouter (paid) |
| Private model | Qwen 3.5 4B through Ollama |
| PDF text | PyMuPDF |
| Search | FAISS with `bge-small-en-v1.5`, BM25, and the `ms-marco-MiniLM-L-6-v2` reranker, all on your computer |
| Tables | DuckDB |
| Web search | `ddgs`, then Wikipedia |

## Architecture

```mermaid
flowchart TD
    PDF[PDF] --> CH[Cut pages into chunks] --> IX[(FAISS and BM25)]
    CSV[CSV or Excel] --> CO[Find the column types] --> DB[(DuckDB)]

    Q([Question]) --> X{{Asks for a web search?}}
    X -- that part --> W
    X -- everything else --> R{{Router: PDFs, tables or both?}}
    R --> S[Search both indexes, merge, rerank]
    R --> T[LLM writes SQL, DuckDB runs it read-only]
    IX --> S
    DB --> T
    S --> E{{LLM: does this evidence answer it?}}
    T --> E
    E -- yes --> A([Answer with pages or SQL])
    E -- no --> O{{About the user's own files?}}
    O -- yes --> N([Not found])
    O -- no --> W[Search the web, read the top pages]
    W --> E2{{LLM: do these pages answer it?}}
    E2 -- yes --> B([Answer with links])
    E2 -- no --> N
```

The router uses simple rules, so most questions need only one or two LLM calls.

## Setup

You need Python 3.12 and at least one of these:

- **Cloud mode:** a free [Gemini API key](https://aistudio.google.com/apikey). Or a paid [RapidRouter](https://rapidrouter.ai) key, which makes Claude Haiku 5.5 answer instead of Gemini.
- **Private mode:** [Ollama](https://ollama.com/download), then `ollama pull qwen3.5:4b-q4_K_M` (3.3 GB). The model runs on your computer, and the app starts Ollama by itself if it isn't running. The app starts in this mode when there is no cloud key.

```powershell
git clone https://github.com/bhyreshbs/DocuSeek.git
cd DocuSeek
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

On macOS or Linux, use `python3.12 -m venv .venv`, `source .venv/bin/activate` and `cp .env.example .env`.

If `py` can't find Python 3.12, [uv](https://docs.astral.sh/uv/) can download it for you. After `cd DocuSeek`, use these instead of the `py`, `activate` and `pip` lines:

```powershell
uv venv --python 3.12
.venv\Scripts\activate
uv pip install --index-strategy unsafe-best-match -r requirements.txt
```

The extra option lets uv look for packages on PyPI as well as in PyTorch's own index.

For Cloud mode, open `.env` and put your key after `GEMINI_API_KEY=` or `RAPIDROUTER_API_KEY=`. If both are filled in, RapidRouter is used. Then check the setup. The first run downloads two small models.

```powershell
python scripts/check_setup.py
```

One mode is enough: if you only set up Cloud or only Private, the check for the other one fails, and that is fine. Set up both if you can. When the cloud model fails, for example because Gemini is overloaded, the model on your computer takes over and the answer says so. It never works the other way, so Private questions are never sent to the cloud.

**Windows:** if you get "file not found" errors while installing, Controlled Folder Access may be stopping Python from writing inside `Documents`. Move the project to another folder, or allow Python in Windows Security.

It also makes every start slow, because Python can't save its compiled files. To keep them somewhere else, run this once and open a new terminal:

```powershell
[Environment]::SetEnvironmentVariable("PYTHONPYCACHEPREFIX", "$env:LOCALAPPDATA\pycache", "User")
```

## Run

```powershell
streamlit run app.py
```

The page opens in a few seconds, and the search models load in the background. The first file or question may wait for them.

Click "Try the sample files" and ask "What is the daily meal allowance?" or "Which region had the highest revenue?". One question can use both kinds of file: "What is the daily meal allowance and how many people work in Sales?" The button beside the logo opens and closes the sidebar. The sample files are made up. Don't use Cloud mode with private files: Google can use free-tier data to improve its products, and RapidRouter passes your text on to Anthropic.

## How it works

1. `loaders.py` reads the text of each PDF page, and the rows of each CSV file or Excel sheet.
2. `indexing.py` cuts pages into chunks and builds two indexes: FAISS for meaning and BM25 for keywords.
3. `retrieval.py` searches both, merges the results and reranks them. The LLM usually gets the best five.
4. `answering.py` asks the LLM to answer from those chunks only, and to say if they don't contain the answer.
5. `llm.py` sends every LLM request, to the cloud or to Ollama depending on the switch in the sidebar. In Cloud mode that is Claude Haiku if there is a RapidRouter key, and otherwise two Gemini models. If they fail, Ollama answers.
6. `router.py` chooses the PDFs, the tables or both, and runs these steps in order. `pipeline.py` offers the whole app as one class with no screen.

Tables take a different path to the same answer step:

1. `columns.py` works out whether a column holds numbers, dates or text. If a value is unclear, such as 03/04/2025, the column stays text.
2. `tables.py` loads the rows into an in-memory DuckDB database.
3. `table_search.py` shows the LLM the column names and example values, and the LLM writes SQL. If the query fails or finds nothing, it gets two chances to correct it.
4. The answer shows the SQL, the rows it returned and, where it fits, a bar chart.

The LLM's SQL is never trusted. Each query must be a single SELECT on your own tables. It runs in a read-only transaction with file and internet access turned off, and stops after 10 seconds or 1 GB of memory. Queries that join two tables and then add up both are refused, because they count rows twice and give wrong totals without an error.

### Web search

`web_search.py` runs when the documents don't have the answer, or when the user asks for a web search. `web_request.py` recognises that request and splits the question, so the part about your files is never searched online.

1. It sends the question to public search sites with `ddgs`, which needs no key. If they block the app, it uses Wikipedia's official search.
2. It opens the top three pages, and the reranker picks the parts that fit the question.
3. The LLM may only use those texts, and has to say which page each fact came from.

If the search fails, the app says so and doesn't ask the LLM, so it can't make up an answer. Your document text is never sent to a search site, but the question is, also in Private mode.

The interface is separate:

- `frontend/` is the page: `widgets.js` draws the animated controls, `start.js` the start screen, and `viewer.js` and `table.js` the open document. `app.js` connects them to Python.
- `viewer.py` draws PDF pages for the document viewer and finds the cited sentence on the page. Click a citation number to see it highlighted.
- `session.py` runs the work in the background and describes the screen as plain data.
- `ui.py` shows the page in Streamlit and passes messages between the two.

Refreshing the page keeps your files and chats: the browser remembers a random session ID, and the app keeps that session in memory. Nothing is written to disk, so everything is gone when you stop the app, or after 12 hours without use.

The pipeline reports progress by calling a function with the stage, the current count and the total. The page shows each stage for at least 0.7 seconds, so small files don't flash past, but it never shows more progress than has really happened.

All settings are in `docuseek/config.py`.

## Results

I tested 46 questions with known answers on 30 December 2026: facts in PDFs, tables, follow-ups, whole-file questions, a web question, and questions the documents can't answer. 11 of them weren't used while tuning the app.

| Setup | Right | Median time |
|---|---|---|
| Private, with reranking | 40 of 46 | 12 s |
| Private, no reranking | 39 of 46 | 12 s |
| Cloud with Gemini, with reranking | 38 of the 40 answered | 4 s |

Times are for the 35 main questions, on a laptop. On this small test, reranking made a difference to one question: without it, a list of units had four missing. The Cloud run was done just before the last changes to the router and the SQL step.

Gemini's free tier was overloaded for 6 questions, even after a retry. The test calls Gemini directly. In the app, the model on your computer answers when that happens.

I also asked Claude Haiku 5.5 ten of these questions, a small test to save credit. It got 9 right, and the other one hit a rate limit. Gemini got the same 9 right. On those, the median time was 2.8 s for Haiku and 7.6 s for Gemini. The ten questions cost $0.007 in total.

### Known limits

- **Long lists:** the app reads the best passages, not the whole file. It couldn't list all 20 Physics units of a syllabus.
- **Wrong details in Private mode:** two of the misses were good answers with one wrong detail. A summary gave the 20 units of Physics as the total for the whole syllabus. Check the sources for anything important.
- **Some table follow-ups:** "Which island is it from?" after a question about the heaviest penguin can give the wrong island. Asking the full question is safer.
- **Indirect questions:** "What happens if I hand in my receipts 70 days after a trip?" isn't found, although the handbook gives a 60-day limit.
- **File size:** 50 MB for each file.
- **Scanned PDFs:** there is no OCR, so the app says that it can't find any text.

Every question, answer and mistake is in [`evaluation/`](evaluation/results/README.md). To run it yourself:

```powershell
python evaluation/run.py private --out results.json
```

One test file, a public exam syllabus, isn't included because it isn't mine to publish. Its questions are skipped.

## Design notes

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
