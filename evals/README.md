# Evals

The LLM evaluation set, shared by the backend and CI. Each case is a code snippet plus the facts a correct explanation must and must not state.

You **must** run an eval before you:

- change a prompt file;
- add, enable or remove a model in `config/models.yaml`;
- change the default model or the fallback order;
- change the validator rules.

See [AGENTS.md](../AGENTS.md), §A2.

## Rules

- Snippets are hand-written or public-domain. No real secrets, credentials or personal data.
- Snippets are only parsed, never executed.
- Expected segments are copied from the real analyzer output. They are referenced by `segment_id`, never by line number.
- Tests use `FakeProvider`. Only `--live`, run by hand, calls Groq.

## Cases

`cases/<id>.json` follows [`expected.schema.json`](expected.schema.json). There are 30 cases: 15 Python and 15 JavaScript. Each one has these fields:

| Field | Meaning |
| --- | --- |
| `id`, `language`, `description`, `tags`, `code` | The snippet. `id` must match the file name. |
| `expected.syntax_error` | `true` if the code must fail to parse. The pipeline then rejects it before any LLM call, so every list below must be empty. |
| `expected.segment_kinds` | Every segment kind the analyzer emits, in order. This catches analyzer regressions. |
| `expected.expected_segments` | The key segments a good explanation should cite: `id`, `kind` and `name`, copied from the analyzer. |
| `expected.must_mention` | Facts the explanation must state. A fact counts as stated if any of its `any_of` phrases appears in the sentence text, case-insensitively and with backticks removed. |
| `expected.must_not_mention` | Traps: wrong claims, or obeying an injected instruction. A trap counts as hit if any of its phrases appears. |

The set covers:

- recursion, memoisation and binary search;
- async/await and `Promise.allSettled`;
- closures and the var-in-loop trap (late binding in Python);
- comprehensions, classes, generators and decorators;
- try/except;
- broken syntax: 2 cases per language;
- prompt injection hidden in comments: 1 case per language.

After you change the case models in `cases.py`, regenerate the schema with `uv run python -m evals.cases`.

Phrase matching is a heuristic. Review missed facts and trap hits in the report before acting on them. For example, a sentence such as "unlike a `while` loop" can still hit a "Claims a loop" trap.

## Running (from `backend/`)

```sh
uv run python -m evals.run_eval                                  # analyzer fact check only, no LLM
uv run python -m evals.run_eval --live --model openai/gpt-oss-20b --prompt explain.v1
uv run python -m evals.run_eval --live --model openai/gpt-oss-20b --write-score
```

**Every run** starts by checking each case against the analyzer. If any case fails, the run exits `1` before any LLM call.

**`--live`** reads `GROQ_API_KEY` from the environment.

- **Pipeline:** each case runs one at a time through the real pipeline:
  1. preprocess (limits and redaction);
  2. analyzer;
  3. prompt builder;
  4. `GroqProvider`;
  5. validator, with production's single repair call.
- **Model:** it scores any model listed in `models.yaml`, including disabled ones.
- **Rate limits:** the run stays on the model it is scoring and never falls back. It waits for `retry-after` on a 429. It also waits for the reset time when the `x-ratelimit-remaining-*` headers show the next request will not fit. It retries 5xx errors and timeouts with backoff, up to `LLM_MAX_RETRIES` times. If the wait would be longer than `--max-wait-s` (default 300), the run stops.

**The report** is written to `reports/<model>__<prompt>__<YYYY-MM-DD>.json`. In the file name, `/` in the model ID becomes `-`, and a second run on the same day overwrites the file. It covers each case and the run as a whole:

| Metric | Meaning |
| --- | --- |
| `grounding_rate` | Share of LLM cases whose **first** answer passes the validator. A case that errors counts as not grounded. This is the number stored as `eval_grounding`. |
| `must_mention_recall` | Facts stated out of facts expected, pooled over all cases. It is scored on the final answer, after any repair or cleanup. |
| `must_not_mention_violations` | Number of traps hit. |
| `segment_accuracy` | Expected key segments cited out of all expected key segments, pooled. |

Syntax-error cases appear as `syntax_rejected`. They are not counted in these rates.

**`--write-score`** sets `eval_grounding` for the model in `config/models.yaml`, rounded to 3 decimals. It does this only when all of these are true:

- the run is `--live`;
- it uses the full case set;
- it finished with no errors and was not stopped early.

Production refuses to start while an enabled model has `eval_grounding` below 0.90.

Exit codes:

| Code | Meaning |
| --- | --- |
| `0` | OK |
| `1` | A case file or analyzer fact is wrong |
| `2` | Usage error, unknown model or missing API key |
| `3` | The run had errors or stopped early; no score was written |

`--recording <file>` replays a `FakeProvider` recording through the same pipeline. It only logs the totals and writes no report.
