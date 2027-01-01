"""Album-name validation.

Shared by three consumers, so the rule lives in one place: ``propose`` rejects
an unsafe name at proposal time, ``check`` surfaces it for the agent, and
``export`` refuses to run while one remains.
"""

import re

# Path separators and control chars can't appear in a single folder name.
_INVALID_NAME_CHARS = re.compile(r"[/\\\x00-\x1f]")


def check_album_name(name: str) -> bool:
    """True if ``name`` is non-empty and safe to use as a single folder name."""
    if not name.strip():
        return False
    return _INVALID_NAME_CHARS.search(name) is None
