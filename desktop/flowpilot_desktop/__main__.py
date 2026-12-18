"""Start FlowPilot's native Qt event loop."""

import argparse
import os
import sys
from pathlib import Path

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


def main(argv=None):
    """! Launch the application with the selected JSON workspace."""
    args = _launch_options(argv)

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .core import WorkspaceError
    from .desktop_workspaces import DesktopWorkspaces
    from .workspace_library import WorkspaceLibrary
    from .remember_sign_in import RememberedSignIn
    from .theme import apply_theme

    app = QApplication(["FlowPilot"])
    app.setApplicationName("FlowPilot")
    app.setOrganizationName("FlowPilot")

    root = resource_root()
    icon = QIcon(str(root / "public" / "flowpilot.svg"))
    app.setWindowIcon(icon)
    apply_theme(app)

    try:
        if args.library and not args.library.expanduser().is_file():
            raise ValueError(f"Cannot find the library's home workspace at {args.library}.")
        data_file, seed_file = workspace_paths(root, args.library or args.workspace, args.import_from)
        library = WorkspaceLibrary(data_file, root / "data" / "seed.json")
        protected_dirs = {data_directory(root)}
        if args.library:
            protected_dirs.add(data_file.parent)
        desktop = DesktopWorkspaces(
            library, seed_file, icon=icon, remember=RememberedSignIn("FlowPilot"),
            launch_arguments=["--workspace" if args.workspace else "--library", str(library.home)],
            restore=args.workspace is None and args.import_from is None,
            protected_paths=tuple(folder / name for folder in protected_dirs for name in (
                "seed.json", "workspace.json", "desktop-workspace.json", "desktop-workspace.json.lock",
            )),
        )
        return desktop.run(app)
    except (OSError, ValueError, WorkspaceError) as error:
        QMessageBox.critical(None, "Unable to open FlowPilot", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
