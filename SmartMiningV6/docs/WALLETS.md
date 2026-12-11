# Wallets et paiements

Smart Mining **ne détient aucun fonds**. Il ne demande, ne stocke et ne transmet aucune clé privée ni aucune phrase de récupération. Il n'effectue aucun transfert, aucun échange et aucune vente. Ce sont les pools qui paient directement l'adresse publique configurée, selon leur propre seuil de paiement.

## Validation des adresses
| Crypto | Vérification | Réseau attendu |
|---|---|---|
| RVN | Base58Check + octet de version (60/122) | Ravencoin mainnet (R…) |
| ETC | Format + checksum EIP-55 (Keccak-256) si l'adresse est en casse mixte | Ethereum Classic (chainId 61) |
| ERG | Base58 + checksum Blake2b-256 + type mainnet | Ergo (9…) |
| BTC | Base58Check / Bech32 / Bech32m | Bitcoin |
| BCH | CashAddr | Bitcoin Cash |
| XEL, CFX, NEXA | Motif uniquement : **confirmation manuelle obligatoire** | Xelis / Conflux Core Space / Nexa |
| PRL et autres | Aucun format connu : ajouter `"format": {"kind":"regex","pattern":"..."}` dans `wallets.PRL`, d'après la documentation officielle du projet, puis confirmer | — |

Une crypto sans adresse valide (ou sans confirmation, lorsque le checksum ne peut pas être vérifié) est **exclue** du classement et n'est jamais minée. Une saisie qui ressemble à une clé privée (64 caractères hexadécimaux) ou à une phrase de récupération (12 mots ou plus) est refusée avec un avertissement.

## Choix du wallet (à vérifier vous-même : les listes de prise en charge évoluent)
- **Wallet natif officiel** de la crypto : la compatibilité est garantie. C'est la solution à privilégier pour RVN, ERG, XEL et PRL.
- **Ledger** : n'utilisez une crypto que si Ledger Live, ou un wallet tiers officiellement compatible Ledger, prend en charge **ce réseau précis**.
- **Trust Wallet** : vérifiez que la crypto **native** est prise en charge, et non un jeton « wrappé » sur un autre réseau. Une adresse ETH/BSC n'est pas une adresse ETC.
- **Binance / Bybit** (adresses de dépôt d'échange) : vérifiez que le dépôt est ouvert sur ce réseau et qu'aucun MEMO/TAG n'est requis. Vérifiez aussi la politique de l'échange sur les dépôts issus du minage. Les adresses de dépôt peuvent changer. Un wallet personnel est plus sûr.

## Suivi
- Soldes, montants immatures, total versé et seuil de paiement : interrogés toutes les 15 min via l'API publique du pool (adaptateur `2miners`, ou `generic` avec des chemins JSON configurables).
- `amount_divisor` : les API renvoient des unités entières. Lancez `DIAGNOSTIC.cmd`, comparez la valeur brute affichée avec le site du pool, puis renseignez le diviseur (par exemple 100000000).
- Chaque nouveau versement (identifiant de transaction) est enregistré une seule fois et notifié sur Telegram. L'historique existant au premier relevé n'est pas notifié.
- Le tableau de bord sépare toujours les **estimations** (en bleu) des **versements confirmés** (en vert).
