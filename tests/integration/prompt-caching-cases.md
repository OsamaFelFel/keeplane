# Provider prompt caching cases

**Edition:** Open Source. Owner decision of 11 December 2026 (governance #108).
Run `python -m pytest tests/integration/test_prompt_caching_class.py` with
isolated Django storage.

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| PC-01 | Look at the setting on a data class. | It is on by default, also for a row written without it. |
| PC-02 | A project in an ordinary class makes a request that carries cache markers, one that does not, and one with no marker field. | All three are allowed. |
| PC-03 | Turn caching off for the project's class, then repeat. | The request with markers is refused with "Provider prompt caching is turned off for this project's data class"; the other two are allowed. |
| PC-04 | Turn it off for another class. | The project's request is still allowed. |
| PC-05 | Turn it off for the class, then turn data classes off. | The request with markers is allowed. |
| PC-06 | Turn it off for the class and remove the project's class. | Caching is allowed for the project. |
| PC-07 | Send the marker field as text or a number, or on the final check. | Each is refused as bad metadata. |
| PC-08 | Ask about a request handled as a class with caching off (personal-data detection). | Caching is refused for it, and allowed when handled as another class. |
| PC-09 | A developer asks whether an Anthropic model may use caching, before and after turning it off, and with classes off. | The answer follows the class: true, false, true. |
| PC-09b | Ask for a model on OpenAI or a custom provider. | False, whatever the class says; true once the model is on the Anthropic provider. |
| PC-09c | Ask for an unknown model, or with no model or an empty one. | False for the unknown model; 400 for the others. |
| PC-09d | Ask while the gateway can't be reached. | 503 saying the gateway is the cause. |
| PC-10 | Ask without signing in, and for a project that is not a project. | Refused (401 or 403). |
| PC-11 | Turn data classes on, read the classes, add one. | The starter classes and the new one have caching on. |
| PC-12 | Add a class with caching off. | It is saved off. |
| PC-13 | Edit a class to turn caching off, edit it again without the field, then turn it on. | Off, still off, then on; other classes keep their value. |
| PC-14 | Send the setting as text, a number or null. | The change is refused (400) and nothing changes. |
| PC-15 | A request handled as a class with caching off sends markers, and one without markers is also sent. | The first is refused and no held-request record is written; the second is allowed and its record is written. |
| PC-09g | A CLI asks with `Keeplane-Context-Window: 1`, one that does not, a model with no recorded window, an unknown model. | The window in tokens (or null) only for the one that asks; older answers keep their exact shape. |
