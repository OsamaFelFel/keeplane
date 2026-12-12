# System knowledge cases

**Edition:** Open Source. **Spec:** 013 System knowledge (ADR 031), second
version. This task (013-08) owns this page.

This page holds no checks of its own. It names, for each Spec 013 scenario, the
cases that prove it. The proven ones are the backtest cases, KBT, in the
[backtest cases](../unit/knowledge-backtest-cases.md). A scenario another task
has not merged yet starts "Not proven yet:" and says what is missing. The
first version's build and serve cases (KB and KNS) belong to the model-written
pages the second version withdrew, so none of them is named here.

## Spec 013 scenarios (K1-K6)

| Story | Scenario | Proven by |
| --- | --- | --- |
| K1 | Build the reviewed knowledge | Not proven yet: the reviewed knowledge folder is task 013-07, which is not merged. |
| K1 | Conventions come from the repo's own files | Not proven yet: the conventions file is task 013-07, which is not merged. |
| K1 | Rules are written by people | Not proven yet: the rules file is task 013-07, which is not merged. |
| K1 | The team reviews it like any change | Not proven yet: the reviewed knowledge folder is task 013-07, which is not merged. |
| K1 | The overview is written only by an allowed model | Not proven yet: the overview writer is task 013-07, which is not merged. |
| K1 | No long summaries and no guessed flows | Not proven yet: removing the model-written pages is task 013-07, which is not merged. |
| K2 | Build the index from a commit | Not proven yet: the index is task 013-06, which is not merged. |
| K2 | What the index holds | Not proven yet: the index is task 013-06, which is not merged. |
| K2 | Wiring outside the code is read | Not proven yet: the index is task 013-06, which is not merged. |
| K2 | A document older than its code | Not proven yet: the index is task 013-06, which is not merged. |
| K2 | The index is not committed | Not proven yet: the index is task 013-06, which is not merged. |
| K2 | Rebuild after the code changes | Not proven yet: the index is task 013-06, which is not merged. |
| K2 | Languages | Not proven yet: the index is task 013-06, which is not merged. |
| K3 | A task in a repo with a knowledge base | Not proven yet: `keeplane code` with the index is task 013-07, which is not merged. |
| K3 | The model asks before it searches | KNS-12 and KNS-20 in tests/unit/knowledge-serve-cases.md, run by the `test_kns_12_*` and `test_kns_20_*` tests in tests/unit/test_knowledge_serve.py |
| K3 | The questions it can ask | KNS-02, KNS-21, KNS-22, KNS-23 and KNS-24 in tests/unit/knowledge-serve-cases.md, run by the `test_kns_*` tests in tests/unit/test_knowledge_serve.py and tests/unit/test_knowledge_terms.py |
| K3 | Answers stay short | KNS-03 and KNS-08 in tests/unit/knowledge-serve-cases.md, run by the `test_kns_03_*` and `test_kns_08_*` tests in tests/unit/test_knowledge_serve.py |
| K3 | The index is older than the code | Not proven yet: the warning is task 013-07, which is not merged. |
| K3 | A repo with no knowledge base | Not proven yet: the unchanged start without a knowledge base is task 013-07, which is not merged. |
| K4 | Backtest on a large public repo | KBT-01, KBT-02, KBT-05, KBT-09, KBT-10, KBT-21 |
| K4 | The requirement is the change's title and description | KBT-03, KBT-04, KBT-22, KBT-26 |
| K4 | The pass mark is real cost at the same score | KBT-11, KBT-23, KBT-25 |
| K4 | Input is counted by kind | KBT-24 |
| K4 | History comes only through the knowledge base | KBT-05, KBT-06, KBT-07, KBT-16, KBT-19, KBT-20 |
| K4 | The run without the knowledge base is kept | KBT-15, KBT-21, KBT-22, KBT-33 |
| K4 | Which parts were used | KBT-12 |
| K4 | The cost is known before it is spent | KBT-13, KBT-14, KBT-18, KBT-31, KBT-32 |
| K5 | The standard layout | Not proven yet: the standard layout is task 013-07, which is not merged. |
| K6 | Code is the first source | Not proven yet: the sources file is task 013-07, which is not merged. |
| K6 | Other sources are named, not built | Not proven yet: the sources file is task 013-07, which is not merged. |

The paid run itself (the `Knowledge base backtest` workflow, started by hand)
is not a check: it produces the report the owner reads. It cannot pass until
tasks 013-06 and 013-07 are merged, because it needs `keeplane knowledge build
--index`, `keeplane code --index` and the question tools.
