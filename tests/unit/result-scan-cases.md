# Secrets in the results of the live runs: cases

Automated in `test_result_scan.py`; the script is
`tests/support/result_scan.py`.

| ID | Case | Expected |
| --- | --- | --- |
| RS-01 | A password or key line of the preview in a result, a report folder or a zip file | Fails, naming the file; the value is not printed |
| RS-02 | Results that name files but hold no value | Passes |
| RS-03 | A call log with cookies, tokens and typed values | They are removed; the check passes |
| RS-04 | The same in a file that cannot be rewritten | Fails |
| RS-05 | No values to look for | Fails |
| RS-06 | Two runtime folders | Both are looked for |
| RS-07 | The script as the workflows run it | Exits 1 on a finding |
| RS-08 | Each job of the live preview and the local application | Checks before it uploads, uploads only after a pass, and runs tests without value dumps |
