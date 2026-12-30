# Test a release in GitHub Codespaces

This runs a released Keeplane on a small Kubernetes cluster inside a codespace
on your own GitHub account, and you open it in your browser. Nothing is
installed on your computer or tablet.

## What it is for, and what it is not

It is for trying a release. It is not production and not a place to keep data:
the databases are test databases inside the codespace, with no backups.
Keeplane is off whenever the codespace is stopped. Only you can open it: the
port is private, and the browser has to be signed in to your GitHub account.
It is the web app only; the command-line tool cannot reach a private port.
Leave the port's visibility on **Private**. If you make it public, anyone with
the address reaches the sign-in page.

**Cost.** A GitHub Free account includes 120 core hours of compute and 15
GB-month of storage a month. The 4-core machine this uses takes four core hours
an hour, twice as fast as a 2-core one, so that is about 30 hours. A stopped
codespace uses no compute but still uses storage (this one holds about 5 GB)
until you delete it. Without a payment method on file, GitHub stops you at the
included amounts and charges nothing. **With a payment method on file, GitHub
can charge you beyond them:** before you start, check that your Codespaces
budget is $0 and stops usage when it is reached. No prebuilds are set up here.
See
[GitHub's page on Codespaces billing](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces).

## Open it

1. On the repository's page on GitHub, choose **Code**, then the
   **Codespaces** tab.
2. Open the **…** menu and choose **New with options**.
3. Choose the configuration **Keeplane: test a release (not for development)**
   (it is the repository's only one) and the **4-core** machine with 16 GB of
   memory. The configuration asks for at least that.
4. Choose **Create codespace** and wait until the terminal has finished
   installing the tools.

Then run, in the codespace's terminal:

```sh
python3 .devcontainer/keeplane.py
```

It installs the newest release; for another one add `--version X.Y.Z`. The
first run takes a few minutes. It ends by naming the address and the command
that shows your first password.

## Use it

Open the **Ports** tab and, on the row **Keeplane** (port 3000), choose the
globe. Sign in as `first-admin` with the password from the command the script
printed. Then add your model or provider connection in **Models and routing**.
The script asks for no provider key; you enter it in Keeplane.

It was tested in the same container on a computer, not yet in a real codespace:
opening it through the codespace's address and using it from a tablet have not
been tried.

## Stop, start and delete

- **Stop** it when you are done: on <https://github.com/codespaces>, open the
  **…** menu beside the codespace and choose **Stop codespace**. Closing the
  browser tab does not stop it; an idle codespace stops by itself only after a
  while.
- **Start** it again from the same page, then run the same command. It starts
  the same cluster again: accounts, settings, models and keys are kept.
  It keeps the version it has. To test another version, remove first.
- **Remove** the cluster, its data and the passwords, keeping the codespace:

  ```sh
  python3 .devcontainer/keeplane.py --remove
  ```

- **Delete** the codespace so that it uses no hours or storage: on
  <https://github.com/codespaces>, **…**, **Delete**. GitHub also deletes a
  stopped codespace after 30 days without use, unless you changed that setting.

Rebuilding the codespace's container loses the data: the next run starts with
a new, empty Keeplane.

## What it installs

A one-node [kind](https://kind.sigs.k8s.io/) cluster and the published chart,
as in [install a published release](kubernetes-installation-reference.md#install-a-published-release):
PostgreSQL accounts with CLI sign-in, the managed gateway on two copies and the
[model enroller](kubernetes-installation-reference.md#model-enroller), with the
values in [`.devcontainer/values.yaml`](../../.devcontainer/values.yaml).
Passwords and keys are made in the codespace and kept in
`~/.keeplane-test`, readable by you only.

It differs from an ordinary install in three ways. The databases are test
databases in the cluster. There is no ingress: the codespace's port leads
straight to the app, and the codespace's address provides HTTPS. Sign-in is also
accepted from `localhost:3000`, in case the codespace passes that address on.
Inside the codespace, the app checks its account database's certificate; the
other connections are not encrypted, which is the chart's default.
