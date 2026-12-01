# Feature specification · Chat workspace

**Milestone** 013 · **Created** 2026-11-30 · **Status** Specified for the first UI iteration.

A person opening the chat-enabled fios installation on the Mini can type what they want in one place. A reply, cited report, image, or request for a decision belongs in the conversation that prompted it. The supplied home and open-plus screenshots establish the visual hierarchy. The interface carries the fios name and shows actions the local platform can actually perform.

## Clarifications

### Session 2026-11-30

- Which uploads belong in the first composer? The owner chose photos for supported image tools, plus plain text and source files for chat. PDF and office document reading are outside 013.

- The owner selected chat as the landing experience. Ordinary work begins with a plain-English request. The plus button makes the same capabilities discoverable.
- Web search defaults on. The existing ordinary-search preview and the single authorization for a bounded Deep Research run have different meanings and must remain understandable at the point of use.
- Spec 015 owns first-pass D&D art fidelity and single-photo likeness. Only qualified image functions may be offered as available in 013.

## User scenarios and testing

### US1 · Start a conversation and find it again (P1)

The reader opens fios, types a question, and presses Enter or Send. There is nothing to configure. The first reply moves the composer below the conversation. Selecting New Chat starts with a blank composer. Recents shows the previous conversation under its generated title. Each row has a filing-box Archive control and a trash-can Delete control. Delete asks for confirmation. Archived chats can be restored for 30 days. After 30 elapsed days the controller permanently deletes the chat and its contents, including when the owner has never returned to the site. Older backups restored through the platform must respect the current deadline and deletion record.

**Independent test.** From the installed home page, ask the Mini a simple question, reopen the reply from Recents after a frontend restart, then delete the test conversation. Open another chat while a long reply is running and verify its messages stay with their original chat.

### US2 · Get research or artwork from the same composer (P1)

“Draw a lantern hanging over a market stall at dusk” returns a checked private image in the thread. “Do deep research on the history of the printing press” shows the research disclosure, progress, and a cited report in the thread. Choosing Create image or Deep research from plus gives the same experience for a brief that does not name the tool. Asking “How could I draw a lantern?” can receive a text answer.

**Independent test.** Exercise both ways into each workflow, change an image's ratio and resolution, stop a research run, reload, and download a checked image. When a service is unavailable, the person can recover their brief and choose what to do next.

### US3 · Work in a Project (P2)

The sidebar opens a campaign or coding Project. A visible Project name makes it clear which context a request will use. An author asks for a session draft, reviews the proposal, and prepares a player handout. A developer selects a saved source revision, requests a defensive review, and can separately choose a test revision and confirm an offline run. Relevant selections appear beside the conversation when needed.

**Independent test.** Start from a pre-013 Project. Reopen a checked private draft as its GM. Verify the player preview and download exclude its private notes before and after approving a player edition. Withdraw that edition and verify player access ends while the GM can still reopen the private draft. In a coding Project, reopen a review and verify that no sandbox job exists until explicitly confirmed. Switching Projects retains the original ownership and audience of every result.

### US4 · Understand and recover service availability (P2)

An operator reaches Admin from the sidebar, inspects a host and its dependencies, then returns to chat. A person waiting for a reply sees which capability is waiting and what they can do. Opening or quoting an operational instruction in a chat cannot change cluster state.

**Independent test.** Stop the Mini inference worker under a maintenance window while the host continues reporting. Verify the different states in chat and Cluster, restore the worker and send another message. Check an unauthorized operations request directly at the server boundary.

### Edge cases

- Empty, ambiguous, negated or quoted requests, conflicting explicit choices, unsupported uploads, unavailable models, expired capacity and withdrawn qualifications.
- Repeated Send, a disconnect after admission, two tabs on the same chat, a deleted selection, a late result after navigation and an approval withdrawn before download.
- An empty sidebar, long auto-titles, a long code block, wide results, an on-screen keyboard, a user reading older messages during a stream and a failed response while typing the next request.

## Requirements

| ID | Observable behavior |
| --- | --- |
| FR-001 | The installed home opens a new chat with one labeled prompt, plus, and Send. Chat, Project workspaces and Admin share a sidebar with New Chat, a Projects disclosure, nested chats and Recents. The adjacent + opens New Project in place. New projects need a name and no type selection. At creation the owner chooses Project-Only Memory (initial selection) or opts into bidirectional Default Memory across eligible personal chats. Existing projects stay isolated. A narrow screen shows the conversation and a navigation button. |
| FR-002 | Accept multiline text, Enter to send, Shift+Enter for a newline, and input-method composition. Keep Stop reachable during active work, preserve the draft on rejection and preserve the reading position when new content arrives. |
| FR-003 | Create, reopen, page and explicitly delete owned conversations. Retain existing titles, history and Projects across upgrade and UI restart. Provide Back/Forward navigation and a return path from Projects and Admin. Use the same New Chat, Projects and Admin labels, order and navigation typography on all three pages. |
| FR-004 | Answer ordinary requests with the Mini by default. Route clear creation, coding, current-information and deep-research requests from ordinary language. Explicit tool choices are visible and removable. Resolve material ambiguity inline before a paid, external, or state-changing action. |
| FR-005 | Plus opens a compact, keyboard-accessible action menu anchored to the composer. Selecting an action preserves the prompt. Offer actions by capability and context, explain temporarily unavailable actions, and omit unsupported integrations and modes. |
| FR-006 | Ordinary search is available by default with a reachable off switch. Show the exact outgoing ordinary query and recipient for confirmation. Deep Research discloses the bounded search and page reads on start and displays progress, cancellation, cited output and unavailable states inline. |
| FR-007 | A standalone chat can create private artwork with zero existing Projects. A Project chat uses its explicitly bound campaign for campaign artwork. Private image creation accepts a prompt with optional aspect ratio and low, medium or high resolution. Display the checked result, dimensions and download in its conversation. Preserve the local-only image path, reference permissions and checks, qualified two-image edits and publication restrictions. |
| FR-008 | Open an owned Project from the sidebar or plus. Show active context before Send. Provide in-context access to existing Project notes, source selection, narration proposals, explicit canon decisions, approved player handouts and withdrawal. Preserve selective private-chat copying and provenance. |
| FR-009 | Show review findings beside the selected source revision. Running tests is a separately previewed and confirmed action in a qualified coding Project. A pasted instruction, ordinary code question or review request cannot start execution. |
| FR-010 | Only admins can read cluster inventory through the dashboard or chat, including by plain-language request. Regular users see a short retry message when a cluster issue prevents processing. Host diagnostics belong in Admin. Admin is a separate, privileged destination with inventory, capacity and existing operations. Preserve server authorization and operational confirmations regardless of how a user arrives. Use the chat sidebar and visual system. Compare all three hosts by reporting, inference readiness, reservations and capacity freshness. Open a host to inspect dependencies. The dashboard also provides paired-inference status, rolling-hour usage and host-targeted signed-release controls. |
| FR-011 | Recheck ownership, policy and audience on each read. An authorized GM may reopen their own checked private material. Player views expose only the currently approved player edition and omit GM-only content and metadata. Deny access to deleted, withdrawn or cross-owner results. Reopening, refreshing, navigating or retrying must not duplicate a job. Private prompts, titles, uploads and generated content stay out of URLs, logs and analytics. |
| FR-012 | Use a consistent, locally served visual system, accessible names, visible keyboard focus, announced status changes and a legible responsive transcript. A mouse, keyboard or touch user can reach every primary action. |
| FR-013 | Keep direct links to chat, Projects and image creation working. Keep the overview-only installation usable without a chat bridge. A missing service produces a truthful state and a recovery action. |
| FR-014 | Attach a plain-text or source file to a chat message, inspect the selected excerpt, remove it, or send it as literal local context. Photos are accepted only by a supported image workflow with the existing permission checks. Explain unsupported or oversized files before sending. |
| FR-015 | Route normal chat, coding, art and research by plain-language intent. The composer offers a thinking-level override for qualified routes. New chats start at Low on the Mini's qualified small MoE. Automatic coding and Deep Research retain their task defaults. An explicit Low selection pins text inference to fios-core, including coding prompts. A Studio-only workflow must explain an incompatible selection before dispatch. Users can change the level between messages in the same conversation, including between D&D session planning and writing the final brief. Route each override using a verified runtime setting or distinct qualified profile and report unavailable levels clearly. |

**Key entities.** Conversation, turn, Project, scoped workspace selection, tool choice, authorized job, result reference and approval. A result in the transcript retains the ownership, revision and publication rules of its source.

## Success criteria

- **SC-001** A first-time user can send and reopen an ordinary message without instructions or a tool selection. New Chat to Send requires one submission. The owner can find image generation and start research unaided in the installed first-version walkthrough.
- **SC-002** The paired plain-language and menu cases for image creation and research resolve to the same intended action, requirements and result presentation. All curated positive, quoted, ambiguous and negated routing fixtures reach their expected outcome before release.
- **SC-003** Verify the four journeys on fixtures, then the Mini's installed OrbStack UI with qualified native services. Reopen after restart, recover a lost response without duplication, and exercise withdrawal, worker outage and recovery. Every denied case produces zero unauthorized effects.
- **SC-004** Check the empty home, open plus menu, long transcript, Project and dense Cluster view at 390 and 1440 CSS pixels, plus reflow at 320 CSS pixels. Pass keyboard, focus, reduced-motion, status announcement and WCAG 2.2 AA contrast checks. No page-wide horizontal scrolling.
- **SC-005** On a fixture with 100 previous turns, a local menu open and a sidebar toggle each paint within 200 ms at the 95th percentile over 20 interactions on the Mini. Changing conversations during a job never inserts a result into the wrong thread.

## Assumptions and scope

The private bootstrap operator and current service boundaries apply. Keep advanced qualified model choices discoverable in secondary controls. Voice, sketching, third-party connectors, public ingress, accounts and new model qualification are outside this UI iteration. Existing approvals for actual data transfers, running code and player publication continue to apply. The repository roadmap fixes the order of UI, post-training and identity work.
