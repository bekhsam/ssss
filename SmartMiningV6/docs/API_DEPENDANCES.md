# API et dépendances

## Logiciel
- **Python 3.10+, bibliothèque standard uniquement**. Aucun paquet pip : pas de dépendance tierce, pas de chaîne d'approvisionnement à surveiller.
- Testé ici avec Python 3.13.18 sous Linux. Cible : Python 3.12 sous Windows 11.

## Interfaces système (Windows)
| Interface | Usage | Documentation |
|---|---|---|
| `nvidia-smi` (NVML, livré avec le pilote) | Températures, puissance, limites, `-pl`, `-lgc`, `-rgc` | NVIDIA System Management Interface |
| Job Objects (`kernel32`) | Arrêt garanti des mineurs avec le moteur | Win32 API |
| PDH `PdhAddEnglishCounterW` « GPU Engine » | Utilisation 3D par processus (Gaming Mode) | Win32 Performance Counters |
| `GetForegroundWindow` / `MonitorFromWindow` | Détection du plein écran | Win32 API |
| XInput (`xinput1_4.dll`) | Activité de la manette | DirectX XInput |
| `GetLastInputInfo` | Clavier et souris (option) | Win32 API |
| DPAPI `CryptProtectData` | Chiffrement du token Telegram | Win32 API |
| HWiNFO64 mémoire partagée `Global\HWiNFO_SENS_SM2` | Température VRAM GDDR6X et hotspot | SDK de mémoire partagée HWiNFO (logiciel tiers propriétaire, gratuit avec limite de 12 h) |
| Planificateur de tâches, `Get-NetAdapter` | Démarrage automatique, état Ethernet | PowerShell ScheduledTasks / NetAdapter |

## API réseau (lecture seule)
| API | Clé | Usage | Statut de vérification |
|---|---|---|---|
| WhatToMine `https://whattomine.com/coins.json` | Non | Grandeurs réseau et prix en BTC par crypto | Format repris de la V5 et de la documentation tierce. **Hôte inaccessible depuis l'environnement de développement** (proxy) : validation en direct à faire avec `TESTS.cmd` / `DIAGNOSTIC.cmd`. WhatToMine propose aussi une API v1 documentée (`/api/v1/...`), non intégrée faute d'avoir pu en lire la documentation |
| Coinbase `https://api.coinbase.com/v2/exchange-rates?currency=BTC` | Non | Prix du BTC en USD et en EUR | API publique connue, non joignable ici |
| GitHub `https://api.github.com/repos/<dépôt>/releases/latest` | Non (60 req/h) | Versions des mineurs et condensats SHA-256 (`digest`) | Dépôts vérifiés par `git ls-remote` le 11/12/2026 |
| 2Miners `https://<coin>.2miners.com/api/accounts/<adresse>` | Non | Soldes et versements | Format open-ethereum-pool. `amount_divisor` à confirmer avec le diagnostic |
| Telegram Bot API `https://api.telegram.org/bot<token>/` | Token BotFather | `getUpdates`, `sendMessage`, `getMe` | API officielle |
| Cloudflare `speed.cloudflare.com/__down` | Non | Charge pour le test de bufferbloat (diagnostic uniquement) | — |

**Hashrate.no** : l'API exige une clé, avec un quota gratuit annoncé d'environ 100 appels par mois par une source tierce. Je n'ai pas pu en lire la documentation officielle depuis l'environnement de développement, donc rien n'a été intégré pour ne pas inventer d'API. Un quota de 100 appels par mois est de toute façon incompatible avec un rafraîchissement toutes les 5 minutes (environ 8 640 appels par mois).

**NiceHash** : non intégré. Le minage direct reste prioritaire. Un profil `generic` peut pointer vers un pool NiceHash, mais sa rentabilité ne serait pas cotée par WhatToMine.

## Mineurs (dépôts officiels, dernières versions observées le 11/12/2026)
| Mineur | Dépôt | Version | Licence / frais | Utilisation retenue |
|---|---|---|---|---|
| Rigel | `rigelminer/rigel` | 1.23.2 | Propriétaire gratuit ; frais 0,7 % (etchash) à 2 % (octopus, nexapow, xelishashv3) | KawPow, Autolykos2, Etchash, Octopus, XelisHashV3, NexaPow, Abelian. Lit la température mémoire, `--temp-limit` |
| SRBMiner-Multi | `doktor83/SRBMiner-Multi` | 3.9.4 | Propriétaire gratuit ; pearlhash 2 % | **Pearl PRL (pearlhash, AMD + NVIDIA)** |
| lolMiner | `Lolliedieb/lolMiner-releases` | 1.98a | Propriétaire gratuit ; Autolykos2 1,5 % | Alternative Autolykos2 |
| GMiner | `develsoftware/GMinerRelease` | 3.44 | Propriétaire gratuit | Adaptateur d'API uniquement |
| T-Rex | `trexminer/T-Rex` | 0.26.8 | — | **Écarté** : plus de version depuis 0.26.8 |

Les versions et frais proviennent des README officiels clonés le 11/12/2026. Les noms exacts des fichiers Windows (motifs `asset`) n'ont pas pu être vérifiés via l'API GitHub depuis cet environnement : si un motif ne correspond plus, `install-miner` affiche une erreur claire, sans rien installer.

## Pearl (PRL) — vérification spécifique
- Lancement du réseau principal annoncé le 27/04/2026. Preuve de travail « utile » par multiplication de matrices (sources secondaires : hashrateindex.com, kucoin.com, datawallet.com).
- **SRBMiner-Multi 3.9.x liste `pearlhash` pour les GPU NVIDIA**, frais 2 % (README officiel). Un modèle de profil `prl-srb` est fourni.
- **Non vérifié** : présence de PRL dans WhatToMine, pools compatibles, format d'adresse, performance sur RTX 3080 Ti (12 Go), dont les sources citent surtout des RTX 4090/5090. Tant que la source de cotation ne contient pas PRL, PRL est exclu du classement : aucune cotation n'est inventée. Les sources divergent sur la rentabilité (point mort autour de 0,76 $ selon une étude de juin 2026).
