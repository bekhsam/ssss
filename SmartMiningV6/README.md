# Smart Mining V6 Ultimate

Superviseur de minage GPU pour Windows 11 et NVIDIA (conçu pour une RTX 3080 Ti) : bascule automatique vers la crypto la plus rentable, protection thermique, Gaming Mode automatique, supervision Telegram et tableau de bord local.

> **Minage désactivé par défaut (MODE OBSERVATION).** Il ne s'active qu'après la configuration d'adresses publiques valides, un benchmark réel, la validation des capteurs et la saisie de `J'AUTORISE` dans l'assistant.

## Démarrage rapide
1. Extraire l'archive dans `C:\SmartMining`.
2. Double-cliquer sur `INSTALL.cmd` et suivre l'assistant.
3. Ouvrir le tableau de bord : http://127.0.0.1:8765/

## Documentation (français)
| Document | Contenu |
|---|---|
| [docs/INSTALLATION.md](docs/INSTALLATION.md) | Installation, HWiNFO, benchmark, BIOS, désinstallation |
| [docs/AUDIT_V5.md](docs/AUDIT_V5.md) | Audit de la V5 |
| [docs/CORRECTIONS.md](docs/CORRECTIONS.md) | Corrections et nouveautés |
| [docs/TESTS_RESULTATS.md](docs/TESTS_RESULTATS.md) | Résultats réels des tests |
| [docs/API_DEPENDANCES.md](docs/API_DEPENDANCES.md) | API, mineurs, vérification de Pearl PRL |
| [docs/WALLETS.md](docs/WALLETS.md) | Adresses, wallets, versements |
| [docs/DIAGNOSTIC.md](docs/DIAGNOSTIC.md) | Guide de dépannage |
| [docs/LIMITATIONS.md](docs/LIMITATIONS.md) | Limitations restantes |
| [docs/PRODUCTION_READINESS.md](docs/PRODUCTION_READINESS.md) | Préparation à la production et parcours de validation |

## Architecture (`smartmining/`)
`engine` (orchestrateur) · `profit` (cotations, revenu, switcher) · `telemetry` (nvidia-smi, HWiNFO, garde thermique) · `miners` (processus, API, blocages, Job Object) · `gaming` · `optimizer` · `network` · `pools` · `wallets` · `telegram` · `dashboard` · `watchdog` · `backtest` · `installer` · `benchmark` · `diagnose` · `setup_wizard` · `db` (SQLite) · `config`.

Commandes : `python -m smartmining {run|watchdog|setup|diagnose|install-miner|benchmark|backtest|pause|resume|status}`.

Seule la bibliothèque standard Python est utilisée. Aucune clé privée n'est demandée. Aucune vente ni aucun transfert n'est effectué. Aucune exclusion antivirus n'est créée.
