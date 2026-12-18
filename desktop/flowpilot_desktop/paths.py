"""Storage path selection for the native client."""

from pathlib import Path


def workspace_paths(
    root: Path,
    destination: Path | None = None,
    import_source: Path | None = None,
) -> tuple[Path, Path]:
    """Resolve the writable workspace and its initialization source.

    @param root FlowPilot checkout containing the default configuration.
    @param destination Optional independent JSON file for this workspace.
    @param import_source Optional existing snapshot for first-time initialization.
    @return The destination and the source to use if it does not exist.
    """
    data_dir = root / "data"
    browser_workspace = (data_dir / "workspace.json").resolve()
    default_seed = (data_dir / "seed.json").resolve()
    workspace = (destination or data_dir / "desktop-workspace.json").expanduser().resolve()
    if workspace == browser_workspace:
        raise ValueError("Choose a separate desktop workspace file. The browser uses data/workspace.json.")
    if workspace == default_seed:
        raise ValueError("Choose a separate desktop workspace file. data/seed.json contains the defaults.")

    if import_source is not None:
        seed = import_source.expanduser().resolve()
        if workspace.exists():
            raise ValueError("The desktop workspace already exists. Choose a new file to import into.")
        if not seed.is_file():
            raise ValueError(f"Cannot find the workspace to import at {seed}.")
    elif destination is None and browser_workspace.is_file() and not workspace.exists():
        seed = browser_workspace
    else:
        seed = default_seed
    return workspace, seed
