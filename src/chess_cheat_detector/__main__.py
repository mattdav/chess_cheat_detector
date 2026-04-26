"""Main entry point for chess_cheat_detector."""

from chess_cheat_detector.bin.cli import build_parser, run
from chess_cheat_detector.config import settings
from chess_cheat_detector.log import get_logger
from chess_cheat_detector.utils import get_package_dir


def main() -> None:
    """Parse arguments, configure logging, and run the analysis CLI."""
    log_path = get_package_dir("log")

    logger = get_logger(
        name="chess_cheat_detector",
        log_level=settings.log_level,
        log_file=log_path / "app.log",
    )

    logger.info("Starting chess_cheat_detector (env=%s)", settings.app_env)

    parser = build_parser()
    args = parser.parse_args()

    exit_code = run(args, logger)
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
