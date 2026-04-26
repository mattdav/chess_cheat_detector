"""Application modules: all Python code of the project lives here.

Business logic, algorithms, domain dataclasses, I/O adapters (API clients,
file loaders), and CLI entry points are all defined in this package.

The sibling `data/` folder is a resources directory (PGN files, generated
reports, caches, etc.) and contains no Python code.
"""

from chess_cheat_detector.bin.analysis_cache import (
    AnalysisCache,
    CacheKey,
    compute_params_hash,
)
from chess_cheat_detector.bin.cli import build_parser, render_report, run
from chess_cheat_detector.bin.engine_analyzer import (
    EngineAnalyzer,
    GameAnalysis,
    MoveAnalysis,
)
from chess_cheat_detector.bin.leela_analyzer import LeelaAnalyzer, LeelaVerdict
from chess_cheat_detector.bin.lichess_client import LichessClient
from chess_cheat_detector.bin.maia_analyzer import MaiaAnalyzer, MaiaPrediction
from chess_cheat_detector.bin.metrics import (
    cp_to_winrate,
    move_accuracy,
    score_to_cp,
)
from chess_cheat_detector.bin.move_weighting import (
    balance_weight,
    combined_weight,
    phase_weight,
    weighted_mean,
)
from chess_cheat_detector.bin.opening_book import OpeningBook
from chess_cheat_detector.bin.pgn_loader import load_pgn_file, split_multigame_pgn
from chess_cheat_detector.bin.suspicion_gauge import (
    SignalScore,
    SuspicionReport,
    build_report,
    compute_account_profile_signal,
    compute_accuracy_signal,
    compute_critical_accuracy_signal,
    compute_intra_game_variance_signal,
    compute_maia_unlikeliness_signal,
    compute_rating_progression_signal,
    compute_stockfish_only_signal,
    compute_time_regularity_signal,
)

__all__ = [
    "AnalysisCache",
    "CacheKey",
    "EngineAnalyzer",
    "GameAnalysis",
    "LeelaAnalyzer",
    "LeelaVerdict",
    "LichessClient",
    "MaiaAnalyzer",
    "MaiaPrediction",
    "MoveAnalysis",
    "OpeningBook",
    "SignalScore",
    "SuspicionReport",
    "balance_weight",
    "build_parser",
    "build_report",
    "combined_weight",
    "compute_account_profile_signal",
    "compute_accuracy_signal",
    "compute_critical_accuracy_signal",
    "compute_intra_game_variance_signal",
    "compute_maia_unlikeliness_signal",
    "compute_params_hash",
    "compute_rating_progression_signal",
    "compute_stockfish_only_signal",
    "compute_time_regularity_signal",
    "cp_to_winrate",
    "load_pgn_file",
    "move_accuracy",
    "phase_weight",
    "render_report",
    "run",
    "score_to_cp",
    "split_multigame_pgn",
    "weighted_mean",
]
