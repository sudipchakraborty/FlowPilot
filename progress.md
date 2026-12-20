# FlowPilot progress

## 2026-12-02 · Initial workspace

FlowPilot starts as a local React and Vite workspace. A loopback Node API owns JSON writes and enforces the hierarchy. The initial release shipped with three sample projects, sample work items, workflow statuses, and assignees.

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

## 2026-12-02 · Fresh workspace

- Changed the default seed to an empty workspace with Backlog, In progress, In review, and Done. New item keys begin at `FP-1`.
- Added a **Create project** action on the empty All work list and documented how to create a first project and add its work in the README.
- Backed up the previous local workspace to a Git-ignored `data/workspace.json.backup-*.json` file, verified the backup, cleared the active workspace, and restarted FlowPilot. The reset incremented the storage revision so stale browser sessions cannot overwrite it.
- All 22 tests and the production build passed. The live API returned zero items, assignees, and activity entries after reset, and Chrome displayed the empty workspace. An isolated Chromium run verified creating the first project and adding a task beneath it.

## 2026-12-02 · Native Python desktop app

The desktop app uses Qt Widgets through PySide6. Its Python core owns workspace validation, actions, and JSON persistence. On first launch, it initializes from the existing browser workspace if present, or from the empty seed when there is no browser workspace. Desktop writes go to a separate JSON file from that point onward.

- `desktop/flowpilot_desktop/core/` ports hierarchy, work item, comment, settings, activity, and validation rules to Python. Its JSON repository checks revisions, serializes writes across desktop processes, and atomically replaces the saved file. The window can accept another repository implementation through its constructor.
- `desktop/flowpilot_desktop/views/` and `editor/` contain native list, board, timeline, activity, item, and move widgets. The desktop shell provides project navigation, filters, search, first-project setup, and workspace settings. Stale dialogs retain their original revision until a save succeeds.
- `Run-Desktop.ps1` prepares the project-local Python environment and launches a native window. The first launch copied both live browser work items at revision 9 to the Git-ignored desktop JSON file. The two snapshots matched after migration. Subsequent edits are saved separately.
- All 16 Python tests and all 22 existing browser tests passed. Offscreen Qt checks exercised first-project creation, scoped task creation, comments, cross-project moves, activity, search, board status changes, drag-and-drop events, and stale-dialog retries. Verified that a responding FlowPilot window opened on Windows and displayed the imported workspace.

## 2026-12-03 · Desktop menus, themes, and workspace transfer

- Desktop is the target for future FlowPilot updates. The native menu bar now provides File, Edit, View, Help, Support, and Theme. Existing shortcuts are available from the corresponding menus.
- Theme applies System, Light, or Dark to open windows and dialogs. System follows Windows appearance. Qt settings retain the theme, selected project, view, and filters for each desktop workspace.
- Item Details exposes **Add child Item** on every tab. The child form fixes the parent to the opened item, and saving a child preserves drafts in the original dialog.
- File exports the complete workspace and portable display preferences to a versioned JSON file. Import validates the file, asks before replacing the active workspace, writes a recovery export, and uses the destination revision to reject stale writes. Support shows the workspace file path, where recovery exports are stored.
- `menus.py` binds native menus to supplied callbacks. `theme.py` applies a theme to a supplied Qt application. `core/transfer.py` works with snapshot and preference inputs and shares the repository's atomic JSON writer.
- All 28 desktop tests and `pip check` passed. Qt checks covered the All work double-click and child action, appearance changes, and import/export across independent temporary workspaces. The updated native Windows window opened and responded. The active workspace JSON hash matched before and after the restart.

## 2026-12-03 · Sidebar project selection

- Clicking a project in the desktop sidebar shows that project as the sole root in List, even when it has no work. The work views scope tasks to the selected project and stop at nested projects, which can be opened separately from the sidebar. All work shows the full hierarchy, and project activity retains its recorded history.
- All 29 desktop tests passed. The navigation regression test clicks three projects in the sidebar, checks the right-hand List for each, and returns to All work to verify the full hierarchy.
- Sidebar clicks now bring the selected project row to the top of the List and expand it. A previous All work scroll position could hide the row when switching through Activity to a project with many items. All 30 desktop tests passed, including the new scrolled-list regression test.

## 2026-12-03 · Projects page

- Replaced the named sidebar project rows and the plus button with one **Projects** navigation entry. It opens a list of all projects on the right in workspace order, including nested projects. Click a row or press Enter on it to open the project's work. **Create project** is available on the page.
- The reusable `views/projects_view.py` widget receives project records and an ID lookup, then emits the selected project ID. The active page uses the existing preferences and import/export format.
- All 31 desktop tests passed. Verified the empty workspace, project creation, and keyboard navigation in a disposable workspace. Confirmed in the running Windows app that the sidebar has one Projects entry and its four project names appear in the right pane.

## 2026-12-03 · Project drag and child actions

- Drag a row in **Projects** onto another project to nest it. The project list delegates the change to the workspace move command, preserves the existing descendants, and rejects circular or self drops. Hover over a project to see its current hierarchy path.
- Right-click a project and choose **Add child item**. The existing item dialog fixes the parent to the clicked project and defaults the child type to Epic.
- All 33 desktop tests passed. In a disposable Windows workspace, verified that both actions saved the correct parent IDs and that an existing child stayed with the moved project. Reloaded the updated app on the regular workspace without changing its workspace JSON.

## 2026-12-03 · Expandable Projects folders

- Projects uses a native tree with one row per project or child item. A single click selects a row. Double-click or Enter opens it. The **+** and **−** controls show and hide descendants, including work items and nested projects.
- `view_model.project_rows()` supplies the project hierarchy from saved records. The tree keeps selection and expanded folders during refresh, and expands the destination after a project is moved into it. Drag-to-nest and the project context menu use the same workspace commands as before.
- All 35 desktop tests passed, including folder expansion, opening child items, and hierarchy ordering. Verified in the Windows app that expanding Door controller reveals Smart Home, that a single click selects it, and that a double-click opens its work.

## 2026-12-03 · Child-row actions and project schedules

- Every row in the Projects tree can create a child from its context menu and can be dragged onto another row to change its parent. Existing descendants move with it, and circular drops are rejected. List and Board context menus also expose **Add child item**.
- Item forms now have a **Scheduling** tab for predecessor links and optional three-point duration estimates. Older records still open. The workspace rejects circular or invalid dependencies and removes references to deleted items. Scheduling data is included in the existing JSON export and import flow.
- **Gantt** extends the former Timeline with a calendar axis, date scaling, scrolling, and an Unscheduled section. The saved Timeline view key still opens Gantt.
- **PERT** shows prerequisite arrows, expected durations, and slack, with critical paths highlighted when there are complete durations and no external prerequisites. It uses the work in the open project and displays cross-project prerequisites separately.
- All 47 desktop tests passed. Rendered and inspected both charts with Windows Qt using a disposable project. Its PERT chart showed the expected 10-day critical path and the Gantt chart separated dated and unscheduled work. The updated desktop app launched on the regular workspace without changing its workspace JSON.

## 2026-12-03 · Move Up and Move Down

- The **Projects** and **List** context menus now move a row one position among its visible siblings. The commands preserve the item's parent and descendants, and disable the corresponding direction at a boundary.
- The shared menu uses `view_model.sibling_moves()` to compute a saved-order insertion point. Both views submit it through the existing move command, so selection, workspace persistence, and activity history follow the normal move path.
- All 51 desktop tests passed, including project and child-row menu moves, hidden sibling boundaries, and descendant preservation. Reopened the updated Windows app without changing its workspace JSON.

## 2026-12-03 · Drag to reorder siblings

- In **Projects** and **List**, dropping onto a sibling moves the dragged item to the target's position under the same parent. Move down to insert after the target, or move up to insert before it. **Shift** forces nesting, and a drop onto an item under a different parent nests by default. List retains its explicit top-edge insertion gesture.
- Both trees use one drop resolver for the preview and saved move. Insertion lines show the new sibling position, including after the visible children of an expanded row. An outline marks nesting.
- All 55 desktop tests passed. Windows Qt checks verified the insertion line after an expanded subtree and the nesting outline when Shift is held. Reopened the updated app without changing the regular workspace JSON.

## 2026-12-03 · Assignee details

- Desktop **Workspace settings → Assignees** now supports optional **EMP Code**, **Mobile No.**, and **Email ID** fields in both Add and Edit. These fields use text to preserve leading zeros and phone prefixes.
- The form shares its field definitions with desktop workspace validation. Older assignee records can omit the fields, and clearing a field saves it as blank. The existing workspace save and portable export include the details.
- All 59 desktop tests passed, including saving and reopening the editor and round-tripping the fields through the portable export. Windows Qt checks rendered all three fields in the assignee form. The updated desktop app reopened without changing the regular workspace JSON.

## 2026-12-03 · Create project from blank space

- Right-click blank space in desktop **Projects** to open **Create project**, including when the workspace has no projects yet. The menu invokes the same root-project form as the header button. Right-click an existing row for its item commands.
- All 60 desktop tests passed. The Qt regression test opens both blank-space menus, submits the real form, and checks that the project is saved at the workspace root. Reopened the updated Windows app without changing the regular workspace JSON.

## 2026-12-04 · Desktop collaboration, files, and offline tools

- The native app now opens to local or LAN sign-in. The first local account is an administrator. Administrators manage accounts and workspace settings, Editors update work, and Viewers can read work and download attachments. Named changes appear in Activity. Revoked sessions require sign-in again.
- `collaboration/` provides the authorized workspace adapters, account store, persistent TLS identity, discovery, and host service. One desktop hosts the authoritative JSON workspace. Clients discover hosts over IPv4 or enter the address and port, then connect using the host fingerprint. The Qt client refreshes roughly once per second. Revision checks reject stale writes.
- `attachments/` provides an injected storage interface and an Attachments tab for every saved item or project. Files up to 25 MiB are kept in a sibling folder and linked by stable item ID. Moves and renames preserve that link. Deletion hides the files and preserves recovery data. Back up the attachment folder with the workspace.
- Item and project deletion goes through the same two confirmations from the editor and the offline command console. The console routes create, rename, move, status, and delete through the regular workspace actions. Ask Prabha answers common workspace questions offline and can use an installed local Ollama model for generated responses.
- The desktop uses a navy, slate, and teal palette across System, Light, and Dark. The left navigation can collapse from the top bar or menu and remembers its state by workspace.
- `notifications/` adds SMTP settings, recurring checks, a persistent delivery queue, retries, and duplicate prevention. Configure overdue and issue rules in Workspace settings. The host sends overdue mail to the assignee or fallback address. An open item marked as an issue or given the configured issue status sends to the issue recipient when enabled. Credentials are read from the host process environment.
- Windows Qt checks exercised first-run setup, sign-out and re-entry, the collapsed sidebar, offline commands, and Ask Prabha. Separate Windows processes verified shared work and a 25 MiB attachment over pinned TLS on loopback. The local SMTP test delivered to a disposable relay. Non-loopback HTTPS on this test machine was intercepted by its security software and correctly failed fingerprint verification. A second physical computer and a production mail relay remain unverified.
- The final checks passed 95 desktop tests, 22 browser tests, the Vite production build, the Python dependency check, and PowerShell launcher parsing. The regular desktop workspace matched its pre-test SHA-256 hash.

## 2026-12-07 · Desktop sign-in password visibility

- Added an eye button to the local and LAN sign-in password fields and the first-administrator confirmation field. Passwords start masked. The button reveals or masks its field without changing the typed text.
- `desktop/flowpilot_desktop/password_field.py` provides the reusable Qt input. It takes a field label, character limit, and optional parent, and supplies accessible Show password and Hide password labels.
- All 96 desktop tests passed. Verified all three fields in the sign-in regression test, checked the button with mouse and keyboard in Windows light and dark themes, and reopened the updated desktop sign-in window.

## 2026-12-14 - Local desktop test sign-in

- Created an independent local workspace at data/desktop-workspace.json.test.json with the administrator username flowpilot-test. The workspace and account store are Git-ignored runtime files.
- Verified the new account through the desktop sign-in dialog and left the test workspace's sign-in window open. Reopen it with the desktop launcher using -Workspace data/desktop-workspace.json.test.json. The password is omitted from this log.

## 2026-12-14 - Remembered sign-in and email password recovery

- Added optional remembered sign-in for local workspaces and verified LAN hosts. `remember_sign_in.py` uses Windows Credential Manager with a workspace-specific or host-specific scope and an injectable vault adapter. The sign-in forms fill saved credentials and clear the stored pair when the user clears the checkbox.
- Added recovery email enrollment during first-administrator setup and account editing. `collaboration/recovery.py` issues 10-minute single-use codes, limits requests and attempts, and invalidates active sessions when the password changes. The same recovery dialog and account store support local and LAN accounts.
- `notifications/recovery.py` uses the workspace SMTP settings with TLS or STARTTLS. The recovery dialog takes an injected service, and the LAN host dispatches email requests through a bounded in-memory queue.
- Verified Windows Credential Manager save, read, update, and removal with a disposable entry. Verified that a disposable TLS SMTP relay received a reset email and that its code changed the password. Checked pinned LAN recovery and reopened the updated test workspace to a responsive sign-in window.
- The full desktop run passed 116 tests and pip check. The final targeted run passed all five sign-in UI tests, including the local reset test added during the full run.

## 2026-12-14 - Earlier desktop projects review workspace

- Created an independent project snapshot at data/desktop-workspace.json.earlier-projects.json from the original desktop workspace. The review sign-in uses the local administrator username earlier-projects. Runtime files are Git-ignored.
- Verified the review login through the desktop sign-in dialog and compared its saved project and work item records with the imported snapshot. The account password is omitted from this log.

## 2026-12-18 - Local desktop account recovery

- Reset the administrator password for the default desktop workspace at the owner's request. The local account store rotated the session stamp. No password was saved in this log.
- Verified the new sign-in with the native dialog offscreen and read the workspace as administrator. The workspace JSON was byte-for-byte unchanged. The test and review workspaces were untouched.

## 2026-12-18 - Create and activate local desktop workspaces

- Added **File → Create workspace…** and **File → Make active** in the native desktop app. The creation form sets up an independent administrator and immediately opens an empty workspace. The window title and File menu check mark identify the active workspace.
- Added `workspace_library.py` to publish the account store and workspace together under `<original-file>.workspaces/<id>/`. Folder IDs stay stable across renames. New files use the template's workflow statuses and start with empty projects, activity and assignees. Runtime folders are Git-ignored.
- Moved desktop session setup into `desktop_workspaces.py`. Each local choice uses its own credentials, recovery, attachments, notifications, LAN host and display preferences. The sign-in picker defaults to the last successful local selection. Explicit launcher paths take precedence. Cancellation and failed authentication keep the previous workspace open.
- Documented the workflow and backup location in README.md. Tested the actual Qt menu commands in a temporary workspace, switched back, signed out and reopened the second workspace. Checked Windows rendering for both menus and dialogs. The user's existing workspace and running session were left intact.
- All 132 desktop tests passed with `python -m unittest discover -v` in `desktop/`, including failure handling, credential isolation, preference restoration and explicit launcher overrides.

## 2026-12-18 - Desktop toolbar creation shortcuts

- Added **Create workspace** (grid with a plus) and **Create project** (folder with a plus) to the top bar between the location and connection badge. The reusable `creation_shortcuts.py` module takes the existing File menu actions so both entry points share dialogs, shortcuts and permissions.
- The buttons have accessible names, hover labels and icons that follow the active theme. On narrow windows the account badge can show a shorter label, and long locations keep their full text in a tooltip.
- Verified both buttons with Qt mouse clicks using disposable workspaces. Canceling left the original intact, creating a workspace activated it, and the project was saved at its root. The viewer account could not create projects. Checked the marked position in Windows light and dark themes at 150% scaling and at the minimum window width.
- The desktop suite passed 134 tests. All three focused toolbar tests passed after adding the layout and icon regression check. A separate Qt run confirmed Ctrl+Shift+N, switching workspaces and reopening the saved project. Launched the updated desktop sign-in window without closing the earlier session.

## 2026-12-18 - Bottom-left workspace switcher

- Added **Switch workspace** below Workspace settings and linked it to **File → Switch workspace…**. When the sidebar is hidden, the same button moves to the left of Command console. The bottom bar accepts a control from its host window.
- The picker marks the current local workspace and supports local sign-in and LAN connections. Canceling or entering an incorrect password keeps the previous session open. **File → Sign out** ends the session and returns to sign-in. **Make active** remains available for selecting a workspace by name.
- Verified the placement in Windows light and dark themes. Used temporary workspaces to test switching in both directions, restoring a hidden sidebar, canceling, retaining saved preferences and signing out. Also switched from a local administrator to a viewer on a TLS loopback host and back. No second physical computer was used.
- All 138 desktop tests passed. The updated desktop app launched to a responsive sign-in window while the earlier session remained open.

## 2026-12-18 - Profile settings, workspace transfer and Windows packages

- Published the previously untracked native app, tests and launcher in the preceding commit `f02f38d`, together with the empty seed and its existing browser starter. Keep live data under `data/` and exported `.flowpilot` files out of Git.
- The bottom-left gear beside **Switch workspace** and the top-right picture open **Profile settings** for every signed-in role. Both controls remain available with the sidebar closed. `profile_controls.py` renders initials or the user's circular photo and prepares centered copies of JPG and PNG files. `profile_dialog.py` previews changes, checks confirmation and clears passwords when closed.
- Local and pinned LAN sessions use `read_profile` and `save_profile` on their authenticated workspace. Only the signed-in account can be changed here. Display names and profile photos are separate from project data. Changing a recovery email or password requires the current password. A password change keeps the initiating session active, revokes older sessions and refreshes only a matching remembered sign-in on this computer.
- **File → Export workspace…** saves the signed-in workspace. The default `.flowpilot` archive includes live attachments, identifiers, timestamps and display preferences. JSON is available without files. Both formats are unencrypted. Accounts, photos, host keys, notification settings and delivery queues stay on the host.
- **File → Import workspace…** lets a local administrator create an independent, named copy from either format. `workspace_package.py` validates members and metadata and restores files through the attachment store in a staging directory. `workspace_library.py` publishes the complete copy with a new administrator. **Replace active from JSON…** remains a separate confirmed action with a recovery copy.
- Run `Build-Desktop.ps1` on Windows x64 for `desktop/dist/FlowPilot.exe` and `desktop/dist/FlowPilot-Setup.msi`. The scripts in `desktop/windows/` use PyInstaller, the existing SVG, an empty template and WiX. These generated files stay local. Packaged workspaces default to `%LOCALAPPDATA%\FlowPilot\data`. The installed shortcuts on this computer use `--library` with the original `data/desktop-workspace.json` so existing accounts and the last workspace selection remain available.
- Verified a per-user MSI installation, matching executable SHA-256, all 69 embedded desktop Python modules against the source, isolated first-run storage and the desktop shortcut opening a responsive **Open FlowPilot** window. All 11 existing JSON files under data retained their original hashes. Both packages are unsigned. LAN tests used TLS loopback. A second physical PC was unavailable.
- All 156 desktop tests passed, along with pip check and the Vite build. All 22 browser tests passed on rerun after an intermittent Windows sharing lock. Checked native rendering at 150% scaling with light and dark themes, the minimum window width and the sidebar collapsed. Temporary accounts covered photo preview, removal, fresh sign-in, saved password scope and attachment transfer.

## 2026-12-18 - Profile photos from a file or camera

- Resumed the interrupted profile change in FlowPilot Desktop. Open **Profile settings** from the gear or avatar. **Choose file…** keeps the JPG and PNG picker. **Camera…** opens a square preview with a device selector when several cameras are available. **Take photo** stops the camera. **Retake** starts a fresh preview and **Use photo** stages the shot until **Save changes**.
- `desktop/flowpilot_desktop/camera_capture.py` provides a reusable `capture_photo(parent)` dialog with Qt Multimedia loaded on demand. It handles orientation, mirroring, device changes, delayed frames, permission or startup failures and an eight-second timeout. Restoring a review or error screen keeps the camera off. The module records no audio and writes no camera files.
- Both input paths use `profile_image_png` in `profile_controls.py` to make a centered PNG up to 256 × 256 without source metadata. Canceling or failing to capture leaves the previous selection intact. Existing local and LAN accounts use the same save operation. Added the matching PySide6 Addons dependency and updated the README.
- Rebuilt `desktop/dist/FlowPilot.exe` and `desktop/dist/FlowPilot-Setup.msi` with `Build-Desktop.ps1` and upgraded the per-user installation. Both unsigned packages retain the project version 0.1.0. Restored and verified the desktop and Start menu shortcuts with their existing `--library` arguments. The installed EXE matched the build, the shortcut opened a responsive **Open FlowPilot** window and the 11 existing JSON files under `data/` retained their hashes.
- Checked the profile and camera dialogs in light and dark themes at 150% Windows scaling. Compared all 71 bundled FlowPilot modules with source and loaded both bundled multimedia plugins. Generated video passed through the extracted Qt capture session and preview, including retaking and confirming the crop. A separate test saved a generated photo over pinned TLS on loopback and verified it after a fresh sign-in. No physical camera was activated or second PC used.
- All 164 desktop tests and 22 browser tests passed. Both Python environments passed `pip check`. Additional checks confirmed file selection with multimedia unavailable and rejected delayed video frames from a previous camera after switching inputs.
- Re-ran all 12 camera and profile settings tests and `pip check` before publishing to `origin/main`. The commit includes the source, dependency, tests and documentation. Windows packages and workspace data remain local.

## 2026-12-18 - Personal workspaces, recovery email and comment lists

- Desktop users signed in on **This computer** can click **+** beside **Workspaces**, enter a single name and start working immediately. `workspace_list.py` handles selection, keyboard navigation and the active check. `desktop_workspaces.py` revalidates the session for each sidebar, menu or picker switch. An independent workspace or LAN connection still requires authentication. A confirmation protects active LAN clients when leaving a shared workspace.
- `workspace_library.py` publishes a complete workspace in a separate folder. `collaboration/accounts.py` links its owner to the original account by stable identity. It copies neither a password hash nor teammates. The owner has admin rights in the new workspace while the original role stays unchanged. Profile, recovery and password changes follow the owner. Deleting the original account revokes the link, even when a new user takes the old name. Back up the original accounts and the workspaces directory together. Imports still provision an independent administrator.
- New workspaces inherit the current theme and keep separate preferences thereafter. `theme.py` avoids restyling the application on same-theme switches. A native Windows check at 150% scaling created a temporary library and switched four times by mouse without sign-in. The displayed item set matched each workspace.
- **Workspace settings → Email & notifications** accepts the sender, SMTP host, encryption, port, username and password or app password. `notifications/credentials.py` uses Windows Credential Manager scoped to the workspace and relay, supports removal and restores previous credentials on a failed settings transaction. The optional `FLOWPILOT_SMTP_PASSWORD` fallback remains available. The recovery address belongs in **Profile settings**. Linked owners use the original account's relay with authorization checked again on save. Recovery requires TLS or STARTTLS. Local members and notifications use the current workspace's mail settings.
- `editor/comments.py` adds Text, Checklist, Bullets and Numbered controls, selection formatting, Enter to continue or leave a list, Ctrl+Space to toggle a draft item, a length counter and Ctrl+Enter to post. `core/comment_text.py` keeps lists in plain text. The `setCommentCheck` operation lets editors and administrators check posted items locally and over LAN. Viewers have read-only access.
- Built Windows version 0.1.1 with `.\Build-Desktop.ps1 -UpgradeLibrary .\data\desktop-workspace.json`. The unsigned EXE, standard MSI and **FlowPilot-Update-This-PC.msi** are in `desktop/dist/`. Read both MSI databases and compared their embedded executable hashes with the standalone build. Only the local updater adds the existing library path to both shortcuts. The update was prepared without installing or closing the user's session. The installed EXE and all 11 existing data JSON files retained their original hashes.
- All 201 desktop tests and 22 browser tests passed. Both Python environments passed `pip check`. All 75 embedded FlowPilot modules matched their sources. The extracted build passed a Windows Qt check of personal workspace creation, switching, recovery settings and all four comment formats. Password recovery used a simulated SMTP service. A temporary Windows credential was saved and removed. No external email was sent. LAN coverage used TLS loopback.

## 2026-12-18 - Superuser administration for the desktop library

- Open **Edit → Superuser…** locally from the original administrator's account or its linked workspaces. `administration/unlock.py` asks for the current FlowPilot password. Older libraries use the first remaining local administrator in the original account file. The next account write records the library administrator separately from workspace ownership. The menu is unavailable to LAN clients and unrelated workspace administrators. Transferring the original workspace preserves the original superuser.
- `administration/models.py`, `service.py` and `dialog.py` separate password-free display records, authorized operations and searchable Qt tabs. **Users** can add a user, edit display name, role and recovery email, reset passwords and delete accounts with confirmation. A reset invalidates active sessions and outstanding recovery codes. Matching saved local sign-ins are cleared. The current superuser cannot be removed or demoted. Only the superuser can change the home recovery relay.
- **Workspaces** transfers ownership to a local user or a user from another workspace. A local owner receives the Admin role. A linked owner receives a reference to the original sign-in. Former linked owners lose access and other local accounts remain. `collaboration/accounts.py`, `collaboration/recovery.py`, `workspace_library.py` and `desktop_workspaces.py` handle direct-login aliases for name collisions, validated switching, profiles and recovery. Both Superuser and Collaboration require transfer before deleting an owner. The original workspace reopens if a superuser transfers away their active linked workspace.
- **Projects** moves a selected project and all descendants into a recipient's existing workspace or a new one created for them. `administration/project_move.py` checks both revisions and the live account under locks. It preserves comments, attachments and scheduling links within the subtree, maps assignees and statuses, resolves key and ID collisions and records the move in both histories. External dependencies must be resolved first. If the source write fails, the service attempts to restore the previous destination. A process interruption or rollback failure between the two file replacements can leave a complete copy in each workspace. Retired attachments stay outside the live source view, as for item deletion.
- Rebuilt the unsigned Windows 0.1.2 EXE and both MSIs under `desktop/dist/`. The local updater's desktop and Start menu shortcut arguments retain the library path. Both embedded payload hashes matched the standalone EXE. All 81 bundled modules matched source. Using the extracted build and temporary data at 150% scaling, verified unlocking, user edits and password reset, background project moves, workspace transfer, deletion protection and deleting a non-owner. Captures of the three tabs are in `desktop/dist/Superuser-preview/`. The installed application and all 11 data JSON files retained their previous hashes. No installation or live account change was performed.
- Final checks passed with 238 desktop tests, 22 browser tests, `pip check` in both Python environments and a clean whitespace check. Project transfer tests include stale data, concurrent changes, dependency boundaries, failed writes and failed rollback. A separate pair of simultaneous opposite-direction moves committed once, rejected one stale move and retained all six test items.

## 2026-12-18 - Direct startup and explicit sign-out

- In Windows desktop sign-in, **Remember sign-in and open automatically** saves a login using the existing Windows Credential Manager adapter. Closing the window or choosing **File → Exit** preserves this choice. On the next launch, `DesktopWorkspaces.startup()` checks the saved credentials and opens the last workspace before constructing any login dialog. Clearing the checkbox, missing or invalid credentials, a removed workspace or changed access require manual sign-in.
- `startup_session.py` records only the destination and account binding in per-library preferences. Credentials and network session tokens stay out of settings. Switching to a linked workspace retains the original vault entry. A previously saved login is recognized on upgrade, including a single-owner linked workspace when only its original login was remembered. The application avoids guessing an account for shared workspaces.
- **File → Sign out** records the manual sign-in requirement before closing. It removes matching saved credentials, including linked aliases, and leaves unrelated users' credentials alone. Even if Windows cannot remove a saved entry, cancelling login and restarting still require a fresh sign-in. Resetting the signed-in superuser's own password follows the same path.
- `collaboration/lan_resume.py` reconnects only to the saved host and port with the verified TLS fingerprint and matching user. An invalid pin or unavailable host returns to login. Tests used a disposable TLS loopback host.
- Built Windows 0.1.3 with `.\Build-Desktop.ps1 -UpgradeLibrary .\data\desktop-workspace.json`. Both unsigned MSIs contain the same verified EXE. The local updater retains the library in both shortcut arguments. All 83 embedded Python modules matched source. With the extracted build and a temporary Windows vault entry, the native Qt event loop opened the correct workspace directly, repeated the check after a sidebar switch, returned to login after sign-out and stayed signed out on restart. Temporary credentials were removed. The installed program and all 11 data JSON files retained their initial hashes. No update was installed.
- All 258 desktop tests and 22 browser tests passed. Both Python environments passed `pip check`. The startup tests include cancellation, unavailable credential storage, invalid passwords, recreated users, transferred workspaces and explicit logout through the File menu.

## 2026-12-18 - Windows 0.1.4 and 0.1.5 application updates and private project sync

- Added two separate GitHub workflows to the native desktop app. The public `desktop-updates` branch holds a Windows executable and a signed manifest. Project files go to a separately configured private repository. The build uses only the empty seed, public artwork, application version and runtime. Credentials and the local shortcut installer stay off the public branch.
- `updater/client.py` verifies Ed25519 metadata, a strictly newer numeric version, an immutable Git commit, the byte count and SHA-256. `updater/ui.py` checks once after the first packaged workspace opens, waits for modal editors, and offers **Update now** or **Later**. **Help → Check for updates…** runs the same check manually. The hidden Windows helper in `updater/install.py` stages a verified executable, waits for the GUI and bootstrapper, replaces the file and restarts with the original library. It rolls back immediate restart failures. The MSI registration retains its installed version after future executable swaps.
- `desktop/windows/publish_update.py` reads the existing signing credential from the Windows vault, compares the executable's Windows resources with the source version, signs and verifies in an isolated Git repository and publishes only with `--publish`. Publish newer tested builds with the README commands. Keep the signing credential secure and backed up separately. The in-app signature does not sign Windows MSI or EXE files with Authenticode.
- `git_sync/controller.py` and `dialog.py` add **Edit → Project sync…**, **Sync now** and a clickable status indicator. A single worker compares the current local workspace at open, every 60 or 10 seconds and on exit or switch. Local changes made during a transfer remain pending. A failed connection leaves both the original data and the last common state available for retry.
- `git_sync/engine.py` compares the common digest and Git file revision. `remote.py` verifies private visibility, handles rate limits and rejects concurrent writes. `snapshot.py` verifies the package, serializes attachment access with JSON changes and preserves a backup before applying a new version. Conflicting changes and remote deletion require an explicit administrator decision. Backups under `<file>.sync-backups` are retained until removed. Restore both the JSON and the corresponding attachment directory together if a power failure interrupts replacement.
- Preferences and revision history are per workspace path under the Windows user's local app data. Git Credential Manager or an optional vault token provides private repository access. Only active project contents and attachments are packed. Accounts, local preferences, passwords and notification databases stay on the computer. Use the same private repository and key on another computer in an empty workspace. All repository readers have access to Git history. The package limit is 100 MiB.
- With authorization, created a dedicated private repository and enabled only the last active workspace with a 60-second interval. Verified the private flag and file ID, downloaded the published package into a separate empty workspace and compared its logical digest with the original. A second check reported no changes. The original workspace files were left in place.
- The first signed release (0.1.4) published at `8f809e2`. On this network the raw download host repeatedly timed out for both the manifest and executable. Version 0.1.5 checks GitHub's Contents API first and can fall back to the raw host. A live check downloaded all 61,469,792 bytes of the previous release through the API and matched the signed SHA-256. The public app check sends no project credentials. The publisher now fetches the previous release at depth one with its full executable, because a partial fetch failed when pushing a second release in testing.
- Final Windows release 0.1.5 published on `desktop-updates` at `4ca9cba`, with immutable executable commit `2f8f86a`. Live checks from 0.1.4 and 0.1.5 verified the newer-version and up-to-date paths. Downloaded the complete executable and verified SHA-256 `e7e220eab1aea34e2032ba002c1133f3e03a1d3694a6ab9ea445a6fbf8dfbc8b`. The publisher test covers two consecutive releases in an isolated repository. Windows helper tests cover waiting for both processes, a failed restart, rollback and rejection of corrupted bytes.
- Final verification passed 310 desktop tests and dependency checks for both environments. One intermediate browser run returned HTTP 500. All 22 browser tests passed in four consecutive reruns. The extracted package matched all 95 desktop modules, the approved empty seed and the build version. Native Qt testing used a temporary vault identity and a disposable library, covering startup, switch, logout and restart. A separate read-only live GitHub test observed the initial download, window refresh, 10-second comparison and final close check with no upload.
- With explicit approval, upgraded this PC from 0.1.0 to 0.1.5 using the library-specific MSI after confirming the installed app was closed. Verified both MSI payloads, both installed shortcut arguments, the installed EXE digest, startup in the correct workspace and a newly recorded sync baseline after launch. All 11 original library JSON files retained their hashes. The installed app was left open. The build and local QA output are ignored by Git.

## 2026-12-18 - Additional workspace sync configuration

- Enabled the selected second local workspace in the existing private data repository using a distinct key, the current Git sign-in and the one-minute interval. No application code or credentials changed. The first package was empty, as expected. Downloaded it and verified its content against the local workspace. The installed desktop app reopened with the saved settings and reported that the project and attachments were in sync. The first workspace retains its own key.

## 2026-12-19 - Drag to reorder rows in a saved desktop comment

- In **Comments**, editors and administrators can drag a nonblank row up or down within its own dated comment. An insertion line shows where the row will land. Release to save, hold near the edges to scroll, or press **Esc** to cancel. Dates, blank rows and separate comments cannot be drop targets. Viewers remain read-only. The README covers the gesture.
- `desktop/flowpilot_desktop/editor/row_reorder.py` supplies a reusable Qt list with a group callback and a move signal. `comments.py` maps visible rows to saved comment IDs and line numbers. `item_dialog.py` refreshes only the history after a successful write, preserving drafts and scroll position. A failed write leaves the original order visible.
- `core/comment_text.py` and `core/workspace.py` implement `reorderCommentLine` with zero-based `line` and final `toLine`. The action preserves the comment ID, timestamp, literal markers, check state and LF or CRLF separators. It updates the work item and records one activity. `collaboration/accounts.py` applies editor and administrator permissions locally and over LAN.
- The full suite exposed an existing Python 3.11.7 parser error in the notification scan that runs after saves. `core/mailbox.py` now rejects an address ending in `@` before parsing so the scheduler can use its configured fallback.
- `desktop/tests/test_comments.py` and `test_comment_move.py` cover mouse operations, cancellation, scrolling, failures, permissions, revisions and saved order. A separate offscreen Qt check dragged a checked row in both directions through the modal item editor and a disposable HTTPS workspace, reopened the item, read the saved JSON and confirmed viewer writes were rejected.
- Final checks passed with 372 desktop tests, 22 browser tests, `pip check` and `git diff --check`. Verified the modal drag workflow at default scale and 150% scale. The existing Code Sync watcher automatically published the source and tests on `main`. No installer or live workspace data changed.

## 2026-12-19 - Select and copy saved comments as plain text

- Added **Select all** and **Copy as text** above the desktop Comments history for editors and viewers. **Select all** covers the current item's saved comment lines, excluding date headers. Ctrl-click and Shift-click select individual rows or a range. Ctrl+A and Ctrl+C work when the list has focus. The draft editor keeps its own shortcuts.
- `desktop/flowpilot_desktop/editor/comments.py` adds a reusable `CommentSelectionBar` bound to `CommentHistory`. Copy writes only plain text to the clipboard in display order. Both checked and unchecked rows contribute their labels, with no checkbox markers or strikethrough. Interior blank lines and unbroken links survive. The action leaves stored data and drafts untouched.
- `editor/item_dialog.py` places the controls outside the editor-only composer. `editor/row_reorder.py` leaves modified gestures to native selection. An unmodified drag still moves a single row. Updated the README and `desktop/tests/test_comments.py` with selection, paste, shortcut, read-only, empty list and reload coverage.
- All 377 desktop tests and 22 browser tests passed. Offscreen Qt checks verified pasting into the draft editor, copying 450 lines across three comments in both editor and viewer sessions, and reordering one row after Select all at 150% display scaling. No live workspace data changed.
- Rechecked all 34 comment tests and the pending diff before publishing to `origin/main`. This commit includes the selection and copy changes, tests, and outstanding documentation for both comment updates. The earlier drag implementation was already on GitHub.

## 2026-12-19 - Add children at every level of List and Projects

- Editors and administrators can click **+** on any visible row, including top-level projects, existing parents, collapsed branches, and nested work. The form locks the selected parent. Choose **Project** under **Type** for a subproject or keep the existing suggested child type. The folder-plus toolbar shortcut still creates a workspace-root project. Viewers retain expansion arrows without add controls.
- `desktop/flowpilot_desktop/views/child_action_tree.py` provides a reusable tree and name-column delegate. A configurable ID role binds a click to the same row on press and release. Native arrows control expansion independently. The name column reserves space for deep branches and scrolls horizontally when needed. Saving a visible child expands its parent and scrolls to the new row. Cancelling leaves the branch unchanged.
- `views/list_view.py` and `views/projects_view.py` share the control and the context-menu creation path. Removed the leaf-only restriction and the Projects plus/minus expansion symbols. `app.py` points users to Projects after creating a subproject in an open project's own work list. Project scope, type defaults and storage rules are unchanged. Updated the desktop instructions in the README.
- `desktop/tests/test_workspace_menus.py` covers clicks across hierarchy levels, expansion, filtered rows, viewers, fixed-parent subproject creation in both trees, scoped-project feedback and a 22-level hierarchy in a narrow window.
- All 379 desktop tests and 22 browser tests passed, along with `pip check` and `git diff --check`. Offscreen Qt checks verified both layout directions, 150% scaling, cancelled creation and seven saved items in a disposable workspace after reopening. The existing Code Sync watcher published the source and tests through `27e38f9`. No live project data or installer changed.

## 2026-12-19 - Contact support from the desktop menu

- `desktop/flowpilot_desktop/menus.py` and `app.py` open **Contact support** with one click on **Support**. **Workspace information** moved to **Help**. Updated Quick start and the README for these commands and the separate tree expansion and add buttons.
- `support_dialog.py` collects a required subject and description, an editable display name, an optional reply email and an optional image. The account recovery email is never prefilled. A background job blocks repeat submissions, keeps the draft open on failure and confirms server acceptance in the status bar. Drafts are held in memory. Viewers and LAN users can submit. Authorized local administrators can open **Email setup…** with a fresh permission check at save time.
- `support_image.py` checks file contents, dimensions and size, applies orientation and previews a PNG or JPEG. Both input and output are limited to 5 MiB, with a 24 megapixel limit. The outgoing image has a generic filename and no original metadata. The user can replace or remove it before sending.
- `support_mail.py` prepares a plain text email with optional Reply-To and image. The default relay uses TLS on `smtp.gmail.com` port 465 and delivers to `info@sukalyanai.com`. `notifications/smtp.py` shares the transport with support mail. The support credential remains independent of reminders and account recovery. See the local settings update below for the current setup.
- `desktop/tests/test_support_dialog.py`, `test_support_image.py` and `test_support_mail.py` cover menu interaction, permissions, credential handling, validation, image cleanup, SMTP messages, failure and retry. A disposable loopback TLS server also received exactly one authenticated submission from the menu with Unicode subject, multiline text, reply address and sanitized PNG. The workspace revision stayed unchanged. The form was checked in light and dark themes and on a small display at 150% scaling. No live mail was sent.
- All 404 desktop tests and 22 browser tests passed, including 25 new support tests. A separate run of 51 dialog, menu, credential and notification tests passed at 150% scaling. A local TLS login rejection sent no envelope or message content and preserved the draft and image. `pip check`, `git diff --check` and syntax and whitespace checks on the six new files passed.

## 2026-12-19 - Private support email configuration

- Set the requested sender, password, relay and recipient in a local project-root `.env`. Removed the previous hardcoded sender. `.gitignore` excludes `.env` and `.env.*` and Code Sync excludes hidden files. The password is stored as plain text locally and is absent from the tracked instructions, tests and installer.
- Added `desktop/flowpilot_desktop/settings_file.py` to read selected literal settings from a specified UTF-8 file without expanding variables or modifying the process environment. `support_mail.py` uses the root beside `Run-Desktop.ps1` for source launches and `%LOCALAPPDATA%\FlowPilot` for installed copies. The current working directory and selected workspace do not control this location.
- The six support keys are read together on opening **Support**. File settings bypass Windows Credential Manager and process settings to keep the credential with its intended relay. `support_dialog.py` hides **Email setup…** in this case. Clients without file settings can still configure a sender through process variables and use the vault. Updated README setup steps and the support and source publishing tests.
- All 407 desktop tests and 22 browser tests passed. Verified simulated submission from the form with the local settings and verified the installed app path separately. Git ignores the file and a check of tracked and unignored files found no copy of the supplied password.
- A separate live delivery test through the desktop support service returned SMTP 250. Confirmed the matching message in the support inbox. No attachment or workspace content was sent.
- Before publishing, reran 74 desktop tests covering support, project menus, SMTP, notifications and source publishing, plus all 22 browser tests. All passed. The commit includes the Support implementation and documentation for adding children at any project level. Local credentials and editor preferences stay outside Git.

## 2026-12-19 - FlowPilot source pull

- Fast-forwarded main from 949c26c to 0bd6338. The incoming commit adds source sync across PCs and updates desktop list editing, comment handling and progress indicators. Verified that local main matched the live origin/main after the pull. No setup scripts or application tests were run.

## 2026-12-20 - Keep the Windows desktop icon aligned with VS Code

- The desktop icon still opened the installed 0.1.5 EXE after the source pull. Both copies pointed to the same home library. Added `Run-Desktop.ps1 -DesktopShortcut -PrepareOnly` for one-time setup and `-Library` for restoring an existing library. The icon now runs the checkout's launcher, including its dependency check. Close and reopen FlowPilot to load subsequent source changes.
- The launcher records the opt-in under `%LOCALAPPDATA%\FlowPilot\source-shortcut.json`. A normal source run repairs a matching library-specific installer shortcut if an MSI puts it back. Other applications, checkouts and libraries are left alone. The README covers setup and reversal. This is independent of automatic code publishing and the signed release feed.
- Applied the setting on this PC and backed up the original link to `%LOCALAPPDATA%\FlowPilot\FlowPilot.lnk.bak`. Launched the real redirected desktop shortcut and verified a responding native window from the checkout with `--library` pointing to the existing home file. The icon was retained. The installed EXE, Start menu link and all 19 data JSON files had unchanged hashes after launch.
- `desktop/tests/test_desktop_shortcut.py` exercises Windows links on a temporary desktop, including a source edit after setup, an installer reset, repeated launches and conflicts. Also checked a new shortcut with a custom library path containing spaces and symbols, repeated setup, and rejection of conflicting launch options.
- All 365 desktop tests and 22 browser tests passed on this PC. The desktop shortcut was verified on Windows. The MSI reset was simulated using a real temporary link, without reinstalling the app.
- Before publishing, rebased the shortcut fix onto `117a98c` and retained both sets of progress notes. All eight shortcut, Windows launch and source policy tests passed on the combined checkout. The full suite results above predate that rebase.
