# Optional disc queue

Open **Disc Queue** from Rip Remote's navigation menu. It is off by default.
Add a film, a TV season's disc range, or paste multiple series and discs in
one batch. Each disc is stored separately in SQLite, with the complete rip
metadata (title, year, type, season, disc, barcode, author/artist and narrator
where applicable). Episode ranges and exact disc labels are optional operator
evidence; a printed case UPC is not invented, and an episode range is not
proof of which individual video track corresponds to each episode.

Enable the queue when the stack is ready. The next queued disc is reserved
for a positively empty/open, online, enabled physical drive. An existing
manual intake or active job is never overwritten. The dashboard identifies
the reserved disc and broadcasts a swap event. The configured private Discord
channel and Home Assistant notifier also receive the next disc information
when their existing notification settings are enabled. Queue activation does
not broaden any notification destination or change the node's drive mapping.

Insert the exact disc shown, then press **Confirm correct disc & start**.
The manager checks live media state and an exact expected label, if one was
provided. Concurrent taps cannot submit duplicate starts. The existing node
admission, storage protection, verification and mover remain authoritative.
Rip complete is not the same as Jellyfin published. Failed or uncertain
starts remain visible and never silently consume the next queue item.

Pause with the toggle to return unconfirmed reservations to the queue.
Existing active rips continue. Use Move to front, Return to end, or Skip
to change the stack. Skipping keeps queue history and removes no media.
Uncertain requests must be reviewed and the tray emptied before release.
There is no fixed total queue limit; add batches of up to 500 and browse
50 per page. The built-in simulator never receives physical disc assignments.

For a batch, use tab-separated or pipe-separated rows in the order:
title | year | type | season | disc(s) | episodes | barcode | expected label | creator | narrator.
Use a disc number or range such as 1-6 or 1,3,4. Individual episode ranges
and exact volume labels must be supplied per disc, not shared across a range.
All nonblank optional fields should come from the physical edition.

## Integration
This branch is based on the outage recovery branch and retains the existing
display alias (Ex), native mobile layout fixes, and canonical TV-title fix.
Apply only when no optical rips, transfers or AI publications are active.
Back up live and persistent source and perform a consistent SQLite database
backup first. For an existing SSD-guarded installation use the exact
previously staged integrated mover, drain, db and poller preimages; do not
replace a locally customized mover with the generic branch version.
The queue migration adds its own table/indexes and defaults to disabled.
No existing rip jobs or pending assignments are modified by installation.

Tests: isolated SQLite, simulated node responses, FIFO/parallel assignment,
manual mode, multi-series batches, duplicate prevention, positive tray state,
wrong label, double confirmation, failed/uncertain starts and exact outage
recovery binding. The browser fixture covers phone and desktop and must be
run in an environment with a working Chromium executable.

### Exact staged preimages and candidate SHA-256

| File | Preimage (recovery/Ex staged) | Candidate |
|---|---|---|
| `app/db.py` | ad1a8f246d55a458c1b769907f93a4c5e3f6c8f6e69eaccb5018d7c0fab1a707 | 0329fc0722323f2c888f469ef36b2e3705a100017a56c077e693e579fe163b6e |
| `app/poller.py` | bf13c9f458044f6c2703397e03bb9d5cafff3f7bb6ae0a72b055144b77b9255d | f79309e6934fc5cce9f059989999e5de482d32085c19069e4a261ac88d65c432 |
| `app/main.py` | e5e0ffdfe8a0e7faee308c89505aade249730752d0edf8906220ff595879e554 | f938fda7b668cd610d05fb9179d9a93648c05a02e9683254228b1433c3f8ff9e |
| `app/ha_rip_notifier.py` | 14a56060afefee29a798c8fdfb305d12234936b8c2fe3a2bd1519cb1fe09bd3a | 357b86a245b65c55f911685196c8917f38bda721b67c1294c401dd618d78a295 |
| `app/discord_assistant.py` | 0d4588bb96ac59f0358a93ec6d6570bc3bd45df4b72180b27afac74f77555c38 | 2149c0749ecd0e00d5512e6d101c20fb546a9a786fc4a5bb846d3578851bcba4 |
| `app/routes/control.py` | 1e3e93c1eded160c41acbe94acd7053adbf1c847ac71f4a2123ff714955a8d17 | 114c5bb18905ec71431386be220d004415dd453ef6acf8a847c22c17c2c5aee1 |
| `app/routes/fleet.py` | a9e3a80a6c77ed622e794e015143cf3d57be8d0028d348e2e19f9bdec0a0ede2 | 159df7fad23e5f010b8431824428e65c07e25d1cfdc55c9866cb731688ffd260 |
| `app/static/app.js` | 5d8528b16dde0719b9b49d47e3cf33f0cd0a22b2203f40386a49a8ae18be6f22 | ffd8759b57db3441c35f3c810797a0445acbed178fdfcb69de7bf81971fc2f64 |
| `app/static/index.html` | 83eae9a6d8eb58b7349037c6f2bea6ed5e16186de9678e671effef046b86ed75 | f79eb94926f1b5d7962caec3771bd3b73415637c7c0c29facd76d777f2c39eae |
| `app/disc_queue.py` | new | 2b6c781b16b79b04917789d9be83e5048a43c433ab78910523569dd8bf93767a |
| `app/routes/disc_queue.py` | new | c581555ff41a2d783c0ef284dd4cc080427b984f6053768edca697f642da759b |
| `app/static/disc-queue.js` | new | aa538100a65f411dac1ebc5a3de32ea062ead58dccb2dfd532eb5717b448f936 |
| `app/static/disc-queue.html` | new | 82ecf7f5702b375a9836d5db863c8a22723e837eb054784853384e1f25ecbb14 |
