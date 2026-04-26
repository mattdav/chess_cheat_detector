"""PGN file loading and splitting.

Utilities for loading PGN strings from local files and splitting a multi-game
file into individual PGN strings.
"""

from pathlib import Path

from beartype import beartype


@beartype
def split_multigame_pgn(pgn_text: str) -> list[str]:
    """Split a multi-game PGN string into individual game PGNs.

    Lichess exports concatenate games with a blank line between them, but the
    robust delimiter is the `[Event ...]` header that starts every game.

    Args:
        pgn_text: Raw PGN text, possibly containing many games.

    Returns:
        List of individual PGN strings. Empty list if input has no games.

    Examples:
        >>> pgn = '[Event "A"]\\n\\n1. e4 1-0\\n\\n[Event "B"]\\n\\n1. d4 0-1'
        >>> games = split_multigame_pgn(pgn)
        >>> len(games)
        2
    """
    games: list[str] = []
    buffer: list[str] = []
    for line in pgn_text.splitlines():
        if line.startswith("[Event ") and buffer:
            games.append("\n".join(buffer).strip())
            buffer = [line]
        else:
            buffer.append(line)
    if buffer:
        tail = "\n".join(buffer).strip()
        if tail:
            games.append(tail)
    return [g for g in games if g]


@beartype
def load_pgn_file(path: Path) -> list[str]:
    """Load a PGN file and return the games it contains.

    Args:
        path: Path to a PGN file, possibly containing multiple games.

    Returns:
        List of individual PGN strings.

    Raises:
        FileNotFoundError: If the file does not exist.
    """
    text = path.read_text(encoding="utf-8")
    return split_multigame_pgn(text)
