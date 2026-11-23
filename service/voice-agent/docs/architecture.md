# Voice Platform Architecture

This document is the maintained architecture record for the voice platform. Update it after each implementation milestone. The detailed teaching guide remains in `docs/PROGRAMMER_GUIDE.md`.

## Current implementation status

GTMLeads and similar customers are **broker platforms**. Broker users can use the campaign console and `/vendor` API to create campaigns, configure business context, import CSV/XLSX seller lists, schedule calls, and inspect reports. Seller-specific schedules and additional fields are persisted. Scheduled dispatch claims calls atomically and reserves estimated cost against a configured campaign budget. These are estimates, not carrier invoices.

Google identities can be mapped to broker roles (`viewer`, `operator`, `admin`); production mode rejects shared development keys and role-less mappings, and blocks development routes. Exotel outbound calls, verified status callbacks, and media correlation are wired to the campaign records. Verifiers must be configured separately: the direct-peer verifier is not suitable behind a proxy or tunnel. An optional Cloudflare origin-token and source-range verifier is implemented, but depends on verified edge WAF and origin isolation. A separate synthetic quick-tunnel test verified dynamic URL transport without calling Exotel. A development launcher can capture a temporary URL while explicitly disabling outbound dialing and carrier verification. Its separate local simulation mode uses a marked SQLite database and a fake carrier to exercise scheduling and reports without real calls; see the README and `docs/cloudflare-ingress.md`. The existing user-validated call exercised an earlier temporary setup, not the current production configuration.

The adapter sends an Exotel playback clear and drops locally buffered audio on an ADK interruption. On a normal stop it closes the WebSocket after call cleanup. These behaviors have only been tested with simulated streams. Finalized transcript events can be saved, and summary jobs persist with bounded retries when a summary model is configured. A delayed worker scan can recover missing jobs after a recorded terminal carrier event, but the grace period does not guarantee transcript completeness. Stale unbound dial requests are held as uncertain and can be reconciled manually without automatic redial. The worker currently runs in the application process, and SQLite is the default local database. Alembic supplies a versioned baseline, and production startup requires an explicit PostgreSQL URI and a database at migration head. An opt-in Cloud SQL configuration is prepared but not deployed or cloud-validated. Local PostgreSQL tests exercise concurrent workers and summary-job recovery. See `README.md` for configuration and operational limitations.

**Before production:** validate Google sign-in with the actual OAuth client; protect and validate the Exotel ingress; provision durable shared storage and backups, validate migrations in staging, and provide a reliable worker; validate estimates against real billing and provide the desired charge reporting; configure and evaluate a working summary/judge model; test recovery, multi-worker behavior and PostgreSQL; and run an explicitly authorized end-to-end test before seller campaigns. No real seller calling is authorized by the local tests.

The milestone sections below are historical records of development at the time they were written. Statements such as “not yet implemented” in those sections do not necessarily describe the current implementation; use this section and the README for current status.

## Architecture scope

This platform supports both browser and telephone conversations:

- A browser can use microphone/speaker audio directly or trigger an outbound telephone call.
- GTMLeads or another business can request outbound calls through a VA Call API.
- Exotel owns the telephone connection and streams telephone media over WebSocket.
- Gemini Live generates and receives conversation audio through the shared application runtime.
- VA Business Tools and VA Business Configuration supply approved instructions and enforce business rules.
- The conversation runtime can save transcripts and call outcomes for later reference.

```text
Browser / GTMLeads UI
           |
           v
      VA Call API
           |
           v
VA Exotel Adapter -> VA Conversation Runtime -> Gemini Live
           |                    |
           v                    v
       Exotel            VA Tools / Config / Results
           |
           v
    Seller's phone
```

A reusable product boundary is the **VA Conversation Runtime**. It should remain independent of Exotel-specific WebSocket messages so other carriers can be added later.

## Milestone 1 — Per-call Exotel-to-ADK Live streaming skeleton

**Status:** Implemented; focused tests pass.

**Validated locally:** Text echo, media fallback behavior, PCM16 helpers and dynamic resampling.

**User-validated:** Gemini audio played clearly on a real Exotel call after the PCM16 and 3,200-byte framing corrections.

**Not yet validated:** Full multi-turn telephone behavior, browser-triggered outbound calls, Cloud Run WebSockets, interruptions, transcripts or tool execution.

### Mental model

A phone call has two jobs: **move audio** and **conduct the conversation**.

- Exotel owns the telephone connection and sends audio as a WebSocket stream.
- `app/exotel_adapter.py` translates Exotel audio into Gemini input and Gemini output back into Exotel media.
- `app/voice_runtime.py` owns the Gemini conversation for exactly one call.
- The shared FastAPI application owns the runner, agent and session services used by every call.

In other words:

```text
Exotel ⇄ carrier adapter ⇄ per-call ADK runtime ⇄ Gemini Live
                         ↑
                 shared agent/runner
```

### Architecture diagram

```mermaid
flowchart LR
    Browser[External: Browser<br/>microphone and speakers]:::external
    GTM[External: GTMLeads UI / API client]:::external
    Exotel[External: Exotel]:::external
    Phone[External: Seller telephone]:::external
    Gemini[External: Google Gemini Live]:::external

    VAAPI[VA Call API]
    VABROWSER[VA Browser audio endpoint]
    VAEX[VA Exotel adapter]
    VACONV[VA Conversation runtime]
    VARUN[VA ADK runner]
    VATools[VA Business tools]
    VAConfig[VA Business configuration]
    VAResults[VA Transcripts and call outcomes]

    Browser -->|microphone and speaker audio| VABROWSER
    GTM -->|outbound call request| VAAPI
    VAAPI -->|open or request call| VAEX
    VAAPI -->|status and callback| VAResults

    Exotel -->|authenticated media WebSocket| VAEX
    VAEX -->|carrier audio| VACONV
    Phone -->|telephone audio| Exotel

    VACONV -->|live session and queue| VARUN
    VAConfig -->|instructions and approved information| VATools
    VATools -->|tool requests and results| VARUN
    VARUN -->|audio and text events| Gemini

    Gemini -->|audio and text events| VARUN
    VARUN -->|ADK events| VACONV
    VACONV -->|carrier media| VAEX
    VAEX -->|telephone media| Exotel

    VACONV -->|transcript and outcome events| VAResults

    classDef external fill:#fff3cd,stroke:#9a6700,color:#000
```

## Component responsibilities

- **VA Call API** — receives outbound-call requests and reports call status or callback results.
- **VA Browser audio endpoint** — connects browser microphone/speaker audio to the conversation runtime.
- **VA Exotel adapter** — translates Exotel WebSocket events and carrier media into calls that the conversation runtime can process.
- **VA Conversation runtime** — owns live call state and combines carrier transport, ADK events and audio conversion.
- **VA ADK runner** — runs the shared agent definition with Gemini Live and registered tools.
- **VA Business tools** — execute registered ADK actions and enforce business authorization and rules.
- **VA Business configuration** — supplies approved business information and configurable instructions.
- **VA Transcripts and call outcomes** — stores conversation text, call status and final outcomes for later reference.
- **Exotel** — external carrier that establishes telephone calls and streams Base64 PCM16 audio at the configured sample rate.
- **Google Gemini Live** — external model that generates and receives real-time audio and text events.
- **GTMLeads / API client** — external business UI or service that triggers and observes calls.

## Shared versus per-call state

Shared by the application process:

- `app.state.runner`
- `app.state.agent_app_name`
- ADK agent/app definitions
- Session and artifact service instances

Owned by a browser or telephone call:

- Browser WebSocket/audio stream or Exotel WebSocket and stream ID
- ADK `user_id` and `session_id`
- `LiveRequestQueue`
- Carrier and PCM resampling state
- Outbound audio buffer
- Gemini/ADK event-consumer task
- Call logs, transcript and outcome state

The existing implementation creates this per-call state for Exotel. Browser and outbound-call orchestration remain pending.

## Audio call lifecycle

### Telephone call — Milestone 1 implementation

```mermaid
sequenceDiagram
    participant EX as Exotel
    participant VAEX as VA Exotel adapter
    participant VACONV as VA Conversation runtime
    participant VARUN as VA ADK runner
    participant GEM as Gemini Live

    EX->>VAEX: WebSocket connect
    EX->>VAEX: start with stream SID
    VAEX->>VACONV: create call runtime
    VACONV->>VARUN: create distinct ADK session
    VACONV->>VARUN: start run_live with LiveRequestQueue

    loop While call is active
        EX->>VAEX: Base64 PCM16 media
        VAEX->>VACONV: 16 kHz PCM16
        VACONV->>VARUN: realtime audio queue item
        GEM-->>VARUN: live audio event
        VARUN-->>VACONV: ADK event
        VACONV->>VAEX: 24 kHz PCM16
        VAEX->>EX: Base64 PCM16 media frames
    end

    EX->>VAEX: stop or disconnect
    VAEX->>VACONV: end call
    VACONV->>VARUN: cancel event task and close queue
    VACONV->>VARUN: delete call session
```

### Browser and outbound-call surfaces

- **Browser conversation:** the browser sends microphone audio to the VA browser audio endpoint, which uses the VA conversation runtime and shared VA ADK runner.
- **Browser-triggered telephone call:** the browser or GTMLeads UI/API client first requests an outbound call through the VA Call API. The call remains independent of the browser session after initiation.
- **Outbound call transport:** the VA Exotel adapter opens and manages the carrier call, while the VA conversation runtime continues the Gemini Live conversation.
- **Results:** transcripts and call outcomes are produced after or during the call and stored in VA transcripts/call-outcome references.

These browser and outbound-call surfaces are part of the target platform but are not implemented by the current Exotel skeleton.

## Milestone 1 accomplishments

- **Each phone call gets isolated state**

  - Its own ADK session, `LiveRequestQueue`, resampling state, audio buffer and background task.
  - Concurrent calls no longer share conversation state.

- **Exotel audio enters Gemini Live**

  - Base64 PCM16 audio is decoded.
  - Carrier-rate PCM is resampled to 16 kHz PCM.
  - PCM is sent to Gemini through `LiveRequestQueue`.

- **Gemini audio returns to Exotel**

  - ADK events are consumed in the background.
  - 24 kHz PCM is resampled to Exotel's configured carrier rate.
  - PCM16 is framed and Base64-encoded for Exotel media events.

- **Cleanup is scoped to one call**

  - ADK tasks and queues are cancelled or closed on disconnect, `stop`, or failure.
  - The session is deleted when the session service supports deletion.

- **The carrier remains separate from agent logic**

  - `app/exotel_adapter.py` handles carrier protocol and audio framing.
  - `app/voice_runtime.py` manages ADK sessions and Gemini Live events.
  - The existing agent instructions and business configuration remain unchanged.

- **The smallest runtime skeleton is now complete**

  - It supports the intended architecture, but it still needs real end-to-end and interrupt testing.
  - It does not yet send a live greeting or establish browser-triggered outbound calls.

## Remaining pending work

- Verify real incremental Gemini Live audio through Exotel.
- Verify ADK session creation and event streaming with the shared application runner.
- Add interruptions and stale outbound-buffer clearing.
- Add partial/final transcription handling.
- Add tool execution and call-outcome configuration.
- Add browser/API outbound-call initiation.
- Add bounded buffering/timeouts and production logging policies.
- Add Cloud Run and Exotel production validation.

## File changes for Milestone 1

### New files

- `app/voice_runtime.py` — per-call ADK Live session and `LiveRequestQueue` runtime.
- `app/telephony_audio.py` — stateful PCM16 resampling.
- `tests/test_telephony_audio.py` — PCM and resampler unit tests.
- `docs/PROGRAMMER_GUIDE.md` — teaching guide for architecture and Python concepts.
- `docs/architecture.md` — maintained architecture and milestone record.

### Modified files

- `app/exotel_adapter.py` — replaced static greeting playback with the per-call transport skeleton and concurrent ADK event consumption.
- `tests/test_exotel_adapter.py` — updated the media transport test to the no-runner fallback behavior.

## Validation record

The focused command currently used:

```bash
uv run pytest tests/test_exotel_adapter.py tests/test_telephony_audio.py -q
```

Observed result: `5 passed, 1 warning`.

This validates local text/media fallback and audio helper behavior. It does not validate live telephony or cloud deployment.

## Milestone 2 — Campaign and outbound call records

### Planned outbound call flow

1. The business approves a campaign and creates a queued call for a seller.
2. Our service claims the queued call, then asks Exotel to call the seller. It saves Exotel's call ID on the record.
3. When Exotel opens the audio WebSocket, our adapter finds the same call record and loads the approved context for the conversation.
4. The adapter starts a separate Gemini Live session for that call. Audio flows between the seller's phone, Exotel, the adapter and Gemini.
5. Exotel sends status updates separately from audio. Our service records the outcome and closes the live session when the call ends.

The audio connection and status updates can arrive before or after the response to the original call request. We need a stable ID created before dialing, so all three can find the same record. A status update must not undo a later status when messages arrive out of order.

**Next steps:** build and test the call lifecycle and ID matching; add the Exotel request using a fake service in tests; connect the media stream and status updates to the record; then test one real call when authorized. Creating a queued record alone does not place a call.

**Current progress:** The store can reserve a queued call once and associate an Exotel call ID without replacing a different ID. This is local groundwork; outbound dialing, status callbacks and loading call context into Gemini are not yet connected.

### Next feature: start a call from the web

The planned web screen will let an authorized user select an approved campaign and ask to call a seller. Our server will ask Exotel to dial the seller's phone. When the seller answers, Exotel will connect the audio stream to our server, which starts the Gemini conversation.

For development on a laptop, a running Cloudflare tunnel can give Exotel a public address that forwards the connection to the local server. The laptop server and tunnel must both stay running, and the Exotel request must use the current public address. A hosted server can later replace the laptop and tunnel.

The first part of this feature is a small Exotel client. Its tests use a pretend Exotel service to check the request and response without calling a phone. The web screen, call button, status handling and live connection to campaign records are still to be built.

The local call service now connects a queued record to that client. It reserves the record before asking for a call and saves the returned Exotel ID. If the request's result is uncertain, the record is held for review instead of automatically trying again. This service is tested with a pretend client and is not connected to a web endpoint yet.

The store can now record an answered or finished call and its stream ID, while protecting a finished call from late updates. This matching is tested locally. Exotel callbacks and audio streams are not yet connected to it: we must first verify how our call ID reaches the stream and how to authenticate both incoming connections.

The local callback and outbound audio endpoints can match simulated Exotel events to a call record, including an update that arrives before the dial request returns. Both new endpoints reject connections unless a verifier is configured; only a test verifier exists today. Checking that real updates come from Exotel remains necessary.

A local test now follows one call from the queued record through a pretend Exotel request, status update, audio connection and completed status. The test uses a pretend carrier and an audio echo; it does not start Gemini or call a phone.

For an approved outbound call, the adapter now prepares the campaign name, business name and seller name for that call's conversation. A separate local test checks that these details reach a pretend conversation runtime. Real Gemini behavior with this context is still untested.

Exotel's public documentation describes the outbound call and two-way audio flow we need. We still need to confirm that this account can use that particular API, how our call ID reaches the audio stream, and how Exotel verifies the source of callbacks and streams. The programmer guide records the details and links. The earlier successful audio test shows that a Voicebot stream worked; it does not establish access under the new plan.

An answered test call on the existing account confirmed that Exotel passes the `call_id` URL parameter into the stream's custom parameters. The client can also read the XML response observed during testing. Both endpoints still require a real, trusted verifier before use.

A user-authorized outbound test then used a temporary campaign, Exotel and Gemini Live. The server matched the stream to the call record, moved audio in both directions and recorded the call as completed. The user reported that the conversation worked perfectly. The temporary server and tunnel were stopped. The test used an isolated, hard-to-guess URL rather than a production Exotel verifier.

The call API now has a start action tested with a pretend carrier. It is disabled unless an authorization check and outbound service are configured. A direct-connection source check is also available, but it is not suitable for a Cloudflare tunnel: the laptop sees the tunnel, not Exotel, as the immediate connection. For laptop testing we must first set up and verify source restrictions at a trusted Cloudflare entry point and get Exotel's current source ranges. No real verifier or web call button is configured yet.

### Sub-milestone 2.1 — Campaign persistence and reporting foundation ✅

**Status:** Implemented and locally tested.

This sub-milestone provides the **campaign approval and reporting plumbing**. It does **not** initiate an Exotel call.

It currently supports:

- Creating campaign records.
- Approving a campaign before calls may be added.
- Creating individual queued call records for approved campaigns.
- Listing call records newest-first for future admin/report views.
- Storing the fields needed to correlate and report real calls later.

It does not yet:

- Dial a seller through Exotel.
- Upload or validate seller spreadsheets.
- Authenticate Gmail administrators.
- Receive real Exotel status callbacks.
- Record live transcripts or outcomes.
- Generate or download an XLSX report.

- **Campaign records are isolated from live media**

  - Campaign approval is stored separately from individual calls.
  - A call can only be created after campaign approval.

- **Call records support operational reporting**

  - Seller name and normalized phone number are stored.
  - Exotel call SID and media stream SID fields support correlation.
  - Status, timestamps, transcript, outcome, trace URI and error fields are modeled.
  - Calls are returned newest-first for future report and admin views.

- **Local SQLite is the first storage implementation**

  - Async SQLAlchemy and `aiosqlite` require no Redis or separate database service.
  - `CAMPAIGN_DATABASE_URI` permits a later PostgreSQL/Cloud SQL URI.
  - This implementation does not dial a seller or require Exotel credentials.

- **Campaign API is server-side**

  - Create and approve campaigns.
  - Create queued calls only under approved campaigns.
  - List calls in reverse chronological order.

### Remaining Milestone 2 work

- Spreadsheet upload and seller validation.
- Gmail OAuth and company authorization.
- Exotel REST outbound-call initiation.
- Live call-ID to media-stream correlation.
- Status callbacks and completion lifecycle.
- Transcript, trace, outcome and XLSX report generation.
- Admin download endpoints and UI.
