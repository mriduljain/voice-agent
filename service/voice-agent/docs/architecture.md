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
