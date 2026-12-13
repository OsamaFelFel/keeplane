# Model pairs

ADR 035 section 5, task 017-05. Real Django storage and sign-in; the gateway's model list
is a fixed set and an installed access layer is a function the tests register. Run
`python -m pytest tests/integration/test_model_pairs.py`. The CLI side is in the
[unit cases](../unit/cli-model-pair-cases.md).

| Case | Expected result |
| --- | --- |
| PAIR-01 An admin sets a pair | Any two approved models make a pair; the advice limit is 4 unless given; the pair is listed, read, changed and removed by name. |
| PAIR-02 Refused pairs | The same model twice, an unknown model, a limit outside 1 to 20 (or not a whole number), unknown or missing fields, a bad name and a name that exists are refused; a name can't be changed. |
| PAIR-03 Admins only | Pairs are read and changed only by an admin, and changed only with the admin UI's header. |
| PAIR-04 Both models allowed | A developer is offered the pairs whose two models are both allowed for the project and its data class, and may start any of them. |
| PAIR-05 The advisor's class | An advisor the data class doesn't allow refuses the task with the reason, "Nothing was sent."; so does an executor; with classes off both are allowed. |
| PAIR-06 Bad requests | An unknown pair, a malformed body, an unknown project and a missing sign-in are refused. |
| PAIR-07 The gateway is down | A 503 that says the gateway can't be reached. |
| PAIR-08 Models layer | A model an installed policy removes leaves the pair, and the refusal carries the layer's reason. |
| PAIR-09 Pairs layer | A pair left out of the pairs offered is replaced by the first pair left in, and the answer says so; none left refuses with the reason; the layer is told the project, the developer and the names in name order. |
| PAIR-10 Roles | A model that may not be the executor or advisor makes its pair unusable, with the reason; the pair is not swapped. |
| PAIR-11 Roles when an admin sets a pair | The role layers are asked about the new models and a refusal is shown with its reason and changes nothing; a change to the limit alone asks nothing. |
| PAIR-12 A failing layer | Nothing is offered, and the error's text is not shown. |
| PAIR-13 A removed model | Its pair is unusable, not broken. |
| PAIR-14 Audit | Adding, changing and removing a pair are written to the audit record when settings are recorded. |
