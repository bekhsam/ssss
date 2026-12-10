# Audit de couverture des tests

Les tests lancés sur Python 3.12.14 et Linux x86_64 utilisent des portefeuilles générés pour les essais, des réponses RPC simulées et des bases SQLite temporaires. Le scénario gRPC local échange des messages Protobuf sur un socket Unix.

| Périmètre | Preuves locales | Limites de la preuve |
| --- | --- | --- |
| Réception et concurrence | 1 000 signaux directs déclenchent un seul achat et une seule vente par mint sur quatre mints. Les quatre ventes atteignent leur cotation sans s’attendre. Un second scénario de 1 000 notifications teste le plafond de 100 workers et la conservation de la sortie d’une position pendant la saturation, suivie d’une reprise. Déduplication de signatures, replay des sorties et rejet des anciens achats. | Les notifications proviennent de fixtures. Le taux de filtrage sur des flux Mainnet doit être mesuré. |
| Arrêt brutal et SQLite | Un processus enfant prépare et signe une enveloppe factice, écrit le pending, puis attend dans l’adaptateur d’envoi simulé. Une autre instance échoue sur le verrou. Un essai distinct vérifie l’exclusion du même portefeuille sur deux bases différentes, puis la libération du verrou. Après `SIGKILL`, la position est réconciliée exactement une fois. `SQLITE_FULL` est produit par une limite réelle de pages pendant l’écriture du pending et pendant le règlement. L’envoi est absent dans le premier cas. Dans le second, le pending est conservé et le règlement réussi après rétablissement. La restauration d’une sauvegarde avec une vente et une sortie pendantes est testée. | Le test du disque exerce SQLite au niveau de la limite de pages. Un arrêt machine, un volume physique saturé et une restauration distante demandent des essais d’infrastructure. |
| Exécution et ambiguïté | Signatures solders, ACK exact, ACK divergent, ACK perdu, blockhash expiré, statut connu sans reçu, reçu d’une autre signature et échec finalisé avec frais. Le rejet de simulation empêche l’écriture du pending et la soumission. Les tests Sender comparent les octets transmis aux adaptateurs concurrents et l’origine de l’ACK. | Les routes, les confirmations et la propagation réelles nécessitent les services et le portefeuille autorisés. |
| Vente et finance | Les trois paliers, le stop suiveur, la clôture du reliquat, le solde de coût exact en lamports, le sous-remplissage après redémarrage, la vente malgré une autre position pendante et le débit des frais après échec sont exercés. Les tests comptables examinent les flux SOL et wSOL, les frais et la rente. | Les résultats de comptabilité s’appuient sur les reçus de test. L’attribution des frais à partir des entrées Mainnet doit être rapprochée de reçus représentatifs. |
| Contrôles pré-achat et prévente | L’essai utilise les comptes binaires de jeton, une simulation non signée, un contexte de slot et une limite de frais. Les écarts de solde, le dépassement de dépense, le seuil de sortie, le solde de réserve, l’autorité de gel et les extensions de transfert non prises en charge sont rejetés dans les cas testés. | Une simulation vérifie un instantané. Le marché, les comptes et les frais peuvent évoluer avant exécution. |
| Opérations | Commandes Telegram authentifiées, code de liquidation à usage unique, reprise du curseur, pause pendant cotation/construction, contrôles non rejoués, erreurs Telegram et journal en lecture seule. Des tests couvrent les scénarios d’installation, de précontrôle et de restauration présents dans la suite. | La réception Telegram réelle, les services systemd et les déploiements sur le VPS cible suivent le protocole de validation. |
| Latence | Les horodatages et statistiques sont vérifiés sur une simulation et des journaux de test. | Le critère inférieur à 200 ms concerne la réception et l’ACK d’un transport de production. Les latences simulées restent hors de cet échantillon. |

Commande locale depuis le dossier du projet après installation des dépendances.

```bash
.venv/bin/python -m unittest -v
LASERSTREAM_LOCAL_GRPC_TEST=1 .venv/bin/python -m unittest -v \
  test_laserstream.LaserStreamTests.test_real_grpc_transport_over_local_socket
```

Le test gRPC opt-in requiert la permission de créer un socket Unix dans un répertoire temporaire. Dans l’environnement restreint, l’essai séparé avec permission locale a réussi. Le relevé livré avec l’archive donne les résultats de la suite finale.
