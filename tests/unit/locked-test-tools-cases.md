# Test tools installed by hash

**Edition:** Open Source.
These checks read the workflows and the locked requirement files with no network
and no Docker. Run with
`.venv/bin/python -m pytest tests/unit/test_locked_test_tools.py`.

| ID | Plain-English check | Expected result |
| --- | --- | --- |
| LTT-01 | Find the workflows that read a provider key secret. | The benchmark, knowledge backtest, provider check, real model and real task set workflows are among them. |
| LTT-02 | Read every Python install command in each of them. | Each has `--require-hashes --only-binary=:all: --no-deps` and installs only from requirement files that carry hashes. |
| LTT-03 | Give the check install commands without those flags. | Every one is noticed. |
| LTT-04 | Read the locked requirement files. | Every package has an exact version and at least one hash. |
| LTT-05 | Compare the locked versions with `tests/requirements.txt` and the files it includes. | Every named version is the same, and the pytest-only file is a subset. |
