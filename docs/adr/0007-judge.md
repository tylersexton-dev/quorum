# ADR-0007: Judge drafts with Claude Opus 5.5 after deterministic checks

- Status: Accepted
- Date: 2026-11-30
- Amended: 2026-12-01, see [Amendments](#amendments)
- Deciders: Tyler Sexton

## Context

The synthesizer can write a fluent, cited answer that its evidence does not support. Self-grading bias is the tendency of a judge on the generator's model to pass the generator's own kind of mistake. Some failures need no model to catch. A citation to a chunk that no worker retrieved is one of them.

## Decision

The `judge` node runs in two steps:

1. Deterministic checks. Every cited chunk ID must exist in the evidence set, and no link may point outside the sources.
2. Claude Opus 5.5 scores the draft against a rubric and returns a `Verdict` with `decision` (accept, revise or reject), `groundedness`, `citation_precision`, `coverage`, `unsupported_claims` and `notes`.

`revise` sends the draft back to the synthesizer once, with the judge's notes. `reject` returns a refusal with reasons. Sonnet 5.5 plans and synthesizes, so the judge runs on a different and stronger model than the generator.

The judge is calibrated against hand-labeled question and answer pairs, including answers broken on purpose. The calibration suite reports Cohen's kappa against the human labels and the false-accept rate. The false-accept rate is FP / (FP + TN): of the answers a human labeled ungrounded, the share the judge labeled grounded. Here FP counts answers a human failed and the judge passed, and TN counts answers both failed. The suite also reports the false discovery rate, FP / (FP + TP), the share of the answers the judge passed that a human failed, where TP counts answers both passed.

## Options considered

| Option | Verdict |
| --- | --- |
| Claude Opus 5.5 after deterministic checks | Chosen |
| The generator's model, Sonnet 5.5, as judge | Rejected because of self-grading bias |
| An NLI model only | Rejected. It checks whether each claim follows from its evidence, but it cannot score coverage of the question |
| Deterministic checks only | Rejected. They catch a fabricated citation but not a claim that misreads a real one |

## Trade-offs

Opus costs more per call than Sonnet. The judge runs once per draft and at most twice per query, because the revise loop runs once. The false-accept rate is the number that matters, and it gets a ceiling once the first baseline exists. Until then no threshold is set.

## Consequences

- The calibration suite runs nightly and whenever the judge prompt or model changes.
- Phase 2 builds the calibration set. Phase 3 lands the judge and records its first baseline.

## Revisit when

- The false-accept rate goes over its ceiling.

## Amendments

**2026-12-01.** The false-accept rate is now defined as FP / (FP + TN). The first version read "the share of answers the judge passed that a human failed", which is FP / (FP + TP), the false discovery rate. The ceiling uses FP / (FP + TN) because its denominator is the set of bad answers alone. The share of good answers in the calibration set, or in production traffic, does not move it. The false discovery rate moves with that share, so a set with fewer good answers would look worse with the same judge. `agreement` in `src/quorum/evals/calibration.py` returns both, and only the false-accept rate gets the ceiling.
