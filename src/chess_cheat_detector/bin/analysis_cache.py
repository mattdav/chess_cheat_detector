"""Persistent cache for per-game engine analyses.

Stockfish + Leela analysis of a single game takes 1-10 minutes depending on
depth. Re-running the suspicion gauge on the same game (e.g. to tweak signal
weights, or to re-use a recent game in a different batch) should not replay
all of that.

The cache stores the list of :class:`MoveAnalysis` produced by
:class:`EngineAnalyzer.analyze_game` keyed by the game ID and a hash of the
analysis parameters that affect the result (Stockfish depth, multipv, whether
Leela ran). Any change to those parameters invalidates the cached entry.

The cache lives in ``data/analyses/<game_id>.pkl`` so it is transparently
ignored by git (data/ is in .gitignore) and shared across runs.
"""

from __future__ import annotations

import hashlib
import pickle
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from beartype import beartype

from chess_cheat_detector.utils import get_package_dir

if TYPE_CHECKING:
    from chess_cheat_detector.bin.engine_analyzer import MoveAnalysis


@beartype
@dataclass(frozen=True)
class CacheKey:
    """Uniquely identifies a cached analysis of a single game.

    Attributes:
        game_id: Lichess game identifier (last segment of the URL).
        params_hash: Short hex digest of the parameters that affect results.
    """

    game_id: str
    params_hash: str


@beartype
def compute_params_hash(
    depth: int,
    multipv: int,
    use_leela: bool,
    leela_time_limit: float,
    leela_nodes: int,
) -> str:
    """Hash the analysis parameters that influence the cached result.

    Any change to these parameters must invalidate the cache because the
    stored MoveAnalysis values would no longer match.

    Args:
        depth: Stockfish search depth.
        multipv: Number of Stockfish candidate lines.
        use_leela: Whether Leela was (or will be) consulted.
        leela_time_limit: Leela time budget per position (seconds).
        leela_nodes: Leela node budget per position.

    Returns:
        First 12 hex chars of a SHA-1 digest over the parameters.

    Examples:
        >>> a = compute_params_hash(14, 3, False, 1.0, 1000)
        >>> b = compute_params_hash(14, 3, False, 1.0, 1000)
        >>> a == b
        True
        >>> a != compute_params_hash(16, 3, False, 1.0, 1000)
        True
    """
    payload = f"{depth}|{multipv}|{use_leela}|{leela_time_limit}|{leela_nodes}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


@beartype
class AnalysisCache:
    """Load and store per-game MoveAnalysis lists on disk.

    Each cached entry is a pickle file ``data/analyses/<game_id>__<hash>.pkl``.
    The hash makes sure that different analysis configurations don't collide.

    Attributes:
        enabled: When False, all operations are no-ops. Lets callers pass
            the cache unconditionally without branching.
        root: Directory holding the pickle files.
    """

    def __init__(
        self,
        enabled: bool = True,
        root: Path | None = None,
    ) -> None:
        """Configure the cache location and create it if missing.

        Args:
            enabled: Set to False to disable all reads and writes.
            root: Override for the cache directory. Defaults to
                ``data/analyses/`` inside the package resources.
        """
        self.enabled: bool = enabled
        if root is not None:
            self.root: Path = root
        else:
            self.root = get_package_dir("data") / "analyses"
        if self.enabled:
            self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: CacheKey) -> Path:
        """Return the pickle path for a given cache key."""
        safe_id = key.game_id.replace("/", "_").replace("\\", "_")
        return self.root / f"{safe_id}__{key.params_hash}.pkl"

    def get(self, key: CacheKey) -> list[MoveAnalysis] | None:
        """Return the cached MoveAnalysis list for ``key``, or None.

        Args:
            key: Cache key (game_id + parameters hash).

        Returns:
            The stored list, or None if missing / unreadable / disabled.
        """
        if not self.enabled:
            return None
        path = self._path(key)
        if not path.exists():
            return None
        try:
            with path.open("rb") as f:
                data = pickle.load(f)
        except (pickle.PickleError, EOFError, OSError):
            return None
        if not isinstance(data, list):
            return None
        return cast("list[MoveAnalysis]", data)

    def put(self, key: CacheKey, moves: list[Any]) -> None:
        """Persist ``moves`` for ``key``. Silently ignores I/O errors.

        Args:
            key: Cache key.
            moves: MoveAnalysis list to persist (typed ``Any`` to avoid a
                runtime import cycle with engine_analyzer).
        """
        if not self.enabled or not moves:
            return
        path = self._path(key)
        try:
            with path.open("wb") as f:
                pickle.dump(moves, f)
        except OSError:
            # Cache is best-effort; don't break the run on a bad disk.
            pass
