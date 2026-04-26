"""Lichess API client.

Minimal client for the public Lichess endpoints used by the analysis pipeline.
No OAuth required for the data we fetch; a token can optionally be provided
to increase rate limits.

Reference: https://lichess.org/api
"""

import logging
from collections.abc import Iterator

import requests
from beartype import beartype

_log = logging.getLogger(__name__)

from chess_cheat_detector.config import settings


@beartype
class LichessClient:
    """Client for a subset of the Lichess API.

    Wraps profile fetching, rating history, and game export (single game,
    batch by user) using the public endpoints. PGN responses are streamed
    line-by-line and split into individual games.

    Attributes:
        session: Underlying requests session with headers preset.
        base_url: Lichess base URL (from settings).
        timeout: HTTP timeout in seconds.
    """

    def __init__(
        self,
        token: str | None = None,
        base_url: str | None = None,
        timeout: int | None = None,
    ) -> None:
        """Initialize the Lichess client.

        Args:
            token: Optional Lichess API token. Falls back to settings.
            base_url: Optional override for the base URL. Falls back to settings.
            timeout: Optional override for HTTP timeout. Falls back to settings.
        """
        self.session: requests.Session = requests.Session()
        self.session.headers.update({"User-Agent": "chess-cheat-detector/0.1.0"})
        effective_token = token if token is not None else settings.lichess_token
        if effective_token:
            self.session.headers["Authorization"] = f"Bearer {effective_token}"
        self.base_url: str = base_url or settings.lichess_base_url
        self.timeout: int = timeout or settings.lichess_timeout

    # -- Profile & history ---------------------------------------------------

    def get_user(self, username: str) -> dict[str, object]:
        """Fetch a user's public profile.

        Args:
            username: Lichess username (case-insensitive).

        Returns:
            Profile dict including rating by variant, creation date,
            game counts, and flags such as tosViolation.

        Raises:
            requests.HTTPError: If the user does not exist or request fails.
        """
        url = f"{self.base_url}/api/user/{username}"
        r = self.session.get(url, timeout=self.timeout)
        r.raise_for_status()
        data: dict[str, object] = r.json()
        return data

    def get_rating_history(self, username: str) -> list[dict[str, object]]:
        """Fetch the full rating history of a user, grouped by variant.

        Args:
            username: Lichess username.

        Returns:
            List of entries, one per variant, each containing a 'points' list
            where each point is [year, month_0_indexed, day, rating].

        Raises:
            requests.HTTPError: If the request fails.
        """
        url = f"{self.base_url}/api/user/{username}/rating-history"
        r = self.session.get(url, timeout=self.timeout)
        r.raise_for_status()
        data: list[dict[str, object]] = r.json()
        return data

    # -- Game export ---------------------------------------------------------

    def export_games(
        self,
        username: str,
        max_games: int = 20,
        perf_type: str | None = None,
        rated: bool | None = True,
    ) -> Iterator[str]:
        """Stream a user's games as PGN, one game per yield.

        Clock times, engine evaluations, and opening names are included when
        available in the Lichess database.

        Args:
            username: Lichess username whose games to fetch.
            max_games: Maximum number of games to download.
            perf_type: Variant filter ('bullet', 'blitz', 'rapid', 'classical', ...).
            rated: If True, only rated games; if False, only casual; None for both.

        Yields:
            One PGN string per game.

        Raises:
            requests.HTTPError: If the request fails.
        """
        url = f"{self.base_url}/api/games/user/{username}"
        params: dict[str, str | int] = {
            "max": max_games,
            "clocks": "true",
            "evals": "true",
            "opening": "true",
            "moves": "true",
            "pgnInJson": "false",
        }
        if perf_type:
            params["perfType"] = perf_type
        if rated is not None:
            params["rated"] = "true" if rated else "false"

        headers = {"Accept": "application/x-chess-pgn"}
        r = self.session.get(
            url, params=params, headers=headers, stream=True, timeout=self.timeout
        )
        r.raise_for_status()

        buffer: list[str] = []
        for raw in r.iter_lines(decode_unicode=True):
            line = raw if raw is not None else ""
            if line.startswith("[Event ") and buffer:
                pgn = "\n".join(buffer).strip()
                if pgn:
                    yield pgn
                buffer = [line]
            else:
                buffer.append(line)
        if buffer:
            pgn = "\n".join(buffer).strip()
            if pgn:
                yield pgn

    def export_game(self, game_id: str) -> str:
        """Export a single game by its Lichess ID as PGN.

        Args:
            game_id: 8-character Lichess game identifier (from the URL).

        Returns:
            Full PGN string including headers, clocks, and evals when available.

        Raises:
            requests.HTTPError: If the game does not exist or request fails.
        """
        url = f"{self.base_url}/game/export/{game_id}"
        params = {"clocks": "true", "evals": "true", "opening": "true"}
        headers = {"Accept": "application/x-chess-pgn"}
        r = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
        r.raise_for_status()
        return r.text
