# The fact index: format, questions and build

Spec 013 K2, K3, K6 (task 013-06, ADR 031 sections 2 and 3). No network and no
model; Git runs on small synthetic repos. Run
`python -m pytest tests/unit/test_knowledge_index.py tests/unit/test_knowledge_index_build.py`.

| Case | Expected result |
| --- | --- |
| KI-01 Format | The fixture index in `tests/fixtures/knowledge/index-sample/` fits the format: `manifest.json` (format, commit, tree, parser version, counts per kind, no timestamp) and one sorted JSON Lines file per kind. The validator names each departure: wrong fields, wrong words, unsorted lines, counts that don't match, an expansion sequence. The fixture has a file with more than ten users, a table that is read, written and mapped, a setting that is read and defined, a stale and a fresh document, and a neutralised commit subject. |
| KI-02 Ranked, short answers | `uses` ranks the named part before its members, code before tests, gives at most `limit` matches (default 10, never more than 50, never fewer than 1) and says how many there are in total. |
| KI-03 The five questions | `entry_points`, `tests_for`, `touches` (tables and settings, with prefixes) and `changes_with` (with the file's last change) answer from the index folder alone, naming file, line and a short note. |
| KI-04 Text from the repo is neutralised | `{env:` and `{file:` in any case, with spaces, never reach the index files or an answer; long text is cut. |
| KI-05 The folder | A missing, damaged or foreign-format index is refused with a sentence; a linked file in the folder is not followed; the default folder is inside the Git folder of the checkout (from `git rev-parse --git-common-dir`, so a linked worktree shares its clone's index) and never shows in `git status`. |
| KI-06 The build | A build of a commit writes the manifest and one file for each kind of fact, validated by the format check; the manifest holds the commit, tree, parser version, counts, languages built and not built, and how many files of each language were read. |
| KI-07 Java entry points | Spring request mappings (with class prefix, array and `value=` forms, a same-file constant, `RequestMethod` lists), `@Scheduled`, `@KafkaListener`, `public static void main` and a `web.xml` servlet appear with the file and line of the code that handles them. |
| KI-08 Uses | Files and named parts that use other files are linked through imports, the same package and wildcard imports, and Spring and MyBatis XML; names inside comments are not uses. |
| KI-09 Tables and settings | Tables are found in JPA, MyBatis-Plus, mapper XML (read, write, delete) and SQL strings; settings in `@Value`, `@ConfigurationProperties` (as a prefix) and environment reads, and defined in `.properties` and YAML files. |
| KI-10 Python | Flask routes, `__main__`, console scripts (to the function's line), calls to imported names (absolute, relative and aliased imports), SQL strings and environment reads. |
| KI-11 Tests | A test is linked to the file it is named after, and to the files it uses. |
| KI-12 Documents | A document is matched to a component by folder, module or package, or by being inside it; it is possibly out of date only when the component's code changed after it. |
| KI-13 History | Only commits reachable from the built commit count; commits over 50 files and anything past the depth cap give no pairs; a rename with edits works without file contents. |
| KI-14 Determinism and rebuild | Cold, warm and differently seeded builds write identical files; a rebuild parses only changed blobs. |
| KI-15 Default folder | The default folder is in the Git folder and never in `git status`. |
| KI-16 Odd and secret files | Links, secret files and names, private-key headers, large and binary files and odd paths are skipped and counted. |
| KI-17 No expansion sequence | No `{env:` or `{file:` in any case reaches any index file, including commit subjects, routes and keys. |
| KI-18 No network | In a partial clone nothing is fetched and the missing files are counted as not read; in a shallow clone the boundary commit is not a change; an option-like ref is refused. |
| KI-19 Format 2 | The index format is 2. `interfaces.jsonl` and `comments.jsonl` are new kinds, the fixture index has both, and the validator and the manifest counts cover them. The manifest says how many names were left out because they were not literal. |
| KI-20 Offers and calls | A small repo in each framework gives the records: Spring MVC routes and `@KafkaListener` (each topic) are offers; Feign client mappings, `RestTemplate`, `WebClient`, `kafkaTemplate.send`, `ProducerRecord` and `jmsTemplate.send` are calls; Flask and FastAPI routes and Kafka consumers are offers; `requests` and `httpx` calls and Kafka producers are calls; a table that is written is an offer and one that is read is a call. An http name is the upper-case method, a space and the path with each path variable as `{}`. A call names its target only when the code does (a Feign client, a literal host, or the settings key of the base URL). `entry_points` and `touches` also answer from these records. |
| KI-21 Literal names only | A name that is built, held in a variable or read from a placeholder is left out of the records and counted in the manifest. Calls and offers in test files are not records. |
| KI-22 Comments, and the same index twice | The first comment line of a Java class or method and the first docstring line of a Python class or function are recorded for the named part. Two builds of one commit, cold and warm, write identical files. |
| KI-23 The interfaces export | `keeplane knowledge interfaces --json` prints the index's format and commit and the sorted offers and calls in a fixed order of fields (`access` only for tables, `target` only when known); without `--json` it prints a short listing; a missing index is a sentence and exit status 1. |
| KI-24 Constants and verbs | A string constant used as a URL gives the path and the host as `target`; one that holds a placeholder is dropped and counted. `exchange` and `method(...)` give a call only for `HttpMethod.GET` and the other real verbs; `HttpMethod.valueOf(m)` is counted as not literal. |
| KI-25 More frameworks | A Feign `url` keeps its path as a prefix and its host as `target`; JAX-RS routes, `@RabbitListener`, `@JmsListener` and `RestClient` give records; Spring XML listener declarations (`jms:listener`, `rabbit:listener`, a listener container's `topics`) give message offers, and a placeholder is counted. |
| KI-26 Python holes | An f-string hole counts as literal only as a whole path segment or in the query; a hole inside a segment (`/b{s}`) is counted as not literal. |
