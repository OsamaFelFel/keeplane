# Release notes and versions

## Version policy

Keeplane uses semantic versions, `X.Y.Z`. The command-line tool (the
`keeplane-cli` wheel), the app image and the Helm chart share one version and
are published together from one commit.

- **Before 1.0**, a minor version (`0.1` to `0.2`) may change settings, chart
  values, HTTP paths or the database. Each release says so below. A patch
  version (`0.1.0` to `0.1.1`) fixes problems and keeps settings and values.
- **From 1.0**, a minor version adds without breaking and only a major version
  may break.
- A release is a Git tag `vX.Y.Z` and a GitHub release with the wheel, the
  packaged chart, the stamped [component manifest](../architecture/component-manifest.md)
  and the licence notices. The image is
  `ghcr.io/osamafelfel/keeplane-server` and the chart
  `oci://ghcr.io/osamafelfel/charts/keeplane`, both at that version, with the
  image referenced by digest in the chart's default values.
- A release is made only by the release workflow, started by hand on `main`.
  It refuses a version that the wheel, the chart and the manifest do not all
  state, or a tag that exists. A published version is never replaced.
- **Owner step after the first release (once; done for these two packages).** GitHub creates the two
  packages private. In GitHub Packages, set `keeplane-server` and
  `charts/keeplane` to public, then check as an anonymous user (no login):
  `helm pull oci://ghcr.io/osamafelfel/charts/keeplane --version X.Y.Z` and
  `crane digest ghcr.io/osamafelfel/keeplane-server:X.Y.Z`. Both must succeed;
  an install following the guide needs them public. Later versions of the same
  packages are public too. Check it after each release with the two commands
  above.
- If a release run stops after it pushed the image or the chart but before the
  GitHub release exists, nothing is half-trusted: the run's second job pushes
  only what the first job tested, and it asks the registry first. Open the
  failed run and choose **Re-run failed jobs**. The job skips an image or chart
  version whose content is exactly the tested one and pushes the rest. A
  registry answer that is neither "found" nor "not found" (for example a
  network or permission error) stops the job; run it again. A first publish can
  stop with `DENIED` on a package that does not exist yet; the job treats that
  as absent only when a follow-up tag list of the package says it is unknown.
  If it still stops with DENIED, the token cannot write the package (for
  example the package is linked to another repository): in GitHub Packages,
  open the package settings, give this repository write access, and re-run. If a version
  exists in the registry with different content (for example after starting a
  new run instead of re-running the old one), the job refuses and the
  repository owner must delete that package version in GitHub Packages before
  the workflow is run again with the same version.
- An upgrade is tested from the previous published release to the new one, and
  back, with protected calls answering, before a release is published. Back is
  `helm rollback`; where the gateway's version changed, it is `helm rollback`
  and a restore of the gateway's database from a dump taken before the upgrade,
  so `helm rollback` alone is not what is tested then. See
  [upgrade and roll back](kubernetes-installation-reference.md#upgrade-and-roll-back).

## Not yet released

- `keeplane benchmark` reports a task that Keeplane refuses because the model is
  not set up for use as
  [not run for that reason](benchmark.md#when-the-provider-refuses-a-task), and
  stops only that model.

## 0.2.1

A patch release on the 0.2 line. Settings and chart values are kept: none was
added, removed or renamed. No HTTP path and no database table changes, and the
managed gateway stays at agentgateway 1.8.1.

**Every developer who uses `keeplane code` installs OpenCode V2 2.2.6 with this
CLI.** We recommend this upgrade to everyone who uses it.

### Upgrade from 0.2.0

1. Keep your own values file and [back up](backup-and-restore.md), as before any
   upgrade.
2. If you mirror images, copy the new app image by digest and set `app.image` to
   your copy
   ([copy the images](kubernetes-installation-reference.md#copy-the-images-into-a-private-registry)).
   The gateway image is the one 0.2.0 uses.
3. Run `helm upgrade` with the new chart and its app image together, with `-f`
   your values file and `--wait`, not with `--reuse-values`
   ([upgrade and roll back](kubernetes-installation-reference.md#upgrade-and-roll-back)).
   With the model enroller or an extra CA bundle, each gateway copy restarts. With
   the enroller, check that every [gateway copy](gateway-copies.md) is confirmed
   before you tell developers the upgrade is done.
4. On each developer's computer, replace the [CLI wheel](cli-install.md) and
   OpenCode at the same time. If your Keeplane settings file names a `"runtime"`,
   point it to 2.2.6. If the computer has machine-wide OpenCode settings, whoever
   manages it removes them first
   ([the coding runtime](cli-coding.md#the-coding-runtime)).
5. [Docker preview](local-preview.md): run `python3 deploy/local/up.py`.

Going back to 0.2.0 is `helm rollback`: no database needs a restore. On the
Docker preview, let the wait after a model change end first (about 3 minutes and
16 seconds). A developer who goes back to the 0.2.0 CLI also puts back the
OpenCode version it names.

Coming from 0.1.2 or earlier, follow [how to upgrade](#how-to-upgrade) under
0.2.0 with this release's chart and app image, and step 4 above.

### What changed

- **Other models stay usable while a model change waits.** With the managed
  gateway and the model enroller, after a model is removed or edited the other
  protected models are answered again within a few seconds. The changed model
  still waits about 3 minutes 16 seconds, and so does a model added during that
  time. Requests to it are refused meanwhile, with HTTP 403 once the other models
  are answered again.
- **`keeplane code` says what to do when a model stops being set up mid-task.**
  It says an admin may have just changed or removed the model, to wait and try
  again, and lists the other allowed models.
- **`keeplane code` runs OpenCode V2 2.2.6** and refuses any other version.
  It holds the fix for [GHSA-6rrh-crf8-pfvx](https://github.com/anomalyco/opencode/security/advisories/GHSA-6rrh-crf8-pfvx).
- **`keeplane code` starts nothing on a computer with machine-wide OpenCode
  settings**, because they would override Keeplane's own. The message names the
  path ([which paths](cli-coding.md#the-coding-runtime)).
- **`keeplane benchmark` reports a task that never reached the model as
  [not run](benchmark.md#when-a-task-never-reaches-the-model)**, with the reason,
  and leaves it out of the pass rate. The command exits with 2 when no task ran.
- **The app image has the Alpine packages served on the day it was built.** If
  you build the image yourself, the build needs to reach Alpine's package
  repository.
- **The release checks its package record.** A release stops before anything is
  published when the record of Alpine build recipes in its notices does not match
  the packages in the app image it built.
- **A released version can be tried in GitHub Codespaces**, opened in the browser:
  [test a release in GitHub Codespaces](codespaces.md). It is for testing only.

## 0.2.0

Version 0.2.0 is a minor version: it adds chart values, changes some defaults,
adds HTTP paths and changes the database. No chart value was removed or renamed.
The managed gateway moves from agentgateway 1.6.0 to 1.8.1. Read
[how to upgrade](#how-to-upgrade) before you start.

### How to upgrade

In this order.

1. Read these notes and keep your own values file.
2. [Back up the app database](backup-and-restore.md), and
   [dump the gateway's database](kubernetes-installation-reference.md#going-back-to-012).
   Going back needs that dump.
3. Check before you start:
   - with the model enroller, the account that upgrades has `get` on
     `networkpolicies` ([before an upgrade](gateway-recovery.md#before-an-upgrade)),
     every `http://` model address is in `app.runnerUrls`, and no model address
     uses port 3443 ([the admin limit and recovery](gateway-recovery.md));
   - if you mirror images, the new gateway image is in your registry by digest and
     your value names it
     ([release images](kubernetes-installation-reference.md#copy-the-images-into-a-private-registry));
   - without the model enroller, look for an access log setting stored in the
     gateway's database
     ([before an upgrade without the model enroller](gateway-configuration.md#before-an-upgrade-without-the-model-enroller)).
4. `helm upgrade` with the new chart and its app image together, with `-f` your
   values file and `--wait`. Do not use `--reuse-values`: it can bring back old
   chart defaults
   ([preserve settings when upgrading Helm](kubernetes-local.md#preserve-settings-when-upgrading-helm)).
   Model calls are refused for about half a minute.
5. Wait until every gateway copy runs the new version and is confirmed
   ([upgrade and roll back](kubernetes-installation-reference.md#upgrade-and-roll-back),
   [gateway copies](gateway-copies.md)). Replace no gateway key before that.
6. **After the upgrade, change the gateway database's password.** This is for the managed gateway on Kubernetes with PostgreSQL. Do it once every gateway copy runs the new version, and also change it wherever else the same database role is used: see [gateway database password](gateway-database-secret.md).
7. Optional, afterwards: TLS from the gateway to the app, in
   [its own two upgrades](certificate-operations.md#turn-it-on-in-two-upgrades).
8. Replace the [CLI wheel](cli-install.md) on developer machines.
9. [Docker preview](local-preview.md): run `python3 deploy/local/up.py`.

### Changed settings, values, paths and database

**New chart values.** `gatewayLink.certificateSecret`, `gatewayLink.ca`,
`gatewayLink.gatewayCalls` and `gatewayLink.closePlainPort`, all off unless set,
and `gateway.storeCheck.enabled`, on by default. `values.schema.json` checks
them; an unknown key under `gatewayLink` or `gateway.storeCheck` is refused.

**Changed chart defaults.**

- `agentgateway-standalone.image`: a new digest.
- `gateway.expectedVersion`: `1.6.0` to `1.8.1`. An install with
  `gateway.mode=existing` that relied on the default is stopped by the
  pre-upgrade check unless its gateway is 1.8.1 or it sets its own value. No
  customer-run gateway version is supported yet.
- Three settings of the managed gateway's file, which the chart did not set
  before ([what the gateway logs and keeps](gateway-configuration.md#what-the-gateway-logs-and-keeps)):

| Value under `agentgateway-standalone.config` | Before | Now |
| --- | --- | --- |
| `frontendPolicies.accessLog.remove` | not set | `[error]` |
| `config.logging.level` | not set | `info,agent_llm=error` |
| `config.logging.database.enabled` | not set | `false` |

**App settings (environment).** None was removed or renamed. New:
`KEEPLANE_OUTBOUND`, where `direct` is the default and the only value and any
other stops the start ([outbound connections](outbound-connections.md)), and the
`KEEPLANE_APP_TLS` names of the TLS link, which the chart sets
([certificate operations](certificate-operations.md#the-apps-tls-listener)).

**Docker preview.** `PREVIEW_RUNNER_URLS` and `PROVIDER_KEY_DIR` moved from
`compose.yaml` and `deploy/local/runtime.yaml` to the new file
`deploy/local/gateway-limit.env`. If you edited them in the old place, make the
change in the new file, then run `up.py`.

**HTTP paths.** None was removed. New: `api/connections` and
`api/connections/<id>`, `api/gateway-copies`, `api/gateway-link`,
`api/usage/reading`, `api/cost`, `api/cost/reports`, `api/web/destinations` and
`api/web/destinations/<id>`, `api/web/requests`, `api/runtime/web/status`,
`api/runtime/web/turn`, `api/runtime/web/open`, `api/runtime/model-price` and
`api/runtime/usage/reading`; and the pages `cost` and `web-access`.

**Database.** The migration Job applies: data classes 0005, model registry 0012
to 0014, usage 0007 to 0009, request records 0001, web access 0001, and model
pairs 0001 and 0002, which make and remove again a table no release had. The
gateway's own database is changed by the new gateway.

### New

- [Provider connections](model-add-local.md#provider-connections), and a price
  per model.
- [Web access](web-access.md) to destinations an admin approved. An empty list
  means off. A data class allows it by default.
- [`keeplane benchmark`](benchmark.md). It spends real money: a run's limit is
  $2 unless you set another, at most $20.
- The [Cost screen](cost-screen.md) and
  [uploaded provider reports](cost-sources.md#uploading-a-cost-report).
- [`keeplane usage`](cli-usage.md) shows an Estimate beside the Confirmed figure.
- New options of the [knowledge backtest](knowledge-backtest.md):
  `--max-case-usd`, `--key-reading`, `--key-start`, `--start-before-build` and
  `--unfinished`.
- The extension point
  [`keeplane.access_layers`](server-extensions.md#access-layers).
- A receiver for request records is built, but nothing turns it on
  ([request records](certificate-operations.md#request-records)).

### Gateway, upgrades and going back

- **Keeplane sets what the gateway logs.** On the Docker preview and on every
  gateway the chart installs it sets the access log's fields and the log level,
  and turns the gateway's request database off. The gateway's own log page stays
  empty. Rows already in the request database stay until you remove them: see
  [what the gateway logs and keeps](gateway-configuration.md#what-the-gateway-logs-and-keeps).
  - On the preview and on Kubernetes with the model enroller it takes a new
    trusted base and enrolment: `up.py` on the preview, `helm upgrade` with the
    chart and app image together. On the preview, set up the built-in
    `local-fixture` model again if you use it. A gateway configuration that sets
    the access log, the log level or the request database otherwise stops the
    upgrade until that setting is removed.
  - On Kubernetes without the enroller, a value of your own replaces Keeplane's.
    Upgrade with your own values file, not with `--reuse-values`. Before the
    upgrade, look for an access log setting stored in the gateway's database:
    [before an upgrade without the model enroller](gateway-configuration.md#before-an-upgrade-without-the-model-enroller).
- **No model address may use port 3443.** The protected gateway refuses a model
  on that port on any host, over `https` and a listed `http` address alike; the
  port is kept for the TLS port of Keeplane's app. An outside provider on port
  3443 can no longer be added. A model already stored on it stops the upgrade
  until it is moved. The check before an upgrade also reads the listed runner
  addresses: one on this port, on a gateway port or on loopback stops the
  upgrade, even with nothing stored. An existing install takes this with the same new trusted base and enrolment as the admin limit below. A
  customer-run gateway needs nothing. See
  [the admin limit and recovery](gateway-recovery.md).
- **The protected gateway limits what its admin key may write.** Its admin
  interface now accepts reads, models in the shape Keeplane writes and model
  removal; its own web page can no longer change other settings. An `http://`
  model address must be on the install's list (`app.runnerUrls` on Kubernetes,
  `deploy/local/gateway-limit.env` in the preview). An existing install needs a
  new trusted base, a gateway restart and a new enrolment; a check of the stored
  rows runs first and stops the upgrade if one would not be accepted. Until then
  nothing new is enrolled and **Models and routing** says to finish the upgrade.
  A customer-run gateway needs nothing. See
  [the admin limit and recovery](gateway-recovery.md).

  On Kubernetes with the enroller, the check is a `pre-upgrade` Job. In a
  cluster, the project's own tests run a check that stops an upgrade, recovery
  by the recovery guide's PostgreSQL steps, and an upgrade from a release
  without the limit with two gateway copies. They also replace both
  gateway keys with the configuration guide's steps. During that upgrade from before the limit, model calls
  went unanswered for about half a minute. While the gateway cannot be reached,
  `helm upgrade` fails until the recovery guide is followed, and a stored `http://` address
  that is not in `app.runnerUrls` stops an upgrade. With the NetworkPolicy
  switches on, the check has two policies of its own while it runs; see
  [before an upgrade](gateway-recovery.md#before-an-upgrade).
- **The store check's network rules are removed after the check.** Before, they
  stayed, and turning the chart's network rules off then left the gateway closed
  to model calls. The next `helm upgrade` removes what an earlier chart left. With
  the enroller on, the chart now asks the cluster about these rules, so the
  account that upgrades needs `get` on `networkpolicies`; see
  [before an upgrade](gateway-recovery.md#before-an-upgrade) for when to do it
  yourself.
- **An upgrade can repair a gateway that is not answering.** The check of the
  stored rows needs a gateway that answers, so it also stopped the upgrade that
  would have corrected a wrong setting. The new chart value
  `gateway.storeCheck.enabled` (default `true`) can be set to `false` for that
  one upgrade, and the check's failure message now says so. On the Docker
  preview, remove the gateway container and run `up.py` again. See
  [a gateway that is not answering for another reason](gateway-recovery.md#a-gateway-that-is-not-answering-for-another-reason).
- **Going back to 0.1.2 is not a plain rollback.** With the managed gateway, its
  database changes on the upgrade and the 0.1.2 gateway does not start on it, so
  `helm rollback` alone, or the 0.1.2 `up.py`, leaves protected calls refused.
  Upgrade forward again, or dump the gateway's database before the upgrade and
  restore it with the rollback. See
  [going back to 0.1.2](kubernetes-installation-reference.md#going-back-to-012)
  and [the preview guide](local-preview.md#going-back-to-012). On Kubernetes, an
  install that started on this version has no such dump:
  [what works then](kubernetes-installation-reference.md#if-the-install-started-on-this-version)
  loses what the gateway stored.
- **A plain restart of the managed gateway keeps protected models serving.**
  Before, the check saw the restarted gateway as changed and refused requests
  until the model was enrolled again. An existing install needs a new trusted
  base, a gateway restart and a new enrolment, and model requests are refused
  meanwhile: in the Docker preview run `python3 deploy/local/up.py`; on
  Kubernetes see
  [upgrade and roll back](kubernetes-installation-reference.md#upgrade-and-roll-back).
  A customer-run gateway needs nothing.
- **A model change is confirmed from what each gateway copy has loaded.** With
  the managed gateway and its protected runtime, Keeplane no longer reports an
  add, change or removal as done while a copy has not loaded it: the message
  names the copy, and a saved change it can't yet show says "saved, not yet
  confirmed". That notice is normal for a few minutes after another model was
  changed or removed. A customer-run gateway is unchanged. See
  [what each copy has loaded](../architecture/model-registration.md#what-each-copy-has-loaded).
- **The Docker preview's model enroller comes back after a gateway restart.** It
  kept the network the gateway had before and enrolled nothing afterwards. It now
  exits after about half a minute without the gateway and Docker starts it again.
  A gateway kept stopped longer leaves it stopped: restart the enroller, or
  [requests to every protected model are refused](guarded-runtime.md) once a
  model is added, changed or removed.
- **The model enroller keeps its gateway copy in step.** A copy that had not
  loaded a model change could go on running with the models it had. The enroller now has it load them again, without a restart, and
  connects to Keeplane's database again by itself after the connection is lost.
  See [a copy that falls behind](kubernetes-installation-reference.md#model-enroller).
  A customer-run gateway has no enroller and is unchanged.

### The connection to the gateway, and what admins see

- **On Kubernetes the managed gateway can call Keeplane over TLS.** New values
  `gatewayLink.certificateSecret`, `gatewayLink.ca` and, in a second upgrade,
  `gatewayLink.gatewayCalls`. Off unless set; with them unset the chart renders
  as before. You bring the certificate and the CA. Port 3000 stays open until
  `gatewayLink.closePlainPort` is set. See
  [certificate operations](certificate-operations.md#kubernetes).
- **On Kubernetes port 3000 can be closed to the gateway.** After those two
  upgrades, `gatewayLink.closePlainPort: true`. Off unless set. See
  [close port 3000 to the gateway](certificate-operations.md#close-port-3000-to-the-gateway).
- **The Docker preview's gateway calls the app over TLS.** `up.py` makes a
  private CA and a certificate for the app, keeps them, and sends the gateway's
  checks to port 3443; port 3000 stays open. Approved models keep their approval. See
  [the preview guide](local-preview.md#the-gateways-calls-to-keeplane-are-on-tls).
- **The Docker preview can close port 3000 to the gateway.** `up.py
  --close-plain-port` does it once the running gateway calls Keeplane over TLS;
  every start then makes a new callback key. No later start of this release opens
  it again, but running an older `up.py`, or restoring an earlier copy of the
  credential directory, does. The admin view shows open or
  closed as the port answers. See
  [the preview guide](local-preview.md#close-port-3000-to-the-gateway).
- **Admins see the state of the gateway's connection to Keeplane.** **Models and
  routing** says whether the gateway's checks are encrypted, that port 3000 is
  open, when the certificates expire, and what is wrong when they are refused.
  Where the link is not set up, it says so. A customer-run
  gateway only reads that it does not apply. See
  [what the admin sees](certificate-operations.md#what-the-admin-sees).
- **Admins can see what each gateway copy shows.** With the managed gateway and
  its protected runtime, **Models and routing** has a **Gateway copies** section,
  and **Ask** uses a model only when every copy shows it; for a few minutes
  after a model that is set up is changed or removed, it says the model is not
  ready. A key replacement retries
  its undo and removes temporary key check models it left behind. The database
  gets one new table (`migrate` runs at upgrade). A customer-run gateway is
  unchanged. Replace no keys until the upgrade has finished rolling out: an
  app replica of the earlier release still names and removes those check models
  the old way. See [gateway copies](gateway-copies.md).

### Preview, local trial and removals

- **The local kind trial keeps its kubeconfig with its other credentials.**
  `kind-up.sh` writes `kind-kubeconfig` in the private credential folder. A
  file left at the earlier temporary path is not used; delete it.
- **The local preview checks its credential folder.** `up.py`, `ask.py` and
  `kind-up.sh` use it only when it is a real folder of your own that no one else
  can open. An install whose folder is only readable by others is closed to
  `0700` and keeps working; other findings stop the start and name the step. See
  [the preview guide](local-preview.md).
- **Model pairs are removed.** This includes the advisor and executor roles, and
  `--pair` on `keeplane code` and `keeplane benchmark run`. No release had them.
  An install that ran an unreleased `main` loses the pairs it had set up:
  `migrate` drops their table. Usage already recorded stays.

## 0.1.2

A patch release on the 0.1 line. Settings and chart values are kept: none was
removed or renamed, and the chart is unchanged. Upgrade from 0.1.1 with
`helm upgrade`; the server applies four small database migrations when it
starts: a column on data classes (stored answers not allowed by default) and
new nullable columns on the usage totals, where existing rows read as not
recorded.

**Caching and context cost.** `keeplane code` now has several ways to lower the
cost of a long task, each with a switch (see
[caching switches](cli-caching.md)):

- **Prompt layout and provider adapters.** The prompt is laid out so that the
  start of each request stays the same from step to step, and each model provider
  gets its own adapter. Cache markers are added only for providers that use them,
  and a provider that reports no cache is counted as "not reported" instead of as
  a miss.
- **Trimming old tool output, by provider.** The older tool results are replaced
  by a short line, and `keeplane_recall` brings one back; the full text is kept on
  your computer. When a provider cache is in use (an Anthropic model with prompt
  caching on, or an OpenAI model), trimming waits until a request nears the
  model's limit, so the cache is not written again. For any other model it starts
  when older tool output passes 24,000 characters.
- **Tool-result cache.** Reads and searches are kept by commit, so a repeat on
  the same code is not run again.
- **Stored answers for CI.** In the `ci` use case, an admin can allow a CI job to
  keep each successful answer in its own folder and replay it for an exact repeat
  on the same code. Off by default, and off for any data class that does not allow
  it.
- **Use cases and project settings.** `keeplane code --use-case coding|ci`, a
  strictly checked `.keeplane/caching.json`, and `keeplane caching show`, which
  prints each switch and the level that set it. A level can narrow what is
  allowed, never widen it.
- **Savings report.** `keeplane usage` shows, by provider and model, what each
  layer saved, and `--json` has the same as `savings`. Costs that cannot be worked
  out show as "not priced" or "not recorded", never as a guess.
- **Knowledge backtest.** The [backtest](knowledge-backtest.md) can switch
  trimming and the result cache on or off. A compare totals only the cases both
  runs have and lists the others, and a run can take a named list of cases
  instead of all of them.

**Extension points.** A Python package installed beside Keeplane can add a store
of tool results (`keeplane.result_stores`), apps for the server under
`/api/ext/` (`keeplane.server_apps`) and settings layers
(`keeplane.settings_layers`). A question tool can name the sources of its answer.
In a `keeplane code` turn, a result store gets the turn's own relay on the
loopback address. The relay forwards only server-app calls under `/api/ext/`,
with a token that is good only for that turn; the sign-in itself is never handed
to it. This applies only when the tool-result cache is on and one store is
installed.
Installed settings layers are applied to the organisation level of the caching
settings. With nothing installed, nothing changes. See
[server extensions](server-extensions.md) and the
[coding guide](cli-coding.md).

**Command line.** `keeplane code --trim` and `--no-trim` choose trimming:
`--no-trim` (or `KEEPLANE_TRIM=0`) turns off trimming and the tool-result cache,
and `--trim` turns trimming on where a project or the organisation had turned it
off. `--no-result-cache` keeps no answers of read, search and question tools for
one task and leaves trimming and recall as they are. `--stored-answers` and
`--no-stored-answers` control stored answers in CI.

**Changed defaults.** Trimming is on by default and now follows the provider, as
above; before, a long task sent all its old tool output. Use `--no-trim` to get
the earlier requests.

## 0.1.1

A patch release on the 0.1 line. Settings and chart values are unchanged.

- No changes to the CLI, app or chart since 0.1.0; this release exercises the
  upgrade from a published release and the rollback.
- **Upgrade:** this is the first version that can be upgraded from a published
  release (`0.1.0`) and rolled back with `helm rollback`.

## 0.1.0

The first release.

- **Command-line tool:** `keeplane_cli-0.1.0-py3-none-any.whl`; install as in
  [install the CLI](cli-install.md).
- **Server:** the app image and chart above, for a Kubernetes install with
  PostgreSQL accounts, CLI sign-in and the managed gateway. Install with the
  [installation reference](kubernetes-installation-reference.md#install-a-published-release).
- **Images in a private registry:** every image has one value and one pull
  secret reaches every pod; the reference shows how to copy them by digest.
- **Not supported yet:** no earlier release exists to upgrade from, and no
  customer-run gateway version is supported; see the component manifest.
