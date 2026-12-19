"""! Read selected local configuration values without changing the process environment."""

from pathlib import Path


def read_settings_file(path: Path, keys: frozenset[str]) -> dict[str, str]:
    """! Read literal KEY=value lines from a single optional UTF-8 file.

    @param path Exact file location. No parent or working directory search is performed.
    @param keys Only these settings are retained. Values are never interpolated or executed.
    @return Selected values, or an empty mapping if the file is absent.
    @throws ValueError A file or entry cannot be read safely. Errors omit all values.
    """
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError):
        raise ValueError("Could not read the local settings file. Check its permissions and UTF-8 encoding.") from None

    values = {}
    for number, line in enumerate(lines, 1):
        key, separator, value = line.strip().removeprefix("export ").partition("=")
        key = key.strip()
        if key not in keys:
            continue
        error = f"Check the {key} entry on line {number} of the local settings file."
        if not separator or key in values:
            raise ValueError(error)
        value = value.strip()
        if value.startswith(("'", '"')):
            value, end, comment = value[1:].partition(value[0])
            if not end or (comment.strip() and not comment.lstrip().startswith("#")):
                raise ValueError(error)
        else:
            value = value.partition(" #")[0].rstrip()
        values[key] = value
    return values
