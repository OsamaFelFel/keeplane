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
| CSR-06 A broken source | A source that does not load, has a bad id, lacks a method, raises when built, answers nothing or repeats a taken or reserved id, has `True` for an answer, has an id of the wrong length or exits is left out with one warning naming it (made plain) and no error text or class name; a function that makes a source is called; entry points go in name order; the answer is kept until reset; the server logs the warning; the rest load. Entry points that cannot be read leave only the built-in source. |
| CSR-07 At most eight | A ninth source is left out with a warning and is not loaded. |
| CSR-08 `standard-usage` equals the relay | For a table of real-shaped usage objects (OpenAI, Anthropic, Responses, cache fields, parts larger than the whole, junk), whole or inside an answer or a stream event, the tokens equal what `usage_relay` reads. |
| CSR-09 `price-list` equals the estimate | For every row of the shipped list, an unlisted model or provider, a local model, an unrecorded origin and rates registered on the connection (with and without cache rates), the rates equal what `usage.costs.pricing` gives, and so does the estimate worked out from them. |
| CSR-10 The relay reads through the sources | For whole answers and streams (every usage shape of CSR-08, each with and without a provider charge of every kind: float, integer, zero, over the limit, negative, boolean, text, not a number, null), read whole or in pieces, `Reader` gives the tokens, the cache-report flag and the charge that the reader of commit a1ab744 gave, with the same types and digits. A charge on some chunks only is read as before (the last usage counts). The sources are looked up once per process. |
| CSR-11 A failing registry | A registry that raises, gives no source, cannot be imported, or a source that raises or answers a wrong shape leaves the built-in reading in place: the same figures, no error, and the charge field is still asked for. |
| CSR-12 The request fields | For a table of request bodies (streamed or not, with their own `stream_options` or `usage`, not JSON), each field set and each combination of refused fields, `with_usage_request` gives the same bytes and the same list of added fields as before; a refused field is taken out again and left out for that server and model only, as before. A source may not ask for a field that changes what the request is. |
| CSR-13 `usage-cost-field` equals `charge_of` | Every kind of charge value gives what `charge_of` gives; the id is reserved on both sides. |
| CSR-14 One estimate | `ListPrice.cost` gives the old estimate to the last digit, or the same error, for rate sets with and without cache rates, zero rates, many places and huge counts; `estimate` is the arithmetic of the relay's running figure. |
