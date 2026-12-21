# Writing a cost source

A cost source tells Keeplane what a request or a model costs. Keeplane ships three,
and a package installed beside Keeplane can add more. Like the other
[extensions](server-extensions.md), an added source is trusted code that runs as
the program that loads it: install only packages you trust. With none installed,
nothing changes.

The shipped readers sit behind the interface. The figures Keeplane shows and stores
are the same as before. The command line program's relay and its knowledge builds read
an answer's tokens and the provider's charge through the registry's sources, and the
server's estimate of a model's cost is worked out by the one `estimate` function in
`cost_source.py`; the sources and the estimate call the same code as before.

## The five questions

A source answers one or more of five questions. Each is optional; a source lists
the ones it answers in `answers`, and gives `None` (or `{}` for the charge fields)
for the others.

| # | Method | Question |
| --- | --- | --- |
| 0 | `usage(answer)` | The tokens of one answer: new input, cache write, cache read, output, whether the kinds added up and whether the answer reported a cache count (`Tokens`). |
| 1 | `charge_fields()`, `charge(usage, headers)` | A per-request charge, where the provider gives one, and the fields to add to a request to get it. |
| 2 | `reading(connection)` | The key's or account's own usage at one moment (`Reading`). |
| 3 | `report(connection, start, end)` | The provider's cost report, as `ReportRow` items. |
| 4 | `rates(connection, model, on)` | A price list, as an estimate (`Rates`, in US dollars per million tokens). |

Money is always `Decimal`, never a float. No method may let an exception out; a
source that cannot answer returns `None`.

The shipped sources are `usage-cost-field` (question 1: the provider's own charge, the
`cost` in an answer's `usage` object, and the request field that asks for it,
`usage: {"include": true}`), `standard-usage` (question 0: the one reader of every
known usage shape in the command line program; it reads an answer or stream event's
`usage` or `response.usage`, as the relay does, and not a bare usage object) and `price-list` (question 4: the
shipped price list and the rates registered for a model on a connection, in the
server). Questions 1 to 3 have no shipped source yet.

## Writing one

Put `cost_source.py` (the file in `components/cli/` and its identical copy in
`components/control-plane/common/`) on your path, or implement its `CostSource`
protocol directly; it imports nothing from the rest of Keeplane. Subclass
`Source`, which answers nothing, and override what you answer:

```python
from datetime import date
from decimal import Decimal

from cost_source import Rates, Source


class Flat(Source):
    id = "flat-rates"                # lower case, digits and hyphens, 2 to 40 characters
    answers = frozenset({4})

    def rates(self, connection, model, on):
        if model != "flat-model":
            return None
        return Rates(Decimal("1"), Decimal("2"), None, None, "my card", date(2026, 1, 1))
```

Register it under the entry-point group `keeplane.cost_sources`. The entry point
loads the source object, or a class or function that returns one:

```toml
[project.entry-points."keeplane.cost_sources"]
flat-rates = "my_package.sources:Flat"
```

## How sources are loaded

The shipped sources go through the same loader as an installed one, so there is
no second path. Sources are used in the order of their entry-point names, the
shipped ones first, at most eight (entry points past the limit are not loaded). The ids `standard-usage`, `usage-cost-field` and `price-list` are reserved on both sides. The answer is kept for the life of the process. A source that fails to load, is not valid
(its id is not valid, it names no question, or it lacks a method for a question
it answers), repeats an id that is taken or reserved, or is over the limit is left out. One
warning names its entry point (made plain and cut to 60 characters) and the reason
in fixed words, never the error's text or class name, and Keeplane carries on. A
source that raises or exits with `SystemExit` is left out; an interrupt is not
swallowed.

## The conformance kit

`tests/support/cost_source_kit.py` holds `check(source, samples)`. Run it in your
own tests, giving, for each question the source answers, argument tuples it can
answer. It fails when:

- the id is not valid or changes between reads;
- a question is answered but has no method, or a method answers a question that is
  not listed;
- an answer is not the interface's shape, or money is not a `Decimal`;
- a question the source does not answer gives anything but `None` (`{}` for the
  charge fields);
- any call, with real or junk arguments, raises, changes what it was given, or gives
  two different answers to one question (a reading may move);
- an answer is not an instance of the interface's own frozen dataclass.

`unique(sources)` checks that ids differ across a set of sources. The shipped
sources run the kit in CI (`tests/unit/test_cost_sources.py`), and so does a
test-only source that lives outside `components/` (`tests/support/sample_cost_ext/`),
which is found only through the entry-point group.
