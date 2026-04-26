"""Command-line interface for chess_cheat_detector.

Entry point wired through pyproject.toml's [project.scripts] to the package's
__main__ module. Parses arguments, fetches data from Lichess (or a local PGN
file), runs the Stockfish-backed analysis, and prints a human-readable report.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

from beartype import beartype

from chess_cheat_detector.bin.analysis_cache import AnalysisCache
from chess_cheat_detector.bin.engine_analyzer import EngineAnalyzer, GameAnalysis
from chess_cheat_detector.bin.leela_analyzer import LeelaAnalyzer
from chess_cheat_detector.bin.lichess_client import LichessClient
from chess_cheat_detector.bin.maia_analyzer import MaiaAnalyzer
from chess_cheat_detector.bin.opening_book import OpeningBook
from chess_cheat_detector.bin.pgn_loader import load_pgn_file
from chess_cheat_detector.bin.suspicion_gauge import SuspicionReport, build_report
from chess_cheat_detector.config import settings
from chess_cheat_detector.utils import get_package_dir


# -- Presentation helpers ----------------------------------------------------


@beartype
def _color(s: str, code: str) -> str:
    """Wrap a string with ANSI color codes when stdout is a TTY.

    Args:
        s: Text to colorize.
        code: ANSI color code (e.g. "31;1" for bold red).

    Returns:
        The text, colorized if stdout is a TTY, unchanged otherwise.
    """
    if not sys.stdout.isatty():
        return s
    return f"\033[{code}m{s}\033[0m"


@beartype
def _gauge_bar(value: float, width: int = 40) -> str:
    """Render a colored progress-bar for a [0, 100] value.

    Args:
        value: Percentage in [0, 100].
        width: Total width of the bar in characters.

    Returns:
        String like "[████░░░░] 42.3%" with color depending on the range.
    """
    filled = int(round(width * value / 100))
    bar = "█" * filled + "░" * (width - filled)
    if value < 30:
        col = "32"
    elif value < 50:
        col = "33"
    elif value < 70:
        col = "33;1"
    else:
        col = "31;1"
    return _color(f"[{bar}] {value:.1f}%", col)


@beartype
def render_report(report: SuspicionReport) -> str:
    """Build the full text rendering of a suspicion report.

    Args:
        report: Report produced by build_report.

    Returns:
        Multi-line string ready to print to the terminal.
    """
    lines: list[str] = []
    lines.append("")
    lines.append(_color("═" * 70, "36"))
    lines.append(_color(f" Rapport de suspicion - {report.target}", "36;1"))
    lines.append(_color("═" * 70, "36"))
    lines.append(f" Parties analysées : {report.n_games}")
    lines.append(f" Coups analysés    : {report.n_moves_analyzed}")
    lines.append("")

    lines.append(" Signaux individuels :")
    for s in report.signals:
        bar = _gauge_bar(s.subscore * 100, width=25)
        lines.append(f"  • {s.name:25s} {bar}")
        lines.append(f"    └ {s.explanation}")
    lines.append("")

    lines.append(" " + _color("─" * 68, "36"))
    gauge = report.gauge()
    lines.append(f"  {_color('JAUGE DE SUSPICION', '1')} : {_gauge_bar(gauge)}")
    lines.append(f"  {_color('Verdict', '1')} : {report.verdict()}")
    lines.append(" " + _color("─" * 68, "36"))

    if report.notes:
        lines.append("")
        lines.append(" Notes :")
        for n in report.notes:
            lines.append(f"  - {n}")

    lines.append("")
    lines.append(
        _color(
            " Rappel : cet outil produit un indicateur, pas une preuve. "
            "Les plateformes\n disposent de systèmes anti-triche plus complets. "
            "En cas de doute sérieux,\n utilisez le bouton 'Report' sur Lichess.",
            "90",
        )
    )
    lines.append("")
    return "\n".join(lines)


@beartype
def render_report_md(report: SuspicionReport) -> str:
    """Build a markdown rendering of a suspicion report (no ANSI codes).

    Args:
        report: Report produced by build_report.

    Returns:
        Multi-line markdown string suitable for saving to a .md file.
    """
    gauge = report.gauge()
    lines: list[str] = []
    lines.append(f"# Rapport de suspicion — {report.target}")
    lines.append("")
    lines.append(f"- **Parties analysées** : {report.n_games}")
    lines.append(f"- **Coups analysés** : {report.n_moves_analyzed}")
    lines.append("")
    lines.append("## Signaux individuels")
    lines.append("")
    lines.append("| Signal | Score | Explication |")
    lines.append("|--------|------:|-------------|")
    for s in report.signals:
        lines.append(
            f"| {s.name} | {s.subscore * 100:.1f}% | {s.explanation} |"
        )
    lines.append("")
    lines.append("## Résultat")
    lines.append("")
    lines.append(f"**Jauge de suspicion** : {gauge:.1f} / 100")
    lines.append("")
    lines.append(f"**Verdict** : {report.verdict()}")
    if report.notes:
        lines.append("")
        lines.append("## Notes")
        lines.append("")
        for n in report.notes:
            lines.append(f"- {n}")
    lines.append("")
    lines.append(
        "> Rappel : cet outil produit un indicateur, pas une preuve. "
        "Les plateformes disposent de systèmes anti-triche plus complets. "
        "En cas de doute sérieux, utilisez le bouton « Report » sur Lichess."
    )
    lines.append("")
    return "\n".join(lines)


@beartype
def save_report_md(report: SuspicionReport, game_id: str | None) -> Path:
    """Save a markdown report to data/reports/ and return the path.

    Args:
        report: Report to serialize.
        game_id: Optional game ID used to name the file.

    Returns:
        Path of the written file.
    """
    reports_dir = get_package_dir("data") / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = f"_{game_id}" if game_id else ""
    filename = f"{report.target}{suffix}_{timestamp}.md"
    path = reports_dir / filename
    path.write_text(render_report_md(report), encoding="utf-8")
    return path


# -- Argument parsing --------------------------------------------------------


@beartype
def build_parser() -> argparse.ArgumentParser:
    """Construct the argparse parser for the CLI.

    Returns:
        Configured ArgumentParser ready to parse sys.argv.
    """
    p = argparse.ArgumentParser(
        prog="chess_cheat_detector",
        description="Jauge de suspicion de triche aux échecs (Lichess).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Exemples :\n"
            "  chess_cheat_detector alice --max-games 20 --perf blitz\n"
            "  chess_cheat_detector --game-id abc123XY --target alice\n"
            "  chess_cheat_detector --pgn game.pgn --target alice\n"
        ),
    )
    p.add_argument("username", nargs="?", help="Pseudo Lichess à analyser")
    p.add_argument("--game-id", help="Analyser une partie unique par son ID Lichess")
    p.add_argument("--pgn", type=Path, help="Analyser un fichier PGN local")
    p.add_argument(
        "--target",
        help="Pseudo cible (obligatoire avec --pgn ou --game-id sans username)",
    )
    p.add_argument(
        "--max-games",
        type=int,
        default=10,
        help="Nombre de parties à analyser (défaut: 10)",
    )
    p.add_argument(
        "--perf",
        default="blitz",
        choices=["bullet", "blitz", "rapid", "classical"],
        help="Variante à analyser (défaut: blitz)",
    )
    p.add_argument(
        "--depth",
        type=int,
        default=None,
        help=f"Profondeur Stockfish (défaut depuis .env: {settings.stockfish_depth})",
    )
    p.add_argument(
        "--stockfish",
        help="Chemin vers l'exécutable Stockfish (sinon STOCKFISH_PATH ou PATH)",
    )
    p.add_argument(
        "--no-book",
        action="store_true",
        help="Désactive la détection d'ouverture via l'Opening Explorer Lichess",
    )
    p.add_argument(
        "--no-maia",
        action="store_true",
        help="Désactive l'analyse Maia (human-likelihood)",
    )
    p.add_argument(
        "--no-leela",
        action="store_true",
        help="Désactive l'analyse Leela (signal Stockfish-only)",
    )
    p.add_argument(
        "--no-cache",
        action="store_true",
        help="Désactive le cache des analyses par game_id",
    )
    p.add_argument(
        "--token",
        help="Token Lichess (sinon LICHESS_TOKEN du .env)",
    )
    return p


# -- Orchestration -----------------------------------------------------------


@beartype
def _fetch_games(
    client: LichessClient,
    target: str,
    args: argparse.Namespace,
    logger: logging.Logger,
) -> list[str]:
    """Fetch PGN strings according to the CLI arguments.

    Args:
        client: Initialized Lichess client.
        target: Username expected to be present in the games.
        args: Parsed CLI arguments.
        logger: Logger for progress messages.

    Returns:
        A list of PGN strings.
    """
    if args.pgn is not None:
        logger.info("Chargement du fichier PGN %s", args.pgn)
        return load_pgn_file(args.pgn)
    if args.game_id:
        logger.info("Téléchargement de la partie %s", args.game_id)
        return [client.export_game(args.game_id)]
    logger.info(
        "Téléchargement des %d dernières parties %s de %s",
        args.max_games,
        args.perf,
        target,
    )
    return list(
        client.export_games(
            target,
            max_games=args.max_games,
            perf_type=args.perf,
            rated=True,
        )
    )


@beartype
def _analyze_pgns(
    pgns: list[str],
    target: str,
    args: argparse.Namespace,
    logger: logging.Logger,
) -> list[GameAnalysis]:
    """Run the engine analysis over a list of PGN strings.

    Args:
        pgns: Raw PGN strings.
        target: Username whose moves will be scored.
        args: Parsed CLI arguments.
        logger: Logger for progress messages.

    Returns:
        List of successfully analyzed games (target not found games are skipped).
    """
    opening_book: OpeningBook | None = None
    if not args.no_book:
        logger.info("Chargement du cache d'ouverture...")
        opening_book = OpeningBook()

    maia: MaiaAnalyzer | None = None
    if not args.no_maia:
        logger.info("Initialisation de Maia2 (chargé à la 1ère utilisation)...")
        maia = MaiaAnalyzer()

    leela: LeelaAnalyzer | None = None
    if not args.no_leela:
        try:
            logger.info("Démarrage de lc0 (Leela)...")
            leela = LeelaAnalyzer()
        except RuntimeError as e:
            logger.warning(
                "Leela indisponible, le signal stockfish_only sera désactivé : %s",
                e,
            )

    cache_enabled = settings.cache_enabled and not args.no_cache
    cache = AnalysisCache(enabled=cache_enabled)
    if cache_enabled:
        logger.info("Cache d'analyses activé (%s)", cache.root)

    analyzed: list[GameAnalysis] = []
    try:
        with EngineAnalyzer(
            stockfish_path=args.stockfish,
            depth=args.depth,
            opening_book=opening_book,
            maia=maia,
            leela=leela,
            cache=cache,
        ) as analyzer:
            for i, pgn in enumerate(pgns, 1):
                logger.info("Analyse partie %d/%d", i, len(pgns))
                try:
                    g = analyzer.analyze_game(pgn, target)
                except Exception as e:  # noqa: BLE001 - we want to keep going
                    logger.warning("Erreur sur la partie %d: %s", i, e)
                    continue
                if g is None:
                    logger.info("  partie ignorée (%s pas dans les joueurs)", target)
                    continue
                analyzed.append(g)
                logger.info(
                    "  %d coups pour %s, accuracy pondérée %.1f%%",
                    len(g.target_moves),
                    target,
                    g.global_accuracy(),
                )
    finally:
        if leela is not None:
            leela.close()

    if opening_book is not None:
        try:
            opening_book.save_cache()
        except OSError as e:
            logger.warning("Échec de la sauvegarde du cache d'ouverture: %s", e)

    return analyzed


@beartype
def run(args: argparse.Namespace, logger: logging.Logger) -> int:
    """Execute the CLI logic with parsed arguments.

    Args:
        args: Parsed CLI arguments.
        logger: Configured logger.

    Returns:
        Exit code (0 on success, 1 on error).
    """
    target = args.target or args.username
    if not target:
        logger.error(
            "Spécifiez un pseudo ou --target avec --pgn / --game-id. "
            "Utilisez --help pour l'aide."
        )
        return 1

    client = LichessClient(token=args.token)

    logger.info("Récupération du profil '%s'", target)
    try:
        user = client.get_user(target)
    except Exception as e:  # noqa: BLE001
        logger.error("Impossible de récupérer le profil: %s", e)
        return 1

    rating_history: list[dict[str, object]] = []
    try:
        rating_history = client.get_rating_history(target)
    except Exception as e:  # noqa: BLE001
        logger.warning("Historique de rating indisponible: %s", e)

    pgns = _fetch_games(client, target, args, logger)
    if not pgns:
        logger.error("Aucune partie trouvée.")
        return 1
    logger.info("%d partie(s) chargée(s)", len(pgns))

    games = _analyze_pgns(pgns, target, args, logger)
    if not games:
        logger.error("Aucune partie exploitable.")
        return 1

    report = build_report(
        target=target,
        games=games,
        user=user,
        rating_history=rating_history,
        perf=args.perf,
        window=settings.intra_game_window,
    )
    print(render_report(report))
    md_path = save_report_md(report, game_id=args.game_id or None)
    logger.info("Rapport sauvegardé : %s", md_path)
    return 0
