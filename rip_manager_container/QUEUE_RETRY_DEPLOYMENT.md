# Safe failed Disc Queue retries and separate current-drive popup

Candidate branch based on c6efc36710dafccb0b6eff65041cbeaa689953e8. No automatic deployment. Use only after the current jobs and transfers are idle; back up the live files and database first.

The physical drive tile always represents the current disc/job when a queue assignment exists. A distinct NEXT DISC IN QUEUE, RETRY QUEUED DISC or CHECK QUEUE control opens the queue assignment and its confirmation. Normal manual-mode idle taps still open the original intake/scan workflow. Current-drive details suppress empty/inapplicable fields. Queue failures show the real recorded error/verification message and exit code when available.

Retry performs a fresh node drive and jobs check, confirms an idle loaded disc with the exact detected label, exact old failed/verification-failed/cancelled job and assignment, no newer job, and a compare-and-set claim before sending any remote command. A season-wide label is not evidence of a disc number: the operator explicitly confirms the disc number. A node service restart may have erased its in-memory job; the authenticated Manager can use only the exact durable, consistent terminal-history record, including original path and timestamps, with no newer job. Unknown/interrupted/uncertain records fail closed. An existing local recovery journal that disagrees with historical evidence also blocks retry.

The dedicated Node retry endpoint independently rechecks the fresh filesystem label, previously recorded fingerprint when available, same target and job identity; it refuses ANY existing output folder (including a partial). It uses the normal SSD admission/monitor and creates an absent target exclusively: it never invokes replacement preparation, deletes an old failed partial, or overwrites a good file. Wait for existing partial quarantine/verified drain to finish, or inspect a retained folder if the endpoint refuses. There is no fallback to the ordinary rip endpoint. Original failed history remains recorded separately. A timeout remains an uncertain start and cannot be resubmitted.

## Deployment files

Manager inputs and outputs below must match exactly. For mismatches, merge the changes into the actual deployed file, preserving any unrelated live edits. The combined `unraid/queue-retry-manager.patch` is a source diff against the listed input commit; alternatively stage these eight direct app files. Combined source patch SHA-256: `b4394713f9e92f87ec6d76eb26caea0ac04ccf458fd67dfd8a4d36064738fa16`.

| File under app/ | Input SHA-256 | Output SHA-256 |
| --- | --- | --- |
| disc_queue.py | 2b6c781b16b79b04917789d9be83e5048a43c433ab78910523569dd8bf93767a | 7af57017a5c7a536ccdb55c3bb6827a1385c00a0b83b3853a78c76a4f67be62b |
| db.py | 0329fc0722323f2c888f469ef36b2e3705a100017a56c077e693e579fe163b6e | cc0e590bce0551a2ed57fdec6c4355132d50f6bb8ecd96300fe026fa9f731c91 |
| routes/disc_queue.py | c581555ff41a2d783c0ef284dd4cc080427b984f6053768edca697f642da759b | 4fdab73aa3042965c1c4d91b499ffead1974e543235d2b32b576408a2605a521 |
| static/app.js | ffd8759b57db3441c35f3c810797a0445acbed178fdfcb69de7bf81971fc2f64 | 44bcf1a194e97aa5342073afb4239d9e075955107fd1d2add473d7b7cdb97127 |
| static/styles.css | 02b202550702e924a2bb141e2f95a117c4b2003e1c317ab22b4b4358ad0fb485 | 47b2087d2d52a2198f44794a217e88e157b9cd6c8f8de0decaaf4e4258711055 |
| static/disc-queue.js | aa538100a65f411dac1ebc5a3de32ea062ead58dccb2dfd532eb5717b448f936 | a6a6280d55afb99378552dc1a3faa594a45f4e45b6fb1f42f0187401c4cc1969 |
| static/index.html | f79eb94926f1b5d7962caec3771bd3b73415637c7c0c29facd76d777f2c39eae | ad59cead6e8fff8f981fc0f33028e24aaf0d112a7e9dd27f44d818b48f82c795 |
| static/disc-queue.html | 82ecf7f5702b375a9836d5db863c8a22723e837eb054784853384e1f25ecbb14 | ff11756bf110192d9e45f767033121c4e2c2e10fdf7bcd711bb00c9ca1a59f29 |

The last two files change only asset versions to prevent stale Android/PWA JavaScript and CSS: dashboard `app.js?...-queue-retry`, `styles.css?...-queue-retry`, dedicated `disc-queue.js?v=2`.

For the existing SSD-guarded Node, use **one** of the two zero-context unified patches against a copy of the exact input, with `patch --dry-run <file> <patch>`, then apply, compile, and verify SHA-256. Do not replace the deployed Node with the generic bundled API.

- Existing staged recovery variant SHA-256 `49f6fce94d80ed8f1f979fdd25e9bac73f4864e8a397795843d4bf7f9e50e756`: use `node/queue-retry-staged-node.patch` SHA-256 `801fd00e4fe4b3bfce4519f60e73f2a003601ce60701fc2f742109c05231d014`.
- Existing original SSD-guarded live variant SHA-256 `60875e2edbc4d0438b17f0727b22b28fe5baf873f53743d97e8d6cf2e8552edb`: use `node/queue-retry-full-node.patch` SHA-256 `abc3a36a8198855d289b2097d74b76e7cc175a266b82b7890a2d124cf14090bb`. It includes the previously staged outage recovery.
- Expected resulting guarded Node SHA-256: `242f8a000d8c47d519d39382f46e6c1d5186bb3f78aa106e39b7428db4f16b6a`. Existing guard/quarantine modules are unchanged.

## Maintenance sequence

1. Wait until all Node optical processes and Manager copy/publish/drain workers are idle. Do not restart an active job or change physical drive assignments.
2. Back up the eight deployed Manager files, current Manager database and existing Node API/guard/quarantine. Compare exact preimage hashes. Prepare separate staging copies only; do not apply a patch if the preimage differs.
3. Patch the staged guarded Node with one of the two variants above, verify postimage SHA, compile it and preserve the exact installed guard/quarantine modules. Stage the eight Manager direct files with matching output hashes. Keep the live TV, mover and other app files unchanged. The generic bundled Node source in this repo is for clean installations/tests, not the existing SSD-guarded Node.
4. Compile staged Python and run JavaScript syntax checks. On a separately copied DB, initialize the schema and confirm the existing queue entries/state/job IDs are unchanged; only the two new fields are added.
5. When idle, deploy the compatible Node first and Manager next. Verify the dedicated route exists using read-only OpenAPI/health, and the Manager starts with all queue entries/history intact. If anything fails, restore the exact saved files and preserve DB/history rather than resetting the queue.
6. Refresh the phone/dashboard. Tap the drive to see current-disc details; tap the separate queue control for next/retry. Verify the original manual idle-drive intake shortcut remains available when there is no queue assignment.
7. Before any actual retry, confirm the old job is terminal, the physical disc is correct, and partials have been preserved. A refusal about an existing output is intentional: never bypass it. Before any actual retry, verify the old process is terminal, current disc is the correct physical disc and old partial location is preserved. Where evidence is insufficient, return to queue/end after checking the archived partial, eject/reinsert and explicitly confirm as a new assignment, not an uncertain start.

## Tests

Python: 323/323 full suite with warnings treated as errors, new migration fixture passed separately; 33/33 focused tests with the exact reconstructed guarded Node, including memory loss after service restart. JavaScript syntax and independent drive visibility contracts passed. Real phone/desktop Chromium fixtures are included for both UI surfaces. The cloud machine's Chromium launcher was missing its binary and official headless browser download was blocked (HTTP 403), so branch-only GitHub Actions checks are configured to execute the browser fixtures (including an independent browser-only job). No live optical, power-outage or physical phone test is claimed.


Other branch changes are test fixtures (`tests/test_disc_queue.py`, `test_queue_node_retry.py`, both queue browser fixture files), the staged source patches/documentation, the generic bundled Node and branch-specific CI. None of those test/CI files need deployment to the live Manager.