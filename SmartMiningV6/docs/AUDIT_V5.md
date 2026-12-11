# Rapport d'audit — Smart Mining V5

Périmètre : les 12 fichiers fournis (copie exacte dans `V5_original/`). Les défauts marqués **[prouvé]** sont démontrés par un test exécutable (`tests/test_misc.py::V5AuditEvidence`).

## Verdict

La V5 **ne pouvait pas miner** sur une RTX 3080 Ti sous Windows, pour deux raisons indépendantes :

1. le calcul de rentabilité lit des champs (`hash_rate`, `revenue`) que le flux `coins.json` ne fournit pas → classement toujours vide → aucun mineur lancé **[prouvé]** ;
2. `temperature.memory` renvoie `N/A` sur les GeForce → `parse_temperatures` lève une exception → blocage thermique permanent **[prouvé]**.

Même ces deux points corrigés, la V5 n'avait ni détection de jeux réelle, ni détection de mineur bloqué, ni protection anti-orphelins, ni reprise d'état.

## Défauts par fichier

### engine.py
| # | Gravité | Défaut |
|---|---|---|
| E1 | Bloquant | `rank()` lit `q['hash_rate']` et `q['revenue']`, absents de la structure de `coins.json` (champs réels : `nethash`, `block_time`, `block_reward`, `exchange_rate`…). Toute crypto est ignorée silencieusement par le `except KeyError`. **[prouvé]** |
| E2 | Critique | Unités : le hashrate du profil et celui de la source n'ont aucune unité déclarée ; un écart MH/H fausse le revenu d'un facteur 10⁶ sans alerte. |
| E3 | Majeur | Un seul champ `fee` : frais de pool et frais du mineur confondus ; shares rejetées ignorées ; liquidité ignorée ; données `lagging` acceptées. |
| E4 | Majeur | `base>0` vérifié **après** la division (négatif accepté jusqu'au filtre `value>0`). |
| E5 | Majeur | Plantage du mineur : relance toutes les 60 s indéfiniment, sans temporisation croissante, sans alerte, sans changement de pool. |
| E6 | Majeur | Mineur bloqué mais vivant (plus de shares, hashrate nul) : non détecté (avoué dans le README). |
| E7 | Critique | Processus orphelins : `Popen` sans Job Object ; si Python est tué (fin de tâche, crash, arrêt Windows), `finally` ne s'exécute pas et le mineur continue sans surveillance thermique. |
| E8 | Majeur | `stop()` : `p.wait(timeout=10)` peut lever `TimeoutExpired` → exception non gérée dans la boucle principale → arrêt du moteur. |
| E9 | Majeur | « Gaming » = toute entrée clavier/souris < 60 s. Mine seulement quand l'utilisateur est absent ; ignore les manettes (XInput n'alimente pas `GetLastInputInfo`) ; ne détecte pas un jeu lancé sans entrée (cinématique, benchmark). |
| E10 | Majeur | Cotations périmées (> 15 min) → arrêt du minage : une panne de WhatToMine stoppe la production alors que la crypto courante reste valable. |
| E11 | Moyen | `stop_c`/`resume_c` validés mais **jamais utilisés** : `thermal_block` a des seuils codés en dur. **[prouvé]** |
| E12 | Moyen | Aucun état persistant : après redémarrage, crypto courante et chronomètres perdus ; rapport quotidien remis à zéro (24 h monotones). |
| E13 | Moyen | Journalisation configurée après la validation : une config invalide fait échouer la tâche planifiée sans aucune trace. |
| E14 | Moyen | Instance unique annoncée par le README mais non garantie (START.cmd manuel + tâche = deux moteurs, deux mineurs sur le même GPU). |
| E15 | Faible | Code mort (`temperatures()` locale), imports inutilisés (`re`, `sys`, `os`). |
| E16 | Faible | Fenêtre console du mineur visible (pas de `CREATE_NO_WINDOW`), sortie non journalisée. |

### safety.py
| # | Gravité | Défaut |
|---|---|---|
| S1 | Bloquant | `nvidia-smi --query-gpu=temperature.memory` → `N/A` sur GeForce (dont RTX 3080 Ti) → `ValueError` → blocage permanent. Aucune autre source VRAM (HWiNFO, API du mineur). **[prouvé]** |
| S2 | Majeur | Pas de hotspot, pas de ventilateur, pas de détection de capteur figé ou incohérent. |
| S3 | Moyen | `subprocess` sans `CREATE_NO_WINDOW` : fenêtre noire qui clignote toutes les 2 s si lancé sans console. |

### setup.py / config.json
| # | Gravité | Défaut |
|---|---|---|
| C1 | Majeur | Token Telegram stocké **en clair** dans `config.json`. |
| C2 | Moyen | Lecture en encodage système (cp1252 sous Windows) puis écriture idem, alors que le moteur lit en `utf-8-sig`. |
| C3 | Moyen | Écriture non atomique : coupure de courant pendant l'écriture → `config.json` tronqué → moteur hors service. |
| C4 | Moyen | Aucun assistant wallets/profils ; aucune validation d'adresse. |

### Telegram (engine.notify)
- Envoi seul : aucune commande, aucune restriction de chat, rapport unique toutes les 24 h, pas d'alertes thermiques/pannes.
- Le token figure dans l'URL : une exception `urllib` peut le contenir (masqué ici par chance par le `except` générique).

### INSTALL.cmd / register.ps1
| # | Gravité | Défaut |
|---|---|---|
| I1 | Majeur | Après `winget install`, le PATH de la session n'est pas rafraîchi : `where py` échoue toujours au premier passage (reconnu par le message). |
| I2 | Majeur | Tâche sans `RunLevel Highest` (impossible de régler la limite de puissance), sans `StartWhenAvailable`, sans autorisation sur batterie, lancée via `cmd.exe` (console visible). |
| I3 | Moyen | `RestartCount 3` : après 3 échecs la tâche abandonne définitivement. |
| I4 | Moyen | Aucun désinstallateur, aucun raccourci, aucun diagnostic. |

### Fonctionnalités annoncées mais absentes
Détection des jeux, détection des blocages, température VRAM, optimisation GPU, suivi des versements, backtest, multi-pools, watchdog indépendant, commandes Telegram, tableau de bord.

### Tests V5
Les 7 tests passent, mais utilisent une structure de données inventée (`hash_rate`, `revenue`) qui ne correspond pas à la source réelle : ils validaient le bug E1 au lieu de le détecter.
