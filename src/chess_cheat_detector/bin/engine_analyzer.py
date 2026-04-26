"""Per-game engine analysis using Stockfish.

Evaluates every played move against the engine's top choices, flags critical
positions, records time spent and complexity, and aggregates per-game
statistics used downstream by the suspicion gauge.
"""

from __future__ import annotations

import io
import shutil
import statistics
from dataclasses import dataclass, field
from types import TracebackType
from typing import Self

import chess
import chess.engine
import chess.pgn
from beartype import beartype

from chess_cheat_detector.bin.metrics import (
    cp_to_winrate,
    move_accuracy,
    score_to_cp,
)
from chess_cheat_detector.bin.analysis_cache import AnalysisCache
from chess_cheat_detector.bin.leela_analyzer import LeelaAnalyzer
from chess_cheat_detector.bin.maia_analyzer import MaiaAnalyzer
from chess_cheat_detector.bin.move_weighting import combined_weight
from chess_cheat_detector.bin.opening_book import OpeningBook
from chess_cheat_detector.config import settings



@beartype
@dataclass
class MoveAnalysis:
    """Per-move analysis result.

    Attributes:
        ply: Half-move index starting at 0 (first White move).
        color: Color of the player who played the move.
        san: Move in Standard Algebraic Notation.
        played_cp: Evaluation after the played move (pov of the mover).
        best_cp: Evaluation the best move would have reached (pov of the mover).
        cp_loss: Centipawn loss (>= 0).
        accuracy: Move accuracy in [0, 100] using the Lichess formula.
        is_best: True if the played move matches the engine's top 1.
        is_top3: True if the played move is among the engine's top 3.
        is_critical: True if the position is critical (see EngineAnalyzer).
        time_spent: Seconds spent on this move, if clock data is available.
        complexity: Normalized complexity score in [0, 1].
        weight: Dynamic importance weight in (0, 1] (theory/endgame/balance).
        in_theory: Whether the position before the move was in the opening book.
        maia_played_prob: Probability Maia assigned to the played move (None if
            Maia disabled or unavailable for this position).
        maia_is_unlikely: Whether Maia considered the played move improbable
            while a clearly preferred alternative existed.
        leela_top_move: UCI of Leela's top choice (None if Leela disabled).
        is_stockfish_only: True when the played move is Stockfish's top 1 but
            not in Leela's top 3 candidates, indicating a Stockfish-specific
            engine recommendation.
    """

    ply: int
    color: chess.Color
    san: str
    played_cp: float
    best_cp: float
    cp_loss: float
    accuracy: float
    is_best: bool
    is_top3: bool
    is_critical: bool
    time_spent: float | None = None
    complexity: float = 0.0
    weight: float = 1.0
    in_theory: bool = False
    maia_played_prob: float | None = None
    maia_is_unlikely: bool = False
    leela_top_move: str | None = None
    is_stockfish_only: bool = False


@beartype
@dataclass
class GameAnalysis:
    """Aggregated analysis of a single game, targeted on one player.

    Attributes:
        game_id: Lichess game ID (last segment of the URL) or "unknown".
        target_color: Color played by the analyzed user.
        target_elo: Elo of the analyzed user at the time of the game.
        opponent: Opponent username.
        opponent_elo: Elo of the opponent at the time of the game.
        result: Result string ("1-0", "0-1", "1/2-1/2", "*").
        moves: List of per-move analyses for both sides.
    """

    game_id: str
    target_color: chess.Color
    target_elo: int | None
    opponent: str
    opponent_elo: int | None
    result: str
    moves: list[MoveAnalysis] = field(default_factory=list)

    @property
    def target_moves(self) -> list[MoveAnalysis]:
        """Return only moves played by the analyzed user."""
        return [m for m in self.moves if m.color == self.target_color]

    def global_accuracy(self) -> float:
        """Weighted mean accuracy of the target's moves (or 0 if empty).

        Uses each move's dynamic ``weight`` so that theoretical or already-
        decided positions do not inflate the score.
        """
        tm = self.target_moves
        if not tm:
            return 0.0
        total_w = sum(m.weight for m in tm)
        if total_w == 0.0:
            return 0.0
        return sum(m.accuracy * m.weight for m in tm) / total_w

    def top1_rate(self) -> float:
        """Weighted fraction of target moves matching the engine's top choice."""
        tm = self.target_moves
        if not tm:
            return 0.0
        total_w = sum(m.weight for m in tm)
        if total_w == 0.0:
            return 0.0
        return sum(m.weight for m in tm if m.is_best) / total_w

    def top3_rate(self) -> float:
        """Weighted fraction of target moves among the engine's top 3."""
        tm = self.target_moves
        if not tm:
            return 0.0
        total_w = sum(m.weight for m in tm)
        if total_w == 0.0:
            return 0.0
        return sum(m.weight for m in tm if m.is_top3) / total_w

    def critical_accuracy(self) -> float | None:
        """Weighted mean accuracy on critical positions only.

        Returns:
            Weighted mean accuracy, or None if fewer than 3 critical
            positions were analyzed.
        """
        critical = [m for m in self.target_moves if m.is_critical]
        if len(critical) < 3:
            return None
        total_w = sum(m.weight for m in critical)
        if total_w == 0.0:
            return None
        return sum(m.accuracy * m.weight for m in critical) / total_w

    def intra_game_variance(self, window: int = 10) -> float:
        """Standard deviation of per-window weighted mean accuracies.

        Uses weighted means inside each window so that a run of theoretical
        moves at the beginning (all accurate, all low-weight) does not
        artificially pull a window average up.

        Args:
            window: Size of the sliding window, in target-moves.

        Returns:
            Population standard deviation across windows, or 0 when too few
            target moves are available.
        """
        tm = self.target_moves
        if len(tm) < 2 * window:
            return 0.0
        windows: list[float] = []
        for i in range(0, len(tm) - window + 1, window // 2):
            chunk = tm[i : i + window]
            total_w = sum(m.weight for m in chunk)
            if total_w == 0.0:
                continue
            mean = sum(m.accuracy * m.weight for m in chunk) / total_w
            windows.append(mean)
        return statistics.pstdev(windows) if len(windows) > 1 else 0.0

    def maia_unlikely_rate(self) -> float | None:
        """Weighted fraction of target moves flagged as improbable by Maia.

        Returns:
            Fraction in [0, 1], or None if Maia data is missing for all moves.
        """
        scored = [m for m in self.target_moves if m.maia_played_prob is not None]
        if not scored:
            return None
        total_w = sum(m.weight for m in scored)
        if total_w == 0.0:
            return None
        return sum(m.weight for m in scored if m.maia_is_unlikely) / total_w

    def stockfish_only_rate(self) -> float | None:
        """Weighted fraction of target moves only Stockfish recommends.

        A move counts as "Stockfish-only" when it is Stockfish's top pick and
        not in Leela's top 3. Returns None when Leela was not run.
        """
        scored = [m for m in self.target_moves if m.leela_top_move is not None]
        if not scored:
            return None
        total_w = sum(m.weight for m in scored)
        if total_w == 0.0:
            return None
        return sum(m.weight for m in scored if m.is_stockfish_only) / total_w


@beartype
def _safe_int(v: object) -> int | None:
    """Best-effort int parsing returning None on failure."""
    if v is None:
        return None
    try:
        return int(str(v))
    except (TypeError, ValueError):
        return None


@beartype
class EngineAnalyzer:
    """Stockfish-backed analyzer producing GameAnalysis objects.

    Optionally combines results with an opening book (to weight out theoretical
    moves) and with Maia (to score human-likelihood of each move). Leela is
    plugged in separately at a later stage.

    Usage:
        with EngineAnalyzer(opening_book=ob, maia=ma) as ea:
            ga = ea.analyze_game(pgn_str, target_username="alice")

    Attributes:
        engine: Underlying python-chess SimpleEngine.
        depth: Search depth for each analyze call.
        multipv: Number of candidate moves evaluated per position.
        opening_book: Optional OpeningBook for theory detection.
        maia: Optional MaiaAnalyzer for human-likelihood scoring.
    """

    def __init__(
        self,
        stockfish_path: str | None = None,
        depth: int | None = None,
        multipv: int | None = None,
        opening_book: OpeningBook | None = None,
        maia: MaiaAnalyzer | None = None,
        leela: LeelaAnalyzer | None = None,
        cache: AnalysisCache | None = None,
    ) -> None:
        """Start a Stockfish subprocess and wire optional analyzers.

        Args:
            stockfish_path: Path to the stockfish executable. Falls back to
                settings.stockfish_path, then to shutil.which("stockfish").
            depth: Search depth. Falls back to settings.stockfish_depth.
            multipv: Number of candidate lines. Falls back to settings.stockfish_multipv.
            opening_book: Optional OpeningBook instance; when provided, moves in
                book positions get a low dynamic weight.
            maia: Optional MaiaAnalyzer; when provided, each move is scored for
                human likelihood.
            leela: Optional LeelaAnalyzer; when provided, every position is
                cross-checked and moves are flagged when Stockfish recommends
                them but Leela does not.
            cache: Optional AnalysisCache to short-circuit repeat analysis of
                the same game with the same parameters.

        Raises:
            RuntimeError: If Stockfish cannot be located.
        """
        configured = stockfish_path or settings.stockfish_path or None
        path = configured or shutil.which("stockfish")
        if not path:
            raise RuntimeError(
                "Stockfish introuvable. Installez-le "
                "(apt install stockfish / brew install stockfish) ou définissez "
                "STOCKFISH_PATH dans le .env."
            )
        self.engine: chess.engine.SimpleEngine = chess.engine.SimpleEngine.popen_uci(
            path
        )
        self.depth: int = depth if depth is not None else settings.stockfish_depth
        self.multipv: int = (
            multipv if multipv is not None else settings.stockfish_multipv
        )
        self.opening_book: OpeningBook | None = opening_book
        self.maia: MaiaAnalyzer | None = maia
        self.leela: LeelaAnalyzer | None = leela
        self.cache: AnalysisCache | None = cache

    def close(self) -> None:
        """Terminate the underlying Stockfish process, ignoring errors."""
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

    # -- Critical position detection ----------------------------------------

    @staticmethod
    def _is_critical(
        best_cp: float,
        second_cp: float | None,
        cp_before: float,
    ) -> tuple[bool, float]:
        """Flag a position as critical when it is contested and has a clear
        best-move gap.

        Args:
            best_cp: Evaluation of the top engine choice.
            second_cp: Evaluation of the second-best choice, if available.
            cp_before: Evaluation before the move (same as best_cp in practice).

        Returns:
            Tuple (is_critical, complexity) where complexity is in [0, 1].
        """
        spread = abs(best_cp - (second_cp if second_cp is not None else best_cp))
        balanced = abs(cp_before) < 300
        critical = balanced and spread >= 80
        complexity = min(spread / 200.0, 1.0)
        return critical, complexity

    # -- Main entry point ---------------------------------------------------

    def analyze_game(
        self, pgn_str: str, target_username: str
    ) -> GameAnalysis | None:
        """Analyze a PGN string and return a GameAnalysis for the target user.

        Args:
            pgn_str: Full PGN including headers.
            target_username: Username whose moves will be scored.

        Returns:
            A GameAnalysis, or None if the PGN is invalid or the target is not
            one of the two players.
        """
        game = chess.pgn.read_game(io.StringIO(pgn_str))
        if game is None:
            raise ValueError("PGN invalide ou vide")

        headers = game.headers
        white = headers.get("White", "?")
        black = headers.get("Black", "?")
        target_lower = target_username.lower()

        if white.lower() == target_lower:
            target_color: chess.Color = chess.WHITE
            opponent = black
            target_elo = _safe_int(headers.get("WhiteElo"))
            opp_elo = _safe_int(headers.get("BlackElo"))
        elif black.lower() == target_lower:
            target_color = chess.BLACK
            opponent = white
            target_elo = _safe_int(headers.get("BlackElo"))
            opp_elo = _safe_int(headers.get("WhiteElo"))
        else:
            return None

        game_id = headers.get("Site", "").rsplit("/", 1)[-1] or "unknown"
        analysis = GameAnalysis(
            game_id=game_id,
            target_color=target_color,
            target_elo=target_elo,
            opponent=opponent,
            opponent_elo=opp_elo,
            result=headers.get("Result", "*"),
        )

        # Cache lookup: if we already analysed this game with the same
        # parameters, reuse the stored MoveAnalysis list as-is.
        cache_key = None
        if self.cache is not None:
            from chess_cheat_detector.bin.analysis_cache import (
                CacheKey,
                compute_params_hash,
            )

            params_hash = compute_params_hash(
                depth=self.depth,
                multipv=self.multipv,
                use_leela=self.leela is not None,
                leela_time_limit=(
                    self.leela.time_limit if self.leela is not None else 0.0
                ),
                leela_nodes=self.leela.nodes if self.leela is not None else 0,
            )
            cache_key = CacheKey(game_id=game_id, params_hash=params_hash)
            cached = self.cache.get(cache_key)
            if cached is not None:
                analysis.moves = cached
                return analysis

        board = game.board()
        prev_clock: float | None = None

        for ply, node in enumerate(game.mainline()):
            move = node.move
            if move is None:
                continue
            mover: chess.Color = board.turn
            clock = node.clock()
            fen_before = board.fen()

            # Opening book lookup (cheap with cache; skipped if no book given)
            in_theory = False
            if self.opening_book is not None:
                in_theory = self.opening_book.is_theoretical(fen_before)

            try:
                infos = self.engine.analyse(
                    board,
                    chess.engine.Limit(depth=self.depth),
                    multipv=self.multipv,
                )
            except chess.engine.EngineError:
                board.push(move)
                continue

            best_info = infos[0]
            best_pv = best_info.get("pv") or []
            best_move = best_pv[0] if best_pv else None
            best_cp_before = score_to_cp(best_info["score"], mover)
            second_cp = (
                score_to_cp(infos[1]["score"], mover) if len(infos) > 1 else None
            )
            top3_moves = [info["pv"][0] for info in infos[:3] if info.get("pv")]
            winrate_before = cp_to_winrate(best_cp_before)
            is_critical, complexity = self._is_critical(
                best_cp_before, second_cp, best_cp_before
            )

            # Dynamic weight of this move. Signed eval kept to differentiate
            # winning vs losing positions (both "decided" -> same attenuation).
            weight = combined_weight(
                fen_before, board, in_theory, best_cp_before
            )

            # Maia human-likelihood lookup (optional, pre-push board)
            maia_played_prob: float | None = None
            maia_is_unlikely = False
            if (
                self.maia is not None
                and analysis.target_elo is not None
                and analysis.opponent_elo is not None
                and mover == analysis.target_color
            ):
                player_elo = analysis.target_elo
                opp_elo_value = analysis.opponent_elo
                pred = self.maia.predict(
                    fen_before,
                    move.uci(),
                    player_elo,
                    opp_elo_value,
                )
                if pred is not None:
                    maia_played_prob = pred.played_prob
                    maia_is_unlikely = pred.is_unlikely

            # Leela cross-check (optional, pre-push board). Skip in theory
            # positions since both engines agree on book moves and querying
            # Leela there is pure waste.
            leela_top_move: str | None = None
            is_stockfish_only = False
            if (
                self.leela is not None
                and not in_theory
                and mover == analysis.target_color
                and best_move is not None
            ):
                verdict = self.leela.analyse(board)
                if verdict is not None:
                    leela_top_move = verdict.top_move
                    # Stockfish-only = the played move is SF's top 1 *and* not
                    # in Leela's top 3. We only care when the player actually
                    # picked Stockfish's recommendation.
                    played_uci = move.uci()
                    sf_top_uci = best_move.uci()
                    is_stockfish_only = (
                        played_uci == sf_top_uci
                        and played_uci not in verdict.top3_moves
                    )

            san = board.san(move)
            board.push(move)
            try:
                after = self.engine.analyse(
                    board, chess.engine.Limit(depth=self.depth)
                )
            except chess.engine.EngineError:
                continue

            played_cp_after = score_to_cp(after["score"], mover)
            winrate_after = cp_to_winrate(played_cp_after)

            cp_loss = max(0.0, best_cp_before - played_cp_after)
            acc = move_accuracy(winrate_before, winrate_after)

            time_spent: float | None = None
            if clock is not None and prev_clock is not None:
                time_spent = max(0.0, prev_clock - clock)
            if clock is not None:
                prev_clock = clock

            analysis.moves.append(
                MoveAnalysis(
                    ply=ply,
                    color=mover,
                    san=san,
                    played_cp=played_cp_after,
                    best_cp=best_cp_before,
                    cp_loss=cp_loss,
                    accuracy=acc,
                    is_best=(best_move is not None and move == best_move),
                    is_top3=(move in top3_moves),
                    is_critical=is_critical,
                    time_spent=time_spent,
                    complexity=complexity,
                    weight=weight,
                    in_theory=in_theory,
                    maia_played_prob=maia_played_prob,
                    maia_is_unlikely=maia_is_unlikely,
                    leela_top_move=leela_top_move,
                    is_stockfish_only=is_stockfish_only,
                )
            )

        if self.cache is not None and cache_key is not None:
            self.cache.put(cache_key, analysis.moves)

        return analysis
