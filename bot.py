#!/data/data/com.termux/files/usr/bin/python3
"""
Color Bolts Sort Puzzle Bot v3 — Hardened
- Anti-Play-Store: si un ad te manda a Play Store, vuelve automaticamente
- Game-aware: conoce la estructura del juego (board zone, slot zone, UI areas)
- Relanza la app si se cayo
- Anti-Fake-X: solo toca X en zona segura
- Ads adaptativos: espera a que terminen de verdad (30s, 60s, 90s...)
"""

import os, sys, json, time, math, random, logging, subprocess, tempfile, re
from pathlib import Path
from enum import Enum
from typing import Optional
import cv2
import numpy as np

BASE_DIR = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config.json"
TEMPLATES_DIR = BASE_DIR / "templates"
LOGS_DIR = BASE_DIR / "logs"

with open(CONFIG_PATH) as f:
    CONFIG = json.load(f)

PACKAGE = CONFIG["game"]["package"]

def setup_logging():
    LOGS_DIR.mkdir(exist_ok=True)
    level = getattr(logging, CONFIG["debug"]["log_level"], logging.INFO)
    logging.basicConfig(
        level=level, format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.FileHandler(LOGS_DIR / "bot.log"), logging.StreamHandler()],
    )

class GameState(Enum):
    UNKNOWN = "UNKNOWN"; BOLT_SORT = "BOLT_SORT"
    LEVEL_COMPLETE = "LEVEL_COMPLETE"; LEVEL_FAIL = "LEVEL_FAIL"
    OFFER = "OFFER"; AD_INTRUSIVE = "AD_INTRUSIVE"
    AD_REWARD = "AD_REWARD"; LOADING = "LOADING"
    STUCK = "STUCK"; APP_CLOSED = "APP_CLOSED"
    PLAY_STORE = "PLAY_STORE"
    WATCH_AD_PROMPT = "WATCH_AD_PROMPT"

# Paquetes conocidos de tiendas / ads que debemos evitar
KNOWN_STORE_PACKAGES = [
    "com.android.vending",  # Google Play
    "com.sec.android.app.samsungapps",  # Galaxy Store
    "com.amazon.venezia",   # Amazon Appstore
    "com.android.chrome",   # Chrome (ads que abren web)
    "com.google.android.googlequicksearchbox",  # Google App
    "com.facebook.katana",  # Facebook
]

# ============================================================
# FOREGROUND APP DETECTION
# ============================================================

def get_foreground_package() -> str:
    """
    Detecta que app esta en foreground usando dumpsys.
    Returns:
      - package name string si se detecta
      - "UNKNOWN" si no se puede determinar
      - None si hay error
    """
    try:
        r = subprocess.run(
            ["dumpsys", "window", "windows"],
            capture_output=True, text=True, timeout=5
        )
        # Buscar mCurrentFocus o mFocusedApp
        for line in r.stdout.splitlines():
            if "mCurrentFocus" in line or "mFocusedApp" in line:
                # Formato: mCurrentFocus=Window{... com.android.vending ...}
                match = re.search(r'([a-zA-Z0-9._]+/[a-zA-Z0-9._]+)', line)
                if match:
                    return match.group(1).split("/")[0]
                # Intentar extraer directamente
                parts = line.split("}")
                for part in parts:
                    for pk in re.findall(r'[a-zA-Z0-9]+\.[a-zA-Z0-9.]+', part):
                        if pk.count(".") >= 2:
                            return pk
        return "UNKNOWN"
    except Exception as e:
        return None

def is_our_game_in_foreground() -> bool:
    fg = get_foreground_package()
    if fg is None:
        return True  # no se pudo determinar, asumir que si
    return fg == PACKAGE or PACKAGE in fg

def is_play_store_in_foreground() -> bool:
    fg = get_foreground_package()
    if fg is None: return False
    return fg in KNOWN_STORE_PACKAGES

# ============================================================
# SCREEN
# ============================================================

class ScreenCapture:
    def __init__(self):
        self.resolution = (0, 0)
        self._use_fallback = True
        try:
            subprocess.run(["termux-screencap", "--help"], capture_output=True, timeout=3)
            self._use_fallback = False
        except: pass

    def capture(self) -> Optional[np.ndarray]:
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp_path = tmp.name; tmp.close()
        try:
            cmd = (["screencap", "-p", tmp_path] if self._use_fallback
                   else ["termux-screencap", tmp_path])
            r = subprocess.run(cmd, capture_output=True, timeout=10)
            if r.returncode != 0: return None
            img = cv2.imread(tmp_path)
            if img is None: return None
            if self.resolution == (0, 0):
                self.resolution = (img.shape[1], img.shape[0])
                logging.info(f"Resolucion: {self.resolution}")
            return img
        except Exception as e:
            logging.error(f"Screen: {e}"); return None
        finally:
            try: os.unlink(tmp_path)
            except: pass

# ============================================================
# ACTIONS
# ============================================================

class Actions:
    @staticmethod
    def tap(x, y):
        jx, jy = random.randint(-5, 5), random.randint(-5, 5)
        try:
            subprocess.run(["termux-tap", str(x+jx), str(y+jy)], capture_output=True, timeout=5)
        except: pass

    @staticmethod
    def tap_center(x, y, w, h):
        Actions.tap(x + w//2, y + h//2)

    @staticmethod
    def press_back():
        try: subprocess.run(["input", "keyevent", "KEYCODE_BACK"], capture_output=True, timeout=3)
        except: pass

    @staticmethod
    def press_home():
        try: subprocess.run(["input", "keyevent", "KEYCODE_HOME"], capture_output=True, timeout=3)
        except: pass

    @staticmethod
    def launch_app():
        logging.warning("Relanzando app...")
        try:
            subprocess.run(["monkey", "-p", PACKAGE, "1"], capture_output=True, timeout=10)
        except: pass

    @staticmethod
    def launch_app_am():
        """Relanzar usando am start (mas confiable que monkey)."""
        try:
            subprocess.run(
                ["am", "start", "-n", f"{PACKAGE}/.MainActivity"],
                capture_output=True, timeout=10
            )
        except:
            Actions.launch_app()

    @staticmethod
    def random_sleep(base=0.5, variance=0.3):
        time.sleep(base + random.uniform(0, variance))

# ============================================================
# VISION
# ============================================================

class Vision:
    """
    Conoce la estructura del juego:
    - Board zone: 20%-65% de la pantalla (donde estan los pernos)
    - Slot zone: 65%-85% (donde caen los pernos)
    - UI zone: 0%-15% y 85%-100% (botones, HUD)
    - Ad zone: pantalla completa con overlays
    """

    def __init__(self):
        self.templates = {}
        self._load_templates()

    def _load_templates(self):
        TEMPLATES_DIR.mkdir(exist_ok=True)
        for f in sorted(TEMPLATES_DIR.glob("*.png")):
            img = cv2.imread(str(f))
            if img is not None:
                self.templates[f.stem] = img

    # --- Game structure ---

    def get_board_roi(self, h, w):
        """Zona del tablero de juego (donde estan los pernos atornillados)."""
        return (int(w*0.05), int(h*0.20), int(w*0.90), int(h*0.45))

    def get_slot_roi(self, h, w):
        """Zona inferior donde caen los pernos ya ordenados."""
        return (int(w*0.05), int(h*0.65), int(w*0.90), int(h*0.20))

    def get_ui_roi(self, h, w):
        """Zona superior de UI (nivel, monedas, etc)."""
        return (0, 0, w, int(h*0.15))

    # --- Template matching ---

    def find_template(self, screen, name, threshold=None):
        if threshold is None: threshold = CONFIG["templates"]["threshold"]
        if name not in self.templates: return None
        t = self.templates[name]
        if screen.shape[0] < t.shape[0] or screen.shape[1] < t.shape[1]: return None
        r = cv2.matchTemplate(screen, t, cv2.TM_CCOEFF_NORMED)
        _, mv, _, ml = cv2.minMaxLoc(r)
        if mv >= threshold:
            return (ml[0], ml[1], t.shape[1], t.shape[0], mv)
        return None

    def find_any_template(self, screen, names, threshold=None):
        for n in names:
            m = self.find_template(screen, n, threshold)
            if m: return m
        return None

    # --- Safe close (anti-fake-X) ---

    def find_safe_close(self, screen):
        """
        Busca botones de cierre SEGUROS.
        Anti-fake-X:
        - X solo en top 12% de pantalla
        - X solo si < 60px
        - Prefiere texto Close/Skip/Return
        - Ignora X que esten a > 250px de la esquina
        """
        h, w = screen.shape[:2]
        top_margin = int(h * 0.12)

        # 1. Texto primero
        text_btn = self.find_any_template(screen, [
            "close_ad", "skip_ad", "continue_btn", "return_btn", "close_btn"
        ], threshold=0.5)
        if text_btn:
            x, y, bw, bh, conf = text_btn
            return text_btn

        # 2. X solo en top 12%
        top_region = screen[0:top_margin, 0:w]
        gray = cv2.cvtColor(top_region, cv2.COLOR_BGR2GRAY)
        _, th = cv2.threshold(gray, 210, 255, cv2.THRESH_BINARY)
        cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        candidates = []
        for c in cnts:
            x, y, bw, bh = cv2.boundingRect(c)
            area = bw * bh
            if area < 40 or area > 3600: continue
            aspect = bw / max(bh, 1)
            if aspect < 0.4 or aspect > 2.5: continue
            dist_tr = math.hypot(x + bw//2 - w, y + bh//2)
            dist_tl = math.hypot(x + bw//2, y + bh//2)
            min_dist = min(dist_tr, dist_tl)
            roi = gray[y:y+bh, x:x+bw]
            if roi.size > 0 and np.mean(roi) > 210:
                candidates.append((min_dist, x, y, bw, bh))

        if candidates:
            candidates.sort(key=lambda c: c[0])
            if candidates[0][0] < 250:
                _, x, y, bw, bh = candidates[0]
                return (x, y, bw, bh, 0.85)

        # 3. Template X solo en zona segura
        x_t = self.find_any_template(screen, ["close_x", "x_button"], threshold=0.65)
        if x_t:
            x, y, bw, bh, conf = x_t
            if y < top_margin and bw < 60:
                return x_t

        return None

    # --- Bolt detection (conocimiento del juego) ---

    def find_bolts(self, screen) -> list:
        """
        Detecta pernos SOLO en la board zone.
        El juego tiene pernos redondos de colores en la parte media-superior.
        """
        h, w = screen.shape[:2]
        bx, by, bw, bh = self.get_board_roi(h, w)
        board = screen[by:by+bh, bx:bx+bw]

        hsv = cv2.cvtColor(board, cv2.COLOR_BGR2HSV)
        bolts = []

        for color_name, (lower, upper) in CONFIG["bolts"]["hsv_ranges"].items():
            mask = cv2.inRange(hsv, np.array(lower), np.array(upper))
            mask = cv2.GaussianBlur(mask, (5, 5), 0)
            kernel = np.ones((3,3), np.uint8)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
            cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

            for c in cnts:
                area = cv2.contourArea(c)
                if area < CONFIG["bolts"]["min_area"] or area > CONFIG["bolts"]["max_area"]:
                    continue
                peri = cv2.arcLength(c, True)
                if peri == 0: continue
                circ = 4 * math.pi * area / (peri * peri)
                if circ < CONFIG["bolts"]["circularity_min"]: continue
                x, y, wb, hb = cv2.boundingRect(c)
                bolts.append({
                    "x": x + bx, "y": y + by,
                    "w": wb, "h": hb,
                    "cx": x + bx + wb//2,
                    "cy": y + by + hb//2,
                    "area": area, "color": color_name,
                    "circularity": circ,
                })

        return bolts

    def find_accessible_bolts(self, bolts, img_shape) -> list:
        """Detecta pernos accesibles (no bloqueados por otros encima)."""
        accesible = []
        for b in bolts:
            blocked = False
            for other in bolts:
                if other is b: continue
                if other["cy"] < b["cy"] - b["h"]//3:
                    overlap_x = max(0, min(b["x"]+b["w"], other["x"]+other["w"])
                                      - max(b["x"], other["x"]))
                    if overlap_x > b["w"] * 0.3:
                        blocked = True; break
            if not blocked:
                accesible.append(b)
        return accesible

    def find_target_slots(self, screen) -> list:
        """Detecta slots en la zona inferior del juego."""
        h, w = screen.shape[:2]
        sx, sy, sw, sh = self.get_slot_roi(h, w)
        bottom = screen[sy:sy+sh, sx:sx+sw]
        hsv = cv2.cvtColor(bottom, cv2.COLOR_BGR2HSV)
        slots = []
        for color_name, (lower, upper) in CONFIG["bolts"]["hsv_ranges"].items():
            mask = cv2.inRange(hsv, np.array(lower), np.array(upper))
            mask = cv2.GaussianBlur(mask, (5, 5), 0)
            cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in cnts:
                area = cv2.contourArea(c)
                if area < 150 or area > 5000: continue
                x, y, ws, hs = cv2.boundingRect(c)
                slots.append({
                    "x": x+sx, "y": y+sy, "w": ws, "h": hs,
                    "cx": x+sx+ws//2, "cy": y+sy+hs//2,
                    "color": color_name,
                })
        return slots

    def match_bolt_to_slot(self, bolt, slots):
        same = [s for s in slots if s["color"] == bolt["color"]]
        if not same: return None
        same.sort(key=lambda s: math.hypot(s["cx"]-bolt["cx"], s["cy"]-bolt["cy"]))
        return same[0]

    # --- Ad / Offer detection (game-aware) ---

    def is_ad_playing(self, screen, prev_screen=None) -> bool:
        """
        Detecta anuncio reproduciendose.
        El juego NUNCA tiene bordes blancos planos en la esquina superior.
        Si la esquina superior derecha es blanca plana, es un ad.
        """
        h, w = screen.shape[:2]
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)

        # Esquina superior derecha blanca y plana = ad
        tr = gray[0:int(h*0.06), int(w*0.7):w]
        if tr.size > 0 and np.mean(tr) > 200 and np.std(tr) < 25:
            return True

        # Esquina superior izquierda blanca y plana = ad
        tl = gray[0:int(h*0.06), 0:int(w*0.08)]
        if tl.size > 0 and np.mean(tl) > 200 and np.std(tl) < 25:
            return True

        # Cambio drasticos vs pantalla anterior + sin pernos = ad
        bolts = self.find_bolts(screen)
        if prev_screen is not None and len(bolts) < 3:
            diff = cv2.absdiff(
                cv2.resize(gray, (80, 140)),
                cv2.resize(cv2.cvtColor(prev_screen, cv2.COLOR_BGR2GRAY), (80, 140))
            )
            if np.mean(diff) > 60:
                return True

        return False

    def is_ad_finished(self, screen) -> Optional[tuple]:
        """Detecta si el ad termino (boton Close/Return/Continue visible)."""
        return self.find_any_template(screen, [
            "close_ad", "return_btn", "continue_btn", "close_btn", "skip_ad"
        ], threshold=0.45)

    def is_reward_ad_prompt(self, screen) -> Optional[tuple]:
        """Boton 'Watch ad for reward'."""
        m = self.find_any_template(screen, [
            "watch_ad", "reward_ad", "free_coins", "free_reward", "ad_bonus"
        ], threshold=0.5)
        if m: return m
        # Heuristica: texto brillante en centro
        h, w = screen.shape[:2]
        cx, cy = self.get_ui_roi(h, w)
        center = screen[cy:cy+h//2, cx:cx+w]
        gray = cv2.cvtColor(center, cv2.COLOR_BGR2GRAY)
        _, th = cv2.threshold(gray, 210, 255, cv2.THRESH_BINARY)
        cnts, _ = cv2.findContours(th, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        large = [cv2.boundingRect(c) for c in cnts if cv2.contourArea(c) > 4000]
        if large:
            return (w//3, h//2, w//3, h//8, 0.4)
        return None

    def is_dark_overlay(self, screen):
        h, w = screen.shape[:2]
        top = screen[0:int(h*0.2), 0:w]
        return np.mean(cv2.cvtColor(top, cv2.COLOR_BGR2GRAY)) < 40

    def is_loading(self, screen):
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        return np.mean(gray) > 220 and np.std(gray) < 25

    def is_level_complete(self, screen) -> Optional[tuple]:
        m = self.find_any_template(screen, [
            "next_level", "next_btn", "continue_btn", "level_complete", "win"
        ], threshold=0.5)
        if m: return m
        # Heuristica nivel completado: texto brillante central
        h, w = screen.shape[:2]
        center = screen[h//3:2*h//3, w//4:3*w//4]
        gray = cv2.cvtColor(center, cv2.COLOR_BGR2GRAY)
        _, th = cv2.threshold(gray, 230, 255, cv2.THRESH_BINARY)
        if np.sum(th > 0) / th.size > 0.12:
            return (w//3, h//2, w//3, h//5, 0.4)
        return None

    def is_game_over(self, screen) -> Optional[tuple]:
        return self.find_any_template(screen, ["game_over", "failed", "try_again", "retry_btn"], 0.45)

    def is_playstore_screen(self, screen) -> bool:
        """Detecta si estamos en Google Play o tienda."""
        fg = get_foreground_package()
        if fg and fg in KNOWN_STORE_PACKAGES:
            return True
        # Heuristica visual: fondo blanco, texto "Install" o "Open"
        h, w = screen.shape[:2]
        gray = cv2.cvtColor(screen, cv2.COLOR_BGR2GRAY)
        mean_b = np.mean(gray)
        if mean_b > 200 and np.std(gray) < 60:
            return self.find_any_template(screen, ["install_btn", "open_btn", "google_play"], 0.3) is not None
        return False

# ============================================================
# FSM
# ============================================================

class BotFSM:
    def __init__(self, screen, vision):
        self.screen = screen
        self.vision = vision
        self.state = GameState.UNKNOWN
        self.last_state = GameState.UNKNOWN
        self.state_cycles = 0
        self.idle_cycles = 0
        self.prev_screen = None
        self.stuck_count = 0
        self.bolts_history = []
        self.ad_start_time = None
        self.ad_close_attempts = 0
        self.recent_taps = []
        self.game_relaunches = 0
        self.play_store_exits = 0
        self.last_foreground_check = 0
        self.last_fg_package = ""

    def _check_foreground(self) -> str:
        """Verifica que app esta en foreground. Cachea resultado 1s."""
        now = time.time()
        if now - self.last_foreground_check > 1.0:
            self.last_fg_package = get_foreground_package()
            self.last_foreground_check = now
        return self.last_fg_package

    def determine_state(self, img) -> GameState:
        fg = self._check_foreground()

        # PRIORIDAD 1: App cerrada o en background
        if fg is None:
            return GameState.UNKNOWN
        if fg in KNOWN_STORE_PACKAGES:
            logging.warning(f"Detectado {fg} en foreground!")
            return GameState.PLAY_STORE
        if not (fg == PACKAGE or PACKAGE in fg):
            # No es el juego pero tampoco tienda conocida
            # Podria ser otro ad (Chrome, etc)
            if fg != "UNKNOWN":
                logging.warning(f"App inesperada: {fg}")
                return GameState.PLAY_STORE

        # PRIORIDAD 2: Pantallas del juego
        if self.vision.is_dark_overlay(img):
            reward = self.vision.is_reward_ad_prompt(img)
            if reward and CONFIG["ads"]["watch_reward_ads"]:
                return GameState.WATCH_AD_PROMPT
            return GameState.OFFER

        if self.vision.is_loading(img):
            return GameState.LOADING

        if self.vision.is_ad_playing(img, self.prev_screen):
            if self.state in [GameState.AD_REWARD, GameState.WATCH_AD_PROMPT]:
                return GameState.AD_REWARD
            if self.vision.is_ad_finished(img):
                return GameState.AD_REWARD if self.state in [GameState.AD_REWARD, GameState.WATCH_AD_PROMPT] else GameState.AD_INTRUSIVE
            return GameState.AD_INTRUSIVE

        if self.vision.is_ad_finished(img):
            if self.state in [GameState.AD_REWARD, GameState.WATCH_AD_PROMPT]:
                return GameState.AD_REWARD
            if self.state == GameState.AD_INTRUSIVE:
                return GameState.AD_INTRUSIVE

        reward = self.vision.is_reward_ad_prompt(img)
        if reward and CONFIG["ads"]["watch_reward_ads"]:
            return GameState.WATCH_AD_PROMPT

        complete = self.vision.is_level_complete(img)
        if complete: return GameState.LEVEL_COMPLETE

        failed = self.vision.is_game_over(img)
        if failed: return GameState.LEVEL_FAIL

        close = self.vision.find_safe_close(img)
        if close and close[1] < img.shape[0] * 0.12:
            return GameState.OFFER

        bolts = self.vision.find_bolts(img)
        if len(bolts) >= 1:
            return GameState.BOLT_SORT

        if self.state == GameState.BOLT_SORT and len(bolts) == 0:
            return GameState.LEVEL_COMPLETE

        return GameState.UNKNOWN

    def run_cycle(self) -> bool:
        img = self.screen.capture()
        if img is None:
            Actions.random_sleep(1.0)
            return True

        new_state = self.determine_state(img)
        self.prev_screen = img

        if new_state != self.state:
            if not (self.state == GameState.AD_REWARD and new_state == GameState.AD_REWARD):
                logging.info(f"{self.state.value} -> {new_state.value}")
            self.state_cycles = 0
            self.stuck_count = 0
            if new_state in [GameState.AD_REWARD, GameState.WATCH_AD_PROMPT]:
                self.ad_start_time = time.time()
        else:
            self.state_cycles += 1

        self.last_state = self.state
        self.state = new_state

        if self.state in [GameState.UNKNOWN, GameState.LOADING]:
            self.idle_cycles += 1
        else:
            self.idle_cycles = 0

        if self.idle_cycles >= CONFIG["timing"]["max_idle_cycles"]:
            logging.warning(f"Atascado {self.idle_cycles} ciclos")
            self._emergency_reset()
            self.idle_cycles = 0

        handler = {
            GameState.BOLT_SORT: self._handle_bolt_sort,
            GameState.LEVEL_COMPLETE: self._handle_level_complete,
            GameState.LEVEL_FAIL: self._handle_level_fail,
            GameState.OFFER: self._handle_offer,
            GameState.AD_INTRUSIVE: self._handle_ad_intrusive,
            GameState.AD_REWARD: self._handle_ad_reward,
            GameState.WATCH_AD_PROMPT: self._handle_watch_ad_prompt,
            GameState.LOADING: self._handle_loading,
            GameState.STUCK: self._handle_stuck,
            GameState.APP_CLOSED: self._handle_app_closed,
            GameState.PLAY_STORE: self._handle_play_store,
            GameState.UNKNOWN: self._handle_unknown,
        }.get(self.state, self._handle_unknown)
        handler(img)
        Actions.random_sleep(CONFIG["timing"]["loop_interval"], 0.25)
        return True

    def run(self):
        setup_logging()
        logging.info("=" * 55)
        logging.info("  COLOR BOLTS SORT BOT v3")
        logging.info("  Anti-Play-Store | Anti-Fake-X | Game-aware")
        logging.info("=" * 55)
        logging.info(f"Resolucion: {self.screen.resolution}")
        logging.info(f"Package: {PACKAGE}")
        logging.info(f"Ver ads recompensa: {CONFIG['ads']['watch_reward_ads']}")
        logging.info(f"Timeout ads: {CONFIG['ads']['max_watch_seconds']}s")
        logging.info("=" * 55)
        logging.info("Iniciando en 5s...")
        for i in range(5, 0, -1):
            logging.info(f"  {i}..."); time.sleep(1)
        try:
            while True:
                if not self.run_cycle(): break
        except KeyboardInterrupt:
            logging.info("Detenido.")
        except Exception as e:
            logging.exception(f"Error: {e}")

    # ========== HANDLERS ==========

    def _handle_bolt_sort(self, img):
        bolts = self.vision.find_bolts(img)
        if len(bolts) < 1: return
        accesible = self.vision.find_accessible_bolts(bolts, img.shape)
        if not accesible: accesible = bolts
        slots = self.vision.find_target_slots(img)

        target = self._select_best_bolt(accesible, slots, img.shape)
        if target:
            cx, cy = target["cx"], target["cy"]
            recent = [(tx, ty) for tx, ty, _ in self.recent_taps[-4:]]
            if any(abs(cx-tx) < 15 and abs(cy-ty) < 15 for tx, ty in recent):
                alt = self._select_alternative(accesible)
                if alt: target = alt; cx, cy = target["cx"], target["cy"]

            logging.info(f"Tap {target['color']} ({cx},{cy})"
                         f"{' [A]' if target in accesible else ''}")
            Actions.tap(cx, cy)
            self.recent_taps.append((cx, cy, time.time()))
            if len(self.recent_taps) > 15: self.recent_taps.pop(0)

            self.bolts_history.append(len(bolts))
            if len(self.bolts_history) > 8: self.bolts_history.pop(0)

            if len(self.bolts_history) >= 5:
                if all(b == self.bolts_history[-1] for b in self.bolts_history[-3:]):
                    self.stuck_count += 1
                    if self.stuck_count >= 3:
                        self.stuck_count = 0
                        self._try_powerup_or_alternative(img)
        else:
            h, w = img.shape[:2]; Actions.tap(w//2, int(h*0.85))

    def _select_best_bolt(self, bolts, slots, shape):
        h, w = shape[:2]
        scored = []
        for b in bolts:
            score = b["circularity"] * 10
            score += (1.0 - b["cy"] / h) * 5
            slot = self.vision.match_bolt_to_slot(b, slots)
            if slot:
                dist = math.hypot(b["cx"] - slot["cx"], b["cy"] - slot["cy"])
                score += (1.0 - min(dist / w, 1.0)) * 3
            for px, py, _ in self.recent_taps:
                if abs(b["cx"]-px) < 20 and abs(b["cy"]-py) < 20:
                    score -= 5
            scored.append((score, b))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[0][1] if scored else None

    def _select_alternative(self, bolts):
        if len(bolts) < 2: return None
        for b in bolts:
            if not any(abs(b["cx"]-px) < 20 and abs(b["cy"]-py) < 20
                       for px, py, _ in self.recent_taps[-6:]):
                return b
        return bolts[-1]

    def _try_powerup_or_alternative(self, img):
        ham = self.vision.find_any_template(img, ["hammer", "powerup", "bomb", "clean"], 0.5)
        if ham:
            x, y, wb, hb, _ = ham; Actions.tap_center(x, y, wb, hb)
            logging.info(f"Power-up: ({x},{y})"); Actions.random_sleep(1.5)
        else:
            h, w = img.shape[:2]
            for _ in range(3):
                rx = random.randint(w//4, 3*w//4)
                ry = random.randint(int(h*0.2), int(h*0.6))
                Actions.tap(rx, ry); Actions.random_sleep(0.3)

    def _handle_level_complete(self, img):
        btn = self.vision.is_level_complete(img)
        if btn:
            x, y, wb, hb, conf = btn
            logging.info(f"Nivel OK! Siguiente (conf={conf:.2f})")
            Actions.tap_center(x, y, wb, hb)
        else:
            h, w = img.shape[:2]
            Actions.tap(w//2, int(h*0.65))
        self.bolts_history.clear(); self.recent_taps.clear(); self.stuck_count = 0
        Actions.random_sleep(1.5)

    def _handle_level_fail(self, img):
        retry = self.vision.is_game_over(img)
        if retry:
            x, y, wb, hb, _ = retry; Actions.tap_center(x, y, wb, hb)
        else:
            Actions.tap(img.shape[1]//2, int(img.shape[0]*0.55))
        Actions.random_sleep(1.0); self.bolts_history.clear()

    def _handle_offer(self, img):
        btn = self.vision.find_safe_close(img)
        if btn:
            x, y, wb, hb, conf = btn
            if y < img.shape[0] * 0.12:
                logging.info(f"Cerrando oferta ({x},{y})")
                Actions.tap(x, y); Actions.random_sleep(0.8); return
        # Fallback esquina segura
        h, w = img.shape[:2]
        Actions.tap(w-20, 20); Actions.random_sleep(0.3)
        Actions.tap(w-20, 45); Actions.random_sleep(0.3)
        Actions.press_back(); Actions.random_sleep(0.5)
        Actions.tap(w//2, int(h*0.55))

    def _handle_ad_intrusive(self, img):
        elapsed = self.state_cycles * CONFIG["timing"]["loop_interval"]
        finished = self.vision.is_ad_finished(img)
        if finished:
            x, y, wb, hb, conf = finished
            logging.info(f"Ad cerrado ({x},{y})"); Actions.tap_center(x, y, wb, hb)
            Actions.random_sleep(1.0); return
        btn = self.vision.find_safe_close(img)
        if btn:
            x, y, wb, hb, conf = btn
            if y < img.shape[0] * 0.12:
                Actions.tap_center(x, y, wb, hb); Actions.random_sleep(0.8); return
        if elapsed > CONFIG["ads"]["close_intrusive_after_seconds"]:
            h, w = img.shape[:2]
            Actions.tap(w-15, 15); Actions.random_sleep(0.3)
            Actions.tap(15, 15); Actions.random_sleep(0.3)
            if elapsed > 30:
                Actions.press_back(); Actions.random_sleep(0.5)

    def _handle_ad_reward(self, img):
        """Ad con recompensa: esperar fin real y cobrar."""
        elapsed = time.time() - (self.ad_start_time or time.time())
        max_wait = CONFIG["ads"]["max_watch_seconds"]
        logging.debug(f"Ad reward: {elapsed:.0f}s")

        finished = self.vision.is_ad_finished(img)
        if finished:
            x, y, wb, hb, conf = finished
            h, _ = img.shape[:2]
            if y > h*0.3 or y < h*0.12:
                logging.info(f"Ad terminado! Close/Return ({x},{y})")
                Actions.tap_center(x, y, wb, hb)
                Actions.random_sleep(1.5)
                self._collect_reward(img)
                self.ad_start_time = None; return

        btn = self.vision.find_safe_close(img)
        if btn and btn[4] > 0.5:
            x, y, wb, hb, conf = btn
            h, _ = img.shape[:2]
            if y < h*0.10 and elapsed > 5:
                logging.info(f"Close en ad ({x},{y})"); Actions.tap(x, y)
                Actions.random_sleep(1.0); self._collect_reward(img)
                self.ad_start_time = None; return

        if elapsed > max_wait:
            logging.warning(f"Timeout {max_wait}s. Cerrando...")
            h, w = img.shape[:2]
            for tx, ty in [(w-20,20), (20,20), (w//2, h//2)]:
                Actions.tap(tx, ty); Actions.random_sleep(0.3)
            Actions.press_back(); self._collect_reward(img)
            self.ad_start_time = None; return

        Actions.random_sleep(1.0, 0.5)

    def _collect_reward(self, img):
        h, w = img.shape[:2] if img is not None else (1920, 1080)
        for _ in range(4):
            Actions.tap(w//2, int(h*0.55)); Actions.random_sleep(0.4, 0.2)
        collect = self.vision.find_any_template(
            img, ["collect", "claim", "reward_btn", "get_reward"], 0.5) if img else None
        if collect:
            x, y, wb, hb, _ = collect; Actions.tap_center(x, y, wb, hb)
        Actions.random_sleep(0.8)

    def _handle_watch_ad_prompt(self, img):
        if not CONFIG["ads"]["watch_reward_ads"]:
            self.state = GameState.OFFER; self._handle_offer(img); return
        btn = self.vision.is_reward_ad_prompt(img)
        if btn:
            x, y, wb, hb, _ = btn
            logging.info(f"Watch ad ({x},{y})"); Actions.tap_center(x, y, wb, hb)
            self.ad_start_time = time.time(); Actions.random_sleep(2.0); return
        h, w = img.shape[:2]
        for yr in [0.5, 0.55, 0.6, 0.65]:
            Actions.tap(w//2, int(h*yr)); Actions.random_sleep(0.2)

    def _handle_play_store(self, img=None):
        """
        CRITICO: Si un ad nos mando a Play Store, salir y volver al juego.
        """
        self.play_store_exits += 1
        logging.warning(f"En Play Store/tienda! Saliendo... (#{self.play_store_exits})")

        # 1. Presionar Back varias veces para salir de Play Store
        for i in range(5):
            Actions.press_back()
            Actions.random_sleep(0.3, 0.1)

        # 2. Verificar si ya estamos en el juego
        Actions.random_sleep(1.0)
        if is_our_game_in_foreground():
            logging.info("De vuelta en el juego!")
            self.state = GameState.UNKNOWN
            return

        # 3. Si no, presionar Home y relanzar
        logging.warning("No se pudo volver con Back. Usando Home + relanzar...")
        Actions.press_home()
        Actions.random_sleep(1.0)
        Actions.launch_app_am()
        Actions.random_sleep(3.0, 1.0)

        # 4. Verificar que logramos salir
        if not is_our_game_in_foreground():
            Actions.random_sleep(2.0)
            Actions.launch_app_am()
            Actions.random_sleep(3.0)

        self.state = GameState.UNKNOWN
        self.bolts_history.clear(); self.recent_taps.clear(); self.stuck_count = 0

    def _handle_loading(self, img):
        logging.debug("Loading..."); Actions.random_sleep(2.0, 0.5)

    def _handle_stuck(self, img):
        self._try_powerup_or_alternative(img); Actions.random_sleep(1.0)

    def _handle_unknown(self, img):
        logging.debug(f"Unknown ({self.state_cycles})")
        if self.state_cycles > 10:
            self._emergency_reset()
        else:
            h, w = img.shape[:2]; Actions.tap(w//2, h//2); Actions.random_sleep(0.5, 0.2)

    def _handle_app_closed(self, img=None):
        logging.warning(f"App cerrada. Relanzando...")
        Actions.launch_app_am()
        self.game_relaunches += 1
        Actions.random_sleep(3.0, 1.0)
        if not is_our_game_in_foreground():
            Actions.random_sleep(2.0); Actions.launch_app_am(); Actions.random_sleep(3.0)
        self.bolts_history.clear(); self.recent_taps.clear()

    def _emergency_reset(self):
        logging.info("Emergency reset...")
        for _ in range(3):
            Actions.press_back(); Actions.random_sleep(0.3, 0.1)
        if not is_our_game_in_foreground():
            self._handle_app_closed()
        Actions.random_sleep(1.0)
        self.bolts_history.clear(); self.recent_taps.clear(); self.stuck_count = 0

# ============================================================
# MAIN
# ============================================================

def main():
    screen = ScreenCapture()
    vision = Vision()
    if len(vision.templates) == 0:
        logging.info("Sin templates. Usando solo colores + heuristicas.")
        logging.info("Para cerrar ads mejor, ejecuta: python capture_templates.py")
    bot = BotFSM(screen, vision)
    bot.run()

if __name__ == "__main__":
    main()
