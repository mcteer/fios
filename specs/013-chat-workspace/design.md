# Conversation workspace · first visual pass

Use the supplied empty-chat and plus-menu screenshots as the reference for hierarchy, density and interaction. A user should recognize where to type before reading any navigation. Keep the reference screenshots and their personal sidebar contents outside the repository.

## Desktop

```text
┌───────────────────────┬─────────────────────────────────────────────────┐
│ fios       Collapse ‹ │                                                 │
│ New Chat              │                                                 │
│ Projects              │                                                 │
│                       │                                                 │
│   Ember Coast         │                 What’s on your mind?            │
│   Toolshed            │   ┌─────────────────────────────────────────┐   │
│                       │   │ +   Message fios                     ↑  │   │
│ Recents               │   └─────────────────────────────────────────┘   │
│   Last session recap  │                                                 │
│   Fix a failing test  │                                                 │
│ Admin                 │                                                 │
└───────────────────────┴─────────────────────────────────────────────────┘
```

The collapse control at the sidebar seam has an accessible name. The running app supplies titles. Hide an empty Recents group. An empty Projects group can offer New project. Give the composer focus on desktop entry when that will not steal navigation focus. On touch, allow a tap to summon the keyboard.

**Layout.** Start with a dark neutral canvas (#111212), a subtly distinct sidebar (#161717) and raised composer (#232424). Use off-white primary text (#F2F1EF), muted secondary text (#B5B7B5) and one restrained accent for focus and selection. Critical state includes text and shape. Use the existing local Inter/system font stack, 16 px conversation text, 14 px navigation, 22–24 px greeting, and an 8 px spacing rhythm. Aim for 44 px touch targets. Verify text contrast of at least 4.5:1 for ordinary text and 3:1 for large text, and 3:1 for essential controls and focus cues against adjacent colors. Keep the main transcript around 48 rem wide. Use roughly 16 rem for desktop navigation and a drawer below 48 rem. Keep decorative shadows, dividers and animation sparse.

**First message.** Move from the centered empty composer to a transcript with the input at the bottom of the visible workspace. User messages align toward the right. Assistant text, citations and results share the left reading edge. Reserve width and height for pending media to avoid jumping. Use semantic headings and lists, selectable code blocks with local overflow, and source links that make their destination readable. Show a jump-to-latest control when someone scrolls up. Keep focused content clear of the composer and mobile keyboard.

## The plus menu

```text
┌────────────────────────────────────────┐
│ +  Message fios                     ↑  │
└────────────────────────────────────────┘
┌────────────────────────────────────────┐
│ Attach File                                │
│ Add from Project                       │
│ Create Image                           │
│ Web Search                         On  │
│ Work in a Project                      │
│ Deep research                          │
└────────────────────────────────────────┘
```

These are action labels, conditional on available inputs and scope. Attach File and dropping a file onto the composer use the same removable thumbnail. Text and source files show an excerpt; supported photos show a local preview and identify the Project photo workflow. Add from Project lists owned notes or source revisions and asks for the destination scope when necessary. Web Search is a single on/off switch in the plus menu. A new browser starts with it on and remembers an explicit opt-out. A qualified action gets a sentence of help only where the choice has a consequence. Open below the composer on the empty screen when space permits and above it in a conversation. Use one column. Confine scrolling to the popover when vertical space runs out. Anchor to plus on mobile while staying inside the visual viewport.

Choosing **Create Image** focuses the existing prompt and changes the circular arrow’s accessible name to Generate image. Keep the same visible arrow across compose modes. Selecting Create Image again clears the explicit choice and preserves the draft. Aspect and Resolution use the same pill, popup and keyboard interaction as Thinking Effort. Accept defaults on immediate submission. A free-text request such as “Draw a map of our camp” arrives at the same result without opening plus. **Deep Research** shows its disclosure and Start action in place. **Web Search** makes its on/off state accessible. Removing a choice restores the typed text. Route by intent and put the thinking-level override to the right of the prompt when the route supports it. Preserve context and the draft as the user switches thinking levels between planning and drafting. The **Thinking Effort** pill opens a four-position slider. Aspect, Resolution, Project and Admin selectors share its neutral styling. The collapsed **Chat Settings** section contains the cluster status option.

## Results and other destinations

| View | User sees | Primary action |
| --- | --- | --- |
| Active conversation | One transcript, one composer, concise stage feedback in the relevant turn | Stop while active, Send when ready |
| Research | A compact progress row, expandable sources, cited report | Stop, then follow citations |
| Private image | Checked image inline with reserved space, aspect and dimensions | Download PNG |
| Project | Project name above the transcript, conversations and a Library entry in its navigation | Continue the chat or select an existing source |
| Campaign proposal | Draft visibly marked GM-private, source revisions available on demand | Review, then explicitly accept or approve for players |
| Coding Project | A selected source with revision, nearby Review and Run tests | Review code or preview one explicit run |
| Admin | Reporting age, capacity, active reservations and service state grouped by host | Inspect a host, then review a specific admin action |

On a phone the sidebar opens as a labeled modal drawer, closes after selection and returns focus predictably. At desktop widths navigation remains reachable when collapsed. Use visible labels for destructive choices. An inline error states what happened and whether the draft or receipt can be retried. A blocked art response uses the platform's existing policy wording. A supported but unavailable Studio is explained where the action was attempted. Preserve the running job when switching to another thread.

## Cluster dashboard

[Open the offline dashboard design](cluster-dashboard.html). All values are synthetic. The mockup supports switching sections, inspecting any host and reviewing a maintenance action without connecting to a service. [Research and visual references](research.md#professional-observability-dashboards)

The sidebar, typography, focus treatment and spacing match chat. New Chat and Projects are at the top, and Admin stays at the bottom-left of the desktop sidebar and mobile chat drawer. Recents in chat reopens existing conversations and scrolls independently of the Admin link. The offline mockup links back to the chat design. Admin uses a wider area for side-by-side host cards. Use black, white and grey for surfaces and indicators. Use labeled states for reporting, dispatch, reservations and maintenance. Show numeric measurements with their units or scale.

| Surface | Information and behavior |
| --- | --- |
| Overview | Display snapshot time, host reporting count, workers ready for new dispatch, queue depth and reserved hosts. Derive readiness from the scheduler’s dispatch decision. Clicking an incident opens the affected host. A healthy snapshot needs no incident banner. |
| Hosts | Show core, edge-a and edge-b in that order. Each card shows one-minute CPU load relative to logical CPUs and RAM utilization relative to installed physical RAM. Calculate utilization from native macOS anonymous, wired and compressor pages, with purgeable memory removed from the anonymous count. Keep the worker’s dispatch headroom with maintenance status. Missing or stale inventory produces an unavailable utilization reading. Expand a host to inspect sample times, measurements, resident revision, dependencies and any reservation. |
| Studio pair | Use the paired-status response for state, reason and rank phases. Label transport as observed only when a rank receipt supplies evidence. Both Studios reporting does not establish paired readiness or RDMA traffic. |
| Usage | Label current queue and rolling-hour errors separately. Show input/output token totals with measured, estimated and unknown-attempt counts. Show median prefill to first generated token and decode rate with units, sample and missing counts. Group measured cost by currency and tariff version; label unpriced attempts. Render search and research counters with their native scope and window when those services are present. |
| Maintenance | Target one host, show its dependencies and active hold. Expose drain, resume, model unload and retry of an eligible dependency. Stage, apply or roll back a signed release with its component and predecessor. Explain disabled actions. Review shows the exact target and expected state. An explicit confirmation submits through the admin bridge. Display the resulting operation ID, progress, outcome and recovery reason. |

**Refresh and failures.** Refresh inventory, paired status and worker metrics every 30 seconds. Preserve open host details and keep action controls in place. If polling fails, label the last successful snapshot and suspend writes. Missing or stale gauge readings show their status. Release controls stay unavailable without the operations bridge. Inventory-only mode still presents observed host data.

**Narrow screens.** Stack the incident and summary, then turn host comparison rows into labeled records, keeping the name, readiness and last report visible. Open detail in a full-width dialog. Tabular telemetry stays associated with its labels. Escape or Close restores focus to the invoking button. Check focus, state labels, reflow and reading order during refresh.

**Review scenario.** An operator should be able to explain why basic chat is unavailable while all three Macs report, identify which Studio can accept work, inspect memory pressure and the current reservation, and reach a review for exactly one host. Verify the attention state, an all-ready snapshot, a stale bridge, absent tariff and space-constrained layout on the isolated Mini. Repeat the real Mini-worker outage during installed acceptance.

The offline mockup passed WebKit checks at 1440, 390 and 320 CSS pixels for host detail, pair ranks, usage, target selection, maintenance review and disabled-action reasons. Each section fit the viewport. Desktop and phone snapshots were visually inspected. Live refresh, service recovery and release execution require installed acceptance under T031.

## Review surfaces

Compare five views side by side during implementation, using synthetic titles and art only. Capture the initial desktop, open plus, long mobile conversation, campaign Project with an approved image, and dense Cluster view. Repeat mobile checks with the keyboard open and desktop checks with the sidebar collapsed. The first reviewable slice is local chat from home to the first reply and back from Recents.
