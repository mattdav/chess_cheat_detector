"""Lichess Opening Explorer client with persistent cache.

Determines whether a given position is considered "theoretical" by checking
how many games the Lichess database has for that exact position. This is
more robust than a plain ply counter because it handles both mainline theory
(20+ moves) and anti-theory openings (e.g. starting with 1.h4 to dodge the
book).

Reference: https://lichess.org/api#tag/Opening-Explorer
           Endpoint hostname: explorer.lichess.ovh (not lichess.org).
"""

from __future__ import annotations

import pickle
import time
from pathlib import Path
from typing import cast

import requests
from beartype import beartype

from chess_cheat_detector.config import settings
from chess_cheat_detector.utils import get_package_dir

OPENING_EXPLORER_URL = "https://explorer.lichess.ovh/lichess"


@beartype
class OpeningBook:
    """Queries the Lichess Opening Explorer and caches results on disk.

    The cache key is the FEN truncated to the position part (piece placement
    + side to move + castling + en passant); move counters are irrelevant for
    opening theory lookup.

    Attributes:
        min_games: Threshold above which a position counts as "in theory".
        ratings: Comma-separated Lichess rating groups used in queries.
        cache: In-memory dict of FEN -> total game count.
        cache_path: Path to the pickle file backing the cache.
    """

    def __init__(
        self,
        min_games: int | None = None,
        ratings: str | None = None,
        cache_path: Path | None = None,
    ) -> None:
        """Load the cache from disk if present, otherwise start empty.

        Args:
            min_games: Threshold for "in theory" classification. Defaults to
                settings.opening_min_games.
            ratings: Comma-separated ratings group string. Defaults to
                settings.opening_ratings.
            cache_path: Override for the cache file path. Defaults to
                ``data/opening_cache.pkl`` in the package resources.
        """
        self.min_games: int = (
            min_games if min_games is not None else settings.opening_min_games
        )
        self.ratings: str = ratings if ratings is not None else settings.opening_ratings
        self.cache_path: Path = cache_path or (
            get_package_dir("data") / "opening_cache.pkl"
        )
        self.cache: dict[str, int] = {}
        self._load_cache()

        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "chess-cheat-detector/0.1.0"})
        self._last_request_ts: float = 0.0

    # -- Cache I/O -----------------------------------------------------------

    def _load_cache(self) -> None:
        """Populate self.cache from the pickle file if it exists."""
        if self.cache_path.exists():
            try:
                with self.cache_path.open("rb") as f:
                    loaded = pickle.load(f)
                if isinstance(loaded, dict):
                    self.cache = cast(dict[str, int], loaded)
            except (pickle.PickleError, EOFError, OSError):
                self.cache = {}

    def save_cache(self) -> None:
        """Persist self.cache to disk, creating the parent dir if needed."""
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cache_path.open("wb") as f:
            pickle.dump(self.cache, f)

    # -- Key helpers ---------------------------------------------------------

    @staticmethod
    def _canonical_fen(fen: str) -> str:
        """Return the FEN stripped of halfmove/fullmove counters.

        The first 4 fields (placement, side, castling, en passant) uniquely
        identify a position for opening-book lookup purposes.

        Args:
            fen: Full FEN string.

        Returns:
            FEN truncated to its first 4 space-separated fields.

        Examples:
            >>> fen = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
            >>> OpeningBook._canonical_fen(fen)
            'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq -'
        """
        return " ".join(fen.split()[:4])

    # -- HTTP query ----------------------------------------------------------

    def _throttle(self) -> None:
        """Sleep if needed to respect Lichess rate limits (~20 req/s)."""
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < 0.1:
            time.sleep(0.1 - elapsed)
        self._last_request_ts = time.monotonic()

    def _fetch_game_count(self, fen: str) -> int:
        """Query the Explorer for a single FEN and return the total count.

        Args:
            fen: Canonical FEN (4 fields).

        Returns:
            Sum of white + draws + black games returned by the API, 0 on error.
        """
        self._throttle()
        params = {
            "fen": fen,
            "speeds": "blitz,rapid,classical",
            "ratings": self.ratings,
            "moves": 0,  # we only care about the aggregate count
            "topGames": 0,
            "recentGames": 0,
        }
        try:
            r = self._session.get(OPENING_EXPLORER_URL, params=params, timeout=10)
            r.raise_for_status()
            data = r.json()
        except (requests.RequestException, ValueError):
            return 0
        white = int(data.get("white", 0))
        draws = int(data.get("draws", 0))
        black = int(data.get("black", 0))
        return white + draws + black

    # -- Public API ----------------------------------------------------------

    def game_count(self, fen: str) -> int:
        """Return the cached or freshly fetched game count for a position.

        Args:
            fen: Full FEN (move counters are ignored).

        Returns:
            Total games in the Lichess database for this position.
        """
        key = self._canonical_fen(fen)
        if key in self.cache:
            return self.cache[key]
        count = self._fetch_game_count(key)
        self.cache[key] = count
        return count

    def is_theoretical(self, fen: str) -> bool:
        """Whether the position is considered "in the book".

        Args:
            fen: Full FEN (move counters are ignored).

        Returns:
            True if the Lichess database contains at least ``min_games`` games
            reaching this position, False otherwise.
        """
        return self.game_count(fen) >= self.min_games
