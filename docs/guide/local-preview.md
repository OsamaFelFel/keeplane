# Run Keeplane locally

This starts the development application, its model gateway and a small Qwen demo
model on your computer, with CLI sign-in and the guarded model gateway that the
Keeplane CLI uses. It keeps existing accounts and registered models.

## Before you start

- Python 3.9 or newer.
- Node.js 22.12 or newer, including npm.
- Docker running, with Docker Compose supporting `up --wait`.
- `openssl`, which makes the preview's test certificate (see
  [The fixture cloud provider](#the-fixture-cloud-provider)).
- Two free local ports: 3000 for the browser and 5000 for the guarded model
  gateway.
- Internet access for the first dependency, image and model downloads. The model
  download is about 0.4 GB; allow more space for Docker images and npm packages.

The launcher checks the tools before downloading or building. Use macOS or Linux.
On Windows, use a Linux environment such as WSL with Docker.

## Start

From the repository root:

```sh
python3 deploy/local/up.py
```

The command installs the locked frontend dependencies, builds the application,
runs Django database migrations, starts Docker and checks sign-in and the gateway.
It then turns on CLI sign-in, registers the Keeplane CLI's browser and device
clients, and starts a fresh guarded model gateway and the model enroller, which
enrols every model approved in **Models and routing**. No extra options are
needed. The first run takes longer because it downloads dependencies and the
demo model. Success looks like:

```text
No model is enrolled for protected access.
Keeplane is ready: http://127.0.0.1:3000
Guarded model gateway for the CLI: http://127.0.0.1:5000/v1
Sign in from the CLI: keeplane login --server http://127.0.0.1:3000 --profile PROFILE
First admin username: first-admin
First admin password file: <path on your computer>
Configuration file: <path on your computer>
```

The first line is the model enroller's report. Once you have approved models it
says how many are enrolled, for example `Protected access is ready: 1 model is
enrolled.`

The app also gives that gateway address to every signed-in CLI: the account on
`GET /api/runtime/session` carries `"gateway_url": "http://127.0.0.1:5000/v1"`,
or the `--runtime-port` you chose, set as `KEEPLANE_GATEWAY_PUBLIC_URL` in
`deploy/local/runtime.yaml`. The CLI saves it when you sign in, so
`keeplane code` needs no `--gateway`.

```mermaid
sequenceDiagram
  participant L as up.py
  participant D as Docker
  L->>L: Make the fixture provider's test certificate
  L->>L: Make or check the private CA and the app's certificate
  L->>D: Build the app image (with the sign-in packages) and start it
  L->>D: Check the admin sign-in and the gateway
  L->>D: Fresh guarded gateway, migrate, register the CLI clients
  L->>D: Start the app with CLI sign-in and its TLS listener, check both
  L->>D: Start the model enroller
  D-->>L: Enroller report (models enrolled)
  L-->>L: Print the server and gateway addresses
```

Open the printed address. `127.0.0.1` means your own computer; this development
installation is accessible only from there. Read the password from the printed
file and sign in as `first-admin`.

New installations keep private credentials under `.keeplane/local/`, which Git
ignores. Earlier installations reuse `/private/tmp/keeplane-accounts-trial/`
when it exists. Accounts and registered models live in Docker volumes and are
kept between restarts. Preserve both the credential files and the volumes when
keeping an installation.

The credential folder must be yours alone. Before `up.py`, `ask.py` or
`kind-up.sh` uses it, they check that:

- it is a real folder, not a symbolic link;
- it belongs to the user who runs the command, with no access for group or
  others (mode `0700`);
- every folder above it belongs to you or to `root`, and one that others can
  write to has the sticky bit (as `/tmp` has). On Linux, your own private group
  does not count as others when the user list shows only you in it and the
  folder has no access list;
- the credential files in it belong to you and are not links.

`kind_protected.py prepare` and `install` check the folder the same way.

When a check fails, the command stops before it changes any container and names
the folder and the step to take:

| Message | Step |
| --- | --- |
| belongs to another user | Set `KEEPLANE_RUNTIME_DIR` (or `--runtime-dir`) to a folder of your own. |
| is a symbolic link | Name the real folder, or remove the link. |
| is not a directory | Move the file away. |
| can be written by group or others (the folder) | Check that the files in it are yours, then run the printed `chmod 700`. |
| can be written by others and has no sticky bit (a folder above) | Run the printed `chmod go-w` if the folder is yours; otherwise choose another folder. |
| the link ... on the way to the runtime folder | Set a folder of your own that is not reached through that link. |
| belongs to another user (a file in the folder) | If you made it, for example with `sudo`, run the printed `sudo chown`; otherwise remove it. |
| is a symbolic link (a file in the folder) | Remove the link. |
| does not name a folder | Name the folder itself, without `..` at the end. |
| could not be checked | Choose a folder you can reach and open. |
| There is no runtime folder (`ask.py`) | Start the preview first. |

If your own folder is only readable by others, `up.py` and `kind-up.sh` set its
mode to `0700` and say so; `ask.py`, which only reads, prints the command.
Replace any credential whose own file was also open to others.

Run the commands as the user who owns the folder. A clone of your own run with
`sudo` is refused, because the folder then belongs to someone other than the
user running the command: run it again without `sudo`. If an earlier run with
`sudo` left files that belong to `root`, give them back with
`sudo chown -R "$(id -un)" .keeplane/local` (or your own folder's path).

### The gateway's calls to Keeplane are on TLS

Before it lets a request through, the guarded gateway asks Keeplane whether it
may. The preview sends those calls over TLS to port 3443 of the app, and checks
the app's certificate against a private CA of this installation.

`up.py` makes the CA and the certificate on the first start and keeps them under
`app-link/` in the credential directory, using the `openssl` command. It renews
the certificate (valid one year) in the 30 days before it expires, when you run
it; the CA is valid ten years. The CA's key is mounted into no container. The
app gets the certificate and its key, the gateway and the model enroller only
the CA certificate.

Port 3000 still answers those calls until you close it.

#### Close port 3000 to the gateway

With the preview running and at least one model set up, run:

```
python3 deploy/local/up.py --close-plain-port
```

From then on port 3000 answers every path under `/internal/runtime/` with "not
found", and each start makes a new key that the gateway shows Keeplane, so the
key that once went over plain HTTP stops working. Sign-in, the admin pages and
model requests work as before. The provider keys and developer credentials that
went over plain HTTP before are not replaced: replace the provider keys.

Before it changes anything, `up.py` asks the running preview, and refuses when:

| It says | Step |
| --- | --- |
| The gateway's calls are not on TLS yet | Run `up.py` without the option and read what it says |
| The preview is not running | Start it with `up.py` |
| The app does not answer over TLS | Read the app's log |
| The gateway has loaded no check that calls Keeplane | Set up a model in **Models and routing**, wait until it is ready, and run it again |
| The gateway still calls Keeplane over plain HTTP, or could not be read | Run `up.py`, wait until the models are ready, and run it again |

**It stays closed.** No option opens it again. `up.py` records the closing as
`app-link-closed` in the credential directory, keeps it on every later start, and
stops rather than start a closed preview without TLS. If that file is missing
while the settings file still says closed, `up.py` writes it again and says so.
Restoring a copy of the credential directory from before the closing opens port
3000 again. Run `up.py --close-plain-port` again. While `up.py` is starting,
before the app has its settings, those paths refuse every request but do not yet
answer "not found".

An admin sees the link's state, and both expiry dates, under **Gateway
connection** on **Models and routing**; see
[what the admin sees](certificate-operations.md#what-the-admin-sees).

If the link cannot be set up on an installation that does not have it yet,
`up.py` says `The connection from the gateway to Keeplane is not encrypted`,
gives the reason and starts without it. Once an installation has had the link, a
problem stops the start and names the step to take; see
[replace the preview's certificate](certificate-operations.md#the-docker-preview).

**Running an older `up.py` on this installation** undoes this without saying
so. A release from before the link starts without it: the calls go over port
3000 again (0.1.2 and earlier
[do not start at all](#going-back-to-012)). A release that has the link but not
the closing keeps the calls on TLS. Either way **a closed port 3000 answers again**, with the key of the last
start. **Models and routing** shows the port as open, if that release has the
**Gateway connection** view. Run the current `up.py` afterwards: it closes the port again and makes a
new key. An older release may accept a model address
on port 3443, and does not check for one when you go back to it. The current
`up.py` checks the stored models before it turns the link on again, and names
any to move; see [the admin limit and recovery](gateway-recovery.md).

### Going back to 0.1.2

**Do not run the `up.py` of release 0.1.2 or earlier on an installation a newer
one has started.** The newer gateway stores things the older one cannot read:
the older gateway restarts in a loop (`unsupported config resource kind`) and
`up.py` ends with `Keeplane was not ready`. To return to the current release,
remove only the gateway container, then run the current `up.py` again:

```sh
docker compose --env-file "<printed configuration file>" rm --stop --force gateway
```

Without that first step the current `up.py` stops too, because it cannot read
the gateway's store. To keep a way back to an older release, back up all the
parts in [Back up and restore](backup-and-restore.md) before you upgrade, and
follow the order below. Try either way on a copy of your installation first.

Either way you lose what the newer release added, such as the
[gateway's admin limit](gateway-recovery.md) and the encrypted connection to
Keeplane.

#### With a backup taken on 0.1.2

This needs a backup of all the parts in
[Back up and restore](backup-and-restore.md), taken on 0.1.2 before the upgrade.
**Everything changed since that backup is lost**, and access you took away since
then is back: see
[after restoring an older backup](backup-and-restore.md#after-restoring-an-older-backup).

Release 0.1.2's guide puts its backup in `keeplane-backup`, and the next backup
would replace it. If yours is already in `keeplane-backup-0.1.2`, leave it there
and skip this command; give a later backup in `keeplane-backup` another name.
If yours is still in `keeplane-backup`, rename it. A `keeplane-backup-0.1.2` that
is not the one you want needs another name first:

```sh
mv keeplane-backup keeplane-backup-0.1.2
```

Then take a backup of the installation as it is now, from the set-up on. It is
your way forward again, and holds the Audit records written since. Then swap the
folders, because the steps below restore what is in `keeplane-backup`:

```sh
mv keeplane-backup keeplane-backup-now && \
  mv keeplane-backup-0.1.2 keeplane-backup
```

The gateway's database must be back **before** the 0.1.2 `up.py` starts, so
restore while the newer release is still checked out:

1. Stop the model enroller and the gateway. Leave the app running:

   ```sh
   docker compose --env-file "<printed configuration file>" \
     -f compose.yaml -f deploy/local/runtime.yaml --profile runtime stop model-enroller gateway
   ```

2. Follow the Docker preview commands of steps 2, 3 and 4 in
   [Restore](backup-and-restore.md#sqlite-docker-preview-and-kubernetes-trial).
   Leave out step 5: the older release does not need the newer one's migrations.
3. Follow step 6 there, without its first command (the gateway is already
   stopped) and without its last (do not start the gateway).
4. If anything was changed since the backup, sign everyone out now: run the first
   Docker preview command of step 1 in
   [after restoring an older backup](backup-and-restore.md#after-restoring-an-older-backup),
   which writes a new signing secret. Leave out its restart; `up.py` starts the
   app again.
5. Check out release 0.1.2 in the same folder and run its `up.py` with the
   options you use:

   ```sh
   umask 022
   git checkout v0.1.2
   python3 deploy/local/up.py
   ```

6. Before anyone uses it, do steps 2 to 4 of that section: check users, models
   and developers' keys again.

This was run once, with two models and nothing changed since the backup: both
models were answered again without adding them, and calls went unanswered for
about 40 seconds.

#### If the installation started on this version

An installation that started on a release newer than 0.1.2 has no backup taken
on 0.1.2. Release 0.1.2 starts on it only with the gateway's database emptied,
at this cost: **what the gateway stored is lost.** Add every model again, one by
one, with its shared provider key, and anything else you had added to the
gateway. Accounts, developers' sign-ins and their own saved keys, which the app
keeps, stayed. Developers are refused from the first step until the models are
added again and the wait after a model change, about 3 minutes and 16 seconds,
has passed. A further change starts that wait again.

1. Stop the model enroller and the gateway:

   ```sh
   compose() { docker compose --env-file "<printed configuration file>" \
     -f compose.yaml -f deploy/local/runtime.yaml --profile runtime "$@"; }
   compose stop model-enroller gateway
   ```

2. Copy the gateway's database to a private folder. The copy can hold keys: keep
   it private and delete the folder `keeplane-gateway-copy` when calls answer
   again.

   ```sh
   umask 077
   mkdir -p keeplane-gateway-copy
   chmod 700 keeplane-gateway-copy
   compose run --rm --no-deps -v "$PWD/keeplane-gateway-copy:/backup" volume-init \
     python -c "import sqlite3,sys; s=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" /data/agentgateway.db /backup/gateway.sqlite3
   ```

   Go on only if this ends without an error.

3. Empty the gateway's database. It prints nothing when the folder is empty:

   ```sh
   compose run --rm --no-deps volume-init sh -c 'rm /data/agentgateway.db*; ls -A /data'
   ```

4. Check out release 0.1.2 in the same folder and run its `up.py` with the
   options you use:

   ```sh
   umask 022
   git checkout v0.1.2
   python3 deploy/local/up.py
   ```

5. Add each model again on **Models and routing**, under the same name. The
   model enroller's log says `Protected access is ready` when the wait is over.

This was run once, with one model on a shared key and one on the developer's own
key, answered by the fixture provider, and data classes off. Calls went
unanswered for about 4 minutes. Running the current `up.py` again afterwards was
run too, and calls were answered again.

### Earlier preview data

Before the first release Keeplane doesn't carry an earlier preview's data
forward. The app database now has its own folder, `/state/database`, in the
account volume. If you ran an earlier preview, this one starts a fresh database
there with only the first admin: earlier accounts, models, classes and Audit
records aren't imported. The earlier files (`/state/keeplane.sqlite3`, or
before that `accounts.sqlite3` and `model-approvals.sqlite3`) are left unused
and unchanged, and each start prints a notice naming the ones it found. The
launcher also removes the containers of the earlier port 3001 preview (the
`keeplane-accounts-trial` Compose project); its data stays in the volume.

To reset the preview fully, stop everything, including the
[guarded runtime's](guarded-runtime.md) model enroller, remove every container
still using the account volume (an earlier preview's stopped containers hold it
too, and Docker won't remove a volume in use), remove the volume, then start the
preview again:

```sh
docker compose -f compose.yaml -f deploy/local/runtime.yaml --profile runtime down --remove-orphans
docker ps -aq --filter volume=keeplane-accounts-trial_model-approvals | xargs -r docker rm -f
docker volume rm keeplane-accounts-trial_model-approvals
python3 deploy/local/up.py
```

This deletes every account, model setting and Audit record in the preview,
along with the earlier files.

### The fixture cloud provider

Cloud models in the preview, OpenAI and Anthropic, go to a disposable fixture
provider, `cloud-provider`, instead of the real ones. It accepts the preview's
shared trial key (`cloud-provider-key` in the credential directory) and answers
"mock cloud answer". Keeplane sends a provider key, the shared one or a
developer's own, only over HTTPS, so the fixture serves HTTPS at
`https://cloud-provider:18443/v1`, the provider address the preview's app uses.

On every start, `up.py` makes a new test CA and a certificate for
`cloud-provider` in `cloud-provider-tls/` in the credential directory, and
deletes the CA's private key once it has signed the certificate. Only the
preview's `app` and `gateway` containers trust that CA: `compose.yaml` mounts
its `ca.pem` and names it in `SSL_CERT_FILE` for those two containers, and
they trust nothing else. Nothing on your computer trusts it, and Keeplane's
own defaults are unchanged: outside this preview, a provider address must be
HTTPS with a publicly trusted certificate, or one from a CA you add with the
chart's
[`trust.extraCaBundle`](kubernetes-installation-reference.md#extra-trusted-cas).
The [Kubernetes preview](kubernetes-local.md) serves its fixture over HTTPS
with its own test CA the same way, and trusts it through that setting.

## Configuration

```sh
python3 deploy/local/up.py --port 3080
```

The port option changes Docker's published port, the application's browser origin
and the startup checks together. Open the printed address. Private addresses
between containers stay the same.

| Option | Purpose | Default |
| --- | --- | --- |
| `--port` / `KEEPLANE_PORT` | Browser port | `3000` |
| `--runtime-dir` / `KEEPLANE_RUNTIME_DIR` | Local credential directory | Existing legacy directory, otherwise `.keeplane/local/` |
| `--runtime-port` | Loopback port of the guarded model gateway | `5000` |
| `--context-size` / `QWEN_CONTEXT_TOKENS` | Bundled runner context, in tokens | `4096` |
| `--real-providers` / `KEEPLANE_REAL_PROVIDERS=1` | Send cloud models to their real providers (see [Use real model providers](#use-real-model-providers)) | Off: the fixture provider |
| `--accept-expired-ca` | Start although the private CA of the gateway's link has expired | Off |
| `--verbose` | Show dependency and container build output | Off |

Command-line options override environment variables. Keep using the same
credential directory when restarting. Choosing another directory does not create
another installation: this launcher manages one Compose project and its volumes.

## Use real model providers

By default, OpenAI and Anthropic models go to the fixture provider and cost
nothing. To send them to the real providers instead:

```sh
python3 deploy/local/up.py --real-providers
```

`KEEPLANE_REAL_PROVIDERS=1` does the same; any other value except `0` or empty is refused. The launcher also refuses to start if `KEEPLANE_PREVIEW_OPENAI_BASE_URL`, `KEEPLANE_PREVIEW_ANTHROPIC_BASE_URL` or `KEEPLANE_PREVIEW_CA_FILE` is set in your environment: it writes those itself. The launcher prints one line saying
that cloud models now go to their real providers. It never asks for a key and
accepts none as an option or environment variable.

What changes: the app leaves the provider address empty, so a new OpenAI or
Anthropic model uses `api.openai.com` or `api.anthropic.com`, and the app and
the gateway, including the guarded gateway the CLI uses, trust the container
images' normal CA bundle instead of the fixture's test CA. Nothing else changes:
a provider key is still sent only over HTTPS, and Keeplane still checks a key
with the provider before saving it.

Add a key one of two ways:

1. As the admin, choose **Add model**, pick OpenAI or Anthropic, and enter a
   shared key. Developers on the project then use the model without a key of
   their own.
2. Add the model for developers' own keys, and each developer runs
   `keeplane keys set --model <model> --key-stdin` and pastes their key on
   standard input. See [provider key commands](cli-provider-key-commands.md).

Where requests go: the check of a key and every task on that model go from your
computer's Docker containers to the provider, with that key. Keeplane's own
checks and the Qwen demo model stay local.

Real requests are billed by the provider to the owner of the key. Use a key with
a spending limit, and expect `keeplane code` to make several requests per task.
A key the provider refuses (for example a wrong one) is refused when you save
it.

Models you added before switching keep the address they were saved with: a
model added in fixture mode still points at the fixture, which a real-providers
start cannot reach with the system trust, so add it again. To go back, start
without the option; new cloud models use the fixture again. Models saved for
real providers then fail until you delete and add them again.

## Try the application

1. Open **Users**. The first admin is managed by infrastructure and cannot have
   its role changed in the UI. Create user starts with Developer selected.
2. Open **Models and routing**, then **Add model** → **Local runner**.
3. Enter `http://qwen:8080`, choose **Find models**, select
   `qwen2.5-coder:0.5b`, then add it. That address is the runner inside Docker.
   If the model already exists, use **Set up** on its row instead.
4. Data classes start off on a fresh installation. To choose which data the
   model may receive, open **Data classes** and turn on **Use data classes**.
   Public, Internal and Confidential are listed. Then return to the model and approve Public and
   Internal. If the automated demo has already run, data classes are on and
   `demo-qwen` already has these approvals.
5. Open **Audit** to see the infrastructure admin's sign-ins, then sign out.

There is no chat panel. Developers use the Keeplane CLI instead; see
[Sign in from the CLI](#sign-in-from-the-cli).

The local
[`ask.py`](../../deploy/local/ask.py) helper exercises a model request; it is a
development tool. See [model setup](model-add-local.md) for the supported flows.

## Sign in from the CLI

The preview accepts CLI sign-in as soon as it is ready. Create a developer in
**Users**, [install the CLI](cli-install.md), then sign in with the printed
server address and a private profile outside Git:

```sh
keeplane login --server http://127.0.0.1:3000 --profile "$HOME/.config/keeplane/account"
keeplane whoami --profile "$HOME/.config/keeplane/account"
```

The browser opens Keeplane's sign-in page; sign in and choose **Continue** to
allow CLI access. With no browser on this computer, add `--device` and enter the
printed code in a browser elsewhere. See [browser sign-in](cli-browser-login.md)
and [device sign-in](cli-device-login.md).

The CLI's model requests go to the printed guarded gateway,
`http://127.0.0.1:5000/v1`. It answers only signed-in developers, for models
approved for their project; until you approve a model it serves nothing. See
[guarded model access](guarded-runtime.md) and [coding](cli-coding.md).

### Try the developer half by hand

This is what the [developer journey check](../../tests/e2e/developer-journey-cases.md)
(DEV-01 to DEV-05, then DEV-06 to DEV-10) runs. You need OpenCode V2 2.2.6 on
your `PATH` ([install the CLI](cli-install.md)) and a model approved for Public data, for
example `demo-qwen` from [Try the application](#try-the-application). The small
local Qwen often can't make the tool calls an edit needs, so expect an answer
but not always a file change; the automated check uses a fixture model that
always makes the same edit.

1. As the first admin, create a developer in **Users**.
2. Make a sample repo with a failing test:

   ```sh
   mkdir sample && cd sample && git init -q
   printf 'def add(a, b):\n    return a - b\n' > calc.py
   printf 'from calc import add\nassert add(2, 3) == 5\n' > test_calc.py
   git add . && git commit -q -m "Sample"
   ```

3. Sign in as the developer (DEV-01), then choose the model (DEV-02):

   ```sh
   keeplane login --server http://127.0.0.1:3000
   keeplane whoami
   keeplane models
   keeplane use demo-qwen
   ```

4. Run a task (DEV-03). The CLI shows the runtime's answer and file changes,
   then `Answered by demo-qwen.` As the admin, open **Projects**: the repo is
   listed as not set up, with the developer.

   ```sh
   keeplane code "Make the failing test pass"
   git diff
   ```

5. See your own usage (DEV-04). The local model shows tokens and `—` for cost.

   ```sh
   keeplane usage
   ```

6. Sign out, then try again (DEV-05). The CLI says you're signed out and how
   to sign in, and nothing is sent.

   ```sh
   keeplane logout
   keeplane code "anything"
   ```

7. Sign in with no browser (DEV-06). Over SSH, or with no display, the CLI
   says `No browser can open here, so sign in from another device.` and shows
   an address and a code; open the address on any device with a browser,
   enter the code and allow the CLI.

   ```sh
   keeplane login
   ```

8. When your sign-in has expired (DEV-07), `keeplane code` says so, sends
   nothing and, in a terminal, offers to sign you in again. In a script it
   exits 1 and tells you to run `keeplane login`.

9. The first admin can do the same from the CLI (DEV-08): sign in with
   `keeplane login` and run a task. They get the same models as a developer
   on that project, and the repo then lists them on **Projects** too.

10. A cloud model can take each developer's own key (DEV-10). As the admin,
    add an OpenAI model for developers' own keys and approve it for Public
    data. By hand, the only key the fixture provider accepts is the preview's
    trial key, so the developer saves that one as their own key (Keeplane
    checks a key with the provider before saving it, and refuses one the
    provider refuses), then runs a task on the model:

    ```sh
    keeplane keys set --model <model> --key-stdin < "<credential directory>/cloud-provider-key"
    keeplane code --model <model> "Say hello"
    keeplane keys list
    ```

    The answer is "mock cloud answer". If the provider later refuses a saved
    key, as when it is revoked (DEV-09), the task stops with "The provider
    refused your own key for <model>, so this task stopped. …" and
    `keeplane keys list` shows the key as `refused`. The automated check gives
    each developer a new key the fixture accepts, then has it refuse one. See
    [provider key commands](cli-provider-key-commands.md).

## Isolated networks

Internet access is needed only for the first downloads. Once Keeplane is
running, the web UI asks nothing from the internet: every page, script, style
and font, including the IBM Plex typefaces, comes from Keeplane itself. Admins
on a network with no outside access see the same pages in IBM Plex. The font
licence is at `/fonts/LICENSE.txt` on your Keeplane address; other bundled
notices are at `/app/assets/THIRD_PARTY_LICENSES.txt`.

## Model limits

The displayed active context is the running model's configured limit. Training
context is model metadata; it does not increase the running limit. The demo
starts with 4,096 context tokens. To change its allocation:

```sh
python3 deploy/local/up.py --context-size 8192
```

This restarts the bundled runner and may use more memory. Configure customer
runners where they run. Request parameters, such as temperature and output
limits, are separate from runner capacity and belong to the client request.

## Stop and troubleshoot

Stop everything, including the guarded gateway's model enroller, with:

```sh
docker compose --env-file "<printed configuration file>" \
  -f compose.yaml -f deploy/local/runtime.yaml --profile qwen --profile runtime down
```

Volumes are kept. Add `-v` only if you intend to delete their data.

- **Missing tool:** install the prerequisites above and retry.
- **Port in use:** choose another port with `--port`, or `--runtime-port` for
  the guarded gateway.
- **The start stops at "Checking the gateway's store":** remove the rows it
  lists; see [the admin limit and recovery](gateway-recovery.md).
- **Guarded gateway refuses every request:** run
  `docker compose -f compose.yaml -f deploy/local/runtime.yaml logs model-enroller`.
  Right after a model is removed or edited, the other models are refused for a
  few seconds and the edited one for about 3 minutes; see
  [guarded model access](guarded-runtime.md).
- **Build failure:** repeat the command with `--verbose` for the underlying error.
- **Sign-in check refused:** check the address and credential directory; retain
  the original password file when restarting.
- **Models load, but adding models fails after a Git update:** if the gateway
  reports a missing config file, rerun the launcher. It recreates containers with
  the current directory mount while retaining existing credentials and volumes.
- **Gateway not ready:** run `docker compose logs app gateway qwen`. The model
  may still be loading, or Docker may need more available memory.

[PostgreSQL operations](postgres-accounts.md) and
[Kubernetes installation](kubernetes-local.md) have separate requirements.
