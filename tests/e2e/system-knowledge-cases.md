# System knowledge cases

**Edition:** Open Source. **Spec:** 013 System knowledge (ADR 031), tasks 013-01
to 013-03.

This page holds no checks of its own. It names, for each Spec 013 scenario, the
cases that prove it, and says plainly which scenarios are not proven yet and
what is missing. K4 is proven by the backtest cases (KBT, in the
[backtest cases](../unit/knowledge-backtest-cases.md)). The build, serve and
layout cases belong to tasks 013-01 and 013-02; their rows say "Not proven yet:"
until those pull requests are merged and name their cases.

## Spec 013 scenarios (K1-K5)

| Story | Scenario | Proven by |
| --- | --- | --- |
| K1 | Build the knowledge base for a repo | Not proven yet: the build command is task 013-01 (keeplane #299), not merged. |
| K1 | The team reviews it like any change | Not proven yet: task 013-01 (keeplane #299), not merged. |
| K1 | Rebuild after the code changes | Not proven yet: task 013-01 (keeplane #299), not merged. |
| K1 | Summaries are written only by an allowed model | Not proven yet: task 013-01 (keeplane #299), not merged. |
| K2 | The standard layout | Not proven yet: the layout is written by task 013-01 (keeplane #299), not merged. |
| K3 | A task in a repo with a knowledge base | Not proven yet: the serve command and its use in `keeplane code` are task 013-02, not merged. |
| K3 | Detail is loaded only when asked for | Not proven yet: task 013-02, not merged. |
| K3 | A repo with no knowledge base | Not proven yet: task 013-02, not merged. |
| K4 | Backtest against past changes | KBT-01, KBT-02, KBT-03, KBT-04, KBT-05, KBT-07, KBT-08, KBT-09 |
| K4 | With and without the knowledge base | KBT-06, KBT-09, KBT-10, KBT-12, KBT-14 |
| K4 | The knowledge base does not help | KBT-10, KBT-11 |
| K5 | Code is the first source | Not proven yet: task 013-01 (keeplane #299), not merged. |
| K5 | Other sources are named, not built | Not proven yet: task 013-01 (keeplane #299), not merged. |

The paid run itself (the `Knowledge base backtest` workflow, started by hand) is
not a check: it produces the report the owner reads.
