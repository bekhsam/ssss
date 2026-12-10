# Protocole d’essai Mainnet contrôlé

1. Installer sur le VPS Ubuntu 24.04 à Francfort. Utiliser un compte système dédié, un portefeuille réservé au test et des clés Helius et Jupiter dans un fichier `.env` de mode `0600`. Laisser les services de copy trading arrêtés pendant le smoke test. Vérifier la restauration d’un instantané avant d’alimenter le portefeuille.
2. Exécuter le précontrôle réseau en lecture seule et vérifier le flux en mode observe. LaserStream Francfort exige l’abonnement Helius compatible. Pour comparer Sender et RPC, vérifier l’accès Gatekeeper SWQoS séparément. [Configuration](LASERSTREAM.md)
3. Choisir explicitement le mint, le public du portefeuille et le montant en lamports. Simuler l’achat sans signature. Le programme contrôle une cotation inverse, puis simule le message d’achat du portefeuille spécifié. Une liquidation réelle exige un jeton détenu par le portefeuille.

```bash
.venv/bin/python mainnet_smoke_test.py --mint ADRESSE_MINT --wallet ADRESSE_PUBLIQUE --lamports 1000000
```

4. Sur le VPS, après inspection de la sortie et vérification du portefeuille, définir `LIVE_VALIDATION_ACK=YES` dans `.env`. Le montant d’achat lui-même est limité à 50 000 000 lamports dans le smoke test. L’enveloppe affichée ajoute le plafond d’écart et de frais des deux transactions. La partie d’écart est vérifiée lors de la simulation et dépend de l’état observé.

```bash
.venv/bin/python mainnet_smoke_test.py --mint ADRESSE_MINT --lamports 1000000 --live
```

5. Le programme exige la phrase exacte `I ACCEPT A REAL MAINNET BUY AND SELL` avant tout nouvel envoi. Il utilise un journal SQLite séparé, attend les reçus finalisés, puis affiche les montants et délais journalisés. Si une signature reste incertaine, conserver le journal et relancer avec le même mint pour rapprocher l’état avant tout nouvel ordre. Un portefeuille avec des jetons personnels de ce mint échoue au contrôle. Pour les notifications, lancer le reporter séparément avec `MODE=live` et `SNIPER_DB_PATH` dirigé vers le journal du smoke, et des chemins Telegram distincts du bot permanent.
6. Revoir sur Solscan et via RPC les signatures, frais, quantités, timings et solde net. Faire des essais séparés par famille de routes. Effectuer un test dédié de migration et de disparition de liquidité avant tout mode automatique continu.
7. Mesurer un échantillon depuis Francfort en séparant BUY, SELL, ACK et finalisation. Documenter les tailles d’échantillon, erreurs et expirations. Si l’ordre est incertain, l’expiration et le statut historique doivent être contrôlés avant remplacement.
