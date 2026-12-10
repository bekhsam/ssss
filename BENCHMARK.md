# Benchmark disponible

La livraison ne contient aucune mesure de latence d’ordre Mainnet. Les délais issus des tests concernent des doublures locales. Le test socket gRPC mesure un chemin de transport local et n’établit aucun délai de soumission d’ordre.

```bash
.venv/bin/python benchmark.py /chemin/prive/v7_live.db
```

Le script ouvre SQLite en lecture seule. Il regroupe les événements par signature et classe les premiers ACK concordants par transport. Un envoi en parallèle avec Sender et RPC ne représente qu’une tentative. Il affiche la taille d’échantillon, le minimum, le maximum, la moyenne, P50/P95/P99, les échecs finalisés, les expirations et les signatures non résolues. Les opérations rejetées avant la persistance du message ne font pas partie des tentatives de soumission.

Les temps sont exprimés en millisecondes. `ack_ms` mesure le délai monotone jusqu’à l’ACK concordant. `confirmed_ms` mesure le délai jusqu’à l’observation du résultat finalisé par le RPC et sa récupération par interrogation périodique. Il inclut le délai de cette interrogation. Une reprise dans un autre processus peut récupérer les montants exacts avec une durée inconnue. Les temps de vérification des ATAs en simulation et de règlement sur chaîne restent distincts.

La construction, la lecture de l’inventaire, la cotation inverse, la simulation et les écritures WAL sont sur le chemin critique. Le cache de blockhash à durée courte, le gRPC, les connexions persistantes et la construction native réduisent certaines requêtes, mais il n’existe pas ici de preuve de passage sous 200 ms. [Protocole Mainnet](VALIDATION_MAINNET.md)
