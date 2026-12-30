# Keeplane documentation

| Task | Guide |
| --- | --- |
| Start locally, change the port or troubleshoot | [Run locally](guide/local-preview.md) |
| Try the experimental local coding adapter | [CLI prototype](../components/cli/README.md) |
| Get started as a developer: sign in, choose a model, code, see usage, sign out | [Get started with the CLI](guide/cli-quickstart.md) |
| Sign in, code and resume private history | [Signed-in coding](guide/cli-coding.md) |
| Create accounts and change roles | [Accounts](guide/accounts-local.md) |
| Add, edit or remove a model | [Model setup](guide/model-add-local.md), [model approvals](guide/model-approval-local.md) |
| See or change the model for each complexity level | [Complexity levels](guide/complexity-levels.md), [how picks are stored](architecture/complexity-levels.md) |
| Send a persona's work to a chosen model | [Persona rules](guide/persona-rules.md), [how a task's model is chosen](architecture/task-routing.md) |
| Enable data classes | [Data classes](guide/data-classes-local.md) |
| Hold requests with personal data to a stricter class | [Detect personal data](guide/data-classes-local.md#detect-personal-data-in-requests), [how requests are checked](architecture/runtime-authorization.md#personal-data-detection) |
| Find recorded events | [Audit](guide/audit-local.md), [keep and export records](guide/audit-storage.md), [Audit storage design](architecture/audit-storage.md) |
| Use a managed or customer-run gateway | [Gateway configuration](guide/gateway-configuration.md) |
| Try Kubernetes deployment | [Kubernetes](guide/kubernetes-local.md) |
| Test a released version in your browser, on your own GitHub account | [GitHub Codespaces](guide/codespaces.md) |
| Check Secrets, readiness, storage, ports and gateway modes for a Kubernetes install | [Kubernetes installation reference](guide/kubernetes-installation-reference.md) |
| Install a published release, copy its images to a private registry, upgrade or roll back | [Install a published release](guide/kubernetes-installation-reference.md#install-a-published-release) |
| See what each release contains and how versions work | [Release notes](guide/release-notes.md) |
| See what each connection and model cost, and upload a provider's cost report | [The Cost screen](guide/cost-screen.md) |
| Let coding turns open pages on admin-approved web destinations | [Web access](guide/web-access.md) |
| Open only the connections Keeplane needs on an isolated network | [Outbound connections](guide/outbound-connections.md) |
| Give an installer only the permissions a Kubernetes install needs in one namespace | [Kubernetes namespace permissions](guide/kubernetes-namespace-permissions.md) |
| Configure PostgreSQL, credentials and recovery | [PostgreSQL](guide/postgres-accounts.md), [gateway database credentials](guide/gateway-database-secret.md) |
| Create the model enroller's database roles for each gateway copy | [Enroller database roles](guide/guard-status-roles.md), [per-copy guard status](architecture/runtime-authorization.md#per-copy-guard-status) |
| Back up and restore Keeplane's data | [Back up and restore](guide/backup-and-restore.md) |
| See when certificates expire and renew them without a restart | [Check and renew certificates](guide/certificate-operations.md) |
| Preview an existing Claude, Codex or Qwen project setup | [CLI migration preview](guide/cli-migration-preview.md) |
| Run tests and retain their results | [Testing](guide/regression-local.md) |
| Check the MVP journey end to end on the preview | Admin half: [demo cases](../tests/e2e/integrated-demo-cases.md); developer half, DEV-01 to DEV-05: [developer journey cases](../tests/e2e/developer-journey-cases.md), [try it by hand](guide/local-preview.md#try-the-developer-half-by-hand) |
| Read the experimental allowed-model catalog | [Runtime catalog](guide/runtime-catalog.md) |
| Measure a model on the ready-made coding tasks, or the harder Java tier (tasks finished, cost, time, failed tool calls) | [Run the ready-made benchmark](guide/benchmark.md) |
| Run that benchmark on real providers from a workflow | [Real task set](guide/real-task-set.md) |
| Score a repo's knowledge base against 20 past DolphinScheduler changes, with and without it | [Knowledge base backtest](guide/knowledge-backtest.md) |
| Build a knowledge base for your repo: a short reviewed overview in Git and an index the model can ask | [Knowledge base](guide/knowledge-base.md) |
| See your own tokens and the estimate and the confirmed cost per model | [`keeplane usage`](guide/cli-usage.md) |
| Choose the caching switches for a repo, a use case or CI, and keep answers for exact repeats in CI | [Caching switches and stored answers](guide/cli-caching.md) |
| Add a source of cost figures (tokens, charges, price lists) with an installed package | [Writing a cost source](guide/cost-sources.md) |
| Report and read a developer's own token usage per model | [Usage API](guide/runtime-catalog.md#report-and-read-your-own-usage), [how usage is kept](architecture/developer-usage.md) |
| Test internal gateway policy decisions | [Runtime authorization](architecture/runtime-authorization.md) |
| Understand the components | [Architecture](architecture/local-preview.md) |
| Find the exact component versions tested together | [Component manifest](architecture/component-manifest.md) |

Start with the guide for your task. These documents describe the current
development application and identify unfinished behavior where it affects use.
