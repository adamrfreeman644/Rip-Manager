# Disc Progress

Open **Menu → Disc Progress** for a read-only stage breakdown. Tap a stage to expand every disc in that stage. Search by title, season or disc, or refresh manually; the page refreshes every 15 seconds when visible. Counts are distinct title/year/media type/season/disc combinations in recorded rip attempts, current pending assignments, all mover records and the optional queue. The latest actual attempt takes precedence over stale queue records, and simulator records are excluded. If the history API reaches its 1,000-job limit, the page says so; all mover and queue entries are still included. Finished indicates verified transfer completion, not confirmation of Jellyfin indexing. Episode numbering and review are a separate stage. Queue management and the normal disc assignment flow are unchanged.

Run the pure view tests with `node rip_manager_container/tests/test_progress_view.js`.
