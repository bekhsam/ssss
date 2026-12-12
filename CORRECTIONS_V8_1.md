# Corrections V8.1 : constats réels et preuves

Cette version corrige la V8.0 à partir de **simulations réelles sur le Mainnet Solana** des transactions que le bot construit lui-même, en lecture seule : aucune clé privée chargée, aucune signature, aucune diffusion (`simulateTransaction` avec `sigVerify=false` sur des wallets publics). La V8.0 n'avait jamais été confrontée au Mainnet (« simulations authentifiées encore ouvertes » dans son état de validation). C'est là que se trouvaient les défauts bloquants.

Reproduire les preuves :

```bash
.venv/bin/python mainnet_simulation_check.py            # RPC public, lecture seule
.venv/bin/python mainnet_simulation_check.py --helius   # avec HELIUS_API_KEY
SNIPER_MAINNET_TESTS=1 .venv/bin/python -m unittest test_mainnet_simulation
```

## Défauts bloquants corrigés

| # | Défaut | Effet en V8.0 | Preuve et correction |
| --- | --- | --- | --- |
| 1 | `simulateTransaction` renvoie un compte fermé ou jamais créé sous la forme d'un compte système vide à 0 lamport, et non `null`. `token_units` le traitait comme un compte « gelé ou inattendu ». | **Tous les achats live rejetés** avant signature : chaque achat crée puis ferme un compte WSOL temporaire (route native comme Jupiter). | Observé sur le Mainnet. `trade_safety.is_absent` reconnaît ce cas. Un compte vide financé ou appartenant à un autre programme reste refusé. Tests : `test_mainnet_reports_closed_accounts_as_empty_system_accounts`, `test_funded_or_foreign_empty_account_is_not_treated_as_absent`. |
| 2 | Les destinataires de frais de buyback listés dans `Global` appartiennent au programme de frais Pump (`pfeeUxB6…`). Le bot exigeait un compte du System Program. | **Route native Pump.fun indisponible pour 100 % des jetons** en bonding curve : repli systématique sur Jupiter, plus lent et plus cher. | Compte lu sur le Mainnet. Propriétaire System ou programme de frais accepté, tout autre refusé. Test : `test_pump_buyback_recipient_owned_by_fee_program_is_accepted`. |
| 3 | 37 transactions Pump.fun sur 40 échantillonnées sont au format **version 1** (SIMD-0385). Le bot demandait `maxSupportedTransactionVersion: 0`. | Le RPC rejette `getTransaction` pour ces transactions : rattrapage d'historique en échec en boucle et signaux des wallets copiés perdus. | `MAX_TRANSACTION_VERSION = 1` partout (abonnement, rattrapage, reçus, précontrôle). Le format jsonParsed v1 est identique pour le décodeur. Frais v1 lus dans `transactionConfig.priorityFee`. Fixtures réelles `pump_v1_buy_mainnet.json` et `pump_v1_sell_mainnet.json` et tests associés. |

Après correction : **8/8 simulations Mainnet acceptées** par la vérification de sécurité du bot, couverture complète achat et vente totale sur Pump.fun et PumpSwap. Les quantités achetées simulées égalent le calcul du bot, à l'unité près, quand l'état du marché n'a pas bougé entre la cotation et la simulation. Le pipeline complet `mint_policy` → inventaire → `build_trade` (contrôle de revente, compilation, simulation) a aussi été exécuté sur le Mainnet jusqu'à la signature exclue, en achat et en vente.

## Autres corrections

| Domaine | Avant | Après |
| --- | --- | --- |
| Helius Sender | Seul `beta.helius-rpc.com` accepté. | Endpoint du SDK officiel Helius `https://mainnet.helius-rpc.com/fast` accepté, avec le palier SWQoS seul (tip ≥ 5 000 lamports) et Sender Max (tip ≥ 0,001 SOL). `beta` reste accepté. Comptes de tip vérifiés contre le SDK. |
| Dust griefing | N'importe qui peut envoyer des jetons d'un mint détenu sur le wallet. Ce surplus bloquait la vente de la position et tous les achats. | Seul un déficit bloque. Le surplus est signalé une fois, sans blocage. Les ventes exigent au moins la quantité gérée sur le compte associé et vendent exactement cette quantité. |
| Loyer des comptes | Chaque achat immobilisait ~0,002 SOL de loyer jamais récupéré (≈ 4 % d'une position de 0,05 SOL). | Une vente native du solde complet ferme le compte de jeton dans la même transaction. Vérifié par simulation Mainnet sur Pump.fun et PumpSwap. |
| Règlement | Reçus attendus au niveau `finalized`, scrutés toutes les 5 s : ~15–20 s sans stop ni sortie après chaque ordre. | `SETTLEMENT_COMMITMENT=confirmed` par défaut et scrutation chaque seconde pendant un ordre en attente. `finalized` reste disponible. |
| Reconnexion | Le délai de reconnexion doublait sans jamais revenir à 1 s : jusqu'à 30 s d'aveuglement à chaque micro-coupure. | Remise à 1 s après une connexion saine d'une minute. |
| Rattrapage | Sans position ouverte, parcours de tout l'historique du wallet jusqu'au curseur. | Le curseur avance directement. Une position ouverte garde le contrôle strict d'écart d'historique. |
| Mode paper | Aucun frais réseau : résultats simulés surévalués. | Chaque transaction simulée paie frais de base, priorité et tip comme en live (`PAPER_NETWORK_COSTS=YES`). |

## Flux standard pour le forfait Helius Developer

Le flux d'origine, `transactionSubscribe` (Enhanced WebSockets), exige le forfait Helius **Business** selon le SDK officiel. Avec le forfait Developer, l'abonnement est refusé et la V8.0 ne recevait aucun signal.

`SIGNAL_FEED=auto`, la valeur par défaut, tente d'abord `transactionSubscribe`. En cas de refus, le bot bascule définitivement sur le flux standard et le journalise. Le flux standard, disponible sur tous les forfaits, ouvre un `logsSubscribe` par wallet au niveau `processed`. Il écarte les transactions échouées ou sans programme de swap, lit la transaction confirmée avec `getTransaction`, puis la passe au même décodeur. Le délai de fraîcheur des achats reste compté depuis la première notification.

Preuve : 150 s de flux Mainnet réel sur trois wallets actifs. Le bot a basculé seul sur le flux standard, puis a reçu 541 transactions, dont 382 trades reconnus et journalisés. Coût : une lecture RPC par transaction détectée. Avec des wallets très actifs (≈ 3,6 par seconde dans ce test), le quota du forfait Developer peut s'épuiser dans le mois. Le flux standard ajoute aussi l'attente de la confirmation : l'objectif de 200 ms n'est pas atteignable avec ce forfait.

## Limites restantes, à connaître

- **Jupiter** n'a pas pu être testé ici, faute de clé API. La route Jupiter reste nécessaire pour les jetons hors Pump.fun et PumpSwap et pour les cas non pris en charge nativement, comme les jetons « cashback ». Lancer `preflight.py --network` avec la clé sur le VPS.
- Les wallets qui tradent via un coffre de programme (PDA) ne sont pas copiables : le signataire ne détient pas les jetons. Ce cas a été observé sur le Mainnet.
- Une vente au niveau `processed` peut être annulée sur un fork. Le bot copie ce signal, comme en V8.0.
- Les mesures de latence (objectif < 200 ms) dépendent du VPS, de l'abonnement Helius et du transport. Elles restent à mesurer sur place.
- Aucun ordre réel n'a été signé ni diffusé pendant ces travaux. Avant d'engager des fonds, suivre [le protocole de validation Mainnet](VALIDATION_MAINNET.md) avec un petit montant.
