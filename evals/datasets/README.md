# FDA golden set

Hand-reviewed questions over the FDA guidance corpus. The generation, judge calibration and pipeline suites score against them. The model and the rules live in `src/quorum/evals/golden.py`.

| File | What it holds |
| --- | --- |
| `golden_drafts.jsonl` | Every drafted question, rejected ones included. This is the review ledger |
| `golden_dev.jsonl` | Accepted questions for tuning prompts, retrieval settings and thresholds |
| `golden_test.jsonl` | Accepted questions held out from all tuning. Frozen once it has questions |
| `golden_test.sha256` | The sha256 of `golden_test.jsonl` in `sha256sum` format. It does not exist until the first freeze |

Each file holds one JSON object per line. `split` writes dev and test sorted by id, with sorted keys, so the same questions always give the same bytes and the same hash.

## A question

| Field | Rule |
| --- | --- |
| `id` | `g-` and four digits, unique in each file |
| `kind` | `single_hop`, `multi_hop`, `near_miss` or `unanswerable` |
| `question` | Not empty |
| `reference_answer` | Required, except `null` for `unanswerable` |
| `evidence` | Quotes that support the answer. Each is a `doc_id` (`fda-` and digits) and a `quote` copied verbatim from that document, 20 to 600 characters once whitespace is collapsed |
| `sub_questions` | Only `multi_hop`, and at least two |
| `distractor` | Only `near_miss`. A quote that looks like the answer but is not, and is not one of the evidence quotes |
| `drafted_by` | `claude-session`, `sonnet-api` or `human` |
| `review` | `status` is `draft`, `accepted` or `rejected`. `accepted` and `rejected` need `reviewer` and `reviewed_at`. `note` is optional |

A line that breaks any rule fails to parse, so a file cannot hold an unanswerable question with evidence or a multi-hop question with one quote.

## The four kinds

The examples below are illustrative. The documents, quotes and answers are made up and are not FDA facts. Each example omits `drafted_by` and `review` to save space.

**single_hop.** One passage answers the question.

```json
{"id": "g-9001", "kind": "single_hop", "question": "How many days does a sponsor have to file the widget annual report?", "reference_answer": "60 days after the anniversary date.", "evidence": [{"doc_id": "fda-90001", "quote": "The sponsor files the widget annual report within 60 days after the anniversary date."}]}
```

**multi_hop.** The answer needs two or more passages, and `sub_questions` lists the steps a planner should find. This kind exercises the planner and the parallel workers.

```json
{"id": "g-9002", "kind": "multi_hop", "question": "When is the widget annual report due, and what must it list?", "reference_answer": "60 days after the anniversary date, listing every lot released that year.", "evidence": [{"doc_id": "fda-90001", "quote": "The sponsor files the widget annual report within 60 days after the anniversary date."}, {"doc_id": "fda-90001", "quote": "The widget annual report lists every lot released during the reporting year."}], "sub_questions": ["When is the widget annual report due?", "What must the widget annual report list?"]}
```

**near_miss.** A nearby passage looks like the answer but answers a different question. The `distractor` records it, so an eval can tell whether a system cited it.

```json
{"id": "g-9003", "kind": "near_miss", "question": "When must the gadget label state storage humidity?", "reference_answer": "Only when humidity affects stability.", "evidence": [{"doc_id": "fda-90002", "quote": "The gadget label states the storage humidity range only when humidity affects stability."}], "distractor": {"doc_id": "fda-90002", "quote": "The gadget label states the storage temperature range in Celsius and Fahrenheit."}}
```

**unanswerable.** The corpus does not answer it. The right output is a refusal, so there is no reference answer and no evidence.

```json
{"id": "g-9004", "kind": "unanswerable", "question": "What fee does a sponsor pay with the widget annual report?", "reference_answer": null}
```

## Review rules

- A person reads and edits every question before it counts. A model only drafts.
- `drafted_by` records who wrote the draft. The review records who accepted or rejected it and when.
- Only `accepted` questions go into dev or test. Rejected drafts stay in the ledger with a `note` that says why, so the same question is not drafted again.
- Edit questions in `golden_drafts.jsonl`. `split` copies accepted records into dev and test, and `check` fails when a copy differs from its ledger record.
- Deviation: the plan has Sonnet draft through the API. Phase 2 drafts are written in a Claude session instead and carry `drafted_by: claude-session`. The review rule does not change. The decision is logged in `.audit/phase-2.tsv`.

## Commands

```sh
uv run quorum eval golden check                      # the make golden gate, offline
uv run quorum eval golden check --chunks FILE        # also find every quote in the corpus chunks
uv run quorum eval golden split --test-fraction 0.5  # place new accepted drafts
uv run quorum eval golden freeze                     # write golden_test.sha256
```

`check` validates every line of the three files, and fails on a duplicate id, a question in both dev and test, a question in dev or test that is not accepted or differs from its ledger record, and a test file that does not match its hash. With `--chunks`, it also fails on any evidence or distractor quote of a question that is not rejected and that no chunk of its `doc_id` contains, after collapsing whitespace. Matching is case-sensitive. The chunks file is the JSONL that `quorum corpus export` writes, and `check` reads only `doc_id` and `text` from each line.

`split` orders new accepted drafts by the sha256 of their id and places them one kind at a time. Each kind's test share stays at the fraction, rounded half up. The same ledger always gives the same split, and running it twice changes nothing. It also rewrites dev from the ledger, so dev always holds every accepted question that is not in test.

## The freeze rule

- Freeze once test holds the first full batch. `freeze` refuses an empty test file, because once frozen every new question goes to dev.
- After the freeze, `split` sends new accepted questions to dev only, and refuses to change test, for example when a test question's ledger record changed.
- `check` fails when a non-empty test file has no hash, or when the test file does not match its hash. CI runs it as `make golden` on every pull request.
- `--refreeze` on `split` or `freeze` rewrites test and its hash and prints a warning. A refreeze resets the held-out set, so test numbers from before it no longer compare. Say why in the PR.
