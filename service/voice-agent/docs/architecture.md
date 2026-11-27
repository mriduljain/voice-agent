# Voice platform architecture

This page explains how the voice platform works and what remains before a broker company can use it with sellers. For configuration and implementation details, see the [programmer guide](PROGRAMMER_GUIDE.md).

## Who uses the platform

A **broker platform** is a business such as GTMLeads that wants to contact sellers. A broker user creates a campaign, supplies a list of sellers and gives the agent instructions and approved business information. A campaign is a group of calls managed together, with its own schedule and optional budget.

The platform can be used through its campaign screen or through an **API**, an interface that lets another software system manage campaigns and retrieve results.

## How a campaign works

1. A broker user creates a campaign and adds conversation instructions and business information.
2. The user imports a CSV or XLSX file containing seller phone numbers. A seller can have an individual call time and extra information, such as city or services.
3. The user starts or schedules the campaign and can set an estimated cost per call and a budget. A call becomes eligible when both its campaign time and its seller-specific time have arrived.
4. When a call is eligible, the platform checks the budget and asks **Exotel**, the telephone service, to place the call. Exotel connects the seller's phone to the platform.
5. The platform passes conversation audio between Exotel and **Gemini Live**, Google's real-time voice model. It supplies the campaign's instructions and business information to the agent.
6. The platform records the call status and available conversation text. A configured summary model can produce a summary. Broker users can view results and download a CSV report.

```mermaid
flowchart LR
    Broker[Broker user or software] --> Campaigns[Campaign screen and API]
    Campaigns --> Records[Campaigns, schedules and reports]
    Records --> Worker[Scheduled call processing]
    Worker --> Exotel[Exotel telephone service]
    Exotel <--> Voice[Voice platform]
    Voice <--> Gemini[Gemini Live]
    Exotel <--> Seller[Seller's phone]
    Voice --> Records
```

**Costs shown in the campaign are estimates**, based on the rate entered by the broker. They are not Exotel invoices or actual provider charges. If the platform cannot tell whether a call was placed, it holds the call for review instead of automatically trying again.

## Keeping access and calls separate

Each broker's campaigns and reports are kept separate. Individual Google accounts can be assigned roles: viewers can read information, operators can manage campaigns, and administrators can also change budgets. Google sign-in still needs to be configured and tested for the deployed service. Currently an operator adds users through configuration rather than a user-management screen.

Exotel sends the platform call-status updates and a live audio connection. Before accepting either, the platform needs a trusted way to check that the connection is allowed. The code calls this check a **verifier**. The right check depends on how the service is hosted; a check designed for a direct connection cannot establish the source when traffic passes through a proxy or tunnel. The proposed Cloudflare setup needs additional configuration and validation before it can be trusted. See the [technical security checklist](cloudflare-ingress.md).

## What has been tested

- The campaign screen, scheduling, estimated budgets and reports have been exercised locally using simulated sellers and results. The simulator does not connect to Exotel or Gemini and does not place calls.
- A local PostgreSQL database rehearsal tested campaign data, scheduled calls, budget limits, multiple workers, recovery and a backup restore. This did not test a hosted database.
- An earlier, explicitly authorized test call connected Exotel and Gemini, and the user reported a successful conversation. It used a temporary setup; it did not validate the current production security or hosting design.
- A temporary public tunnel was tested with synthetic traffic. It is a development tool, not a protected production connection.

## What is left before production

1. **Host the service:** Select a Google Cloud project and deploy a staging environment with a durable database, backups and a reliably running scheduler. Verify migrations, recovery and a cloud backup restore. Hosting can incur charges.
2. **Set up broker access:** Configure and test Google sign-in and assign GTMLeads users their roles.
3. **Secure Exotel connections:** Set up a stable protected address, confirm Exotel's account-specific network and authentication details, and test the protections with synthetic traffic. A temporary tunnel alone does not provide these protections.
4. **Check operations and reports:** Configure and evaluate summaries, monitoring and alerts. Confirm whether GTMLeads needs actual carrier charges; the current budgets and reports use estimates.
5. **Run an authorized test call:** After the hosted setup is ready, validate audio, interruptions, call status, transcript and report using a number whose owner has explicitly agreed. Do this before any seller campaign.

The local tests do not authorize real seller calls. Detailed implementation and deployment instructions are in the [programmer guide](PROGRAMMER_GUIDE.md).

## Cloud hosting cost estimates

For the proposed Oregon deployment (`us-west1`), budget **about $122/month** for the current sizing with both services running continuously, or **about $36/month** if both run only during weekday business hours. These are USD list-price estimates checked November 26, 2026. The example uses 730 hours for an always-on month and 196 hours for a weekday-only month (22 weekdays × 8 hours, plus 20 hours for startup, maintenance and call completion).

| Monthly hosting component | How it is calculated | Always on | Weekdays only |
| --- | --- | ---: | ---: |
| Cloud Run, one instance with 1 vCPU and 4 GiB | `($0.000018 + 4 × $0.000002) × 3,600 × running hours` | $68.33 | $18.35 |
| Cloud SQL, zonal PostgreSQL Enterprise with 1 vCPU and 3.75 GiB | `($0.0413 + 3.75 × $0.007) × running hours` | $49.31 | $13.24 |
| Cloud SQL SSD and backups | `20 GiB × $0.17 + 10 GiB × $0.08`, assuming 10 GiB of billable backup usage | $4.20 | $4.20 |
| **Estimated subtotal** | Before free-tier credits and other charges | **$121.84** | **$35.79** |

If only Cloud Run follows weekday hours and Cloud SQL stays on, the subtotal is **$71.86/month**. The Cloud Run instance-based free tier can reduce these examples by up to **$5.22/month** if the billing account has its full allowance available. Extra Cloud Run instances, database growth, a temporary restore instance, and retained storage can raise the total. Allow separately for Cloud SQL IP charges where applicable, networking, builds and image storage, secrets, logging, and any paid Cloudflare or load-balancer resources required by the final ingress design. Exotel minutes and Gemini Live and summary-model usage are separate from hosting. [Cloud Run pricing](https://cloud.google.com/run/pricing) · [Cloud SQL pricing](https://cloud.google.com/sql/pricing)

### Keep staging costs low

- **For occasional testing**, start staging on demand and shut it down after each test session. For regular use, automate a weekday window such as 9 a.m.–5 p.m. in the team's chosen time zone, with time on both ends for startup and call completion. Google Cloud Scheduler can trigger the start and stop workflow. Two scheduler jobs cost up to $0.20/month before the billing account's three free jobs. [Cloud Run manual scaling](https://docs.cloud.google.com/run/docs/configuring/services/manual-scaling) · [Cloud Scheduler pricing](https://cloud.google.com/scheduler/pricing)
- **Start the database before the app.** Wait for Cloud SQL to be ready, then set Cloud Run to one manual instance so the in-process campaign scheduler runs between requests. After hours, set Cloud Run's manual instance count to zero, then stop Cloud SQL. Setting an autoscaling minimum of zero still allows incoming requests to start an instance. Stopping Cloud SQL saves compute charges while storage, backups and applicable IP charges continue. Verify backup completion with the chosen schedule. [Cloud Run manual scaling](https://docs.cloud.google.com/run/docs/configuring/services/manual-scaling) · [Start and stop Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/start-stop-restart-instance)
- **Allow time for calls to finish.** Stop new dispatches before shutdown and wait for active calls, status callbacks and pending summaries. While Cloud Run is disabled, the broker console and Exotel endpoints are unavailable. Verify how Exotel handles late callbacks before using scheduled shutdown with real campaigns, and check that queued calls resume within the intended calling window the next workday.
- **Start with one Cloud Run instance.** For synthetic staging, test whether a smaller Cloud Run memory allocation or shared-core Cloud SQL tier can handle campaign imports, migrations and the restore drill. Shared-core Cloud SQL tiers have no SLA. Use project-scoped billing alerts and review the first week's charges by service before increasing capacity. [Cloud SQL pricing](https://cloud.google.com/sql/pricing) · [Cloud Billing budgets](https://docs.cloud.google.com/billing/docs/how-to/budgets)
