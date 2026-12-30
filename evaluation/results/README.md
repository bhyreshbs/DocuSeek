# Evaluation results, 30 December 2026

46 questions: 35 in `questions.json` and 11 in `questions_unseen.json`, which weren't used for tuning. Marks come from the text rules in the question files.

| Setup | Files | Right | Median time (35 main questions) |
|---|---|---|---|
| Private, with reranking, current code | `private*.json` | 41 of 46 | 12 s |
| Private, with reranking, earlier code | `private_earlier*.json` | 41 of 46 | 13 s |
| Private, no reranking, earlier code | `private_norerank*.json` | 39 of 46 | 15 s |
| Cloud, with reranking, earlier code | `cloud*.json` | 38 of the 40 answered | 4 s |

"Earlier code" means before the last edits to `router.py` and `table_search.py`. Compare reranking on and off only between the two "earlier code" rows.

Cloud: Gemini was overloaded for 14 questions in the first run. A retry (`cloud_retry*.json`) answered 8 of them, and 6 never got an answer. All answers came from `gemini-3.5-flash-lite`. One of the two misses, `islands-follow-up`, isn't a fair test, because the question it follows had failed.

## What the current code gets wrong (Private)

- `table-follow-up`: "And in Europe?" after a question about India. The model declines to write the SQL, 5 times out of 5. The earlier code got this right.
- `late`: "What happens if I hand in my receipts 70 days after a trip?" is not found.
- `list`: names topics from the first Physics unit instead of all 20 units. Cloud also misses most units.
- `syllabus-detail`: says "Titrometry" instead of naming the two titrations.
- `metre-bridge`: the answer is right, but it doesn't cite page 6.

The earlier code also failed `pdf-and-table` (hotel limit and Porto staff), which now works.
