# Independent manual disc queue

The queue is an optional, persistent list, not a rip controller. It preserves the previous queue's saved rows; unconfirmed legacy reservations return to the list. Use **Menu → Disc Queue** to add a single disc, a range of discs, or bulk rows for several series, reorder, or skip. The **Settings → Ripping & metadata → Enable Disc Queue** switch applies immediately. Turning it off hides the menu entry and the Load next disc button, preserves the saved stack, and leaves the normal rip workflow unchanged. Turning it on restores navigation. The queue page shows enablement status but no duplicate switch.

Open an unassigned drive. **Load next disc** appears only if the queue is enabled and has items. This takes the first row from the stack and fills the normal form; it never opens a tray, sets pending intake, starts a rip, retries a rip, or modifies existing jobs. The standard Start rip / Wait for disc controls remain unchanged. If you close a form without using its loaded details, return its Loaded entry to the front from the queue page. Loaded does not mean rip complete. The original manual flow works without using the queue.

Existing history and queue entries remain in the live SQLite database. The queue is not involved in polling, mover, auto-recovery, manual assignment, or retry. The simulator cannot take real queue items.
