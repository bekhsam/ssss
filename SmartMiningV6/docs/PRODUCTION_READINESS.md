# Rapport de préparation à la production — V6.0.2

## Verdict : **NON validé pour la production**

Cette version **n'est pas validée pour la production** et ne doit pas être présentée comme telle tant que les deux conditions suivantes ne sont pas remplies :
1. les tests ont **réellement** été exécutés sous **Windows 11** (`TESTS.cmd`, `DIAGNOSTIC.cmd`, parcours ci-dessous) ;
2. le minage a réellement été validé sur la **RTX 3080 Ti** : lecture de la VRAM GDDR6X, arrêts thermiques, Gaming Mode, absence d'orphelins.

**Premier contact avec Windows (V6.0.1, PC cible, Python 3.15) :** la suite a tourné sans aucun échec d'assertion, mais 62 erreurs ont interrompu l'installation. L'extrait transmis montre des erreurs de nettoyage des tests (fichier SQLite encore ouvert). Les causes identifiées sont corrigées en V6.0.2 : la suite est à relancer sous Windows (`INSTALL.cmd`).

Ce qui est établi à ce jour, **sous Linux, sans GPU** :
- 139 tests automatisés, dont 135 réussis et 4 ignorés (API réelles inaccessibles depuis l'environnement de développement) ;
- **25 exécutions répétées sans aucun échec** : démarrage normal, démarrage des sous-processus ralenti de 1, 2 et 5 s, et charge CPU de 2 processus par cœur. Voir `TESTS_RESULTATS.md` ;
- les 3 échecs du contre-audit sont reproduits à l'identique sur l'ancien code, puis corrigés (`CONTRE_AUDIT_V6_0_1.md`) ;
- aucun `ResourceWarning` (descripteur, socket ou base non fermés) sur la suite complète.

Le **mode observation** activé par défaut permet de faire cette validation sans risque : rien n'est miné tant que l'autorisation locale (« J'AUTORISE ») n'a pas été donnée.

## Parcours de validation sur votre PC (environ 2 jours)
| Étape | Action | Critère de réussite |
|---|---|---|
| 1 | `INSTALL.cmd`, sans autoriser le minage | Tests OK, tâche créée, tableau de bord accessible |
| 2 | `TESTS.cmd` | Les 4 tests d'API réelles **réussissent** (sinon, relever l'erreur) |
| 3 | `DIAGNOSTIC.cmd` avec HWiNFO lancé | GPU, VRAM (source hwinfo) et hotspot lus ; source de cotation indiquée (`whattomine-legacy` ou `whattomine-v1`) ; pools joignables, dont `global.pearlfortune.org:8888` si PRL est configuré |
| 4 | `python -m smartmining catalog` | Profils séparés en opérationnels et incomplets (colonne « manque » plausible) ; cryptos détectées cohérentes |
| 5 | Laisser tourner 1 h en observation | Classement cohérent avec le calculateur WhatToMine (± 10 %) |
| 6 | Lancer un jeu en observation | Le badge Gaming Mode passe à ACTIF, puis revient 60 s après la fermeture du jeu |
| 7 | `benchmark --profile …` (sous surveillance) | Hashrate identique à celui de la console du mineur ; VRAM < 90 °C ; pour SRBMiner, aucune option refusée (`--help`) |
| 8 | Autoriser le minage, rester devant le PC 2 h | Shares acceptées, températures stables, aucun processus orphelin après `STOP.cmd` |
| 9 | Tester : lancement d'un jeu, débranchement du câble réseau 5 min, fin de tâche de `pythonw.exe`, mineur tué à la main 7 fois | Arrêt rapide du minage ; reprise automatique ; mineur tué avec le moteur ; **profil bloqué après 6 pannes, sans relance continue** |
| 10 | Redémarrer Windows | Reprise seule après ouverture de session ; un blocage de profil reste actif après le redémarrage |
| 11 | 48 h de fonctionnement avec Telegram | Rapport quotidien reçu ; `/status`, `/profit` et `/unblock` répondent ; aucune alerte inexpliquée |

Une fois ce parcours réussi et consigné, la version peut être considérée comme validée **pour cette machine**. Le RIG de 6 GPU demandera sa propre validation, car le multi-GPU n'est pas encore implémenté.

## État par exigence
| Domaine | État |
|---|---|
| Audit V5 | Fait : plus de 30 défauts, dont 2 bloquants prouvés par des tests |
| Contre-audit V6.0.0 | Fait : 3 tests intermittents reproduits et corrigés ; 6 défauts applicatifs corrigés (cycle de vie des processus, concurrence) (`CONTRE_AUDIT_V6_0_1.md`) |
| Profit switching | Implémenté et testé ; deux interfaces WhatToMine (historique + API v1) ; données réelles **à valider** sur votre connexion |
| Mineurs | SHA-256 à l'installation ; surveillance ; **relances bornées et persistantes** (blocage 1 h puis définitif) ; pool de secours : testés avec un faux mineur réel (sous-processus) |
| PRL (Pearl) | Pool officiel intégré (port 8888) ; commande conforme à l'exemple officiel ; frais, format d'adresse et options d'API SRBMiner **à confirmer** ; benchmark obligatoire |
| Classement détecté / opérationnel / incomplet | Implémenté et testé (tableau de bord, Telegram, diagnostic, `catalog`) |
| Wallets / versements | Validation par checksums testée ; adaptateur de pool à calibrer (`amount_divisor`) |
| Gaming Mode | Logique testée ; sondes Windows **non exécutées** |
| Optimiseur GPU | Limite de puissance testée (commandes simulées) ; désactivé par défaut |
| Sécurité thermique | Testée en profondeur ; VRAM du mineur prise en compte dans le même cycle ; source VRAM réelle (HWiNFO) **à valider** |
| Réseau | Testé (vrais sockets) ; bufferbloat à lancer chez vous |
| Autonomie | Watchdog plafonné, verrou, Job Object, SQLite : testés, sauf la partie Windows |
| Telegram | Testé avec une API simulée ; token réel à valider |
| Tableau de bord | Testé (vrai serveur HTTP, sécurité Host/CSRF) ; capture `dashboard_demo.png` réalisée avec des **données de test** |
| Installateur | Écrit ; **non exécuté** |
| Backtest | Moteur prêt ; données réelles à accumuler |

## Risques résiduels principaux
1. **Une erreur d'API Windows non détectable sous Linux.** Atténuation : chaque sonde Windows est encapsulée. Une sonde qui échoue garde le minage **arrêté** (thermique) ou se désactive seule (gaming, optimiseur).
2. **Unités de l'API WhatToMine v1**, reprises d'un client tiers. Atténuation : les deux garde-fous (part réseau, cohérence revenu/prix) et l'étape 5 du parcours.
3. **Une option SRBMiner refusée pour PRL.** Atténuation : le plantage est détecté et les relances sont bornées, puis le profil est bloqué avec une alerte.
4. **La licence gratuite HWiNFO (12 h).** Atténuation : le capteur figé est détecté et le minage s'arrête.
