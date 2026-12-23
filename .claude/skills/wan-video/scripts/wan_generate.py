#!/usr/bin/env python3
"""Wrapper autour de generate.py (Wan-Video/Wan2.2). Valide les paramètres puis lance l'inférence."""
from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

# Valeurs issues de Wan2.2/wan/configs (SUPPORTED_SIZES, sample_fps, frame_num).
MODELS = {
    "5b": {"t2v": "ti2v-5B", "i2v": "ti2v-5B", "fps": 24, "max_frames": 121,
           "sizes": {"landscape": "1280*704", "portrait": "704*1280"},
           "ckpt": "Wan2.2-TI2V-5B"},
    "a14b": {"t2v": "t2v-A14B", "i2v": "i2v-A14B", "fps": 16, "max_frames": 81,
             "sizes": {"landscape": "1280*720", "portrait": "720*1280",
                       "landscape480": "832*480", "portrait480": "480*832"},
             "ckpt": {"t2v": "Wan2.2-T2V-A14B", "i2v": "Wan2.2-I2V-A14B"}},
}


def frames_for(seconds: float, fps: int, max_frames: int) -> int:
    """Nombre de frames 4n+1 le plus proche de seconds*fps, borné à [5, max_frames]."""
    if not seconds > 0:
        raise ValueError("seconds doit être > 0")
    n = round((seconds * fps - 1) / 4)
    return max(5, min(4 * n + 1, max_frames))


def build_command(*, wan_home: Path, ckpt_root: Path, model: str, prompt: str,
                  image: str | None, orientation: str, res: int, seconds: float,
                  seed: int, out: Path, low_vram: bool) -> list[str]:
    cfg = MODELS[model]
    mode = "i2v" if image else "t2v"
    key = orientation if (model == "5b" or res == 720) else orientation + "480"
    if model == "5b" and res != 720:
        raise ValueError("Le modèle 5b ne supporte que le 720p (1280*704 / 704*1280)")
    ckpt = cfg["ckpt"] if isinstance(cfg["ckpt"], str) else cfg["ckpt"][mode]
    cmd = [sys.executable, str(wan_home / "generate.py"),
           "--task", cfg[mode], "--size", cfg["sizes"][key],
           "--ckpt_dir", str(ckpt_root / ckpt),
           "--frame_num", str(frames_for(seconds, cfg["fps"], cfg["max_frames"])),
           "--base_seed", str(seed), "--save_file", str(out), "--prompt", prompt]
    if image:
        cmd += ["--image", image]
    if low_vram:
        cmd += ["--offload_model", "True", "--convert_model_dtype", "--t5_cpu"]
    return cmd


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--prompt", default="")
    p.add_argument("--image")
    p.add_argument("--model", choices=MODELS, default="5b")
    p.add_argument("--orientation", choices=["landscape", "portrait"], default="landscape")
    p.add_argument("--res", type=int, choices=[480, 720], default=720)
    p.add_argument("--seconds", type=float, default=5.0)
    p.add_argument("--seed", type=int, default=-1)
    p.add_argument("--out", default="outputs/wan_output.mp4")
    p.add_argument("--high-vram", action="store_true", help="désactive l'offload (GPU >= 80 Go)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--check", action="store_true")
    a = p.parse_args()

    wan_home = Path(os.environ.get("WAN_HOME", Path.home() / "Wan2.2")).expanduser()
    ckpt_root = Path(os.environ.get("WAN_CKPT_ROOT", wan_home)).expanduser()

    if a.check:
        ok = (wan_home / "generate.py").is_file()
        print(f"WAN_HOME={wan_home} generate.py={'OK' if ok else 'ABSENT'}")
        for name in ("Wan2.2-TI2V-5B", "Wan2.2-T2V-A14B", "Wan2.2-I2V-A14B"):
            print(f"  {name}: {'OK' if (ckpt_root / name).is_dir() else 'absent'}")
        try:
            import torch  # noqa: PLC0415
            print(f"torch {torch.__version__} cuda={torch.cuda.is_available()}")
        except ImportError:
            print("torch: non installé")
        return 0 if ok else 1

    if not a.prompt and not a.image:
        p.error("--prompt ou --image requis")
    if a.image and not Path(a.image).is_file():
        p.error(f"image introuvable: {a.image}")
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        cmd = build_command(wan_home=wan_home, ckpt_root=ckpt_root, model=a.model,
                            prompt=a.prompt, image=a.image, orientation=a.orientation,
                            res=a.res, seconds=a.seconds, seed=a.seed, out=out,
                            low_vram=not a.high_vram)
    except ValueError as e:
        p.error(str(e))
    print(shlex.join(cmd))
    if a.dry_run:
        return 0
    if not (wan_home / "generate.py").is_file():
        print(f"generate.py absent dans {wan_home} — lance install_wan.sh/.ps1 ou définis WAN_HOME",
              file=sys.stderr)
        return 2
    rc = subprocess.call(cmd, cwd=wan_home)
    if rc == 0 and out.is_file():
        print(f"VIDEO: {out} ({out.stat().st_size} octets)")
        return 0
    print(f"échec (code {rc}), fichier {'présent' if out.is_file() else 'absent'}", file=sys.stderr)
    return rc or 3


if __name__ == "__main__":
    sys.exit(main())
