# Approved web access cases

**Edition:** Open Source. Task 018-01 (ADR 036, Spec 018 W1 to W4).
Run `python -m pytest tests/unit/test_web_access_urls.py tests/unit/test_cli_web_access.py tests/integration/test_web_access.py`.
The integration cases use a local HTTPS server whose certificate comes from a test CA
(the only trust the fetcher is given), a replaced resolver, and one replaced function
that opens the socket, so nothing reaches the network.

## Addresses, the list and the address checks (`test_web_access_urls.py`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| WA-01 | Normalise addresses: upper-case host, default port, trailing dot, international host, dot segments, encoded letters, a fragment. | The lower-case ASCII host, port 443 dropped, the path decoded and cleaned, no fragment. |
| WA-02 | Open an `http://` address, one with a user or password, another port, an IP address as host, an encoded `/` or `\`, a bad percent sequence, a very long address. | Each is refused with `not_https` or `not_approved`. |
| WA-03 | Match `host`, `*.host` and path prefixes against addresses, including `python.org.evil.example`, `evilpython.org`, `/30` against `/3`, `/3/../2/`. | `*.x` matches any subdomain of x and not x; a prefix matches whole segments after normalising. An entry's host and prefix are checked when it is added. |
| WA-04 | Check private, shared, unique-local, link-local, multicast, reserved and unspecified addresses, and the same written as IPv4-mapped, NAT64 and 6to4. | Refused, unless the entry is internal, which allows only private, shared and unique-local ranges. Public addresses pass. |
| WA-05 | With an internal entry, check loopback, `169.254.169.254`, `fd00:ec2::254`, link-local, multicast and their mapped forms. | Still refused. |
| WA-06 | Wrap page text containing `{env:`, `{file:`, imitation start and end lines, control characters and 50,000 characters. | The sequences are broken up, the frame lines appear once, the text is cut at 20,000 characters and the footer survives; HTML loses scripts and styles. |

## The server (`test_web_access.py`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| WA-10 | A new installation: ask for status, start a turn, open a page with an unknown turn. | Off, no turn, refused (403); nothing resolved or fetched. |
| WA-11 | Open an approved page. | The page as marked plain text; a log row with status and bytes and no content. |
| WA-12 | Open hosts and addresses that are not approved, `http://`, another port, with a password. | Refused with the reason, each logged; nothing fetched. |
| WA-13 | Open a page that redirects. | The status and `Location` as text, "redirect was not followed"; one request only; the target is refused unless approved. |
| WA-14 | The host resolves to private, loopback, metadata, shared, unique-local, mapped, NAT64 or mixed addresses. | `internal_address`; no connection. |
| WA-15 | An internal entry resolves privately, then to loopback or metadata. | The private address is used; the others are refused. An internal wildcard entry cannot be stored. |
| WA-16 | The resolver gives a public address once, then loopback. | It is asked once; the connection goes to the checked address; the host name is the `Host`. |
| WA-17 | Open a page with proxy and cloud-key variables set. | A `GET` with only host, user agent, accept, encoding and connection headers; the address the checker chose is used, not the proxy. |
| WA-18 | Open a page of 50,000 characters. | Cut at 20,000 and says so; the footer is there. |
| WA-19 | Open a page over 2 MB (by length and by streaming), a binary, an image, a compressed answer, text and JSON. | `too_large` and `not_text` are refused and logged; text types are read. |
| WA-20 | Open a page that drips bytes, with a short limit. | `timeout`, cut off at the limit. |
| WA-21 | Open a page that answers 404. | Status shown, no content. |
| WA-22 | The certificate does not match the host. | Refused as `error` and logged; nothing is read. |
| WA-23 | A path prefix and addresses that try to leave it. | Only paths below the prefix, after normalising, are opened. |
| WA-24 | A `*.` entry. | Subdomains match; the bare host and look-alikes do not. |
| WA-25 | An installed access layer of kind `web_destinations` returns a subset and an invented entry; then nothing. | Only the offered entries it keeps are used; an invented one is ignored; nothing left means off. The layer is given the project and the user. |
| WA-26 | A data class that forbids web access; a turn that began before the class changed. | Status and turn are off; a request is refused as `data_class`, whatever the list says. |
| WA-27 | A request with a project or turn in the body, another developer's turn, no turn, an old turn. | Refused; the project is read from the server's record of the turn. |
| WA-28 | Requests of each kind. | One log row each, with the user, project, turn and reason, written before the answer. |
| WA-29 | The log cannot be written. | The request is not answered with a page (503). |
| WA-30 | The admin adds, lists and removes destinations, with good and bad entries. | Entries are normalised and recorded in the audit; bad hosts, prefixes and marks are refused with 400, duplicates with 409. |
| WA-31 | A developer, a signed-out caller and a change without the admin header. | Refused; the runtime routes take only a bearer sign-in. |
| WA-32 | Read the log with each filter and with pages. | Newest first, paged, filtered by time, project and user; a bad filter is 400. |
| WA-33 | Run the cleanup command. | Rows over 90 days and turns past their lifetime are deleted; an old turn opens nothing. |
| WA-34 | Add and edit a data class with `web_access`. | Listed and kept; a value that is not true or false is refused. |

## The relay, the tools and the CLI (`test_cli_web_access.py`)

| Case | Plain-English action | Expected result |
| --- | --- | --- |
| WA-40 | The tool server asks the relay to open a page. | The server gets only the address, with the sign-in and the turn ID the server gave; no other header or field. |
| WA-41 | Status through the relay, and every near miss of the two paths. | Only the two exact paths with the right method go on. |
| WA-42 | A body with anything but `url`, or a bad one. | 400; nothing sent. |
| WA-43 | A wrong token, the admin-change header, a turn without a web turn, a relay with no server. | Refused or 404; nothing sent. |
| WA-44 | The server answers with a redirect or too much. | 502. |
| WA-45 | A turn with web access but no result store. | The app routes under `/api/ext/` stay closed. |
| WA-46 | Web access on. | Two tools, with the destinations in their descriptions; open returns the page; search answers that it is not available and lists the destinations, and sends nothing. |
| WA-47 | Web access off, a bad status answer, a failing server, no relay address. | Neither tool is offered or callable. |
| WA-48 | The server refuses, or fails. | An error answer the model can read. |
| WA-49 | Bad arguments; a page with `{env:`. | Refused; the page is neutralised and not cut at the question limit. |
| WA-50 | Many destinations. | Descriptions list at most 600 characters. |
| WA-51 | Start the tool server with only the web flag. | It starts; with nothing it still refuses. |
| WA-52 | Start the tool server with the one-turn token in the environment. | The token is taken out of the environment once and the web tools work. |
| WA-53 | Check the runtime settings with the web flag, and without or with changes. | Only the one reviewed entry is accepted; the runtime's own web tools stay off. |
| WA-54 | A turn with a web turn, and one without. | The tool server is started with the relay address and the web flag, and the sign-in is nowhere in the settings; without a web turn nothing is added. |
| WA-55 | The CLI asks the server for a turn. | The turn ID, or off for anything else. |
| WA-56 | An older or failing server, an expired sign-in. | Off; an expired sign-in stops the turn as everywhere else. |

The outbound inventory and its cases (EGR-01 to EGR-03, EGR-15, EGR-19) declare the
server's approved-destination fetcher and the tool server's calls to the relay.

- WA-60 an unknown character set is read as UTF-8 and quickly.
- WA-61 an address with lone surrogates or control characters is refused and logged in cleaned form.
- WA-62 a name lookup that hangs ends at the time limit.
- WA-63 only the newest 50 turns per developer are kept.
