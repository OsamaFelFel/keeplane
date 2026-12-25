# The store check's network rules on kind: cases

Automated in `test_kind_store_check_rules.py`. It runs on a cluster that
enforces NetworkPolicy, on the protected developer release, with a developer's
protected calls running. It starts from a commit of `main` whose store check
left its two network rules in place.

| ID | Case | Expected |
| --- | --- | --- |
| SCR-01 | That chart upgraded with the network rules on | Both store-check rules are left; calls answered |
| SCR-02 | Upgrade to this chart with the rules on | The check passes; no store-check rule is left; calls answered |
| SCR-03 | An upgrade whose check fails, the rules on | The upgrade stops; no store-check rule is left |
| SCR-04 | The upgrade after that turns the rules off | The check passes under the rules still in place; none left; calls answered |
| SCR-05 | Rules on, then off, with the earlier chart; then upgrade to this one, rules off | The earlier chart leaves both and calls are refused; the upgrade removes them and calls are answered |
