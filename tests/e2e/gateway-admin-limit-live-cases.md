# The gateway's admin limit, live

Run `python -m pytest tests/e2e/test_gateway_admin_limit_live.py -m live`
against a preview started with `python3 deploy/local/up.py`. The last two cases
write rows straight into the preview gateway's database and remove them.

| Case | Expected result |
| --- | --- |
| GAL-LIVE-01, the running gateway | It carries exactly this install's rule and the four pins; the store check passes; Models and routing shows no warning. |
| GAL-LIVE-02, Keeplane's own calls | A runner model and a shared-key cloud model are added, enrolled and served. A replaced shared key, an Anthropic model, a model on developers' own keys, a model on a connection, its replaced key and each removal succeed. A connection without a key changes its address and the model's stored row holds the new one; with the removal's record made to fail, that model is written back and its row is stored again. Only the runner model is left in the gateway. |
| GAL-LIVE-03, other writes with the admin key | Every frontend and interface setting, other kinds, the whole file, rows of another shape or on the app's TLS port, broken and oversize bodies and encoded ids are refused; nothing changes. |
| GAL-LIVE-04, row by row | The gateway and the store check agree on which model rows are allowed. |
| GAL-LIVE-05, a row written into the database | It gets no work on the guarded port, the store check names it, and removing it clears the check. |
| GAL-LIVE-06, a stored setting that cuts the gateway off | The admin interface stops answering and the check fails; after the recovery guide's steps the gateway serves again. |
