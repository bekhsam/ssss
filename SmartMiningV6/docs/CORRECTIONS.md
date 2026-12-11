# Rapport des corrections — V5 → V6

| Défaut V5 | Correction V6 | Fichier | Test |
|---|---|---|---|
| E1 champs inexistants | Revenu recalculé depuis `nethash`, `block_time`, `block_reward`, `exchange_rate` | `profit.py` | `test_core.Profit.test_formula` |
| E2 unités | `hashrate_unit` obligatoire (H…EH), conversion en H/s, exclusion si part réseau > 1 % (unité incohérente) | `profit.py`, `util.py` | `test_units` |
| E3 frais/rejets/liquidité | `pool_fee` et `miner_fee` séparés, taux de rejet mesuré sur 7 j, volume 24 h minimal, `lagging` exclu, mode prix « prudent » (min. courant/24 h) | `profit.py`, `engine.py` | `test_rejects_reduce`, `test_exclusions` |
| E5 relance infinie | Temporisation 10→300 s, blocage 1 h après 6 pannes/h, alerte, bascule vers une alternative | `engine.py` | `test_engine.test_crash_backoff_and_block` |
| E6 mineur bloqué | Shares acceptées (API + console), hashrate nul 2 min, mineur muet 3 min, erreurs CUDA → redémarrage + pool de secours | `miners.py`, `engine.py` | `test_stall_detected_while_alive`, `test_stall_switches_pool` |
| E7 orphelins | Job Object Windows `KILL_ON_JOB_CLOSE` ; PID+exécutable persistés et nettoyés au démarrage (vérification du chemin pour ne jamais tuer un PID réutilisé) | `miners.py`, `engine.py` | `test_orphan_cleanup_checks_image`, `test_crash_recovery_kills_orphan_and_closes_sessions` |
| E8 wait bloquant | Arrêt Job/taskkill + double délai gérés | `miners.py` | `test_stop_kills_process` |
| E9 faux gaming | 5 signaux : dossiers de jeux, moteur 3D GPU par PID (PDH anglais, indépendant de la langue), plein écran, manette XInput, clavier/souris optionnel ; reprise 60 s après le dernier signal + nouvelle analyse de rentabilité | `gaming.py`, `engine.py` | `test_components.Gaming.*`, `test_gaming_mode_stops_restores_and_resumes` |
| E10 arrêt sur cotations périmées | Délai de grâce (6 h) sur la crypto courante, aucune nouvelle bascule sur données périmées | `engine.py` | `test_stale_quotes_grace_then_stop` |
| E11 seuils ignorés | Seuils configurables, bornés, hystérésis ≥ 5 °C validée | `config.py`, `telemetry.py` | `test_bad_thresholds`, `test_thresholds_and_hysteresis` |
| E12 pas d'état | SQLite WAL : état du switcher, pause, sessions, offset Telegram, dernières cotations ; sessions orphelines refermées | `db.py`, `engine.py` | `test_pause_persists_across_restart`, `DbTests` |
| E13 logs tardifs | Journalisation initialisée en premier, rotation, masquage des secrets | `util.py` | `test_secrets_roundtrip_and_redaction` |
| E14 double instance | Verrou exclusif OS (msvcrt/fcntl) pour moteur et watchdog | `util.py` | `test_instance_lock` |
| S1 VRAM N/A | Fusion nvidia-smi → HWiNFO (mémoire partagée) → API du mineur (probation 45 s) ; refus de miner sinon ; pas de relance en boucle | `telemetry.py`, `engine.py` | `test_sensor_fusion_*`, `test_vram_only_from_miner`, `test_vram_never_readable_stops` |
| S2 capteurs | Hotspot, ventilateur à 0 % sous charge, capteur figé, valeurs aberrantes ×3 | `telemetry.py` | `test_incoherent_sensor`, `test_stale_sensor_and_fan` |
| C1 token en clair | `secrets.dat` chiffré DPAPI (Windows), masquage dans les logs et messages d'erreur | `config.py`, `util.py`, `telegram.py` | `test_token_never_leaks` |
| C3 écriture non atomique | `atomic_write` (fichier temporaire + fsync + replace) partout | `util.py` | — |
| I1–I4 installateur | `install.ps1` : élévation, rafraîchissement PATH, tests, mineurs vérifiés, HWiNFO optionnel, assistant, diagnostic, tâche `RunLevel Highest` / redémarrage illimité, raccourcis, manifeste ; `uninstall.ps1` | `windows/` | non exécutable sous Linux (voir limitations) |

## Nouveautés (absentes de la V5)
- **Défense en profondeur thermique** : les profils Rigel passent `--temp-limit tc[65-75]tm[80-90]` au mineur lui-même ; SRBMiner reçoit `--gpu-off-temperature`.
- **Switcher** : marge 10 %, confirmation 15 min continue, durée minimale 30 min, ≤ 8 bascules/24 h.
- **Validation des adresses** avec vrais checksums (Base58Check, Bech32/Bech32m, EIP-55 Keccak-256 implémenté et vérifié sur vecteur officiel, Ergo Blake2b, CashAddr) ; détection des clés privées/phrases saisies par erreur.
- **Pools** : soldes, versements avec identifiant de transaction, notification une seule fois.
- **Network Watchdog** : latence TCP, jitter, pertes, DNS séparé, coupures/rétablissements, choix du pool le plus stable, test de bufferbloat, conseils Freebox.
- **Optimiseur** de limite de puissance par algorithme avec retour au dernier palier stable.
- **Telegram** complet (10 commandes, chats autorisés, anti-spam), **tableau de bord** local sécurisé, **watchdog** indépendant, **backtest** réel/synthétique distingués, **installateur de mineurs** avec SHA-256.
- **Mode observation** par défaut : aucun minage réel sans autorisation explicite locale.

---

# V6.0.1 — corrections issues du contre-audit
Détail complet dans `CONTRE_AUDIT_V6_0_1.md`.

| Constat | Correction | Fichier | Test |
|---|---|---|---|
| 3 tests intermittents (démarrage lent des sous-processus) | Attente d'une **condition** (processus terminé, shares, VRAM, blocage) avec échéance de 30 s au lieu d'une durée fixe ; assertions conservées et renforcées | `tests/helpers.py`, `test_components.py`, `test_engine.py` | reproduction sur l'ancien code + 25 exécutions (`TESTS_RESULTATS.md`) |
| VRAM du mineur lue avec un tour de retard | Étape 0 de `tick` : état et API du mineur lus **avant** la thermique | `engine.py` | `test_vram_from_miner_used_in_same_tick` |
| Enfants d'un mineur planté laissés vivants | `stop()` termine toujours le Job Object / groupe de processus (jamais `kill` sur un PID récupéré) | `miners.py` | `test_stop_after_crash_kills_leftover_children` |
| `stop()` bloqué 60 s par un tube encore ouvert | Lecteur attendu 3 s au plus, tube fermé seulement s'il est libre | `miners.py` | idem (`stop()` < 10 s) |
| Job Object refusé silencieusement (Windows) | Repli `taskkill /T` explicite, handle `Popen` utilisé | `miners.py` | non exécutable sous Linux |
| Compteurs de pannes remis à zéro au redémarrage du moteur | État persistant SQLite, blocage 1 h puis **définitif** après 3 blocages/24 h, `/unblock` | `engine.py`, `telegram.py`, `__main__.py` | `test_failure_state_survives_engine_restart`, `test_escalation_to_permanent_block`, `test_bounded_relaunches_per_day` |
| Mort du moteur pendant le démarrage du mineur non comptée | Lancement « non confirmé » compté comme panne | `engine.py` | `test_unconfirmed_launch_counts_as_failure_after_engine_death` |
| Watchdog : relance du moteur sans plafond | Pause d'1 h après 5 arrêts anormaux/h ; mineur orphelin tué à chaque mort du moteur | `watchdog.py` | `test_engine_crash_loop_is_rate_limited`, `test_orphan_miner_killed_when_engine_dies` |
| Pool PRL absent | `global.pearlfortune.org:8888` + secours `jp.pearlfortune.org:8888` (README officiel) | `templates.json` | `PearlPoolTests` |
| API WhatToMine v1 non intégrée | Source `auto` / `whattomine-v1` / `whattomine-legacy`, jeton DPAPI, quotas, repli, alerte « source obsolète » | `quotes.py`, `setup_wizard.py`, `diagnose.py` | `V1ClientTests`, `EstimateV1Tests`, `QuoteServiceTests`, `test_engine_uses_v1_when_token_present`, `test_obsolete_legacy_source_alerts_and_invents_nothing` |
| Détecté / opérationnel / incomplet confondus | Classement explicite + colonne « manque », estimations indicatives séparées, notification unique des nouvelles cryptos, commande `catalog` | `catalog.py`, `engine.py`, `static/` | `CatalogTests`, `test_catalog_new_coin_notified_once_with_indicative_estimate` |
| État des pannes lu et écrit par plusieurs threads | Accès sous verrou, copies pour la lecture | `engine.py` | `test_failure_state_thread_safe_with_dashboard_reads` |
| Jeton WhatToMine refusé réessayé en boucle ; quota du mois précédent appliqué | Blocage 24 h lié à l'empreinte du jeton ; compteur ignoré au changement de mois | `quotes.py` | `test_rejected_token_not_retried_but_new_token_is`, `test_pacing_follows_remaining_quota` |
| Fichiers de log non fermés | `setup_logging` ferme les gestionnaires remplacés | `util.py` | suite exécutée sans aucun `ResourceWarning` |

---

# V6.0.2 — retour du premier essai réel sous Windows 11

Résultat transmis après `INSTALL.cmd` sur le PC cible (Windows 11, Python 3.15) : `Ran 139 tests … FAILED (errors=62, skipped=10)`, **0 échec d'assertion**, installation interrompue par le contrôle des tests.

| Constat | Cause | Correction | Test |
|---|---|---|---|
| 62 erreurs ; celles de l'extrait transmis sont des `PermissionError [WinError 32] … smartmining.sqlite` en fin de test | Le dossier temporaire des tests était supprimé dans `tearDown`, **avant** les `addCleanup` qui ferment la base, le moteur et les mineurs. Linux tolère la suppression d'un fichier ouvert, pas Windows | Suppression du dossier enregistrée en premier via `addCleanup`, donc exécutée en dernier. Fermeture des journaux ouverts par `setup_logging`. Jusqu'à 5 s de nouvelles tentatives si un antivirus verrouille brièvement un fichier | **Détection sous Linux** : tout fichier encore ouvert en fin de test fait échouer celui-ci (`/proc/self/fd`). Avec l'ancien ordre, 55 tests échouent ainsi sous Linux ; avec le nouveau, 0 |
| Tests du cycle de vie des mineurs ignorés sous Windows (6) | Vérifications via `/proc` | Helper `pid_alive` multiplateforme (`OpenProcess`/`GetExitCodeProcess` sous Windows). Ces tests s'exécutent désormais sous Windows et vérifient le **Job Object réel** (enfants d'un mineur planté tués, arrêt < 10 s) | `MinerProcessTests` |
| Tests du watchdog et du Gaming Mode non portables | Scripts `/bin/sh`, commande `kill -0` | Scripts `.cmd` sous Windows (`exit /b`, `ping` pour simuler un moteur figé), `pid_alive` | `Watchdog.*`, `test_gaming_mode_stops_restores_and_resumes` |
| `catalog` et `diagnose` plantaient si la sortie était redirigée avec un encodage cp1252/cp850 (`UnicodeEncodeError` sur ✓/✗) | Encodage de la console Windows | Sortie reconfigurée avec `errors="replace"` | `Cli.test_catalog_command_separates_categories` (lance la vraie commande avec `PYTHONIOENCODING=cp1252` ; échoue sans le correctif) |

# V6.0.3 — retour du tableau de bord sur le PC cible
Premier fonctionnement réel du moteur sous Windows 11, en mode observation : GPU lu via `nvidia-smi`, Ethernet détecté, cotations WhatToMine (`coins.json`) et Coinbase reçues en direct, Gaming Mode déclenché par la charge 3D d'un jeu en cours.

| Constat | Correction | Test |
|---|---|---|
| Des entrées « Nicehash-Autolykos », « Nicehash-BeamV3 »… apparaissaient parmi les cryptos détectées : ce sont les tarifs de la place de marché NiceHash publiés par WhatToMine, pas des cryptos | Exclues de la catégorie « détectées », du total, des estimations indicatives et des notifications | `CatalogTests.test_classification` |
