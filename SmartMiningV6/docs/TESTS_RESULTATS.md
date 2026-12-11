# Journal détaillé des tests — V6.0.1 — 11/12/2026

Environnement : conteneur Linux, Python 3.13.18, 4 cœurs, **sans GPU, sans Windows**. Commande de chaque exécution : `python3 -m unittest discover -v -s . -t .` (dossier `tests/`). La variable `FAKE_MINER_STARTUP_DELAY` retarde le démarrage du faux mineur (sous-processus réel) pour émuler une machine lente, un bac à sable ou un antivirus ; sans elle, le comportement est inchangé.

> **Aucune de ces exécutions ne valide le fonctionnement sous Windows ni sur RTX 3080 Ti.** Statut : **NON validé pour la production** (voir `PRODUCTION_READINESS.md`).

## Premier essai réel sous Windows 11 (PC cible, Python 3.15) — exécuté par l'utilisateur

Résultat de V6.0.1, lancé par `INSTALL.cmd` sur le PC cible : `Ran 139 tests in 28.888s — FAILED (errors=62, skipped=10)`.
- **Aucun échec d'assertion.** Les erreurs visibles dans l'extrait transmis sont des `PermissionError [WinError 32]` au nettoyage du dossier temporaire (`smartmining.sqlite` encore ouvert). C'est un défaut de l'ordre de nettoyage des tests, que Linux masquait.
- 10 tests ignorés : les 4 tests d'API réelles (exécution normale sans `SMARTMINING_LIVE`) et les 6 tests du cycle de vie des mineurs, alors limités à Linux.
- V6.0.2 corrige l'ordre de nettoyage (détail dans `CORRECTIONS.md`) et rend les tests du watchdog et du cycle de vie exécutables sous Windows. Sous Linux, un détecteur de fichiers restés ouverts reproduit désormais cette classe d'erreur : 55 tests en échec avec l'ancien ordre, 0 avec le nouveau.
- V6.0.2 sous Linux : 4 exécutions supplémentaires (3 normales, 1 avec 2 s de délai), 139 tests chacune, aucun échec.
- **À refaire sous Windows avec V6.0.2** : la suite complète, en particulier les 6 tests du cycle de vie qui exercent le Job Object réel. Le tableau ci-dessous concerne V6.0.1 sous Linux.

## Synthèse (campagne V6.0.1 sous Linux)

- **Nouveau code (V6.0.1) : 25/25 exécutions sans aucun échec**, 139 tests par exécution (135 réussis, 4 ignorés : API réelles inaccessibles ici).
  - 12 exécutions en conditions normales (au moins 10 demandées) ;
  - 8 avec démarrage ralenti des sous-processus (1, 2 et 5 s) ;
  - 5 sous charge CPU (8 processus actifs), dont 2 également ralenties de 2 s.
- **Tests intermittents détectés sur le nouveau code : aucun**.
- Ancien code (V6.0.0, archive contre-auditée) : **reproduction exacte** des échecs signalés (3 échecs à 1 s de délai : les 3 tests du contre-audit).
- Durée d'une exécution : 22 à 83 s.
- Fuites de ressources : **0** `ResourceWarning` (descripteur, socket ou base SQLite non fermés) lors d'une exécution complète avec `-W always::ResourceWarning` (Ran 139 tests in 22.010s).

## Exécutions

Journaux bruts de chaque exécution (sortie `-v` complète) : `docs/journal_tests/NN_<conditions>.log` ; données : `docs/journal_tests/campagne.json` ; script : `docs/journal_tests/campagne.py`.

| # | Code | Conditions | Tests | Résultat | Échecs | Durée |
|---|---|---|---|---|---|---|
| 1 | ancien (V6.0.0) | démarrage ralenti de 1 s | 99 | FAILED (failures=3, skipped=4) | MinerProcessTests.test_crash_detected, EngineTest.test_crash_backoff_and_block, EngineTest.test_vram_only_from_miner | 24 s |
| 2 | ancien (V6.0.0) | démarrage ralenti de 2 s | 99 | FAILED (failures=5, skipped=4) | MinerProcessTests.test_crash_detected, MinerProcessTests.test_normal_running, EngineTest.test_crash_backoff_and_block, EngineTest.test_launch_best_and_measure, EngineTest.test_vram_only_from_miner | 24 s |
| 3 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 4 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 5 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 6 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 7 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 8 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 9 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 10 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 11 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 12 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 13 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 14 | nouveau (V6.0.1) | démarrage normal | 139 | OK (skipped=4) | — | 22 s |
| 15 | nouveau (V6.0.1) | démarrage ralenti de 1 s | 139 | OK (skipped=4) | — | 35 s |
| 16 | nouveau (V6.0.1) | démarrage ralenti de 1 s | 139 | OK (skipped=4) | — | 35 s |
| 17 | nouveau (V6.0.1) | démarrage ralenti de 1 s | 139 | OK (skipped=4) | — | 35 s |
| 18 | nouveau (V6.0.1) | démarrage ralenti de 2 s | 139 | OK (skipped=4) | — | 47 s |
| 19 | nouveau (V6.0.1) | démarrage ralenti de 2 s | 139 | OK (skipped=4) | — | 47 s |
| 20 | nouveau (V6.0.1) | démarrage ralenti de 2 s | 139 | OK (skipped=4) | — | 47 s |
| 21 | nouveau (V6.0.1) | démarrage ralenti de 5 s | 139 | OK (skipped=4) | — | 83 s |
| 22 | nouveau (V6.0.1) | démarrage ralenti de 5 s | 139 | OK (skipped=4) | — | 82 s |
| 23 | nouveau (V6.0.1) | démarrage normal, charge CPU : 8 processus actifs sur 4 cœurs | 139 | OK (skipped=4) | — | 23 s |
| 24 | nouveau (V6.0.1) | démarrage normal, charge CPU : 8 processus actifs sur 4 cœurs | 139 | OK (skipped=4) | — | 23 s |
| 25 | nouveau (V6.0.1) | démarrage normal, charge CPU : 8 processus actifs sur 4 cœurs | 139 | OK (skipped=4) | — | 23 s |
| 26 | nouveau (V6.0.1) | démarrage ralenti de 2 s, charge CPU : 8 processus actifs sur 4 cœurs | 139 | OK (skipped=4) | — | 48 s |
| 27 | nouveau (V6.0.1) | démarrage ralenti de 2 s, charge CPU : 8 processus actifs sur 4 cœurs | 139 | OK (skipped=4) | — | 47 s |

## Reproduction sur l'ancien code (V6.0.0)

Seul ajout dans l'ancien code : le crochet `FAKE_MINER_STARTUP_DELAY` du faux mineur. Extraits des journaux :

### démarrage ralenti de 1 s — FAILED (failures=3, skipped=4)

```
FAIL: test_crash_detected (test_components.MinerProcessTests.test_crash_detected) | File "V6.0.0/SmartMiningV6/tests/test_components.py", line 183, in test_crash_detected | AssertionError: 'running' != 'crashed'
FAIL: test_crash_backoff_and_block (test_engine.EngineTest.test_crash_backoff_and_block) | File "V6.0.0/SmartMiningV6/tests/test_engine.py", line 254, in test_crash_backoff_and_block | AssertionError: 'rvn' not found in {}
FAIL: test_vram_only_from_miner (test_engine.EngineTest.test_vram_only_from_miner) | File "V6.0.0/SmartMiningV6/tests/test_engine.py", line 204, in test_vram_only_from_miner | AssertionError: unexpectedly None
```

### démarrage ralenti de 2 s — FAILED (failures=5, skipped=4)

```
FAIL: test_crash_detected (test_components.MinerProcessTests.test_crash_detected) | File "V6.0.0/SmartMiningV6/tests/test_components.py", line 183, in test_crash_detected | AssertionError: 'running' != 'crashed'
FAIL: test_normal_running (test_components.MinerProcessTests.test_normal_running) | File "V6.0.0/SmartMiningV6/tests/test_components.py", line 164, in test_normal_running | AssertionError: 0 not greater than 2
FAIL: test_crash_backoff_and_block (test_engine.EngineTest.test_crash_backoff_and_block) | File "V6.0.0/SmartMiningV6/tests/test_engine.py", line 254, in test_crash_backoff_and_block | AssertionError: 'rvn' not found in {}
FAIL: test_launch_best_and_measure (test_engine.EngineTest.test_launch_best_and_measure) | File "V6.0.0/SmartMiningV6/tests/test_engine.py", line 146, in test_launch_best_and_measure | AssertionError: 0 not greater than 0
FAIL: test_vram_only_from_miner (test_engine.EngineTest.test_vram_only_from_miner) | File "V6.0.0/SmartMiningV6/tests/test_engine.py", line 204, in test_vram_only_from_miner | AssertionError: unexpectedly None
```

Causes et corrections : `CONTRE_AUDIT_V6_0_1.md`, section 1.

## Couverture par catégorie

| Catégorie | Couverture | Fichier |
|---|---|---|
| Unitaires | profit, switcher, wallets, config, SQLite, télémétrie, optimiseur, catalogue | test_core, test_components, test_sources |
| Intégration | moteur complet + faux mineur réel (sous-processus, API HTTP) | test_engine |
| Cycle de vie des sous-processus | démarrage lent, plantage (code de sortie), enfants survivants, tube de sortie bloqué, orphelins | test_components.MinerProcessTests, test_engine, test_misc.Watchdog |
| Relances bornées | temporisation, blocage 1 h, blocage définitif, persistance après redémarrage, lancement non confirmé, plafond du watchdog | test_engine, test_misc.Watchdog |
| Sources de cotation | WhatToMine historique ; API v1 (en-têtes, quotas, 429/Retry-After, 401/403/404/410, format) ; repli ; obsolescence ; garde-fous d'unités | test_sources, test_engine |
| Détectées / opérationnelles / incomplètes | correspondance algorithme → mineur, colonne « manque », estimations indicatives, notification unique | test_sources.CatalogTests, test_engine |
| Pool PRL | points d'accès officiels, commande SRBMiner documentée | test_sources.PearlPoolTests |
| API réelles lecture seule | WhatToMine, Coinbase, GitHub, 2Miners : **ignorés ici (proxy)**, à lancer avec TESTS.cmd | test_misc.LiveReadOnly |
| Basculement | confirmation, durée minimale, plafond quotidien, pool de secours | test_core.SwitcherTests, test_engine |
| Coupure réseau | transitions hors ligne/en ligne, DNS, cotations périmées | test_components.Network, test_engine |
| Redémarrage | pause persistante, orphelin tué, sessions refermées, état restauré, compteurs de pannes restaurés | test_engine, test_misc.Watchdog |
| Sécurité thermique | seuils 75/65, 90/80, hotspot, hystérésis, ventilateur, VRAM du mineur dans le même cycle | test_components.Thermal, test_engine |
| Télémétrie manquante | nvidia-smi absent, VRAM N/A, capteur figé, probation | test_components, test_engine |
| Données corrompues | JSON invalide, NaN, config/base corrompues, réponse API non JSON | test_core, test_sources |
| Sécurité wallets | checksums, mauvais réseau, clé privée/phrase refusées | test_core.Wallets, test_misc.Wizard |
| Telegram | autorisation par chat, routage, offset, anti-spam, token masqué, /unblock | test_components.Telegram, test_engine |
| Concurrence | 8 threads écrivant en base, verrou d'instance | test_core.DbTests |
| Installation Windows | **non exécutable ici** | — |

## Tests réseau réels (SMARTMINING_LIVE=1)

```
test_2miners_api_live (test_misc.LiveReadOnly.test_2miners_api_live) ... skipped 'API injoignable depuis cet environnement : <urlopen error Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network setting allows this host)>'
test_coinbase_live (test_misc.LiveReadOnly.test_coinbase_live) ... skipped 'API injoignable depuis cet environnement : <urlopen error Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network setting allows this host)>'
test_github_miner_release_live (test_misc.LiveReadOnly.test_github_miner_release_live) ... skipped 'API injoignable depuis cet environnement : HTTP Error 403: Forbidden'
test_whattomine_live (test_misc.LiveReadOnly.test_whattomine_live) ... skipped 'API injoignable depuis cet environnement : <urlopen error Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network setting allows this host)>'

----------------------------------------------------------------------
Ran 4 tests in 0.705s

OK (skipped=4)
```

## Démonstration des défauts V5 (tests V5 originaux : 7/7 « OK », mais sur une structure de données inventée)

```
.......
----------------------------------------------------------------------
Ran 7 tests in 0.000s

OK
```

## Backtest — SIMULATION SYNTHÉTIQUE (pas un backtest réel)

```
SIMULATION SYNTHETIQUE (donnees aleatoires, aucune valeur de marche) :
{
  "points": 8640,
  "span_days": 29.99652777777778,
  "revenue_usd": 45.415033871822985,
  "oracle_usd": 45.47895818028009,
  "best_static": "B",
  "best_static_usd": 40.04550439556118,
  "switches": 7,
  "switches_per_day": 0.23336034263224908,
  "lost_production_s": 840.0,
  "capture_ratio": 0.9985944201227367,
  "max_daily_drawdown": 0.7251336252079378
}
```
Sur des séries aléatoires, ce résultat valide le comportement de l'algorithme de bascule, **pas** une rentabilité. Le backtest réel deviendra possible après quelques jours d'enregistrement des cotations authentiques.

## Sortie complète d'une exécution (#14, démarrage normal)

```
test_http_security (test_components.Dashboard.test_http_security) ... ok
test_engine_pid (test_components.Gaming.test_engine_pid) ... ok
test_fullscreen_and_gamepad (test_components.Gaming.test_fullscreen_and_gamepad) ... ok
test_game_dir (test_components.Gaming.test_game_dir) ... ok
test_gpu_3d_two_samples_and_miner_excluded (test_components.Gaming.test_gpu_3d_two_samples_and_miner_excluded) ... ok
test_launcher_ignored (test_components.Gaming.test_launcher_ignored) ... ok
test_user_input_option (test_components.Gaming.test_user_input_option) ... ok
test_hash_in_release_notes (test_components.Installer.test_hash_in_release_notes) ... ok
test_mismatch_and_unverified_refused (test_components.Installer.test_mismatch_and_unverified_refused) ... ok
test_verified_install_and_integrity (test_components.Installer.test_verified_install_and_integrity) ... ok
test_zip_slip (test_components.Installer.test_zip_slip) ... ok
test_crash_detected (test_components.MinerProcessTests.test_crash_detected) ... ok
test_normal_running (test_components.MinerProcessTests.test_normal_running) ... ok
test_orphan_cleanup_checks_image (test_components.MinerProcessTests.test_orphan_cleanup_checks_image) ... ok
test_stall_detected_while_alive (test_components.MinerProcessTests.test_stall_detected_while_alive) ... ok
Un mineur qui plante en laissant un processus enfant : stop() tue tout le groupe. ... ok
test_stop_kills_process (test_components.MinerProcessTests.test_stop_kills_process) ... ok
test_formats (test_components.MinerStatsParsing.test_formats) ... ok
test_dns_failure_classified (test_components.Network.test_dns_failure_classified) ... ok
test_real_local_tcp (test_components.Network.test_real_local_tcp) ... ok
test_watchdog_transitions_and_best_pool (test_components.Network.test_watchdog_transitions_and_best_pool) ... ok
test_errors_rollback_and_floor (test_components.Optimizer.test_errors_rollback_and_floor) ... ok
test_nvidia_control_errors (test_components.Optimizer.test_nvidia_control_errors) ... ok
test_steps_down_then_rollback (test_components.Optimizer.test_steps_down_then_rollback) ... ok
test_fetch_rules (test_components.Pools.test_fetch_rules) ... ok
test_generic (test_components.Pools.test_generic) ... ok
test_parse_and_dedupe (test_components.Pools.test_parse_and_dedupe) ... ok
test_alert_cooldown (test_components.Telegram.test_alert_cooldown) ... ok
test_commands_and_authorization (test_components.Telegram.test_commands_and_authorization) ... Commande Telegram refusee depuis un chat non autorise
test_token_never_leaks (test_components.Telegram.test_token_never_leaks) ... ok
test_hwinfo (test_components.Telemetry.test_hwinfo) ... ok
test_nvsmi_missing (test_components.Telemetry.test_nvsmi_missing) ... ok
test_parse_nvsmi_na (test_components.Telemetry.test_parse_nvsmi_na) ... ok
test_sensor_fusion_hwinfo (test_components.Telemetry.test_sensor_fusion_hwinfo) ... ok
test_sensor_fusion_miner (test_components.Telemetry.test_sensor_fusion_miner) ... ok
test_incoherent_sensor (test_components.Thermal.test_incoherent_sensor) ... ok
test_stale_sensor_and_fan (test_components.Thermal.test_stale_sensor_and_fan) ... ok
test_thresholds_and_hysteresis (test_components.Thermal.test_thresholds_and_hysteresis) ... ok
test_vram_missing_refused_and_probation (test_components.Thermal.test_vram_missing_refused_and_probation) ... ok
test_from_store (test_core.Backtest.test_from_store) ... ok
test_synthetic (test_core.Backtest.test_synthetic) ... ok
test_too_short (test_core.Backtest.test_too_short) ... ok
test_bad_thresholds (test_core.Config.test_bad_thresholds) ... ok
test_corrupted_json (test_core.Config.test_corrupted_json) ... ok
test_defaults_valid (test_core.Config.test_defaults_valid) ... ok
test_profile_rules (test_core.Config.test_profile_rules) ... ok
test_render_args (test_core.Config.test_render_args) ... ok
test_secrets_roundtrip_and_redaction (test_core.Config.test_secrets_roundtrip_and_redaction) ... ok
test_concurrent_writes (test_core.DbTests.test_concurrent_writes) ... ok
test_corrupt_db_recovered (test_core.DbTests.test_corrupt_db_recovered) ... ok
test_dangling_sessions_closed (test_core.DbTests.test_dangling_sessions_closed) ... ok
test_instance_lock (test_core.DbTests.test_instance_lock) ... ok
test_persistence_and_stats (test_core.DbTests.test_persistence_and_stats) ... ok
test_conservative_uses_worst (test_core.Profit.test_conservative_uses_worst) ... ok
test_corrupted_payloads (test_core.Profit.test_corrupted_payloads) ... ok
test_exclusions (test_core.Profit.test_exclusions) ... ok
test_formula (test_core.Profit.test_formula) ... ok
test_rank_order (test_core.Profit.test_rank_order) ... ok
test_rejects_reduce (test_core.Profit.test_rejects_reduce) ... ok
test_units (test_core.Profit.test_units) ... ok
test_confirmation_resets (test_core.SwitcherTests.test_confirmation_resets) ... ok
test_current_excluded_switches_now (test_core.SwitcherTests.test_current_excluded_switches_now) ... ok
test_empty (test_core.SwitcherTests.test_empty) ... ok
test_max_switches (test_core.SwitcherTests.test_max_switches) ... ok
test_start_and_hysteresis (test_core.SwitcherTests.test_start_and_hysteresis) ... ok
test_state_roundtrip (test_core.SwitcherTests.test_state_roundtrip) ... ok
test_corrupted_ergo (test_core.Wallets.test_corrupted_ergo) ... ok
test_keccak (test_core.Wallets.test_keccak) ... ok
test_known_vectors (test_core.Wallets.test_known_vectors) ... ok
test_lowercase_evm_needs_confirmation (test_core.Wallets.test_lowercase_evm_needs_confirmation) ... ok
test_private_key_refused (test_core.Wallets.test_private_key_refused) ... ok
test_rvn_network (test_core.Wallets.test_rvn_network) ... ok
test_unknown_coin_excluded_until_format (test_core.Wallets.test_unknown_coin_excluded_until_format) ... ok
Pire cas : mineur qui plante toujours. Nombre total de lancements borne sur 48 h simulees. ... ok
test_catalog_new_coin_notified_once_with_indicative_estimate (test_engine.EngineTest.test_catalog_new_coin_notified_once_with_indicative_estimate) ... ok
test_cli_unblock_request (test_engine.EngineTest.test_cli_unblock_request) ... ok
test_crash_backoff_and_block (test_engine.EngineTest.test_crash_backoff_and_block) ... ok
test_crash_recovery_kills_orphan_and_closes_sessions (test_engine.EngineTest.test_crash_recovery_kills_orphan_and_closes_sessions) ... Mineur orphelin tue : {'pid': 8217, 'exe': '/usr/local/bin/python3', 'profile': 'rvn'}
test_engine_uses_v1_when_token_present (test_engine.EngineTest.test_engine_uses_v1_when_token_present) ... ok
test_escalation_to_permanent_block (test_engine.EngineTest.test_escalation_to_permanent_block) ... ok
test_failure_state_survives_engine_restart (test_engine.EngineTest.test_failure_state_survives_engine_restart) ... ok
Le tableau de bord et le thread des cotations lisent les blocages pendant que la boucle les ecrit. ... ok
test_gaming_mode_stops_restores_and_resumes (test_engine.EngineTest.test_gaming_mode_stops_restores_and_resumes) ... ok
test_launch_best_and_measure (test_engine.EngineTest.test_launch_best_and_measure) ... ok
test_launch_confirmed_after_first_share (test_engine.EngineTest.test_launch_confirmed_after_first_share) ... ok
test_missing_telemetry_blocks (test_engine.EngineTest.test_missing_telemetry_blocks) ... ok
test_network_outage_recorded (test_engine.EngineTest.test_network_outage_recorded) ... ok
test_observation_mode_never_launches (test_engine.EngineTest.test_observation_mode_never_launches) ... ok
test_obsolete_legacy_source_alerts_and_invents_nothing (test_engine.EngineTest.test_obsolete_legacy_source_alerts_and_invents_nothing) ... ok
test_pause_persists_across_restart (test_engine.EngineTest.test_pause_persists_across_restart) ... ok
test_payout_notification (test_engine.EngineTest.test_payout_notification) ... ok
test_stale_quotes_grace_then_stop (test_engine.EngineTest.test_stale_quotes_grace_then_stop) ... Cotations indisponibles : reseau coupe
test_stall_switches_pool (test_engine.EngineTest.test_stall_switches_pool) ... ok
test_switch_after_confirmation (test_engine.EngineTest.test_switch_after_confirmation) ... ok
test_thermal_stop_and_resume (test_engine.EngineTest.test_thermal_stop_and_resume) ... ok
test_unconfirmed_launch_counts_as_failure_after_engine_death (test_engine.EngineTest.test_unconfirmed_launch_counts_as_failure_after_engine_death) ... ok
Regression : la VRAM lue dans l'API du mineur est prise en compte dans le MEME tour (pas un tour de retard). ... ok
test_vram_never_readable_stops (test_engine.EngineTest.test_vram_never_readable_stops) ... ok
test_vram_only_from_miner (test_engine.EngineTest.test_vram_only_from_miner) ... ok
test_catalog_command_separates_categories (test_misc.Cli.test_catalog_command_separates_categories) ... ok
test_unblock_command_requests_engine (test_misc.Cli.test_unblock_command_requests_engine) ... ok
test_2miners_api_live (test_misc.LiveReadOnly.test_2miners_api_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_coinbase_live (test_misc.LiveReadOnly.test_coinbase_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_github_miner_release_live (test_misc.LiveReadOnly.test_github_miner_release_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_whattomine_live (test_misc.LiveReadOnly.test_whattomine_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_v5_rank_finds_nothing_in_coins_json_structure (test_misc.V5AuditEvidence.test_v5_rank_finds_nothing_in_coins_json_structure) ... ok
test_v5_thresholds_hardcoded (test_misc.V5AuditEvidence.test_v5_thresholds_hardcoded) ... ok
test_v5_vram_na_blocks_forever (test_misc.V5AuditEvidence.test_v5_vram_na_blocks_forever) ... ok
test_clean_exit_stops (test_misc.Watchdog.test_clean_exit_stops) ... 2026-12-11 18:05:50,700 INFO smartmining.watchdog: Moteur lance (PID 8292)
Moteur qui plante en boucle : apres max_engine_restarts_per_hour arrets, pause longue (jamais de boucle rapide). ... 2026-12-11 18:05:50,704 INFO smartmining.watchdog: Moteur lance (PID 8293)
test_kills_frozen_engine (test_misc.Watchdog.test_kills_frozen_engine) ... 2026-12-11 18:05:50,728 INFO smartmining.watchdog: Moteur lance (PID 8299)
Le moteur meurt (sous Linux le mineur est dans une autre session) : le watchdog tue le mineur orphelin. ... 2026-12-11 18:05:52,241 INFO smartmining.watchdog: Moteur lance (PID 8302)
test_restarts_after_crash (test_misc.Watchdog.test_restarts_after_crash) ... 2026-12-11 18:05:52,246 INFO smartmining.watchdog: Moteur lance (PID 8303)
test_private_key_rejected_in_wizard (test_misc.Wizard.test_private_key_rejected_in_wizard) ... ok
test_scripted_setup_stays_in_observation (test_misc.Wizard.test_scripted_setup_stays_in_observation) ... ok
test_algorithm_compatibility_from_readmes (test_sources.CatalogTests.test_algorithm_compatibility_from_readmes) ... ok
test_classification (test_sources.CatalogTests.test_classification) ... ok
test_exclusions (test_sources.EstimateV1Tests.test_exclusions) ... ok
test_inconsistent_api_revenue_excluded (test_sources.EstimateV1Tests.test_inconsistent_api_revenue_excluded) ... ok
test_network_share_guard (test_sources.EstimateV1Tests.test_network_share_guard) ... ok
test_revenue_from_api_with_our_fees (test_sources.EstimateV1Tests.test_revenue_from_api_with_our_fees) ... ok
test_official_pool_endpoints (test_sources.PearlPoolTests.test_official_pool_endpoints) ... ok
test_reference_hashrate_never_prefilled (test_sources.PearlPoolTests.test_reference_hashrate_never_prefilled) ... ok
test_rendered_args_match_documented_srbminer_command (test_sources.PearlPoolTests.test_rendered_args_match_documented_srbminer_command) ... ok
test_auto_falls_back_to_legacy_on_quota (test_sources.QuoteServiceTests.test_auto_falls_back_to_legacy_on_quota) ... 2026-12-11 18:05:52,268 WARNING smartmining.quotes: API v1 indisponible (quota WhatToMine epuise (HTTP 429)) : repli sur coins.json
test_auto_rejected_token_falls_back_without_hammering (test_sources.QuoteServiceTests.test_auto_rejected_token_falls_back_without_hammering) ... 2026-12-11 18:05:52,271 WARNING smartmining.quotes: API v1 indisponible (acces API refuse (HTTP 403 : offre sans acces API ?)) : repli sur coins.json
test_auto_with_token_uses_v1_and_paces_calls (test_sources.QuoteServiceTests.test_auto_with_token_uses_v1_and_paces_calls) ... ok
test_auto_without_token_uses_legacy (test_sources.QuoteServiceTests.test_auto_without_token_uses_legacy) ... ok
test_forced_v1_never_falls_back (test_sources.QuoteServiceTests.test_forced_v1_never_falls_back) ... ok
test_legacy_obsolete_detected (test_sources.QuoteServiceTests.test_legacy_obsolete_detected) ... ok
test_snapshot_roundtrip (test_sources.QuoteServiceTests.test_snapshot_roundtrip) ... ok
test_auth_errors_and_obsolete (test_sources.V1ClientTests.test_auth_errors_and_obsolete) ... ok
test_coins_cached_24h (test_sources.V1ClientTests.test_coins_cached_24h) ... ok
test_documented_requests (test_sources.V1ClientTests.test_documented_requests) ... ok
test_pacing_follows_remaining_quota (test_sources.V1ClientTests.test_pacing_follows_remaining_quota) ... ok
test_quota_headers_and_429_retry_after (test_sources.V1ClientTests.test_quota_headers_and_429_retry_after) ... ok
test_rejected_token_not_retried_but_new_token_is (test_sources.V1ClientTests.test_rejected_token_not_retried_but_new_token_is) ... ok
test_remaining_zero_blocks_without_extra_call (test_sources.V1ClientTests.test_remaining_zero_blocks_without_extra_call) ... ok
test_token_never_logged (test_sources.V1ClientTests.test_token_never_logged) ... ok
Ran 139 tests in 22.045s
OK (skipped=4)
```
