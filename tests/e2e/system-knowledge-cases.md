# System knowledge cases

**Edition:** Open Source. **Spec:** 013 System knowledge (ADR 031), tasks 013-01
to 013-03.

This page holds no checks of its own. It names, for each Spec 013 scenario, the
cases that prove it. The cases are in three catalogs: KB, the
[build cases](../unit/knowledge-build-cases.md) (task 013-01); KNS, the
[serve cases](../unit/knowledge-serve-cases.md) (task 013-02); and KBT, the
[backtest cases](../unit/knowledge-backtest-cases.md) (task 013-03). A scenario
that can't be proven yet starts "Not proven yet:" and says what is missing; none
is in that state today.

## Spec 013 scenarios (K1-K5)

| Story | Scenario | Proven by |
| --- | --- | --- |
| K1 | Build the knowledge base for a repo | KB-05, KB-02, KB-03 |
| K1 | The team reviews it like any change | KB-05, KB-06 |
| K1 | Rebuild after the code changes | KB-07 |
| K1 | Summaries are written only by an allowed model | KB-11 |
| K2 | The standard layout | KB-05 |
| K3 | A task in a repo with a knowledge base | KNS-11, KNS-12, KNS-14 |
| K3 | Detail is loaded only when asked for | KNS-02, KNS-12 |
| K3 | A repo with no knowledge base | KNS-10 |
| K4 | Backtest against past changes | KBT-01, KBT-02, KBT-03, KBT-04, KBT-05, KBT-07, KBT-08, KBT-09 |
| K4 | With and without the knowledge base | KBT-06, KBT-09, KBT-10, KBT-12, KBT-14 |
| K4 | The knowledge base does not help | KBT-10, KBT-11 |
| K5 | Code is the first source | KB-01, KB-02 |
| K5 | Other sources are named, not built | KB-01 |

The paid run itself (the `Knowledge base backtest` workflow, started by hand) is
not a check: it produces the report the owner reads.
