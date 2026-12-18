"""Start FlowPilot's native Qt event loop."""

import argparse
import os
import sys
from pathlib import Path

from .paths import workspace_paths


def _path_from_environment(name):
    value = os.environ.get(name)
    return Path(value) if value else None


def main(argv=None):
    """Launch the application with the selected JSON workspace."""
    parser = argparse.ArgumentParser(description="FlowPilot desktop workspace")
    parser.add_argument("--workspace", type=Path, default=_path_from_environment("FLOWPILOT_DESKTOP_WORKSPACE"))
    parser.add_argument("--import-from", type=Path, default=_path_from_environment("FLOWPILOT_DESKTOP_IMPORT_FROM"))
    args = parser.parse_args(argv)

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

    root = Path(__file__).resolve().parents[2]
    icon = QIcon(str(root / "public" / "flowpilot.svg"))
    app.setWindowIcon(icon)
    apply_theme(app)

    try:
        data_file, seed_file = workspace_paths(root, args.workspace, args.import_from)
        library = WorkspaceLibrary(data_file, root / "data" / "seed.json")
        desktop = DesktopWorkspaces(
            library, seed_file, icon=icon, remember=RememberedSignIn("FlowPilot"),
            restore=args.workspace is None and args.import_from is None,
            protected_paths=tuple(root / "data" / name for name in (
                "workspace.json", "desktop-workspace.json", "desktop-workspace.json.lock",
            )),
        )
        return desktop.run(app)
    except (OSError, ValueError, WorkspaceError) as error:
        QMessageBox.critical(None, "Unable to open FlowPilot", str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
