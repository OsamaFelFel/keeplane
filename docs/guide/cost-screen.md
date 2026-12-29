# The Cost screen

Open **Cost** in the admin menu, after Models and routing. Only admins see it. It
shows what Keeplane has spent per connection and model, and which figures the
provider has confirmed. Every figure is an estimate until the provider confirms it.

## Cost by connection and model

**Show** picks This month, Last month or Today. Each row is one connection and
model, with these columns:

| Column | Meaning |
| --- | --- |
| Estimate | Keeplane's figure: the model's own rates if it has them, else the price list named under the table. A model with no price shows "no list price". |
| Confirmed | What the provider said it charged. "Not confirmed" where it has not. A part-confirmed row says how many of its requests the figure covers. |
| Difference | How far the two figures are apart, once they are more than one cent and more than 5% apart; "None" when they agree. "Not known yet" on a partly confirmed row, "Not known" where there is nothing to compare. |
| Status | Confirmed by the provider's answers, confirmed by the provider's report of a date, partly confirmed, differs, or estimate only. |

The screen shows totals only. Nobody's own usage is shown on it.

## How each connection is confirmed

A provider that states its charge in each answer needs nothing. Every connection its answers do not confirm has
**Upload report** on its row; choose it, then choose a file. Until the reader for a provider's own export is built, Keeplane reads only
its own CSV: day, model, cost in US dollars (the dialog's hint still names the provider's
report, as the design does). The file is read in your browser, as UTF-8, and its text is
sent to Keeplane. If it cannot be read, the dialog says why
and nothing is saved. A file of more than about 60 KiB of text is refused with "The file is too large; upload fewer days", as [the server guide](cost-sources.md) says, and nothing is saved. A report
for days already uploaded replaces the older figures for those days. When the upload is
read, both tables are read again.

## Limits

Past days are priced with today's price list, not the list of their day. A model on a connection can carry its own rates, set when it is added. A report row for a
model Keeplane does not know is shown under the provider's own model name.

## Not there yet

- Why a row differs: the screen does not explain a difference yet.
- Confirming by a key that lets Keeplane read the provider's report daily: only upload is
  built. The provider's own export is not read yet either; send Keeplane's CSV.
- The price list: it ships with the Keeplane server and is not edited on this screen yet.
