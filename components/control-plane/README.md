# Control plane

Gunicorn serves the Django/DRF application through `config.wsgi`. The application
uses Django accounts, password hashing, database sessions and ORM storage.

| Directory | Responsibility |
| --- | --- |
| `config/` | Settings, root URLs and serving configuration |
| `accounts/` | Accounts, roles, sign-in budgets and Editions preferences |
| `model_registry/` | Model setup, approvals and registration use cases |
| `data_classes/` | Class settings and approved-model associations |
| `personal_data/` | Optional personal-data detection for gateway request checks ([notices](licenses/personal-data-detection.md)) |
| `audit/` | Mandatory sign-in and optional event records |
| `integrations/` | Gateway and runner API adapters ([the gateway facade](integrations/gateway/README.md)) |
| `common/` | Shared request protection, storage boundaries and service assembly, and the loaders for installed [server extensions](../../docs/guide/server-extensions.md) |

Each domain owns its models, migrations, services, views and URLs. Keep business
rules in services and external component requests in adapters.

The local launcher prepares credentials and runs migrations before starting the
server. SQLite is for the single-process local installation; shared deployments
use PostgreSQL. See [local setup](../../docs/guide/local-preview.md) and
[PostgreSQL operations](../../docs/guide/postgres-accounts.md).

For manual container builds, prepare the web UI assets first using the commands
in the PostgreSQL guide. The local launcher handles this step automatically.

Python tests live in the repository's `tests/` tree and run through pytest.
Before the first release Keeplane doesn't carry earlier preview data forward
(ADR 014): the Docker preview and the Kubernetes trial both start a fresh
database and leave earlier preview files unused. Serving workers never run schema migrations.
The original Django migration is retained. Moving models between apps changes
their migration state only, preserving existing PostgreSQL tables and records.
