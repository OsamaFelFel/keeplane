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
| RS-09 | An unreadable folder of the runtime folder, or no or an empty first administrator password | Fails |
| RS-10 | A linked folder, a broken link or an unreadable folder in the results | Fails |
| RS-11 | A result file that cannot be read | Fails |
| RS-12 | A value in base64, URL-encoded, JSON-escaped, hex or UTF-16, in a nested zip, a gzip or a member name | Fails |
| RS-13 | An archive too deeply nested, broken or cut short, also inside another | Fails |
| RS-14 | A value in a file or folder name | Fails; the value is not printed |
| RS-15 | A cookie as JSON fields, or a typed value quoted with `&quot;` | Removed; the JSON stays valid |
| RS-16 | A long run of repeats | Scanned in bounded time |
| RS-17 | Each live job's checks | Read exactly the uploaded paths and can fail the job |
| RS-18 | The local application's first preview | Checked before it is removed; a finding holds the upload |
| RS-19 | Browser runs in CI | No trace or page snapshot |
| RS-20 | The kind trial's kubeconfig | Checked as a secret file |
| RS-21 | The kind jobs that hold the app link's CA key, the release-path job, the release workflow's test job, and a `*-secret` file of the runtime folder | Each checks before it uploads and uploads only after a pass; the value is looked for |
| RS-22 | A PostgreSQL custom-format dump in a result, also gzipped | Fails |
| RS-23 | One line of a collected gateway log; the jobs that upgrade from a release and go back | The line is redacted and nothing else changes; each job does it after collecting and before the check |
| RS-24 | Marked text of the gateway log checks in a result | Removed from a text file; in an archive it holds the upload |
