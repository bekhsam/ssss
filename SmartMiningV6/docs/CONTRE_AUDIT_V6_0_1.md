# Réponse au contre-audit — Smart Mining V6.0.1

Constat transmis : deux exécutions indépendantes des 99 tests ont donné respectivement 2 et 3 échecs (4 tests ignorés). Les tests en échec étaient `test_crash_detected`, `test_crash_backoff_and_block` et `test_vram_only_from_miner`.

> **Statut : NON validé pour la production.** Aucun test n'a été exécuté sous Windows ni sur une RTX 3080 Ti. Tout ce qui suit a été vérifié sous Linux (conteneur sans GPU), avec de vrais sous-processus et une vraie base SQLite.

---

## 1. Reproduction et diagnostic

### Reproduction
Les échecs ne se produisaient pas sur la machine de développement, même avec 8 boucles CPU actives sur 4 cœurs (3 exécutions, 0 échec). L'hypothèse retenue était donc un **démarrage de sous-processus plus lent** chez le contre-auditeur : un bac à sable, un antivirus qui analyse chaque nouveau `python.exe`, ou une machine chargée.

Pour la vérifier, le faux mineur des tests accepte désormais `FAKE_MINER_STARTUP_DELAY`, un délai avant toute action. Sans cette variable, son comportement est strictement identique à avant.

| Code | Délai de démarrage simulé | Résultat |
|---|---|---|
| V6.0.0 (archive auditée) | 0 s | 99 tests, 0 échec |
| V6.0.0 | **1,0 s** | **3 échecs, exactement les 3 tests signalés** |
| V6.0.0 | 2,0 s | 5 échecs : les 3 mêmes, plus `test_normal_running` et `test_launch_best_and_measure` |

La reproduction est rejouée automatiquement dans `TESTS_RESULTATS.md` (exécutions « ancien code »).

### Causes
| Test | Cause | Nature |
|---|---|---|
| `test_crash_detected` | `sleep(2.0)` fixe, alors que le faux mineur plante 1 s **après son démarrage**. Avec un démarrage plus lent de 1 s ou plus, le processus vit encore au moment de l'assertion. | Erreur du **test** (synchronisation sur une durée et non sur un événement) |
| `test_crash_backoff_and_block` | 12 tours × 0,6 s ≈ 7 s pour 3 cycles complets (démarrage, plantage, détection, temporisation), soit au moins 9 s sur une machine lente. | Erreur du **test** |
| `test_vram_only_from_miner` | Probation de 1 s dans le test (45 s en réalité) : l'API du mineur n'avait pas encore répondu à la fin de la probation, donc **l'arrêt pour VRAM illisible était le comportement correct**. Le test exposait aussi un défaut réel : la température VRAM lue dans l'API du mineur n'était prise en compte qu'**au tour suivant** (`poll()` appelé après l'évaluation thermique). | Erreur du **test** + **défaut applicatif** (retard d'un tour) |
| `test_normal_running`, `test_launch_best_and_measure` | Attentes fixes de 2 s (visibles seulement à partir de 2 s de délai) | Erreur du **test** |

### Défauts applicatifs trouvés en creusant le cycle de vie des sous-processus
1. **Température VRAM du mineur en retard d'un tour.** `Engine.tick` lit désormais l'état et l'API du mineur (étape 0) **avant** l'évaluation thermique. Test de régression : `test_vram_from_miner_used_in_same_tick`, qui échoue avec l'ancien ordre (vérifié).
2. **Les processus enfants d'un mineur planté n'étaient pas tués.** `stop()` ne tuait l'arbre que si le processus principal vivait encore. Désormais, le Job Object (Windows) ou le groupe de processus (Linux) est toujours terminé. On ne fait jamais `kill` sur un PID seul déjà récupéré, car il pourrait avoir été réutilisé par un autre programme.
3. **`stop()` pouvait rester bloqué** tant qu'un processus enfant gardait le tube de sortie ouvert : `stdout.close()` attend le thread lecteur. Mesuré : **60 s** de blocage avec l'ancien code. Le thread est maintenant attendu au plus 3 s, et le tube n'est fermé que s'il est libre. Test : `test_stop_after_crash_kills_leftover_children`, qui échoue avec l'ancien code (vérifié) et passe en moins de 10 s.
4. **Job Object refusé sans le savoir** (Windows). Si `AssignProcessToJobObject` échoue, le Job est fermé et l'arrêt repasse par `taskkill /T`. Auparavant, `TerminateJobObject` ne tuait rien et l'arrêt attendait 15 s. Le handle de `Popen` est utilisé directement, ce qui évite toute course avec un PID réutilisé.
5. `setup_logging` ne fermait pas les fichiers de log remplacés (fuite de descripteurs).
6. L'état des pannes était lu par le thread des cotations et par le tableau de bord pendant que la boucle principale l'écrivait. Les accès passent désormais par un verrou : test `test_failure_state_thread_safe_with_dashboard_reads`, 3 lecteurs contre 400 écritures.

## 2. Corrections sans assouplissement des assertions
Toutes les assertions d'origine sont conservées. Seule la **synchronisation** change : on attend une **condition observable** (processus terminé, shares reçues, VRAM remontée, profil bloqué), avec une échéance généreuse de 30 s (réglable via `SMARTMINING_TEST_TIMEOUT`), au lieu d'une durée fixe. Plusieurs assertions sont même **renforcées** :
- `test_crash_detected` vérifie en plus l'état initial `starting` et le code de sortie 7 dans le diagnostic.
- `test_crash_backoff_and_block` vérifie **exactement 3 plantages et 3 lancements** avant le blocage, puis l'absence de relance pendant le blocage.
- `test_vram_only_from_miner` utilise la probation **réelle** (45 s, horloge simulée pour la fin de probation) et vérifie que le verdict thermique n'est pas bloquant.

## 3. Exécutions répétées
Le détail figure dans `TESTS_RESULTATS.md` : plus de 10 exécutions normales, d'autres avec un démarrage ralenti de 1, 2 et 5 s, et d'autres sous charge CPU. Il contient aussi la reproduction sur l'ancien code.

## 4. Relances bornées : le watchdog ne relance jamais indéfiniment un mineur défaillant
Avant la correction, les compteurs de pannes étaient en mémoire. Un redémarrage du moteur par le watchdog les remettait à zéro, et un mineur défaillant était retenté toutes les heures, sans fin.

Désormais :
| Mécanisme | Détail | Test |
|---|---|---|
| Compteurs **persistants** (SQLite `failure_state`) | Pannes par profil, blocages, temporisation, prochain lancement : relus au démarrage du moteur | `test_failure_state_survives_engine_restart` |
| Temporisation croissante | 10 → 30 → 60 → 180 → 300 s | `test_crash_backoff_and_block` |
| Blocage temporaire | `max_restarts_per_hour` (6) pannes en 1 h → profil bloqué `block_s` (1 h), bascule vers une alternative | idem |
| **Blocage définitif** | `max_blocks_per_day` (3) blocages en 24 h → plus **aucune** relance automatique, alerte Telegram ; déblocage manuel uniquement (`/unblock` ou `python -m smartmining unblock`) | `test_escalation_to_permanent_block` |
| Borne démontrée | Mineur qui plante toujours, 48 h simulées : **9 lancements au total** (3 × 3), puis plus jamais | `test_bounded_relaunches_per_day` |
| Lancement non confirmé | Si le moteur meurt avant la première share acceptée du mineur, c'est compté comme une panne au redémarrage. Cela ferme la boucle « le mineur fige le moteur → watchdog → relance immédiate » | `test_unconfirmed_launch_counts_as_failure_after_engine_death` |
| Watchdog du moteur | Après `max_engine_restarts_per_hour` (5) arrêts anormaux en 1 h : pause de `engine_cooldown_s` (1 h) et événement `watchdog_cooldown` | `test_engine_crash_loop_is_rate_limited` |
| Mineur orphelin | À chaque mort du moteur, le watchdog tue le mineur enregistré (PID **et** chemin de l'exécutable vérifiés). Jamais de minage sans moteur pour surveiller les températures | `test_orphan_miner_killed_when_engine_dies` |
| Binaire modifié | Échec du contrôle d'intégrité → blocage définitif, sans 24 h de répit | — |

## 5. Pool PRL officiel
Source : README du dépôt officiel `github.com/pearlfortune/pearl-miner` (commit `1a78e06a`), section *Third-Party Mining Software → SRBMiner* :
```
SRBMiner-MULTI.exe --disable-cpu --algorithm pearlhash --pool global.pearlfortune.org:8888 --wallet YOUR_PRL_ADDRESS
```
- Le port **8888** est réservé aux mineurs tiers (SRBMiner), le port 443 au mineur officiel. Japon en secours : `jp.pearlfortune.org:8888`. Les deux sont intégrés au modèle `prl-srb`.
- Le protocole tcp sans SSL est conservé comme dans l'exemple officiel : le README avertit que forcer le SSL peut provoquer des incompatibilités.
- `--wallet ADRESSE.worker` suit le modèle HiveOS testé par le pool (`%WAL%.%WORKER_NAME%`).
- **Compatibilité vérifiée** : test `test_rendered_args_match_documented_srbminer_command`. Les arguments générés contiennent exactement `--disable-cpu`, `--algorithm pearlhash`, `--pool global.pearlfortune.org:8888` et `--wallet <adresse>.<worker>`.
- **Non vérifié** :
  - les options supplémentaires `--api-enable`, `--api-port` et `--gpu-off-temperature`. Le binaire SRBMiner 3.9.4 téléchargé est obfusqué, et son exécution a été refusée dans l'environnement de développement. À confirmer avec `SRBMiner-MULTI.exe --help`. Une option refusée provoquerait un plantage détecté, avec des relances bornées ;
  - les frais du pool, non publiés dans le README. **5 %** sont retenus par prudence ;
  - le format d'adresse PRL, non documenté : saisie « custom » avec confirmation ;
  - une API de versements, non documentée.
- Référence constructeur : RTX 3080 Ti à 144,52 TH/s pour 277,5 W, mesurée avec le **mineur officiel**, pas avec SRBMiner. Elle n'est **jamais** reprise comme hashrate du profil : un benchmark réel reste obligatoire.

## 6. API WhatToMine
- Le site **whattomine.com était inaccessible** depuis l'environnement de développement, via le proxy comme via l'outil de lecture web. La page officielle `https://whattomine.com/api-docs` n'a donc **pas pu être lue**. Aucun élément ne permet d'affirmer que `coins.json` est obsolète.
- L'API v1 est donc **intégrée sans remplacer** l'interface historique. L'interface est reprise du client open source `vokarpenko/what_to_mine` (commit `60885f2`), qui l'utilise en production :
  - `https://whattomine.com/api/v1`, en-tête `Authorization: Token <jeton>` ;
  - `GET /coins` et `POST /calculate` avec `{"cost":0,"settings":[{"algorithm":algo_param_name,"hashrate":H/s,"power":W}]}`. La réponse donne `revenue` en USD/jour et `estimated_rewards` en pièces/jour ;
  - quotas lus dans les en-têtes `x-ratelimit-*`, HTTP 429 avec `Retry-After`, 401/403.
- Source `auto`, par défaut : l'API v1 si un jeton est saisi dans l'assistant (stocké chiffré par DPAPI), sinon `coins.json`. En cas de quota épuisé ou de jeton refusé, le moteur **revient explicitement à `coins.json`** et le signale. Si `coins.json` répond 404/410 ou change de format, une **alerte « source obsolète »** est envoyée, sans aucune cotation inventée.
- Quota : les appels `/calculate` sont espacés (30 min au minimum), et l'intervalle s'allonge selon le quota restant. On fait l'hypothèse d'un quota mensuel, avec 20 % de réserve ; un compteur relevé le mois précédent est ignoré. Les blocages 429 survivent au redémarrage. Un jeton refusé (401/403) n'est pas réessayé avant 24 h, sauf si un **nouveau** jeton est saisi : l'état de quota est lié à une empreinte du jeton, jamais au jeton lui-même.
- Garde-fous propres à la v1 : part réseau > 1 % → exclusion. Revenu de l'API incohérent avec « récompense × prix × BTC/USD » au-delà d'un facteur 2 → exclusion.
- 17 tests de traitement avec des réponses simulées (`test_sources.py` : `V1ClientTests`, `EstimateV1Tests`, `QuoteServiceTests`) : ils vérifient **notre** code, pas le service réel.

## 7. Cryptos détectées, profils opérationnels, profils incomplets
Le tableau de bord, Telegram `/profit` et `/status`, `diagnose` et la nouvelle commande `python -m smartmining catalog` séparent trois catégories :
- **Opérationnels** : profil activé, adresse valide, hashrate mesuré, mineur présent, pool, cotation exploitable, profil non bloqué.
- **Incomplets** : la colonne « manque » indique précisément ce qui manque parmi `wallet`, `benchmark`, `mineur`, `pool`, `cotation`, `active`, `bloque` et `profil`. Les modèles fournis non configurés, comme `prl-srb`, apparaissent avec le statut « modèle ».
- **Détectées** : cryptos de la source dont l'algorithme est minable sur GPU NVIDIA par Rigel, SRBMiner ou lolMiner, d'après les tableaux des README officiels. Les algorithmes ASIC et inconnus sont exclus. Une **estimation indicative** n'est affichée que si un profil du **même algorithme** a un hashrate mesuré. Elle n'est jamais candidate au minage. Une nouvelle crypto compatible fait l'objet d'**une seule** notification.

## 8. Livrables
L'archive `SmartMiningV6_Ultimate.zip` est régénérée. Le journal détaillé figure dans `docs/TESTS_RESULTATS.md`.
