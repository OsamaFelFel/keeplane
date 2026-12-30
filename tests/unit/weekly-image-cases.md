# Weekly image build

| Case | Situation | Expected |
| --- | --- | --- |
| WI-01 | The workflow's triggers. | Once a week at an odd minute, or by hand; never for a pull request or a push; not in a fork. |
| WI-02 | Its access. | Read of the repository only: no secret, token, artifact, login, push or issue. |
| WI-03 | Its actions. | Each is pinned to a full commit. |
| WI-04 | What it builds. | The `server` and `preview` targets with no cache, each checked against the licence record and started; a failed build still fails its step. |
| WI-05 | apk can't install a version the Dockerfile pins. | The summary names the pins and the Dockerfile. |
| WI-06 | A built image holds packages the record does not name as built. | The summary names the packages, their versions now and the record. |
| WI-07 | Any other failure, or no log. | The summary says it was something else; no line of a log is printed. |
