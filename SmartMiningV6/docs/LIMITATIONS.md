# Limitations restantes (honnêtes)

## Non testé sur matériel réel
- **Aucun test n'a été exécuté sous Windows ni sur une RTX 3080 Ti** : le développement s'est fait dans un conteneur Linux, sans GPU et sans accès à votre PC. Le code propre à Windows (Job Object, PDH, XInput, plein écran, DPAPI, HWiNFO, `install.ps1`, `uninstall.ps1`, scripts `.cmd`) a été écrit d'après les API documentées, mais **n'a jamais été exécuté**. La logique de chaque module est en revanche testée sous Linux avec des sondes injectées et de vrais sous-processus.
- La structure mémoire HWiNFO est testée sur un tampon synthétique construit d'après le SDK, pas sur un HWiNFO réel.
- Les parseurs d'API des mineurs (Rigel, SRBMiner, lolMiner, GMiner) sont tolérants, mais validés uniquement sur des exemples reconstitués. Lors du premier benchmark, comparez le hashrate affiché par le moteur avec celui de la console du mineur.

## Données et API
- WhatToMine (site **et** API v1), Coinbase, 2Miners et l'API GitHub des versions étaient **inaccessibles depuis l'environnement de développement** (proxy) : aucun appel réel n'a abouti ici. Les tests `LiveReadOnly` sont ignorés (voir `TESTS_RESULTATS.md`). À valider avec `TESTS.cmd` et `DIAGNOSTIC.cmd` sur votre connexion.
- **API WhatToMine v1** : champs, unités (hashrate en H/s absolus, revenu en USD) et quotas sont repris d'un client open source, pas de la documentation officielle, qui n'a pas pu être lue. Deux garde-fous (part réseau et cohérence revenu/prix) excluent les valeurs aberrantes. Le prix d'accès et le volume du quota sont inconnus. La remise à zéro du quota est supposée mensuelle.
- `nethash` est supposé exprimé en H/s dans `coins.json`. Une erreur d'unité serait détectée (exclusion si la part réseau dépasse 1 %), mais une erreur d'un facteur inférieur ne le serait pas : comparez une fois l'estimation avec le calculateur du site.
- `amount_divisor` des pools : à fixer manuellement (procédure dans `WALLETS.md`).
- **Pearl** : le pool officiel est intégré. Restent non vérifiés : ses frais (5 % retenus par prudence), le format d'adresse, l'API de versements, la présence de PRL dans WhatToMine et les options d'API de SRBMiner (à confirmer avec `SRBMiner-MULTI.exe --help`).
- La compatibilité algorithme → mineur repose sur les README officiels de Rigel, SRBMiner et lolMiner : une nouvelle version d'un mineur peut ajouter ou retirer des algorithmes.
- Hashrate.no n'est pas intégré : il exige une clé et a un quota, et sa documentation n'a pas été consultée.
- **Aucun backtest historique réel n'est possible au départ** : il n'existe pas d'historique gratuit des revenus GPU. Le moteur enregistre les cotations authentiques dès l'installation. `python -m smartmining backtest` les rejoue, et `--synthetic` est explicitement étiqueté comme une simulation.

## Cycle de vie des processus
- Les tests de cycle de vie (plantage, enfants survivants, blocage du tube, orphelins, watchdog) tournent sous **Linux** (groupes de processus). Le chemin Windows (Job Object, repli `taskkill /T`) est écrit d'après la documentation Win32, mais n'a **pas** été exécuté.
- Si `AssignProcessToJobObject` échoue (processus déjà dans un Job sans « breakaway »), l'arrêt passe par `taskkill /T` : un mineur qui se détacherait de son arbre de processus ne serait alors pas tué automatiquement à la mort du moteur. C'est pourquoi le watchdog tue aussi le mineur enregistré à chaque arrêt anormal du moteur.

## Fonctionnelles
- Session Windows ouverte obligatoire : la détection des jeux, de la manette et du plein écran l'exige. Pour une reprise sans intervention après coupure, il faut l'ouverture de session automatique (compromis de sécurité).
- La fréquence mémoire n'est pas réglable par une interface NVIDIA officielle sous Windows. Seule la limite de puissance est optimisée automatiquement. La mémoire passe éventuellement par des profils MSI Afterburner que vous créez vous-même.
- La reprise de l'optimiseur après redémarrage repart du palier stable sauvegardé. L'overclock mémoire n'est jamais automatique.
- Mono-GPU dans cette version (`gpu_index`). Le RIG de 6 GPU nécessitera un moteur par GPU (ports API et index distincts) ou une évolution multi-GPU : l'architecture le permet, mais ce n'est pas implémenté.
- Gaming Mode : un jeu en fenêtre, hors des dossiers connus, utilisant peu de 3D, peut ne pas être détecté. Ajoutez-le à `game_processes`.
- Le coût de l'électricité est exclu du classement, comme demandé. L'énergie est mesurée (Wh par session).
- Telegram : la commande `/restart` redémarre le mineur, pas le PC.
