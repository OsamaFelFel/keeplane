# Outbound connections

Keeplane needs nothing from the internet to run. This page lists every
connection the Keeplane server opens, and when, so that an installation on an
isolated network can open exactly those destinations and nothing else. It
covers the app, its install Jobs and the model enroller, and, in
[Developers' computers](#developers-computers), the Keeplane CLI and the coding
runtime it starts. The web UI in the browser loads everything from Keeplane
itself.

There is no telemetry, no update check, no licence check, no hosted font or
CDN, and no outside control plane. The optional personal-data detector loads
its language model from the image and never downloads a model or a list.

```mermaid
flowchart LR
  subgraph cluster["Your network"]
    app["App<br/>(each copy)"]
    jobs["Install Jobs<br/>migration, preflight"]
    subgraph copy["Each managed gateway copy (Pod)"]
      enroller["Model enroller"]
      gw["Gateway<br/>4000, admin 15000"]
    end
    db[("PostgreSQL")]
    runner["Local model runners"]
    supplied["Customer-run gateway<br/>(existing mode)"]
    dns["Cluster DNS"]
  end
  provider["Model providers<br/>(only those you set up)"]
  app -- "model calls, management" --> gw
  app -- "existing mode" --> supplied
  app --> db
  app -- "Personal models: key checks, probes" --> provider
  app -- "discovery, when an admin adds one" --> runner
  jobs --> db
  jobs -- "preflight" --> supplied
  enroller -- "loopback only" --> gw
  enroller --> db
  gw -- "registered models" --> provider
  gw -- "registered models" --> runner
  app & jobs & enroller -.-> dns
```

## What each part connects to

| From | To | When | Chart setting with `networkPolicy.egressEnabled` |
| --- | --- | --- | --- |
| App | Cluster DNS | To find any name below | `networkPolicy.dns` |
| App | PostgreSQL | Every request that reads or writes accounts, settings, approvals or Audit (PostgreSQL mode) | `egress.postgres` |
| App | The managed gateway Service and each copy on TCP 4000 | Every model call, model change and copy read-back; `/health` and the admin status page | Allowed by the app egress policy in managed mode |
| App | A customer-run gateway (`gateway.url` and every `gateway.copyUrls`) | The same calls, in existing mode | `egress.suppliedGateway` |
| App | The provider address of a Personal model an admin set up | When an admin sets the model up (a probe without any key) and when a developer saves or rechecks their own key for it | `egress.modelEndpoints` |
| App | The address of a connection that has the usage reading turned on | Only when a reading is asked for: by an admin, or by a developer's run when the setting says it is shown to runs | `egress.modelEndpoints` |
| App | Approved web destinations, from the server: a page a developer's coding turn asked to open on a host an admin approved | Only when an admin adds a destination in [web access](web-access.md); the list is empty, and nothing is contacted, on a new installation. Each request goes to one checked address, on port 443 only | Not in the chart: add a rule of your own for each approved host (TCP 443) |
| App | A runner listed in `app.runnerUrls` | Only when an admin lists a runner's models or adds a runner model | `egress.runners` |
| Migration Job | PostgreSQL | Before install and upgrade | `egress.postgres` |
| Preflight Job (existing mode) | The customer-run gateway | Before install and upgrade | `egress.suppliedGateway` |
| Model enroller | Its own gateway copy at `127.0.0.1:4000` and the copy's admin port `127.0.0.1:15000` | Every few seconds; both stay inside the copy's Pod | None needed: loopback |
| Model enroller | PostgreSQL (read-only approvals and its own guard-status row) | Every few seconds | `egress.postgres`, added to the gateway egress policy |
| App | Its own plain port at `127.0.0.1:3000` | A managed gateway: when an admin reads the gateway connection, to show whether the port is closed to the gateway; it sends no credential and stays on the machine or inside the Pod. With [request records](certificate-operations.md#request-records) on, which nothing in this release turns on, also every 30 seconds | None needed: loopback |
| App | Its own TLS server at `127.0.0.1:3443` | Only with [the app's TLS listener](certificate-operations.md#the-apps-tls-listener) on: each readiness check, and when an admin reads the gateway connection; it stays on the machine or inside the Pod. With request records on, also every 30 seconds | None needed: loopback |
| `check_credentials` (run in an app Pod) | The database server and an `https` gateway address | When you run it: it reads the certificate each one presents | Same as the app |

Which Pod makes the web requests: the app Pod, as each copy of the app answers
the request it receives. A network policy that closes the app's egress must allow
TCP 443 to the addresses of the approved web destinations. The chart's egress
settings take addresses (CIDRs) or selectors, not host names, and has no separate
setting for these, so add your own NetworkPolicy for the app Pods (the chart's
`egress.modelEndpoints` also feeds the gateway's policy, so it is not the place for
them). The app checks each request again before it is made, whatever the network
allows.

The managed gateway copies themselves connect to the registered model
providers and runners (`egress.modelEndpoints`), the gateway database in
database mode (`egress.gatewayDatabase`) and, with the model enroller, the app
on TCP 3000, or on 3443 once
[its calls are moved to TLS](certificate-operations.md#kubernetes). See [network policies](kubernetes-installation-reference.md#network-policies)
for the policies that enforce all of this.

A provider address comes only from a model an admin set up. A definition
without its own address uses the provider's public address,
`https://api.openai.com/v1` or `https://api.anthropic.com/v1`; give a
`baseUrl` to keep that call inside your network. The address must be HTTPS;
if its certificate comes from a private CA, add that CA with
[`trust.extraCaBundle`](kubernetes-installation-reference.md#extra-trusted-cas).

## The outbound point

One package of the server, `common/outbound/`, is the only code that opens a
connection to an outside address or to an approved web destination: a
developer's key check, the Personal provider probe, a connection's usage
reading, an approved web page, a local runner and the Docker preview's demo
checks. Calls to the gateway and the database are made by the code that owns
them.

How a call gets out is one setting of the app, `KEEPLANE_OUTBOUND`. The only
value is `direct`, the default: the server connects to the destination itself,
as the table above says, except where [Proxies](#proxies) below says
otherwise. Any other value stops the server when it starts.

## Proxies

Keeplane uses an HTTP proxy only where noted:

- A web page opened for a coding turn (see [web access](web-access.md)) is
  fetched directly: the app ignores `HTTPS_PROXY`, `HTTP_PROXY` and `ALL_PROXY`
  for it, never follows a redirect, and connects only to the address it checked.
  Where all outbound traffic must pass a proxy, leave the approved list empty.
- The provider-key check, the Personal provider probe, a connection's usage reading and the read of a gateway
  copy's applied configuration never use a proxy, and never follow a redirect.
  On an isolated network the app must reach those providers directly, so list
  them in `egress.modelEndpoints` even when the gateway copies reach them
  through a proxy.
- Calls to the gateway and runner discovery use `HTTP_PROXY`, `HTTPS_PROXY`
  and `NO_PROXY` if they are set in the app's environment when it starts. The
  chart sets none of these three. If you add one, put your gateway and runner hosts
  in `NO_PROXY`.

## The Docker preview

The Docker preview on a developer's computer also checks its fixed demo
runner (`qwen:8080`) and guarded test provider (`guarded-provider:18081`)
inside its own Docker network. Its first start downloads images, packages and
the demo model; see [Run locally](local-preview.md).

## Install and build

Images are built, and source archives for the licence notices are collected,
before installation. Those steps download pinned packages and sources and are
never run by a running installation. Pulling images is the only install-time
need: copy the pinned images, by digest, into a registry inside your network
before you close any temporary registry access, and point your nodes at it
(see [Use an internal registry](kubernetes-installation-reference.md#use-an-internal-registry)).
After that, restarting pods or nodes needs no outside registry, and a new
node pulls from the internal one. Keeplane itself never contacts a registry.

## Developers' computers

On an isolated network a developer's computer needs to reach only two
addresses: the Keeplane server they sign in to and the gateway URL they code
through. The CLI has no address of its own and installs nothing at runtime.

```mermaid
flowchart LR
  subgraph laptop["Developer's computer"]
    cli["keeplane CLI"]
    callback["One-time sign-in listener<br/>127.0.0.1"]
    browser["Browser"]
    runtime["Coding runtime<br/>(started by keeplane code)"]
    relay["Usage relay for one turn<br/>127.0.0.1"]
  end
  server["Keeplane server<br/>(--server)"]
  gateway["Gateway<br/>(saved at sign-in, or --gateway)"]
  cli -- "sign-in, account, models, keys, sign-out" --> server
  cli -- "opens the sign-in page" --> browser
  browser --> server
  browser -- "redirect back" --> callback
  cli -- "starts" --> runtime
  runtime -- "model calls; a result store's calls, when one is installed" --> relay
  relay -- "the calls, with your sign-in" --> gateway
  relay -- "a result store's calls, when installed" --> server
  relay -- "page requests, when web access is on" --> server
```

| From | To | When |
| --- | --- | --- |
| CLI | The Keeplane server given to `keeplane login --server` | Sign-in, refresh, `whoami`, project registration, `models`, `keys`, the checks before a coding turn, usage reports and `keeplane usage`, the benchmark's price and usage-reading calls, and sign-out |
| CLI | Its own one-time listener on `127.0.0.1` | Browser sign-in only: the server's sign-in page sends the browser back to it. Nothing outside the computer connects to it |
| Browser | The Keeplane server's sign-in page | Browser sign-in; `keeplane login --device` shows a code to use in any browser instead |
| CLI | The gateway address the server gave at sign-in, or the one given to `keeplane code --gateway` | Only when Keeplane says it can't choose a model (503) before a coding turn: the CLI opens a connection and closes it at once, sending nothing, to tell whether the gateway can be reached |
| Coding runtime | The CLI's usage relay on `127.0.0.1`, a port picked for each turn | Each model call in a coding turn |
| `keeplane knowledge build` | The gateway address the server gave at sign-in, or the one given to `--gateway` | Usually one chat request whose answer is at most 800 tokens, for the overview. It asks again when the answer is an error, has no text or can't be used, each time for up to 800, 3,200 or 12,800 tokens. All the requests of one build together ask for at most 16,800 output tokens. They go with your sign-in and the repo's project, as a coding turn sends them. It reads only files Git has committed (it runs `git ls-tree` and `git cat-file` with every network transport switched off, so it never fetches) and reports its token counts like a coding turn. `--dry-run` sends nothing |
| The fact index (`keeplane knowledge build` builds it) | Nothing | Reads files and history from Git's objects at one commit (`git ls-tree`, `git cat-file`, `git log`, with every network transport switched off, the user's and system's Git configuration off and no lazy fetch), so a partial clone's missing files stay missing. Writes only inside the Git folder (or `--index`). No model and no connection |
| `keeplane knowledge serve` | Nothing | It answers on standard input and output only, reads the index's files and opens no network connection, except the calls of an installed result store to the turn's relay (see the next rows). With trimming or the tool-result cache on (the cache is on by default for `keeplane code`) it also reads files inside the repo's working tree (never ignored ones when searching) and the tool-result cache folder, and runs `git` to read the HEAD commit and the working tree's changes (no network). When a knowledge base exists, `keeplane code` also runs `git rev-parse` (no network) to find the clone's Git folder and its commit |
| Usage relay (in the CLI) | The gateway address the server gave at sign-in, or the one given to `keeplane code --gateway` | Each model call in a coding turn, sent on with the turn's grant in place of the runtime's one-turn token. When the server says the project's data class allows [provider prompt caching](data-classes-local.md#provider-prompt-caching), the relay also adds cache breakpoints to chat requests (Anthropic models only). For a self-hosted OpenAI-compatible model it adds one header, `x-keeplane-session`, a hash of a random id for the turn, with no user data. With trimming on (the default; by provider, so with a provider cache in use only near the model's limit), the relay also replaces old tool output in chat requests with a short reference line and saves the full text in the tool-result cache on this computer ([details](cli-usage.md#old-tool-output-and-kept-tool-results)). The relay reads only the token counts and the provider's charge in each answer, for [usage](cli-usage.md). In a CI job that turned on [stored answers](cli-caching.md), it also keeps each successful answer in the folder named by `KEEPLANE_ANSWER_STORE` and replays it for an exact repeat; that folder is never sent anywhere. Nothing outside the computer connects to it; another local user can reach its port during a turn, but a request without that turn's token is refused (403) and never sent on |
| The tool server (started by the coding runtime), for web access | The CLI's usage relay on `127.0.0.1`, under `/keeplane-server/web` | Only when the server says [web access](web-access.md) is on for the project (an admin approved a destination, the project's data class allows it). `keeplane_web_open` sends a page address and nothing else to the relay with the turn's one-turn token; the relay adds your sign-in and the turn's ID and calls `/api/runtime/web/open` on the server (20 seconds, at most 512 KiB back, no redirect followed). The tool server and your computer never connect to the web: the server does, to the approved destination only. The runtime's own web tools stay off |
| The tool server (started by the coding runtime) | The CLI's usage relay on `127.0.0.1`, the same address as the runtime's, under `/keeplane-server` | Only when a result store is installed (a package that adds one through the `keeplane.result_stores` extension point) and the tool server runs. It carries the store's calls to the installed server app's routes under `/api/ext/`, with the turn's one-turn token. Nothing else leaves the computer from this path |
| Usage relay (in the CLI), for those calls | The Keeplane server of the profile in use (`--profile` included) | The same calls, GET and POST under `/api/ext/` only, with the developer's sign-in added by the relay (the tool server never holds it). No redirect is followed, only `Content-Type` and the body are returned (at most 10 MiB), a call has 5 seconds in all, and a request that carries the admin-change header is refused. See [adding a result store](cli-coding.md#adding-a-result-store-from-an-installed-package) |

The CLI never uses a proxy from the developer's shell and never follows a
redirect, so its requests and credentials go only to the server it was given.

When `keeplane code` starts the coding runtime (OpenCode V2 2.2.6), it turns
off everything the runtime would otherwise reach on its own:

- `OPENCODE_DISABLE_MODELS_FETCH=1`: no download of the hosted model catalogue
  from `models.opencode.ai`. The only model is the one Keeplane approved.
- `OPENCODE_DISABLE_AUTOUPDATE=1`, and an update policy of `disable` in the
  runtime's settings: no update check and no self-upgrade.
- `OPENCODE_CONFIG_PROJECT_DISABLE=1`: settings in the repository are not read,
  so a repository cannot add a model provider, an MCP server or a plugin to
  install.
- The runtime gets a fresh, empty settings folder and only `PATH`, the language
  and the TLS certificate settings from the developer's shell. A proxy,
  provider keys and other runtime settings in the shell are not passed on.
- Keeplane does not run beside machine-wide OpenCode settings, because they
  would override its own: where there are any, `keeplane code` starts nothing
  and sends nothing ([what to remove](cli-coding.md#the-coding-runtime)).
- Its only provider is the Keeplane gateway, reached through the CLI's usage
  relay on `127.0.0.1` and a provider built into the runtime, so no package is
  downloaded. The settings check refuses any provider address but that relay. A provider policy removes every other
  provider the runtime knows. Sharing is off. Keeplane's instruction plugin is
  a local folder with no dependencies.
- No provider sign-in. The runtime's built-in provider plugins are turned off
  (`-opencode.provider.*`): they would offer ChatGPT, OpenAI, GitHub Copilot,
  GitLab and other sign-ins (each with its own OAuth listener and sign-in
  service), look for local model runners on loopback ports, and install
  packages for other providers. Cloud models are reached only with API keys
  held by Keeplane, through the gateway.

- No web search and no web fetch. The runtime has built-in tools that search
  the web through hosted services (some work without any key) and fetch any
  page the model names. `keeplane code` turns off both tools and every hosted
  search provider, so a turn never sends its content to a service no admin
  set up, even when the developer's shell holds a search provider key. A
  Keeplane coding turn cannot look things up on the web by itself. When an admin
  [approves web destinations](web-access.md), Keeplane's own tool can open pages on
  those destinations only, through the server, which checks and logs each request.

## How this is checked

The [outbound connection cases](../../tests/unit/outbound-connection-cases.md)
fail the backend checks when server or CLI code gains a connection, an address
or a dependency that is not declared here, when `keeplane code` stops turning
off one of the runtime's own connections, and run an admin journey, each call
site and a developer's signed-in CLI journey against local test endpoints with
every other connection refused.

The [isolated-network cases](../../tests/e2e/kubernetes-isolated-cases.md)
check a whole Kubernetes install the same way on every revision: a kind
cluster whose only outside connection is one model provider, with the chart's
network policies on. Outside name lookups are closed too: neither the node nor
any pod can resolve a public name such as `registry.k8s.io`, while names inside
the cluster still resolve. The web UI opens through the ingress, an admin adds and
asks a model on that provider and a model inside the cluster, and calls from
the app and gateway pods to any other address fail. On the PostgreSQL install
beside it, a developer's CLI outside the cluster signs in through the browser
and device flows and calls a protected model through the public address, and
the app, the gateway copies and their model enrollers reach only the provider
and their databases (ISO-13 to ISO-20). The node pulls every image
from a registry inside that network, and still starts Keeplane after every
image it pulled is removed from it.
