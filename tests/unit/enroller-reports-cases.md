# Enroller reports cases

Run `.venv/bin/python -m pytest tests/unit/test_enroller_reports.py`
(issue #253, ADR 027). The cases drive the model enroller's loop
(`manage.py run_model_enroller`) with a stand-in that returns set results for
each pass, and read the lines it writes. Nothing is enrolled; no gateway,
database or Docker is used. Waiters such as the preview sign-in live suite read
the last of these lines to know the enroller has settled.

| ID | Plain-English action | Expected result |
| --- | --- | --- |
| ER-01 | A change is held, then the hold ends and leaves no model enrolled (for example models left on the volume after a full reset), then nothing changes. | The loop reports the hold once, then `No model is enrolled for protected access.` once. The last line no longer says a change is waiting. |
| ER-02 | A change is held, then the hold ends by withdrawing every model. | The hold, then `No model is enrolled for protected access.` |
| ER-03 | A change is held, then the hold ends and two models are enrolled, then nothing changes. | The hold, then `Protected access is ready: 2 models are enrolled.` once. |
| ER-04 | One model is enrolled, a change is held, then the change is undone so the hold ends with the same model, then nothing changes. | `Protected access is ready: 1 model is enrolled.`, the hold, then `Protected access is up to date: 1 model is enrolled.` once. |
| ER-05 | Passes that find nothing new: no model twice, the same model after enrolling it, and a hold that lasts several passes. | Each state is reported once; repeated passes write nothing. |
| ER-06 | Check each pair of passes the loop compares. | Only a first pass, a change of state or models, or the end of a hold or of a put-back is reported. |
| ER-07 | In the Docker preview, every pass fails and the gateway's admin service cannot be read. | After 15 passes in a row the enroller exits non-zero with a fixed sentence, no error detail, so that Docker starts it again in the restarted gateway's network. |
| ER-08 | A success between failures; failures with the admin service readable; a Kubernetes copy that cannot read it. | The enroller keeps trying. |
| ER-09 | Every pass fails and the admin service answers with something that cannot be used (malformed, or over 1 MiB). | The enroller keeps running, says the answer cannot be used (not that the service is out of reach), and protected access stays refused. |
| ER-10 | Read the admin service: a malformed, oversize, wrong-type or error answer; a refused connection; a timeout. | The first four are answers that cannot be used; the last two, and an answer cut off in its first line or partway through its body, are out of reach. |
| ER-11 | In Kubernetes, the applied state is answered with a cut-off first line, or a chunked body cut off partway. | The enroller stays in its loop and tries again; the log holds its fixed sentence and nothing the other side sent. |
