# Benchmark junit runner cases

**Edition:** Open Source. ADR 035 section 9. Tests: `test_benchmark_junit.py`. A case
marked (JDK) compiles and runs Java and is skipped when no JDK 17 or newer is on `PATH`
or `KEEPLANE_JUNIT_JAR` is not the pinned JUnit console jar; the unit shard of the
backend checks has both. No model, key or network is used.

| ID | Plain-English check | Expected result |
| --- | --- | --- |
| BJ-01 | Load `ready-made-java`. | Format 1, eight junit tasks with `java_release`, `packages`, a `src/main/java` scored folder, hidden tests and an estimate of expected tokens; it is listed beside `ready-made`. |
| BJ-02 | Look for the licence and notice. | Gson's licence is kept; the notice names the upstream URL and commit. |
| BJ-03 | Search the suite's Java sources. | No error-prone, Guava, Truth or JUnit 4 reference: the code compiles with the JDK and the jar alone. |
| BJ-04 | Look for reference solutions in the suite. | None ship with it. |
| BJ-05 (JDK) | Score each task's start, its solution, and the solution with one file put back to its start. | The start fails; the solution passes every test; each task changes at least two files, and each one put back makes tests fail. |
| BJ-05b | The guide and the workflow name the pinned hash. | They do. |
| BJ-06 | A task with an unknown runner, an unknown field, a bad release, no packages, a missing or outside hidden folder, or a scored path leaving the folder. | Refused. |
| BJ-07 | Score a task whose runner is unknown. | Refused. |
| BJ-08 | Load `ready-made`. | Every task's runner is `pytest`, the default. |
| BJ-09 | No jar, a file with another hash, a jar named only in the environment, a missing file. | Refused before any task, naming the flag, the variable or the pinned hash. |
| BJ-10 | No JDK on `PATH`, a JDK older than the task's release, and a pytest-only run. | The first two are refused before any task; the last needs neither. |
| BJ-11 | `javac -version` as `21.0.3`, `17`, `1.8.0_402`, `11.0.22` with a "Picked up" line. | Releases 21, 17, 8 and 11. |
| BJ-12 | A report with a pass, a failure, an error and a skip, with the matching exit status; a second `TEST-*.xml` file. | Failures, errors and skips are not passed; only `TEST-junit-jupiter.xml` is read. |
| BJ-13 | A report with no case, too few or too many, a case of another class, a failure with exit 0, a pass with exit 1, another exit status, a timeout, a kill; no report; a broken one. | Nothing passed. A kill or timeout is logged as "scoring was interrupted". |
| BJ-14 | A scored folder holding a linked folder, a linked file, a `.txt` and a file with a space in its name, and a scored folder that is a link. | Only the plain Java file is copied; a linked scored folder finds nothing. |
| BJ-15 | Package lines in comments, none, and packages near the task's. | The declared package is read after comments are dropped; sub-packages are allowed and look-alikes are not. |
| BJ-16 (JDK) | A broken library with one disabled test, then the fixed one. | 0 of 3, then 2 of 3: a skipped test is never passed. |
| BJ-17 (JDK) | A scored file that does not compile. | 0 passed. |
| BJ-18 (JDK) | The model adds its own `org.junit.jupiter.api.Assertions`. | It is not used; the broken code still fails. |
| BJ-19 (JDK) | A stray file in the default package, or one declaring another package. | The task scores 0. |
| BJ-20 (JDK) | The model adds a test class with the hidden one's name, and code that halts the JVM; a static initialiser that writes a second report file and halts; a shutdown hook that rewrites the report. | The hidden class runs; each of the three scores 0. |
| BJ-21 to 22 | No jar through the command; a run through the whole path. | Refused with status 2 before any task; the solution finishes. |
| BJ-23 (JDK) | Score in the container's mode with the user changes and kills recorded, not done. | Every command runs as the scoring user, quiet, with the stripped environment; the model's and the scoring user's processes are stopped. |
