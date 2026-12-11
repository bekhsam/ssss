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
