# Backtest événementiel

Le moteur relit un fichier JSONL hors ligne. Il ne consulte aucun fournisseur réseau. Les historiques réels sont à exporter avant la simulation. Les captures doivent couvrir les transactions des wallets et les états des pools accessibles au moment de la décision, y compris les migrations et les périodes sans transaction.

```bash
.venv/bin/python backtest.py historique.jsonl \
  --wallet ADRESSE_PUBLIQUE --budget 1000000000 --amount 50000000 \
  --network-fee 105000 --delay 0.2 --slippage 300 --max-hold 600 \
  --out-of-sample-at 1770000000
```

Chaque ligne contient un objet, avec `ts` en secondes Unix et `type` parmi les valeurs suivantes.

| Type | Champs et interprétation |
| --- | --- |
| `transaction` | `signature`, `transaction` avec le résultat `getTransaction` en `jsonParsed`, notamment `meta` et le message. Le décodeur du moteur classe le signal. |
| `pool` | `mint`, `route`, `token_reserve` en unités de base, `sol_reserve` en lamports, `fee_bps` sur l'entrée. Les champs `virtual_token` et `virtual_sol` sont facultatifs. `buy_enabled` et `sell_enabled` valent vrai par défaut. |
| `clock` | Aucun champ supplémentaire. Avance l'horloge pour évaluer la position ou exécuter un ordre retardé. |
| `outage` | `route`, `until` en secondes Unix, et `reason` parmi `program_error`, `network_error`, `expired`. Seul `program_error` débite les frais de l'ordre rejeté. |

Une nouvelle capture du même mint remplace son état marchand. Elle peut indiquer une nouvelle route après migration. L'ordre est planifié avec un délai de copie. À l'exécution, le moteur recalcule la route, la liquidité et le slippage à partir des états disponibles. La valorisation estime la liquidation de la quantité restante. Les réserves réelles plafonnent les sorties. Les réserves virtuelles servent au calcul à produit constant. Une simulation à court intervalle doit inclure des captures et événements d'horloge fréquents pour observer les stop-loss entre deux transactions des wallets suivis.

L'option `--out-of-sample-at` redémarre avec le capital initial et sans position au seuil indiqué. Seuls les derniers états de marché et les incidents encore actifs sont transférés. Fixer les paramètres à partir de la première fenêtre avant de consulter les résultats de la deuxième. Les ordres planifiés après le dernier horodatage figurent dans `unexecuted_orders`. Les métriques Sharpe et Sortino utilisent des rendements journaliers annualisés sur 365 jours. Une métrique indéfinie est représentée par `null`.

Le modèle simule une route SOL par mint et les frais indiqués dans les captures. Il ne reconstitue pas l'ordonnancement du leader, les frais dynamiques exacts ni l'exécution des autres intervenants. Les tests utilisent des transactions Solana de forme représentative construites localement. Un résultat backtest demeure une simulation.

Le format historique reste disponible avec `.venv/bin/python backtest.py prix.csv 0.01`. Le CSV doit contenir `timestamp,price` en SOL par token.
