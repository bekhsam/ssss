---
name: wan-video
description: Génère des vidéos IA en local avec Wan 2.2 (open source, Apache-2.0) — alternative gratuite à Higgsfield / Kling / Runway. Texte→vidéo et image→vidéo, 480p/720p. À utiliser quand l'utilisateur demande de créer, générer ou animer une vidéo à partir d'un prompt ou d'une image, ou d'installer Wan 2.2.
---

# Wan 2.2 — génération vidéo locale (remplace Higgsfield)

Source officielle : https://github.com/Wan-Video/Wan2.2 (licence Apache-2.0).
Poids : https://huggingface.co/Wan-AI (ou ModelScope).

## Modèles (valeurs tirées du dépôt officiel, `wan/configs/`)

| Clé wrapper | Tâche Wan     | Usage                    | Tailles acceptées                         | fps | frames défaut | VRAM indiquée |
|-------------|---------------|--------------------------|-------------------------------------------|-----|---------------|---------------|
| `5b`        | `ti2v-5B`     | texte→vidéo ET image→vidéo | `1280*704`, `704*1280`                  | 24  | 121 (~5 s)    | 24 Go (RTX 4090) avec offload |
| `a14b`      | `t2v-A14B` / `i2v-A14B` | qualité max      | `1280*720`, `720*1280`, `832*480`, `480*832` | 16 | 81 (~5 s)  | 80 Go mono-GPU |

`frame_num` doit être de la forme 4n+1 (contrainte du code officiel).
Par défaut : modèle `5b` — le seul réaliste sur une carte grand public.

## Procédure

1. Vérifier l'installation : `python .claude/skills/wan-video/scripts/wan_generate.py --check`.
   Si absente → `bash .claude/skills/wan-video/scripts/install_wan.sh` (Linux)
   ou `powershell -ExecutionPolicy Bypass -File .claude\skills\wan-video\scripts\install_wan.ps1` (Windows).
   Nécessite un GPU NVIDIA + CUDA. Ne pas lancer sur une machine sans GPU : ça échouera.
2. Enrichir le prompt de l'utilisateur en anglais : sujet, action, caméra (dolly, travelling, plan serré),
   lumière, style, ambiance. Wan 2.2 répond bien aux descripteurs cinéma (éclairage, composition, tons).
3. Générer :
   ```
   python .claude/skills/wan-video/scripts/wan_generate.py \
     --prompt "a polar bear driving a red jeep through a river of glowing lava, cinematic, low angle, volumetric smoke" \
     --model 5b --orientation landscape --seconds 5 --out outputs/ours.mp4
   ```
   Image→vidéo : ajouter `--image chemin.jpg` (le ratio suit l'image).
   `--dry-run` affiche la commande sans l'exécuter. `--seed N` pour reproduire.
4. Rapporter le chemin du MP4 et la commande exacte. Ne jamais affirmer qu'une vidéo a été
   générée sans avoir vu le fichier produit.

## Limites honnêtes

- Pas de GPU dans les sessions cloud Claude Code : la génération se fait sur le PC Windows
  ou un VPS GPU de l'utilisateur, pas ici.
- 5B sur 4090 : plusieurs minutes par clip de 5 s (non mesuré ici).
- A14B mono-GPU = 80 Go VRAM ; sinon multi-GPU (`torchrun`) ou intégrations communautaires
  (ComfyUI, DiffSynth-Studio offload/FP8, LightX2V distillé) — voir le README officiel.
- `flash_attn` est obligatoire avec le code officiel (aucun repli). Sous Windows, sa compilation
  échoue souvent : préférer WSL2, une wheel précompilée, ou ComfyUI.
- Pas d'audio (sauf modèle S2V séparé, non couvert ici).
