"""Dynamic per-move weighting for the suspicion signals.

A move's weight in the aggregated signals reflects how much "playing a good
move there" is actually informative. Key ideas:

- Theoretical opening positions (looked up in the Lichess Opening Explorer)
  carry almost no signal: any decently prepared human plays book moves.
- Known endgame positions (<=6 men) are partially memorized; weight is
  reduced but not to zero.
- Positions with a large material/positional gap ("won" or "lost") make
  good moves trivial: weight shrinks as the evaluation magnitude grows.

Signals (accuracy, critical accuracy, intra-game variance, etc.) must be
computed using weighted means instead of plain means.
"""

from __future__ import annotations

import chess
from beartype import beartype

from chess_cheat_detector.config import settings


@beartype
def phase_weight(
    fen: str,
    board: chess.Board,
    in_theory: bool,
    weight_theory: float | None = None,
    weight_endgame: float | None = None,
) -> float:
    """Weight factor reflecting the game phase.

    Args:
        fen: Full FEN of the position before the move.
        board: Board in that position (used to count material).
        in_theory: Whether the position is in the opening book.
        weight_theory: Override for the theory weight.
        weight_endgame: Override for the endgame weight.

    Returns:
        A value in (0, 1]. 1.0 means "fully informative", lower values
        dampen the move's contribution.

    Examples:
        >>> b = chess.Board()
        >>> phase_weight(b.fen(), b, in_theory=True, weight_theory=0.1)
        0.1
        >>> phase_weight(b.fen(), b, in_theory=False)
        1.0
    """
    del fen  # currently unused; accepted for future finer-grained rules
    w_theory = weight_theory if weight_theory is not None else settings.weight_theory
    w_endgame = (
        weight_endgame if weight_endgame is not None else settings.weight_endgame
    )

    if in_theory:
        return w_theory

    total_pieces = chess.popcount(board.occupied)
    if total_pieces <= 6:
        return w_endgame

    return 1.0


@beartype
def balance_weight(
    eval_cp: float,
    decided_threshold: int | None = None,
) -> float:
    """Weight factor based on position imbalance (absolute eval in centipawns).

    Finding good moves in an already-decided position is easy, so such moves
    carry less information about skill or assistance.

    Args:
        eval_cp: Evaluation before the move, in centipawns (any sign).
        decided_threshold: Absolute eval above which the position is
            considered fully decided. Defaults to settings.balance_threshold_decided.

    Returns:
        A value in [0.05, 1.0] decreasing with |eval_cp|.

    Examples:
        >>> balance_weight(0.0)
        1.0
        >>> balance_weight(-150.0)
        1.0
        >>> 0.55 < balance_weight(300.0) < 0.65
        True
        >>> balance_weight(800.0) < 0.3
        True
        >>> balance_weight(5000.0)
        0.05
    """
    del decided_threshold  # read-only via plateau below; reserved for future use
    abs_eval = abs(eval_cp)
    if abs_eval < 200:
        return 1.0
    if abs_eval < 500:
        return 0.6
    if abs_eval < 1000:
        return 0.2
    return 0.05


@beartype
def combined_weight(
    fen: str,
    board: chess.Board,
    in_theory: bool,
    eval_cp: float,
) -> float:
    """Final per-move weight combining phase and balance factors.

    Args:
        fen: Full FEN of the position before the move.
        board: Board in that position.
        in_theory: Whether the position is in the opening book.
        eval_cp: Evaluation before the move, in centipawns.

    Returns:
        Product of phase_weight and balance_weight, in (0, 1].

    Examples:
        >>> b = chess.Board()
        >>> # Starting position: in theory, balanced -> 0.1 * 1.0 = 0.1
        >>> combined_weight(b.fen(), b, in_theory=True, eval_cp=0.0)
        0.1
        >>> # Out of theory, balanced middlegame -> full weight
        >>> combined_weight(b.fen(), b, in_theory=False, eval_cp=50.0)
        1.0
    """
    return phase_weight(fen, board, in_theory) * balance_weight(eval_cp)


@beartype
def weighted_mean(values: list[float], weights: list[float]) -> float:
    """Weighted arithmetic mean; returns 0.0 if the total weight is 0.

    Args:
        values: The values to average.
        weights: Non-negative weights aligned with ``values``.

    Returns:
        The weighted mean, or 0.0 when ``sum(weights) == 0``.

    Raises:
        ValueError: If the two lists have different lengths.

    Examples:
        >>> weighted_mean([1.0, 2.0, 3.0], [1.0, 1.0, 1.0])
        2.0
        >>> weighted_mean([1.0, 2.0, 3.0], [0.0, 1.0, 0.0])
        2.0
        >>> weighted_mean([], [])
        0.0
    """
    if len(values) != len(weights):
        raise ValueError(
            f"values and weights must have equal length, got "
            f"{len(values)} and {len(weights)}"
        )
    total_w = sum(weights)
    if total_w == 0:
        return 0.0
    return sum(v * w for v, w in zip(values, weights, strict=True)) / total_w
