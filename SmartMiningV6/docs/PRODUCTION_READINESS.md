# Rapport de préparation à la production

## Verdict : prêt pour une **validation sur votre PC**, pas encore pour un fonctionnement sans surveillance

Le logiciel est complet, sans placeholder, et testé (95 tests réussis sous Linux). Il n'a cependant jamais tourné sous Windows ni sur une RTX 3080 Ti. Le **mode observation** activé par défaut permet de le valider sans risque.

## Parcours de validation recommandé (environ 2 jours)
| Étape | Action | Critère de réussite |
|---|---|---|
| 1 | `INSTALL.cmd`, sans autoriser le minage | Tests OK, tâche créée, tableau de bord accessible |
| 2 | `TESTS.cmd` | Les 4 tests d'API réelles **réussissent** (sinon : relever l'erreur) |
| 3 | `DIAGNOSTIC.cmd` avec HWiNFO lancé | GPU, VRAM (source hwinfo) et hotspot lus ; WhatToMine et Coinbase OK ; pools joignables |
| 4 | Laisser tourner 1 h en observation | Classement cohérent avec le calculateur WhatToMine (± 10 %) |
| 5 | Lancer un jeu en observation | Le badge Gaming Mode passe à ACTIF, puis revient 60 s après la fermeture du jeu |
| 6 | `benchmark --profile rvn-rigel` (sous surveillance) | Hashrate identique à la console du mineur ; VRAM < 90 °C |
| 7 | Autoriser le minage, rester devant le PC 2 h | Shares acceptées, températures stables, aucun processus orphelin après `STOP.cmd` |
| 8 | Tester : lancement d'un jeu, débranchement du câble réseau 5 min, fin de tâche de `pythonw.exe` | Arrêt rapide du minage, reprise automatique, mineur tué avec le moteur, relance par le watchdog |
| 9 | Redémarrer Windows | Reprise seule après ouverture de session |
| 10 | 48 h de fonctionnement avec Telegram | Rapport quotidien reçu ; `/status` répond ; aucune alerte inexpliquée |

## État par exigence
| Domaine | État |
|---|---|
| Audit V5 | Fait : 30+ défauts, dont 2 bloquants prouvés par des tests |
| Profit switching | Implémenté et testé ; données réelles **à valider** sur votre connexion |
| Mineurs | Installation vérifiée par SHA-256, surveillance, blocages, pool de secours : testés avec un faux mineur réel |
| Wallets / versements | Validation par checksums testée ; adaptateur de pool à calibrer (`amount_divisor`) |
| Gaming Mode | Logique testée ; sondes Windows **non exécutées** |
| Optimiseur GPU | Limite de puissance testée (commandes simulées) ; désactivé par défaut |
| Sécurité thermique | Testée en profondeur ; source VRAM réelle (HWiNFO) **à valider** |
| Réseau | Testé (vrais sockets) ; bufferbloat à lancer chez vous |
| Autonomie | Watchdog, verrou, Job Object, SQLite : testés sauf la partie Windows |
| Telegram | Testé avec une API simulée ; token réel à valider |
| Tableau de bord | Testé (vrai serveur HTTP, sécurité Host/CSRF) ; capture `dashboard_demo.png` réalisée avec des **données de test** |
| Installateur | Écrit ; **non exécuté** |
| Backtest | Moteur prêt ; données réelles à accumuler |

## Risques résiduels principaux
1. Une erreur d'API Windows non détectable sous Linux. Atténuation : chaque sonde Windows est encapsulée, et une sonde qui échoue garde le minage **arrêté** (thermique) ou se désactive seule (gaming, optimiseur).
2. Une mauvaise unité de `nethash` sur certaines cryptos. Atténuation : garde-fou de part réseau, étape 4 du parcours.
3. La licence gratuite HWiNFO (12 h). Atténuation : le capteur figé est détecté et le minage s'arrête.
