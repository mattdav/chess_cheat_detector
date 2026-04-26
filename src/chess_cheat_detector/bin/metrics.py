"""Conversions between centipawn evaluations, win rates, and move accuracy.

All formulas are taken from the public Lichess accuracy specification.
Reference: https://lichess.org/page/accuracy
"""

import math

import chess
import chess.engine
from beartype import beartype


@beartype
def cp_to_winrate(cp: float) -> float:
    """Convert a centipawn evaluation to a win probability in [0, 1].

    Uses the calibrated sigmoid from the Lichess accuracy specification.
    The evaluation is clipped to [-1000, 1000] to keep the output stable
    in near-mate positions.

    Args:
        cp: Evaluation in centipawns from the point of view of the player.

    Returns:
        Win probability in [0, 1].

    Examples:
        >>> round(cp_to_winrate(0), 3)
        0.5
        >>> cp_to_winrate(500) > 0.85
        True
        >>> cp_to_winrate(-500) < 0.15
        True
    """
    clipped = max(min(cp, 1000.0), -1000.0)
    return 0.5 + 0.5 * (2.0 / (1.0 + math.exp(-0.00368208 * clipped)) - 1.0)


@beartype
def score_to_cp(score: chess.engine.PovScore, pov_color: chess.Color) -> float:
    """Convert a python-chess PovScore to centipawns from a given POV.

    Mates are represented as +/- 10000 to keep downstream arithmetic stable.

    Args:
        score: PovScore returned by python-chess engine analysis.
        pov_color: Color from whose point of view the evaluation is expressed.

    Returns:
        Evaluation in centipawns, positive = good for pov_color.
    """
    pov = score.pov(pov_color)
    if pov.is_mate():
        mate = pov.mate()
        if mate is None:
            return 0.0
        return 10000.0 if mate > 0 else -10000.0
    return float(pov.score(mate_score=10000))


@beartype
def move_accuracy(winrate_before: float, winrate_after: float) -> float:
    """Compute the accuracy of a single move on the Lichess 0-100 scale.

    A move that does not decrease the player's win rate scores ~100.
    A move that collapses a winning position to a lost one scores near 0.

    Args:
        winrate_before: Win rate reachable with the best move, in [0, 1].
        winrate_after: Win rate after the move actually played, in [0, 1].

    Returns:
        Accuracy in [0, 100].

    Examples:
        >>> move_accuracy(0.7, 0.7)
        100.0
        >>> move_accuracy(0.7, 0.65) > 75
        True
        >>> move_accuracy(0.7, 0.3) < 20
        True
    """
    diff = max(0.0, winrate_before - winrate_after)
    acc = 103.1668 * math.exp(-0.04354 * (diff * 100)) - 3.1669
    return max(0.0, min(100.0, acc))
