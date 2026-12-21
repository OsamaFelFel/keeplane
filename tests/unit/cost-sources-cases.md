# Cost sources: the interface, the registry and the kit

ADR 037 section 3.1. No network; run `python -m pytest tests/unit/test_cost_sources.py`.
The test-only source is `tests/support/sample_cost_ext/`; the kit is
`tests/support/cost_source_kit.py`; the guide is [`cost-sources.md`](../../docs/guide/cost-sources.md).

| Case | Expected result |
| --- | --- |
| CSR-01 The shipped sources | The loader finds `standard-usage` in the command line program and `price-list` in the server, built-in first and through the same loader as an installed source. |
| CSR-02 One interface | The command line program's and the server's `cost_source.py` are the same file. |
| CSR-03 The kit | Both shipped sources pass it. |
| CSR-04 The kit refuses | A float for money, a call that raises, an answer to a question the source does not list, a bad id and a missing sample each fail the kit; two sources with one id fail `unique`. |
| CSR-05 The proof | A source installed from outside `components/` is found through the group alone, in both the command line program and the server, passes the kit, and no file under `components/` names it. |
| CSR-06 A broken source | A source that does not load, has a bad id, lacks a method, raises when built, answers nothing or repeats a taken id is left out with one warning naming it and no error text; the rest load. Entry points that cannot be read leave only the built-in source. |
| CSR-07 At most eight | A ninth source is left out with a warning. |
| CSR-08 `standard-usage` equals the relay | For a table of real-shaped usage objects (OpenAI, Anthropic, Responses, cache fields, parts larger than the whole, junk), whole or inside an answer or a stream event, the tokens equal what `usage_relay` reads. |
| CSR-09 `price-list` equals the estimate | For every row of the shipped list, an unlisted model or provider, a local model, an unrecorded origin and rates registered on the connection (with and without cache rates), the rates equal what `usage.costs.pricing` gives, and so does the estimate worked out from them. |
