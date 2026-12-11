# Limitations restantes (honnêtes)

## Non testé sur matériel réel
- **Aucun test n'a été exécuté sous Windows ni sur une RTX 3080 Ti** : le développement s'est fait dans un conteneur Linux, sans GPU et sans accès à votre PC. Le code propre à Windows (Job Object, PDH, XInput, plein écran, DPAPI, HWiNFO, `install.ps1`, `uninstall.ps1`, scripts `.cmd`) a été écrit d'après les API documentées, mais **n'a jamais été exécuté**. La logique de chaque module est en revanche testée sous Linux avec des sondes injectées et de vrais sous-processus.
- La structure mémoire HWiNFO est testée sur un tampon synthétique construit d'après le SDK, pas sur un HWiNFO réel.
- Les parseurs d'API des mineurs (Rigel, SRBMiner, lolMiner, GMiner) sont tolérants, mais validés uniquement sur des exemples reconstitués. Lors du premier benchmark, comparez le hashrate affiché par le moteur avec celui de la console du mineur.

## Données et API
- WhatToMine, Coinbase, 2Miners et l'API GitHub des versions étaient **bloqués par le proxy de l'environnement de développement** : aucun appel réel n'a abouti ici (tests `LiveReadOnly` ignorés, voir `TESTS_RESULTATS.md`). Le format de `coins.json` repose sur la V5 et sur la documentation tierce. À valider avec `TESTS.cmd` sur votre connexion.
- `nethash` est supposé exprimé en H/s. Une erreur d'unité serait détectée (exclusion si la part réseau dépasse 1 %), mais une erreur d'un facteur inférieur ne le serait pas : comparez une fois l'estimation avec le calculateur du site.
- `amount_divisor` des pools : à fixer manuellement (procédure dans `WALLETS.md`).
- Hashrate.no non intégré (clé, quota, documentation non consultée). PRL non coté tant qu'il est absent de la source.
- **Aucun backtest historique réel n'est possible au départ** : il n'existe pas d'historique gratuit des revenus GPU. Le moteur enregistre les cotations authentiques toutes les 5 minutes dès l'installation. `python -m smartmining backtest` les rejoue, et `--synthetic` est explicitement étiqueté comme une simulation.

## Fonctionnelles
- Session Windows ouverte obligatoire : la détection des jeux, de la manette et du plein écran l'exige. Pour une reprise sans intervention après coupure, il faut l'ouverture de session automatique (compromis de sécurité).
- La fréquence mémoire n'est pas réglable par une interface NVIDIA officielle sous Windows. Seule la limite de puissance est optimisée automatiquement. La mémoire passe éventuellement par des profils MSI Afterburner que vous créez vous-même.
- La reprise de l'optimiseur après redémarrage repart du palier stable sauvegardé. L'overclock mémoire n'est jamais automatique.
- Mono-GPU dans cette version (`gpu_index`). Le RIG de 6 GPU nécessitera un moteur par GPU (ports API et index distincts) ou une évolution multi-GPU : l'architecture le permet, mais ce n'est pas implémenté.
- Gaming Mode : un jeu en fenêtre, hors des dossiers connus, utilisant peu de 3D, peut ne pas être détecté. Ajoutez-le à `game_processes`.
- Le coût de l'électricité est exclu du classement, comme demandé. L'énergie est mesurée (Wh par session).
- Telegram : la commande `/restart` redémarre le mineur, pas le PC.
