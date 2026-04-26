"""Shared fixtures for the test suite."""

from __future__ import annotations

import chess
import pytest

from chess_cheat_detector.analysis.engine_analyzer import GameAnalysis, MoveAnalysis


@pytest.fixture
def sample_pgn_multi() -> str:
    """Two-game PGN used to test the splitter."""
    return (
        '[Event "A"]\n[White "alice"]\n[Black "bob"]\n[Result "1-0"]\n\n'
        "1. e4 e5 2. Nf3 1-0\n\n"
        '[Event "B"]\n[White "bob"]\n[Black "alice"]\n[Result "0-1"]\n\n'
        "1. d4 d5 0-1\n"
    )


@pytest.fixture
def sample_pgn_single() -> str:
    """Single-game PGN used to test parsing and analysis."""
    return (
        '[Event "Rated blitz game"]\n'
        '[Site "https://lichess.org/abc123XY"]\n'
        '[White "alice"]\n'
        '[Black "bob"]\n'
        '[WhiteElo "1800"]\n'
        '[BlackElo "1820"]\n'
        '[Result "1-0"]\n\n'
        "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 5. O-O 1-0\n"
    )


def _make_move(
    ply: int,
    color: chess.Color,
    accuracy: float,
    is_best: bool = False,
    is_top3: bool = False,
    is_critical: bool = False,
    time_spent: float | None = None,
    complexity: float = 0.0,
) -> MoveAnalysis:
    """Helper to build MoveAnalysis instances in tests."""
    return MoveAnalysis(
        ply=ply,
        color=color,
        san="e4",
        played_cp=0.0,
        best_cp=0.0,
        cp_loss=0.0,
        accuracy=accuracy,
        is_best=is_best,
        is_top3=is_top3,
        is_critical=is_critical,
        time_spent=time_spent,
        complexity=complexity,
    )


@pytest.fixture
def make_move():
    """Factory fixture for MoveAnalysis."""
    return _make_move


@pytest.fixture
def normal_game(make_move) -> GameAnalysis:
    """A GameAnalysis with ~80% accuracy, no suspicious pattern."""
    moves = []
    for i in range(40):
        color = chess.WHITE if i % 2 == 0 else chess.BLACK
        # alice (white) plays ~80% with some variance
        acc = 82.0 if color == chess.WHITE else 75.0
        moves.append(make_move(i, color, acc, is_critical=(i % 7 == 0)))
    return GameAnalysis(
        game_id="abc",
        target_color=chess.WHITE,
        target_elo=1800,
        opponent="bob",
        opponent_elo=1820,
        result="1-0",
        moves=moves,
    )


@pytest.fixture
def suspicious_game(make_move) -> GameAnalysis:
    """A GameAnalysis where critical moves are mysteriously better than normal."""
    moves = []
    for i in range(40):
        color = chess.WHITE if i % 2 == 0 else chess.BLACK
        if color == chess.WHITE:
            # Normal moves: 75%, critical moves: 98% (inverted from human pattern)
            is_crit = i % 5 == 0
            acc = 98.0 if is_crit else 75.0
            moves.append(
                make_move(i, color, acc, is_critical=is_crit, is_best=is_crit)
            )
        else:
            moves.append(make_move(i, color, 75.0))
    return GameAnalysis(
        game_id="sus",
        target_color=chess.WHITE,
        target_elo=1400,
        opponent="bob",
        opponent_elo=1400,
        result="1-0",
        moves=moves,
    )
