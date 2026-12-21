# Repeated header cases

`tests/integration/test_repeated_headers.py` and the repeated-field cases in
`test_personal_transport.py`. From gateway 1.7 a request header sent more than
once reaches a check as a list (or as a second field) and no longer as its first
value. Every case below runs on the customer-run check and on both stages of the
installed check.

| Case | Expected |
| --- | --- |
| The project header arrives as a list of two or more values (different, equal, reversed), an empty list, a nested list, or a list of objects or numbers | Refused with a client error (400); no actor or project in the answer; no exception. |
| The project header arrives as a list of one value | Treated as that value: same answer as the plain value, for a known and for an unknown project. |
| The model in the request body is a list | Refused (400); never unwrapped. |
| A list sent under a field the check does not read (`authorization`) | Refused (400). |
| Two different Bearer values joined as an HTTP header, in either order and with every separator | Refused (401) as neither developer; neither token appears in the answer. |
| The private gateway credential sent twice | Refused (403). |
| The check carries no Bearer value (what the final check receives when the header was sent twice) | Refused (401). |
| The key exchange form repeats `project_id`, `subject_token` or `gateway_copy`, or joins two values into one | Refused (400); no key read. |
