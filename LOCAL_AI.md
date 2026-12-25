# Local Mac AI organiser

> Current as of 0.25.37. New verified ambiguous rips are queued on demand by default; the legacy weekly backlog option is disabled by default. See the latest on-demand review, TV catalogue and conversational assistant sections below. The original setup/validation notes describe earlier releases.

This adds `/local-ai` to Rip Manager. It talks to Ollama at `http://192.168.1.167:11434` using `adam-local:latest`. It uses the existing controller PIN session; unlock the main Manager page before opening the organiser. No additional account or cloud API key is required.

## Setup after installing this branch

1. Use the normal AD53 updater after the change is merged and released. No changes to Rip Nodes are needed.
2. Keep the Mac awake and Ollama running. Reserve the Mac's IP in UniFi so it stays stable.
3. Open **AI Organisation** from Settings or the main menu, or `/local-ai` on the Manager address.
4. Save the Mac address and model, then press **Test Mac connection**.
5. Select one archived disc, create a preview, inspect the renames, and apply it. **Undo file changes** reverses the recorded renames if the files have not since changed.
6. Leave the legacy weekly backlog option off unless explicitly wanted; newly verified ambiguous rips use on-demand review by default.
7. Enable **Automatically apply evidence-backed plans** if desired. Ambiguous plans remain available for review. Failed or unavailable AI connections are recorded in the recent activity for attention.

## What it does

The Mac receives filenames, title, recorded season/disc, sizes and durations. It receives no video bytes. AI proposes feature/episode/extra/unknown roles; application code constructs paths within each existing archived folder. Existing source data and file-change records are retained.

Automatic eligibility is deliberately independent of model confidence:
- Explicit `SxxExx` numbers are preserved in TV names and Season folders.
- Clearly named extras can be moved under `extras` without inventing a content title.
- A single movie video at least 45 minutes long can receive the recorded title and year.

Multiple unknown movie tracks, unidentified TV episodes, conflicts and files with paired sidecars require review or further identification. The organiser does not watch video, infer episode identities from track order, deduplicate, delete media, or move titles between library roots. Music/audiobook tracks remain handled by existing workflows. Plans are limited to 20 videos per disc so they fit the small local model; large sets require smaller disc folders. The weekly pass processes at most 20 previously unprocessed folders, so existing backlog progresses over subsequent weeks.

Renames use hard links followed by unlinking the old name, keeping media bytes unchanged and refusing overwrites. The archive filesystem must support hard links within each disc folder. Unsupported filesystems stop the plan and leave the source available. A durable journal is written before each move under `/data/local-ai`. A crash between link and unlink can leave both names; this is reported for manual recovery rather than deleting an unverified copy. Never clear `/data/local-ai` while a plan needs undo or recovery.

## Deployment status

The organiser is included in the current repository release. Verify the installed Manager version with `/api/info`; source changes alone are not evidence that a particular deployment has been updated. The verified Mover remains independent.

## Validation

21 new tests cover byte-preserving apply/undo, stale previews, controller authentication, refusal of overwrite/link escapes, subtitle pairing, ambiguous tracks, explicit episode numbering, cut labels, model path injection and weekly idempotence. The full suite on this Mac reports 163 passes and five failures; the untouched base reports 142 passes with the identical five failures (case-insensitive audiobook directory tests and inability to write container mounts). Linux CI passes all 168 Python tests; browser and Compose checks remain the deployment gate. JavaScript syntax and existing confirmation/action tests pass. A synthetic three-file request was exercised on the real Mac model; it misclassified a labelled trailer, which is why explicit filename evidence overrides model role guesses. No live archive files were used.

## AI Node naming

The default AI Node is **AI Node 1 — MacBook M1**. Its editable name, address and model are saved together. Rip Nodes read discs; the AI Node runs inference; Rip Manager validates plans and carries out file changes on Byte-Me. The organisation feature is labelled **AI Organisation**. This release configures one AI Node; it does not add multiple-node routing.

## On-demand review (v0.25.31)
Newly completed verified optical rips that cannot be matched using deterministic track evidence or exact catalogue metadata create one persistent AI proposal request. Clear movie and confirmed special publication skip the model. The Mover remains independent; ambiguous movies and TV are kept in Intake/Review, sources retained. The AI only proposes evidence-backed filenames, never publishes an uncertain disc. Its recent activity appears in AI Organisation. No historical backlog is swept unless the legacy weekly option is deliberately enabled. The default on-demand setting is on; the weekly backlog option is off. If the M1 is unavailable the request needs attention; it is not retried indefinitely.

### Ordinary TV discs (0.25.32)

When a newly verified TV disc needs identification, the manager consults the keyless [TVmaze public API](https://www.tvmaze.com/api) for an exact series name, premiere year and season; if the disc remains ambiguous, the local model receives the episode list and any available alternate DVD order as additional advisory context. TVmaze catalogue data is provided under CC BY-SA with attribution. Only public title metadata is sent to the catalogue; media content and local paths stay on the local network. An exact embedded episode title or explicit SxxEyy identifier and unique runtime evidence can trigger source-preserving publication; raw MakeMKV track numbers, same-length episodes and DVD ordering alone cannot. When evidence remains insufficient, the AI Organisation page lists verified discs and lets an operator match every track using its runtime, catalogue titles and exact-edition Google search link. Verified publication is previewed first, checks for conflicts and records the evidence and file hashes, and retains all original files. No weekly sweep or model-based speculative publication is enabled.

### Conversational Rip Assistant (0.25.33)

Open Rip Manager → Rip Assistant. The existing PIN lock and authenticated session are required. Ask for progress, describe an inserted disc or attach up to two case photos. Local vision transcribes the case, valid barcodes use the existing public catalogue lookup, and the local text model returns a constrained intent. The controller checks the exact live drive, refuses active jobs or conflicting pending intakes, and previews every hardware command for a five-minute one-time confirmation. No arbitrary shell, download, cancel, delete, system or account actions. A user-supplied title or disc label is still checked by the human at confirmation.

Discord is disabled until the owner explicitly configures a dedicated bot token, server ID, private channel ID, and owner user ID from the settings page. Create the bot in the official Discord developer portal, enable Message Content Intent, invite with only View Channel, Read Message History and Send Messages, and deny @everyone access to the channel. Never grant Administrator. The bot ignores all other messages, servers, channels and users; case attachments are fetched only from the approved user's message, then processed by the selected private local Ollama endpoint. Optional status notifications send only new completed/failed rip/transfer events to this specific private channel. Bot tokens are never returned by the API. Use a new bot rather than reusing a downloader token to avoid conflicting gateway sessions. Server and Mac model URLs can be separately set, only private IPs allowed; no cloud model configured by default.

### Natural Rip Assistant (0.25.34)

The assistant now separates conversational questions from disc/control requests. It answers briefly in plain English from recent, timestamped rip and transfer records; follow-ups use bounded, owner-scoped text memory for up to 24 hours. Photos and confirmation codes are not retained as conversation history. Say **forget chat** to clear that conversation without changing jobs or media. The assistant only covers ripping, transfers, identification and Jellyfin; use a separate channel for general chat. Explicit physical actions still require a fresh, single-use confirmation and unchanged live drive identity.

In Assistant → Local AI and Discord settings, set the time zone (for example, Europe/London). To verify that a movie or episode is actually indexed, enter Jellyfin's private IP/port and click Connect Jellyfin. Approve the Quick Connect code using an ordinary non-admin Jellyfin account, then Check approval. Rip Assistant only reads bounded movie/episode metadata and reported library dates; it never plays, scans, deletes or modifies Jellyfin. A successful transfer is not proof of indexing, and an indexed series is not proof of all disc episodes. Disconnect removes the local access token; revoke the client session in Jellyfin if needed. Never share the authentication token in Discord.
