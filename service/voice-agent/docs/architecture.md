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

For low-traffic staging in Oregon (`us-west1`), estimate **$3/month for two hours per weekday** or **$58/month for 24/7 availability** when the billing account's free Cloud Run usage is available. One Cloud Run instance keeps the campaign scheduler running while staging is open and serves the broker console and Exotel's live audio connection. Cloud SQL preserves queued calls, transcripts and reports between sessions. The comparison uses 22 weekdays, or 44 billable hours, and 730 hours for an always-on month. Prices are in USD and were checked November 26, 2026.

| Monthly cost | Calculation | 2 hours per weekday | 24/7 |
| --- | --- | ---: | ---: |
| Cloud Run compute | One instance with 1 vCPU and 1 GiB at a standard rate of $0.072/hour. The amounts shown apply Google's free monthly usage. | $0.00 | $47.34 |
| Cloud SQL compute | Zonal PostgreSQL Enterprise `db-f1-micro` at $0.0105/hour | $0.46 | $7.67 |
| Database disk and backups | 10 GiB SSD × $0.17 plus 10 GiB of billable backup storage × $0.08 | $2.50 | $2.50 |
| **Estimated monthly total** | Totals rounded to the nearest dollar | **$3** | **$58** |

Cloud SQL compute costs **$0.105 for one five-day week** (2 hours × 5 days × $0.0105/hour). In the 22-weekday month shown above, it costs **$0.462** (2 hours × 22 days × $0.0105/hour). Disk and backups are billed separately throughout the month. [Cloud SQL pricing](https://cloud.google.com/sql/pricing)

Google includes 240,000 vCPU-seconds and 450,000 GiB-seconds of memory usage each month at no charge for instance-based Cloud Run. Projects on the same billing account share those amounts. If the account has enough free usage remaining, all 44 hours of Cloud Run are covered and the standard **$3.17** charge drops to **$0.00**. At 730 hours, applying the entire month's free usage reduces the standard **$52.56** charge to **$47.34**. If other workloads have already used all the free usage, the hosting totals are about **$6** and **$63**, respectively. [Cloud Run pricing](https://cloud.google.com/run/pricing)

### What the estimate assumes

- **Use one Cloud Run instance and a small database.** The estimate assumes the app fits in 1 GiB and the shared-core database handles the staging workload. Verify both with a representative import and call test before relying on that sizing. The shared-core database has no Cloud SQL SLA. Use a private database IP with Cloud Run Direct VPC egress to avoid a public database IPv4 address and a continuously billed VPC connector. [Cloud SQL pricing](https://cloud.google.com/sql/pricing) · [Cloud Run Direct VPC egress](https://docs.cloud.google.com/run/docs/configuring/vpc-direct-vpc)
- **Stop both services outside the two-hour window.** Start Cloud SQL first, then set Cloud Run to one manual instance so its campaign scheduler runs between requests. Allow calls, callbacks and summaries to finish, scale Cloud Run manually to zero, then stop Cloud SQL. Disk and backup charges continue. Any startup and shutdown time outside the two-hour window adds billable hours. Verify that backups complete and that the carrier can handle callbacks arriving when the service is closed. Two Cloud Scheduler triggers fit within the billing account's three free jobs if those slots are available. [Cloud Run manual scaling](https://docs.cloud.google.com/run/docs/configuring/services/manual-scaling) · [Start and stop Cloud SQL](https://docs.cloud.google.com/sql/docs/postgres/start-stop-restart-instance) · [Cloud Scheduler pricing](https://cloud.google.com/scheduler/pricing)
- **Keep ancillary usage low.** The estimates assume minimal build, image registry, secrets, logs, and data transfer usage. Any charges for those services, temporary restore resources, and the final protected Exotel ingress are additional. Gemini and Exotel usage are excluded.
