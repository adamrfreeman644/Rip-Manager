# Rip Manager v0.25.37

Remote controller for Rip Manager and its Rip Nodes.

## Current release — 0.25.37

The root [`VERSION`](VERSION), runtime configuration and [`release.json`](release.json) agree on 0.25.37. The bundled Rip Node API remains 0.2.12. Highlights since 0.25.27:

- Physical List provides a scanner-first inventory separate from verified rips, with editable records, barcode/title lookup, shared-UPC review and reversible To rip status.
- Hourly read-only Jellyfin catalogue reconciliation removes confirmed equivalent copies from the To rip queue without removing inventory records; uncertain titles, TV sets, editions and quality remain visible.
- Release-year enrichment previews locally matched years, fills missing values only and retains ambiguous suggestions for review. Source attribution and persisted OMDb progress are visible.
- Newly verified ambiguous rips receive on-demand catalogue-assisted AI review; exact identifiers or unique catalogue evidence can support publication, while uncertain tracks stay for review and originals remain available.
- The authenticated Rip Assistant supports natural follow-ups, status/metadata questions and optional private Discord chat. Hardware commands still need live idle-drive validation and one-time confirmation. Jellyfin access is metadata-only.

See [LOCAL_AI.md](LOCAL_AI.md) for the current AI workflow and the [releases](https://github.com/adamrfreeman644/Rip-Manager/releases) for per-version details.

## Development snapshot — 31 December 2026

The [reliability development branch](https://github.com/adamrfreeman644/Rip-Manager/tree/reliability-20261231) records tested optional Home Assistant notifications and safer local AI/TV edition matching, plus regression tests and [deployment notes](https://github.com/adamrfreeman644/Rip-Manager/blob/reliability-20261231/RELIABILITY.md). The published release is still 0.25.37; site-specific SSD staging/recovery is deployed locally but not included in the released installer. Do not treat the development branch as a tagged release until the next physical-disc and full release CI checks pass.

## Physical media archive and automatic mover

Open **Media** in the Manager header or **Physical media** in the mobile menu.
Physical Media and Mover are full application pages at `/physical-media` and
`/mover`. Both retain the normal Rip Manager header and support browser Back and
Forward navigation. Selecting the Rip Manager logo performs a forced asset
refresh equivalent to Ctrl+F5 on devices that do not expose that shortcut.
The library shows movie, TV, music and audiobook records together with their
storage availability. Missing mounts remain visible with the expected path
instead of making records disappear. Current rips appear as soon as their output
folder is created. Each record supports a front image, rear image, unlimited horizontally
scrollable extras, and an editable `disc-info.txt` view.

Use **Settings → Storage & mover → Verify storage & build library** to save the
storage settings, detect each real Node's output path through its API, verify
the Byte-Me and Node mounts, and scan existing media in one action.

Rip Manager owns a delimited automatic section inside `disc-info.txt`. Anything
the user writes outside that section is preserved when rip, transfer or future
HandBrake details are refreshed. A structured `disc-info.json` is generated
beside the readable text file.

The mover is disabled until its two host paths are mounted and it is enabled in
**Settings → Mover & storage**. This is the single configuration area for
automatic queueing, verified source removal, the Movies, TV, Music and
Audiobooks folders beneath `/media`, and Rip Node mount/source mappings. The
default container paths are:

```text
/media                    → /mnt/user/Media on Byte-Me
/rip-nodes/rip-node-1     → /mnt/remotes/rip-node-1_ripping on Byte-Me
```

The Rip Node SMB share must first be mounted on Byte-Me at the host path above
(or set `HOST_RIP_NODE_1_DIR` to its actual mounted path). Set
`HOST_MEDIA_DIR` if the Byte-Me media share is not `/mnt/user/Media`.

Only one folder is copied at a time. A newly completed rip is queued
immediately, copied to a hidden `.partial` folder, checked file-by-file with
SHA-256, renamed into place, and supplied with its archive sidecars. The source
folder is deleted only after verification and successful sidecar generation.
Old job history is not automatically queued when the update is installed.

## Security model

Rip Manager is deliberately **not** a conventional user/account service. It does not use Authentik, usernames, email login, registration, user profiles or email password recovery. Its normal interface remains a lightweight appliance/controller protected by the existing local PIN when controller protection is enabled.

The controller PIN is never stored in plaintext. It is salted and hashed server-side with PBKDF2-HMAC-SHA256. Successful unlocks use random application session tokens; only a SHA-256 hash of each session token is stored in SQLite. Repeated incorrect PIN attempts are throttled. Changing/resetting the PIN revokes existing controller sessions.

## Changing the controller PIN

Use the normal Settings interface. Once a PIN exists, the current PIN is required before a replacement is accepted. PINs are 4–8 digits.

Emergency console reset:

```bash
docker exec -it rip-manager python /app/controller_admin.py reset-pin
```

To view non-secret security status:

```bash
docker exec rip-manager python /app/controller_admin.py status
```

## Rip Node / API authentication

Human controller security and machine-to-machine security are separate. During Install & Adopt, Rip Manager generates a random bearer token for the node. The Manager stores the node token in its persistent database and sends it as `Authorization: Bearer ...`.

Basic `/health` and `/api/info` remain usable for service/update health checking without exposing credentials or control capability. Do not port-forward node API port 8000 to the public internet.

## Manager and Node updates (current Compose layout)

The checked-in Manager Compose file defines separate `rip-manager` and
`rip-manager-updater` services. The updater reads explicit update or rollback
requests, downloads the requested matching GitHub Release, creates a code-only
backup, rebuilds the Manager and validates the running version using
`/api/info`. It rolls back when validation fails. Persistent app data and media
are separate from managed source files.

The updater—not the Manager—has Docker socket access. A GitHub token is mounted
read-only through the configured secret file; do not commit the token. The
historical shared-updater integration may exist on older installations, but
follow the checked-in Compose file and confirm which updater is actually
running before changing an installation.

Remote Rip Node API/system-service updates remain separate from the Manager
container. These are independently managed through the Manager's Node update
workflow.

## Versioning

The repository now includes a root `VERSION` file used for release consistency. It must match the Manager runtime version in:

```text
rip_manager_container/app/config.py
```

and the version in:

```text
release.json
```

When preparing a new Manager release, update all three to the same version.

## Automatic releases

This repository publishes a GitHub Release whenever `release.json` changes on `main`.

Before publishing:

1. Update root `VERSION`.
2. Update `rip_manager_container/app/config.py`.
3. Update `release.json` with the same version and release notes.
4. Run the automated tests and update/install regression checks.
5. Merge the tested changes into `main`.

GitHub Actions package release assets for Manager and Node workflows. The dedicated Manager updater in the current Compose file consumes those assets.

## Update health checks

Check the Manager:

```bash
curl http://127.0.0.1:8088/api/info
```

Check the dedicated Manager updater logs:

```bash
docker logs rip-manager-updater
```

## Trusted LAN and reverse proxy guidance

The intended deployment is a trusted LAN/controller device, optionally reached through a secured VPN or HTTPS reverse proxy. If exposing the Manager through HTTPS, set `RIP_MANAGER_COOKIE_SECURE=1`. Do not directly expose Rip Node control APIs or the shared updater to the public internet.

See `rip_manager_container/README.md` for the full installation and operation guide.

## Local AI file organisation

Use **AI Organisation** (`/local-ai`) to connect Ollama on your Mac for archived movie/TV naming and extras organisation. Preview plans, apply validated renames and undo unchanged files. Newly verified ambiguous rips are reviewed on demand by default; the optional legacy weekly backlog pass is off by default. See [LOCAL_AI.md](LOCAL_AI.md) for setup, scope and recovery.
