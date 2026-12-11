# Installation — Smart Mining V6 (Windows 11, RTX 3080 Ti)

## 1. Avant de commencer
- Pilote NVIDIA officiel récent installé (`nvidia-smi` doit répondre dans un terminal).
- PC relié à la Freebox **en Ethernet**.
- Une **adresse publique** de réception par crypto (wallet natif, Ledger, Trust Wallet… voir `WALLETS.md`). Jamais de clé privée ni de phrase de récupération.
- Vérifier que le minage est légal chez vous et que le contrat d'électricité le permet.

## 2. Installation en un clic
1. Extraire `SmartMiningV6_Ultimate.zip` dans un dossier **permanent**, par exemple `C:\SmartMining`. Évitez le Bureau ou les Téléchargements.
2. Double-cliquer sur **`INSTALL.cmd`** et accepter la demande d'administrateur.
3. L'installateur effectue, dans l'ordre :
   1. la vérification de Windows, du pilote NVIDIA, du CPU, de la RAM et du lien Ethernet ;
   2. l'installation de Python 3.12 via winget, si Python manque ;
   3. les tests automatiques (l'installation s'arrête si l'un d'eux échoue) ;
   4. le téléchargement des mineurs choisis (Rigel, SRBMiner, lolMiner) depuis GitHub, avec vérification SHA-256 ;
   5. en option, l'installation de **HWiNFO64**, indispensable pour lire la température GDDR6X (voir §3) ;
   6. l'**assistant** : adresses, profils, pools, Telegram, puis autorisation ;
   7. le **diagnostic** : capteurs, API, pools, DNS et Ethernet ;
   8. la création de la tâche planifiée `SmartMiningV6` (ouverture de session, droits élevés, redémarrage illimité) ;
   9. la création des raccourcis : Bureau (tableau de bord) et menu Démarrer (Démarrer, Pause, Reprise, Arrêter, Diagnostic, Configuration, Désinstaller).

## 3. Température VRAM (obligatoire)
Sur une RTX 3080 Ti, `nvidia-smi` sous Windows **n'expose pas** la température de la mémoire GDDR6X. Smart Mining refuse de miner sans cette mesure. Deux sources sont acceptées :
- **HWiNFO64** (recommandé) : *Settings → General/User Interface* → cocher **Shared Memory Support**. Lancer HWiNFO au démarrage, en « Sensors-only ». La version gratuite limite la mémoire partagée à 12 h par session : relancez HWiNFO chaque jour, ou utilisez la licence Pro. Sinon, le moteur détecte un capteur figé et arrête le minage.
- **API du mineur** : Rigel, lolMiner et GMiner remontent la température mémoire. Le moteur accorde 45 s de probation au démarrage d'un mineur. Si aucune valeur n'arrive pendant ce délai, il arrête le mineur et attend 15 min avant de réessayer.

## 4. Profils et benchmark
1. Installer un mineur : `python -m smartmining install-miner rigel`.
2. Lancer `SETUP.cmd` et créer le profil. Il est créé **désactivé**, car aucun hashrate n'est jamais pré-rempli.
3. Lancer le benchmark : `python -m smartmining benchmark --profile rvn-rigel --minutes 10`. Le mineur mine réellement vers votre adresse pendant ce temps.
4. Relancer `SETUP.cmd` : le profil, désormais mesuré, est activé. L'assistant vérifie tout et demande de taper `J'AUTORISE`.

Sans cette autorisation, le moteur reste en **MODE OBSERVATION** : il affiche les cotations, le classement et les capteurs, mais ne lance aucun mineur.

## 5. Utilisation quotidienne
Aucune intervention n'est nécessaire. Raccourcis et commandes disponibles :
- Tableau de bord : http://127.0.0.1:8765/ (accessible uniquement depuis ce PC).
- `PAUSE.cmd` / `RESUME.cmd` : la pause est conservée après un redémarrage.
- `STOP.cmd` : arrêt complet. `START.cmd` : redémarrage.
- Telegram : `/status /profit /wallet /gpu /network /pause /resume /restart /unblock /report /help`. `/unblock` est le seul moyen de lever un blocage **définitif** de profil après des pannes répétées (équivalent : `python -m smartmining unblock`).
- Jeton de l'API WhatToMine v1 (facultatif) : demandé par l'assistant, stocké chiffré. Sans jeton, l'interface publique `coins.json` est utilisée.
- Gaming Mode : automatique. Le minage s'arrête dès qu'un jeu est détecté, puis reprend 60 s après sa fermeture, après une nouvelle analyse de rentabilité.

## 6. Autonomie après une coupure de courant
1. **BIOS** : *Restore on AC Power Loss* (ou *AC Back*, *Power On After Power Fail*) = **Power On**. Ce réglage se trouve souvent dans *Advanced → APM Configuration* (ASUS), *Settings → Power Management* (MSI) ou *Power → AC Back* (Gigabyte). Les intitulés varient selon le fabricant : consultez le manuel de votre carte mère.
2. **Ouverture de session automatique** : la tâche se lance à l'ouverture de session, ce qui est nécessaire pour détecter les jeux, la manette et le plein écran. Pour qu'une coupure ne demande aucune intervention, activez la connexion automatique Windows (outil Microsoft *Autologon* de Sysinternals). C'est un compromis de sécurité à évaluer, car le PC est alors accessible à toute personne présente.
3. Au redémarrage, le moteur nettoie un éventuel mineur orphelin et referme les sessions interrompues. Il recharge l'état depuis SQLite et refait une analyse de rentabilité avant de miner.

## 7. Désinstallation
`UNINSTALL.cmd` (administrateur) :
- arrête la tâche, le moteur et les mineurs ;
- remet la limite de puissance par défaut ;
- supprime la tâche et les raccourcis ;
- propose de supprimer les mineurs et les données.

Python et HWiNFO sont conservés.
