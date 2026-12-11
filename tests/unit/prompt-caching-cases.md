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
| PC-33 | Send a chat with a system message and three more. | Breakpoints on the system message and the last two; text becomes a one-part list; others untouched. |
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
