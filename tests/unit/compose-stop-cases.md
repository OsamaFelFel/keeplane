# The test fixtures' stop waits

Run `python -m pytest tests/unit/test_compose_stop.py`. The compose call and the
clock are stand-ins; no container is started.

| Case | Expected result |
| --- | --- |
| CS-01, a stopped service is listed as running twice, then not | The stop returns after the third poll. |
| CS-02, it stays listed | After 30 seconds an error names the service. |
