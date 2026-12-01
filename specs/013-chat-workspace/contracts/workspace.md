# Private web workspace contract

## Routes and actions

| Entry | Expected result |
| --- | --- |
| GET / and /chat | Installed chat frontend opens the workspace. The base inventory-only installation retains its overview at /. A configured but unresponsive chat bridge gives a recoverable workspace error. |
| GET /projects and /projects#id | Shell opens the Project library or that authorized Project. Work in a Project from an existing conversation opens a new scoped conversation and preserves the original. Confirm before moving any unsent text into the new scope. |
| GET /image and /image#id | Open the image composer. A valid explicit campaign selects that scope. An unscoped URL uses conversation ownership. Reject an invalid or forbidden explicit scope without silently choosing another campaign. |
| GET /cluster and /api/v1/cluster | Preserve the authorized overview, inventory and operations surfaces. Keep the inventory response compatible. Typing an imperative in chat can never produce a management write. |

Reuse same-origin /api/v1/chat and its fixed native method allowlist. Introduce bounded workspace read/start adapters only where native contracts lack a mixed timeline or conversation ownership. GET /api/v1/chat/workspace/CONVERSATION_ID accepts an optional before cursor and returns up to eight mixed items in admission order with a continuation cursor. The existing conversation read provides the current text head independently of the visible timeline page. Result descriptors carry typed references and state. Read checked media on demand through a bounded authenticated binary response. All published excerpt/citation and media reads recheck visibility. A denied foreign ID gives the same response as a missing ID. Conversation or Project selection in a URL may contain opaque IDs only.

For start, send the conversation, expected current head, key, ledger incarnation, free-text instruction and optional explicit action, bounded input and scoped source references. The server derives actor and role, validates exact fields and current qualifications, and obtains the native receipt. Input text, a model suggestion or a copied document cannot supply a command, privileged role, arbitrary model endpoint or tool URL. Keep Origin, CSRF, media limits, no-store and CSP controls on every alias serving the shell. Use revocable blob URLs only for checked media on those pages. Treat generated Markdown, code, filenames and citations as untrusted. Sanitize links to allowed public schemes and render literal HTML inertly.

## Routing and consent

| User input | Workspace behavior |
| --- | --- |
| “Hello” or “How do I draw a map?” | Ordinary private text. Keep on the Mini for a basic greeting. Show regular users a brief retry message if cluster availability prevents their request. Admins can inspect which host is unavailable. |
| “Explain this Python function” plus a source file | Private coding reply using an available qualified coding alias. Attaching code alone never executes it. |
| “Draw a map of the old harbor” or Create image + “Old harbor at dawn” | Submit the same private image intent with size defaults. Show aspect/size only within the image context. |
| “Find the latest stable Python release” | When search is enabled, show the approved-query preview with recipient. Send exactly the confirmed query. With search off, disclose when current information cannot be verified. |
| “Do deep research on medieval trade” or Deep research + topic | Show the bounded search/read disclosure and Start in context. A single informed start authorizes eligible steps in the existing research workflow. A qualified budgeted profile defaults to High and binds the selected effort to planning, evidence evaluation, synthesis and repair. No per-page UI loop. |
| “Write a scene in this campaign” | Use selected campaign context and qualified narration mode. Present a GM proposal. Changes to canon and player publication have distinct explicit decisions. |
| “Review this source” / “Run these tests” in a coding Project | Show exact owned revision(s) and existing preview. Separate confirmed actions. No dispatch from selecting a file, opening a menu or receiving model output. |
| “Don't draw a map”, a quoted command, or an ambiguous request | Respect negation and source boundaries. Give a text reply or ask one inline clarification before taking a consequential action. |
| “Show the cluster status” | Only an admin can attach live inventory, through the prompt or the switch. The server rejects unauthorized inventory requests before forwarding them to the native operator bridge. |
| “Restart the Studio” | Any privileged operation requires the authorized Cluster surface and its existing confirm/expected-state flow. |

Web search starts enabled for eligible requests. The plus menu has one persistent Web search switch. A user can explicitly request a search in their message. Confine any external search to its approved query or bounded research scope. Uploaded bytes, filenames, private Project notes and history are excluded from automatically composed external queries. Photo input serves locally qualified image workflows only.

Disconnected callers recover by receipt and current state. Preserve an existing stream during navigation when feasible. A true disconnect may interrupt a text run under its native lease and attachment timeout. Display that outcome, offer an explicit retry and avoid minting a second stream ticket. Distinguish unavailable, waiting, stopped, withheld and withdrawn results; each retains the decisions and redaction rules of its native service.

### Project folders and memory

Across the authenticated workspace, Projects expands or collapses a folder list. The adjacent New Project button opens a dialog in place. Expanding a folder lists owned, nondeleted chats without creating one. Legacy Project bookmarks continue to open the library. Omitting the project kind creates a general-purpose Project. Legacy clients can still specify campaign or coding. The native creation request accepts an optional immutable memory mode. Existing projects and clients omitting it use project-only scope. Default Memory is an explicit choice when creating a Project. Ordinary local chat may recall policy-current published exchanges from sibling chats. Default-memory projects may additionally exchange relevant context with the owner's private chats and other default-memory projects. Both ends of retrieval enforce scope. No cross-owner, deleted, policy-withheld, administrative inventory, or internal generation turns enter recall. Retrieved material is untrusted context for local text generation and never a web query, tool command, or player publication.
