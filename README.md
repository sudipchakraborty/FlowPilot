# FlowPilot

FlowPilot is a native Python desktop workspace for planning and tracking projects. Projects, epics, tasks, and subtasks share a flexible hierarchy. Each item can live at the workspace root or under another item. This repository also contains a React browser app.

## Run the desktop app on Windows

On 64-bit Windows, open **FlowPilot-Setup.msi** to install FlowPilot for your Windows account. Launch **FlowPilot** from the desktop or Start menu. The standalone **FlowPilot.exe** also runs directly. Both packages include the Python and Qt runtime and work offline.

On a new computer, create the first local administrator at sign-in. The packaged app stores workspaces under `%LOCALAPPDATA%\FlowPilot\data` so upgrades and uninstall leave your work in place. Use **File → Import workspace…** to bring over an existing workspace. When using a different local library, a shortcut can start `FlowPilot.exe --library "D:\Example\desktop-workspace.json"` and restore its last active selection. The home file must already exist.

### Run from source or build a Windows package

With Python 3.11–3.14 installed, run this command from the project folder in PowerShell.

```powershell
.\Run-Desktop.ps1
```

The launcher installs the Qt and TLS dependencies into a project-local virtual environment on first use and opens FlowPilot in a native window. Once installed, the desktop app runs offline. For an offline first install, supply a directory of compatible dependencies with `-Wheelhouse D:\FlowPilotWheels`. Add `-Console` to see startup output, or use `-Python` to select a different installed interpreter.

On first launch, FlowPilot copies `data/workspace.json` into `data/desktop-workspace.json` if a browser workspace exists. Otherwise, the desktop workspace starts empty. Changes made through the desktop and browser apps are saved to their own files after that copy. To start a separate desktop workspace, use `-Workspace` with a new JSON path. Use `-ImportFrom` with `-Workspace` to copy an existing snapshot to that new path.

To build the standalone EXE and the MSI from source, use 64-bit Python 3.11–3.14 and .NET SDK 9 or newer on Windows x64. Run `.\Build-Desktop.ps1` from the repository root. The script installs its build tools locally, uses the version in `package.json` by default, and writes both files to `desktop\dist\`. It bundles the empty workspace template and the FlowPilot logo. Keep your working data and exports separate from the source files.

### Create and switch local workspaces

1. In the desktop app, choose **File → Create workspace…**. Enter a workspace name and set up its administrator. You can keep the suggested username and add a recovery email.
2. Select **Create and make active**. The empty workspace opens immediately. It has its own accounts, projects, attachments, preferences and notification settings.
3. Click **Switch workspace** at the bottom left or choose **File → Switch workspace…**. When the sidebar is hidden, the button sits beside **Command console**. Select a workspace under **This computer** and sign in, or choose **Join LAN workspace**. Canceling keeps your current session open.

**File → Make active** lists the local workspaces and marks the current one with a check. Choose a name to open sign-in with that workspace selected. **File → Sign out** ends the session immediately and returns to the sign-in screen.

The next normal launch preselects the last active local workspace. You can change it in the **Workspace** list under **This computer** before signing in. An explicit `-Workspace` launch starts at the requested file and has its own list of workspaces.

The original file stays in place. New workspaces live in separate folders under `<original-file>.workspaces/` beside it. Use **Support → Workspace information** to see the exact path. Back up this directory with the original workspace. Switching while sharing on LAN asks for confirmation before disconnecting clients.

### Work in the desktop app

- Use the shortcuts beside the workspace name in the top bar. The grid with a plus opens **Create workspace**. The folder with a plus opens **Create project** for the active workspace.
- Click **Projects** in the sidebar to see the project tree on the right. Single-click a row to select it, double-click to open it, or click **+** to show its children. Use **Create project** in the header or right-click blank space to access the same command. **New item** uses the open project as the parent.
- In **Projects** and **List**, drag an item onto a sibling to reorder it. Hold **Shift** while dropping to nest it under the target. Dropping on an item under a different parent also nests it by default. Hover over a row to see its hierarchy path.
- In **Projects**, right-click any row and choose **Add child item** to create work directly under it.
- In **Projects** and **List**, right-click a row and choose **Move Up** or **Move Down** to reorder it among its visible siblings.
- Double-click a work item to open its details, children, and comments. Choose **Add child Item** to create work directly under that item. Choose **Move item** to search for any valid parent or place the item at the workspace root. Use the position control to reorder siblings.
- In **List**, drop at a row’s top edge to insert before it. Drag a card to another **Board** column to change its status. Use **Activity** to see changes.
- Open **Edit → Workspace settings** to configure people and workflow statuses. In **Assignees**, add or edit a person to set their optional **EMP Code**, **Mobile No.**, and **Email ID**. Press `Ctrl+K` to search and `Ctrl+R` to reload the active workspace. Use **Theme** to choose **System**, **Light**, or **Dark**. System follows Windows appearance.
- Use the sidebar toggle in the top bar to collapse or restore navigation. The workspace remembers the choice.
- Open an item or project and select **Attachments** to add files, open a temporary copy, or save a copy. Each file can be up to 25 MiB. Files remain linked to the same item through moves and renames.
- Delete an item or project from its details. The warning shows the number of descendants affected, and you must enter the item key before FlowPilot commits the deletion.
- Open **Command console** at the bottom or press `Ctrl+J`. Enter `help` for offline commands such as `create project "Panel upgrade"`, `rename FP-1 "Panel upgrade phase 2"`, and `delete FP-1`. Deletes use the same two confirmations.
- Open **Ask Prabha** at the bottom to ask about overdue work, open issues, upcoming dates, or a specific item key. Workspace answers run immediately offline. To generate model responses, select **Local Ollama** and enter the exact name of an installed offline model. Set `FLOWPILOT_OLLAMA_MODEL` to prefill the name. FlowPilot connects to `127.0.0.1:11434`. [Ollama chat API](https://docs.ollama.com/api/chat)

### Work together on a local network

1. Open **This computer** and create the first administrator for the workspace. Administrators control accounts and settings. Editors manage projects, items, comments, and attachments. Viewers can read and download attachments.
2. On the host, open **Workspace settings → Collaboration**. Add named accounts, then click **Share on LAN**. Give each user their credentials and share the displayed host IPv4 address, port, and fingerprint through a trusted channel.
3. On other computers, select **Join LAN workspace** at sign-in. Choose a discovered host or enter its IPv4 address and port directly. Paste the fingerprint supplied by the host administrator, then sign in.

Clients refresh from the running host about once per second. The host serializes saves and rejects an edit made against an older revision so two users cannot silently overwrite one another. The default ports are TCP `45318` for the pinned TLS session and UDP `45319` for IPv4 discovery. Direct IP works when broadcast discovery is unavailable. If Windows prompts for network access, allow FlowPilot on the private network used by the team. Keep the host application open while others work. Use **Switch workspace** to reconnect or open a local workspace.

### Edit your profile

Click the **gear** beside **Switch workspace** at the bottom left or the **profile picture** at the top right. Every signed-in user can edit their own profile for the current workspace, including viewers and LAN users. Administrators still manage roles in **Workspace settings → Collaboration**.

- Select **Choose file…** for a JPG or PNG, or **Camera…** for a live preview. If several cameras are connected, select one above the preview. Click **Take photo** to stop the camera and review the shot. Choose **Retake** to try again or **Use photo** to return to the profile.
- Check the circular preview, then select **Save changes**. Both photo sources use a centered square up to 256 pixels wide. Camera frames stay in memory. Only the cropped photo is saved to your workspace account. Canceling the camera keeps your previous selection. **Remove** restores your initials. You can edit your display name without changing your sign-in name.
- To update your recovery email or change your password, enter your current password. For a password change, select **Change password**, enter the new password twice and choose **Save changes**. Other sessions for this account expire. This session stays open and updates a matching saved sign-in on this computer.

### Remember sign-in and reset a password

- Select **Remember sign-in** when signing in on Windows. FlowPilot fills the saved username and password for this local workspace or after you enter the matching LAN host fingerprint. Clear the checkbox to remove the saved sign-in from Windows Credential Manager.
- Set a **Recovery email** when creating the first administrator or in **Workspace settings → Collaboration** when adding or editing an account. Use the email address assigned to that account when requesting a reset.
- Configure the workspace's SMTP relay under **Workspace settings → Notifications** with TLS or STARTTLS. On a LAN workspace, configure SMTP and keep sharing active on the host. Password recovery works independently of overdue and issue email rules.
- Select **Forgot password?** on the applicable sign-in tab, enter your username and recovery email, and request a code. Enter the emailed code and choose a new password within 10 minutes. Then sign in with the new password. Active sessions for that account expire when the password changes.

### Send reminders and issue email

On the workspace host, open **Workspace settings → Notifications** to configure the SMTP relay, sender, and recipient settings. Set `FLOWPILOT_SMTP_PASSWORD` in the host application's environment if the relay requires authentication. A LAN mail relay works without internet access.

When enabled, reminders go to the assignee's email or the fallback address after the item's due date passes in the host's local calendar. **Send issues automatically** sends alerts to the configured issue address when an open item is marked as an issue or enters the configured issue status. The application queues delivery, retries temporary failures, and keeps reminder history across restarts.

### Plan a project schedule

1. Open a project and edit its work items. Enter start and due dates for **Gantt**. In **Scheduling**, choose any predecessors and enter optional optimistic, most likely, and pessimistic estimates in days.
2. Use **Gantt** to see dated work on a common calendar. Change the time scale or scroll the calendar to inspect a specific period. Undated work appears separately.
3. Open **PERT** to see the saved prerequisite links. PERT uses the three-point estimates when available, or the inclusive span of a saved start and due date. A critical path is displayed when the project has complete timing information and no prerequisites outside its scope.

### Transfer a desktop workspace

1. Use **Switch workspace** to sign in to the workspace you want to transfer. Choose **File → Export workspace…** and check its name in the save dialog.
2. Save a `.flowpilot` package to include attachments for current items, or select `.json` to save workspace data without files. Keep the export private. It can contain project details, comments, activity, assignee contact information and attached files.
3. On the destination computer, sign in as a local administrator. Choose **File → Import workspace…**, open the package or JSON export, and set a name and a fresh administrator. **Import and make active** opens a separate local copy and keeps your original workspaces intact.

Both formats transfer the project hierarchy, items, comments, activity, workspace name, statuses, assignees and display preferences. Accounts, profile photos, passwords, LAN identity and notification settings stay on the original host. Set up additional users and notifications separately.

To restore a JSON export **over the active workspace**, use the separate **File → Replace active from JSON…** command as a local administrator. Check the destination name before confirming. FlowPilot first saves a recovery JSON beside the active file. See **Support → Workspace information** for its folder.

Back up the matching `<workspace>.json.attachments/` folder along with its workspace JSON. Deleted items hide their attachments while retaining the files for recovery. Use **Remove** in the Attachments tab to remove an individual file. For a full host backup, preserve the `<workspace>.json.collaboration/` account and TLS identity folder and `<workspace>.json.notifications.sqlite3` notification settings and queue with the app closed. The portable JSON export carries workspace data and display preferences.

The desktop code lives in `desktop/flowpilot_desktop/`. `core/` has the Qt-independent JSON repository and work rules. The desktop window accepts a repository that implements `read()` and `transact(expected_revision, transform)`, so a future database adapter can keep the same widgets. From `desktop/`, run `.\.venv\Scripts\python.exe -m unittest discover -v` to check the desktop code.

## Run the browser app on Windows

Install Node.js 22.12 or later. From the project folder, run these PowerShell commands.

```powershell
npm.cmd ci
npm.cmd run dev
```

The development command starts the Vite frontend and the Node API together. Open [http://127.0.0.1:5173](http://127.0.0.1:5173) to enter your workspace. A new workspace starts empty with four default workflow statuses.

For a production build, stop the development server and run the commands below. The Node server serves both the built app and the API at [http://127.0.0.1:4318](http://127.0.0.1:4318).

```powershell
npm.cmd run build
npm.cmd start
```

Run automated checks with `npm.cmd test`.

## Start your first project

1. In **All work**, click **Create project**, enter a title, and create it.
2. Open the new project from the **Projects** sidebar and click **New item** to add work under it.
3. Open **Board** and move a task from **Backlog** to **In progress**. Open the task to add details, comments, or due dates.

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

- `data/seed.json` contains the default workspace configuration. The API initializes `data/workspace.json` the first time the workspace is opened. The runtime file holds your changes and is ignored by Git. Copy it to back up the workspace.
- `FLOWPILOT_DATA_FILE` sets a different JSON file. `FLOWPILOT_PORT` sets the local API port, which defaults to `4318`. Set these variables before running the app.
- `server/workspace.js` owns workspace validation and actions. `createWorkspaceServer({ repository, distDirectory })` accepts a repository with `read()` and `transact(expectedRevision, transform)`. A future database adapter can implement that interface with transactional revision checks.
- `src/work/` contains the views, `src/editor/` contains the editing and move controls, and `src/workspace/` contains API integration and navigation. These components receive workspace data and actions through their parameters.

The browser app runs on one computer with one workspace and one server process per data file. See [progress.md](progress.md) for implementation notes and verification.
