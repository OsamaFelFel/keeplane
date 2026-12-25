# Ask's log line: cases

Automated in `test_ask_log_line.py`.

| ID | Case | Expected |
| --- | --- | --- |
| ALOG-01 | On the protected install the gateway answers with a body that is no error object | The log names the status, the body's kind and its length, never its text |
| ALOG-02 | A gateway copy's model list fails | The same |
