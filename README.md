# FlowPilot

FlowPilot is a local React workspace for planning and tracking projects. Projects, epics, tasks, and subtasks share a flexible hierarchy. Each item can live at the workspace root or under another item.

## Run on Windows

Install Node.js 22.12 or later. From the project folder, run these PowerShell commands.

```powershell
npm.cmd ci
npm.cmd run dev
```

The development command starts the Vite frontend and the Node API together. Open [http://127.0.0.1:5173](http://127.0.0.1:5173) to load the sample workspace on the first visit.

For a production build, stop the development server and run the commands below. The Node server serves both the built app and the API at [http://127.0.0.1:4318](http://127.0.0.1:4318).

```powershell
npm.cmd run build
npm.cmd start
```

Run automated checks with `npm.cmd test`.

## Work in FlowPilot

- Use **All work** for the workspace hierarchy or select a project to see its descendants. Use **New item** to pick a type and parent, or use the **+** beside **Projects** to start a root project.
- Open an item to edit its title, description, type, status, priority, assignee, and dates. The same panel shows its location, children, and comments.
- Switch between **List**, **Board**, **Timeline**, and **Activity**. Filter by status, assignee, priority, or upcoming due dates. Press `Ctrl+K` to search across the workspace.
- Open a card or use its status selector on the **Board**. Drag cards between status columns to update their status.
- Use **Settings** to rename the workspace and add or edit workflow statuses and assignees.

### Move an item or an entire project

1. Open the item and choose **Move item**.
2. Search by name, path, or key and pick a parent. Choose **Workspace root** to promote the item to the top level.
3. Choose where the item should appear among the destination’s children and confirm the move.

The item retains its key, type, comments, and descendants. The item and its descendants are excluded as destinations to prevent cycles. To move directly in **List**, drag an item by its handle. Drop it inside a row to nest it, on the row’s upper edge to insert before it, or on **Workspace root** to promote it.

## Storage and extension points

- `data/seed.json` contains the sample configuration and work items. The API initializes `data/workspace.json` the first time the workspace is opened. The runtime file holds your changes and is ignored by Git. Copy it to back up the workspace.
- `FLOWPILOT_DATA_FILE` sets a different JSON file. `FLOWPILOT_PORT` sets the local API port, which defaults to `4318`. Set these variables before running the app.
- `server/workspace.js` owns workspace validation and actions. `createWorkspaceServer({ repository, distDirectory })` accepts a repository with `read()` and `transact(expectedRevision, transform)`. A future database adapter can implement that interface with transactional revision checks.
- `src/work/` contains the views, `src/editor/` contains the editing and move controls, and `src/workspace/` contains API integration and navigation. These components receive workspace data and actions through their parameters.

This release runs on one computer with one workspace and one server process per data file. Shared accounts and permissions are outside this release. See [progress.md](progress.md) for implementation notes and verification.
