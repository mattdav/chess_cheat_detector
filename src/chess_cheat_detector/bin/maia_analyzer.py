"""Maia2 human-likelihood analyzer.

Maia2 is a neural model trained to predict moves that a human player of a
given Elo rating would play. It returns a probability distribution over all
legal moves in a position, conditioned on the active player's Elo.

Here we use it as a *cheat-detection signal*: if a supposedly 1500-rated
player repeatedly plays moves that Maia-1500 assigns very low probability
(e.g. < 5%), while a more natural move was available, that's evidence they
aren't making the choices a 1500 actually makes.

We match caissAI's convention of calling Maia with ``elo_self = player_elo +
offset`` (default offset = 200). This compensates for the fact that Maia
tends to underestimate the Elo of real players a bit.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from beartype import beartype

from chess_cheat_detector.config import settings


@beartype
@dataclass
class MaiaPrediction:
    """Prediction of Maia for a single played move.

    Attributes:
        played_prob: Probability Maia assigned to the move actually played.
        top_move: UCI string of Maia's most likely move (its own top choice).
        top_prob: Probability of Maia's top move.
        is_unlikely: True when played_prob is below the configured threshold
            and Maia had a clearly preferred alternative.
    """

    played_prob: float
    top_move: str
    top_prob: float
    is_unlikely: bool


@beartype
class MaiaAnalyzer:
    """Thin wrapper around maia2.inference for move-probability queries.

    The underlying model is loaded lazily on first use to keep import time
    low. The 'prepared' object that ``inference_each`` requires is built
    once and reused across calls.

    Attributes:
        elo_offset: Added to the active player's Elo when querying Maia.
        unlikely_threshold: Probability below which a played move is flagged.
        model_type: Maia2 model flavour ("rapid", "blitz", ...).
        device: "cpu" or "gpu".
    """

    def __init__(
        self,
        elo_offset: int | None = None,
        unlikely_threshold: float | None = None,
        model_type: str | None = None,
        device: str | None = None,
    ) -> None:
        """Store configuration; do not load the model yet.

        Args:
            elo_offset: Override for settings.maia_elo_offset.
            unlikely_threshold: Override for settings.maia_unlikely_threshold.
            model_type: Override for settings.maia_model_type.
            device: Override for settings.maia_device.
        """
        self.elo_offset: int = (
            elo_offset if elo_offset is not None else settings.maia_elo_offset
        )
        self.unlikely_threshold: float = (
            unlikely_threshold
            if unlikely_threshold is not None
            else settings.maia_unlikely_threshold
        )
        self.model_type: str = (
            model_type if model_type is not None else settings.maia_model_type
        )
        self.device: str = device if device is not None else settings.maia_device
        self._model: Any = None
        self._prepared: Any = None

    def _ensure_loaded(self) -> None:
        """Load the Maia2 model and prepare inference structures on first use.

        Raises:
            RuntimeError: If the maia2 package is not installed.
        """
        if self._model is not None:
            return
        try:
            from maia2 import inference, model
        except ImportError as e:
            raise RuntimeError(
                "maia2 n'est pas install\u00e9. Ex\u00e9cutez : uv add maia2"
            ) from e
        self._model = model.from_pretrained(
            type=self.model_type, device=self.device
        )
        self._prepared = inference.prepare()

    def predict(
        self,
        fen: str,
        played_uci: str,
        player_elo: int,
        opponent_elo: int,
    ) -> MaiaPrediction | None:
        """Query Maia for the played move's probability and top alternative.

        Args:
            fen: Full FEN of the position before the move.
            played_uci: UCI string of the move actually played.
            player_elo: Elo of the active player (before offset).
            opponent_elo: Elo of the opponent (before offset).

        Returns:
            A MaiaPrediction, or None if Maia failed to score the position.
        """
        self._ensure_loaded()

        try:
            from maia2 import inference
        except ImportError:
            return None

        try:
            result = inference.inference_each(
                self._model,
                self._prepared,
                fen,
                player_elo + self.elo_offset,
                opponent_elo + self.elo_offset,
            )
        except Exception:  # noqa: BLE001 - external lib, unknown exceptions
            return None

        # inference_each returns (move_probs: dict[str, float], win_prob: float)
        if not isinstance(result, tuple) or len(result) < 1:
            return None
        move_probs = cast(dict[str, float], result[0])
        if not move_probs:
            return None

        played_prob = float(move_probs.get(played_uci, 0.0))
        top_move, top_prob_raw = max(move_probs.items(), key=lambda kv: kv[1])
        top_prob = float(top_prob_raw)

        # Mark as unlikely only when the played move is below threshold *and*
        # a clearly preferred move existed (avoids flagging positions with no
        # obvious choice, e.g. many near-equiprobable candidates).
        is_unlikely = (
            played_prob < self.unlikely_threshold
            and top_prob > 3 * self.unlikely_threshold
        )

        return MaiaPrediction(
            played_prob=played_prob,
            top_move=top_move,
            top_prob=top_prob,
            is_unlikely=is_unlikely,
        )
