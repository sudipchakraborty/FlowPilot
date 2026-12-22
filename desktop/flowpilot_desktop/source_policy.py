"""! FlowPilot source file types, shared validation and outgoing publication checks."""

import re
from pathlib import PurePosixPath


MAX_FILE_BYTES = 2 * 1024 * 1024
SOURCE_DIRS = ('desktop/flowpilot_desktop', 'desktop/tests', 'desktop/windows', 'src', 'server', 'tests')
TRACKED_FILES = frozenset({
    '.gitignore', 'Build-Desktop.ps1', 'Run-Desktop.ps1', 'Set-CodeSync.ps1', 'README.md',
    'desktop/requirements.txt', 'desktop/windows/FlowPilot.wxs', 'public/flowpilot.svg',
    'index.html', 'package.json', 'package-lock.json', 'vite.config.js',
})
_SKIP = {'dist', 'build', 'node_modules', '__pycache__', 'venv', 'coverage', 'vendor'}
_PRIVATE_NAME = re.compile(r'(?:^|[._-])(?:local|private|secrets?|keys?|backup|env)(?:[._-]|$)', re.I)
_PRIVATE_CONTENT = re.compile(
    r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|https?://[^\s/:@]+:[^\s/@]+@'
    r'|(?:gh[pousr]_|github_pat_|sk-(?:proj-)?)[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}'
    r"""|(?i:\b(?:api[_-]?key|secret|access[_-]?token|password)\b\s*[:=]\s*['"][^\s'"]{16,}['"])"""
)


def allowed_path(path: str, *, new: bool) -> bool:
    """Only accept normal source paths. Local workspaces and exports are never sources."""
    if not new and path in TRACKED_FILES:
        return True
    name = PurePosixPath(path)
    if (name.as_posix() != path or '\\' in path or ':' in path
            or any(part.startswith('.') or part.lower() in _SKIP or _PRIVATE_NAME.search(part)
                   for part in name.parts)):
        return False
    if path.startswith(('desktop/flowpilot_desktop/', 'desktop/tests/', 'desktop/windows/')):
        return name.suffix == '.py'
    return path.startswith(('src/', 'server/', 'tests/')) and name.suffix in {
        '.js', '.mjs', '.jsx', '.ts', '.tsx', '.css', '.html',
    }


def validate_source(path: str, data: bytes) -> str:
    """! Check incoming or outgoing source without running it. Return the decoded text."""
    if len(data) > MAX_FILE_BYTES or b'\0' in data:
        raise ValueError(f'Review the size or file type of {path}.')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError(f'Only UTF-8 source can be transferred automatically. Review {path}.') from None
    if path.endswith('.py'):
        try:
            compile(data, path, 'exec', dont_inherit=True)
        except SyntaxError as error:
            raise ValueError(f'Fix the Python syntax in {path} at line {error.lineno}.') from None
    return text


def validate_content(path: str, data: bytes) -> None:
    """! Additionally reject possible credentials before publishing local files or history."""
    if _PRIVATE_CONTENT.search(validate_source(path, data)):
        raise ValueError(f'Possible credential in {path}. Remove it before publishing.')
