# chess_cheat_detector

Programme d'évaluation du niveau de suspicion de triche aux échecs

## Auteur

- [@mattdav](https://github.com/mattdav)

[![MIT License](https://img.shields.io/badge/License-MIT-green.svg)](https://choosealicense.com/licenses/mit/)
![Python](https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54)

---

## Présentation

Ce projet calcule une **jauge de suspicion de triche aux échecs** pour un
joueur Lichess donné. Il récupère ses parties via l'API publique,
évalue chaque coup avec trois moteurs complémentaires (Stockfish, Leela,
Maia2), pondère chaque coup selon la phase de jeu et l'équilibre de la
position, puis agrège sept signaux statistiques en un score [0, 100] avec
verdict textuel.

Parmi les signaux, les deux plus discriminants sont :
- **Stockfish-only** : pourcentage de coups qui sont top 1 pour Stockfish
  mais pas dans le top 3 pour Leela. Les outils de triche utilisent
  Stockfish ; un humain laisse rarement cette signature.
- **Maia unlikeliness** : pourcentage de coups que le modèle Maia2 (entraîné
  à imiter des humains par niveau Elo) juge improbables pour le niveau du
  joueur.

> ⚠️ L'outil produit un **indicateur**, pas une preuve. Les faux positifs
> sont inévitables ; utilisez-le pour repérer les cas extrêmes à signaler
> à Lichess, pas pour accuser. Voir la section "Points d'attention" dans
> `.claude/CLAUDE.md`.

### Prérequis externes

En plus de Python 3.13 + uv, le projet nécessite deux exécutables installés
localement :

- **Stockfish**
  - Linux : `sudo apt install stockfish`
  - macOS : `brew install stockfish`
  - Windows : télécharger sur https://stockfishchess.org/download/ puis
    définir `STOCKFISH_PATH` dans `.env`
- **Leela Chess Zero (lc0)** — https://lczero.org/play/download/
  - Définir `LC0_PATH` dans `.env`. Un fichier de poids `.pb.gz` doit se
    trouver dans le même dossier que l'exécutable, ou son chemin être
    indiqué via `LC0_WEIGHTS`.

La première exécution télécharge les poids Maia2 (~500 Mo avec PyTorch)
et peuple les caches ; les runs suivants sont nettement plus rapides.

---

## Installation

### Prérequis

- Python 3.13
- [uv](https://docs.astral.sh/uv/)

### Mise en place

```bash
# Cloner le dépôt
git clone <url-du-repo>
cd chess_cheat_detector

# Installer les dépendances
uv sync

# Configurer les variables d'environnement
cp .env.example .env
# Éditer .env avec les valeurs réelles
```

---

## Configuration

Ce projet utilise [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/)
pour gérer la configuration. Toutes les valeurs sensibles ou dépendantes de l'environnement
sont chargées depuis le fichier `.env`.

Copier `.env.example` en `.env` et renseigner les valeurs :

```bash
cp .env.example .env
```

> ⚠️ Ne jamais commiter le fichier `.env`. Il est dans `.gitignore`.

---

## Utilisation

```bash
# Analyser les 10 dernières parties blitz d'un joueur
uv run chess_cheat_detector <pseudo_lichess> --max-games 10 --perf blitz

# Analyser une partie unique par son ID Lichess
uv run chess_cheat_detector --game-id abc123XY --target <pseudo>

# Analyser un fichier PGN local
uv run chess_cheat_detector --pgn partie.pgn --target <pseudo>

# Aide complète
uv run chess_cheat_detector --help

# Lister les tâches disponibles
uv run inv --list
```

---

## Développement

```bash
# Vérifier la qualité du code (ruff + mypy)
uv run inv lint

# Lancer les tests
uv run inv test

# Nettoyer les artefacts
uv run inv clean
```

Voir [CONTRIBUTING.md](CONTRIBUTING.md) pour les conventions de contribution.

---

## Structure du projet

```
chess_cheat_detector/
├── src/
│   └── chess_cheat_detector/
│       ├── bin/             ← tous les modules Python
│       │   ├── metrics.py
│       │   ├── move_weighting.py
│       │   ├── lichess_client.py
│       │   ├── pgn_loader.py
│       │   ├── opening_book.py
│       │   ├── maia_analyzer.py
│       │   ├── leela_analyzer.py
│       │   ├── analysis_cache.py
│       │   ├── engine_analyzer.py
│       │   ├── suspicion_gauge.py
│       │   └── cli.py
│       ├── config/          ← Settings pydantic + yaml
│       ├── data/            ← ressources : PGN, caches, rapports (pas de .py)
│       │   ├── opening_cache.pkl     (cache Opening Explorer)
│       │   └── analyses/             (cache MoveAnalysis par partie)
│       ├── log/             ← configuration du logging
│       ├── __init__.py
│       └── __main__.py      ← point d'entrée
├── tests/
│   ├── unit/
│   └── conftest.py
├── docs/                    ← documentation Sphinx
├── .env.example             ← template des variables d'environnement
├── tasks.py                 ← tâches invoke
└── pyproject.toml
```

---

## Licence

[MIT license](LICENSE)
