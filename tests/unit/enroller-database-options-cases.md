# The model enroller's database connection options

| Case | Given | Expected result |
| --- | --- | --- |
| EO-01 Web app | PostgreSQL, without the enroller's read-only setting, managed or customer-run gateway | The options are as before. |
| EO-02 Enroller | PostgreSQL with the read-only setting and a guard status role | Both connections also have keepalives and a TCP user timeout. |
| EO-03 SQLite | The local trial, with and without the read-only setting | No new option is passed. |
| EO-04 Chart | The chart's templates | Only the enroller's template gives the read-only setting. |
