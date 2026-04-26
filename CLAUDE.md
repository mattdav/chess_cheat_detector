# chess_cheat_detector

Jauge de suspicion de triche aux échecs sur Lichess. Analyse chaque partie
avec trois moteurs (Stockfish, Leela, Maia2), pondère chaque coup selon la
phase de jeu et l'équilibre de la position, puis agrège sept signaux
statistiques en un score [0, 100] avec verdict textuel.

## Structure
- Package principal : `src/chess_cheat_detector/`
- Tout le Python dans `bin/`. `data/` est un dossier de ressources
  (PGN d'entrée, caches persistants, rapports .md générés). Voir `CLAUDE.md`
  parent pour cette convention.

## Commandes
- `uv run inv lint` — ruff + mypy, doit passer à zéro
- `uv run chess_cheat_detector <pseudo> --max-games 5` — run
- `uv run chess_cheat_detector --game-id <id> --target <pseudo>` — une partie
- `uv run chess_cheat_detector --pgn <path> --target <pseudo>` — fichier local
- `uv run chess_cheat_detector --help` — aide CLI

Flags de désactivation utiles pendant le dev :
- `--no-maia` : coupe Maia (économise le chargement PyTorch)
- `--no-leela` : coupe lc0 (économise un moteur)
- `--no-book` : coupe l'Opening Explorer
- `--no-cache` : force la ré-analyse

## Architecture

Pipeline linéaire, tout dans `bin/` :

```
  lichess_client.py ─┐
  pgn_loader.py      ├──▶  engine_analyzer.py  ──▶  suspicion_gauge.py  ──▶  cli.py
                     │    │                         (agrégation signaux)     (rendu)
                     │    ├── opening_book.py (détection théorie)
                     │    ├── maia_analyzer.py (human-likelihood)
                     │    ├── leela_analyzer.py (désaccord Stockfish/Leela)
                     │    ├── move_weighting.py (pondération dynamique)
                     │    └── analysis_cache.py (cache pickle)
                     │
                     └── metrics.py (cp ↔ winrate ↔ accuracy)
```

### Modules `bin/`

Métier et orchestration :
- `metrics.py` — conversions centipawns ↔ winrate ↔ accuracy (formules Lichess)
- `move_weighting.py` — `phase_weight`, `balance_weight`, `combined_weight`.
  Chaque coup reçoit un poids dans (0, 1] ; toutes les statistiques en aval
  sont des moyennes pondérées
- `engine_analyzer.py` — `EngineAnalyzer` (pilote Stockfish + optionnels Maia/
  Leela/cache), dataclasses `MoveAnalysis` et `GameAnalysis`
- `suspicion_gauge.py` — 7 fonctions `compute_*_signal` + `build_report`
- `cli.py` — argparse + rendu coloré

I/O et adaptateurs externes :
- `lichess_client.py` — API Lichess (profil, historique, export PGN)
- `pgn_loader.py` — lecture PGN multi-parties
- `opening_book.py` — client Opening Explorer Lichess avec cache pickle
- `maia_analyzer.py` — wrapper sur `maia2.inference`
- `leela_analyzer.py` — wrapper UCI sur `lc0.exe`
- `analysis_cache.py` — cache pickle des `MoveAnalysis` par `game_id` + hash
  des paramètres

### Dossier `data/` (ressources)

- `data/opening_cache.pkl` — cache Opening Explorer (FEN → nombre de parties)
- `data/analyses/<game_id>__<hash>.pkl` — cache des `MoveAnalysis` par partie

Tout est ignoré par git (voir `.gitignore`).

### Pondération dynamique des coups

Chaque `MoveAnalysis.weight` vaut `phase_weight × balance_weight` :

| Condition | Facteur phase | Facteur balance | Exemple poids final |
|---|---|---|---|
| Position dans Opening Explorer (≥ 100 parties, ratings 1600-2200) | 0.1 | — | 0.1 |
| Finale ≤ 6 pièces | 0.3 | — | 0.3 |
| Position normale, |eval| < 200cp | 1.0 | 1.0 | **1.0** |
| Position normale, 200 ≤ |eval| < 500 | 1.0 | 0.6 | 0.6 |
| Position normale, 500 ≤ |eval| < 1000 | 1.0 | 0.2 | 0.2 |
| Position normale, |eval| ≥ 1000 | 1.0 | 0.05 | 0.05 |

Ça résout le problème des 1.h4 anti-théorie suivi de 10 coups d'engine
(maintenant détectés) et celui des bonnes suites forcées en finale gagnée
(maintenant quasi ignorées).

### Les 7 signaux (poids entre parenthèses)

| Signal | Poids | Description |
|---|---|---|
| `stockfish_only` | **1.5** | % pondéré de coups qui sont top 1 Stockfish mais pas dans le top 3 Leela. Signature très discriminante car les outils de triche utilisent Stockfish |
| `maia_unlikeliness` | **1.4** | % pondéré de coups que Maia2 (Elo + 200) juge improbables pour le niveau du joueur |
| `accuracy_moments_cles` | 1.2 | Écart d'accuracy entre positions critiques et normales. Un humain perd 3-8 pts sous pression ; un joueur assisté non |
| `variation_intra_partie` | 1.0 | Écart-type des accuracy pondérées par fenêtres glissantes |
| `regularite_temps` | 0.9 | Corrélation complexité ↔ temps passé (positive chez l'humain, nulle chez le moteur) |
| `accuracy_globale` | 0.7 | Moyenne pondérée vs attendu pour l'Elo. Moins fiable seule |
| `progression_elo` | 0.5 | Plus gros saut de rating sur 30 jours |
| `profil_compte` | 0.4 | Âge du compte, nb de parties, flag TOS |

## Dépendances notables

- `python-chess>=1.11.1` — parsing PGN et interface UCI (Stockfish + lc0)
- `requests>=2.32.0` — client Lichess + Opening Explorer
- `maia2>=0.9` — modèle human-like ; tire PyTorch
- `pydantic-settings` — config via `.env`
- `beartype` — décorateur sur fonctions publiques

Binaires externes à installer :
- **Stockfish** — `apt/brew install stockfish` ou chemin via `STOCKFISH_PATH`
- **lc0** — Leela Chess Zero, path via `LC0_PATH` (+ un `.pb.gz` à côté
  de l'exécutable, ou via `LC0_WEIGHTS`)

## Points d'attention métier

### Le biais de confirmation est le vrai danger

Si on lance l'outil uniquement sur des adversaires déjà suspectés, on
trouvera des "preuves" partout par pure variance. Un test honnête :
lancer aussi sur des joueurs non-suspects (amis, joueurs titrés connus)
pour voir si les suspects sortent vraiment du lot.

### Les seuils ne sont pas calibrés

Les `center=` des sigmoïdes dans `bin/suspicion_gauge.py` viennent de la
doc Lichess publique + estimations raisonnables, **pas d'une validation
sur dataset labellisé**. À recalibrer sur des comptes connus (triche
confirmée vs propres).

### Coût en temps et rôle du cache

- Stockfish depth 14 : ~30-60s/partie
- +Leela 1000 noeuds : +20-40s/partie
- +Maia : +5-10s/partie
- 10 parties sans cache : **10-20 min**

Le cache `data/analyses/` sauve complètement une ré-analyse tant que
`depth`, `multipv`, `use_leela` et ses paramètres restent identiques.
Après la 1ère passe, un rerun d'agrégation est instantané.

### Ouverture : détection dynamique, pas de compteur de coups

On ne compte plus de demi-coups d'ouverture. Une position est "en théorie"
uniquement si l'Opening Explorer Lichess a au moins 100 parties à ce
rating pour cette FEN exacte. Ça détecte correctement :
- les lignes théoriques longues (jusqu'au coup 20+)
- les anti-théoriques (1.h4 sort immédiatement de la zone 0.1)

### Signal Stockfish-only : prérequis

Le signal ne se déclenche que sur des positions non théoriques où la
cible a joué le top Stockfish **et** ce top n'est pas dans les 3 candidats
Leela. Sur positions équilibrées, il capture bien le "joueur qui trouve
systématiquement le coup engine spécifique", qui est la signature classique.

## Suivi de progression
- Lire `claude-progress.txt` en début de session si le fichier existe
- Mettre à jour `claude-progress.txt` en fin de tâche
