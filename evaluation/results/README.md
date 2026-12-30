# Evaluation results, 30 December 2026

46 questions: 35 in `questions.json` and 11 in `questions_unseen.json`, which weren't used for tuning. Marks come from the text rules in the question files, and I also read the Private answers.

| Setup | Files | Right | Median time (35 main questions) |
|---|---|---|---|
| Private, with reranking | `private.json`, `private_unseen.json` | 40 of 46 | 12 s |
| Private, no reranking | `private_norerank*.json` | 39 of 46 | 12 s |
| Cloud, with reranking, earlier code | `cloud*.json` | 38 of the 40 answered | 4 s |

Both Private runs used the same code. The only question they differ on is `syllabus-list`, where the run without reranking left out four units.

Reading the answers turned up two that the rules had marked right although they contain a wrong detail (`summary` and `pdf-and-table`). The rules now catch both, and all saved results were marked again with them.

The web question used saved search results, so every run saw the same pages.

Cloud ran before the last edits to `router.py` and `table_search.py`. Gemini was overloaded for 14 questions in the first run. A retry (`cloud_retry*.json`) answered 8 of them, and 6 never got an answer. All answers came from `gemini-3.5-flash-lite`. One of the two misses, `islands-follow-up`, isn't a fair test, because the question it follows had failed.

## What Private mode gets wrong

- `late`: "What happens if I hand in my receipts 70 days after a trip?" is not found.
- `list`: names topics from the first Physics unit instead of all 20 units. Cloud also misses most units.
- `syllabus-detail`: says "Titrometry" instead of naming the two titrations.
- `metre-bridge`: says resistance and cites page 4. The experiment on page 6 measures resistivity.
- `summary`: says 20 units for the whole syllabus. That is only Physics; there are 50.
- `pdf-and-table`: the numbers are right, but it adds that the $160 hotel limit is "for domestic trips", which the handbook doesn't say.

Not in the question set: after "What species was the heaviest penguin?", the follow-up "Which island is it from?" adds up the weights per island and can name the wrong one.
