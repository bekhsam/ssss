# Revue indépendante de SNIPER PRO

> Document de la version de référence antérieure. Consulter [l’état de validation de production](ETAT_VALIDATION.md) et [l’audit indépendant de production](AUDIT_PRODUCTION_INDEPENDANT.md) pour cette archive.

> Cette revue décrit la livraison initiale. La modification suivante a rendu le mode live configurable pour les essais VPS. Elle ne constitue pas une validation Mainnet.

## Périmètre

La revue a comparé le contenu de l’archive V7.4 aux fichiers de travail. Elle a couvert la réception et la reprise des signaux, les ventes, l’état SQLite, le reporter Telegram, le backtest et l’installation. Elle a aussi rejoué les tests sans réseau ni portefeuille de production. L’archive reçue contient onze fichiers et aucun cahier des charges distinct.

## Constats de la V7.4

- Le moteur écrivait le reçu, la position et l’effacement d’une opération en attente sur plusieurs transactions SQLite. Le traitement courant utilisait l’engagement `confirmed` et la reprise attendait `finalized`. Un échec au mauvais moment pouvait laisser un journal et une position incohérents.
- Une intention de sortie reçue avant le règlement de l’achat restait en mémoire. La déduplication pouvait marquer un signal vu avant son admission ou son traitement. Un palier partiellement exécuté pouvait redemander sa quantité complète.
- Le calcul financier utilisait le flux de trésorerie cumulé. Le rapport Telegram comptait uniquement le PnL des positions clôturées. Le flux de SOL natif omettait les variations de SOL enveloppé et le coût des transactions échouées.
- Le script systemd d’origine exécutait les deux services comme root. Les sept tests de référence passaient, mais ne couvraient ni le cycle complet d’une position ni les scénarios de panne.

## Observations sur les modifications

- Le test de concurrence du moniteur a reproduit une demande de vente de 1 000 unités après une vente concurrente de 200 unités. La relecture de l’état sous verrou par mint a ramené la demande à 800 unités. Le test de régression a ensuite réussi.
- Le moteur conserve les intentions de sortie et les opérations en attente dans SQLite. Les tests de reprise injectent notamment un timeout, une erreur SQLite et un échec de transaction finalisée. La transaction SQLite de règlement supprime la ligne d’attente et écrit la position et les événements de manière atomique. Une exécution partielle consomme la quantité restant au palier.
- Les tests financiers vérifient la répartition entière du coût entre les ventes, y compris les positions ouvertes après vente partielle. Pour une ancienne position partiellement vendue, le prix d’entrée historique en virgule flottante ne suffit pas à reconstruire un coût exact. Le reporter signale cette donnée manquante. Les échecs de vente réduisent le PnL de la position des frais effectivement débités. Les frais sur les achats échoués sont journalisés sans position associée. Les variations de rente font partie du flux de trésorerie.
- Le reporter lit le journal en lecture seule et utilise un fichier de contrôle distinct. Les messages peuvent être rediffusés si Telegram accuse réception avant une panne locale qui empêche la sauvegarde du curseur. L’identifiant d’événement permet de repérer ce cas.
- La sauvegarde en ligne utilise l’API SQLite et contrôle le fichier produit avant remplacement. Elle reste locale et représente un instantané. La destination ne peut plus être le journal actif. Le scénario de restauration sur un hôte Ubuntu avec systemd et des données historiques réelles reste à vérifier.

## Limites avant exploitation réelle

1. **Transaction construite par Jupiter.** La validation du devis et du reçu ne prouve pas l’intention du message avant signature. Valider les programmes et instructions, les tables d’adresses, les comptes débités ou crédités, le montant d’entrée, le minimum de sortie et les frais. Le seuil de cotation seul ne contrôle pas le message compilé.
2. **Intake Helius et marché.** Un signal `processed` peut disparaître sur une branche abandonnée. La heuristique de programmes et variations de soldes ne prouve pas qu’une instruction précise est un swap. Rejouer des exemples officiels et des transactions historiques Pump, PumpSwap et Jupiter, y compris les routes mixtes et les cas de rente et de SOL enveloppé. Les ventes du portefeuille source demandent la fermeture de la position copiée, y compris lorsqu’il vend une fraction.
3. **Réconciliation.** Une position dépend d’une source RPC fiable et de la disponibilité du reçu finalisé. L’historique des ventes est rejoué, tandis que les achats non traités ne le sont pas. Utiliser un portefeuille dédié. Une modification manuelle des soldes ou une base provenant d’un autre environnement nécessite une réconciliation opérationnelle.
4. **Migration et verrouillage.** Le nouveau verrou s’applique au chemin résolu de la base. L’ancien processus V7.4 utilise un verrou distinct. Arrêter V7.4 avant toute réutilisation de sa base. La base V8 conserve le mode et, en mode réel, la clé publique du portefeuille associé.
5. **Latence et plateforme.** Les tests de réception, de pertes de réponse et de finalisation sont simulés. Une mesure réelle exige Helius et Jupiter configurés avec un environnement autorisé et des observations horodatées du signal jusqu’à l’accusé de réception RPC. La finalisation et le taux de succès sont des mesures séparées. La cible de 200 ms reste sans preuve. Aucun ordre réel n’a été envoyé pendant la revue.

## Vérification indépendante

La suite d’origine a réussi **7 tests sur 7**. La suite intégrée a réussi **52 tests sur 52** lors de la dernière exécution de cette revue, sur Debian 13 avec Python 3.12. Le contrôle `pip check` ne signale aucune dépendance cassée. Les vérifications `bash -n` ont réussi pour les deux scripts. Le test du reçu portant une signature inattendue confirme que le moteur conserve l’opération en attente et ne modifie pas la position.

Le contrôle Telegram `sellall` met en pause les achats et enregistre les intentions de sortie en une seule écriture. Les chemins paper et réel contrôlent à nouveau la pause après les appels réseau précédant l’écriture ou la signature. L’activation du mode réel est bloquée dans cette version. Les confirmations opérateur et la validation de la transaction avant signature doivent être vérifiées dans un environnement autorisé avant sa mise en service.

## Dernière passe de revue

La dernière exécution indépendante a réussi **72 tests sur 72**. La reprise paginée garde le curseur d’origine lorsqu’un reçu historique manque ou lorsque le curseur existant est introuvable. Pour une base sans curseur, la reconstruction dépend de l’horodatage de la position et de la profondeur d’historique offerte par le RPC. Un historique tronqué sans erreur explicite peut empêcher de prouver que toutes les ventes intermédiaires ont été relues.

L’aperçu natif construit un message Solana sans signature de portefeuille et appelle uniquement `getLatestBlockhash` puis `simulateTransaction` après lecture des comptes du marché. Les fixtures couvrent les constructions et la simulation du client. L’aperçu n’a pas été exécuté contre Helius avec des comptes réels dans cette revue. Le benchmark agrège les événements SQLite par signature, canal et côté et laisse les tentatives sans preuve de résultat à l’état non résolu. Ses chiffres nécessitent la provenance du journal et ne fournissent aucune preuve de latence Mainnet sur cette archive.
