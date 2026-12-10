# LaserStream gRPC

Pour un VPS à Francfort, renseigner l’URL `https://laserstream-mainnet-fra.helius-rpc.com` dans `LASERSTREAM_ENDPOINT`. `LASERSTREAM_API_KEY` permet d’utiliser une clé distincte. Sans cette variable, le client utilise `HELIUS_API_KEY`. Laisser `LASERSTREAM_ENDPOINT` vide pour choisir directement le flux WebSocket. La documentation Helius consultée indique que LaserStream Mainnet exige un forfait Business ou Professional. Vérifier le droit d’accès du projet avec le précontrôle réseau. [Conditions Helius](https://www.helius.dev/docs/laserstream/grpc)

Le client ouvre une seule connexion gRPC TLS vers un domaine régional Helius officiel et transmet la clé dans la métadonnée `x-token`. Il filtre les transactions réussies et hors vote pour l’ensemble des wallets en un seul appel `geyser.Geyser/Subscribe`, au niveau `processed`. Les programmes et comptes chargés par les tables d’adresses v0 sont résolus directement à partir de la métadonnée gRPC. Le décodeur produit le même sous-ensemble de données que la source WebSocket. Les appels gRPC inactifs plus de 20 secondes sont fermés pour permettre la reconnexion. La clé reste absente des erreurs générées par ce module.

La reprise utilise le rattrapage paginé des ventes du moteur. Le client gRPC expose aussi un paramètre facultatif `from_slot`. Toute mise à jour provenant d’un appel ouvert avec ce paramètre est traitée comme historique. La fonction ne déduit aucun point de bascule entre replay et direct en l’absence d’un marqueur fourni par le serveur. Le premier message transactionnel reçu avant la fin de l’initialisation est également marqué historique.

## Contrat et tests

Les deux fichiers `.proto` sont copiés à la révision `2a6d58da22f173fd82a63a97c77baaca3b41e015` du SDK Helius. La licence amont figure dans `LASERSTREAM_PROTO_LICENSE`. Les modules Python générés correspondants sont livrés avec le client. Pour les régénérer, lancer dans un environnement de développement distinct avec `grpcio-tools==1.82.1`.

```bash
python -m grpc_tools.protoc -I. --python_out=. geyser.proto solana-storage.proto
```

```bash
.venv/bin/python -m unittest -v test_laserstream
LASERSTREAM_LOCAL_GRPC_TEST=1 .venv/bin/python -m unittest -v test_laserstream
```

Les tests couvrent le codage binaire du contrat officiel, les CPI, les tables d’adresses v0, les transactions invalides, le filtre multiwallet, la réponse aux pings et la fermeture du flux. Le deuxième appel ajoute un serveur gRPC local sur socket Unix et vérifie la propagation d’une déconnexion. Il exige l’accès aux sockets Unix. Vérifier l’abonnement et la souscription réelle en mode observe avant toute mesure de performance sur le VPS.

- [LaserStream gRPC et régions](https://www.helius.dev/docs/laserstream/grpc)
- [Contrat de souscription](https://www.helius.dev/docs/api-reference/laserstream/grpc/subscribe)
- [Garanties de livraison et reprise](https://www.helius.dev/docs/laserstream/delivery-guarantees)
- [Définitions et licence du SDK](https://github.com/helius-labs/laserstream-sdk/tree/2a6d58da22f173fd82a63a97c77baaca3b41e015)
