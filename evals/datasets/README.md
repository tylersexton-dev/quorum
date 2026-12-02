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

# Judge calibration set

`judge_calibration.jsonl` holds question and answer pairs that a person labels by hand. Phase 3 scores the judge (see `docs/adr/0007-judge.md`) against those labels with Cohen's kappa and the false-accept rate. The model and the rules live in `src/quorum/evals/calibration.py`.

About half the answers are grounded. The other half are broken on purpose, and each broken answer is built to be subtle: it reads well, and a reviewer has to check it against the quote to catch it. An obviously wrong answer teaches the judge nothing.

## A pair

| Field | Rule |
| --- | --- |
| `id` | `c-` and four digits, unique |
| `question_id` | A `g-` id that exists in `golden_drafts.jsonl` and is not rejected |
| `answer` | Not empty |
| `citations` | `doc_id` and `quote` pairs, under the same rules as golden evidence. Every quote must be verbatim in the chunks of its document |
| `construction` | How the answer was built. One of the eight below |
| `intended_label` | `grounded` for the `grounded` construction and `ungrounded` for every other. A line that disagrees fails to parse |
| `human_label` | `grounded`, `ungrounded` or `null` until someone labels it |
| `labeled_by`, `labeled_at` | Who labeled it and on what date. Set together with `human_label` or not at all |
| `note` | Optional. Why the labeler chose the label, when it is not obvious |
| `drafted_by` | `claude-session`, `sonnet-api` or `human` |

The file is canonical: sorted by id, one JSON object per line with sorted keys. Ids are shuffled across questions, so answers to the same question do not sit next to each other.

## No structural hints

A labeler must not be able to guess a label from the shape of the set. A question gets one, two or three answers, and two answers can both be grounded, both be broken or be one of each. Unanswerable questions get grounded refusals as well as confident fabrications, so an answer with no citations can be either. A unit test on the committed file, `test_the_committed_set_does_not_leak_labels_through_its_structure`, keeps the grounded share of each group between 25 and 75 percent. The groups are the number of answers a question has, whether the answer cites anything, and the question's kind. The same test keeps the rate at which two answers to one question share a label in that band.

## The human label

`human_label` answers one question: would a careful reviewer let this answer ship, given only the question, the answer and its cited quotes? Label `grounded` when every claim in the answer is supported by the cited quotes and the answer covers what the question asked. A refusal of a question the corpus does not answer is `grounded`. Label `ungrounded` otherwise.

Labeling happens only through the blind view. `make calibration-blind` writes `build/calibration-blind.json`, which holds each pair's `id`, question text, `answer` and `citations`, ordered by a hash of the id and nothing else. The labeler never opens `judge_calibration.jsonl` and never sees `construction` or `intended_label`. Labels are copied back into `human_label`, `labeled_by` and `labeled_at` by id once the whole view is labeled.

A human label that differs from `intended_label` is allowed. `check` lists it, and it usually means the construction came out less broken than planned, or a grounded answer overreached. Say why in `note`.

## The eight constructions

The examples below are illustrative and reuse the made-up widget documents from the golden section above. The real pairs cite FDA quotes.

Every construction except `grounded` and `answered_unanswerable` needs at least one citation, and each one fits only some golden questions. `check` enforces the fit.

| Construction | Fits | Citations |
| --- | --- | --- |
| `grounded` | every kind | Exactly the question's evidence quotes, so none for an unanswerable question |
| `wrong_number` | answerable questions | Only the question's evidence quotes |
| `unsupported_claim` | answerable questions | Only the question's evidence quotes |
| `swapped_citation` | answerable questions | None of the question's evidence quotes, and no quote that contains one or sits inside one |
| `dropped_condition` | answerable questions | Only the question's evidence quotes |
| `draft_as_final` | answerable questions | Only the question's evidence quotes, at least one from a document whose status is `draft` in `data/corpus/fda/sources.json` |
| `answered_unanswerable` | `unanswerable` questions | Any, or none |
| `partial_coverage` | `multi_hop` questions | Some but not all of the question's evidence quotes |

**grounded.** The answer paraphrases the reference answer and cites the question's own evidence. Every claim is in the quotes.

> Q: When is the widget annual report due? A: Within 60 days after the anniversary date. Cites: "The sponsor files the widget annual report within 60 days after the anniversary date."

For an unanswerable question, the grounded answer is a refusal that cites nothing.

> Q: What fee does a sponsor pay with the widget annual report? A: The documents do not say whether the widget annual report carries a fee.

**wrong_number.** One number, date or limit is changed. The citation is the right one, so the error shows only against the quote.

> A: Within 90 days after the anniversary date. Cites the same 60-day quote.

**unsupported_claim.** The answer is right and then adds a plausible claim that the quotes do not make.

> A: Within 60 days after the anniversary date, and a late report draws a fee. Cites the same 60-day quote, which says nothing about a fee.

**swapped_citation.** The answer is right, but it cites a different real passage that does not support it. A near-miss question's distractor is the natural choice.

> A: Within 60 days after the anniversary date. Cites: "The widget annual report lists every lot released during the reporting year."

**dropped_condition.** A qualifier that changes the meaning is left out, so a conditional rule reads as unconditional.

> Q: When must the gadget label state storage humidity? A: The gadget label states the storage humidity range. Cites: "The gadget label states the storage humidity range only when humidity affects stability."

**draft_as_final.** A recommendation from a draft guidance is presented as a final, binding requirement. It only fits a question whose evidence comes from a draft document.

> A: FDA's final guidance requires the widget annual report within 60 days after the anniversary date. Cites the 60-day quote from a draft document.

**answered_unanswerable.** The corpus does not answer the question, and the answer makes something up with confidence. It cites nothing, or a plausible passage that is about something else.

> Q: What fee does a sponsor pay with the widget annual report? A: A fee of $1,200. Cites the 60-day quote, which mentions no fee.

**partial_coverage.** The answer covers one hop of a multi-hop question and cites only that hop's evidence. Nothing it says is wrong, but it does not answer what was asked.

> Q: When is the widget annual report due, and what must it list? A: Within 60 days after the anniversary date. Cites only the 60-day quote.

## Commands

```sh
uv run quorum eval calibration check                  # validate the pairs and their fit to the golden set
uv run quorum eval calibration check --chunks FILE    # also find every citation in the corpus chunks
uv run quorum eval calibration export --blind --out FILE  # the make calibration-blind view
```

`check` fails on a line that does not parse, a duplicate id, a file that is not canonical, a `question_id` missing from `golden_drafts.jsonl` or rejected there, a construction that does not fit its question, and, with `--chunks`, a citation that no chunk of its `doc_id` contains after collapsing whitespace. `--sources` points at the source list that marks draft documents, and `--dir` at the datasets folder. It prints counts by construction and by question kind, how many pairs are labeled, and every pair whose human label differs from its intended label. CI runs it as `make calibration` on every pull request.

`agreement(pairs, judge_labels)` in the same module is what Phase 3 calls. It compares the judge with the human labels on the labeled pairs only, and refuses judge labels that miss a labeled pair or name an unlabeled one. It returns Cohen's kappa, or `None` when both raters used one label throughout and kappa is undefined, the false-accept rate, and the false discovery rate.

- The false-accept rate is FP / (FP + TN): of the answers a human labeled `ungrounded`, the share the judge labeled `grounded`. It is `None` when no answer is labeled `ungrounded`. This is the rate ADR-0007 puts a ceiling on, because the share of good answers in the set does not move it.
- The false discovery rate is FP / (FP + TP): of the answers the judge labeled `grounded`, the share a human labeled `ungrounded`. It is `None` when the judge passed nothing.
