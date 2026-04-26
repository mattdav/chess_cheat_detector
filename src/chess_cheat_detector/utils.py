"""Utility functions shared across the application.

Examples:
    >>> from chess_cheat_detector.utils import get_package_dir
    >>> path = get_package_dir("config")
    >>> path.is_dir()
    True
"""

import importlib.resources
from pathlib import Path


def get_package_dir(subpackage: str) -> Path:
    """Return the absolute path of a subpackage or resource directory.

    Works for both Python subpackages (with ``__init__.py``) and plain
    resource folders (like ``data/`` which holds PGN files and caches but
    no Python code).

    Uses ``importlib.resources.files`` (Python 3.11+) to resolve paths
    within the installed package, whether it runs from source or from a
    wheel. The directory is created if it doesn't exist yet, which is
    useful for resource folders populated at runtime (e.g. caches).

    Args:
        subpackage: Name of the subpackage or resource folder
            (e.g. "config", "data", "log").

    Returns:
        Absolute Path to the requested directory.

    Examples:
        >>> p = get_package_dir("config")
        >>> p.name
        'config'
    """
    package_name = __name__.split(".")[0]
    # files() on the root package returns a Traversable for the package dir;
    # joinpath works for both sub-packages and plain resource folders.
    root = importlib.resources.files(package_name)
    target = Path(str(root.joinpath(subpackage)))
    target.mkdir(parents=True, exist_ok=True)
    return target
