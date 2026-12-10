# Installation et exploitation sur Ubuntu 24.04

## Préparer le serveur

Utiliser un compte dédié sans droits administrateur pour le moteur et le reporter. Depuis une session administrateur, installer les paquets système et préparer le compte.

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv ca-certificates unzip sqlite3 nano
sudo adduser --disabled-password --gecos "" sniper
sudo loginctl enable-linger sniper
timedatectl status
```

Si le serveur ne possède pas déjà un client NTP, activer la synchronisation avec `sudo timedatectl set-ntp true`. La commande `timedatectl show -p NTPSynchronized --value` doit ensuite afficher `yes`. Sur un fournisseur qui gère l’horloge, suivre sa configuration NTP. Effectuer les commandes suivantes depuis une session ouverte avec le compte `sniper`.

## Installer et contrôler

Extraire l’archive dans un dossier privé. Entrer dans le dossier contenant `install.sh`. Le script installe les versions de bibliothèques prévues pour Python 3.12 dans `.venv` et crée le fichier de configuration avec des permissions `0600`. Lorsque `.env` existe, son contenu est conservé.

```bash
umask 077
bash install.sh
nano .env
.venv/bin/python -m unittest discover -v
.venv/bin/python preflight.py
.venv/bin/python preflight.py --network
```

Commencer avec `MODE=observe`. Configurer la clé Helius et la liste des portefeuilles à suivre. Renseigner la clé Jupiter avant de passer à `MODE=paper`. Garder la clé privée vide pendant ces deux phases. Le mode papier utilise les cotations, enregistre des opérations simulées et conserve une base distincte. Prévoir des chemins privés distincts par mode lorsque `SNIPER_DB_PATH`, `SNIPER_CONTROLS_PATH` ou `TG_CURSOR_PATH` sont explicites.

Le précontrôle réseau demande la version RPC, vérifie l’abonnement WebSocket et, si une clé Jupiter est définie, lit une cotation SOL/USDC. Si LaserStream est configuré, il ouvre et ferme un abonnement de lecture. Il vérifie la forme de l’URL Sender et du pourboire localement. Un Sender configuré utilise l’URL officielle `https://mainnet.helius-rpc.com/fast`, un tip conforme au palier (SWQoS seul ou Sender Max) et des frais de priorité non nuls. Si Telegram est configuré, il vérifie l’identité du bot et l’accès au chat. Le précontrôle n’envoie aucun ordre ni message Telegram.

Le fichier livré démarre en observation et conserve `LIVE_VALIDATION_ACK=NO`. Le démarrage de `sniper-v8.service` avec `MODE=live` et `LIVE_VALIDATION_ACK=YES` peut déclencher des ordres réels automatiquement. Réaliser les contrôles et les étapes d’autorisation avant l’activation. [Protocole Mainnet](VALIDATION_MAINNET.md)

## Services utilisateur indépendants

```bash
bash service-install.sh
systemctl --user start sniper-v8.service
systemctl --user start sniper-v8-reporter.service
systemctl --user status sniper-v8.service sniper-v8-reporter.service
```

Lancer le reporter après avoir configuré son token et son chat. Le moteur peut tourner seul. Les commandes Telegram nécessitent aussi `TG_USER_ID` et un `TG_CHAT_ID` numérique de conversation privée. Si `TG_ENV_PATH` est utilisé, placer le fichier séparé dans un dossier privé, le passer en mode `0600` et déclarer son chemin dans `.env`. Les services redémarrent après un échec avec un délai de cinq secondes.

Pour arrêter le moteur, utiliser `systemctl --user stop sniper-v8.service`. Après validation en observation, l’activation au démarrage se fait avec `systemctl --user enable sniper-v8.service`, puis séparément pour le reporter.

## Journaux et surveillance

```bash
journalctl --user -u sniper-v8.service -n 100 --no-pager
journalctl --user -u sniper-v8-reporter.service -n 100 --no-pager
systemctl --user show sniper-v8.service -p ActiveState -p SubState -p NRestarts
.venv/bin/python healthcheck.py --json
.venv/bin/python healthcheck.py --json --require-reporter
```

Le contrôle de santé lit l’état systemd du moteur, vérifie SQLite, l’âge du signal de vie, la connexion au flux, l’âge de la sauvegarde et le nombre d’ordres en attente. Il retourne un code de sortie non nul si un contrôle de disponibilité échoue et n’exécute aucun redémarrage. Vérifier également les avertissements de réconciliation du moteur avant de reprendre les achats.

Les unités écrivent dans journald. Pour configurer sa rétention sur un serveur administré, créer `/etc/systemd/journald.conf.d/60-sniper.conf` avec les paramètres suivants, puis appliquer avec `sudo systemctl restart systemd-journald`. Ces limites concernent le journal système du serveur.

```ini
[Journal]
SystemMaxUse=512M
MaxRetentionSec=14day
```

`journalctl --disk-usage` affiche l’espace occupé et `sudo journalctl --rotate` force une rotation. Adapter la rétention aux besoins du serveur.

## Sauvegarde et restauration

Le moteur maintient une copie SQLite en ligne dans `BACKUP_DIR` sous le nom du mode, par exemple `backups/paper.db`. `backup.sh` crée en plus un instantané horodaté, cohérent avec le WAL même quand le moteur tourne. Il vérifie l’intégrité avant publication et ne remplace aucun instantané précédent.

```bash
bash backup.sh
bash backup.sh /chemin/prive/autre-volume
```

Conserver plusieurs générations sur un emplacement séparé. Pour chiffrer une copie sur un volume externe, installer `age` et passer le destinataire public à `encrypted_backup.sh CHEMIN_SNAPSHOT DOSSIER_PUBLICATION age1...`. Conserver la clé de déchiffrement séparément.

Pour restaurer, arrêter préalablement le moteur et le reporter et sélectionner un instantané SQLite du mode approprié. En live, la restauration exige un instantané qui identifie son mode.

```bash
systemctl --user stop sniper-v8.service sniper-v8-reporter.service
bash restore.sh backups/paper.db
.venv/bin/python preflight.py
```

La commande vérifie l’intégrité, empêche la restauration pendant que le moteur ou le reporter détient son verrou, puis archive les anciens fichiers dans un dossier privé contenant `manifest.json`. Elle place les nouveaux achats en pause dans la base restaurée et archive la boîte de commandes et le curseur précédents. Sans curseur correspondant à l’instantané, le reporter peut republier des événements historiques. Garder le moteur arrêté pendant le rapprochement. La pause des achats laisse les ventes actives. Avant de redémarrer en live, comparer les positions restaurées et les signatures en attente aux transactions finalisées et aux soldes du portefeuille. Une sauvegarde antérieure à un ordre peut manquer cet ordre. Après validation, reprendre explicitement les achats avec la commande Telegram autorisée `/resume`.

## Mise à jour et retour arrière

Arrêter le moteur et le reporter V7.4 avant toute ouverture de leur base historique avec V8. Une seule version du moteur peut utiliser un portefeuille donné. Télécharger l’archive de mise à jour et obtenir son SHA-256 depuis la publication de la version.

```bash
bash update.sh /chemin/prive/SNIPER_PRO_V8_PRODUCTION.zip SHA256_DE_LA_PUBLICATION --stage-only
bash update.sh /chemin/prive/SNIPER_PRO_V8_PRODUCTION.zip SHA256_DE_LA_PUBLICATION
```

Le script vérifie l’archive, installe la version dans un dossier voisin, exécute les tests avec un environnement dépourvu de secrets, reporte les chemins d’état absolus et lance le précontrôle local. `--stage-only` s’arrête à cette étape. Sans l’option, le script arrête les unités connues, prend un instantané de la base existante et remplace les définitions systemd. Il laisse les deux services arrêtés. La base active reste au même chemin et l’ancien dossier reste disponible.

Si la mise à jour échoue pendant le rechargement, les définitions précédentes sont remises en place. Pour revenir manuellement, arrêter les unités et relancer `bash service-install.sh` depuis le dossier de l’ancienne version. Avant de démarrer, vérifier la compatibilité des données et la configuration. Si une ancienne base doit être restaurée, conserver la base plus récente et rapprocher les opérations intervenues après l’instantané. Relancer d’abord en observation ou en simulation et vérifier les journaux.
