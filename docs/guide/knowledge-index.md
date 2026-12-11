# The fact index of your repo

`keeplane knowledge build` keeps two things for a repo: the short reviewed knowledge
that your team reviews like code (see [the knowledge base](knowledge-base.md)), and
this **index**: facts read out of the code and its history, with no model and no
network, that the coding assistant can ask about instead of reading file after file.
The index is not committed. It can be thrown away and rebuilt at any time.

## What it holds

One sorted JSON Lines file for each kind of fact, and `manifest.json`:

| File | Each line says |
| --- | --- |
| `uses.jsonl` | a file (and the class, method or function in it) uses another file (and a named part of it), at a line |
| `entry_points.jsonl` | where something starts (`http`, `main`, `scheduled`, `message`, `servlet`, `console_script`), its route or name, and the code that handles it |
| `interfaces.jsonl` | what the system offers to other systems and what it calls in them: routes, topics and queues, tables (see below) |
| `comments.jsonl` | the first line of the comment or docstring of a class, method or function |
| `tests.jsonl` | a test covers a file, because it is named after it (`name`) or uses it (`uses`) |
| `tables.jsonl` | a table, and the code that reads it, writes it, or declares its entity (`read`, `write`, `map`) |
| `settings.jsonl` | a setting key, where it is read, and where a settings file defines it |
| `cochange.jsonl` | two files that changed together, and how many times |
| `last_change.jsonl` | the last commit that changed a file: commit, date, short subject |
| `docs.jsonl` | a document covers a component, and whether it is possibly out of date |
| `terms.jsonl` | the words that describe a file or a named part, in one of four fields (`names`, `comments`, `history`, `docs`), for `kb_locate`; a `docs` row has no file and names the component |

`manifest.json` has the format version (2), the commit and tree the index was built from,
the parser version, the number of lines of each kind, how many names were left out
because the code did not give them literally (`interfaces.not_literal`), how many files of each language
were read, and what history was used. It has no date, so two builds of one commit give
the same files, byte for byte. `keeplane code` compares the manifest's commit with your
checkout to tell you when the index is old.

Answers to the assistant's questions come from these files only; each names files and
lines, gives at most ten matches, most direct first, and says how many more there are.

## What a system offers and calls

`interfaces.jsonl` lists the places where this system meets others. Each line has a
`role` (`offer`: something this system provides; `call`: something it uses in another
system), a `kind`, a `name`, and the `file`, `line` and `part` of the code. Lines for
tables also have `access`; a call may have a `target`.

| Kind | Offer | Call |
| --- | --- | --- |
| `http` | a route the system serves | a request whose method and path are written in the code |
| `message` | a topic or queue the code listens on | a topic or queue the code publishes to |
| `table` | a table the code writes | a table the code reads |

- **Names.** An http name is the upper-case method, a space and the path, with each path
  variable written `{}`, for example `GET /orders/{}`. `{id}`, `{id:[0-9]+}` and Flask's
  `<int:id>` are all `{}`; a query string is dropped. A route with no method is `ANY`.
  A message name is the topic or queue as written.
- **Literal names only.** A name that is built from variables, read from a placeholder
  (`${...}`) or held in something other than a string or a string constant of the repo
  is left out and counted in the manifest. A Python f-string counts as literal when it
  starts with text and its only holes are path variables.
- **Target.** An http call has a `target` when the code says whom it calls: the settings
  key a Feign client's `url` is read from, else the host of a literal `url`, else the
  client's name; the host of a full URL written in the call.
- **What is read.** Java: Spring MVC and JAX-RS routes, `@FeignClient` interfaces (their
  mappings are calls, not entry points), `RestTemplate`, `WebClient` and `RestClient`
  calls, `@KafkaListener`, `@JmsListener`, `@RabbitListener` and similar (each topic or
  queue), `kafkaTemplate.send`, `new ProducerRecord`, and `jmsTemplate.send` or
  `convertAndSend`. Python: Flask and FastAPI routes, `requests` and `httpx` calls (and
  calls on a session or client object whose URL is a path), Kafka producers (`send`,
  `produce`), `KafkaConsumer` and `subscribe`. Tables are the `tables.jsonl` records
  with access `write` and `read`; an entity that only declares a table is neither.
  Spring XML is read for listener declarations: `<jms:listener destination>`,
  `<rabbit:listener queue-names>` or `queues`, `<... topics>` on a listener, and a
  `topics` property of a bean whose class is a listener container. Each literal
  destination is an offer; a placeholder or an expression is counted as not literal.
- **Constants.** A string constant of the repo used as a path, URL or topic is
  followed. It is then read as if it had been written in place, so a constant that
  holds a full URL gives the path and the host as `target`, and one that holds a
  placeholder is left out and counted.
- **Calls with a method.** `exchange` and `method(...)` give a call only when the
  method is written as `HttpMethod.GET` and the like; any other expression is counted
  as not literal. A Feign client's `url` is kept as a path prefix.
- **Left out on purpose.** Test files; routes set with a router prefix in code; names
  the reader cannot see (a client built elsewhere, a base URL joined in code); a Python
  f-string with a variable inside a path segment (`/b{s}`).

`keeplane knowledge interfaces --json` prints them from the index, with the commit it
was built from:

```json
{
  "format": 2,
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "offers": [{"kind": "http", "name": "GET /orders/{}", "file": "...", "line": 30, "part": "OrderController.get"}],
  "calls": [{"kind": "http", "name": "GET /customers/{}", "file": "...", "line": 37, "part": "OrderService.create", "target": "customer-service"}]
}
```

Each list is sorted by kind, name, file and line; a record has `access` only when it is
a table and `target` only when known. Without `--json` the command prints a short
listing. `--index PATH` chooses another index folder. The assistant's `entry_points` and
`touches` questions also answer from these lines.

## Where it lives and how it is rebuilt

By default in `keeplane/index/` inside the clone's Git folder (`git rev-parse
--git-common-dir`; linked worktrees share it), so it never shows in `git status` and
needs no ignore rule. `--index PATH` chooses another folder.

The build reads Git's objects at one commit, never your working folder, so edits that
are not committed are not in it. Git runs with every network transport off, without
your Git configuration and without lazy fetching: in a partial clone, files whose
contents are missing stay missing and are counted as not read, and nothing is
downloaded. Links, submodules, files named like secrets (`.env`, `*.pem`, `*.key`,
`id_rsa*`), files with a private-key header, files over 200 KB, binary files and paths
with odd characters are left out.

Each file's own facts are cached by Git blob id and parser version in `blobs/` of the
index folder. A rebuild parses only files whose content is new to it; the links, the
tests, the documents and the history are put together again from those facts every
time. Delete the folder to start over. Old cache entries of other commits are kept so
that switching branches stays quick.

History comes only from commits reachable from the build commit, so an index built at
an old commit holds nothing newer. "Changes together" looks at the last 2,000 commits
and ignores commits that touch more than 50 files; each file keeps its strongest
partners. "Last change" looks further back (up to 30,000 commits). In a shallow clone
the oldest commit looks as if it added every file, so it is ignored.

Text taken from the repo (routes, keys, table names, commit subjects) is shortened and
any `{env:` or `{file:` sequence (in any case) is replaced, because the coding runtime
expands those anywhere in its settings.

## Languages and how far the reader sees

Java and Python are built. JavaScript, TypeScript, Go, Kotlin, Scala, C#, Ruby, PHP,
Rust and C++ are not built yet; their files are in the history facts and nothing else.

Java is read by a small lexer in the CLI, not a compiler. It takes comments and
strings out, then reads package, imports, classes, interfaces, enums, records and
methods (with lines), annotations with their arguments, and the type names the code
mentions. It reads Spring request mappings (with a class-level prefix), `@Scheduled`,
message listeners (`@KafkaListener` and similar), `@Value`, `@ConfigurationProperties`,
JPA `@Table`, MyBatis-Plus `@TableName`, `public static void main`, servlets declared
in `web.xml` or `@WebServlet`, Spring `bean` classes, MyBatis mappers (namespace,
result types and the tables in their SQL), and SQL written in strings. Python uses the
standard library's `ast`: imports, definitions, names used from imports, `__main__`,
Flask and FastAPI route decorators, `os.environ` reads, console scripts in
`pyproject.toml` and `setup.cfg`, SQL strings and `__tablename__`.

What it misses, on purpose or because a lexer cannot know:

- A call such as `service.create()` is linked to the type of `service` only where the
  type's name is written (a field type, a `new`, a static call). Inheritance, generics
  and `var` are not followed.
- A route built from a constant is followed only for a string constant of another
  class when that class name is written in the annotation; otherwise it shows as
  `<NAME>`. A router prefix set in code (`APIRouter(prefix=...)`) is not added.
- Names are linked by import, same package and wildcard imports. Two classes with one
  name in one package of different modules link to the first.
- SQL is found in strings and mapper files that start like a statement; SQL built from
  pieces, SQL files and migrations are not read. Table names written as `${prefix}x`
  are skipped.
- Settings files are read for their keys: `.properties`, and YAML mappings (a list of
  mappings is `key[0].sub`; scalar lists are not entered). Helm templates are skipped.
- A document covers a component when it is inside the component's folder, or names its
  folder, its module name or its package. A document is possibly out of date when its
  last change is older than the last change of the component's code.

The manifest counts, for each language, the files, how many were read completely, how
many only partly and how many were not read, so you can see how far to trust it.
