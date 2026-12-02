# FlowPilot progress

## 2026-12-02 · Initial workspace

FlowPilot starts as a local React and Vite workspace. A loopback Node API owns JSON writes and enforces the hierarchy. The workspace starts with three sample projects, sample work items, workflow statuses, and assignees.

### Implemented

- `src/work/` provides List, Board, Timeline, and Activity views. List supports drag to nest, reorder, or promote to the workspace root. Board drag changes status.
- `src/editor/` provides item creation, editable details, child navigation, comments, and confirmed subtree deletion. The move dialog searches destinations and chooses the position among siblings. Unsaved drafts are protected when leaving item details.
- Projects, epics, tasks, and subtasks share one hierarchy. Work item type is independent of tree position. Moving an item retains its key, comments, and descendants. The API rejects self-parenting, cycles, and insertion before a non-sibling.
- `src/workspace/` provides workspace search, filters, navigation, workspace naming, status and assignee settings, and revision-aware API integration.
- `server/workspace.js` validates snapshots and applies mutations. New activity events record project membership at the time of the action, so moves and deletions remain visible in the relevant project history. Seed activity uses the current hierarchy as a fallback.
- `server/json-workspace-repository.js` initializes `data/workspace.json` from `data/seed.json`, writes revisions through atomic file replacement, and retries transient Windows file locks. A future database adapter can implement the `read()` and `transact(expectedRevision, transform)` contract.

### Verification

- `npm.cmd test` passed 21 tests. They cover moves and persistence across restart, sibling order, cycle rejection, stale edits, status and assignee settings, project activity history, invalid saved JSON, temporary Windows file locks, and serving the built client.
- `npm.cmd run build` passed. The Vite development server and its API proxy, and the built app served by Node, both returned successful HTTP responses.
- Chrome checks used temporary JSON files. Verified opening work items through search, moving a task and its child across projects, preserving its key and comment, creating a work item, opening Board, Timeline, and Activity, saving a custom workflow status, and retaining a draft after choosing **Keep editing**. Browser-based drag verification was interrupted when Windows locked.

This release supports one local workspace and one server process per JSON file. Shared accounts, permissions, and database persistence are future work. Setup and the storage path are documented in [README.md](README.md).

### Initial repository release

- Re-ran the production build and all 21 tests before preparing the initial commit for `origin/main`.
- The source release includes the sample seed and npm lockfile. Git ignores the editable workspace JSON, dependency directory, and build output.
