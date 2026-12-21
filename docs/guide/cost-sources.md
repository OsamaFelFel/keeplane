# Writing a cost source

A cost source tells Keeplane what a request or a model costs. Keeplane ships three,
and a package installed beside Keeplane can add more. Like the other
[extensions](server-extensions.md), an added source is trusted code that runs as
the program that loads it: install only packages you trust. With none installed,
nothing changes.

The shipped readers sit behind the interface. The figures Keeplane shows and stores
are the same as before. The command line program's relay and its knowledge builds read
an answer's tokens and the provider's charge through the shipped sources, and the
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
server). Questions 2 and 3 have no shipped source yet.

What core still does. Which connections ask for the charge is not a source's choice
(today every connection to an OpenAI-compatible provider does). A server that answers
400 to the field is sent the request again without it, and the field is left out for
that server and model for the rest of the process. A source gives the fields to add;
today only `usage` may be added, so a source cannot ask for a field that changes the
request itself.

A turn uses only the shipped sources, loaded through the same loader without reading
the entry-point group: no installed package is imported or consulted while a turn
runs, and nothing is printed, until a connection names its sources (a later step).
Installed sources are still found by the loader and the kit. The shipped sources are
looked up once per process; if that lookup fails or a source fails on an answer, the
built-in reading is used for it and the turn goes on.

## One estimate

`estimate(rates, tokens)` in `cost_source.py` prices the four kinds of token at their
own rates, adds them in the order new input, cache write, cache read, output, divides
by a million and does not round. Every rate must be a `Decimal`: what a missing cache
rate means, the rounding and the labels belong to the caller. The server's cost of a
listed model (`ListPrice.cost`) uses it, rounded half up to a millionth as before.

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

## The cost of record

When a provider charges for a request, that charge is the cost of record. The price list only gives an estimate. The cost ledger (`cost_ledger.py`) turns a set of requests into one figure and says what it rests on. It has three bases:

- **charged**: every request has a charge from the provider. The figure is their sum.
- **partly charged**: some requests have a charge and some do not. A request without a charge counts at the larger of two figures: the dearest charge of the same task, and its own estimate if it has one. If its task has no charge at all, it counts at its own estimate. If it has no estimate either, it is counted as unpriced and adds nothing. Nothing is priced at zero without being counted.
- **estimated**: no request has a charge. The figure is the sum of the estimates.

A request that was sent and never answered is treated like any request without a charge. The ledger can also compare the figure with a before and an after reading of the account. The signed difference is the part the figure does not explain.

Sums are exact: the order of the requests never changes a figure. Where only totals are kept, the figure is the larger of the charges and the estimate, and requests with no price are counted as unpriced.

`keeplane usage`, the benchmark report and the knowledge base backtest report now show the cost of record and its basis beside the figures they showed before. Nothing that was shown changes: Keeplane's estimate, the provider's charge, the "N of M requests charged" texts and the difference flag stay as they were, and no limit or verdict reads the new figure. Each report takes the sums it already holds (the estimate, the provider's charge, how many requests carried one, and how many requests were sent) and passes them to the ledger, so a request that was sent and never answered counts as a request without a charge. A figure whose basis is "estimated" is labelled "an estimate from the price list", never as a charge. When anything behind a figure is not fully known the report says "not known" and the JSON has null. The figure is given only when every task, case, model or period behind it is fully known: its requests are counted, and each request is priced by an estimate or by a charge. A missing count is never read as zero. If any one of them is not known (usage could not be read, a count is missing, a case was priced by a stand-in, a stored value is malformed), the figure is "not known", the JSON has null for both `cost_of_record_usd` and `cost_basis`, and every sum that includes it is not known too. A period with no request in `keeplane usage` has no cost of record line.

Reports and kept results written before this change have no such keys; the report works the figure out from the sums they hold.
