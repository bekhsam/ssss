# Guide de diagnostic

Commencez toujours par lancer **`DIAGNOSTIC.cmd`**. Le rapport (sans secrets) est enregistré dans `data\diagnostic_*.txt`. Les journaux se trouvent dans `data\logs\` : `engine.log`, `watchdog.log`, `miner_<profil>.log`.

| Symptôme | Cause probable | Action |
|---|---|---|
| Badge « MODE OBSERVATION » | Minage non autorisé | `SETUP.cmd` → corriger les points en ÉCHEC → taper `J'AUTORISE` |
| « température VRAM (GDDR6X) illisible » | HWiNFO absent, ou mémoire partagée désactivée ou expirée (12 h en version gratuite) | Lancer HWiNFO64, cocher *Shared Memory Support*, le relancer chaque jour ou utiliser la licence Pro |
| « capteur figé » | HWiNFO arrêté ou en pause | Relancer HWiNFO |
| « télémétrie GPU indisponible » | Pilote planté, `nvidia-smi` absent | Redémarrer ; réinstaller le pilote NVIDIA |
| « absente de la source de cotation » | Le nom `coin` ne correspond pas à WhatToMine, ou la crypto n'y est pas listée (PRL ?) | Corriger `coin` avec le nom exact. Sans cotation, aucune estimation n'est inventée |
| « unité incohérente » | Hashrate saisi dans la mauvaise unité | Relancer le benchmark (il enregistre en H/s) |
| « aucune adresse valide » | Adresse rejetée ou non confirmée | `SETUP.cmd`, étape wallets |
| « exécutable du mineur introuvable » | Antivirus (quarantaine) ou chemin erroné | Voir la section Antivirus |
| Mineur « bloqué » en boucle | Pool injoignable, mauvais port, adresse refusée par le pool | Lire `miner_<profil>.log`, tester le pool dans le diagnostic, ajouter un pool de secours |
| « bloqué 1 h après pannes répétées » | Le mineur plante (overclock instable, pilote) | Annuler l'overclock manuel (Afterburner), mettre à jour le pilote |
| Le minage ne reprend pas après un jeu | Un processus du dossier de jeux reste ouvert (lanceur, anti-triche) | Voir le motif dans le tableau de bord ; ajouter l'exécutable à `gaming.ignore_processes` |
| Le minage s'arrête en regardant une vidéo | Plein écran détecté | Ajouter le lecteur à `gaming.fullscreen_ignore` |
| « Power limit refusé » | Tâche lancée sans droits élevés | Relancer `INSTALL.cmd`. L'optimiseur se désactive tout seul sans danger |
| « bloque temporairement (pannes repetees) » | 6 pannes du mineur en 1 h | Lire `data/logs/miner_<profil>.log` ; le profil revient seul après 1 h |
| « bloque DEFINITIVEMENT » | 3 blocages en 24 h : le mineur est défaillant (option refusée, pilote, overclock instable…) | Corriger la cause, puis `/unblock` ou `python -m smartmining unblock`. Aucune relance automatique d'ici là |
| « Source de cotation obsolete » | `coins.json` répond 404/410 ou a changé de format | Saisir un jeton de l'API WhatToMine v1 (`python -m smartmining setup`) |
| « API v1 indisponible … repli sur coins.json » | Quota épuisé (429) ou jeton refusé (401/403) | Rien à faire pour un quota (reprise automatique après `Retry-After`) ; sinon vérifier le jeton |
| Profil « incomplet », colonne « manque » | Liste exacte de ce qui manque : `wallet`, `benchmark`, `mineur`, `pool`, `cotation`, `active`, `bloque`, `profil` | `python -m smartmining catalog` pour la vue complète |
| Telegram muet | Token invalide, chat non autorisé | `SETUP.cmd`, étape Telegram. Le chat doit avoir envoyé `/start` au bot |
| Tableau de bord inaccessible | Moteur arrêté | `START.cmd` ; consulter `watchdog.log` |

## Antivirus
Les mineurs de cryptomonnaies sont souvent classés « PUA/CoinMiner » par Windows Defender, parce que des logiciels malveillants les embarquent. Smart Mining **ne crée aucune exclusion** et ne désactive jamais Defender. Avant d'autoriser un fichier :
1. vérifiez qu'il provient de `miners\<nom>\<version>\`, installé par `install-miner` ;
2. comparez son SHA-256 avec celui affiché à l'installation (`data\miners.json`). Le moteur refuse d'ailleurs de lancer un exécutable modifié ;
3. si vous décidez de l'autoriser, faites-le vous-même dans *Sécurité Windows → Historique de protection*, pour ce fichier précis uniquement.

## Réseau Freebox
`DIAGNOSTIC.cmd` lance un test de **bufferbloat** : la latence est mesurée au repos puis pendant un téléchargement. Notes : A < 30 ms, B < 60 ms, C < 200 ms, D au-delà.
- C ou D : évitez les gros téléchargements pendant le minage et vérifiez les options de QoS de votre modèle de Freebox.
- DNS en échec répété : réglez des DNS publics dans Windows ou dans Freebox OS (Smart Mining ne les modifie pas).
- Wi-Fi uniquement : passez en Ethernet.

## Tests
`TESTS.cmd` lance l'ensemble des tests, puis les tests d'API réelles en lecture seule (WhatToMine, Coinbase, GitHub, 2Miners) depuis votre connexion.
