"""The term table and the ranking behind `kb_locate` (Spec 013 K3, ADR 031 section 8).

The index build stores the words that describe each file and named part; the
reader ranks named parts against a requirement's words. No model and no network:
the same commit gives the same table and the same words always give the same list.

The table is a list of records ``{file, part, line, field, words}``:

- ``names``: a file's path words (part ""), and a named part's own name words;
- ``comments``: the words of the first line of a part's comment or docstring;
- ``history``: the words of the subjects of the commits that changed a file
  (part ""), shared by every part in it;
- ``docs``: the words of the first heading and the first non-empty line of each
  document that covers a component, shared by every file in it. Written with file
  "" and the component name as the part.

The unit ranked is a named part; a file with no named parts is one unit. Each unit
has four fields: names (path and part name), comments, history and docs. BM25 with
k1 1.2 and b 0.75, normalised for each field by that field's own average length,
weights names 3, comments 2, history 1.5 and docs 1. History and docs are scored
once for each file and component, then added to each unit in them.
"""

import re
from collections import Counter
from math import log

if __package__:
    from . import knowledge_map
else:
    import knowledge_map

FIELDS = ("names", "comments", "history", "docs")
WEIGHTS = {"names": 3.0, "comments": 2.0, "history": 1.5, "docs": 1.0}
MIN_LETTERS = 3
WORDS_CHARS = 230  # an index text value is cut at 240 characters
MAX_QUERY_WORDS = 200  # a pasted requirement of 1,000 characters fits
K1 = 1.2
B = 0.75
DECIMALS = 6
SUFFIXES = ("ing", "ion", "es", "ed", "s")  # longest first; the first that fits is cut

# A fixed list of ordinary English stop words, and nothing else.
STOP_WORDS = frozenset(
    """
    about above after again all also and any are because been before being between
    both but can cannot could did does doing done down during each few for from had
    has have having her here him his how into its itself just may might more most
    must not now off once only other our out over own same she should some such
    than that the their them then there these they this those through too under
    until upon very was were what when where which while who whom why will with
    would you your yours
    """.split()
)
WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")


def fold(word):
    """The fixed suffix fold: the first of ing, ion, es, ed, s that the word ends
    with and that leaves at least three letters is cut, so `orders`, `ordering`
    and `order` meet."""
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= MIN_LETTERS:
            return word[: -len(suffix)]
    return word


def words(text):
    """The lower-case words of ``text``: camelCase, snake_case, dots, dashes and
    slashes split, words under three letters and stop words dropped (not folded)."""
    found = []
    for piece in WORD.findall(str(text)):
        word = piece.lower()
        if len(word) >= MIN_LETTERS and word not in STOP_WORDS:
            found.append(word)
    return found


def joined(found, limit=WORDS_CHARS):
    """Words (each once, in order) as one text no longer than ``limit``."""
    out, size, seen = [], 0, set()
    for word in found:
        if word in seen:
            continue
        if size + len(word) + 1 > limit:
            break
        seen.add(word)
        out.append(word)
        size += len(word) + 1
    return " ".join(out)


def heads(text):
    """A document's first heading and its first non-empty line that is not that
    heading, as one text (front matter, code fences and rulers are skipped)."""
    heading, line, fenced = "", "", False
    rows = str(text).splitlines()
    if rows and rows[0].strip() == "---":
        for at, raw in enumerate(rows[1:], 1):
            if raw.strip() in ("---", "..."):
                rows = rows[at + 1 :]
                break
    for raw in rows:
        row = raw.strip()
        if row.startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or not row or set(row) <= set("-=*_~#"):
            continue
        if row.startswith("#"):
            heading = heading or row.lstrip("#").strip()
        elif not line:
            line = row
        if heading and line:
            break
    return (heading + " " + line).strip()[:400]


def rows_of(parts, subjects, covering, files):
    """The term records, from:

    ``parts``: {file: [(part, line, comment)]} (a comment may be ""),
    ``subjects``: {file: [commit subject]},
    ``covering``: {component: [text of a covering document: its first heading and
    first line]},
    ``files``: every path that gets a record.
    """
    records = []

    def add(file, part, line, field, found):
        text = joined(found)
        if text:
            records.append(
                {
                    "file": file,
                    "part": part,
                    "line": line,
                    "field": field,
                    "words": text,
                }
            )

    for file in sorted(files):
        add(file, "", 0, "names", words(file))
        counts = Counter(w for s in subjects.get(file, ()) for w in words(s))
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        add(file, "", 0, "history", [w for w, _ in ranked])
        seen = set()
        for part, line, comment in sorted(parts.get(file, ())):
            if not part or part in seen:
                continue
            seen.add(part)
            add(file, part, line, "names", words(part))
            add(file, part, line, "comments", words(comment))
    for component in sorted(covering):
        found = [w for text in sorted(covering[component]) for w in words(text)]
        add("", component, 0, "docs", found)
    return records


def folded(text):
    return [fold(word) for word in str(text).split()]


class Table:
    """The records of one index read for ranking; built once, then asked often."""

    def __init__(self, rows):
        names, comments, history, docs, lines = {}, {}, {}, {}, {}
        for row in rows:
            file, part, field = row["file"], row["part"], row["field"]
            found = folded(row["words"])
            if field == "docs":
                docs[part] = found
            elif field == "history":
                history[file] = found
            elif field == "names":
                names[(file, part)] = found
                if part:
                    lines[(file, part)] = row["line"]
            elif part:
                comments[(file, part)] = found
                lines.setdefault((file, part), row["line"])
        parts = {}
        for file, part in list(names) + list(comments):
            if part:
                parts.setdefault(file, set()).add(part)
        self.units = {}  # (file, part) -> {field: words}
        for file in sorted({f for f, _ in names} | set(parts)):
            base = names.get((file, ""), [])
            if file not in parts:
                self.units[(file, "")] = {"names": base, "comments": []}
                continue
            for part in sorted(parts[file]):
                self.units[(file, part)] = {
                    "names": base + names.get((file, part), []),
                    "comments": comments.get((file, part), []),
                }
        self.lines = lines
        self.index = {
            field: self.postings({u: f[field] for u, f in self.units.items()})
            for field in ("names", "comments")
        }
        self.index["history"] = self.postings(history)
        self.index["docs"] = self.postings(docs)

    @staticmethod
    def postings(owned):
        """(word -> [(owner, tf)], {owner: length}, average length) of one field."""
        posting, length = {}, {}
        for owner, found in owned.items():
            if not found:
                continue
            length[owner] = len(found)
            for word, tf in Counter(found).items():
                posting.setdefault(word, []).append((owner, tf))
        average = sum(length.values()) / len(length) if length else 1.0
        return posting, length, average

    def field_scores(self, field, query):
        """{owner: BM25 of the query in this field}, before the field's weight."""
        posting, length, average = self.index[field]
        scores = {}
        for word in query:
            hits = posting.get(word, ())
            if not hits:
                continue
            idf = log(1 + (len(length) - len(hits) + 0.5) / (len(hits) + 0.5))
            for owner, tf in hits:
                norm = 1 - B + B * length[owner] / average
                scores[owner] = scores.get(owner, 0.0) + (
                    idf * tf * (K1 + 1) / (tf + K1 * norm)
                )
        return scores

    def ranked(self, text):
        """([(score, (file, part), [fields])] best first, query): every matching unit,
        by score rounded to 6 decimals, then path and part."""
        query = list(dict.fromkeys(fold(w) for w in words(text)))[:MAX_QUERY_WORDS]
        own = {field: self.field_scores(field, query) for field in FIELDS}
        found = {}
        for unit in self.units:
            file = unit[0]
            weighted = {
                field: WEIGHTS[field] * value
                for field, value in (
                    ("names", own["names"].get(unit, 0.0)),
                    ("comments", own["comments"].get(unit, 0.0)),
                    ("history", own["history"].get(file, 0.0)),
                    (
                        "docs",
                        own["docs"].get(knowledge_map.component_of(file), 0.0),
                    ),
                )
                if value > 0
            }
            if weighted:
                found[unit] = (
                    round(sum(weighted.values()), DECIMALS),
                    sorted(weighted, key=lambda f: (-weighted[f], FIELDS.index(f))),
                )
        ordered = sorted(found.items(), key=lambda item: (-item[1][0], item[0]))
        return [(score, unit, fields) for unit, (score, fields) in ordered], query

    def locate(self, text, limit):
        """([(file, part, line, [fields])], total, query): the best ``limit`` units and
        how many matched."""
        ordered, query = self.ranked(text)
        shown = [
            (file, part, self.lines.get((file, part), 0), fields)
            for _, (file, part), fields in ordered[:limit]
        ]
        return shown, len(ordered), query
