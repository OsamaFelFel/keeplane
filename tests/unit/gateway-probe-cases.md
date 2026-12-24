# The kind cases' gateway request: cases

Automated in `test_gateway_probe.py`.

| ID | Case | Expected |
| --- | --- | --- |
| GPROBE-01 | The gateway answers 200 | The status and body are returned |
| GPROBE-02 | It answers 503 with a secret-shaped body | `HTTPError`, code 503; neither the body nor the key is printed |
| GPROBE-03 | It refuses the connection | `URLError`, reason `ConnectionRefusedError`; no key or address is printed |
| GPROBE-04 | A 200 body that is not JSON holds a secret | `JSONDecodeError` only |
| GPROBE-05 | The key cannot go in a header | `ValueError` only, without the key |
