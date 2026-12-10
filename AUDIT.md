# Audit SNIPER PRO V8.0

> Document de la version de référence antérieure. Consulter [l’état de validation de production](ETAT_VALIDATION.md) et [l’audit indépendant de production](AUDIT_PRODUCTION_INDEPENDANT.md) pour cette archive.

## Périmètre et défauts corrigés

L’archive V7.4 contenait onze fichiers. Sept tests de référence passaient, mais ils ne vérifiaient pas les effets d’une vente, les reçus ni la reprise. La revue a examiné le moteur, le reporter, les scripts, le backtest, les tests, les dépendances et la configuration.

| Défaut V7.4 | Correction et preuve locale |
| --- | --- |
| Mise à jour de la position et suppression de l’ordre en plusieurs opérations | Une transaction SQLite règle la signature, la position et les événements. Un test injecte une erreur SQLite et vérifie que la reprise applique la vente une seule fois. |
| Fin de vente écrasée par une ancienne copie en mémoire | La surveillance relit la position sous verrou par mint. Les ventes de mints distincts sont surveillées via des tâches distinctes. |
| Liquidation source perdue pendant un achat | Les intentions persistées survivent au redémarrage. Un test redémarre avec une intention et un achat en attente. |
| Reçu ambigu, expiré ou appartenant à une autre signature | Le moteur contrôle la signature attendue et le payeur, conserve les résultats incertains, cherche le statut historique après expiration et traite séparément les échecs finalisés. |
| Palier partiellement rempli pouvant être vendu une seconde fois | Le moteur persiste la quantité cible et la quantité exécutée. Les tests parcourent les trois paliers et la sortie du solde au trailing stop. |
| Frais et bénéfice intermédiaire difficiles à réconcilier | Le moteur conserve le flux et le coût restant en lamports entiers, alloue le coût aux ventes partielles et journalise les frais d’un échec finalisé. |
| Un ACK RPC pouvait être confondu avec une exécution | Les journaux et le benchmark séparent l’ACK et l’observation du résultat finalisé. |
| Telegram et scripts de service incomplets | Reporter en lecture seule du journal, boîte de commandes séparée, contrôles privés, services distincts, précontrôle et guide Ubuntu. |

Les tests d’intégration utilisent un vrai moteur SQLite et des charges JSON compatibles avec les RPC. Les événements Solana, les réponses Jupiter et les appels Telegram sont simulés. Le test de signature emploie une paire de clés jetable et des réponses RPC locales. [Résultats exécutés](TESTS.txt)

## État par mission

| Mission | Livré et points ouverts |
| --- | --- |
| 1 · Pump.fun | Décodage et cotations natives sur les formats SOL reconnus, construction locale d’instructions exact-in non signées, fallback Jupiter pour les cotations paper. Compatibilité des anciens formats limitée, devises non SOL et variantes avancées exclues. Aucune validation native de bout en bout sur chaîne. |
| 2 · PumpSwap | Découverte du pool canonique après migration, lecture des coffres, cotations natives et construction non signée sur le sous-ensemble pris en charge. Cas d’extensions Token-2022 et cashback limités, autres pools et validation de la continuité live ouverts. |
| 3 · Helius | WebSocket multi-wallet, reconnexion, replay paginé des sorties, démarcation par slot et délai max pour les achats en direct. Filtre par programmes connus et variations de soldes, avec risque de faux négatifs et de transactions composées ambiguës. LaserStream gRPC non intégré. |
| 4 · Soumission | Client RPC persistant, signature locale vérifiée, transaction en attente persistée avant soumission et accusé comparé à la signature. Sender et envoi double non activés. La configuration Sender V7.4 ne composait pas le couple frais/tip requis. Aucun benchmark réseau à Francfort. |
| 5 · Vente | Stops, trois paliers, délai capé, sortie source, quantités entières, reprise des remplissages et erreurs isolées vérifiés en simulation. Estimation à partir du seuil de cotation et des frais configurés. Le routage Jupiter ne garantit pas de liquidité et le changement de route après un échec finalisé reste à valider. |
| 6 · Mémoire | WAL, verrou par fichier SQLite, exclusion des mints détenus à l’inventaire, achats sérialisés, historique à vie et instantané local. Chiffrement quotidien configurable via script et planificateur externe. Déployer une seule instance et une seule base par portefeuille. |
| 7 · Reprise | Règlement idempotent depuis les signatures connues, replay paginé des sorties et détection d’écarts d’inventaire. Pas de reconstruction automatique des ordres dépourvus de signature dans le journal. Un reçu manquant ou incohérent peut nécessiter un rapprochement manuel. |
| 8 · Comptabilité | Quantités atomiques, cash SOL/WSOL, frais totaux confirmés, coût restant et PnL réalisé des positions gérées. Ventilation de rente, commissions, tips, suivi des dépôts/retraits et PnL latent à prix confirmé incomplets. Bases V7.4 partiellement vendues avec coût de revient inconnu. |
| 9 · Telegram | Service autonome, commandes privées et rapports UTC. Rendus et échecs réseau vérifiés avec réponses simulées. Les rapports présentent les champs disponibles dans le journal. Certaines latences et le détail des frais dépendent encore de l’instrumentation de production. |
| 10 · Mesures | Statistiques BUY/SELL des temps journalisés, distribution de l’ACK et de la finalisation observée, échecs et expirations. Aucun délai Mainnet publié, aucune comparaison Sender/RPC, aucune preuve de seuil de 200 ms. |
| 11 · Tests | Backtest événementiel, migrations et pannes modélisées, validation chronologique et métriques. Les tests exécutés couvrent les défauts décrits. L’évaluation hors échantillon sur transactions authentiques et les fixtures capturées en conditions réelles restent ouvertes. |
| 12 · Production | Configuration, installateur et unités, contrôle en lecture seule, guide, migration, restauration et retour arrière. Vérification locale sur Debian et contrôles statiques systemd. Déploiement Ubuntu 24.04 à Francfort, clés de service et validation utilisateur restent à effectuer. L’activation sur VPS requiert une configuration explicite. La validation de production reste ouverte. |

## Accès et données nécessaires pour les validations restantes

- Environnement Ubuntu 24.04 à Francfort, sortie réseau et compte de service.
- Clés Helius et Jupiter pour des sondes en lecture seule, puis abonnement compatible pour le futur test LaserStream. Identifiants Telegram pour vérifier le déploiement du reporter.
- Échantillons historiques authentiques des wallets et des marchés, incluant des migrations et des transactions de vente atypiques.
- Destination privée hors VPS, outil `age` et clé publique pour exercer la sauvegarde externe.
- Portefeuille isolé, limites de dépense et autorisation explicite pour les essais financiers du protocole Mainnet. L’activation dépend également de la fermeture des écarts techniques de cet audit.

[Revue indépendante](AUDIT_INDEPENDANT.md) · [Intégrations officielles](AUDIT_BLOCKCHAIN.md) · [Protocole Mainnet](VALIDATION_MAINNET.md)
