"""! The FlowPilot desktop manual. Keep UI names in sync with their commands."""

from .core.note_entries import note_title
from .help_center import HelpWindow, Step
from .help_scenes import Example


_PENDING = note_title("pendingTasks")

_GUIDE = (
    ("Workspace", "Choose a workspace", (
        "A workspace keeps related projects, people and settings together.",
        "Look under **Workspaces** in the sidebar. A check mark shows which workspace is open. "
        "Select another name to switch.",
        "To start fresh, click **+** beside **Workspaces**, enter a name and choose **Create workspace**.",
    )),
    ("Project", "Create a project", (
        "Select **Projects** in the sidebar. Choose **Create project** or press **Ctrl+Shift+N**.",
        "Enter a title such as **Website refresh**. Leave **Type** set to **Project** and click **Create item**.",
        "Double-click the new project in **Projects** to open its list of work.",
    )),
    ("Task", "Add your first task", (
        "With the project open, click **New item** or press **Ctrl+N**.",
        "Enter **Review layouts** as the title. Check that **Type** is **Task** and **Parent** is your project.",
        "Choose an assignee and due date if needed. Click **Create item** to save the task.",
    )),
    ("Board", "Update the status", (
        "Open **Board** to see tasks grouped by status.",
        "Drag **Review layouts** from **Backlog** to **In progress**. Your workspace may use different names.",
        "You can also double-click an item in **List**, change **Status** and choose **Save changes**.",
    )),
    ("Progress", "Record an update", (
        "Open **Progress Info** in the project. Write a short update about the task, such as “Layouts approved.”",
        "Choose **Save update** or press **Ctrl+Enter**. Your entry appears in the saved history.",
        "Choose **Export PDF** to share saved updates. Use **All**, **Selected text** or **Between dates**.",
    )),
)

_TOPICS = (
    ("Find work and switch views",
     "Press **Ctrl+K** to search the workspace. Choose **All work** to see the full hierarchy or "
     "**Projects** to open one project. **List** shows item details, **Board** groups cards by status, "
     "and **Activity** shows recent changes. Press **Ctrl+R** to reload the workspace."),
    ("Create subtasks and move items",
     "In **List** or **Projects**, expand a row with its arrow. Click **+** beside the parent, choose the "
     "**Type**, enter a title and click **Create item**. Drag a row onto a sibling to reorder it. Hold **Shift** "
     "while dropping to make the row a child of that sibling."),
    ("Plan dates and dependencies with Gantt and PERT",
     "Double-click an item to set its **Start date** and **Due date**. Under **Scheduling**, choose its "
     "predecessors and enter any time estimates. Select **Save changes**. Open **Gantt** to compare dates "
     "or **PERT** to see which tasks depend on each other."),
    ("Keep project notes and pending tasks",
     f"Use **Progress Info** for updates and **{_PENDING}** for outstanding work. Choose **Checklist** "
     "for boxes or **Numbered** for a list. **Tab** indents lines and **Shift+Tab** moves them back. "
     "Select **Save update** or **Save task**. Double-click a saved line to edit it and press **Enter**."),
    ("Share a report or bring in GitHub comments",
     "Add recipients under **Edit → Mailing List**. In a project notes tab, choose **Send** to select a "
     "recipient for a PDF of all saved entries in that tab. To add comments from an issue or pull request, "
     "choose **GitHub**, fetch the comments and select the ones to add."),
    ("Link documents and track a folder",
     "Open a project and choose **Documents → Upload** to link original files. **Track folder** adds links "
     "to files directly in the selected folder and checks for new ones while the project is open. "
     "Subfolders are excluded. Right-click the table and choose **Sync with folder** to check now."),
    ("Manage accounts and share over a local network",
     "An administrator can add accounts or share the workspace under **Edit → Workspace settings → "
     "Collaboration**. On another computer, select **Join via LAN** at sign-in. The library superuser can "
     "manage groups under **Edit → Superuser → Groups** and grant access in **Workspaces → Group access**."),
    ("Set up people and workflow statuses",
     "As an administrator, open **Edit → Workspace settings**. Use **Assignees** to add a person who can "
     "appear in a task’s **Assignee** field. The **Statuses** tab controls the columns you see on the Board."),
    ("Run commands with local Qwen",
     "Press **Ctrl+J** and try “Create a project called River Bridge”. With **Auto · Qwen**, exact commands "
     "run immediately. Other requests go to Qwen on this PC. Check the proposed change and choose **Apply** "
     "or **Cancel**. For a preview even with exact syntax, select **Local Qwen**."),
    ("Add and update tasks from the command console",
     "Try “Add a task called Review drawings under River Bridge”. Use the key from the result in a new "
     "request, such as “Make FP-2 due tomorrow” or “Mark FP-2 as done”. Type **help** for more examples. "
     "Choose **Ask Prabha** for read-only questions about overdue work or upcoming dates."),
    ("Keyboard shortcuts",
     "**Ctrl+Shift+N** creates a project. **Ctrl+N** opens a new item. **Ctrl+K** searches work. "
     "**Ctrl+R** reloads the workspace. **Ctrl+Enter** saves a note. **F1** opens Help. "
     "**Ctrl+F** searches this guide and **Esc** closes it."),
)

_FAQ = (
    ("Why can’t I create or edit a task?",
     "Only editors and administrators can change work items. Check that you opened the correct workspace. "
     "If you have View or Read access, ask the workspace administrator for Write access."),
    ("Where are Progress Info and Documents?",
     "In **Projects**, double-click the project or select it and press **Enter**. Selecting a row once "
     "only highlights it. The **Documents** tab also requires Read access or higher."),
    ("Why didn’t Qwen run my command?",
     "Ask for one change at a time. Use the exact project name or item key and check the preview. "
     "If local Qwen is unavailable, select **Exact commands** and try **create project \"River Bridge\"**. "
     "The console only runs FlowPilot workspace actions."),
    ("Why is an update missing from my PDF?",
     "Drafts stay out of reports. Choose **Save update** first, then **Export PDF → All** to include the "
     f"whole history for this project. **{_PENDING}** has its own saved entries and reports."),
    ("How do I switch workspaces or sign out?",
     "Click a workspace name in the sidebar to switch with your current login. For another login, "
     "choose **File → Switch workspace**. **File → Sign out** ends your session and turns off automatic sign-in."),
    ("How do I change my password?",
     "Click your profile picture or the gear in the lower left and choose **Change password**. "
     "Only the current workspace changes. For a new workspace with an independent login, select "
     "**Use a separate workspace password** when creating it."),
    ("Why doesn’t my username or password work on another PC?",
     "Logins are saved on the PC where they were created. To use one on another PC, first update FlowPilot on both. "
     "Then follow **Can I open a synced workspace on another PC?** below."),
    ("Can I open a synced workspace on another PC?",
     "On the original PC, an administrator opens **Edit → Project sync**, selects **Allow sign-in from other PCs** "
     "and chooses **Save and sync**. Use a trusted private repository. On the other PC, select "
     "**Open synced workspace** at sign-in and use the same repository, workspace key and FlowPilot login."),
    ("How do I know my project is synced?",
     "Choose **Edit → Sync now**. A progress bar appears above the workspace, followed by **Your project is synced** "
     "or the reason it wasn’t. Automatic checks show their result at the bottom of the window."),
    ("How do I make a separate copy of a workspace?",
     "Choose **File → Export workspace** in the workspace you want to copy. Use **File → Import workspace** "
     "to open the export as a new local workspace. **Replace active from JSON** overwrites the current workspace."),
    ("Why won’t a document open after I move it?",
     "**Documents → Upload** saves a link. Select the row and choose **Relink** to point to the new location. "
     "Make sure this computer can reach the original file."),
    ("How do I update FlowPilot?",
     "The installed Windows app checks for a new version each time it starts and never installs one by itself. "
     "Choose **Download installer** to get **FlowPilot-Setup.msi** in your browser, close FlowPilot, then open "
     "the file. Your workspaces stay in place. Use **Check for updates** in the Help menu to check again."),
    ("Where can I find my version or report a problem?",
     "The version is in the window title, the sign-in window and the desktop icon’s name. "
     "Choose **About FlowPilot** below for details or **Workspace information** for the current location "
     "and revision. Click **Support** on the main menu bar to ask a question or report a problem. "
     "You can include a screenshot."),
)


def create_help_window(parent, actions):
    """! Bind the illustrated desktop guide and the host's live information and update actions."""
    steps = [Step(name, title, paragraphs, Example(name, title)) for name, title, paragraphs in _GUIDE]
    return HelpWindow("FlowPilot Help", steps, _TOPICS, _FAQ, actions=actions, parent=parent)
