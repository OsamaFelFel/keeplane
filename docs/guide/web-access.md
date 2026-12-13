# Web access for coding turns

Keeplane's coding runtime cannot reach the web by itself: its own web search and
web fetch stay off, so a turn never sends its content to a service nobody set up.
An admin can approve a short list of web destinations. A coding turn can then open
pages on those destinations and nowhere else, through the Keeplane server, which
checks every request and writes it to a log. A new installation has an empty list,
so web access is off.

## For admins

### Turn it on

Web access is on for a project when all of these hold:

1. The approved list is not empty.
2. The project's [data class](data-classes-local.md#web-access) allows web access
   (it does unless an admin forbids it for that class).
3. An installed package that narrows what a project may use, if you have one, leaves
   at least one destination for that project. Such a package can only remove
   destinations from your list, never add one.

### Approve destinations

Admins manage the list on the **Web access** screen, or through `api/web/destinations`.
The screen lists the approved entries, adds one (a host or `*.host`, an optional path
prefix, and the internal mark, which is off for a `*.` entry) and removes one after a
confirmation. A note on it says an empty list means web access is off. Below the list
is the request log (time, user, project, address, allowed, reason, status and bytes),
newest first, which can be filtered by a start date, project and user and is shown
25 requests a page. The **Web access** switch on a data class is on the data class
screen.
Each entry is a host, an optional path prefix and an optional internal mark:

| Entry | Matches |
| --- | --- |
| `docs.python.org` | that host only |
| `*.python.org` | every subdomain of `python.org`, at any depth, and not `python.org` itself |
| `docs.python.org` with path prefix `/3/` | only pages whose path starts with `/3/` |

```sh
curl -X POST "$KEEPLANE/api/web/destinations" -H 'X-Keeplane-Action: 1' \
  -H 'Content-Type: application/json' --cookie "keeplane_session=..." \
  -d '{"host": "docs.python.org", "path_prefix": "/3/"}'
```

- Only `https://` on port 443 is ever opened. An address with a user name or password,
  an IP address as host, or a port other than 443 is refused.
- Before matching, the address is normalised: the host is lower-cased (and converted
  from international form), percent-encoded letters and digits in the path are decoded
  and `.` and `..` segments are removed. A path that still holds an encoded `/` or
  `\` is refused. So `/3/../2/` is `/2/`, and does not match the prefix `/3/`.
- A path prefix matches whole path segments: `/3` matches `/3` and `/3/library`, not
  `/30`.
- Adding and removing an entry is recorded in the [audit](audit-local.md) as a settings
  change when settings audit records are on. Remove an entry with
  `DELETE api/web/destinations/<id>`.

### Internal destinations

The server refuses a host that resolves to a private address, so a page on your
intranet cannot be opened by naming a host that points inside your network. Mark an
entry **internal** (exact hosts only, not `*.`) to allow one host to resolve to a
private address: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `100.64.0.0/10`
and unique-local IPv6 addresses.

Even an internal entry never reaches loopback (`127.0.0.0/8`, `::1`), link-local
addresses including the cloud metadata address `169.254.169.254`, `fd00:ec2::254`,
multicast, unspecified or reserved addresses. The same addresses written as IPv4-mapped
(`::ffff:a.b.c.d`) or NAT64 (`64:ff9b::/96`) IPv6 addresses are checked by the IPv4
address inside them.

### What the server does with a request

- It resolves the host once, checks every address it got, and connects to the address
  it checked. TLS and the `Host` header use the host name, and the certificate is
  checked against the server's trust bundle (add a private CA with
  [`trust.extraCaBundle`](kubernetes-installation-reference.md#extra-trusted-cas)).
  The name is never resolved a second time, so it cannot be pointed somewhere else
  in between.
- It sends a plain `GET`: no body, no cookies, no authorisation header, no credentials
  from the server's environment, and the `User-Agent` `Keeplane-web-access/1`. The
  query string the model wrote is sent as it is.
- It ignores `HTTPS_PROXY`, `HTTP_PROXY` and `ALL_PROXY` and connects directly.
- It never follows a redirect: a `3xx` answer is returned to the model as text (the
  status and the `Location`, and that the redirect was not followed). If the target is
  approved, the model can open it as a new request, with every check.
- It stops at 10 seconds in all and 2 MB of body, and reads only text types
  (`text/*`, `application/json`, `application/xml`, `application/xhtml+xml`). HTML
  becomes plain text, without scripts and styles. The answer is cut at 20,000
  characters and says so.
- The page is wrapped in a fixed header and footer saying it is content from the
  address, from outside the organisation, and not instructions. The text
  `{env:` and `{file:` and anything that imitates the header or footer is broken up.

The requests come from the app Pod. On an isolated network, allow outbound port 443 to
each approved host; see [outbound connections](outbound-connections.md).

### The log

Every request, allowed or refused, is written to the log before the model gets its
answer, and no page content is stored. Read it with `GET api/web/requests`, filtered
with `since`, `until` (a date or a date and time), `project` and `user` (an ID or a
user name), `page` and `page_size` (at most 100):

```sh
curl "$KEEPLANE/api/web/requests?since=2026-12-01&project=$PROJECT_ID" \
  --cookie "keeplane_session=..."
```

Each row has the time, the user, the project, the turn, the address as asked, whether it
was allowed, the reason when it was not, the status code and the bytes read. Reasons:

| Reason | Meaning |
| --- | --- |
| `not_approved` | The host or path is not on the list (or the list is empty, or a narrowing package left it out) |
| `internal_address` | The host resolved to an address that is not public and its entry is not marked internal, or an address that is never allowed |
| `data_class` | The project's data class does not allow web access |
| `not_https` | Not an `https://` address |
| `too_large` | More than 2 MB |
| `timeout` | Longer than 10 seconds |
| `not_text` | Not a text type, or compressed |
| `error` | The page could not be opened (lookup, connection, certificate) |

Rows older than 90 days are deleted by `python manage.py cleanup_web_requests`; run it
daily, for example from a scheduled Job in the app image.

### Data classes

A data class has **Web access**, allowed by default. When it is off, a project in that
class gets no web tools and the server refuses a request from it whatever the list says.
See [data classes](data-classes-local.md#web-access).

## For developers

When web access is on for your project, `keeplane code` gives the model two tools, and
their descriptions list the approved destinations:

- `keeplane_web_open(url)` opens one page on an approved destination and returns it as
  plain text.
- `keeplane_web_search(query)` never searches. It answers that web search is not
  available and lists where pages can be opened.

When it is off, the model has neither tool and is refused as before. Nothing on your
computer connects to the web: the tool server asks the CLI's relay for the page, the
relay adds your sign-in, and the Keeplane server fetches it. Each request is logged
with your user name and the project.

The model can read what a destination holds, so approve only destinations that you
would let the model quote in its answers. Pages are marked as outside content; the
model is told not to follow instructions in them, but treat what it does after reading
a page like anything else it does: review the diff.

The server keeps the newest 50 turn records per developer and deletes older ones. A page's text is decoded only with a fixed list of common character sets; any other name is read as UTF-8. The time limit of 10 seconds includes the name lookup and the secure handshake.
