"""Leela Chess Zero analyzer for the Stockfish-vs-Leela disagreement signal.

Stockfish (alpha-beta, handcrafted eval) and Leela (MCTS + policy/value NN)
often agree on tactical positions but diverge on strategic ones. Engines used
for cheating are overwhelmingly Stockfish-based, so a player who systematically
lands on Stockfish's top move *specifically* when Leela prefers a different
one is producing a signature very few honest humans produce.

Unlike Maia (a Python library), lc0 is an external binary driven through the
UCI protocol. We use the same python-chess interface as for Stockfish.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from types import TracebackType
from typing import Self

import chess
import chess.engine
from beartype import beartype

from chess_cheat_detector.config import settings


@beartype
@dataclass
class LeelaVerdict:
    """Result of a Leela query on one position.

    Attributes:
        top_move: UCI of Leela's most-preferred move.
        top3_moves: UCI strings of Leela's top 3 candidates.
    """

    top_move: str
    top3_moves: list[str]


@beartype
class LeelaAnalyzer:
    """Thin wrapper around lc0 as an UCI engine.

    The engine is started once and reused across every query. Call
    :meth:`close` (or use as a context manager) to clean up the subprocess.

    Attributes:
        engine: Underlying python-chess SimpleEngine.
        time_limit: Seconds budget per position (ignored if nodes > 0).
        nodes: Node budget per position (takes precedence over time_limit).
    """

    def __init__(
        self,
        lc0_path: str | None = None,
        weights: str | None = None,
        time_limit: float | None = None,
        nodes: int | None = None,
    ) -> None:
        """Spawn an lc0 subprocess configured with the given weights file.

        Args:
            lc0_path: Path to the lc0 executable. Falls back to
                settings.lc0_path, then to shutil.which("lc0").
            weights: Optional path to a .pb.gz weights file. When empty, lc0
                loads whatever network sits next to the executable.
            time_limit: Seconds per query. Falls back to settings.lc0_time_limit.
            nodes: Nodes per query (takes precedence). Falls back to
                settings.lc0_nodes. Set to 0 to use time_limit instead.

        Raises:
            RuntimeError: If lc0 cannot be located or fails to start.
        """
        configured = lc0_path or settings.lc0_path or None
        path = configured or shutil.which("lc0")
        if not path:
            raise RuntimeError(
                "lc0 introuvable. Installez-le puis d\u00e9finissez LC0_PATH "
                "dans le .env (ex: C:\\chemin\\vers\\lc0.exe)."
            )
        # lc0 accepts the weights file via the -w / --weights flag.
        command: list[str] = [path]
        weights_path = weights if weights is not None else settings.lc0_weights
        if weights_path:
            command += ["-w", weights_path]
        try:
            self.engine: chess.engine.SimpleEngine = (
                chess.engine.SimpleEngine.popen_uci(command)
            )
        except (OSError, chess.engine.EngineError) as e:
            raise RuntimeError(f"Impossible de lancer lc0 : {e}") from e

        self.time_limit: float = (
            time_limit if time_limit is not None else settings.lc0_time_limit
        )
        self.nodes: int = nodes if nodes is not None else settings.lc0_nodes

    def close(self) -> None:
        """Terminate the lc0 subprocess, ignoring shutdown errors."""
        try:
            self.engine.quit()
        except chess.engine.EngineError:
            pass

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    # -- Query --------------------------------------------------------------

    def _limit(self) -> chess.engine.Limit:
        """Return the Limit to use for each query (nodes preferred over time)."""
        if self.nodes > 0:
            return chess.engine.Limit(nodes=self.nodes)
        return chess.engine.Limit(time=self.time_limit)

    def analyse(self, board: chess.Board) -> LeelaVerdict | None:
        """Ask lc0 for its preferred moves on the given position.

        Args:
            board: Position to evaluate (not mutated).

        Returns:
            A LeelaVerdict with top move and top 3 moves, or None on engine error.
        """
        try:
            infos = self.engine.analyse(board, self._limit(), multipv=3)
        except chess.engine.EngineError:
            return None
        moves: list[str] = []
        for info in infos:
            pv = info.get("pv") or []
            if pv:
                moves.append(pv[0].uci())
        if not moves:
            return None
        return LeelaVerdict(top_move=moves[0], top3_moves=moves)
