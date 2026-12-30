# Request settings per model

Spec 004 ST26 (ADR 030, task 009-12). Journey: none (Spec 004). Stand-in
runtime and stand-in gateway, no network; run
`python -m pytest tests/unit/test_cli_request_settings.py`. REQ-08, with the
real OpenCode V2 2.2.6 binary, is in
[`tests/e2e/cli-runtime-cases.md`](../e2e/cli-runtime-cases.md). The gateway's
own pass-through of these settings to the provider is PROTO-01 in
[`native-runtime-protocol-cases.md`](../integration/native-runtime-protocol-cases.md).

The task asks for the end-to-end check in both gateway modes. REQ-08 covers
the runtime and the relay against a gateway fixture. The other mode, a
signed-in developer through the guarded gateway on the preview, is covered by
the developer journey check of task 009-13, which runs the pinned runtime
against the preview in `live-preview.yml`.

| Case | Expected result |
| --- | --- |
| REQ-01 Saved settings become the model's options | Temperature, top_p, max_tokens and reasoning_effort saved under `"models"` for the turn's model in the CLI settings file become that model's request body in the runtime's settings, with the same names, values and types, and the runtime settings check accepts them. Each works on its own. With max_tokens, and only then, the model entry also sets `maxTokensField` to `max_tokens`, so the runtime writes its own output cap under that name and the body's value replaces it: no `max_completion_tokens` is sent. Another model's settings are not used. With none saved, or an empty object, the body holds only `"store": false` (REQ-09) and the entry only the usage flag. |
| REQ-02 Unchanged through the relay | A request carrying those settings goes through the turn's usage relay, and the gateway receives the same body, byte for byte. |
| REQ-03 Routing settings refused | A provider (`provider`, `package`), address (`baseURL`, `api_base`), key (`apiKey`, `api_key`, `headers`, `env`) or plugin (`plugins`, `mcp`) setting is refused with exactly 'Your Keeplane settings for coder have "baseURL", which Keeplane doesn't pass on, so nothing was sent. Use temperature, top_p, max_tokens or reasoning_effort.' (with that setting's name). Its value is never printed, and the runtime is not started. The model named is the task's model, never a key read from the file. |
| REQ-04 Other settings refused | Any other setting with a plain name of up to 32 letters, digits or underscores (`seed`, `stop`, `top_k`, `frequency_penalty`, `maxOutputTokens`) gets the same message, its name in quotes. A name that isn't plain (a stray space, a line break, a hyphen, a key, an address, 33 characters, an accented letter, empty) is never printed: "Your Keeplane settings for coder have a setting Keeplane doesn't pass on, so nothing was sent. Use temperature, top_p, max_tokens or reasoning_effort." A model's settings that aren't an object get "Your Keeplane settings for coder aren't a set of request settings, so nothing was sent. Use temperature, top_p, max_tokens or reasoning_effort." |
| REQ-05 Values checked | `temperature` must be a number from 0 to 2, `top_p` from 0 to 1, `max_tokens` a whole number from 1 to 1,000,000 and `reasoning_effort` one of none, minimal, low, medium, high or xhigh. A finite number out of range is refused with exactly "Your Keeplane settings for coder set temperature to 2.5, but it must be from 0 to 2, so nothing was sent."; max_tokens says "a whole number from 1 to 1,000,000". A plain word of up to 16 letters for reasoning_effort is shown in quotes: 'set reasoning_effort to "maximum", but it must be one of none, minimal, low, medium, high or xhigh'. Anything else is never printed: text (a key included), an object, a list, true or false, null, NaN or infinity in a number setting gives "…set temperature to something that isn't a number, so nothing was sent.", and any other reasoning_effort gives "…set reasoning_effort to something that isn't one of none, minimal, low, medium, high or xhigh, so nothing was sent." Values at the limits pass unchanged. |
| REQ-06 Runtime check stays strict | The runtime settings check accepts a model entry that adds only a body of the allowed settings with valid values, and refuses a non-object body, an address, a key, an unreviewed setting, a bad value, or a body that would change the model, messages, streaming or usage request, or that sets `max_completion_tokens`. The `maxTokensField` flag is accepted only as `max_tokens` and only with a body that has max_tokens; any other compatibility change is refused. |
| REQ-07 `keeplane code` | With a refused setting, `keeplane code` prints exactly that message, without the setting's value, exits 1 and starts no runtime. With valid settings the runtime gets them as the model's body. |
| REQ-09 No storage | Every turn's model entry has `"store": false` in its body, beside any saved settings, and both requests of a turn reach the gateway with it (checked with the pinned runtime). The runtime settings check accepts exactly the value false and refuses a missing body or any other value. |
