# voice-agent

Simple ReAct agent
Agent generated with `agents-cli` version `1.10.0`

## Project Structure

```
voice-agent/
├── app/         # Core agent code
│   ├── agent.py               # Main agent logic
│   ├── fast_api_app.py        # FastAPI Backend server
│   └── app_utils/             # App utilities and helpers
├── tests/                     # Unit, integration, and load tests
├── GEMINI.md                  # AI-assisted development guide
└── pyproject.toml             # Project dependencies
```

> 💡 **Tip:** Use [Antigravity CLI](https://antigravity.google/) for AI-assisted development - project context is pre-configured in `GEMINI.md`.

## Requirements

Before you begin, ensure you have:
- **uv**: Python package manager (used for all dependency management in this project) - [Install](https://docs.astral.sh/uv/getting-started/installation/) ([add packages](https://docs.astral.sh/uv/concepts/dependencies/) with `uv add <package>`)
- **agents-cli**: Agents CLI - Install with `uv tool install google-agents-cli`
- **Google Cloud SDK**: For GCP services - [Install](https://cloud.google.com/sdk/docs/install)


## Quick Start

Install `agents-cli` and its skills if not already installed:

```bash
uvx google-agents-cli setup
```

Install required packages:

```bash
agents-cli install
```

Test the agent with a local web server:

```bash
agents-cli playground
```

You can also use features from the [ADK](https://adk.dev/) CLI with `uv run adk`.

## Commands

| Command              | Description                                                                                 |
| -------------------- | ------------------------------------------------------------------------------------------- |
| `agents-cli install` | Install dependencies using uv                                                         |
| `agents-cli playground` | Launch local development environment                                                  |
| `agents-cli lint`    | Run code quality checks                                                               |
| `agents-cli eval`    | Evaluate agent behavior (generate, grade, analyze, and more — see `agents-cli eval --help`) |
| `uv run pytest tests/unit tests/integration` | Run unit and integration tests                                                        |
| `agents-cli deploy`  | Deploy agent to Cloud Run                                                                   || [A2A Inspector](https://github.com/a2aproject/a2a-inspector) | Launch A2A Protocol Inspector                                                        |

## 🛠️ Project Management

| Command | What It Does |
|---------|--------------|
| `agents-cli scaffold enhance` | Add CI/CD pipelines and Terraform infrastructure |
| `agents-cli infra cicd` | One-command setup of entire CI/CD pipeline + infrastructure |
| `agents-cli scaffold upgrade` | Auto-upgrade to latest version while preserving customizations |

---

## Development

Edit your agent logic in `app/agent.py` and test with `agents-cli playground` - it auto-reloads on save.

## Deployment

```bash
gcloud config set project <your-project-id>
agents-cli deploy
```

To add CI/CD and Terraform, run `agents-cli scaffold enhance`.
To set up your production infrastructure, run `agents-cli infra cicd`.

## Observability

Built-in telemetry exports to Cloud Trace, BigQuery, and Cloud Logging.

## A2A Inspector

This agent supports the [A2A Protocol](https://a2a-protocol.org/). Use the [A2A Inspector](https://github.com/a2aproject/a2a-inspector) to test interoperability.
See the [A2A Inspector docs](https://github.com/a2aproject/a2a-inspector) for details.

## Vendor campaign console

Start the FastAPI app and open `/campaign-ui`. Provision one strong, distinct bearer key per vendor through the `VENDOR_API_KEYS` environment variable, containing a JSON object mapping vendor IDs to keys, for example `{"vendor-a":"replace-with-a-random-secret"}`. The same key can be used as `Authorization: Bearer <key>` with the `/vendor/campaigns` API; OpenAPI documentation is at `/docs`. API keys are administrator-provisioned shared vendor credentials, not individual user accounts. Protect the app with HTTPS, restrict access to the ADK development endpoints, and store keys securely.

Create a campaign, provide conversation instructions and approved business facts, and import sellers with JSON or a UTF-8 CSV containing `phone_number` and optionally `seller_name`. Phone numbers must be in E.164 format, such as `+919876543210`. Schedule times in the UI use the browser's local time. The API requires an ISO 8601 timezone offset. Calls and their available transcripts can be viewed or downloaded as CSV.

To enable dispatch, configure `EXOTEL_ACCOUNT_SID`, `EXOTEL_API_KEY`, `EXOTEL_API_TOKEN`, `EXOTEL_CALLER_ID`, `EXOTEL_STREAM_URL` (the public `wss` outbound-media URL), and `EXOTEL_STATUS_CALLBACK` (the public `https` status URL). `EXOTEL_API_BASE_URL` is optional; the existing `EXOTEL_BASE_URL` is also accepted when it is unset. Carrier callbacks and streams must also have trusted verifiers. For direct, non-proxied deployments only, `EXOTEL_DIRECT_SOURCE_NETWORKS` accepts comma-separated Exotel CIDR ranges; do not use this behind a tunnel or reverse proxy. The service refuses to schedule calls until both verifiers are configured. Source-network checks are not cryptographic authentication. Configure a trusted ingress or implement stronger carrier authentication before using a proxied deployment.

The polling worker runs in the application process and therefore requires an always-running instance and durable shared database; SQLite on an ephemeral container filesystem does not provide durable scheduling. Atomic call claims prevent a queued call from being dialed twice, and an uncertain provider response requires manual reconciliation. Pause prevents new reservations; a call already reserved for dispatch can still start. Reports contain carrier status, available timestamps, finalized transcripts and, when configured, a generated summary. Set `CALL_SUMMARY_MODEL` to a Gemini text model available to the configured project and region to enable summarization after the audio stream ends. Summary jobs are persisted and retried up to three times; reports show their status. Failed jobs can be retried through the API. Calls with no transcript have no summary. The worker must remain running. The UI and vendor API have not been validated against a real carrier deployment.

For Google sign-in, set `GOOGLE_SIGNIN_CLIENT_ID` to a Google OAuth web client ID and `VENDOR_GOOGLE_USERS` to a JSON object mapping each authorized Google account's immutable `sub` claim to a broker and explicit role, for example `{"google-subject-id":{"vendor_id":"vendor-a","role":"operator"}}`. Add the console's origin to the OAuth client's authorized JavaScript origins. Accounts are provisioned by an operator; there is no self-service enrollment or account management UI. Each Google ID token is verified against Google's signature and the configured audience before the subject is mapped. With `VOICE_PRODUCTION=true`, shared API keys and legacy role-less Google mappings are rejected even if configured. Sign-in and Cloud Run ingress configuration must be tested with the actual OAuth client and authorized origin before exposing the service.

### Broker campaign imports and estimates

Broker company users manage their campaigns in the console. Seller imports accept CSV and XLSX (legacy `.xls` files must be saved as `.xlsx` or `.csv`). Include `phone_number` in E.164 format; `seller_name` and `scheduled_at` are optional. Specify a timezone offset in each `scheduled_at`, for example `2026-12-15T10:30:00+05:30`. Calls are eligible only after both the campaign and seller times. Additional columns such as `city` or `services` are stored as seller data and provided to the conversation; the agent is told to treat them as data rather than instructions. Use text cells for phone numbers and dates in spreadsheets.

Brokers can enter a currency, an estimated fixed cost per attempted call, and an optional campaign budget in minor currency units (for example, paise for INR). New scheduled calls retain the configured rate at the time of reservation; historical calls without reservations use the current rate. They are not provider charges, invoices, or rate-card calculations. Scheduled calls reserve their estimated cost against the budget before dialing. The limit applies to these estimates, not actual carrier charges. Uncertain calls retain their reservations.

Set `VOICE_PRODUCTION=true` for a deployed service to block the ADK development routes and unauthenticated Exotel test sockets. This route restriction is not a substitute for configuring broker authentication and trusted carrier verification at ingress.

When a dial request has an uncertain outcome, check Exotel's records before reconciling it. The console can record that no carrier call was created; the API can also record a confirmed terminal carrier status and SID. A short evidence note is required, and the broker ID and timestamp are stored. Reconciliation does not redial or release the estimated budget reservation, and it cannot override a carrier update that arrived first. The audit records the verified Google subject when Google sign-in is used. Shared API keys identify only the key type, not an individual.

The worker also scans for dial attempts that have remained unbound for more than two minutes and marks them as uncertain for operator reconciliation. It never retries those calls automatically. A late provider response may still bind its SID while the call is unresolved; a response cannot attach a new SID after an operator has finalized a no-call reconciliation.

Google users can be assigned broker roles in `VENDOR_GOOGLE_USERS`: for example `{"google-subject-id":{"vendor_id":"gtmleads","role":"operator"}}`. `viewer` can read broker campaigns and reports; `operator` can manage campaigns and reconcile calls; `admin` also changes budgets. String mappings and shared development keys retain administrator access only outside production. Production requires explicit roles and rejects shared keys. Reconciliations made with Google sign-in record the verified subject; shared keys identify only the key type and cannot attribute actions to an individual. Membership is still configured by an operator through environment configuration rather than managed in the UI.

### Database migrations

Production mode checks the database migration revision on startup and refuses to start if it is missing or out of date. For a **new, empty** PostgreSQL database, set `CAMPAIGN_DATABASE_URI` to its `postgresql+asyncpg://` connection URL and run `uv run alembic upgrade head` before starting the service. Do not put credentials in source control. The container includes the migration files; run migrations as a separate deployment step, not concurrently on every application instance.

For an **existing** development database, back it up first. `uv run python -m scripts.adopt_campaign_schema` compares its schema against the current model and stamps it only if it matches. If the comparison reports differences, do not stamp it or point production at it; prepare and test an explicit migration. This adoption check is a baseline aid, not a substitute for reviewing the schema and restoring a backup in a staging environment.

The optional `tests/test_postgres_campaigns.py` integration tests require `TEST_POSTGRES_DATABASE_URI` pointing to an isolated, migrated PostgreSQL test database. They use fake carriers and must never be pointed at production data. Cloud backup policy, restore drills, database provisioning and production migration automation are still deployment work.

A local PostgreSQL 16 rehearsal covered CSV import, campaign scheduling, synthetic call results and report export, persisted budgets after reconnecting, concurrent workers, and summary-job recovery. A local `pg_dump`/`pg_restore` drill restored the test campaigns and migration revision. These checks do not validate Cloud SQL connectivity or its backup and restore procedures.

If a terminal call status was recorded but the process stopped before creating a summary job, the worker scans for missing jobs after a two-minute grace period. It can also requeue a previously empty transcript when text arrives later. This recovery depends on a terminal status from a verified callback or manual reconciliation; the grace period does not prove the transcript is complete. Check transcript completeness and carrier status before relying on a recovered summary.

On an ADK interruption event, the Exotel adapter discards unsent output, resets its output resampler and sends Exotel a `clear` event for buffered playback. This is covered with simulated audio events; interruption behavior still needs validation on a real, explicitly authorized test call before production use.

On an Exotel `stop` event, the adapter completes call cleanup and then sends a normal WebSocket close. Simulated streaming tests wait for this close so the test client does not cancel summary-job persistence during teardown. An abrupt disconnect or process termination can still interrupt cleanup; use the recovery and reconciliation paths described above.

### Cloud Run database preparation

Production mode requires an explicit `postgresql+asyncpg://` `CAMPAIGN_DATABASE_URI` and a schema at migration head; it will not fall back to SQLite. The single-project Terraform configuration has an **opt-in**, billable Cloud SQL PostgreSQL instance with automated backups, point-in-time recovery, deletion protection, a Cloud Run socket mount, and access to an existing Secret Manager secret. It defaults to `enable_campaign_database = false`. The proposed tier is zonal, not high availability; choose a tier and availability appropriate to the workload and review the cost before provisioning.

Before applying the opt-in configuration, select a project and region, create a Secret Manager secret identifier, and set `campaign_database_uri_secret_id` and (preferably) a pinned `campaign_database_uri_secret_version`. No secret value or database password is stored in Terraform. Provision the database instance and database first; create an appropriately privileged PostgreSQL user and secret version separately, then run and validate the migrations as a separate job through a trusted Cloud SQL connection before deploying the application. The secret must contain the full SQLAlchemy asyncpg URI for the Cloud Run socket, such as `postgresql+asyncpg://USER:PASSWORD@/voice_campaigns?host=/cloudsql/PROJECT:REGION:INSTANCE` (URL-encode credential characters). Do not put actual credentials in source control, logs, shell history, or Terraform state.

This configuration is preparation, not a complete production deployment: the initial service image is a placeholder, Google sign-in and Exotel ingress are not configured, the database user and secret version are not provisioned, and the Cloud Run/Cloud SQL connection and cloud backup restoration have not been validated. Applying the configuration creates billable resources and needs a reviewed plan. `terraform validate` checks syntax and provider schema, not deployment permissions or runtime behavior.

For the proposed Cloudflare carrier ingress, see [the staging design and verification checklist](docs/cloudflare-ingress.md). The optional `cloudflare` verifier mode checks an edge-injected origin token and separately configured callback and media source ranges. **It does not configure or verify Cloudflare WAF, private origin access, or Exotel IP ranges.** Keep carrier dispatch disabled until those controls have been configured and tested for the actual deployment.

The optional Terraform flag `enable_cloudflare_exotel_ingress` wires a Secret Manager origin token and separate source CIDRs into Cloud Run; it is **off by default** and does not set Cloudflare rules or secure the origin. Exotel's reported callback HMAC/Basic Auth contract has not been verified or implemented for this Voice AI endpoint. See [the ingress design](docs/cloudflare-ingress.md) before enabling any carrier traffic.

### Development quick-tunnel launcher

From the project directory, run `uv run python -m scripts.dev_tunnel`. The launcher starts a loopback-only application, a carrier-route-only local proxy, and a temporary Cloudflare quick tunnel. Once the public health check succeeds, it displays the local UI address and a newly generated local broker key. Alternatively, set `VOICE_DEV_BROKER_KEY` to 16–256 URL-safe characters before starting; the launcher will not print a key you supplied. The default separate development database is `data/quick-tunnel-dev.db`; use `--database`, `--app-port`, or `--tunnel-port` to change local settings.

This launcher explicitly clears inherited Exotel credentials and verifier settings for the application. **It cannot place real calls, and real carrier callbacks and media are rejected.** The public tunnel exposes only the health, callback and outbound-media paths; the latter two still require a verifier and therefore reject requests in this mode. The launcher sets the app's `EXOTEL_STREAM_URL` and `EXOTEL_STATUS_CALLBACK` from the newly assigned address but does not send them to Exotel. Synthetic proxy and launcher tests use a fake local carrier. Do not use this launcher as a production ingress or as proof of Exotel authentication.

Press Ctrl-C to stop the app, proxy and tunnel. If a child process exits or a public tunnel health check fails, the launcher stops the session. It also refuses to start the app when the temporary address cannot be discovered or does not become reachable within two minutes. Quick-tunnel DNS or network failures can prevent startup; `VOICE_DEV_DEBUG=1` adds diagnostic output. A named, protected ingress and verified carrier authentication remain necessary before any real calling.

### Simulated campaigns

Run `uv run python -m scripts.dev_tunnel --simulate` to start a **local-only** broker UI with a fake carrier. No Cloudflare tunnel, Exotel call, carrier callback or Gemini response is used. The launcher displays a local broker key unless `VOICE_DEV_BROKER_KEY` is supplied. Simulation uses a separate `data/simulated-campaigns.db`; it refuses an existing SQLite database that is not marked as a simulation database. The simulator is disabled in production and Cloud Run.

Connect in the UI, create a campaign, and upload `scripts/sample_sellers_simulated.csv` or enter a seller list through the API. Press **Run now**, then refresh results after a few seconds. Campaign and seller schedules and estimated budget reservations use the normal application logic. A `simulated_outcome` column can contain `completed`, `busy`, `no-answer`, or `failed`; missing or unrecognized values produce `completed`. Completed calls receive explicitly synthetic transcripts and summaries. All results and charges in this mode are simulated estimates, not real conversations or invoices. Use fake seller data.
