# Real providers in the local preview cases

Tests: test_real_providers_preview.py. Nothing starts containers.

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| RPP-01 | Start the preview with no option and no `KEEPLANE_REAL_PROVIDERS` (or `0`). | The fixture provider is used; real providers are not requested. |
| RPP-02 | Start with `--real-providers`, or with `KEEPLANE_REAL_PROVIDERS=1`. | Real providers are requested. |
| RPP-03 | Read the settings real mode adds to the credential directory's `.env`. | Two empty provider addresses and the system CA path; no key of any kind. |
| RPP-04 | Render the default configuration. | The app's OpenAI and Anthropic addresses are the fixture's HTTPS address; the app and gateway trust only the fixture's test CA. |
| RPP-05 | Render the real-providers configuration. | Both addresses are empty (each provider's own); the app and gateway trust the system CA bundle, never the test CA alone. |
| RPP-06 | Render the real-providers configuration with the guarded runtime file. | The guarded gateway, which the CLI uses, gets the same system trust. |
| RPP-07 | Render both configurations. | The trust setting is never empty, because an empty value trusts no CA. |
| RPP-08 | Set `KEEPLANE_REAL_PROVIDERS` to anything but `1`, `0` or empty, such as `false`. | The launcher stops with a clear message; billed mode is never turned on by accident. |
| RPP-09 | Read the settings a default start writes. | The fixture addresses and the fixture's test CA are written explicitly. |
| RPP-10 | Start with a preview provider address or trust file set in your own environment. | The launcher refuses to start and names the variable, never its value. |
| RPP-11 | Start with real providers, then start again without. | The second `.env` holds the fixture values only. |
| RPP-12 | Start with the flag, with the variable, and with neither. | The launcher passes on exactly that choice. |
