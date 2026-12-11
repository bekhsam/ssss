# Résultats réels des tests — exécutés le 11/12/2026

Environnement : conteneur Linux 6.18, Python 3.13.18, **sans GPU, sans Windows**. Commande : `python3 -m unittest discover -v -s tests -t tests`.

## Synthèse

- **99 tests : 95 réussis, 0 échec, 4 ignorés** (tests réseau réels, voir ci-dessous).
- Tests d'intégration avec de **vrais sous-processus** (faux mineur exposant une vraie API HTTP), vraie base SQLite, vrai serveur HTTP du tableau de bord, vrais sockets TCP.
- Le code propre à Windows (Job Object, PDH, XInput, DPAPI, HWiNFO réel, PowerShell) **n'a pas pu être exécuté** : aucun test ne le prétend.

| Catégorie demandée | Couverture | Fichier |
|---|---|---|
| Unitaires | profit, switcher, wallets, config, SQLite, télémétrie, optimiseur | test_core, test_components |
| Intégration | moteur complet + faux mineur réel | test_engine |
| API réelles lecture seule | WhatToMine, Coinbase, GitHub, 2Miners : **ignorés ici (proxy 403)**, à lancer avec TESTS.cmd | test_misc.LiveReadOnly |
| Basculement | confirmation, durée minimale, plafond quotidien, pool de secours | test_core.SwitcherTests, test_engine |
| Coupure réseau | transitions hors ligne/en ligne, DNS, cotations périmées | test_components.Network, test_engine |
| Redémarrage | pause persistante, orphelin tué, sessions refermées, état restauré, watchdog | test_engine, test_misc.Watchdog |
| Sécurité thermique | seuils 75/65, 90/80, hotspot, hystérésis, ventilateur | test_components.Thermal, test_engine |
| Télémétrie manquante | nvidia-smi absent, VRAM N/A, capteur figé, probation | test_components, test_engine |
| Données corrompues | JSON WhatToMine invalide, valeurs NaN, config corrompue, base SQLite corrompue | test_core |
| Sécurité wallets | checksums, mauvais réseau, clé privée/phrase refusées | test_core.Wallets, test_misc.Wizard |
| Telegram | autorisation par chat, routage, offset, anti-spam, token masqué | test_components.Telegram |
| Concurrence | 8 threads écrivant en base, verrou d'instance | test_core.DbTests |
| Persistance SQLite | survie à la fermeture, reprise après crash | test_core.DbTests |
| Installation Windows | **non exécutable ici** | — |

## Tests réseau réels (SMARTMINING_LIVE=1)

```
test_2miners_api_live (test_misc.LiveReadOnly.test_2miners_api_live) ... skipped 'API injoignable depuis cet environnement : <urlopen error Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network setting allows this host)>'
test_coinbase_live (test_misc.LiveReadOnly.test_coinbase_live) ... skipped 'API injoignable depuis cet environnement : <urlopen error Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network setting allows this host)>'
test_github_miner_release_live (test_misc.LiveReadOnly.test_github_miner_release_live) ... skipped 'API injoignable depuis cet environnement : HTTP Error 403: Forbidden'
test_whattomine_live (test_misc.LiveReadOnly.test_whattomine_live) ... skipped 'API injoignable depuis cet environnement : <urlopen error Tunnel connection failed: 403 Forbidden (agent proxy: no rule or network setting allows this host)>'

----------------------------------------------------------------------
Ran 4 tests in 0.388s

OK (skipped=4)
```

## Démonstration des défauts V5 (tests V5 originaux : 7/7 « OK », mais sur une structure de données inventée)

```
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
Interprétation : sur des séries aléatoires, la stratégie capte 99,9 % de l'« oracle » avec 0,23 bascule/jour. Cela valide le comportement de l'algorithme, **pas** une rentabilité. Le backtest réel deviendra possible après quelques jours d'enregistrement des cotations.

## Sortie complète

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
ok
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
test_crash_backoff_and_block (test_engine.EngineTest.test_crash_backoff_and_block) ... ok
test_crash_recovery_kills_orphan_and_closes_sessions (test_engine.EngineTest.test_crash_recovery_kills_orphan_and_closes_sessions) ... Mineur orphelin tue : {'pid': 1734, 'exe': '/usr/local/bin/python3', 'profile': 'rvn'}
ok
test_gaming_mode_stops_restores_and_resumes (test_engine.EngineTest.test_gaming_mode_stops_restores_and_resumes) ... ok
test_launch_best_and_measure (test_engine.EngineTest.test_launch_best_and_measure) ... ok
test_missing_telemetry_blocks (test_engine.EngineTest.test_missing_telemetry_blocks) ... ok
test_network_outage_recorded (test_engine.EngineTest.test_network_outage_recorded) ... ok
test_observation_mode_never_launches (test_engine.EngineTest.test_observation_mode_never_launches) ... ok
test_pause_persists_across_restart (test_engine.EngineTest.test_pause_persists_across_restart) ... ok
test_payout_notification (test_engine.EngineTest.test_payout_notification) ... ok
test_stale_quotes_grace_then_stop (test_engine.EngineTest.test_stale_quotes_grace_then_stop) ... Cotations indisponibles : reseau coupe
ok
test_stall_switches_pool (test_engine.EngineTest.test_stall_switches_pool) ... ok
test_switch_after_confirmation (test_engine.EngineTest.test_switch_after_confirmation) ... ok
test_thermal_stop_and_resume (test_engine.EngineTest.test_thermal_stop_and_resume) ... ok
test_vram_never_readable_stops (test_engine.EngineTest.test_vram_never_readable_stops) ... ok
test_vram_only_from_miner (test_engine.EngineTest.test_vram_only_from_miner) ... ok
test_2miners_api_live (test_misc.LiveReadOnly.test_2miners_api_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_coinbase_live (test_misc.LiveReadOnly.test_coinbase_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_github_miner_release_live (test_misc.LiveReadOnly.test_github_miner_release_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_whattomine_live (test_misc.LiveReadOnly.test_whattomine_live) ... skipped 'tests reseau reels : SMARTMINING_LIVE=1'
test_v5_rank_finds_nothing_in_coins_json_structure (test_misc.V5AuditEvidence.test_v5_rank_finds_nothing_in_coins_json_structure) ... ok
test_v5_thresholds_hardcoded (test_misc.V5AuditEvidence.test_v5_thresholds_hardcoded) ... ok
test_v5_vram_na_blocks_forever (test_misc.V5AuditEvidence.test_v5_vram_na_blocks_forever) ... ok
test_clean_exit_stops (test_misc.Watchdog.test_clean_exit_stops) ... 2026-12-11 17:17:34,958 INFO smartmining.watchdog: Moteur lance (PID 1776)
2026-12-11 17:17:34,959 INFO smartmining.watchdog: Moteur arrete proprement.
ok
test_kills_frozen_engine (test_misc.Watchdog.test_kills_frozen_engine) ... 2026-12-11 17:17:34,961 INFO smartmining.watchdog: Moteur lance (PID 1777)
2026-12-11 17:17:35,963 WARNING smartmining.watchdog: Moteur interrompu (moteur fige (1 s sans heartbeat)) : relance dans 10 s
ok
test_restarts_after_crash (test_misc.Watchdog.test_restarts_after_crash) ... 2026-12-11 17:17:36,466 INFO smartmining.watchdog: Moteur lance (PID 1779)
2026-12-11 17:17:36,467 WARNING smartmining.watchdog: Moteur interrompu (sortie code 9) : relance dans 10 s
2026-12-11 17:17:36,468 INFO smartmining.watchdog: Moteur lance (PID 1780)
2026-12-11 17:17:36,469 WARNING smartmining.watchdog: Moteur interrompu (sortie code 9) : relance dans 30 s
2026-12-11 17:17:36,470 INFO smartmining.watchdog: Moteur lance (PID 1781)
2026-12-11 17:17:36,471 WARNING smartmining.watchdog: Moteur interrompu (sortie code 9) : relance dans 60 s
ok
test_private_key_rejected_in_wizard (test_misc.Wizard.test_private_key_rejected_in_wizard) ... ok
test_scripted_setup_stays_in_observation (test_misc.Wizard.test_scripted_setup_stays_in_observation) ... ok

----------------------------------------------------------------------
Ran 99 tests in 23.073s

OK (skipped=4)
exit=0
```
