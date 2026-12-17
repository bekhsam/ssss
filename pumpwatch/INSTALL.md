# pumpwatch — installation pas à pas (serveur Vultr, Ubuntu 24.04)

> État honnête : le code a 51 tests unitaires qui passent, mais il n'a **jamais tourné sur de vraies données**
> (Solana, Telegram, Helius, DexScreener). Fais le premier lancement sur un **canal de test privé**.

## 0. Ce qu'il te faut avant de commencer
| Élément | Où l'obtenir |
|---|---|
| Token du bot Telegram | @BotFather → `/newbot` (ou `/revoke` pour un nouveau token). **Ne le partage jamais.** |
| Canal Telegram public `@WalletWatchPro` | Le bot doit être **administrateur** avec « Gérer les messages » (publier + modifier). Désactive « Bannir des utilisateurs » et « Restrict Saving Content ». |
| Adresses RPC Helius (HTTP + WebSocket) | Tableau de bord Helius. Format `https://…?api-key=…` et `wss://…?api-key=…`. |
| Clé API Anthropic | Compte Anthropic → clés API (pour le comité d'agents IA). |
| Identifiant du programme pump.fun | Ouvre une vraie transaction de création pump.fun sur Solscan et copie l'adresse du **programme** pump.fun. Je ne l'ai pas mise moi-même : je ne peux pas la vérifier. |
| Serveur Vultr | Cloud Compute, Francfort, **Ubuntu 24.04**, 2 Go de RAM minimum. |

## 1. Se connecter au serveur
Depuis ton iPad, utilise une application SSH (Termius, Blink…) :
```
ssh root@ADRESSE_IP_DU_SERVEUR
```

## 2. Préparer le serveur
```
apt update && apt upgrade -y
apt install -y python3-venv python3-pip unzip git ufw
adduser --disabled-password --gecos "" pumpwatch
ufw allow OpenSSH && ufw --force enable        # ferme tout sauf SSH (le bot n'ouvre aucun port)
```

## 3. Mettre le code sur le serveur
**Option A, avec le fichier zip** `pumpwatch.zip` (envoie-le avec l'outil de transfert de ton application SSH, ou `scp`) :
```
mkdir -p /opt/ssss
unzip pumpwatch.zip -d /opt/ssss          # crée /opt/ssss/pumpwatch
```
**Option B, avec GitHub** (dépôt privé : il faut un jeton d'accès GitHub, saisi à la demande du mot de passe) :
```
git clone -b claude/keen-cerf-08hgd0 https://github.com/bekhsam/ssss.git /opt/ssss
```
Puis, dans les deux cas :
```
chown -R pumpwatch:pumpwatch /opt/ssss
```

## 4. Installer les dépendances
```
su - pumpwatch
cd /opt/ssss/pumpwatch
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q          # doit afficher: 51 passed
```

## 5. Remplir le fichier `.env`
```
cp .env.example .env
chmod 600 .env
nano .env
```
Cases **obligatoires** : `TELEGRAM_BOT_TOKEN`, `SOLANA_RPC_HTTP`, `SOLANA_RPC_WS`, `PUMPFUN_PROGRAM_ID`,
`ANTHROPIC_API_KEY` (ou `COMMITTEE_ENABLED=0` pour tester sans IA).
Déjà prérempli : `TELEGRAM_CHAT_ID=@WalletWatchPro`, `TELEGRAM_CHANNEL_USERNAME=WalletWatchPro`.
**Pour le premier test**, mets dans `TELEGRAM_CHAT_ID` l'identifiant d'un canal de test privé.
Règles : pas d'espace autour du `=`, rien après la valeur, jamais de guillemets obligatoires.
Dans nano : `Ctrl+O`, Entrée pour enregistrer, `Ctrl+X` pour quitter.

## 6. Vérifier Telegram
```
.venv/bin/python -m pumpwatch.preflight --post-test
```
Attendu : `OK`. Il publie un message d'essai silencieux et le supprime. S'il affiche `PROBLEM:` ou `NOT READY`, corrige ce qu'il indique (droits du bot, nom du canal).

## 7. Premier lancement manuel (au premier plan)
```
.venv/bin/python -m pumpwatch.main
```
Laisse tourner 10 à 30 minutes. Dans les logs tu dois voir passer des lignes `reject …` (la plupart des lancements sont refusés, c'est normal)
et, de temps en temps, une alerte publiée. Arrête avec `Ctrl+C`.
Vérifie à la main sur Solscan, pour 2 ou 3 alertes : le mint, le créateur, le prix. Si rien ne passe jamais,
va à la section « Dépannage ».

## 8. Ajouter des wallets à surveiller
```
.venv/bin/python -m pumpwatch.wallets add ADRESSE_WALLET      # vérifie un wallet que tu connais
.venv/bin/python -m pumpwatch.wallets discover                # cherche parmi les premiers acheteurs de tes tokens gagnants
.venv/bin/python -m pumpwatch.wallets list
.venv/bin/python -m pumpwatch.wallets revet                   # refait le tri de tous les wallets actifs
```
`add` affiche si le wallet est `ACTIVE` ou `REJECTED` avec la raison. Compare son profit et sa réussite avec ce que tu vois sur Solscan ou GMGN.
`discover` ne trouve quelque chose qu'après que tes tokens suivis aient fait x5 ou plus (il faut quelques jours de données).

## 8 bis. Historique des créateurs (liste noire et bons créateurs)
```
.venv/bin/python -m pumpwatch.creators good ADRESSE_CREATEUR --note "grand projet connu"   # alarme à chaque nouveau lancement
.venv/bin/python -m pumpwatch.creators bad ADRESSE_CREATEUR --note "a déjà rug"            # bloqué avant toute analyse
.venv/bin/python -m pumpwatch.creators neutral ADRESSE_CREATEUR                            # retire un créateur de ta liste
.venv/bin/python -m pumpwatch.creators show ADRESSE_CREATEUR
.venv/bin/python -m pumpwatch.creators list
```
Ce que tu fixes à la main n'est jamais modifié par les règles automatiques. Le bot ajoute aussi tout seul :
les créateurs de tokens qu'il a suivis et qui sont morts (liste noire), ceux refusés par l'historique on-chain
(lanceur en série, anciens tokens morts), et les créateurs dont les tokens suivis font x2 ou plus (bons créateurs).

## 9. Lancer en permanence (service)
Reviens en `root` (`exit`), puis :
```
cp /opt/ssss/pumpwatch/deploy/pumpwatch.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now pumpwatch
systemctl status pumpwatch
journalctl -u pumpwatch -f            # logs en direct (Ctrl+C pour quitter)
```
Pour passer au vrai canal : remets `TELEGRAM_CHAT_ID=@WalletWatchPro` dans `.env`, puis `systemctl restart pumpwatch`.

## 10. Suivre les résultats
```
sudo -u pumpwatch bash -c 'cd /opt/ssss/pumpwatch && .venv/bin/python -m pumpwatch.stats'
```
Compare les groupes `posted`, `shadow_committee`, `shadow_filters`, `shadow_budget_skip` : combien atteignent x2, x5, et combien finissent sous leur prix d'entrée.
Attends plusieurs dizaines de tokens par groupe avant de tirer une conclusion.

## 11. Mettre à jour le bot
```
cd /opt/ssss && git pull        # (option B) ; ou ré-envoie un nouveau zip (option A)
sudo -u pumpwatch /opt/ssss/pumpwatch/.venv/bin/pip install -r /opt/ssss/pumpwatch/requirements.txt
systemctl restart pumpwatch
```
Ton `.env` et ta base `pumpwatch.db` ne sont pas touchés.

## Dépannage
| Symptôme | Cause probable |
|---|---|
| `config: X is unset` | Une case obligatoire est vide dans `.env`. |
| `PROBLEM: missing right: Post messages` | Le bot n'est pas administrateur avec « Gérer les messages ». |
| Aucun `reject` ni alerte dans les logs | `PUMPFUN_PROGRAM_ID` faux, ou adresse WebSocket incorrecte. Vérifie l'ID sur Solscan. |
| Beaucoup de `mint unresolved` | Lancements sans achat du créateur : seul `CREATE_MINT_ACCOUNT_INDEX` (à vérifier sur une vraie transaction) permet de les lire. |
| `ws dropped` en boucle | Limite du plan RPC ou mauvaise adresse `wss://`. Regarde ton tableau de bord Helius. |
| Beaucoup de `committee budget exhausted` | Monte `COMMITTEE_MAX_PER_HOUR` / `DAILY_TOKEN_BUDGET` (attention à ta facture Anthropic). |
| Alertes avec « Non vérifié : données de marché » | Le token n'est pas encore indexé par DexScreener : normal dans les premières secondes. |
| Crédits Helius qui fondent | Le scanner écoute tous les logs pump.fun et la surveillance des wallets interroge toutes les 20 s. Surveille ta consommation le premier jour. |
| `dev history failed` | RPC en panne ou plan trop limité. Avec `DEV_HISTORY_REQUIRED=0` le token passe quand même, avec cette mention. |

## Sécurité
- Ne mets jamais `.env` sur GitHub ni dans un chat. Si un token fuit : `/revoke` dans @BotFather, régénère la clé Anthropic et la clé Helius.
- Connecte-toi au serveur avec une clé SSH plutôt qu'un mot de passe dès que possible.
- Le bot ne gère aucun fonds et n'achète rien : il n'a besoin d'aucune clé de portefeuille. Ne lui en donne jamais.
