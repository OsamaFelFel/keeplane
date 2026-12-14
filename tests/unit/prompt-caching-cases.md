# Provider prompt caching: gateway, CLI and relay cases

**Edition:** Open Source. Owner decision of 11 December 2026 (governance #108).
Run `python -m pytest tests/unit/test_prompt_caching_gateway.py
tests/unit/test_cli_prompt_caching.py`.

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| PC-20 | Read the Docker preview's entry check. | It sends `prompt_cache`, true when the request text holds `prompt_cache_breakpoint` or a `\u004`-`\u007` escape. |
| PC-20b | Write the marker's key with any one letter as a JSON escape (either case of hex). | The gateway would read it as the marker, and the check flags it. Plain text and ordinary non-ASCII escapes are not flagged. |
| PC-21 | Read the entry and final checks. | Only the entry check has the field. |
| PC-22 | Turn on personal-data detection too. | The field comes before the messages. |
| PC-23 | Build the configuration by default and for a named gateway copy (Kubernetes). | No `prompt_cache` anywhere; the named copy's configuration is identical to before. |
| PC-24 | Read the copy name from a configuration with the field. | Still read. |
| PC-25 to PC-27 | Read back the served route. | Accepted only when it holds exactly the generated check; a missing field, an added field or another expression is refused. |
| PC-30 | The server answers the caching question for the turn's model in each way. | Only an exact `true` for this project and model turns caching on; a missing field, other types, another project or model, or extra fields mean off. The question names the model. |
| PC-31 | The server is older (404) or unavailable (403, 503). | The turn runs without caching. |
| PC-32 | The sign-in has expired. | The turn stops as usual. |
| PC-33 | Send a chat with a system message and three more. | Breakpoints on the system message and the last two; every message's text becomes a one-part list, marked or not, so a message looks the same in every step. |
| PC-34 | Send longer content parts and an image. | At most three; the last text part is marked; parts keep their order. |
| PC-35 | Send blank text. | Never marked. |
| PC-36 | Send a tool loop. | Markers on the system message, the last tool result and the user's text, not both tool results; later the assistant's own text takes the third. |
| PC-37 | Send only a system message, or only a user message. | One marker. |
| PC-38 | Send an embeddings, responses, models or other path. | Byte for byte as sent. |
| PC-39 | Send a body that isn't JSON or has nothing to mark. | Byte for byte as sent. |
| PC-40 | Send a body that already has the marker, plain or escaped. | Left alone. |
| PC-41 | Send a chat with a query string. | Marked. |
| PC-42 | Relay a chat with caching allowed. | The gateway receives the markers and the right length. |
| PC-43 | Relay with caching off, unset, or not exactly true. | The gateway receives the exact bytes. |
| PC-44 | Relay a non-chat request with caching allowed. | Exact bytes. |
| PC-45 | Run `keeplane code` when the server says yes, says no, and when it is older. | The CLI asks about the model it uses; markers only for yes. |

Adapters, counting and layout (ADR 034 sections 2 and 3, `test_cli_provider_adapters.py`):

| Case | Setup | Expect |
| --- | --- | --- |
| PA-01 | Answers in each recorded shape (gateway shape of an Anthropic answer, Anthropic's own, OpenAI with cached tokens, with 0, with no cache field, with a null count, with no usage), whole and streamed, for every provider kind. | Tokens by kind as the answer says; a missing or null cache field adds one to `requests_cache_unreported` and all input is new; no usage adds to `requests_without_usage` only. |
| PA-02 | One turn with a zero, a missing field, no usage and a cached answer. | Only the answer with usage and no cache field is not reported. |
| PA-03 | Parts larger than the whole. | `requests_without_kinds` as before; not counted as not reported. |
| PA-04 | Markers allowed, for each kind. | Breakpoints only for `anthropic`; an unknown kind means `other`; no kind given keeps the older flag-only rule. |
| PA-05 | Class forbids markers. | The exact bytes, for every kind. |
| PA-06 to PA-08 | The session header. | Only for `openai_compatible`: 32 hex characters of the SHA-256 of the turn's id, the same for every request of a turn and different between turns; a header from the runtime is dropped. |
| PA-09 | Three steps of one turn through the relay with markers. | The tools and everything up to the end of the first user message are the same bytes in every step once breakpoints are removed. |
| PA-10 | The server's answer with each kind, an unknown kind, no kind, and an answer with extra or wrong fields. | The kind as given; unknown or missing is `other`; an untrustworthy answer means no markers and `other`. |
| PA-11 | An older (404) or unavailable server. | No markers, kind `other`. |
| PA-12 | The server's answer with a context window (whole number, null, none, zero, negative, text, a decimal, a boolean). | A positive whole number is kept; anything else is unknown (the relay then uses 128,000). The CLI asks with its own header. |
| PA-13 | An answer with a context window and another field the CLI does not know. | Not trusted: no markers, kind `other`, no window. |

Streamed usage (`test_cli_stream_usage.py`):

| Case | Setup | Expect |
| --- | --- | --- |
| PC-46 | A streaming chat with no `stream_options`, and with options but no `include_usage`. | `include_usage` true is added. |
| PC-47 | Not streaming, streaming unset, `include_usage` already given, options that aren't an object, a non-chat path, a body that isn't JSON. | Byte for byte. |
| PC-48 | Relay a streaming chat for each provider kind. | Only `openai_compatible` sends the option; the length is right. |
