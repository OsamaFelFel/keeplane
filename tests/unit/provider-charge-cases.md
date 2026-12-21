# The provider's charge and counting every request

ADR 035 section 9. Run `python -m pytest tests/unit/test_provider_charge.py`; the server
side is in `tests/unit/test_usage_totals.py` and `tests/integration/test_usage_charge.py`.

| Case | Expected result |
| --- | --- |
| PCH-01 What counts as a charge | `usage.cost` counts only as a finite number of dollars, 0 or more. Text, a boolean, null, a negative number, infinity, NaN, a missing field or a `usage` that is not an object leave the charge unknown. |
| PCH-02 Whole answers and streams | A whole answer carries the charge of its usage. In a stream the last chunk with usage counts. An answer with usage and no cost has no charge. |
| PCH-03 Summing | The relay adds the charges of the requests that carried one and keeps how many did; a request without one leaves the total partial, never adds 0. |
| PCH-04 No charge | A turn whose answers carry no charge has no charge fields in its counts. |
| PCH-05 Asking | For an `openai_compatible` connection the relay adds `stream_options.include_usage` to streamed requests only and `usage: {"include": true}` to every request. Other kinds and an unknown kind are sent as they came. |
| PCH-06 Not overriding | A field the request already has is not changed. |
| PCH-07 A refusing server | A 400 naming an added field is sent again once without it; the field is left out for that server for the rest of the process. The refused attempt is not counted. |
| PCH-08 Another 400 | A 400 that names none of the added fields is passed back unchanged and not retried. |
| PCH-09 The flag | A model is flagged when Keeplane's and the provider's totals differ by more than max($0.01, 5% of the provider's total); exactly the limit is not flagged; an unknown figure never flags. |
| PCH-10 Limits | A limit counts the larger of the two figures, or the one that is known. |
| PCH-11 Benchmark report | An "Estimate" and a "Confirmed" column per task, a "Confirmed" line for the run (with "(k of n requests)" when partial), and the line for a model whose confirmed total differs from its estimate, in the markdown and the JSON. |
| PCH-12 Backtest report | An "Estimate" and a "Confirmed" column per case and in the totals ("(k of n requests)" when partial), and the line for a model whose confirmed total differs from its estimate. |
| PCH-13 No usage | A request with no usage is counted as one, priced at the dearest request so far of the turn and model, and counted as estimated; with none yet it adds no tokens. |
| PCH-14 A refused build answer | An answer with no usable text still records its tokens and charge. |
| PCH-15 A timed-out build request | It counts as a request with no usage; an HTTP refusal does not. |
| PCH-16 The gateway | The configuration Keeplane writes for the gateway changes requests only, never answers, so `usage.cost` passes through. |
