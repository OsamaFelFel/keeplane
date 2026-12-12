# Trimming by provider: cache mode and trim mode cases

**Edition:** Open Source. ADR 034 section 4 (trimming by provider), task 015-17.
Run `python -m pytest tests/unit/test_cli_trim_by_provider.py`. The conversation is
the recorded fixture in `tests/unit/trim_fixture.py` (70 tool results of 2 to 20 KB).

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| TP-1 | The mode for each provider kind, with and without cache markers. | Anthropic with markers and OpenAI: `cache`. Everything else, including a custom model and a kind not given: `trim`. |
| TP-2 | Anthropic and OpenAI, the whole growing conversation through the relay, window large enough to stay below the limit. | Every request is forwarded byte for byte as with trimming off, markers included; the rule of trim mode would have changed them. |
| TP-3 | The same, with a small window. | After the pass, the trimmed start is shared byte for byte between moves; the boundary moves by 8 while fewer than 32 results can be trimmed, then by 32. |
| TP-4 | The priced run below the limit. | With the price list's cache rates, trimming allowed never costs more than trimming off. |
| TP-5 | Trim mode (other, a custom model, Anthropic with caching off, no kind) on the fixture. | The bodies are those of the rule as it was before (golden digests). |
| TP-6 | The size rule and the boundary for batches 8, 16 and 64. | Over 0.75 of the window (three characters a token) and not below; nothing before the last K. |
| TP-7 | The relay's window from the server's answer. | A positive whole number is used; anything else means 128,000. |
