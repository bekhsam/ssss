# Démarrage rapide — Smart Mining V6.0.2 (Windows 11, RTX 3080 Ti)

> **À lire d'abord.** Cette version n'a encore **jamais tourné sous Windows ni sur une RTX 3080 Ti** : faites la première mise en route **devant le PC**. Par défaut, le logiciel est en **MODE OBSERVATION** : il ne mine rien tant que vous n'avez pas tapé vous-même `J'AUTORISE` dans l'assistant.

Durée : environ 45 minutes, plus 10 minutes de benchmark par crypto.

---

## Étape 0 — Prérequis (5 min)
- Pilote NVIDIA à jour. Test : ouvrir « Invite de commandes » et taper `nvidia-smi` : la carte doit apparaître.
- PC branché à la Freebox **en Ethernet**.
- Une **adresse publique de réception** pour chaque crypto que vous voulez miner (wallet natif, Ledger, Trust Wallet… voir `docs\WALLETS.md`).
  - **Jamais** de clé privée ni de phrase de récupération : le logiciel les refuse.
- Le minage doit être légal chez vous, et votre contrat d'électricité doit le permettre.

## Étape 1 — Extraire l'archive (1 min)
1. Clic droit sur `SmartMiningV6_Ultimate.zip` → **Extraire tout…**
2. Choisir **`C:\`**. Vous obtenez `C:\SmartMiningV6\` : renommez-le en **`C:\SmartMining`**, le nom utilisé dans la suite de ce guide.
   - Pas sur le Bureau ni dans Téléchargements : le dossier doit rester à cet endroit. Le Bureau est souvent synchronisé par **OneDrive**, ce qui peut verrouiller ou corrompre la base SQLite.

## Étape 2 — HWiNFO64, obligatoire pour la température VRAM (5 min)
`nvidia-smi` ne donne pas la température de la mémoire GDDR6X de la 3080 Ti : sans HWiNFO, Smart Mining **refuse de miner**.
1. Télécharger HWiNFO64 sur **hwinfo.com** et l'installer.
2. Le lancer en mode **Sensors-only**.
3. Ouvrir **Settings** → cocher **Shared Memory Support** → OK.
4. Dans Settings, activer aussi le démarrage automatique avec Windows.
- La version gratuite coupe la mémoire partagée au bout de 12 h : relancez HWiNFO chaque jour, ou prenez la licence Pro. Si la mesure se fige, le minage s'arrête par sécurité.

## Étape 3 — Installation (10 min)
> Si une installation précédente s'est arrêtée sur « Tests en echec », relancez simplement `INSTALL.cmd` depuis le nouveau dossier. En cas de nouvel échec, envoyez la fin de `data\install.log`.

1. Double-cliquer sur **`INSTALL.cmd`** et accepter la demande administrateur.
2. L'installateur effectue, dans l'ordre :
   1. la vérification de Windows, du pilote, de la RAM et de l'Ethernet ;
   2. l'installation de Python si nécessaire ;
   3. les tests automatiques ;
   4. le téléchargement des mineurs officiels, avec vérification SHA-256 ;
   5. le lancement de l'**assistant**, puis du **diagnostic** ;
   6. la création de la tâche planifiée et des raccourcis.
3. Dans l'assistant :
   - **Adresses** : collez vos adresses publiques (RVN, ERG, PRL…). Le format et le checksum sont vérifiés.
   - **Profils** : répondez `o` pour chaque crypto voulue. Les pools officiels sont déjà proposés. Pour Pearl (PRL), ce sont `global.pearlfortune.org:8888` et son serveur de secours au Japon.
   - **Jeton WhatToMine** : facultatif. Appuyez sur Entrée pour passer : les cotations publiques suffisent.
   - **Telegram** : facultatif mais recommandé (voir l'étape 6).
   - **Autorisation** : **ne tapez PAS encore `J'AUTORISE`**. Appuyez sur Entrée : vous restez en observation.

> **Antivirus** : Windows Defender classe souvent les mineurs en « CoinMiner/PUA » et peut les mettre en quarantaine. Smart Mining ne crée **aucune** exclusion automatique. Si un mineur disparaît, vérifiez qu'il vient bien de `miners\…` (installé et vérifié par SHA-256), puis décidez vous-même de le restaurer. Voir `docs\DIAGNOSTIC.md`, section Antivirus.

## Étape 4 — Vérifier avant de miner (10 min)
1. Double-cliquer sur **`DIAGNOSTIC.cmd`**. Chaque ligne doit être `OK` ou `INFO`. Les points clés :
   - `VRAM … (source hwinfo)` : la température mémoire est lue ;
   - `Source utilisee : whattomine-…` : les cotations arrivent ;
   - `pool … : xx ms` : les pools sont joignables.
2. Ouvrir le **tableau de bord** : http://127.0.0.1:8765/ (raccourci sur le Bureau). Le panneau « Profils » montre ce qui manque encore pour chaque crypto (`benchmark`, `wallet`…).
3. Double-cliquer sur **`TESTS.cmd`** : les 4 tests d'API réelles doivent maintenant réussir sur votre connexion.

En cas de `ECHEC`, envoyez le fichier `data\diagnostic_*.txt` (il ne contient aucun secret).

## Étape 5 — Benchmark, puis autorisation du minage (10 min par crypto, devant le PC)
Aucun hashrate n'est jamais inventé : chaque profil doit être mesuré sur **votre** carte.
1. Double-cliquer sur **`STOP.cmd`** : le benchmark refuse de démarrer tant que le moteur tourne.
2. Ouvrir une invite de commandes dans le dossier : clic droit dans `C:\SmartMining` → **Ouvrir dans le terminal**.
3. Lancer le benchmark, par exemple :
   ```
   py -3 -m smartmining benchmark --profile rvn-rigel --minutes 10
   ```
   Profils fournis : `rvn-rigel`, `erg-rigel`, `etc-rigel`, `prl-srb`… Seuls apparaissent ceux dont vous avez donné l'adresse.
   - Tapez **`OUI`** pour confirmer le minage de test : 3 min de préchauffage, puis 10 min de mesure.
   - Pendant le benchmark, le mineur mine réellement vers votre adresse. Surveillez la VRAM dans HWiNFO : elle doit rester **sous 90 °C**. La garde thermique interrompt le test de toute façon en cas de dépassement.
   - À la fin, comparez le hashrate affiché avec celui de la console du mineur, puis tapez **`OUI`** pour l'enregistrer.
   - Pour **PRL**, lancez d'abord `miners\srbminer\…\SRBMiner-MULTI.exe --help`, pour vérifier que les options `--api-enable`, `--api-port` et `--gpu-off-temperature` existent dans votre version.
4. Relancer **`SETUP.cmd`** : les profils mesurés passent en « opérationnel ». L'assistant contrôle tout, puis demande l'autorisation.
5. Si tout est vert, tapez **`J'AUTORISE`**.
6. Double-cliquer sur **`START.cmd`** : le minage réel commence, et le tableau de bord s'ouvre.

## Étape 6 — Telegram (facultatif, 5 min)
1. Dans Telegram : **@BotFather** → `/newbot` → copier le token.
2. Relancer `SETUP.cmd` → étape Telegram → coller le token (saisie masquée, stocké chiffré).
3. Envoyer `/start` à votre bot, puis valider votre chat dans l'assistant.
4. Commandes disponibles :
   - `/status` : état général
   - `/profit` : classement des cryptos
   - `/wallet` : soldes
   - `/gpu` : températures
   - `/network` : réseau
   - `/pause`, `/resume` : suspendre et reprendre le minage
   - `/restart` : redémarrer le mineur
   - `/unblock` : débloquer un profil bloqué
   - `/report` : rapport
   - `/help` : aide

## Utilisation au quotidien
| Action | Comment |
|---|---|
| Démarrer | `START.cmd`, ou automatique à l'ouverture de session |
| Pause / reprise | `PAUSE.cmd` / `RESUME.cmd`, ou `/pause` / `/resume` |
| Arrêt complet | `STOP.cmd` |
| Jouer | Rien à faire : le **Gaming Mode** coupe le minage dès qu'un jeu est détecté, puis le relance 60 s après sa fermeture |
| Voir ce qui se passe | Tableau de bord http://127.0.0.1:8765/ ; commande `py -3 -m smartmining catalog` |
| Profil « bloqué DÉFINITIVEMENT » | Le mineur a planté trop souvent. Corrigez la cause (overclock, pilote, option refusée), puis `/unblock` ou `py -3 -m smartmining unblock` |
| Désinstaller | `UNINSTALL.cmd` |

## Sécurités toujours actives
- Arrêt du minage à **75 °C GPU**, reprise à 65 °C.
- Arrêt à **90 °C VRAM**, reprise à 80 °C.
- Arrêt sur hotspot élevé, ou si un capteur manque ou se fige.
- Relances d'un mineur défaillant **limitées** : temporisation, puis blocage 1 h, puis blocage définitif avec alerte.
- Aucune vente, aucun transfert, aucune clé privée demandée, aucun réglage du routeur ni du BIOS modifié.

## En cas de problème
1. `DIAGNOSTIC.cmd`
2. `docs\DIAGNOSTIC.md` : tableau des symptômes et des solutions.
3. Journaux : `data\logs\engine.log`, `data\logs\miner_<profil>.log`.

Documentation complète : `README.md` et le dossier `docs\` (installation, wallets, limites, journal des tests).
