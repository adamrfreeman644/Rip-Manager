# Unraid sorter live integration snapshot (1 January 2027)

This branch records the exact staged and deployed sorter changes on the existing Unraid installation. The production Mover had SSD staging release and terminal-quarantine draining that were not yet present in the generic repository candidate. Its pre-existing behavior was preserved and only the idle publication reconciliation hooks added. The general candidate branch `automatic-disc-verification-20270101` additionally contains a wider Mover outage-recovery refactor; do not replace the live Mover with that version without integrating and testing both sets of behavior.

- Seven sorter modules deployed; the six shared ones match the candidate, while `mover.py` is the exact SSD-aware integration.
- Existing `ssd_partial_drain.py` is included as its dependency.
- Full candidate regression suite: 324 passed; exact live variant: syntax compilation, dependency import and idle-state smoke checks passed. Production manager health, history and disc queue were verified after restart.
- Local edition profiles and database backups are deliberately excluded from the public repository. A fresh real disc remains the end-to-end verification step.
