# The gateway's log and database on the preview: cases

Automated in `test_preview_log_text_live.py`, against a running
`python3 deploy/local/up.py`.

| ID | Case | Expected |
| --- | --- | --- |
| GLOG-LIVE-01 | Send marked requests through the guarded gateway, the gateway inside the install and Ask | Each gets its expected status; Ask does not show the provider's text |
| GLOG-LIVE-02 | Search every container's log | No mark; the gateway still logs status, reason, route, model, tokens and duration |
| GLOG-LIVE-03 | Search every table of the gateway's database | The model's name is found; no mark |
