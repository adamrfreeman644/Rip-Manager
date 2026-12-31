# Reliability development snapshot (31 December 2026)

This is a tested development snapshot based on release 0.25.37, not a new tagged release. It contains the portable AI and notification changes deployed in a local test installation. The release number, updater manifest and released Node installer are unchanged.

## Local TV review

Verified new TV disc transfers first use the existing exact title/episode metadata checks and curated physical-disc fingerprints. The additional PAL edition profiles require an exact recorded case EAN, series/year/season/disc, matching official [BBFC physical-media durations](https://www.bbfc.co.uk/release/the-flash-q29sbgvjdglvbjpwwc0znzg5njk), 25 fps, the observed authoring padding and a matching play-all-length track. Missing EAN, duration ambiguity, unfamiliar layout, title conflicts or long unknown extras keep the complete disc in review. Original files are retained, including any archived-only track. Additional editions must be independently verified, not guessed.

On-demand review uses batches of up to three tracks, validates exact returned paths and allowed roles, and subdivides malformed batches to one file. Unclassifiable tracks remain in review, rather than invalidating every track. Recognised scanned editions also constrain plausible episodes in the model's catalogue; that is advisory evidence, not authorisation to publish. The previous explicit-metadata publication, checksum and conflict safeguards remain in place. General model-driven automatic publishing remains disabled for unverified tracks.

## Optional Home Assistant notification panel

The notifier is independent of Discord, disabled when its private config file is absent, and reads the existing job and transfer database without modifying records. It checks every 30 seconds, baselines existing records without sending historical alerts, uses stable per-event IDs, and retries failed deliveries. Rip completion, failures, cancellation/interruption, verified transfer and identification review are distinct states. Transfer completion is not a claim that Jellyfin indexing has completed.

Create a unique, unpredictable local-only POST webhook in your own Home Assistant instance. Its action must only create a persistent notification. An example automation (replace the placeholder; do not expose or commit the actual webhook ID):

```yaml
- id: rip_manager_local_notifications
  alias: Rip Manager local notifications
  triggers:
    - trigger: webhook
      webhook_id: REPLACE_WITH_PRIVATE_RANDOM_ID
      allowed_methods: [POST]
      local_only: true
  conditions:
    - condition: template
      value_template: >-
        {{ trigger.json is defined and trigger.json is mapping and
           trigger.json.id is defined and trigger.json.id is string and
           (trigger.json.id | regex_match('^[a-f0-9]{24}$')) and
           trigger.json.message is defined and trigger.json.message is string and
           0 < (trigger.json.message | length) <= 500 }}
  actions:
    - action: persistent_notification.create
      data:
        title: Rip Manager
        message: "{{ trigger.json.message }}"
        notification_id: "rip_manager_{{ trigger.json.id }}"
  mode: queued
  max: 20
```

In the Manager's mounted config directory, create `ha-rip-notifier.json` (mode 0600) with `{"url":"http://PRIVATE_LAN_IP:8123/api/webhook/REPLACE_WITH_PRIVATE_RANDOM_ID"}`. Use the actual private IPv4 address of Home Assistant and its existing port, with HTTPS where available. The webhook is scoped to notification creation, not device actions; do not provide an admin token, forward the endpoint to the public internet, or enable arbitrary actions. Reload automations after validating the YAML. If mobile app push is desired, first register the intended phone in Home Assistant and configure that specific notification destination. No mobile recipient is assumed.

## SSD intake (local deployment only)

The tested site-local storage changes are not part of this portable branch or the published 0.25.37 release. They use a dedicated mounted intake area on existing fast storage; new rips are admitted only when projected occupancy and free-space reserve permit. Completed rips are copied to the array, independently byte-verified and only then released from intake. Failed/cancelled partials are quarantined and copied to a separate failed-rip review area, with checksum verification before intake cleanup and no publication of failed media. There is no mid-rip forced pause or local-fallback write. Admission is estimate-based, not a hard storage quota. The storage and mount configuration must be generalized and a new physical-disc trial completed before upstream release.

## Validation

- Five isolated HA notifier tests passed; a synthetic state transition produced one persistent notification in real Home Assistant.
- Seventeen unique new isolated TV matcher, batch and entry-point tests passed; the prior standalone matcher/guard suite also passed 25+ assertions.
- A three-track synthetic review was successfully classified by the actual local model. No real rip records were altered by the synthetic tests.
- The local manager was healthy after deployment. A new physical disc is needed to verify the new admission/automatic cleanup and exact edition publication paths end to end.
- The original pytest suite was not run in the deployed image because pytest was not installed; do not interpret this snapshot as a full release CI pass.

For the isolated tests, run the included `test_ha_rip_notifier.py`, `test_edition_evidence.py`, `test_local_ai_batches.py`, `test_edition_integration.py` and `test_ai_entry.py` with the app on PYTHONPATH (no production media/DB mount). Keep the existing release/version manifests unchanged until a full release build is validated.
