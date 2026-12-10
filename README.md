# SNIPER PRO V8.1

**V8.1 : trois défauts bloquants trouvés par simulation Mainnet et corrigés. Voir [Corrections V8.1](CORRECTIONS_V8_1.md).**

Version issue de la V7.4. `observe` journalise les signaux et `paper` exécute des transactions simulées à partir de cotations. Le mode par défaut reste `observe`. Le mode `live` peut être activé explicitement sur le VPS pour un essai avec Pump.fun, PumpSwap ou Jupiter, via le RPC Helius et Sender en option. Les validations externes restent ouvertes. 

## Installation

Sur Ubuntu 24.04, extraire l’archive dans le répertoire du compte de service et exécuter les commandes suivantes. Le guide détaille les prérequis, la configuration, systemd, la sauvegarde, la restauration et le retour arrière. [Guide d’installation](INSTALLATION.md)

```bash
bash install.sh
chmod 600 .env
# Renseigner Helius et les adresses de suivi dans .env avant le précontrôle.
.venv/bin/python preflight.py
.venv/bin/python -m unittest discover -v
# Contrôle Mainnet en lecture seule des routes natives (aucune clé, aucun envoi) :
.venv/bin/python mainnet_simulation_check.py --helius
bash service-install.sh
systemctl --user start sniper-v8.service
```

Démarrer `sniper-v8-reporter.service` après configuration de Telegram. Les commandes de gestion exigent un identifiant utilisateur autorisé et un chat privé. `/pause` suspend les achats. `/sellall` demande un code, suspend les achats jusqu’à `/resume` et crée une intention de sortie pour les positions gérées et les achats en attente.

Arrêter la V7.4 avant de migrer ses fichiers SQLite. Conserver un instantané cohérent de chaque base et ses journaux associés. Les modes ont des bases séparées. La base conserve les mints déjà achetés, y compris les positions fermées.

## Exécution et récupération

Le moteur programme des ventes par position. Une vente du portefeuille suivi, même partielle, déclenche la sortie totale de la position copiée. Les intentions de sortie et les signatures en attente survivent au redémarrage. Un reçu finalisé applique les quantités, le flux SOL, les frais et l’avancement du palier dans une transaction SQLite. Un ordre incertain bloque un nouvel ordre sur le même mint.

En paper, `NATIVE_PAPER_QUOTES=YES` tente les cotations des marchés SOL pris en charge, puis utilise Jupiter si le marché natif est indisponible. Le montant paper reste une simulation du prix de cotation. Les métriques des reçus réels utilisent les variations de SOL et de WSOL, frais et variations de rente compris. La comptabilité historique partielle peut manquer de coût de revient si les anciennes données ne l’ont jamais enregistré.

```bash
.venv/bin/python benchmark.py v7_paper.db
.venv/bin/python backtest.py --help
.venv/bin/python native_preview.py --help
```

Le benchmark sépare les achats, les ventes, l’acceptation RPC et la finalisation observée. La sortie est vide lorsqu’aucune mesure correspondante n’est journalisée. [Format et hypothèses du backtest](BACKTEST.md)

En live, la cotation du solde restant utilise le minimum estimé moins les coûts réseau et le tip configurés. Le ratio pilotant les paliers compare ce montant net par unité détenue au prix d’entrée tout compris par unité initiale. La performance totale estime le flux cumulé de toutes les opérations de la position plus la liquidation nette du solde. Les seuils de décision sont rationnels et les tailles de palier sont calculées sur la quantité initiale en unités entières. Dans le cas d’une quantité très petite, au moins une unité est vendue à un palier. Plusieurs paliers franchis sont exécutés successivement après règlement de chacun.

La commande `native_preview.py` utilise une adresse publique et simule un message non signé via Helius. Elle distingue une route absente d’une simulation rejetée. Elle ne contient aucune méthode de diffusion.

## Sauvegarde chiffrée hors du VPS

Le moteur produit un instantané SQLite local toutes les cinq minutes. Installer `age`, monter une destination externe privée, puis planifier une commande quotidienne via systemd ou cron. Générer la paire de clés hors du VPS et conserver la clé de déchiffrement séparément.

```bash
./encrypted_backup.sh backups/paper.db /mnt/sauvegardes-sniper "$SNIPER_AGE_RECIPIENT"
```

La commande vérifie l’intégrité de l’instantané, chiffre vers la clé publique `age` et publie le fichier daté après succès. La restauration commence par un déchiffrement dans un dossier privé et un `PRAGMA integrity_check`, puis suit la procédure d’arrêt et de restauration du guide d’installation.

## État de validation

- [Corrections V8.1 et preuves Mainnet](CORRECTIONS_V8_1.md)
- [État de validation et limites](ETAT_VALIDATION.md)
- [Audit indépendant de production](AUDIT_PRODUCTION_INDEPENDANT.md) et [audit des tests](AUDIT_TESTS.md)
- [Benchmark](BENCHMARK.md) et [couverture](COUVERTURE.txt)
- [Configuration LaserStream](LASERSTREAM.md)
- [Intégrations blockchain et sources officielles](AUDIT_BLOCKCHAIN.md)
- [Résultats réellement exécutés](TESTS.txt)
- [Protocole de validation Mainnet](VALIDATION_MAINNET.md)
