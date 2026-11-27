# Voice agent platform

This platform helps broker companies, such as GTMLeads, organize campaigns in which an AI voice agent calls sellers. Broker users can create campaigns, provide business information and conversation instructions, import seller lists, schedule calls, and review results.

**Status:** The campaign workflow can be tried locally with simulated calls. A previous test confirmed a real Exotel and Gemini conversation in an earlier setup, but the current deployment and its security have not been validated for production. Do not run seller campaigns until the remaining work in [architecture and readiness](docs/architecture.md#what-is-left-before-production) is complete.

## Try a simulated campaign

The simulator runs on your computer. It uses fake sellers and synthetic results; it does not call a phone number or connect to Exotel or Gemini.

1. Install the project dependencies with `uv sync` if they are not already installed. You need Python and [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Start the simulator:

   ```bash
   uv run python -m scripts.dev_tunnel --simulate
   ```

3. Open the local UI address printed in the terminal and connect using the broker key shown there. If you set `VOICE_DEV_BROKER_KEY` yourself, use that value instead.
4. Create a campaign and upload [the sample seller list](scripts/sample_sellers_simulated.csv). Select **Run now**, wait a few seconds, and refresh the results. You can download the report from the campaign.
5. Press `Ctrl-C` in the terminal when finished.

The sample produces completed, busy, and no-answer results. The simulator keeps its data separately in `data/simulated-campaigns.db`. Its summaries and charges are synthetic; they are not real conversations or invoices. Use fake seller information.

## What broker users can do

- Create and track campaigns through the console or API.
- Add conversation instructions and approved business information.
- Upload seller lists as CSV or XLSX, with optional per-seller schedules and other details. Older `.xls` files must first be saved as `.xlsx` or `.csv`.
- Set a campaign budget based on an estimated cost per attempted call. These amounts are estimates, not Exotel charges.
- Review call status and available transcripts and summaries, and download a CSV report.

A scheduled seller is eligible only after both the campaign time and the seller's own scheduled time. The programmer guide explains the file format, configuration, and current limitations.

## Documentation

- [Architecture and readiness](docs/architecture.md) explains how the platform fits together, what has been tested, and what remains before production.
- [Programmer guide](docs/PROGRAMMER_GUIDE.md) covers configuration, API access, local development, migrations, and deployment details.
- [Cloudflare ingress checklist](docs/cloudflare-ingress.md) describes the security work needed before Exotel can connect to a hosted service.

Cloud hosting and a stable, protected connection for Exotel still need to be configured and tested; they may incur charges. An explicitly authorized test call is required before calling sellers.
