# Smart Mining V6 Ultimate (6.0.3)

Superviseur de minage GPU pour Windows 11 et NVIDIA (conçu pour une RTX 3080 Ti) : bascule automatique vers la crypto la plus rentable, protection thermique, Gaming Mode automatique, supervision Telegram et tableau de bord local.

> **Minage désactivé par défaut (MODE OBSERVATION).** Il ne s'active qu'après la configuration d'adresses publiques valides, un benchmark réel, la validation des capteurs et la saisie de `J'AUTORISE` dans l'assistant.

> **Statut : NON validé pour la production.** Testé sous Linux, sans GPU (139 tests et 25 exécutions répétées sans échec). Un premier passage de la suite sous Windows 11 a été fait sur le PC cible, avec des erreurs dans les tests, dont les causes identifiées sont corrigées en 6.0.2 (voir `docs/CORRECTIONS.md`). Le minage réel sur RTX 3080 Ti n'a pas encore été validé : suivez le parcours de [docs/PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md).

## Démarrage rapide
Guide pas à pas complet : **[DEMARRAGE_RAPIDE.md](DEMARRAGE_RAPIDE.md)**.

1. Extraire l'archive dans `C:\SmartMining`.
2. Double-cliquer sur `INSTALL.cmd` et suivre l'assistant.
3. Ouvrir le tableau de bord : http://127.0.0.1:8765/

## Documentation (français)
| Document | Contenu |
|---|---|
| [docs/INSTALLATION.md](docs/INSTALLATION.md) | Installation, HWiNFO, benchmark, BIOS, désinstallation |
| [docs/AUDIT_V5.md](docs/AUDIT_V5.md) | Audit de la V5 |
| [docs/CORRECTIONS.md](docs/CORRECTIONS.md) | Corrections et nouveautés (V6.0.0 puis V6.0.1) |
| [docs/CONTRE_AUDIT_V6_0_1.md](docs/CONTRE_AUDIT_V6_0_1.md) | Réponse au contre-audit : reproduction, causes, relances bornées, pool PRL, API WhatToMine v1, classement des cryptos |
| [docs/TESTS_RESULTATS.md](docs/TESTS_RESULTATS.md) | Journal détaillé des tests (exécutions répétées) |
| [docs/API_DEPENDANCES.md](docs/API_DEPENDANCES.md) | API, mineurs, vérification de Pearl PRL |
| [docs/WALLETS.md](docs/WALLETS.md) | Adresses, wallets, versements |
| [docs/DIAGNOSTIC.md](docs/DIAGNOSTIC.md) | Guide de dépannage |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Limitations restantes |
| [docs/PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md) | Préparation à la production et parcours de validation |

## Architecture (`smartmining/`)
`engine` (orchestrateur) · `profit` (revenu, switcher) · `quotes` (WhatToMine historique + API v1) · `catalog` (détectées / opérationnelles / incomplètes) · `telemetry` (nvidia-smi, HWiNFO, garde thermique) · `miners` (processus, API, blocages, Job Object) · `gaming` · `optimizer` · `network` · `pools` · `wallets` · `telegram` · `dashboard` · `watchdog` · `backtest` · `installer` · `benchmark` · `diagnose` · `setup_wizard` · `db` (SQLite) · `config`.

Commandes : `python -m smartmining {run|watchdog|setup|diagnose|install-miner|benchmark|backtest|pause|resume|unblock|status|catalog}`.

Seule la bibliothèque standard Python est utilisée. Aucune clé privée n'est demandée. Aucune vente ni aucun transfert n'est effectué. Aucune exclusion antivirus n'est créée.
