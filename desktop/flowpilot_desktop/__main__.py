"""Start FlowPilot's native Qt event loop."""

import argparse
import os
import sys
from pathlib import Path
from time import time_ns

from .paths import data_directory, resource_root, workspace_paths


def _path_from_environment(name):
    value = os.environ.get(name)
    return Path(value) if value else None


def _launch_options(argv):
    """! A library shortcut restores the last selection and ignores inherited launcher settings."""
    parser = argparse.ArgumentParser(description="FlowPilot desktop workspace")
    location = parser.add_mutually_exclusive_group()
    location.add_argument("--workspace", type=Path, help="Open this workspace explicitly")
    location.add_argument("--library", type=Path, help="Restore the last selection for this home workspace")
    parser.add_argument("--import-from", type=Path)
    args = parser.parse_args(argv)
    if args.library is None:
        args.workspace = args.workspace or _path_from_environment("FLOWPILOT_DESKTOP_WORKSPACE")
        args.import_from = args.import_from or _path_from_environment("FLOWPILOT_DESKTOP_IMPORT_FROM")
    elif args.import_from is not None:
        parser.error("--library cannot be combined with --import-from")
    return args


def _updated(args, opening):
    """! Let an installed app replace itself before any library, sign-in or draft is open."""
    if not getattr(sys, "frozen", False) or args.import_from:
        return False
    from .updater.startup import update_at_startup
    arguments = []
    for option, path in (("--library", args.library), ("--workspace", args.workspace)):
        if path:
            arguments = [option, str(path.expanduser())]
            break
    return update_at_startup(opening, arguments)


def main(argv=None, *, sync_source=False):
    """! Launch the application with the selected JSON workspace."""
    started_ns = time_ns()
    args = _launch_options(argv)

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .operation_progress import OperationProgress
    from .theme import apply_theme
    from .updater.release import VERSION

    app = QApplication(["FlowPilot"])
    app.setApplicationName("FlowPilot")
    app.setOrganizationName("FlowPilot")
    app.setApplicationVersion(VERSION)

    root = resource_root()
    icon = QIcon(str(root / "public" / "flowpilot.svg"))
    app.setWindowIcon(icon)
    apply_theme(app)
    opening = OperationProgress(
        f"Opening FlowPilot {VERSION}", slow_message="Larger workspaces and slow connections can take longer.",
    )
    opening.set_stage("Loading desktop components…")
    app.processEvents()

    if _updated(args, opening):
        opening.hide()
        return 0

    source = None
    if sync_source and not getattr(sys, "frozen", False):
        from .source_sync import enabled
        if (root / ".git").is_dir():
            from .source_ui import SourceSession
            source = SourceSession(root, pull_only=not enabled(root), started_ns=started_ns)
            if not source.open(opening):
                opening.hide()
                return 0

    # Automated checks use an offscreen display and must leave the real desktop alone.
    if app.platformName() == "windows":
        from .desktop_shortcut import update_desktop_label
        update_desktop_label(root, VERSION)

    from .core import WorkspaceError
    from .desktop_workspaces import DesktopWorkspaces
    from .workspace_library import WorkspaceLibrary
    from .remember_sign_in import RememberedSignIn

    def open_library():
        if args.library and not args.library.expanduser().is_file():
            raise ValueError(f"Cannot find the library's home workspace at {args.library}.")
        data_file, seed_file = workspace_paths(root, args.library or args.workspace, args.import_from)
        return WorkspaceLibrary(data_file, root / "data" / "seed.json"), seed_file

    try:
        opening.set_stage("Opening the workspace library…")
        library, seed_file = opening.wait_for(open_library)
        protected_dirs = {data_directory(root)}
        if args.library:
            protected_dirs.add(library.home.parent)
        desktop = DesktopWorkspaces(
            library, seed_file, icon=icon, remember=RememberedSignIn("FlowPilot"),
            launch_arguments=["--workspace" if args.workspace else "--library", str(library.home)],
            restore=args.workspace is None and args.import_from is None,
            protected_paths=tuple(folder / name for folder in protected_dirs for name in (
                "seed.json", "workspace.json", "desktop-workspace.json", "desktop-workspace.json.lock",
            )),
        )
        result = desktop.run(app, opening=opening)
        if source is not None:
            source.close()
        return result
    except (OSError, ValueError, WorkspaceError) as error:
        opening.hide()
        QMessageBox.critical(None, "Unable to open FlowPilot", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main(sync_source=True))
