# Shared presentation and navigation

Presentation-only update. Standard dashboard, Library (including physical media), Downloads, Mover, Stats and Settings retain existing workflow/UI logic. Disc Progress, Disc Queue, Rip Assistant and AI Organisation now use the same header, theme, colors and controls as those pages, including the same light/dark/system setting. They retain all form IDs, action buttons and the original page scripts.

Menu: Dashboard, Disc Progress, Library, optional Disc Queue, Media workflow (Mover, AI Organisation, Downloads), Tools (Rip Assistant, Stats), Settings. The groups expand to reveal the original destinations; the Disc Queue preference still hides the queue entry when disabled. AI Organisation places episode review first and groups configuration and publication forms into expandable panels. These are presentation and navigation changes only; no database, API, worker, rip, queue, authentication or file-management logic was modified. 

Run `node rip_manager_container/tests/test_shared_presentation.js` for the shared navigation contract.
