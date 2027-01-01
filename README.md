# FlowPilot

FlowPilot is a native Python desktop workspace for planning and tracking projects. Projects, epics, tasks, and subtasks share a flexible hierarchy. Each item can live at the workspace root or under another item. This repository also contains a React browser app.

## Run the desktop app on Windows

On 64-bit Windows, open **FlowPilot-Setup.msi** to install FlowPilot for your Windows account. Launch **FlowPilot** from the desktop or Start menu. The standalone **FlowPilot.exe** also runs directly. Both packages include the Python and Qt runtime and work offline.

On a new computer, create the first local administrator at sign-in. The packaged app stores workspaces under `%LOCALAPPDATA%\FlowPilot\data` so upgrades and uninstall leave your work in place. Use **File → Import workspace…** to bring over an existing workspace. When using a different local library, a shortcut can start `FlowPilot.exe --library "D:\Example\desktop-workspace.json"` and restore its last active selection. The home file must already exist.

To install FlowPilot on a new PC, [register for the download link](https://sudipchakraborty.github.io/flowpilot-desktop-releases/). The emailed link always downloads the latest MSI.

### Open the illustrated guide

Click **Help** on the desktop menu bar or press **F1**. You can keep the window open while you work. **Getting started** walks through choosing a workspace, creating a project, adding a task, changing its status on the Board and saving a progress update. Use **Back**, **Next** or any numbered step. The illustrated examples use sample data.

Expand a question under **FAQ** or a guide under **Help topics**. Press **Ctrl+F** in the Help window to search all three sections. Click a matching walkthrough step to see its illustration. Clear the search to return to the previous tab. **Workspace information**, **About FlowPilot** and the update command are at the bottom of the window.

### Windows app updates

For a managed laptop with approved Git and Python, use the [source launcher with pull-only updates](#automatic-updates-for-the-python-desktop-app). The MSI and Start menu copy follow the separate packaged update process below.

The version appears in the startup, sign-in and main window titles and in the desktop icon’s name, such as **FlowPilot 0.2.2**. The icon is renamed when an updated version first opens. The Start menu entry stays **FlowPilot**.

From version 0.2.1, the packaged Windows app checks for a newer published build each time it starts, before sign-in. It downloads the update, verifies it, replaces the old executable and reopens with the same library. No click is needed, and workspaces are not touched. If the check takes longer than 8 seconds or the PC is offline, the current version opens. A release that was installed but rolled back, or failed to download on three launches, is not tried automatically again.

FlowPilot also checks in the background when the first workspace opens. If an automatic update was not possible, it asks instead of restarting while you work. **Update now** downloads the executable, verifies its publisher signature and SHA-256, closes the app normally, then restarts with the same library. **Later** keeps the current version until you check again or reopen FlowPilot. Use **Help → Check for updates…** for a manual check and **Help → About FlowPilot** for the running version. If the first restart fails immediately, the helper attempts to restore the previous executable. Windows Installer may still show the version originally installed by MSI.

The update feed is the public `desktop-updates` branch. Ordinary source commits do not trigger installs. Only a newer signed manifest with a matching executable at its specified Git commit can trigger an update. The in-app signature is separate from Windows Authenticode. Earlier builds need a one-time installation of an update-enabled build.

### Sync a project between computers

1. Sign in locally as an administrator and open **Edit → Project sync…**. Use a dedicated **private** GitHub repository in `owner/repository` format. Choose a unique workspace key such as `design-team`. The package is stored at `workspaces/design-team.flowpilot` on the repository's default branch.
2. Use the current Windows user's GitHub sign-in through Git Credential Manager, or enter a fine-grained token with Contents read and write access to this repository. The optional token is saved in Windows Credential Manager.
3. To use the same login on other PCs, check **Allow sign-in from other PCs** on the computer that manages the workspace accounts. Select **Save and sync** and wait for the status bar to confirm the sync. This also upgrades an existing project without changing its contents. Older project packages alone cannot verify a password.
4. On another PC with access to that private repository, enter the same username and password under **This computer** or **Switch workspace**. If no local account matches, FlowPilot searches configured repositories. After checking the password locally, it downloads the project and attachments and opens a separate copy. No account or workspace setup is needed.
5. On a new PC, select **Open synced workspace…** on the first screen and enter the private repository and your FlowPilot login. You can also use this option to bypass a matching local login. Enter the exact workspace key if multiple projects share a login or the repository has more than 32 projects. A GitHub token entered here is stored in Windows Credential Manager after successful sign-in, separately from **Remember sign-in**.

Usernames and passwords are saved on the PC where they were created. Project sync alone does not copy them. If a login fails on another PC, install version 0.2.0 or later on both PCs, complete step 3 on the original PC, then use **Open synced workspace…** on the other one.

Sharing is optional. To keep accounts independent, leave it off and configure the same repository and key on an empty local workspace on each PC. Mail settings, recovery addresses, profile pictures, display preferences and saved passwords stay on their own computers. LAN clients still use their host.

**Access and privacy.** Give access to the private data repository only to people you trust with all its projects. Sharing adds `workspaces/<key>.signin.json` to that repository. It contains salted, workspace-specific password verifiers for enabled accounts with export access. A reader can test password guesses offline. Use strong, unique passwords. FlowPilot keeps plaintext passwords, local account files, session credentials and recovery data out of this file and out of workspace exports. Screen-only **View** grants cannot download projects.

Manage passwords and permissions on the original PC. Changes take effect on other PCs after publishing and their next online check. Downloaded copies require online verification for each new or remembered sign-in. Turning off **Allow sign-in from other PCs** and completing **Save and sync** withdraws current sign-ins. Do this before disabling sync or changing the destination. Previous Git revisions and existing downloaded files remain. Removing a FlowPilot account does not remove GitHub access.

FlowPilot compares the active workspace on open, every minute by default, and when switching or closing. You can choose 10 seconds instead or use **Edit → Sync now**. When you choose **Sync now** or **Save and sync**, a progress bar appears above the workspace, followed by **Your project is synced** or the reason it was not. A problem stays visible until you dismiss it or a retry succeeds. Automatic checks report only in the bottom status bar. Clicking the status opens the sync settings.

On startup, FlowPilot shows the current step while signing in and loading the workspace. A banner shows the initial project sync and any software update check while you work. When you close a synced workspace, FlowPilot finishes any current transfer and checks for final changes. Keep the computer running until the progress window closes. If sync fails, a notice explains when FlowPilot will retry. Offline edits stay on disk.

When one copy changes, the other receives the complete workspace. If both copies change independently, an administrator can review the conflict and choose **Use local version** or **Use remote version**. There is no automatic merge. Cancel to leave both copies intact. Before applying a download FlowPilot retains the earlier JSON and attachment tree under `<workspace file>.sync-backups`. Backups are retained until removed. A remote deletion also requires a decision.

Each package can be up to 100 MiB. All readers of the data repository can access the project and its Git history, including older attachments. Keep that repository private. Disabling sync stops future transfers and leaves existing history intact.

### Run from source or build a Windows package

With Python 3.11–3.14 installed, run this command from the project folder in PowerShell.

```powershell
.\Run-Desktop.ps1
```

The launcher installs the Qt and TLS dependencies into a project-local virtual environment on first use and opens FlowPilot in a native window. Once installed, the desktop app runs offline. For an offline first install, supply a directory of compatible dependencies with `-Wheelhouse D:\FlowPilotWheels`. Add `-Console` to see startup output, or use `-Python` to select a different installed interpreter.

On first launch, FlowPilot copies `data/workspace.json` into `data/desktop-workspace.json` if a browser workspace exists. Otherwise, the desktop workspace starts empty. Changes made through the desktop and browser apps are saved to their own files after that copy. To start a separate desktop workspace, use `-Workspace` with a new JSON path. Use `-ImportFrom` with `-Workspace` to copy an existing snapshot to that new path.

#### Automatic updates for the Python desktop app

Use a trusted, writable Git clone of `https://github.com/sudipchakraborty/FlowPilot.git` with `main` tracking `origin/main`. Launch the clone through `.\Run-Desktop.ps1` or its desktop icon using a normal Windows account. Keep endpoint protection enabled. The source updater uses the installed Git and Python and never downloads or launches an updater EXE. First-time Python environment setup is separate.

Before opening the library, FlowPilot checks the current commit on GitHub. A newer commit on the same history is fetched and checked before Git fast-forwards a clean checkout. FlowPilot then restarts once with the same Python interpreter and launch arguments. This trusts the people who can write to the repository's `main` branch. The signed Windows release feed and its version numbers are separate.

If the network is unavailable, the checkout has local or staged edits, or the histories conflict, FlowPilot opens the local version. The updater also defers changes to Python dependencies, workspaces, unexpected file types, links, or source files that fail validation. Review these changes manually. Use **Help → Source update status…** to see the last startup result. The local record is in `.git/flowpilot-update-status.json`.

There is no automatic code upload, commit, stash or sign-in watcher in this mode. **Project sync** continues to use your existing workspace preferences. The optional developer feature `Set-CodeSync.ps1` enables two-way publishing instead. If you previously enabled it, use `.\Set-CodeSync.ps1 -Disable` to return to pull-only updates.

To switch an existing standard MSI desktop icon to the Python launcher on another PC, close FlowPilot and run this from the updated clone. It preserves the existing installed library. For an icon with a custom `--library` argument, substitute that exact home path.

```powershell
.\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly -Library "$env:LOCALAPPDATA\FlowPilot\data\desktop-workspace.json"
```

#### Open the same source from the desktop and VS Code

On a development PC, run this once after the home workspace exists. It sets the **FlowPilot** desktop icon to open this checkout through `Run-Desktop.ps1`. Add `-Library "D:\Example\desktop-workspace.json"` for a different existing home file.

```powershell
.\Run-Desktop.ps1 -DesktopShortcut -PrepareOnly
```

After editing or pulling code, close FlowPilot and reopen the icon to load the updated source and restore the last workspace. The launcher also checks for changed dependencies. The Start menu keeps opening the installed release. Open only one copy of a library at a time.

Setup can create a missing icon or replace an installer shortcut pointing to the same library. Other shortcuts stay untouched. If an MSI puts back a shortcut to the same library, or to a default library that does not exist yet, the next ordinary `.\Run-Desktop.ps1` launch repairs it. This setting is local to the Windows user and does not enable two-way code sync. To switch back, remove `%LOCALAPPDATA%\FlowPilot\source-shortcut.json` and copy the installed FlowPilot shortcut from the Start menu to the desktop.

#### Build a Windows package

To build the standalone EXE and the MSI from source, use 64-bit Python 3.11–3.14 and .NET SDK 9 or newer on Windows x64. Run `.\Build-Desktop.ps1` from the repository root. The script installs its build tools locally, uses the version in `package.json` by default, and writes both files to `desktop\dist\`. It bundles the empty workspace template and the FlowPilot logo. Keep your working data and exports separate from the source files.

If your existing shortcuts open a custom library, build with `.\Build-Desktop.ps1 -UpgradeLibrary .\data\desktop-workspace.json`, substituting your actual home file. Close FlowPilot normally when ready to update and run **FlowPilot-Update-This-PC.msi**. Its desktop and Start menu shortcuts include the absolute path of that library. The library's contents stay on the computer. Use **FlowPilot-Setup.msi** for other computers.

To publish an app update, increase the version in `package.json` and the lockfile, run the tests and build with the default version. The publisher reads the Ed25519 signing key from the publisher's Windows Credential Manager and verifies it against the public key in `updater/release.py`. Keep a secure backup of this key. A replacement key will need a migration through an already trusted version. The first command below runs an offline signing check. The second publishes the executable and manifest to the update branch and verifies its new head.

```powershell
.\desktop\.venv\Scripts\python.exe desktop\windows\publish_update.py --exe desktop\dist\FlowPilot.exe
.\desktop\.venv\Scripts\python.exe desktop\windows\publish_update.py --exe desktop\dist\FlowPilot.exe --publish
```

#### Publish an installer for new users

The MSI, release notes, registration page and email service live in the public `sudipchakraborty/flowpilot-desktop-releases` repository. Clone it next to this folder. Its `registration/SETUP.md` covers the one-time email setup.

1. Increase the version as described above and add a matching section to that repository's `CHANGELOG.md`. Commit and push both repositories.
2. Run `.\Build-Desktop.ps1`.
3. Run the publisher. Without `--publish` it only checks the version, release notes, source commit and build time.

```powershell
.\desktop\.venv\Scripts\python.exe desktop\windows\publish_release.py
.\desktop\.venv\Scripts\python.exe desktop\windows\publish_release.py --publish
```

The publisher uses the GitHub sign-in saved by Git. It uploads a hidden draft with the MSI and its checksum, verifies the stored files, publishes the release and downloads the MSI from the emailed address to confirm it. Run `publish_update.py` as well so that installed copies offer the update.

The repository is public, so its releases page can also be opened without registering.

### Keep the source shortcuts on two Windows PCs up to date

Use this only on development PCs. Enabling it automatically commits and **publishes saved code to public GitHub** on `sudipchakraborty/FlowPilot` → `main`. Check `git status` first. Keep credentials, private material and unfinished work outside the watched source or use a separate branch. A pattern check can catch some secrets, but cannot identify every sensitive value.

On each PC, use a separate clone with `main` tracking `origin/main` at `https://github.com/sudipchakraborty/FlowPilot.git`. Configure your Git identity and GitHub write access. With FlowPilot closed, run these commands once in that clone from PowerShell. Stop and review any errors before continuing.

```powershell
git pull --ff-only
.\Set-CodeSync.ps1
```

Right-click your desktop shortcut and open **Properties**. A shortcut running this checkout's `pythonw.exe -m flowpilot_desktop` or `Run-Desktop.ps1` uses the source. A shortcut running `FlowPilot.exe` follows the signed Windows releases. To keep the installed app and create a separate **FlowPilot (source)** shortcut for its library, use the following setup command in place of the second line above. Substitute your actual home file if the shortcut already specifies `--library`. The script prepares the Python environment if missing. Open only one copy of a library at a time.

```powershell
.\Set-CodeSync.ps1 -Library "$env:LOCALAPPDATA\FlowPilot\data\desktop-workspace.json"
```

- The notification-area watcher starts immediately and at Windows sign-in. After about three seconds without another save it checks for local changes and pushes eligible edits and outstanding commits. This works while the FlowPilot window is closed. It checks again every five minutes and retries failures after a minute. Right-click the tray icon for **Check and push code now**.
- Eligible paths include existing app and build files and new Python files under `desktop/flowpilot_desktop`, `desktop/tests` and `desktop/windows`, plus JS, TS, JSX, TSX, CSS and HTML under `src`, `server` and `tests`. The selection in `source_policy.py` excludes workspace data, attachments, virtual environments and build output. Use **Project sync** for your private project data.
- Opening the source app checks GitHub before loading your library. A clean checkout can fast-forward and restart with the same arguments. Closing checks again for pending pushes after project sync. Wait for the progress window to finish before switching computers. Offline or powered-off PCs cannot transfer changes.
- If both computers have edits, files are staged or a safety check fails, review `git status` and resolve the issue manually. There is no automatic conflict resolution or force push. Use `.\Set-CodeSync.ps1 -Status` for the last check and `.\Set-CodeSync.ps1 -Disable` to stop automatic sync and remove the sign-in registration. A network transfer already sent may still finish.

### Create and switch local workspaces

1. Sign in under **This computer**. Click **+** beside **Workspaces** on the left or choose **File → Create workspace…**.
2. Enter just the name and click **Create workspace**. The empty workspace opens and appears in the sidebar with a check beside its name. It starts with your current theme.
3. Click any name in **Workspaces** to switch immediately. You can also use the arrow keys and Enter, or choose **File → Make active**. Use **Switch workspace** to sign in with different credentials.

For an independent administrator account, check **Use a separate workspace password** when creating a workspace. This option is required when creating from a linked workspace with its own password. Without it, new personal workspaces initially share the creator's login. Each workspace keeps separate collaborators, projects, attachments, display preferences and notification settings.

### Change a password for one workspace

1. Open the workspace you want to change. An administrator can use **Workspace settings → General → Change password…**. Any signed-in user can click their profile picture and select **Change password**.
2. Check the workspace name in the form. Enter the current password, enter the new one twice and choose **Save changes**.
3. Only this workspace's password changes. Its other sessions expire. The current session stays open. Existing linked workspaces keep their previous passwords, profiles and permissions. Other saved passwords are left alone.
4. To open a separately protected workspace, choose **Switch workspace** and enter the username and password for that workspace. Canceling the dialog keeps the current session open.

Linked ownership and group permissions still apply after separation. Keep the whole library together for backups. Update installations that open the same files before separating passwords. Account format 4 stores each separate login under the original identity and the destination's permanent ID. Renaming a workspace does not change its password.

### Sign in to a local library

1. On **This computer**, enter your username and password. Startup and **Switch workspace** both keep workspace names off the sign-in screen. Use **Join via LAN** to connect to a network host.
2. FlowPilot opens a matching workspace. The sidebar and **File → Make active** show your other workspaces and group access covered by that sign-in. You can switch among them directly.
3. If the same username has different passwords, enter the password for the workspace you want. When several independent accounts use identical credentials, FlowPilot prefers the last active workspace if it matches, then the original workspace, then a matching library entry. Their permissions stay separate. Use distinct passwords to select independent accounts reliably.

**Forgot password?** opens a separate form. If the library contains multiple workspaces, enter the exact workspace name there along with your username and recovery email. Only that workspace can issue and accept the reset code.

On Windows, select **Remember sign-in and open automatically** when you sign in to also save the credentials. Close FlowPilot with **×** or **File → Exit**. The next launch validates the saved credentials and opens your last workspace directly. A linked workspace can use the original sign-in without another saved copy of your password. An explicit `-Workspace` launch starts at the requested file.

**File → Sign out** returns to the login screen and disables automatic sign-in. Closing that screen leaves you signed out. To turn automatic opening back on, select the checkbox the next time you sign in.

The original file stays in place. New workspaces live in separate folders under `<original-file>.workspaces/` beside it. Use **Help → Workspace information** to see the exact path. Back up the library together, including the original accounts file and the entire workspaces directory. Switching while sharing on LAN asks for confirmation before disconnecting clients.

### Manage users and move work as superuser

Sign in locally as the first administrator of the original library. Open **Workspace settings → Workspace access → Manage access and ownership…** and confirm your FlowPilot password. The **Workspaces** tab opens for the whole library, including workspaces outside your personal list. **Edit → Superuser…** still opens the same administration window on **Users**. In older libraries FlowPilot identifies the first remaining local administrator in the original account file. Other workspace administrators and LAN clients have no library-wide access.

- **Users** lists each original account once. Check the original workspace when usernames repeat. Add a user or edit their display name, recovery email and role. Usernames stay fixed. **Reset password** changes the original workspace login only. It expires sessions there and invalidates pending codes. Resetting your own password returns you to sign-in.
- To change individual permissions, select a workspace and open **Manage access…**. Check the accounts that may see and open it, then choose **Save access**. The owner and the original library's superuser are protected where listed. Unchecking an account blocks its local and LAN sessions for this workspace while preserving its credentials, role and other workspaces. Restoring access requires a fresh sign-in. Add a workspace login through **Users → Add user…** or **Workspace settings → Collaboration**.
- To move a workspace, choose **New owner → Transfer ownership…** and confirm the recipient and their original workspace. The new owner gains administrator access and sees the workspace in their sidebar. The previous linked owner loses the owner grant but keeps any group permissions. For an independent previous owner, **Remove the previous owner’s access** starts checked. Clear it to retain their saved local login, subject to any group restrictions. The library superuser retains access to the original workspace. Other accounts keep their existing permissions. If the recipient's login is already taken, the success message gives their direct sign-in alias. Projects and files stay in place.
- **Projects** lets you move a project and all its descendants into a workspace the recipient owns, or create one for them. The destination team can see the moved items, comments, attachments and referenced assignees. Internal scheduling links travel with the project. Resolve dependencies on items outside the project first. Conflicting work item keys are reassigned. The project opens at the destination root. Each workspace retains its own activity history.
- **Delete user** requires confirmation. Transfer all their workspaces and remove them from all groups first. Deleting their login preserves projects, assignee records and activity. The superuser cannot delete their own account or change its role.

Use **Refresh** if someone has edited a selected record. Project moves save the destination before removing items from the source. If the computer loses power midway, check both workspaces for a complete copy before retrying.

### Restrict a workspace to groups

1. Sign in locally as the original library administrator. Open **Edit → Superuser…** and confirm your password.
2. Choose **Groups → Create group…**, enter a name and select existing users. Check **Original workspace** when usernames repeat. Save the group. Creating a group alone grants no access.
3. In **Workspaces**, select the destination and choose **Group access…**. Check **Restrict this workspace to selected groups**. Set a permission for each group that needs access. Leave the others at **No grant**.
4. Choose **Preview access…** to check each person's login and effective permission, then **Save access**. Repeat for each workspace. The same group can have different permissions in different workspaces.

For example, give **Design** Write, **Quality assurance** Read and **Reviewers** View in the same workspace. To onboard someone who only needs that workspace, add their account there through **Users → Add user…**, then select them in **Groups → Edit group…**.

| Permission | What members can do |
| --- | --- |
| **View** | Browse work and comments on screen. FlowPilot hides document links and disables attachments, built-in exports, project sync and sending reports. |
| **Read** | Also open documents, download attachments and use exports. The desktop shows the Viewer role. |
| **Write** | Also create, edit and delete work, comment and manage documents. The desktop shows the Editor role. |

The highest assigned permission wins. Groups never grant administration. Restricting a workspace suspends its saved individual roles, including other administrator roles. An explicitly blocked local login stays blocked in that workspace. The workspace owner keeps Admin access. The library superuser also keeps Admin access in the original workspace.

Members who share a sign-in can open their original workspace and switch using the sidebar. For direct or LAN sign-in, use the current **Workspace login** from the preview and that workspace's password. New grants initially use the original password. Matching names may receive a suffix such as `.2`. Recheck the preview after membership changes. Use **Forgot password?** at the intended destination for a workspace-specific reset.

**Groups → Edit group…** changes membership across every assigned workspace. Permissions are checked again on each request. Affected sessions must sign in again. To return to individual access, clear the restriction and confirm **Save access**. This restores previously allowed individual roles. Remove a group from all workspaces before deleting it.

Update all desktop installations that open this library before using groups. Group settings use account format 3. Keep the original library and its workspaces together when backing up or restoring. These permissions apply to this desktop library and its LAN host. Other Project sync copies have separate accounts. Protect Windows folders and exported copies separately. View cannot prevent someone recording content they can see.

### Work in the desktop app

- Use the shortcuts beside the workspace name in the top bar. The grid with a plus opens **Create workspace**. The folder with a plus opens **Create project** for the active workspace.
- Click **Projects** in the sidebar to see the project tree on the right. Single-click a row to select it, double-click to open it, or use the arrow to expand or collapse its children. Use **Create project** in the header or right-click blank space to create a project at the workspace root. **New item** uses the open project as the parent.
- In **Projects** and **List**, drag an item onto a sibling to reorder it. Hold **Shift** while dropping to nest it under the target. Dropping on an item under a different parent also nests it by default. Hover over a row to see its hierarchy path.
- In **Projects** and **List**, click the **+** beside any row or right-click it and choose **Add child item**. Choose **Project** in the **Type** field to create a subproject. The clicked row is the parent, even when it already has children. **Projects** and **All work** show the full hierarchy. An open project's own List shows its work up to the next subproject.
- In **List**, click a **Status**, **Assignee**, **Priority**, or **Due date** cell to edit it. Choosing a value saves it immediately. Choose **Unassigned** to remove an assignee or **Clear due date** to remove a date. Press **Esc** to cancel.
- In **Projects** and **List**, right-click a row and choose **Move Up** or **Move Down** to reorder it among its visible siblings.
- Double-click a work item to open its details, children, and comments. Choose **Add child Item** to create work directly under that item. Choose **Move item** to search for any valid parent or place the item at the workspace root. Use the position control to reorder siblings.
- Open **Progress Info** to record updates or **Pending Teask** to keep a separate list of outstanding work. Both tabs keep their own saved entries, drafts, undo history and reports for each open project. Switch between them using the tabs or the **View** menu.
- In either project notes tab or another item's **Comments**, choose **Text**, **Checklist**, **Bullets** or **Numbered** for the current line or selected lines. Press Enter to continue a list and Enter again on an empty line to return to text. Click a draft checkbox or press `Ctrl+Space`. Use **Save update**, **Save task**, **Post comment** or `Ctrl+Enter` to save up to 4,000 characters including list markers. Editors and administrators can tick posted items. Viewers can read their current state.
- Highlight words in the draft, or select saved rows, then click **B** (`Ctrl+B`), **I** (`Ctrl+I`) or **Colour**. Choose a preset, **More colours…** for a custom colour, or **Default colour** to use the theme again. Formatting selected saved rows takes effect immediately. Press `Ctrl+Z` in the history to undo it. To style just a few words in an existing line, double-click the line, select the words, apply the style and press **Enter**. Press **Esc** to discard the inline edit.
- New comments and progress updates start with today's date. Choose **Text**, **Checklist**, **Bullets** or **Numbered** and start typing. To use a different day, type a date such as `17.12.2026` or open the calendar with the arrow. One date applies to all lines in that entry. After saving, the next entry defaults to today.
- Hold **Ctrl** and scroll the mouse wheel up or down over saved notes or the editor to enlarge or reduce the text in that panel. Scroll without Ctrl to move through the notes. Zoom affects only the current view and leaves saved content and PDF reports unchanged.
- To correct a saved line in **Progress Info** or **Comments**, double-click its text, make your changes and press **Enter** to save. Press **Esc** or click away to cancel. Dates, checkmarks, list markers and other lines stay intact.
- To create a sublist, select one or more lines under a parent in the same update. Press **Tab** to indent or **Shift+Tab** to move back one level. Selecting numbered lines 2–4 under item 1 makes them 1.1, 1.2 and 1.3. Item 5 becomes item 2. You can nest further under an existing subitem. Plain text, bullets and checklists keep their styles.
- The same shortcuts work in drafts. For saved lines you can also right-click and choose **Indent** or **Outdent**. The selection stays highlighted and **Ctrl+Z** undoes the whole change. The first line of an update cannot be indented. A blank line separates lists.
- To reorder lines in **Progress Info** or **Comments**, drag a saved line over another line in the same update. Release at the insertion line to save. A parent moves with its children. Numbered lists renumber automatically when you drop a numbered line. Bullets and checkmarks move with their text. Hold near the top or bottom to scroll, or press **Esc** to cancel.
- To copy a checklist, choose **Select all** above the saved comments, then **Copy as text**. Paste with `Ctrl+V`. Each selected line keeps its place in the list, without dates, checkboxes or strikethrough. The saved comments stay unchanged. Use `Ctrl+click` for individual rows or `Shift+click` for a range. With the saved list focused, `Ctrl+A` and `Ctrl+C` also work.
- To edit several saved lines, use **Shift+click** for a range or **Ctrl+click** for individual lines. Right-click anywhere in your selection. **Copy** and **Cut** use display order. **Paste** inserts below the last selected line. With no selection, pasting creates a new note dated today. **Delete** removes the selected lines. **Replace…** opens the selected text for editing. Press **OK** to save the replacement.
- **Undo** (`Ctrl+Z`) and **Redo** (`Ctrl+Y`) apply to recent changes in the current notes panel. If you delete every line, right-click the empty history to undo. Switching items or loading a different version of the notes clears this history. To change just a few words, double-click a saved line, highlight the words and right-click or press `Ctrl+H`. Editing inside a line or draft has its own undo history. Press **Enter** to save an edited line.
- For a single saved line, right-click it, open **Move to project**, and choose a project in this workspace. A pending task moves to the destination's **Pending Teask** tab. Other comments move to **Progress Info**. The line keeps its timestamp, formatting, list marker and checked state. A move affects two items and clears the panel's undo history.
- In **List**, drop at a row’s top edge to insert before it. Drag a card to another **Board** column to change its status. Use **Activity** to see changes.
- Open **Edit → Workspace settings** to configure people and workflow statuses. In **Assignees**, add or edit a person to set their optional **EMP Code**, **Mobile No.**, and **Email ID**. Press `Ctrl+K` to search and `Ctrl+R` to reload the active workspace. Use **Theme** to choose **System**, **Light**, or **Dark**. System follows Windows appearance.
- Use the sidebar toggle in the top bar to collapse or restore navigation. The workspace remembers the choice.
- **Edit project → Attachments** shares the project's Documents list. For ordinary child items, **Attachments → Add files** stores copies up to 25 MiB each.
- Delete an item or project from its details. The warning shows the number of descendants affected, and you must enter the item key before FlowPilot commits the deletion.
- Open **Command console** at the bottom or press `Ctrl+J`. Enter `help` for offline commands such as `create project "Panel upgrade"`, `rename FP-1 "Panel upgrade phase 2"`, and `delete FP-1`. Deletes use the same two confirmations.
- Open **Ask Prabha** at the bottom to ask about overdue work, open issues, upcoming dates, or a specific item key. Workspace answers run immediately offline. To generate model responses, select **Local Ollama** and enter the exact name of an installed offline model. Set `FLOWPILOT_OLLAMA_MODEL` to prefill the name. FlowPilot connects to `127.0.0.1:11434`. [Ollama chat API](https://docs.ollama.com/api/chat)

### Give the desktop command console a request in plain language

Press **Ctrl+J** or click **Command console**. When a local Qwen installation is available, **Auto · Qwen** tries exact commands first. For a plain-language request, press Enter, review the proposed workspace change and choose **Apply** or **Cancel**. **Local Qwen** sends even exact requests through this preview. **Exact commands** runs the original command language without loading a model. Type `help` in any mode for examples.

| What you want | Example request |
| --- | --- |
| Create a project | Please create a project called River Bridge |
| Open a project | Please open the project River Bridge |
| Add a task | Add a task called Review drawings under River Bridge |
| Check the task list | Show all tasks under FP-1 |
| Set a due date | Make FP-2 due tomorrow |
| Change the status | Mark FP-2 as done |
| Record progress | Add a progress update to FP-1: Drawings approved |

Use the keys returned by your own workspace. Ask for one operation at a time. Qwen can also propose epics, subtasks, moves, renames, priorities, assignments, comments, pending notes and deletions. Give exact item titles or keys and use existing assignee and status names. A new task without a named parent defaults to the open project. A new project defaults to the workspace root. For dates, use today, tomorrow or YYYY-MM-DD.

The model can misinterpret a request. Check the preview, especially the parent and destination. A change of project or workspace revision invalidates the proposal. Closing the console discards a pending change. List and open requests need no approval. Deletions retain the warning and typed key check. The console obeys workspace permissions and has no general shell command facility. **Ask Prabha** remains a separate read-only tool.

#### Use an existing local Qwen installation

The command interpreter runs a local CPU copy of llama.cpp with a ChatML Qwen instruct model on demand. The default installation root is `%LOCALAPPDATA%\FlowPilot\qwen`. It expects `llama\llama-completion.exe` with its supporting libraries and `models\qwen2.5-1.5b-instruct-q4_k_m.gguf`. To share a trusted installation, put its absolute root path alone in `%LOCALAPPDATA%\FlowPilot\qwen\runtime.txt` or set `FLOWPILOT_QWEN_HOME`. For different filenames set `FLOWPILOT_QWEN_RUNNER` and `FLOWPILOT_QWEN_MODEL` to the absolute local files. Restart FlowPilot after changing the configuration.

The runtime and model stay outside Git and the Windows installer. The command interpreter receives the submitted text with fixed instructions and a JSON schema. FlowPilot resolves names and checks permissions itself. It uses a temporary prompt file and removes it after inference. A canceled request can finish in the background, but its answer is ignored. Each run times out after 45 seconds. No model download, network service or Ollama setup is required when the local files are available.

### Manage project documents

Keep your files in a project folder outside FlowPilot. Open the project with Enter or a double-click, then choose **Documents** immediately after **Pending Teask**. **Edit project → Attachments** uses the same list.

Choose **Track folder** to link the files directly inside a selected folder. FlowPilot checks it when the project opens and about every two seconds while it stays open, even on another project tab. It catches up when an unavailable drive returns. Subfolders, hidden files and common temporary downloads are skipped. **Change folder** selects a different location. **Stop tracking** leaves existing shortcuts and originals in place. Removing or relinking a shortcut keeps that path out of subsequent automatic scans of the same tracked folder.

Right-click in the Documents table and choose **Sync with folder** to check the whole tracked folder now. If you haven’t chosen a folder, select one in the picker. This adds missing shortcuts, including ones you removed earlier if the files are still there. It skips existing links and leaves other documents alone.

Editors and administrators select a folder separately for each account, workspace and project on their device. Only file names and paths are shared with the project. Changing users or transferring ownership does not authorize scanning the previous user's folder. On an older LAN host without stable account identifiers, the folder choice lasts for the current session only.

1. Click **Upload**, browse to the folder, press **Ctrl+A** to select all files and choose **Open**. You can also select individual files or drop them from Explorer. Each **Shortcut** stores only its display name and full path, so even large videos can be linked. Selecting a path again skips the duplicate.
2. Click an underlined filename, or select the row and press **Enter**, to open the original in its default Windows application. Changes you save there affect the original. Search matches names and paths. FlowPilot does not launch executables or scripts from the list.
3. Select the **Location** column to manage a shortcut without opening it. **Rename** changes its display name. **Relink** lets you choose a new location after moving or renaming the original. **Remove link** removes the shortcut from the project. These actions leave the original file untouched.
4. Drag across rows to select a range, or press **Ctrl+A** in the table to select all visible files. You can also use **Ctrl+click** and **Shift+click**. Files hidden by search stay out of the selection.
5. Right-click a selected row and choose **Remove**, or press **Delete**. Review the counts before confirming. Removing shortcuts keeps the original files. Deleting stored copies removes those copies for everyone.

The workspace, backups, exports and Project sync include the saved names and paths. Back up the external folder separately. Members with Read or higher can see the paths and need access to the same location to open the files. For a team, use a shared folder accessible at the same path on each PC. A relink updates the path for everyone.

Earlier uploads appear as **Stored copy**. These files remain in the attachment store and continue to be included in full exports and Project sync. Select a stored copy to **View** or **Download** it. To replace it with a shortcut, keep a copy in your external folder, link it, verify it opens, then delete only the row marked **Stored copy**. Editors and administrators manage this list. Viewers can open shortcuts and download stored copies.

### Add comments from GitHub

1. Open **Progress Info** or **Pending Teask** on a project, or **Comments** on another item, and choose **GitHub**. Enter `owner/repository` or paste a GitHub repository, issue or pull request URL.
2. Select issue and pull request discussions, pull request review comments, commit comments or commit messages. To narrow discussions or reviews, supply a number or paste a link to the issue or pull request. Use a repository address for commit sources.
3. Choose **Public** for anonymous access, **Saved Git sign-in** to request the current user's existing GitHub credentials from Git, or **Access token** to provide a token with read access for the selected source. The entered token is used only in this dialog. This feature works independently of **Project sync**.
4. Click **Fetch**. Select a row to preview its text and check the entries to save. **Select page** checks the new entries on the current page. Checks are kept across pages. Changing the repository, source, number or access clears the selection.
5. Click **Add selected** to save the checked entries as dated notes. Workspace members can see those notes and project reports include them. Check private content before adding it. FlowPilot keeps the local calendar date of the GitHub entry, author and link, splitting long messages into numbered parts. Already imported entries are marked **Added** for this item. Fetching again leaves saved copies unchanged. This action only reads from GitHub.

### Share a project progress report

1. In **Projects**, select a project and press Enter or double-click its row. Choose **Progress Info** beside **PERT** for the history shared with **Edit project → Progress Info**, or **Pending Teask** for the separate pending list.
2. Write an entry and click **Save update**, **Save task** or press `Ctrl+Enter`. When you move between projects, each main-screen draft stays with its project until you leave the workspace. Save before closing, switching workspaces, importing a replacement or signing out.
3. Choose **Export PDF** and pick one of the following options. The report keeps the displayed order, dates, bold and italic text, text colours, list numbers and checklist states. It excludes drafts, the other tab's entries, child-item comments and attachments.
   - **Selected text** exports just the highlighted saved lines. Use `Ctrl+click` for separate lines or `Shift+click` for a range. This option becomes available when you select saved text.
   - **All** exports every saved entry in the current tab, even when lines are selected.
   - **Between dates** includes both the **From** and **To** days. Type dates in `DD.MM.YYYY` format or use the calendars. Choose the same date twice for a single day. Check the matching update count, then choose **Export PDF…** to save.
4. In **Edit → Mailing List**, enter a manager's email address and choose **Add**. To delete an address, select it and click **Remove**. Addresses stay on this computer, separately for each signed-in account and workspace.
5. On the workspace host, an editor or administrator can choose **Send**, select one saved address, check the sender and click **Send PDF**. Send attaches all saved entries from the current tab, regardless of the last local export. The success message confirms the mail server accepted it. Failed sends are never retried automatically.

For first-time setup, an authorized administrator can open **Email settings** in the Send dialog or **Edit → Workspace settings → Email & notifications**. Save the workspace SMTP sender, host, port, encryption and any required login. Notification rules can stay off. Support email settings are separate. Viewers and LAN clients can still export a PDF.

### Work together on a local network

1. Open **This computer** and create the first administrator for the workspace. Administrators control accounts and settings. Editors manage projects, items, comments, and attachments. Viewers can read and download attachments.
2. On the host, open **Workspace settings → Collaboration**. Add named accounts, then click **Share on LAN**. Give each user their credentials and share the displayed host IPv4 address, port, and fingerprint through a trusted channel.
3. On other computers, select **Join via LAN** at sign-in. Choose a discovered host or enter its IPv4 address and port directly. Paste the fingerprint supplied by the host administrator, then sign in.

Clients refresh from the running host about once per second. The host serializes saves and rejects an edit made against an older revision so two users cannot silently overwrite one another. The default ports are TCP `45318` for the pinned TLS session and UDP `45319` for IPv4 discovery. Direct IP works when broadcast discovery is unavailable. If Windows prompts for network access, allow FlowPilot on the private network used by the team. Keep the host application open while others work. Use **Switch workspace** to reconnect or open a local workspace.

### Edit your profile

Click the **gear** beside **Switch workspace** at the bottom left or the **profile picture** at the top right. Every signed-in user can edit their own profile for the current workspace, including viewers and LAN users. Administrators still manage roles in **Workspace settings → Collaboration**.

- Select **Choose file…** for a JPG or PNG, or **Camera…** for a live preview. If several cameras are connected, select one above the preview. Click **Take photo** to stop the camera and review the shot. Choose **Retake** to try again or **Use photo** to return to the profile.
- Check the circular preview, then select **Save changes**. Both photo sources use a centered square up to 256 pixels wide. Camera frames stay in memory. Only the cropped photo is saved to your workspace account. Canceling the camera keeps your previous selection. **Remove** restores your initials. You can edit your display name without changing your sign-in name.
- To update your recovery email or change your password, enter your current password. After a workspace has its own password, its profile and recovery email can also be edited independently. Changes to a shared profile apply to other workspaces still using that sign-in.

### Remember sign-in and reset a password

- Remembered credentials are held in Windows Credential Manager. An existing saved login can be used after upgrading. Without a saved login, or if the credentials or workspace access have changed, FlowPilot asks you to sign in. A remembered LAN connection must reach the same host and verify its saved TLS fingerprint. It never switches automatically to a different host or user.
- In **Profile settings**, save your own **Recovery email** with your current password. This is where your reset code goes.
- As administrator on the host, open **Workspace settings → Email & notifications**. Only the superuser can change the original library's email settings, which deliver superuser reset codes. Enter the sender email, SMTP host, encryption and port from your mail provider. Choose STARTTLS or TLS for recovery. If the provider requires authentication, enter the SMTP username and password or app password. Click **Save email settings**. Notification rules can stay off.
- Windows Credential Manager stores the SMTP password separately for each workspace and relay. It stays out of exports. Leave the password blank to keep a saved credential for the same settings, or check **Remove saved password when saving** to clear it. The host can also supply `FLOWPILOT_SMTP_PASSWORD` as a fallback.
- In a linked workspace, **Configure my recovery email service…** opens the original workspace's mail settings for an authorized administrator. Otherwise ask the original administrator to set up email. The linked workspace's own settings handle its local accounts and notifications. For LAN recovery, keep sharing active on the host.
- Select **Forgot password?** for the exact local workspace or LAN host, enter your username and recovery email, and request a code. Enter the emailed code and choose a new password within 10 minutes. Each code works only for the workspace where it was requested. Only that workspace's password changes.

### Contact support

Click **Support** in the desktop menu bar. Enter a subject and description. Include a reply email if you want a response. You can edit or clear the name, and use **Browse…** to attach one PNG or JPEG. Review the preview and remove any sensitive information from the image before sending. The image must be at most 24 megapixels and fit within 5 MiB before and after processing. FlowPilot removes the original filename and metadata.

Click **Submit** to email `info@sukalyanai.com`. The status bar confirms when the mail server accepts the message. If sending fails, the form stays open for correction and retry. Closing the form discards the draft. FlowPilot does not attach workspace data or logs.

**Local email settings.** The desktop app reads `.env` when you open **Support**. For a source checkout, keep it beside `Run-Desktop.ps1` in the project root. For the installed app, use `%LOCALAPPDATA%\FlowPilot\.env`. Each computer sends directly, even during a LAN session. Set up the file separately on each trusted computer that sends requests.

```dotenv
SMTP_HOST=smtp.gmail.com
SMTP_PORT=465
SMTP_SECURE=true
SMTP_USER=sender@example.com
SMTP_PASSWORD=YOUR_GOOGLE_APP_PASSWORD
SUPPORT_RECEIVER=info@sukalyanai.com
```

Replace the example sender and password locally. The file holds the password in plain text. Limit read access and keep it out of version control, installers and workspace exports. Close and reopen **Support** after editing the file. The app reads literal values without expanding variables. `SMTP_SECURE=true` uses TLS. Setting it to `false` requires STARTTLS, normally on port 587.

When the file contains support settings, they take precedence as a group and **Email setup…** is hidden. Without file settings, deployments can provide the same keys as process variables. With a sender configured that way, authorized local administrators can use **Email setup…** to save a password in Windows Credential Manager for that relay and sender. Support stays separate from reminders and password recovery.

### Send reminders and issue email

On the workspace host, open **Workspace settings → Email & notifications** to configure the SMTP relay, sender, and recipient settings. A LAN mail relay works without internet access.

When enabled, reminders go to the assignee's email or the fallback address after the item's due date passes in the host's local calendar. **Send issues automatically** sends alerts to the configured issue address when an open item is marked as an issue or enters the configured issue status. The application queues delivery, retries temporary failures, and keeps reminder history across restarts.

### Plan a project schedule

1. Open a project and edit its work items. Enter start and due dates for **Gantt**. In **Scheduling**, choose any predecessors and enter optional optimistic, most likely, and pessimistic estimates in days.
2. Use **Gantt** to see dated work on a common calendar. Change the time scale or scroll the calendar to inspect a specific period. Undated work appears separately.
3. Open **PERT** to see the saved prerequisite links. PERT uses the three-point estimates when available, or the inclusive span of a saved start and due date. A critical path is displayed when the project has complete timing information and no prerequisites outside its scope.

### Transfer a desktop workspace

1. Use **Switch workspace** to sign in to the workspace you want to transfer. Choose **File → Export workspace…** and check its name in the save dialog.
2. Save a `.flowpilot` package to include stored attachments for current items, or select `.json` to save workspace data without files. Both formats include shortcut paths and exclude the contents of external files. Keep the export private. It can contain project details, comments, activity, assignee contact information and attached files.
3. On the destination computer, sign in as a local administrator. Choose **File → Import workspace…**, open the package or JSON export, and set a name and a fresh administrator. **Import and make active** opens a separate local copy and keeps your original workspaces intact.

Both formats transfer the project hierarchy, items, comments, activity, workspace name, statuses, assignees and display preferences. Accounts, profile photos, passwords, LAN identity and notification settings stay on the original host. Set up additional users and notifications separately.

To restore a JSON export **over the active workspace**, use the separate **File → Replace active from JSON…** command as a local administrator. Check the destination name before confirming. FlowPilot first saves a recovery JSON beside the active file. See **Help → Workspace information** for its folder.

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
