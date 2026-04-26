"""Suspicion gauge: aggregate multiple signals into a single [0, 100] score.

Each signal is mapped to a sub-score in [0, 1] via a calibrated sigmoid, then
combined via a weighted mean. Thresholds and weights are intentionally
conservative defaults and should be recalibrated on your own labelled data.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import cast

from beartype import beartype

from chess_cheat_detector.bin.engine_analyzer import GameAnalysis


@beartype
def _sigmoid(x: float, center: float, steepness: float = 1.0) -> float:
    """Logistic function mapping to [0, 1].

    Args:
        x: Input value.
        center: x value where output is 0.5.
        steepness: Slope multiplier; higher = sharper transition.

    Returns:
        Sigmoid output in (0, 1), saturating at the extremes.

    Examples:
        >>> round(_sigmoid(0.0, 0.0), 2)
        0.5
        >>> _sigmoid(10.0, 0.0) > 0.99
        True
        >>> _sigmoid(-10.0, 0.0) < 0.01
        True
    """
    try:
        return 1.0 / (1.0 + math.exp(-steepness * (x - center)))
    except OverflowError:
        return 0.0 if x < center else 1.0


@beartype
@dataclass
class SignalScore:
    """One individual suspicion signal contributing to the final gauge.

    Attributes:
        name: Signal identifier (e.g. 'accuracy_globale').
        value: Raw measured value (accuracy, correlation, etc.).
        subscore: Normalized contribution in [0, 1].
        weight: Weight applied when averaging into the final gauge.
        explanation: Human-readable explanation with the measured numbers.
    """

    name: str
    value: float
    subscore: float
    weight: float
    explanation: str = ""


@beartype
@dataclass
class SuspicionReport:
    """Final aggregated report for a single target user.

    Attributes:
        target: Username analyzed.
        n_games: Number of games actually analyzed.
        n_moves_analyzed: Total target moves analyzed across all games.
        signals: Individual signal scores.
        notes: Contextual notes that moderate the interpretation.
    """

    target: str
    n_games: int
    n_moves_analyzed: int
    signals: list[SignalScore] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def gauge(self) -> float:
        """Return the final suspicion gauge in [0, 100].

        Returns:
            Weighted mean of sub-scores mapped to [0, 100], rounded to 1 decimal.
        """
        total_w = sum(s.weight for s in self.signals)
        if total_w == 0:
            return 0.0
        weighted = sum(s.subscore * s.weight for s in self.signals) / total_w
        return round(100.0 * weighted, 1)

    def verdict(self) -> str:
        """Return a short textual verdict matching the gauge value.

        Returns:
            One of four fixed verdict strings.
        """
        g = self.gauge()
        if g < 30:
            return "Rien de suspect"
        if g < 50:
            return "Quelques signaux - probablement du bruit"
        if g < 70:
            return "Plusieurs indicateurs concordants - à surveiller"
        return "Signaux forts - envisager un report à Lichess"


# ---------- Individual signals ----------------------------------------------


@beartype
def compute_accuracy_signal(
    games: list[GameAnalysis], target_elo: int | None
) -> SignalScore:
    """Global mean accuracy vs expected accuracy for the user's Elo.

    The expected accuracy is a rough linear approximation from public Lichess
    benchmarks (70-75% at 1200 Elo, up to ~92% for top titled players).

    Args:
        games: Analyzed games.
        target_elo: User's Elo in the relevant variant, or None.

    Returns:
        SignalScore with name 'accuracy_globale'.
    """
    all_moves = [m for g in games for m in g.target_moves]
    if not all_moves:
        return SignalScore("accuracy_globale", 0.0, 0.0, 0.0, "Pas assez de coups")

    avg_acc = statistics.mean(m.accuracy for m in all_moves)
    elo = target_elo if target_elo is not None else 1500
    expected = min(60.0 + 0.015 * max(0, elo - 800), 92.0)
    excess = avg_acc - expected
    subscore = _sigmoid(excess, center=8.0, steepness=0.25)

    return SignalScore(
        name="accuracy_globale",
        value=avg_acc,
        subscore=subscore,
        weight=0.7,
        explanation=(
            f"{avg_acc:.1f}% (attendu ~{expected:.0f}% pour Elo {elo}), "
            f"écart {excess:+.1f}"
        ),
    )


@beartype
def compute_critical_accuracy_signal(games: list[GameAnalysis]) -> SignalScore:
    """Accuracy on critical positions vs normal positions.

    A human under pressure typically drops 3-8 points of accuracy on critical
    positions. A small drop, zero drop, or positive delta (better on critical!)
    is abnormal and is the strongest single signal of assisted play.

    Args:
        games: Analyzed games.

    Returns:
        SignalScore with name 'accuracy_moments_cles'.
    """
    critical_accs: list[float] = []
    normal_accs: list[float] = []
    for g in games:
        for m in g.target_moves:
            if m.is_critical:
                critical_accs.append(m.accuracy)
            else:
                normal_accs.append(m.accuracy)

    if len(critical_accs) < 5 or len(normal_accs) < 5:
        return SignalScore(
            "accuracy_moments_cles",
            0.0,
            0.0,
            0.0,
            "Pas assez de moments critiques identifiés",
        )

    crit_mean = statistics.mean(critical_accs)
    norm_mean = statistics.mean(normal_accs)
    diff = crit_mean - norm_mean
    subscore = _sigmoid(diff, center=-2.0, steepness=0.3)

    return SignalScore(
        name="accuracy_moments_cles",
        value=diff,
        subscore=subscore,
        weight=1.2,
        explanation=(
            f"moments clés: {crit_mean:.1f}% vs reste: {norm_mean:.1f}% "
            f"(écart {diff:+.1f}, attendu négatif)"
        ),
    )


@beartype
def compute_intra_game_variance_signal(
    games: list[GameAnalysis], window: int = 10
) -> SignalScore:
    """Average variance of accuracy across sliding windows within games.

    High variance can indicate sporadic engine assistance on select moves,
    but also natural fatigue, zeitnot, or uneven play. Interpret alongside
    the critical-accuracy signal.

    Args:
        games: Analyzed games.
        window: Sliding window size in target moves.

    Returns:
        SignalScore with name 'variation_intra_partie'.
    """
    variances = [v for g in games if (v := g.intra_game_variance(window=window)) > 0]
    if not variances:
        return SignalScore("variation_intra_partie", 0.0, 0.0, 0.0, "n/a")

    avg_var = statistics.mean(variances)
    subscore = _sigmoid(avg_var, center=18.0, steepness=0.2)

    return SignalScore(
        name="variation_intra_partie",
        value=avg_var,
        subscore=subscore,
        weight=1.0,
        explanation=f"écart-type moyen {avg_var:.1f} par fenêtre de {window} coups",
    )


@beartype
def compute_time_regularity_signal(games: list[GameAnalysis]) -> SignalScore:
    """Pearson correlation between position complexity and time spent.

    Humans ponder complex positions longer; a pure engine responds in roughly
    constant time, giving a near-zero correlation.

    Args:
        games: Analyzed games.

    Returns:
        SignalScore with name 'regularite_temps'.
    """
    pairs: list[tuple[float, float]] = []
    for g in games:
        for m in g.target_moves:
            if m.time_spent is not None and m.time_spent > 0:
                pairs.append((m.complexity, m.time_spent))

    if len(pairs) < 20:
        return SignalScore(
            "regularite_temps",
            0.0,
            0.0,
            0.0,
            "pas assez de coups avec données de temps",
        )

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mean_x, mean_y = statistics.mean(xs), statistics.mean(ys)
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=False))
    den_x = math.sqrt(sum((x - mean_x) ** 2 for x in xs))
    den_y = math.sqrt(sum((y - mean_y) ** 2 for y in ys))
    corr = num / (den_x * den_y) if den_x > 0 and den_y > 0 else 0.0

    # Expected correlation in humans: 0.15 to 0.4. Near-zero or negative = suspect.
    subscore = _sigmoid(-corr, center=-0.1, steepness=5.0)

    return SignalScore(
        name="regularite_temps",
        value=corr,
        subscore=subscore,
        weight=0.9,
        explanation=f"corrélation complexité/temps = {corr:+.2f} (attendu > 0.15)",
    )


@beartype
def compute_rating_progression_signal(
    rating_history: list[dict[str, object]], perf: str = "blitz"
) -> SignalScore:
    """Largest rating jump within any 30-day window in the variant history.

    Args:
        rating_history: Lichess rating history response.
        perf: Variant name (case-insensitive) to pick from the history.

    Returns:
        SignalScore with name 'progression_elo'.
    """
    target_points: list[list[int]] | None = None
    for entry in rating_history:
        name = cast(str, entry.get("name", ""))
        if name.lower() == perf.lower():
            target_points = cast(list[list[int]], entry.get("points", []))
            break

    if not target_points or len(target_points) < 5:
        return SignalScore(
            "progression_elo", 0.0, 0.0, 0.0, f"historique {perf} insuffisant"
        )

    points: list[tuple[datetime, int]] = []
    for entry_row in target_points:
        if len(entry_row) < 4:
            continue
        y, m, d, r = entry_row[0], entry_row[1], entry_row[2], entry_row[3]
        try:
            points.append((datetime(y, m + 1, d, tzinfo=timezone.utc), r))
        except ValueError:
            continue
    points.sort(key=lambda p: p[0])

    max_delta = 0
    for i, (d1, r1) in enumerate(points):
        for d2, r2 in points[i + 1 :]:
            if (d2 - d1).days > 30:
                break
            if r2 - r1 > max_delta:
                max_delta = r2 - r1

    subscore = _sigmoid(float(max_delta), center=300.0, steepness=0.02)

    return SignalScore(
        name="progression_elo",
        value=float(max_delta),
        subscore=subscore,
        weight=0.5,
        explanation=f"plus gros saut sur 30j : +{max_delta} points",
    )


@beartype
def compute_account_profile_signal(user: dict[str, object]) -> SignalScore:
    """Account age, game count, and terms-of-service flags.

    Args:
        user: Lichess user profile dict.

    Returns:
        SignalScore with name 'profil_compte'.
    """
    created_raw = user.get("createdAt", 0)
    created_at = float(cast(int, created_raw)) / 1000 if created_raw else 0.0
    now = datetime.now(timezone.utc).timestamp()
    age_days = max(1.0, (now - created_at) / 86400) if created_at else 1.0

    count = cast(dict[str, int], user.get("count", {}))
    rated = count.get("rated", 0)
    tos_violation = bool(user.get("tosViolation", False))
    closed = bool(user.get("disabled", False))

    young_score = (
        _sigmoid(30 - age_days, center=0.0, steepness=0.1) if age_days < 90 else 0.0
    )
    few_games_score = (
        _sigmoid(50 - rated, center=0.0, steepness=0.1) if rated < 200 else 0.0
    )
    subscore = min(1.0, max(young_score, few_games_score))
    if tos_violation:
        subscore = max(subscore, 0.95)

    parts = [f"compte créé il y a {int(age_days)}j", f"{rated} parties classées"]
    if tos_violation:
        parts.append("⚠ marqué TOS violation")
    if closed:
        parts.append("⚠ compte fermé")

    return SignalScore(
        name="profil_compte",
        value=age_days,
        subscore=subscore,
        weight=0.4,
        explanation=", ".join(parts),
    )


@beartype
def compute_maia_unlikeliness_signal(games: list[GameAnalysis]) -> SignalScore:
    """Weighted rate of Maia-improbable moves across games.

    A move is flagged when Maia (conditioned on the player's Elo) assigned it
    a very low probability while clearly preferring another move. A human
    player typically lands around 2-5% flagged moves; a player relying on an
    engine on selected moves climbs well above that, because Maia encodes
    style choices that engines routinely violate.

    Args:
        games: Analyzed games.

    Returns:
        SignalScore with name 'maia_unlikeliness'.
    """
    rates: list[float] = []
    weights: list[float] = []
    for g in games:
        rate = g.maia_unlikely_rate()
        if rate is None:
            continue
        # Weight each game's rate by how many weighted target moves it
        # actually contributed, to avoid small games distorting the average.
        scored_moves = [
            m for m in g.target_moves if m.maia_played_prob is not None
        ]
        game_weight = sum(m.weight for m in scored_moves)
        if game_weight > 0:
            rates.append(rate)
            weights.append(game_weight)

    if not rates:
        return SignalScore(
            "maia_unlikeliness",
            0.0,
            0.0,
            0.0,
            "Maia non disponible ou aucun coup scoré",
        )

    total_w = sum(weights)
    avg_rate = sum(r * w for r, w in zip(rates, weights, strict=True)) / total_w
    # Above ~8% of improbable moves on weighted positions is unusual for a
    # human player at their own level.
    subscore = _sigmoid(avg_rate, center=0.08, steepness=40.0)

    return SignalScore(
        name="maia_unlikeliness",
        value=avg_rate,
        subscore=subscore,
        weight=1.4,
        explanation=(
            f"{avg_rate * 100:.1f}% des coups pondérés sont improbables selon Maia "
            "(attendu < 5%)"
        ),
    )


@beartype
def compute_stockfish_only_signal(games: list[GameAnalysis]) -> SignalScore:
    """Weighted rate of moves that are Stockfish's top pick but not in Leela's top 3.

    On strategically complex positions, Stockfish (alpha-beta + handcrafted
    eval) and Leela (MCTS + neural network) often disagree on the best move.
    Cheating tools overwhelmingly rely on Stockfish, so a player who
    systematically lands on Stockfish-specific moves (not in Leela's top 3)
    on non-theoretical positions is producing a signature very few honest
    humans produce.

    Args:
        games: Analyzed games.

    Returns:
        SignalScore with name 'stockfish_only'.
    """
    rates: list[float] = []
    weights: list[float] = []
    for g in games:
        rate = g.stockfish_only_rate()
        if rate is None:
            continue
        scored_moves = [m for m in g.target_moves if m.leela_top_move is not None]
        game_weight = sum(m.weight for m in scored_moves)
        if game_weight > 0:
            rates.append(rate)
            weights.append(game_weight)

    if not rates:
        return SignalScore(
            "stockfish_only",
            0.0,
            0.0,
            0.0,
            "Leela non disponible ou aucune position analysée",
        )

    total_w = sum(weights)
    avg_rate = sum(r * w for r, w in zip(rates, weights, strict=True)) / total_w
    # Around 5-10% of moves are typically Stockfish-only on non-theory
    # positions for a strong engine disagreement; above ~15% on the target's
    # weighted moves is a strong signal.
    subscore = _sigmoid(avg_rate, center=0.15, steepness=25.0)

    return SignalScore(
        name="stockfish_only",
        value=avg_rate,
        subscore=subscore,
        weight=1.5,
        explanation=(
            f"{avg_rate * 100:.1f}% des coups pondérés sont top-Stockfish "
            "mais pas dans le top 3 Leela (attendu < 10%)"
        ),
    )


# ---------- Orchestrator ----------------------------------------------------


@beartype
def build_report(
    target: str,
    games: list[GameAnalysis],
    user: dict[str, object],
    rating_history: list[dict[str, object]],
    perf: str = "blitz",
    window: int = 10,
) -> SuspicionReport:
    """Compute every signal and assemble the final report.

    Args:
        target: Username analyzed (used as-is in the report).
        games: Analyzed games for the target.
        user: Lichess profile dict (from LichessClient.get_user).
        rating_history: Full rating history (from get_rating_history).
        perf: Variant used for Elo-based expectations and rating progression.
        window: Sliding window size for intra-game variance.

    Returns:
        A fully populated SuspicionReport.
    """
    report = SuspicionReport(
        target=target,
        n_games=len(games),
        n_moves_analyzed=sum(len(g.target_moves) for g in games),
    )

    target_elo: int | None = None
    perfs = cast(dict[str, dict[str, object]], user.get("perfs", {}))
    if perf in perfs:
        target_elo = cast(int | None, perfs[perf].get("rating"))

    report.signals.append(compute_accuracy_signal(games, target_elo))
    report.signals.append(compute_critical_accuracy_signal(games))
    report.signals.append(compute_intra_game_variance_signal(games, window=window))
    report.signals.append(compute_time_regularity_signal(games))
    report.signals.append(compute_maia_unlikeliness_signal(games))
    report.signals.append(compute_stockfish_only_signal(games))
    report.signals.append(compute_rating_progression_signal(rating_history, perf))
    report.signals.append(compute_account_profile_signal(user))

    if report.n_moves_analyzed < 50:
        report.notes.append(
            "⚠ Peu de coups analysés - les résultats ont une forte incertitude."
        )
    title = user.get("title")
    if title:
        report.notes.append(
            f"Le joueur a le titre {title} - les seuils d'accuracy normaux "
            "pour les titrés sont plus élevés."
        )

    return report
