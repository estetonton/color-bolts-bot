#!/data/data/com.termux/files/usr/bin/python3
"""
Captura de templates para Color Bolts Sort Puzzle Bot v2.
Incluye botones de anuncio con recompensa.
"""

import os, sys, json, subprocess, tempfile
from pathlib import Path
import cv2
import numpy as np

BASE_DIR = Path(__file__).parent
TEMPLATES_DIR = BASE_DIR / "templates"
CONFIG_PATH = BASE_DIR / "config.json"

TEMPLATE_DEFS = {
    "close_x": {
        "desc": "Boton X / CERRAR (esquinas de ofertas y anuncios)",
        "region": [0.92, 0.02, 0.06, 0.05],
    },
    "next_level": {
        "desc": "Boton NEXT LEVEL / SIGUIENTE (al completar nivel)",
        "region": [0.35, 0.50, 0.30, 0.10],
    },
    "watch_ad": {
        "desc": "Boton WATCH AD / VER ANUNCIO por recompensa (monedas, cofres)",
        "region": [0.30, 0.55, 0.40, 0.08],
    },
    "collect": {
        "desc": "Boton COLLECT / CLAIM / RECOGER recompensa",
        "region": [0.35, 0.55, 0.30, 0.08],
    },
    "skip_ad": {
        "desc": "Boton SKIP / SALTAR anuncio (despues de 5s)",
        "region": [0.80, 0.05, 0.15, 0.05],
    },
    "close_ad": {
        "desc": "Boton CLOSE / CERRAR anuncio (cuando termina)",
        "region": [0.35, 0.05, 0.20, 0.06],
    },
    "continue_btn": {
        "desc": "Boton CONTINUE / RETURN despues de anuncio",
        "region": [0.35, 0.60, 0.30, 0.08],
    },
    "no_thanks": {
        "desc": "Boton NO THANKS / SKIP en ofertas",
        "region": [0.25, 0.65, 0.20, 0.05],
    },
    "retry_btn": {
        "desc": "Boton RETRY / TRY AGAIN al fallar nivel",
        "region": [0.35, 0.55, 0.30, 0.08],
    },
    "hammer": {
        "desc": "Power-up MARTILLO / BOMBA para desbloquear",
        "region": [0.10, 0.75, 0.12, 0.08],
    },
    "reward_btn": {
        "desc": "Boton de RECOMPENSA (despues de ver ad)",
        "region": [0.35, 0.50, 0.30, 0.10],
    },
    "free_coins": {
        "desc": "Boton FREE COINS / MONEDAS GRATIS",
        "region": [0.30, 0.60, 0.40, 0.08],
    },
}


def capture_screen() -> np.ndarray:
    tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
    tmp_path = tmp.name; tmp.close()
    try:
        subprocess.run(["termux-screencap", tmp_path], capture_output=True, timeout=10)
        img = cv2.imread(tmp_path)
        if img is None:
            print("ERROR: No se pudo capturar pantalla"); sys.exit(1)
        return img
    finally:
        try: os.unlink(tmp_path)
        except: pass


def auto_capture(img: np.ndarray, name: str, desc: str, region: list) -> bool:
    h, w = img.shape[:2]
    rx, ry = int(w * region[0]), int(h * region[1])
    rw, rh = int(w * region[2]), int(h * region[3])
    template = img[ry:ry+rh, rx:rx+rw]
    if template.size == 0:
        print(f"  ERROR: Region invalida"); return False
    template_gray = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
    template_resized = cv2.resize(template_gray, (80, 80))
    save_path = TEMPLATES_DIR / f"{name}.png"
    cv2.imwrite(str(save_path), template_resized)
    print(f"  [OK] '{name}' guardado ({save_path})")
    return True


def main():
    TEMPLATES_DIR.mkdir(exist_ok=True)
    print("=" * 60)
    print("  Color Bolts Sort — Captura de Templates v2")
    print("=" * 60)
    print("\nPara cada elemento, ponlo VISIBLE en pantalla y presiona ENTER.")
    print("Presiona 's' para saltar si no ves el elemento.\n")

    for name, info in TEMPLATE_DEFS.items():
        tp = TEMPLATES_DIR / f"{name}.png"
        if tp.exists():
            print(f"[SKIP] {name} ya existe. Borralo para recapturar.")
            continue
        print(f"\n--- {name} ---")
        print(f"  {info['desc']}")
        print(f"  Region: {info['region']}")
        choice = input("  [ENTER]=capturar  [s]=saltar: ").lower()
        if choice == "s": print("  Saltado."); continue
        print("  Capturando...")
        img = capture_screen()
        if img: auto_capture(img, name, info["desc"], info["region"])

    print("\n" + "=" * 60)
    print("  Listo! Templates en:", TEMPLATES_DIR)
    print("  Ejecuta: python bot.py")
    print("=" * 60)


if __name__ == "__main__":
    main()
