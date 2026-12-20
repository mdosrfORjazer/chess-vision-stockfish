import ctypes
from ctypes import wintypes
import datetime
import json
import math
import os
import queue
import random
import subprocess
import threading
import time
import tkinter as tk
import traceback
import cv2
import numpy as np
import mss
import chess
import chess.pgn

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

winmm = None
try:
    winmm = ctypes.WinDLL("winmm")
    winmm.timeBeginPeriod(1)
except Exception:
    winmm = None

STOCKFISH_PATH = r"C:\path\to\your\stockfish.exe"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "chesscom_hint_config.json")
LEGACY_CONFIG_PATH = os.path.join(BASE_DIR, "chesscom_v3_config.json")
TEMPLATES_PATH = os.path.join(BASE_DIR, "chesscom_templates.npz")
PGN_LOG_PATH = os.path.join(BASE_DIR, "chesscom_games.pgn")

START_FEN = chess.Board().board_fen()
MULTIPV_COUNT = 5
BADGE_BAR_H = 28

SPEED_MODES = {
    "fast": {
        "label": "FAST",
        "loop_sleep": 0.015,
        "overlay_ms": 16,
        "stable_req": 2,
        "fuzzy_stable_req": 2,
        "fuzzy_hold_s": 0.06,
        "fix_turn_hold_s": 0.40,
        "rescan_hold_s": 0.85,
        "movetime_key": "fast_movetime",
    },
    "deep": {
        "label": "DEEP",
        "loop_sleep": 0.020,
        "overlay_ms": 20,
        "stable_req": 3,
        "fuzzy_stable_req": 3,
        "fuzzy_hold_s": 0.10,
        "fix_turn_hold_s": 0.50,
        "rescan_hold_s": 1.00,
        "movetime_key": "deep_movetime",
    },
}

ELO_PROFILES = [
    {
        "label": "1200 ELO",
        "short_label": "1200",
        "full_strength": False,
        "max_acc": 72.0,
        "target_acc": 66.0,
        "normal_cp_cap": 95.0,
        "steer_cp_cap": 155.0,
        "mistake_cp_range": (80.0, 165.0),
        "small_mistakes": (3, 5),
        "fast_movetime": 45,
        "deep_movetime": 160,
    },
    {
        "label": "1450 ELO",
        "short_label": "1450",
        "full_strength": False,
        "max_acc": 78.0,
        "target_acc": 72.0,
        "normal_cp_cap": 70.0,
        "steer_cp_cap": 130.0,
        "mistake_cp_range": (70.0, 145.0),
        "small_mistakes": (2, 4),
        "fast_movetime": 55,
        "deep_movetime": 200,
    },
    {
        "label": "1750 ELO",
        "short_label": "1750",
        "full_strength": False,
        "max_acc": 84.0,
        "target_acc": 79.0,
        "normal_cp_cap": 52.0,
        "steer_cp_cap": 110.0,
        "mistake_cp_range": (60.0, 130.0),
        "small_mistakes": (2, 3),
        "fast_movetime": 65,
        "deep_movetime": 240,
    },
    {
        "label": "MAX (≤88%)",
        "short_label": "≤88%",
        "full_strength": False,
        "max_acc": 88.0,
        "target_acc": 83.5,
        "normal_cp_cap": 38.0,
        "steer_cp_cap": 95.0,
        "mistake_cp_range": (55.0, 120.0),
        "small_mistakes": (2, 3),
        "fast_movetime": 80,
        "deep_movetime": 300,
    },
    {
        "label": "FULL 100%",
        "short_label": "100%",
        "full_strength": True,
        "max_acc": 100.0,
        "target_acc": 100.0,
        "normal_cp_cap": 0.0,
        "steer_cp_cap": 0.0,
        "mistake_cp_range": (0.0, 0.0),
        "small_mistakes": (0, 0),
        "fast_movetime": 100,
        "deep_movetime": 400,
    },
]

PIECE_SYMBOLS = "PNBRQKpnbrqk"
ERODE_KERNEL = np.ones((3, 3), np.uint8)
CLOSE_KERNEL = np.ones((5, 5), np.uint8)


class PGNLogger:
    def __init__(self, path):
        self.path = path
        self.initial_fen = None
        self.moves = []
        self.is_white = True
        self.profile_label = ""
        self.saved_current = False

    def start_new(self, board, is_white, profile_label=""):
        self.initial_fen = board.fen()
        self.moves = []
        self.is_white = bool(is_white)
        self.profile_label = profile_label
        self.saved_current = False

    def record_move(self, move):
        if self.initial_fen is None:
            return
        self.moves.append(move)
        self.saved_current = False

    def pop_move(self):
        if self.moves:
            self.moves.pop()
            self.saved_current = False

    def save(self, result="*", reason="auto"):
        if self.saved_current or self.initial_fen is None or len(self.moves) < 4:
            return False
        try:
            start_board = chess.Board(self.initial_fen)
            game = chess.pgn.Game()
            if start_board.board_fen() != START_FEN or start_board.turn != chess.WHITE:
                game.setup(start_board)

            now = datetime.datetime.now()
            game.headers["Event"] = f"Chess Hint ({self.profile_label or 'Hint'})"
            game.headers["Site"] = "Desktop"
            game.headers["Date"] = now.strftime("%Y.%m.%d")
            game.headers["Time"] = now.strftime("%H:%M:%S")
            game.headers["White"] = "You" if self.is_white else "Opponent"
            game.headers["Black"] = "Opponent" if self.is_white else "You"
            game.headers["Result"] = result if result in ("1-0", "0-1", "1/2-1/2") else "*"

            node = game
            sim = start_board.copy(stack=False)
            valid_count = 0
            for mv in self.moves:
                if mv in sim.legal_moves:
                    node = node.add_variation(mv)
                    sim.push(mv)
                    valid_count += 1
                else:
                    break

            if valid_count < 4:
                return False

            with open(self.path, "a", encoding="utf-8") as f:
                print(game, file=f)
                print("", file=f)

            self.saved_current = True
            print(f"[PGN] Game saved ({reason}): {valid_count} plies -> {os.path.basename(self.path)}")
            return True
        except Exception as e:
            print(f"[!] PGN write error: {e}")
            return False


def cp_to_win_pct(cp):
    cp_clamped = max(-1000.0, min(1000.0, float(cp)))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp_clamped)) - 1.0)


def win_loss_to_accuracy(win_before, win_after):
    delta = max(0.0, float(win_before) - float(win_after))
    acc = 103.1668 * math.exp(-0.04354 * delta) - 3.1669
    return max(0.0, min(100.0, acc))


def format_score_label(cand):
    if cand["kind"] == "mate":
        return f"(M{cand['val']})"
    return f"({cand['val'] / 100.0:+.2f})"


def classify_move_style(cand, tag, is_mistake):
    if cand["kind"] == "mate" and cand["val"] > 0:
        return "♔", "#FFD700"
    if cand["kind"] == "mate" and cand["val"] < 0:
        return "!", "#FF4D4D"
    if tag == "only":
        return "!", "#FF4D4D"
    if is_mistake:
        return "?", "#FF9933"
    if tag in ("acc.drop", "corr.mistake"):
        return "?!", "#FFCC00"
    if cand.get("pv_rank", 1) == 1 or cand.get("cp_loss", 0.0) <= 35.0:
        return "★", "#00FF66"
    if cand.get("cp_loss", 0.0) <= 75.0:
        return "?!", "#FFCC00"
    return "?", "#FF9933"


class GameHumanizer:
    def __init__(self, initial_profile):
        self.own_moves_played = 0
        self.move_accs = []
        self.cp_losses = []
        self.mistakes_made = 0
        self.mistake_budget = 0
        self.mistake_windows = []
        self.recorded_keys = set()
        self.summary_logged = False
        self._init_budget(initial_profile)

    def _init_budget(self, profile):
        lo, hi = profile["small_mistakes"]
        if hi <= 0:
            self.mistake_budget = 0
            self.mistake_windows = []
            return
        self.mistake_budget = random.randint(int(lo), int(hi))
        self.mistake_windows = self._build_mistake_windows(self.mistake_budget)

    @staticmethod
    def _build_mistake_windows(budget):
        if budget <= 0:
            return []
        if budget == 1:
            return [(10, 20)]
        if budget == 2:
            return [(7, 15), (18, 28)]
        if budget == 3:
            return [(6, 12), (14, 21), (23, 33)]
        if budget == 4:
            return [(5, 10), (12, 17), (19, 25), (27, 35)]
        return [(5, 9), (11, 15), (17, 22), (24, 29), (31, 38)][:budget]

    def current_avg_acc(self):
        if not self.move_accs:
            return None
        return sum(self.move_accs) / float(len(self.move_accs))

    def current_acpl(self):
        if not self.cp_losses:
            return None
        return sum(self.cp_losses) / float(len(self.cp_losses))

    def log_summary_once(self, reason="game over"):
        if self.summary_logged or self.own_moves_played < 3:
            return
        self.summary_logged = True
        avg_acc = self.current_avg_acc()
        acpl = self.current_acpl()
        acc_s = f"{avg_acc:.1f}%" if avg_acc is not None else "—"
        acpl_s = f"{acpl:.1f} cp" if acpl is not None else "—"
        print(
            f"[=] Summary ({reason}): moves={self.own_moves_played} | "
            f"est.acc={acc_s} | ACPL={acpl_s} | "
            f"mistakes={self.mistakes_made}/{self.mistake_budget}"
        )

    def reset_game(self, profile, reason="reset"):
        self.log_summary_once(reason=reason)
        self.own_moves_played = 0
        self.move_accs = []
        self.cp_losses = []
        self.mistakes_made = 0
        self.recorded_keys.clear()
        self.summary_logged = False
        self._init_budget(profile)

    def _annotate_candidates(self, candidates):
        best = candidates[0]
        win_best = cp_to_win_pct(best["cp_clamped"])
        annotated = []
        for idx, c in enumerate(candidates):
            item = dict(c)
            item["pv_rank"] = idx + 1
            item["cp_loss"] = max(0.0, best["cp_raw"] - c["cp_raw"])
            win_c = cp_to_win_pct(c["cp_clamped"])
            item["move_acc"] = win_loss_to_accuracy(win_best, win_c)
            annotated.append(item)
        return best, annotated

    @staticmethod
    def _is_safe_candidate(best, cand, hard_cp_cap):
        if cand["kind"] == "mate" and cand["val"] < 0:
            return False
        if best["kind"] == "mate" and 0 < best["val"] <= 4:
            return cand["pv_rank"] == 1 or (cand["kind"] == "mate" and 0 < cand["val"] <= best["val"] + 1)
        if best["kind"] == "mate" and best["val"] > 4:
            if cand["kind"] != "mate" and cand["cp_raw"] < 400.0:
                return False
        if best["cp_raw"] >= 220.0 and cand["cp_raw"] < -40.0:
            return False
        if best["cp_raw"] >= 450.0 and cand["cp_raw"] < 280.0:
            return False
        return cand["cp_loss"] <= hard_cp_cap

    def _in_mistake_window(self, next_own_move):
        if self.mistakes_made >= self.mistake_budget or next_own_move > 36:
            return False
        for idx, (lo, hi) in enumerate(self.mistake_windows):
            if idx < self.mistakes_made:
                continue
            if lo <= next_own_move <= hi or next_own_move > hi:
                return True
        return False

    def choose_move(self, candidates, profile):
        best, items = self._annotate_candidates(candidates)

        if profile.get("full_strength"):
            chosen, tag, is_mistake = items[0], "PV1 100%", False
        elif len(items) == 1:
            chosen, tag, is_mistake = items[0], "only", False
        elif best["kind"] == "mate" and 0 < best["val"] <= 4:
            chosen, tag, is_mistake = items[0], "mate", False
        elif best["kind"] == "mate" and best["val"] < 0:
            chosen, tag, is_mistake = items[0], "mate defense", False
        else:
            chosen, tag, is_mistake = self._pick_humanized(best, items, profile)

        icon, color = classify_move_style(chosen, tag, is_mistake)
        eval_str = format_score_label(chosen)
        meta = {
            "pv_rank": chosen["pv_rank"],
            "cp_loss": float(chosen["cp_loss"]),
            "cp_raw": float(chosen["cp_raw"]),
            "move_acc": float(chosen["move_acc"]),
            "tag": tag,
            "is_mistake": bool(is_mistake),
            "depth": int(chosen.get("depth", 0)),
            "icon": icon,
            "color": color,
        }
        return chosen["move"], eval_str, meta

    def _pick_humanized(self, best, items, profile):
        next_move_num = self.own_moves_played + 1
        max_acc = float(profile["max_acc"])
        target_acc = float(profile["target_acc"])
        normal_cap = float(profile["normal_cp_cap"])
        steer_cap = float(profile["steer_cp_cap"])
        m_lo, m_hi = float(profile["mistake_cp_range"][0]), float(profile["mistake_cp_range"][1])

        curr_avg = self.current_avg_acc()
        n_done = len(self.move_accs)

        if next_move_num <= 5:
            open_cap = min(normal_cap, 26.0)
            pool = [c for c in items if self._is_safe_candidate(best, c, open_cap)]
            if not pool:
                return items[0], "opening PV1", False
            if len(pool) >= 2 and random.random() < 0.45:
                picked = random.choices(pool, weights=[1.0 / (c["pv_rank"] ** 0.7) for c in pool], k=1)[0]
                return picked, "opening", False
            return pool[0], "opening", False

        if self._in_mistake_window(next_move_num):
            mistake_pool = [
                c for c in items[1:]
                if self._is_safe_candidate(best, c, m_hi) and m_lo <= c["cp_loss"] <= m_hi
            ]
            if mistake_pool:
                mid_cp = (m_lo + m_hi) * 0.5
                weights = [1.0 / (1.0 + abs(c["cp_loss"] - mid_cp) / 25.0) for c in mistake_pool]
                picked = random.choices(mistake_pool, weights=weights, k=1)[0]
                return picked, "sm.mistake", True

        if curr_avg is not None and n_done >= 4:
            if curr_avg > (max_acc - 1.5):
                active_cap = steer_cap if curr_avg > (max_acc + 0.5) else min(steer_cap, normal_cap * 2.2)
                steer_pool = [
                    c for c in items[1:]
                    if self._is_safe_candidate(best, c, active_cap) and c["cp_loss"] >= 16.0
                ]
                if steer_pool:
                    desired_acc = max(58.0, min(max_acc - 1.0, target_acc - (curr_avg - max_acc) * 1.4))
                    weights = [1.0 / (1.0 + abs(c["move_acc"] - desired_acc) / 8.0) for c in steer_pool]
                    picked = random.choices(steer_pool, weights=weights, k=1)[0]
                    is_m = picked["cp_loss"] >= m_lo
                    return picked, ("corr.mistake" if is_m else "acc.drop"), is_m

            if curr_avg < (target_acc - 4.0):
                tight_pool = [c for c in items if self._is_safe_candidate(best, c, 18.0)]
                return (tight_pool[0] if tight_pool else items[0]), "acc.boost", False

        pool = [c for c in items if self._is_safe_candidate(best, c, normal_cap)]
        if not pool:
            return items[0], "exact PV1", False

        if len(pool) >= 2:
            weights = []
            for c in pool:
                dist = abs(c["move_acc"] - target_acc)
                w = 1.0 / (1.0 + dist / 14.0)
                if c["pv_rank"] == 1:
                    w *= 1.15
                elif c["pv_rank"] == 2:
                    w *= 1.05
                weights.append(w)
            picked = random.choices(pool, weights=weights, k=1)[0]
            return picked, "normal", picked["cp_loss"] >= m_lo

        return pool[0], "normal PV1", False

    def commit_move(self, stat_key, meta):
        if not meta or stat_key in self.recorded_keys:
            return
        self.recorded_keys.add(stat_key)
        self.own_moves_played += 1
        self.move_accs.append(meta["move_acc"])
        self.cp_losses.append(meta["cp_loss"])
        if meta["is_mistake"]:
            self.mistakes_made += 1


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = wintypes.SHORT
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
GA_ROOT = 2
WDA_EXCLUDEFROMCAPTURE = 0x00000011

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


def apply_capture_protection(hwnd):
    if not hwnd:
        return False
    return bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE))


def setup_overlay_window(tk_window):
    tk_window.update_idletasks()
    raw_id = tk_window.winfo_id()
    hwnd = user32.GetAncestor(raw_id, GA_ROOT) or raw_id
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    style |= (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    return hwnd, apply_capture_protection(hwnd)


def keep_window_topmost(hwnd):
    if hwnd:
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        apply_capture_protection(hwnd)


def get_virtual_screen_rect():
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    if vw > 0 and vh > 0:
        return vx, vy, vw, vh
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def clamp_rect_to_virtual_screen(rect):
    vx, vy, vw, vh = get_virtual_screen_rect()
    x1 = max(vx, int(rect["left"]))
    y1 = max(vy, int(rect["top"]))
    x2 = min(vx + vw, int(rect["left"]) + int(rect["width"]))
    y2 = min(vy + vh, int(rect["top"]) + int(rect["height"]))
    if (x2 - x1) < 120 or (y2 - y1) < 120:
        return None
    return {"left": x1, "top": y1, "width": x2 - x1, "height": y2 - y1}


def auto_snap_board_grid(img_bgr, region):
    h, w, _ = img_bgr.shape
    if h < 120 or w < 120:
        return None, 0.0, "region too small"

    img_f = img_bgr.astype(np.float32)
    v_diff = np.sum(np.abs(img_f[:, 1:, :] - img_f[:, :-1, :]), axis=2)
    h_diff = np.sum(np.abs(img_f[1:, :, :] - img_f[:-1, :, :]), axis=2)

    v_prof = np.percentile(v_diff, 40, axis=0).astype(np.float32)
    h_prof = np.percentile(h_diff, 40, axis=1).astype(np.float32)

    kern = np.array([0.25, 0.5, 0.25], dtype=np.float32)
    v_s = np.convolve(v_prof, kern, mode="same")
    h_s = np.convolve(h_prof, kern, mode="same")

    def fit_axis(prof, size):
        n = len(prof)
        bg = float(np.percentile(prof, 55)) + 1.0
        step_min = (size * 0.86) / 8.0
        step_max = (size * 1.04) / 8.0
        best = (-1.0, 0.0, size / 8.0, 0.0)
        ks = np.arange(1, 8, dtype=np.float32)

        step = step_min
        while step <= step_max:
            x0_min = max(-0.03 * size, -step * 0.25)
            x0_max = min(0.14 * size, size - 7.75 * step)
            if x0_max >= x0_min:
                x0 = x0_min
                while x0 <= x0_max:
                    idxs = np.rint(x0 + ks * step - 1.0).astype(np.int32)
                    if idxs[0] >= 0 and idxs[-1] < n:
                        vals = prof[idxs]
                        med_v = float(np.median(vals))
                        score = med_v + 0.4 * float(np.mean(vals))
                        if score > best[0]:
                            best = (score, float(x0), float(step), med_v)
                    x0 += 1.0
            step += 0.5

        _, bx0, bstep, _ = best
        for ds in (-0.4, -0.2, 0.0, 0.2, 0.4):
            s_c = bstep + ds
            if s_c <= 8.0:
                continue
            for dx in (-0.8, -0.4, 0.0, 0.4, 0.8):
                x_c = bx0 + dx
                idxs = np.rint(x_c + ks * s_c - 1.0).astype(np.int32)
                if idxs[0] >= 0 and idxs[-1] < n:
                    vals = prof[idxs]
                    med_v = float(np.median(vals))
                    score = med_v + 0.4 * float(np.mean(vals))
                    if score > best[0]:
                        best = (score, float(x_c), float(s_c), med_v)

        conf = best[3] / bg
        return best[1], best[2], conf, best[3]

    x0, sx, conf_x, med_x = fit_axis(v_s, float(w))
    y0, sy, conf_y, med_y = fit_axis(h_s, float(h))

    if conf_x < 1.8 or conf_y < 1.8 or med_x < 5.0 or med_y < 5.0:
        return None, min(conf_x, conf_y), f"weak line contrast (cx={conf_x:.2f}, cy={conf_y:.2f})"

    new_w = 8.0 * sx
    new_h = 8.0 * sy
    if abs(new_w - new_h) / max(new_w, new_h) > 0.08:
        return None, min(conf_x, conf_y), f"non-square grid ({new_w:.0f}x{new_h:.0f})"

    cand = {
        "left": int(round(region["left"] + x0)),
        "top": int(round(region["top"] + y0)),
        "width": int(round(new_w)),
        "height": int(round(new_h)),
    }
    clamped = clamp_rect_to_virtual_screen(cand)
    if clamped is None:
        return None, min(conf_x, conf_y), "coordinates out of screen"
    return clamped, min(conf_x, conf_y), ""


class StockfishUCI:
    def __init__(self, path):
        self.path = path
        self.proc = None
        self.reader_thread = None
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.has_limit_strength = False
        self.has_skill_level = False
        self.has_multipv = False
        self.has_threads = False
        self.has_hash = False
        self.multipv_max = 1
        self.active_multipv = 1
        self.last_restart = 0.0
        self.dirty = False
        self.pending_new_game = False
        self.fail_streak = 0

    def new_game(self):
        self.pending_new_game = True

    @staticmethod
    def _reader_loop(proc, out_q):
        try:
            for line in iter(proc.stdout.readline, ""):
                if line is None:
                    break
                out_q.put(line.strip())
        except Exception:
            pass
        finally:
            out_q.put(None)

    def _drain_queue(self):
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def _send(self, cmd):
        if not self.proc or self.proc.poll() is not None or not self.proc.stdin:
            raise RuntimeError("engine not running")
        self.proc.stdin.write(cmd + "\n")
        self.proc.stdin.flush()

    def _wait_for_token(self, token, timeout=5.0, on_line=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            remaining = max(0.03, deadline - time.time())
            try:
                line = self.q.get(timeout=remaining)
            except queue.Empty:
                continue
            if line is None:
                return False
            if not line:
                continue
            if on_line:
                on_line(line)
            if line == token or line.startswith(token + " "):
                return True
        return False

    def close(self):
        proc = self.proc
        rt = self.reader_thread
        self.proc = None
        self.reader_thread = None
        self.dirty = False
        self.fail_streak = 0
        if proc:
            try:
                if proc.poll() is None and proc.stdin:
                    proc.stdin.write("quit\n")
                    proc.stdin.flush()
            except Exception:
                pass
            if proc.stdin:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            try:
                proc.wait(timeout=0.35)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
            if rt is not None and rt.is_alive():
                rt.join(timeout=0.35)
            if (rt is None or not rt.is_alive()) and proc.stdout:
                try:
                    proc.stdout.close()
                except Exception:
                    pass

    def _start_unlocked(self, force=False):
        now = time.time()
        if not force and self.proc and self.proc.poll() is None:
            return True
        if not force and (now - self.last_restart) < 1.0:
            return False

        self.close()
        self.last_restart = now

        if not os.path.exists(self.path):
            print(f"[!] Stockfish not found: {self.path}")
            return False

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(
                [self.path],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="ignore",
                bufsize=1,
                creationflags=flags,
            )
        except Exception as e:
            print(f"[!] Failed to start Stockfish: {e}")
            return False

        new_q = queue.Queue()
        self.proc = proc
        self.q = new_q
        self.has_limit_strength = False
        self.has_skill_level = False
        self.has_multipv = False
        self.has_threads = False
        self.has_hash = False
        self.multipv_max = 1
        self.active_multipv = 1
        self.dirty = False
        self.pending_new_game = False
        self.fail_streak = 0

        rt = threading.Thread(target=self._reader_loop, args=(proc, new_q), daemon=True)
        self.reader_thread = rt
        rt.start()

        def parse_option(line):
            if line.startswith("option name UCI_LimitStrength "):
                self.has_limit_strength = True
            elif line.startswith("option name Skill Level "):
                self.has_skill_level = True
            elif line.startswith("option name Threads "):
                self.has_threads = True
            elif line.startswith("option name Hash "):
                self.has_hash = True
            elif line.startswith("option name MultiPV "):
                self.has_multipv = True
                parts = line.split()
                if "max" in parts:
                    try:
                        self.multipv_max = int(parts[parts.index("max") + 1])
                    except Exception:
                        self.multipv_max = 5

        try:
            self._send("uci")
            if not self._wait_for_token("uciok", timeout=6.0, on_line=parse_option):
                self.close()
                return False

            n_threads = 2 if (os.cpu_count() or 1) >= 4 else 1
            if self.has_threads:
                self._send(f"setoption name Threads value {n_threads}")
            if self.has_hash:
                self._send("setoption name Hash value 128")
            if self.has_limit_strength:
                self._send("setoption name UCI_LimitStrength value false")
            if self.has_skill_level:
                self._send("setoption name Skill Level value 20")
            if self.has_multipv:
                self.active_multipv = max(1, min(MULTIPV_COUNT, self.multipv_max))
                self._send(f"setoption name MultiPV value {self.active_multipv}")

            self._send("isready")
            if not self._wait_for_token("readyok", timeout=6.0):
                self.close()
                return False

            print(f"[+] Stockfish ready (Threads: {n_threads}, Hash: 128, MultiPV: {self.active_multipv})")
            return True
        except Exception as e:
            print(f"[!] Stockfish init error: {e}")
            self.close()
            return False

    def start(self, force=False):
        with self.lock:
            return self._start_unlocked(force=force)

    def _sync_ready_unlocked(self):
        try:
            self._send("stop")
            self._wait_for_token("bestmove", timeout=0.6)
        except Exception:
            pass
        self._drain_queue()
        self._send("isready")
        if not self._wait_for_token("readyok", timeout=3.0):
            raise RuntimeError("engine stuck on isready")
        self.dirty = False

    @staticmethod
    def _score_to_cp(kind, val):
        if kind == "mate":
            if val > 0:
                return float(10000 - min(99, val) * 10), 1000.0
            return float(-10000 + min(99, abs(val)) * 10), -1000.0
        cp_raw = float(val)
        return cp_raw, max(-1000.0, min(1000.0, cp_raw))

    def get_multipv_moves(self, board, movetime_ms):
        if not board.is_valid():
            return [], "invalid board"

        legal_count = board.legal_moves.count()
        if legal_count == 0:
            return [], "no legal moves"

        if legal_count == 1:
            only_move = next(iter(board.legal_moves))
            return [{
                "move": only_move,
                "uci": only_move.uci(),
                "kind": "cp",
                "val": 0,
                "cp_raw": 0.0,
                "cp_clamped": 0.0,
                "sort_score": 0.0,
                "depth": 0,
                "is_bound": False,
            }], ""

        with self.lock:
            if not self.proc or self.proc.poll() is not None:
                if not self._start_unlocked(force=False):
                    return [], "engine down"

            try:
                if self.dirty:
                    self._sync_ready_unlocked()

                if self.pending_new_game:
                    self.pending_new_game = False
                    self._drain_queue()
                    self._send("ucinewgame")
                    self._send("isready")
                    if not self._wait_for_token("readyok", timeout=4.5):
                        raise RuntimeError("ucinewgame timeout")

                self._drain_queue()
                self._send(f"position fen {board.fen()}")
                self._send(f"go movetime {int(movetime_ms)}")

                depth_map = {}
                latest_by_uci = {}
                best_uci = None
                deadline = time.time() + max(2.5, int(movetime_ms) / 1000.0 + 2.0)

                while time.time() < deadline:
                    remaining = max(0.02, deadline - time.time())
                    try:
                        line = self.q.get(timeout=remaining)
                    except queue.Empty:
                        continue
                    if line is None:
                        self.fail_streak += 1
                        self.close()
                        self._start_unlocked(force=True)
                        return [], "engine restarted"
                    if not line:
                        continue

                    if line.startswith("info ") and " score " in line and " pv " in line:
                        parts = line.split()
                        try:
                            depth = int(parts[parts.index("depth") + 1]) if "depth" in parts else 0
                            mpv_idx = int(parts[parts.index("multipv") + 1]) if "multipv" in parts else 1
                            s_idx = parts.index("score")
                            kind = parts[s_idx + 1]
                            val = int(parts[s_idx + 2])
                            pv_idx = parts.index("pv")
                            pv_uci = parts[pv_idx + 1]
                        except (ValueError, IndexError):
                            continue

                        if kind not in ("cp", "mate"):
                            continue

                        is_bound = (" lowerbound" in line) or (" upperbound" in line)
                        cp_raw, cp_clamped = self._score_to_cp(kind, val)
                        entry = {
                            "uci": pv_uci,
                            "kind": kind,
                            "val": val,
                            "cp_raw": cp_raw,
                            "cp_clamped": cp_clamped,
                            "sort_score": cp_raw,
                            "depth": depth,
                            "is_bound": is_bound,
                        }

                        per_d = depth_map.setdefault(depth, {})
                        prev_e = per_d.get(mpv_idx)
                        if prev_e is None or (prev_e["is_bound"] and not is_bound):
                            per_d[mpv_idx] = entry

                        prev_u = latest_by_uci.get(pv_uci)
                        if prev_u is None or depth > prev_u["depth"] or (depth == prev_u["depth"] and prev_u["is_bound"] and not is_bound):
                            latest_by_uci[pv_uci] = entry

                    elif line.startswith("bestmove "):
                        parts = line.split()
                        if len(parts) >= 2 and parts[1] not in ("(none)", "0000"):
                            best_uci = parts[1]
                        break

                if best_uci is None:
                    self.fail_streak += 1
                    try:
                        self._send("stop")
                        got_bm = self._wait_for_token("bestmove", timeout=0.6)
                    except Exception:
                        got_bm = False
                    if not got_bm or self.fail_streak >= 2:
                        print("[!] Stockfish hung — restarting engine...")
                        self.close()
                        self._start_unlocked(force=True)
                    else:
                        self.dirty = True
                    return [], "no bestmove"

                chosen_depth_entries = {}
                min_want = min(2, legal_count, self.active_multipv)
                for d in sorted(depth_map.keys(), reverse=True):
                    per_d = depth_map[d]
                    if 1 in per_d and len(per_d) >= min_want:
                        chosen_depth_entries = per_d
                        break
                if not chosen_depth_entries:
                    for d in sorted(depth_map.keys(), reverse=True):
                        if 1 in depth_map[d]:
                            chosen_depth_entries = depth_map[d]
                            break

                candidates = []
                seen_uci = set()
                for mpv_idx in sorted(chosen_depth_entries.keys()):
                    raw_e = chosen_depth_entries[mpv_idx]
                    uci = raw_e["uci"]
                    if uci in seen_uci:
                        continue
                    try:
                        mv = chess.Move.from_uci(uci)
                    except Exception:
                        continue
                    if mv not in board.legal_moves:
                        continue
                    item = dict(raw_e)
                    item["move"] = mv
                    candidates.append(item)
                    seen_uci.add(uci)

                try:
                    best_mv = chess.Move.from_uci(best_uci)
                except Exception:
                    best_mv = None

                if best_mv is not None and best_mv in board.legal_moves and best_uci not in seen_uci:
                    ref = latest_by_uci.get(best_uci)
                    if ref is not None:
                        item = dict(ref)
                        item["move"] = best_mv
                        candidates.append(item)
                    else:
                        top_score = max((c["cp_raw"] for c in candidates), default=0.0)
                        top_clamped = max(-1000.0, min(1000.0, top_score))
                        candidates.append({
                            "move": best_mv,
                            "uci": best_uci,
                            "kind": "cp",
                            "val": int(round(top_score)),
                            "cp_raw": top_score,
                            "cp_clamped": top_clamped,
                            "sort_score": top_score,
                            "depth": 0,
                            "is_bound": False,
                        })

                if not candidates:
                    self.fail_streak += 1
                    if self.fail_streak >= 2:
                        self.close()
                        self._start_unlocked(force=True)
                    return [], "empty candidates"

                candidates.sort(key=lambda x: x["sort_score"], reverse=True)
                self.fail_streak = 0
                return candidates, ""
            except Exception as e:
                print(f"[!] Stockfish error ({e}) — restarting...")
                self.fail_streak += 1
                self.close()
                self._start_unlocked(force=True)
                return [], str(e)


class RegionSelector:
    def __init__(self, parent, prompt_text, callback):
        self.callback = callback
        self._done = False
        vx, vy, vw, vh = get_virtual_screen_rect()

        self.win = tk.Toplevel(parent)
        self.win.overrideredirect(True)
        self.win.geometry(f"{vw}x{vh}+{vx}+{vy}")
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.35)
        self.win.configure(bg="black")
        self.win.config(cursor="cross")

        self.canvas = tk.Canvas(self.win, bg="black", highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self.start_x = self.start_y = None
        self.start_root_x = self.start_root_y = None
        self.rect = None

        text_x = max(120, (self.win.winfo_screenwidth() // 2) - vx)
        text_y = max(40, 50 - vy)
        self.canvas.create_text(
            text_x, text_y,
            text=prompt_text, fill="#00FF66", font=("Arial", 16, "bold"),
        )
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.win.bind("<Escape>", self.on_cancel)
        self.win.protocol("WM_DELETE_WINDOW", self.on_cancel)

        self.win.deiconify()
        self.win.lift()
        self.win.update_idletasks()
        try:
            self.win.grab_set()
        except Exception:
            pass
        try:
            self.win.focus_force()
        except Exception:
            pass

    def _finish(self, reg):
        if self._done:
            return
        self._done = True
        try:
            self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        self.callback(reg)

    def on_press(self, event):
        self.start_x, self.start_y = event.x, event.y
        self.start_root_x, self.start_root_y = event.x_root, event.y_root
        self.rect = self.canvas.create_rectangle(
            self.start_x, self.start_y, self.start_x, self.start_y, outline="#00FF66", width=3
        )

    def on_drag(self, event):
        if self.rect and self.start_x is not None:
            self.canvas.coords(self.rect, self.start_x, self.start_y, event.x, event.y)

    def on_release(self, event):
        if self.start_x is None:
            self._finish(None)
            return
        x1, x2 = min(self.start_root_x, event.x_root), max(self.start_root_x, event.x_root)
        y1, y2 = min(self.start_root_y, event.y_root), max(self.start_root_y, event.y_root)
        reg = (
            clamp_rect_to_virtual_screen(
                {"left": int(x1), "top": int(y1), "width": int(x2 - x1), "height": int(y2 - y1)}
            )
            if (x2 - x1) > 120 and (y2 - y1) > 120
            else None
        )
        self._finish(reg)

    def on_cancel(self, event=None):
        self._finish(None)


class ChessHintApp:
    def __init__(self, stockfish_path):
        self.engine = StockfishUCI(stockfish_path)
        self.pgn_logger = PGNLogger(PGN_LOG_PATH)

        cfg = self.load_config()
        self.region = cfg.get("board_region")
        saved_idx = int(cfg.get("elo_index", 4) or 4)
        self.elo_index = saved_idx if 0 <= saved_idx < len(ELO_PROFILES) else (len(ELO_PROFILES) - 1)
        saved_speed = cfg.get("speed_mode", "fast")
        self.speed_mode = saved_speed if saved_speed in SPEED_MODES else "fast"

        self.humanizer = GameHumanizer(self.current_profile())

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.transparent_bg = "#010101"
        self.root.attributes("-transparentcolor", self.transparent_bg)
        self.root.configure(bg=self.transparent_bg)
        self.root.withdraw()

        self.canvas = tk.Canvas(self.root, bg=self.transparent_bg, highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self.hwnd = None
        self.excluded_from_capture = False
        self.protection_logged = False
        self.topmost_counter = 0
        self.redraw_counter = 0
        self.last_overlay_sig = None

        self.state_lock = threading.Lock()
        self.selecting_mode = None
        self.pending_selector = False
        self.pending_geometry_update = bool(self.region)

        self.rescan_flag = False
        self.recalibrate_flag = False
        self.snap_grid_flag = False
        self.reanalyze_flag = False
        self.toggle_turn_flag = False
        self.flip_side_flag = False
        self.region_changed_flag = False

        self.grab_hide_req = False
        self.grab_hidden_evt = threading.Event()

        self.templates = {}
        self.color_threshold = 150.0
        self.white_luma = 230.0
        self.black_luma = 70.0
        self.white_bgr = None
        self.black_bgr = None
        self.load_templates()

        self.is_white = True
        self.game_board = chess.Board()
        self.board_synced_once = False
        self.synced_mags = None

        self.stable_fen = ""
        self.stable_count = 0
        self.stable_since = 0.0
        self.last_rescan_try = 0.0

        self.locked_turn_key = ""
        self.locked_move = None
        self.locked_eval = ""
        self.locked_icon = "★"
        self.locked_color = "#00FF66"
        self.locked_turn_started_at = 0.0

        self.debug_grid_until = 0.0

        self.last_my_eval_cp = None
        self.played_different_move = False
        self.last_grade_text = ""
        self.last_grade_until = 0.0

        self.sf_fail_streak = 0
        self.last_sf_force_restart = 0.0
        self.last_error_log_time = 0.0

        init_spd = SPEED_MODES[self.speed_mode]
        init_prof = self.current_profile()
        self.overlay_snap = {
            "region": dict(self.region) if self.region else None,
            "status": f"[{init_spd['label']} | {init_prof['short_label']}] STARTING...",
            "color": "#4EA8DE",
            "move": None,
            "move_icon": "",
            "is_white": True,
            "overlay_ms": 16,
            "debug_grid": False,
        }

        if self.region:
            print(f"[+] Loaded board region: {self.region}")
        else:
            print("[!] No board selected — press [R] and select 64 squares (then [G] to snap grid).")
        if self.templates:
            print(f"[+] Piece templates loaded (luma threshold: {self.color_threshold:.1f})")
        else:
            print("[!] Piece templates not found — open starting position and press [C].")
        print(f"[+] Speed: {init_spd['label']} ([H] - FAST / DEEP)")
        print(f"[+] Strength: {init_prof['label']} ([Z] - 1200 / 1450 / 1750 / ≤88% / 100%)")
        print(f"[+] 8x8 Grid Snap: [G]")
        print(f"[+] Game log: {PGN_LOG_PATH}")

    def current_profile(self):
        return ELO_PROFILES[self.elo_index]

    @staticmethod
    def _is_valid_rect(rect):
        return (
            isinstance(rect, dict)
            and all(k in rect for k in ("left", "top", "width", "height"))
            and int(rect["width"]) >= 120
            and int(rect["height"]) >= 120
        )

    def load_config(self):
        for path in (CONFIG_PATH, LEGACY_CONFIG_PATH):
            if not os.path.exists(path):
                continue
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    reg = data.get("board_region")
                    if not self._is_valid_rect(reg):
                        reg = None
                    else:
                        reg = clamp_rect_to_virtual_screen(reg)
                    elo_idx = data.get("elo_index", data.get("profile_index", 4))
                    speed_mode = data.get("speed_mode", "fast")
                    if speed_mode not in SPEED_MODES:
                        speed_mode = "fast"
                    if reg is not None or path == CONFIG_PATH:
                        return {
                            "board_region": reg,
                            "elo_index": elo_idx,
                            "speed_mode": speed_mode,
                        }
            except Exception:
                pass
        return {}

    def save_config(self):
        with self.state_lock:
            payload = {
                "board_region": dict(self.region) if self.region else None,
                "elo_index": self.elo_index,
                "speed_mode": self.speed_mode,
            }
        tmp_path = CONFIG_PATH + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp_path, CONFIG_PATH)
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            except Exception:
                pass

    def save_templates(self):
        if len(self.templates) != 12:
            return
        arrays = {
            "color_threshold": np.array([self.color_threshold], dtype=np.float32),
            "white_luma": np.array([self.white_luma], dtype=np.float32),
            "black_luma": np.array([self.black_luma], dtype=np.float32),
        }
        if self.white_bgr is not None and self.black_bgr is not None:
            arrays["white_bgr"] = np.asarray(self.white_bgr, dtype=np.float32)
            arrays["black_bgr"] = np.asarray(self.black_bgr, dtype=np.float32)
        for sym, items in self.templates.items():
            arrays[f"count_{sym}"] = np.array([len(items)], dtype=np.int32)
            for idx, (tmpl_mag, tmpl_mask) in enumerate(items):
                arrays[f"mag_{sym}_{idx}"] = tmpl_mag.astype(np.float32)
                arrays[f"mask_{sym}_{idx}"] = tmpl_mask.astype(np.float32)
        tmp_path = TEMPLATES_PATH + ".tmp"
        try:
            with open(tmp_path, "wb") as f:
                np.savez(f, **arrays)
            os.replace(tmp_path, TEMPLATES_PATH)
            print("[+] 12 piece templates saved to chesscom_templates.npz")
        except Exception as e:
            print(f"[!] Failed to save templates: {e}")

    def load_templates(self):
        if not os.path.exists(TEMPLATES_PATH):
            return False
        try:
            with np.load(TEMPLATES_PATH) as data:
                loaded = {}
                for sym in PIECE_SYMBOLS:
                    cnt_key = f"count_{sym}"
                    if cnt_key not in data:
                        return False
                    cnt = int(data[cnt_key][0])
                    items = []
                    for idx in range(cnt):
                        mag = data[f"mag_{sym}_{idx}"].astype(np.float32)
                        mask = data[f"mask_{sym}_{idx}"].astype(np.float32)
                        items.append((mag, mask))
                    if not items:
                        return False
                    loaded[sym] = items
                self.templates = loaded
                self.color_threshold = float(data["color_threshold"][0])
                self.white_luma = float(data["white_luma"][0]) if "white_luma" in data else (self.color_threshold + 60.0)
                self.black_luma = float(data["black_luma"][0]) if "black_luma" in data else (self.color_threshold - 60.0)
                if "white_bgr" in data and "black_bgr" in data:
                    self.white_bgr = data["white_bgr"].astype(np.float32)
                    self.black_bgr = data["black_bgr"].astype(np.float32)
                else:
                    self.white_bgr = None
                    self.black_bgr = None
            return True
        except Exception:
            self.templates = {}
            return False

    def _log_throttled(self, msg, interval=2.5):
        now = time.time()
        if now - self.last_error_log_time >= interval:
            self.last_error_log_time = now
            print(msg)

    def _set_overlay(self, status, color, move=None, move_icon=""):
        now = time.time()
        with self.state_lock:
            overlay_ms = SPEED_MODES[self.speed_mode]["overlay_ms"]
            self.overlay_snap = {
                "region": dict(self.region) if self.region else None,
                "status": status,
                "color": color,
                "move": move,
                "move_icon": move_icon,
                "is_white": self.is_white,
                "overlay_ms": overlay_ms,
                "debug_grid": now < self.debug_grid_until,
            }

    def trigger_g(self):
        with self.state_lock:
            if self.selecting_mode is None and self.region is not None:
                self.snap_grid_flag = True
                print("\n[G] Snapping 8x8 grid...")

    def trigger_h(self):
        with self.state_lock:
            self.speed_mode = "deep" if self.speed_mode == "fast" else "fast"
            spd = SPEED_MODES[self.speed_mode]
            prof = self.current_profile()
            self.reanalyze_flag = True
        self.save_config()
        print(f"\n[H] Speed: {spd['label']} ({prof[spd['movetime_key']]} ms)")

    def trigger_z(self):
        with self.state_lock:
            self.elo_index = (self.elo_index + 1) % len(ELO_PROFILES)
            prof = self.current_profile()
            self.reanalyze_flag = True
        self.save_config()
        print(f"\n[Z] Profile: {prof['label']} (max acc ~{prof['max_acc']:.0f}%)")

    def trigger_r(self):
        with self.state_lock:
            if self.selecting_mode is None:
                self.selecting_mode = "board"
                self.pending_selector = True
                print("\n[R] Select the 64 squares of the board with your mouse...")

    def trigger_i(self):
        with self.state_lock:
            if self.selecting_mode is None and self.region is not None:
                self.rescan_flag = True
                print("\n[I] Rescanning position...")

    def trigger_c(self):
        with self.state_lock:
            if self.selecting_mode is None and self.region is not None:
                self.recalibrate_flag = True
                print("\n[C] Calibrating templates for current board...")

    def trigger_t(self):
        with self.state_lock:
            if self.selecting_mode is None and self.region is not None:
                self.toggle_turn_flag = True
                print("\n[T] Toggling side to move (W/B)...")

    def trigger_s(self):
        with self.state_lock:
            if self.selecting_mode is None and self.region is not None:
                self.flip_side_flag = True
                print("\n[S] Flipping board orientation...")

    def on_selector_done(self, rect):
        with self.state_lock:
            self.selecting_mode = None
            if rect:
                self.region = rect
                self.pending_geometry_update = True
                self.region_changed_flag = True
                self.rescan_flag = True
                self.debug_grid_until = time.time() + 1.8
                spd = SPEED_MODES[self.speed_mode]
                prof = ELO_PROFILES[self.elo_index]
                self.overlay_snap = {
                    "region": dict(rect),
                    "status": f"[{spd['label']} | {prof['short_label']}] SCANNING... ([G] — GRID)",
                    "color": "#4EA8DE",
                    "move": None,
                    "move_icon": "",
                    "is_white": self.is_white,
                    "overlay_ms": spd["overlay_ms"],
                    "debug_grid": True,
                }
        if rect:
            self.save_config()
            print(f"[+] Board saved: {rect} (press [G] to auto-snap grid)")

    @staticmethod
    def _sq_to_rc(sq_idx, is_white):
        file_idx = chess.square_file(sq_idx)
        rank_idx = chess.square_rank(sq_idx)
        if is_white:
            return 7 - rank_idx, file_idx
        return rank_idx, 7 - file_idx

    @staticmethod
    def _rc_to_sq(row, col, is_white):
        if is_white:
            return chess.square(col, 7 - row)
        return chess.square(7 - col, row)

    @classmethod
    def square_to_rect(cls, region, sq_idx, is_white):
        sq_w = region["width"] / 8.0
        sq_h = region["height"] / 8.0
        row, col = cls._sq_to_rc(sq_idx, is_white)
        x1, y1 = col * sq_w, row * sq_h
        return x1, y1, x1 + sq_w, y1 + sq_h

    def render_overlay(self):
        overlay_ms = 20
        try:
            now = time.time()
            with self.state_lock:
                do_selector = self.pending_selector
                self.pending_selector = False
                selecting = self.selecting_mode is not None
                snap = dict(self.overlay_snap)
                geom_update = self.pending_geometry_update
                self.pending_geometry_update = False

            show_grid = bool(now < self.debug_grid_until)
            overlay_ms = int(snap.get("overlay_ms", 20))

            if do_selector:
                self.root.withdraw()
                self.last_overlay_sig = None
                RegionSelector(
                    self.root,
                    "Hold LMB at top-left corner of the 64 squares and drag to bottom-right (ESC - cancel)",
                    self.on_selector_done,
                )

            if self.grab_hide_req:
                if self.root.state() != "withdrawn":
                    self.root.withdraw()
                    self.root.update()
                    self.last_overlay_sig = None
                self.grab_hidden_evt.set()
                overlay_ms = 12
                return

            region = snap["region"]
            if region and not selecting:
                y_off = BADGE_BAR_H if int(region["top"]) >= (BADGE_BAR_H + 2) else 0
                ov_left, ov_top = int(region["left"]), int(region["top"]) - y_off
                ov_w, ov_h = int(region["width"]), int(region["height"]) + y_off

                if geom_update:
                    self.root.geometry(f"{ov_w}x{ov_h}+{ov_left}+{ov_top}")
                    self.hwnd = None
                    self.last_overlay_sig = None

                if self.root.state() == "withdrawn":
                    self.root.geometry(f"{ov_w}x{ov_h}+{ov_left}+{ov_top}")
                    self.root.deiconify()
                    self.hwnd, self.excluded_from_capture = setup_overlay_window(self.root)
                    self.last_overlay_sig = None
                elif self.hwnd is None:
                    self.hwnd, self.excluded_from_capture = setup_overlay_window(self.root)

                if not self.protection_logged:
                    self.protection_logged = True
                    if self.excluded_from_capture:
                        print("[+] Overlay excluded from screen capture (WDA_EXCLUDEFROMCAPTURE)")
                    else:
                        print("[!] WDA_EXCLUDEFROMCAPTURE unavailable — using hidden capture fallback")

                self.topmost_counter += 1
                if self.topmost_counter >= 30:
                    self.topmost_counter = 0
                    keep_window_topmost(self.hwnd)

                self.redraw_counter += 1
                if self.redraw_counter >= 150:
                    self.redraw_counter = 0
                    self.last_overlay_sig = None

                move = snap["move"]
                move_icon = snap.get("move_icon", "")
                sig = (
                    ov_left, ov_top, ov_w, ov_h, y_off,
                    snap["status"],
                    snap["color"],
                    move.uci() if move is not None else None,
                    move_icon,
                    bool(snap["is_white"]),
                    show_grid,
                )
                if sig != self.last_overlay_sig:
                    self.last_overlay_sig = sig
                    self.canvas.delete("all")

                    w, h = int(region["width"]), int(region["height"])
                    color = snap["color"]
                    self.canvas.create_rectangle(2, y_off + 2, w - 2, y_off + h - 2, outline=color, width=2)

                    if show_grid:
                        sq_w = w / 8.0
                        sq_h = h / 8.0
                        for k in range(1, 8):
                            gx = k * sq_w
                            gy = y_off + k * sq_h
                            self.canvas.create_line(gx, y_off, gx, y_off + h, fill="#00E5FF", width=1, dash=(4, 4))
                            self.canvas.create_line(0, gy, w, gy, fill="#00E5FF", width=1, dash=(4, 4))
                        for r in range(8):
                            for c in range(8):
                                cx = (c + 0.5) * sq_w
                                cy = y_off + (r + 0.5) * sq_h
                                self.canvas.create_oval(cx - 2, cy - 2, cx + 2, cy + 2, fill="#00E5FF", outline="")

                    status = snap["status"]
                    if status:
                        badge_w = min(w - 8, max(260, int(len(status) * 8.2) + 24))
                        by1 = 2 if y_off > 0 else 4
                        by2 = by1 + 23
                        self.canvas.create_rectangle(2, by1, 2 + badge_w, by2, fill="#111111", outline=color, width=1)
                        self.canvas.create_text(10, (by1 + by2) // 2, anchor="w", text=status, fill=color, font=("Consolas", 10, "bold"))

                    if move is not None:
                        fx1, fy1, fx2, fy2 = self.square_to_rect(region, move.from_square, snap["is_white"])
                        tx1, ty1, tx2, ty2 = self.square_to_rect(region, move.to_square, snap["is_white"])
                        fy1 += y_off
                        fy2 += y_off
                        ty1 += y_off
                        ty2 += y_off

                        pad = max(4, int(min(fx2 - fx1, fy2 - fy1) * 0.08))
                        self.canvas.create_rectangle(fx1 + pad, fy1 + pad, fx2 - pad, fy2 - pad, outline="#FF9900", width=3)
                        self.canvas.create_rectangle(tx1 + pad, ty1 + pad, tx2 - pad, ty2 - pad, outline=color, width=4)
                        self.canvas.create_line(
                            (fx1 + fx2) / 2, (fy1 + fy2) / 2,
                            (tx1 + tx2) / 2, (ty1 + ty2) / 2,
                            fill=color, width=5, arrow=tk.LAST, arrowshape=(18, 22, 8),
                        )

                        if move_icon:
                            br = max(10, int(min(tx2 - tx1, ty2 - ty1) * 0.21))
                            bx = tx2 - br - 2
                            by = ty1 + br + 2
                            self.canvas.create_oval(bx - br, by - br, bx + br, by + br, fill="#111111", outline=color, width=2)
                            fsize = 10 if len(move_icon) <= 1 else 8
                            self.canvas.create_text(bx, by, text=move_icon, fill=color, font=("Arial", fsize, "bold"))

                        if move.promotion is not None:
                            promo_ch = chess.piece_symbol(move.promotion).upper()
                            self.canvas.create_text((tx1 + tx2) / 2, (ty1 + ty2) / 2, text=f"={promo_ch}", fill="#FFFFFF", font=("Arial", 16, "bold"))
            else:
                if self.root.state() != "withdrawn":
                    self.root.withdraw()
                    self.last_overlay_sig = None
        except Exception as e:
            self._log_throttled(f"[!] Overlay error: {e}")
        finally:
            try:
                self.root.after(overlay_ms, self.render_overlay)
            except Exception:
                pass

    def grab_board(self, sct, region):
        if self.excluded_from_capture:
            return cv2.cvtColor(np.array(sct.grab(region)), cv2.COLOR_BGRA2BGR)

        self.grab_hidden_evt.clear()
        self.grab_hide_req = True
        self.grab_hidden_evt.wait(timeout=0.08)
        try:
            shot = np.array(sct.grab(region))
        finally:
            self.grab_hide_req = False
        return cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)

    @staticmethod
    def _cell_crop(img_bgr, row, col):
        h, w, _ = img_bgr.shape
        sq_h, sq_w = h / 8.0, w / 8.0
        cell = img_bgr[
            int(round(row * sq_h)):int(round((row + 1) * sq_h)),
            int(round(col * sq_w)):int(round((col + 1) * sq_w)),
        ]
        if cell.size == 0:
            return None
        return cv2.resize(cell, (64, 64), interpolation=cv2.INTER_AREA)

    def extract_cell_features(self, img_bgr, row, col):
        cell_64 = self._cell_crop(img_bgr, row, col)
        if cell_64 is None:
            return False, None, None, 0.0, np.zeros(3, dtype=np.float32), np.zeros((24, 24), dtype=np.float32)

        crop = cv2.resize(cell_64[7:57, 7:57], (48, 48), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)

        corners = np.concatenate([
            cell_64[2:7, 2:7].reshape(-1, 3),
            cell_64[2:7, 57:62].reshape(-1, 3),
            cell_64[57:62, 2:7].reshape(-1, 3),
            cell_64[57:62, 57:62].reshape(-1, 3),
        ], axis=0).astype(np.float32)
        bg_bgr = np.median(corners, axis=0)
        bg_noise = float(np.percentile(np.linalg.norm(corners - bg_bgr, axis=1), 80))
        bg_diff = np.linalg.norm(crop.astype(np.float32) - bg_bgr, axis=2)
        bg_diff_thresh = max(24.0, bg_noise * 2.2 + 10.0)

        gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
        mag = cv2.magnitude(gx, gy)
        small_mag = cv2.resize(mag, (24, 24), interpolation=cv2.INTER_AREA)

        center_mag = mag[8:40, 8:40]
        outer_mag = np.concatenate([mag[0:6, :].ravel(), mag[42:48, :].ravel()])
        bg_grad = float(np.median(outer_mag)) if outer_mag.size > 0 else 0.0
        grad_mean = max(0.0, float(np.mean(center_mag)) - 0.30 * bg_grad)
        edge_thresh = max(28.0, bg_grad * 1.35 + 14.0)
        edge_ratio = float(np.mean(center_mag > edge_thresh))

        edges = (mag > edge_thresh).astype(np.uint8)
        bg_fg = (bg_diff > bg_diff_thresh).astype(np.uint8)
        combined = ((edges | bg_fg) * 255).astype(np.uint8)
        closed = cv2.morphologyEx(combined, cv2.MORPH_CLOSE, CLOSE_KERNEL)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        mask = np.zeros((48, 48), dtype=np.uint8)
        max_dim = 0
        for cnt in contours:
            if cv2.contourArea(cnt) >= 12:
                _, _, bw, bh = cv2.boundingRect(cnt)
                if max(bw, bh) > max_dim:
                    max_dim = max(bw, bh)
                cv2.drawContours(mask, [cnt], -1, 255, thickness=-1)

        fg_area = int(cv2.countNonZero(mask))
        center_fg_ratio = float(np.mean(mask[8:40, 8:40] > 0))
        has_piece = (
            (fg_area >= 120)
            and (max_dim >= 19 or center_fg_ratio >= 0.25)
            and ((grad_mean >= 10.0 and edge_ratio >= 0.045) or (grad_mean >= 18.0) or (fg_area >= 260))
        )

        eroded = cv2.erode(mask, ERODE_KERNEL, iterations=1)
        if int(cv2.countNonZero(eroded)) >= 24:
            fg_pixels = gray[eroded > 0]
            fg_bgr = np.median(crop[eroded > 0].astype(np.float32), axis=0)
        elif fg_area >= 18:
            fg_pixels = gray[mask > 0]
            fg_bgr = np.median(crop[mask > 0].astype(np.float32), axis=0)
        else:
            fg_pixels = gray[10:38, 10:38].reshape(-1)
            fg_bgr = np.median(crop[10:38, 10:38].reshape(-1, 3).astype(np.float32), axis=0)

        piece_luma = float(np.median(fg_pixels))
        return has_piece, mag, mask.astype(np.float32), piece_luma, fg_bgr, small_mag

    def calibrate_from_start_position(self, img_bgr, require_strict=False):
        cells = {}
        top_vals, bot_vals = [], []
        top_bgrs, bot_bgrs = [], []
        mid_cnt = 0
        for r in range(8):
            for c in range(8):
                has_p, mag, mask, luma, fg_bgr, _ = self.extract_cell_features(img_bgr, r, c)
                if r in (0, 1, 6, 7):
                    cells[(r, c)] = (has_p, mag, mask, luma, fg_bgr)
                    if has_p:
                        if r <= 1:
                            top_vals.append(luma)
                            top_bgrs.append(fg_bgr)
                        else:
                            bot_vals.append(luma)
                            bot_bgrs.append(fg_bgr)
                elif has_p:
                    mid_cnt += 1

        min_per_side = 15 if require_strict else 13
        if len(top_vals) < min_per_side or len(bot_vals) < min_per_side or mid_cnt > 2:
            self._log_throttled(
                f"[!] Calibration: top={len(top_vals)}/16, bot={len(bot_vals)}/16, mid={mid_cnt}/0 — "
                f"open starting position and check region [R] / grid [G]."
            )
            return False

        top_mean, bot_mean = float(np.median(top_vals)), float(np.median(bot_vals))
        top_bgr = np.median(np.array(top_bgrs, dtype=np.float32), axis=0)
        bot_bgr = np.median(np.array(bot_bgrs, dtype=np.float32), axis=0)
        bgr_diff = float(np.linalg.norm(bot_bgr - top_bgr))
        diff = abs(bot_mean - top_mean)
        if diff < (12.0 if require_strict else 8.0) and bgr_diff < 22.0:
            self._log_throttled(
                f"[!] Calibration: weak color contrast (top={top_mean:.1f}, bot={bot_mean:.1f}, bgr_diff={bgr_diff:.1f})."
            )
            return False

        detected_is_white = bool(bot_mean >= top_mean)
        white_luma = bot_mean if detected_is_white else top_mean
        black_luma = top_mean if detected_is_white else bot_mean
        white_bgr = bot_bgr if detected_is_white else top_bgr
        black_bgr = top_bgr if detected_is_white else bot_bgr
        color_threshold = (white_luma + black_luma) / 2.0

        row_map = {
            0: ["r", "n", "b", "q", "k", "b", "n", "r"],
            1: ["p"] * 8,
            6: ["P"] * 8,
            7: ["R", "N", "B", "Q", "K", "B", "N", "R"],
        } if detected_is_white else {
            0: ["R", "N", "B", "K", "Q", "B", "N", "R"],
            1: ["P"] * 8,
            6: ["p"] * 8,
            7: ["r", "n", "b", "k", "q", "b", "n", "r"],
        }

        new_templates = {sym: [] for sym in PIECE_SYMBOLS}
        for r, syms in row_map.items():
            for c, sym in enumerate(syms):
                _, mag, mask, _, _ = cells[(r, c)]
                if mag is not None and len(new_templates[sym]) < 2:
                    new_templates[sym].append((mag[5:43, 5:43].copy(), mask[5:43, 5:43].copy()))

        if any(len(v) == 0 for v in new_templates.values()):
            self._log_throttled("[!] Calibration: failed to collect templates for all 12 pieces.")
            return False

        self.is_white = detected_is_white
        self.white_luma = white_luma
        self.black_luma = black_luma
        self.white_bgr = white_bgr
        self.black_bgr = black_bgr
        self.color_threshold = color_threshold
        self.templates = new_templates
        self.save_templates()

        self.debug_grid_until = time.time() + 1.5
        self._apply_board(chess.Board(), detected_is_white, reason="calibration", cell_mags=None)
        print(
            f"[+] Calibrated for current board | Side: {'WHITE' if self.is_white else 'BLACK'} | "
            f"luma W={white_luma:.0f}, B={black_luma:.0f}, thresh={color_threshold:.0f}, bgr_diff={bgr_diff:.0f}"
        )
        return True

    def _apply_board(self, board, is_white, reason="update", cell_mags=None):
        self.pgn_logger.save(result="*", reason=reason)
        self.is_white = bool(is_white)
        self.game_board = board.copy(stack=True)
        self.board_synced_once = True
        self.synced_mags = cell_mags
        self.stable_fen = self.game_board.board_fen()
        self.stable_count = 2
        self.stable_since = time.time()
        self.last_my_eval_cp = None
        self.played_different_move = False
        self.last_grade_text = ""
        self.last_grade_until = 0.0
        self._clear_hint()
        self.engine.new_game()
        prof = self.current_profile()
        self.humanizer.reset_game(prof, reason=reason)
        self.pgn_logger.start_new(self.game_board, self.is_white, prof["short_label"])

    @staticmethod
    def _norm_corr(a, b):
        a = a.astype(np.float32) - float(np.mean(a))
        b = b.astype(np.float32) - float(np.mean(b))
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom < 1e-6:
            return -1.0
        return float(np.sum(a * b) / denom)

    def _is_white_piece_color(self, luma, fg_bgr):
        if self.white_bgr is not None and self.black_bgr is not None:
            wb_dist = float(np.linalg.norm(self.white_bgr - self.black_bgr))
            if wb_dist >= 18.0:
                d_w = float(np.linalg.norm(fg_bgr - self.white_bgr))
                d_b = float(np.linalg.norm(fg_bgr - self.black_bgr))
                return (d_w <= d_b), abs(d_b - d_w)
        return (luma >= self.color_threshold), abs(luma - self.color_threshold)

    def classify_cell_scores(self, mag, mask, luma, fg_bgr):
        is_bright, color_gap = self._is_white_piece_color(luma, fg_bgr)
        wrong_color_penalty = 0.35 if color_gap >= 16.0 else 0.12

        scores = {}
        best_sym = "P" if is_bright else "p"
        best_score = -10.0

        for sym, items in self.templates.items():
            best_s = -1.0
            for tmpl_mag, tmpl_mask in items:
                s_mag = self._norm_corr(mag[5:43, 5:43], tmpl_mag)
                s_mask = self._norm_corr(mask[5:43, 5:43], tmpl_mask)
                s = 0.70 * s_mag + 0.30 * s_mask
                if s > best_s:
                    best_s = s
            sc_adj = best_s - (0.0 if sym.isupper() == is_bright else wrong_color_penalty)
            scores[sym] = sc_adj
            if sc_adj > best_score:
                best_score = sc_adj
                best_sym = sym

        return best_sym, scores

    @staticmethod
    def _grid_to_fen(grid, use_white_view):
        if not use_white_view:
            grid = [row[::-1] for row in grid[::-1]]
        fen_rows = []
        for r in range(8):
            empty, s = 0, ""
            for c in range(8):
                ch = grid[r][c]
                if ch == ".":
                    empty += 1
                else:
                    if empty:
                        s += str(empty)
                        empty = 0
                    s += ch
            if empty:
                s += str(empty)
            fen_rows.append(s)
        return "/".join(fen_rows)

    def _grid_to_occ_bb(self, grid, use_white_view):
        bb = 0
        for r in range(8):
            for c in range(8):
                if grid[r][c] != ".":
                    sq = self._rc_to_sq(r, c, use_white_view)
                    bb |= (1 << sq)
        return bb

    def scan_board_full(self, img_bgr):
        has_templates = bool(self.templates)
        grid = [["." for _ in range(8)] for _ in range(8)]
        scores_grid = [[None for _ in range(8)] for _ in range(8)]
        cell_mags = [[None for _ in range(8)] for _ in range(8)]
        top_cnt = mid_cnt = bot_cnt = 0
        top_vals, bot_vals = [], []

        for r in range(8):
            for c in range(8):
                has_p, mag, mask, luma, fg_bgr, small_mag = self.extract_cell_features(img_bgr, r, c)
                cell_mags[r][c] = small_mag
                if not has_p:
                    continue
                if r <= 1:
                    top_cnt += 1
                    top_vals.append(luma)
                elif r >= 6:
                    bot_cnt += 1
                    bot_vals.append(luma)
                else:
                    mid_cnt += 1
                if has_templates:
                    sym, sc_map = self.classify_cell_scores(mag, mask, luma, fg_bgr)
                    grid[r][c] = sym
                    scores_grid[r][c] = sc_map
                else:
                    grid[r][c] = "?"

        total_pieces = top_cnt + mid_cnt + bot_cnt
        is_start = (top_cnt >= 15 and bot_cnt >= 15 and mid_cnt <= 1 and total_pieces >= 30)
        detected_start_white = None
        if len(top_vals) >= 14 and len(bot_vals) >= 14:
            top_m, bot_m = float(np.median(top_vals)), float(np.median(bot_vals))
            if abs(bot_m - top_m) >= 10.0:
                detected_start_white = bool(bot_m >= top_m)

        return {
            "grid": grid,
            "scores_grid": scores_grid,
            "cell_mags": cell_mags,
            "top_cnt": top_cnt,
            "mid_cnt": mid_cnt,
            "bot_cnt": bot_cnt,
            "total_pieces": total_pieces,
            "is_start": is_start,
            "detected_start_white": detected_start_white,
            "obs_part": self._grid_to_fen(grid, self.is_white) if has_templates else None,
            "occ_bb": self._grid_to_occ_bb(grid, self.is_white),
        }

    @staticmethod
    def fen_to_squares(board_part):
        squares = []
        for row in board_part.split("/"):
            for ch in row:
                if ch.isdigit():
                    squares.extend(["."] * int(ch))
                else:
                    squares.append(ch)
        return squares

    @staticmethod
    def _infer_castling(obs_sq):
        rights = ""
        if obs_sq[7 * 8 + 4] == "K":
            if obs_sq[7 * 8 + 7] == "R":
                rights += "K"
            if obs_sq[7 * 8 + 0] == "R":
                rights += "Q"
        if obs_sq[0 * 8 + 4] == "k":
            if obs_sq[0 * 8 + 7] == "r":
                rights += "k"
            if obs_sq[0 * 8 + 0] == "r":
                rights += "q"
        return rights or "-"

    @staticmethod
    def _intersect_castling(old_board, obs_sq):
        rights = ""
        if old_board.has_kingside_castling_rights(chess.WHITE) and obs_sq[7 * 8 + 4] == "K" and obs_sq[7 * 8 + 7] == "R":
            rights += "K"
        if old_board.has_queenside_castling_rights(chess.WHITE) and obs_sq[7 * 8 + 4] == "K" and obs_sq[7 * 8 + 0] == "R":
            rights += "Q"
        if old_board.has_kingside_castling_rights(chess.BLACK) and obs_sq[0 * 8 + 4] == "k" and obs_sq[0 * 8 + 7] == "r":
            rights += "k"
        if old_board.has_queenside_castling_rights(chess.BLACK) and obs_sq[0 * 8 + 4] == "k" and obs_sq[0 * 8 + 0] == "r":
            rights += "q"
        return rights or "-"

    @classmethod
    def _orientation_score(cls, obs_sq):
        white_bot = sum(1 for ch in obs_sq[40:64] if ch.isupper())
        black_top = sum(1 for ch in obs_sq[0:24] if ch.islower())
        white_top = sum(1 for ch in obs_sq[0:24] if ch.isupper())
        black_bot = sum(1 for ch in obs_sq[40:64] if ch.islower())
        return (white_bot + black_top) - (white_top + black_bot)

    @staticmethod
    def _opening_turn_guess(obs_sq):
        if sum(1 for ch in obs_sq if ch != ".") < 31:
            return None
        w_home = sum(1 for ch in obs_sq[48:64] if ch.isupper())
        b_home = sum(1 for ch in obs_sq[0:16] if ch.islower())
        w_moved = 16 - w_home
        b_moved = 16 - b_home
        if w_moved <= 3 and b_moved <= 3:
            if w_moved == b_moved:
                return "w"
            if w_moved == b_moved + 1:
                return "b"
        return None

    def build_valid_board(self, obs_part, preferred_turn, castling_override=None):
        obs_sq = self.fen_to_squares(obs_part)
        if len(obs_sq) != 64 or obs_sq.count("K") != 1 or obs_sq.count("k") != 1:
            return None
        castling = castling_override if castling_override is not None else self._infer_castling(obs_sq)
        for t_ch in (preferred_turn, "b" if preferred_turn == "w" else "w"):
            for c_str in ([castling] if castling == "-" else [castling, "-"]):
                try:
                    b = chess.Board(f"{obs_part} {t_ch} {c_str} - 0 1")
                    if b.is_valid():
                        return b
                except Exception:
                    pass
        return None

    def _pick_best_oriented_board(self, grid, current_white, try_flip=True, preserve_castling_from=None):
        views = [current_white, not current_white] if try_flip else [current_white]
        best = None
        for view in views:
            obs_part = self._grid_to_fen(grid, view)
            obs_sq = self.fen_to_squares(obs_part)
            total_pieces = sum(1 for ch in obs_sq if ch != ".")
            castling = (
                self._intersect_castling(preserve_castling_from, obs_sq)
                if (preserve_castling_from is not None and view == current_white)
                else None
            )
            guessed_turn = self._opening_turn_guess(obs_sq) or ("w" if view else "b")
            board = self.build_valid_board(obs_part, guessed_turn, castling_override=castling)
            if board is None:
                continue
            score = self._orientation_score(obs_sq) if total_pieces >= 14 else (2 if view == current_white else 0)
            if view == current_white:
                score += 4
            if best is None or score > best[0]:
                best = (score, view, obs_part, board)
        return best

    def _clear_hint(self):
        self.locked_turn_key = ""
        self.locked_move = None
        self.locked_eval = ""
        self.locked_icon = "★"
        self.locked_color = "#00FF66"
        self.locked_turn_started_at = 0.0

    def _is_my_turn(self):
        return (self.game_board.turn == chess.WHITE) == self.is_white

    def _get_runtime_cfg(self):
        with self.state_lock:
            spd_key = self.speed_mode
            spd_cfg = SPEED_MODES[spd_key]
            prof = ELO_PROFILES[self.elo_index]
        return spd_key, spd_cfg, prof

    def _stat_key(self):
        t = "w" if self.game_board.turn == chess.WHITE else "b"
        return f"{self.game_board.board_fen()}:{t}"

    def _turn_key(self):
        s = "W" if self.is_white else "B"
        return f"{self._stat_key()}:{s}:{self.elo_index}"

    def _badge_prefix(self, spd_cfg, prof):
        side = "W" if self.is_white else "B"
        return f"[{spd_cfg['label']} | {prof['short_label']} | {side}]"

    def rescan_position(self, img_bgr, keep_side=False, scan=None):
        _, spd_cfg, prof = self._get_runtime_cfg()
        prefix = self._badge_prefix(spd_cfg, prof)

        if scan is None:
            scan = self.scan_board_full(img_bgr)
        if not self.templates:
            self._set_overlay(f"{prefix} NO TEMPLATES — OPEN START & PRESS [C]", "#FFCC00", None)
            self._log_throttled("[!] Missing chesscom_templates.npz — open starting position and press [C].")
            return False

        best = self._pick_best_oriented_board(
            scan["grid"], self.is_white, try_flip=not keep_side, preserve_castling_from=None
        )
        if best is None:
            obs_s = self.fen_to_squares(scan["obs_part"]) if scan.get("obs_part") else []
            wk = obs_s.count("K")
            bk = obs_s.count("k")
            self._set_overlay(f"{prefix} BOARD READ ERROR ([G]/[R]/[C])", "#FF5555", None)
            self._log_throttled(
                f"[!] Invalid position read (K={wk}, k={bk}, pieces={scan['total_pieces']}) — "
                f"press [G] for grid, [C] on start, or [R] to reselect."
            )
            return False

        _, best_white, _, cand = best
        self._apply_board(cand, best_white, reason="rescan", cell_mags=scan["cell_mags"])
        print(f"[+] Position read | Side: {'W' if self.is_white else 'B'} | Turn: {'W' if cand.turn else 'B'} ([T] to toggle)")
        return True

    def _cell_mag_diff(self, row, col, cell_mags):
        if self.synced_mags is None:
            return None
        prev = self.synced_mags[row][col]
        curr = cell_mags[row][col]
        if prev is None or curr is None:
            return None
        return float(np.mean(np.abs(curr - prev)))

    def _commit_detected_moves(self, moves, scan, log_msg=""):
        for idx, mv in enumerate(moves):
            if idx == 0 and self._is_my_turn() and self.locked_move is not None:
                self.played_different_move = (mv != self.locked_move)
            self.game_board.push(mv)
            self.pgn_logger.record_move(mv)
        self._clear_hint()
        self.synced_mags = scan["cell_mags"]
        self.stable_fen = scan["obs_part"]
        if log_msg:
            print(log_msg)
        return True

    def _try_fuzzy_one_ply(self, scan):
        obs_occ_bb = scan["occ_bb"]
        if obs_occ_bb == self.game_board.occupied:
            return None

        grid = scan["grid"]
        scores_grid = scan["scores_grid"]
        cell_mags = scan["cell_mags"]
        total_pieces = scan["total_pieces"]

        sim = self.game_board.copy(stack=False)
        candidates = []

        for mv in list(sim.legal_moves):
            is_cap = sim.is_capture(mv)
            moving_p = sim.piece_at(mv.from_square)
            sim.push(mv)
            if sim.occupied != obs_occ_bb:
                sim.pop()
                continue

            tr, tc = self._sq_to_rc(mv.to_square, self.is_white)
            mag_diff_to = self._cell_mag_diff(tr, tc, cell_mags)
            if is_cap and mag_diff_to is not None and mag_diff_to < 6.0:
                sim.pop()
                continue

            piece_map = sim.piece_map()
            sym_matches = 0
            col_matches = 0
            tmpl_sum = 0.0

            for sq, piece in piece_map.items():
                r, c = self._sq_to_rc(sq, self.is_white)
                obs_sym = grid[r][c]
                target_sym = piece.symbol()
                if obs_sym == target_sym:
                    sym_matches += 1
                if obs_sym != "." and (obs_sym.isupper() == (piece.color == chess.WHITE)):
                    col_matches += 1
                sc_map = scores_grid[r][c]
                if sc_map is not None:
                    w = 3.0 if sq == mv.to_square else 1.0
                    tmpl_sum += w * sc_map.get(target_sym, -1.0)

            sim.pop()

            max_col_err = 3 if total_pieces >= 12 else 2
            max_sym_err = 5 if total_pieces >= 16 else (4 if total_pieces >= 8 else 2)
            if col_matches < (total_pieces - max_col_err) or sym_matches < max(1, total_pieces - max_sym_err):
                continue

            bonus = 0.0
            if mag_diff_to is not None:
                bonus += min(2.0, mag_diff_to / 20.0)
            if moving_p is not None and mv.promotion is not None:
                sc_to = scores_grid[tr][tc]
                if sc_to is not None:
                    promo_sym = chess.piece_symbol(mv.promotion)
                    if moving_p.color == chess.WHITE:
                        promo_sym = promo_sym.upper()
                    bonus += sc_to.get(promo_sym, -1.0) * 4.0

            candidates.append((sym_matches * 1.5 + col_matches * 0.8 + tmpl_sum + bonus, mv))

        if not candidates:
            return None

        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    def sync_position(self, scan, stable_count, stable_held_s, spd_cfg):
        if not self.board_synced_once:
            return False

        obs_part = scan["obs_part"]
        obs_occ_bb = scan["occ_bb"]
        curr_fen = self.game_board.board_fen()
        if obs_part == curr_fen:
            return False

        sim = self.game_board.copy(stack=False)
        for mv in list(sim.legal_moves):
            sim.push(mv)
            if sim.occupied == obs_occ_bb and sim.board_fen() == obs_part:
                return self._commit_detected_moves([mv], scan)
            sim.pop()

        if len(self.game_board.move_stack) > 0 and stable_count >= 2:
            prev_b = self.game_board.copy(stack=True)
            prev_b.pop()
            if prev_b.occupied == obs_occ_bb and prev_b.board_fen() == obs_part:
                self.game_board.pop()
                self.pgn_logger.pop_move()
                self._clear_hint()
                self.synced_mags = scan["cell_mags"]
                self.stable_fen = obs_part
                print("[UNDO] Move takeback detected.")
                return True

        sim2 = self.game_board.copy(stack=False)
        for m1 in list(sim2.legal_moves):
            sim2.push(m1)
            for m2 in list(sim2.legal_moves):
                sim2.push(m2)
                if sim2.occupied == obs_occ_bb and sim2.board_fen() == obs_part:
                    return self._commit_detected_moves([m1, m2], scan)
                sim2.pop()
            sim2.pop()

        if obs_occ_bb != self.game_board.occupied and stable_count >= spd_cfg["fuzzy_stable_req"] and stable_held_s >= spd_cfg["fuzzy_hold_s"]:
            fuzzy_mv = self._try_fuzzy_one_ply(scan)
            if fuzzy_mv is not None:
                return self._commit_detected_moves([fuzzy_mv], scan, f"[SYNC] {fuzzy_mv.uci()} (by occupancy mask)")

        if obs_occ_bb != self.game_board.occupied and stable_count >= 3 and stable_held_s >= spd_cfg["fix_turn_hold_s"]:
            b_flip = self.game_board.copy(stack=False)
            b_flip.turn = not b_flip.turn
            if b_flip.is_valid():
                for mv in list(b_flip.legal_moves):
                    b_flip.push(mv)
                    if b_flip.occupied == obs_occ_bb and b_flip.board_fen() == obs_part:
                        self.game_board = b_flip
                        self.pgn_logger.record_move(mv)
                        self._clear_hint()
                        self.synced_mags = scan["cell_mags"]
                        self.stable_fen = obs_part
                        print(f"[AUTO-FIX] Fixed turn via {mv.uci()} -> {'W' if b_flip.turn else 'B'}")
                        return True
                    b_flip.pop()

        if obs_occ_bb != self.game_board.occupied and stable_count >= 5 and stable_held_s >= spd_cfg["rescan_hold_s"]:
            obs_sq = self.fen_to_squares(obs_part)
            guessed_turn = self._opening_turn_guess(obs_sq)
            if guessed_turn is None:
                guessed_turn = "w" if self.game_board.turn == chess.WHITE else "b"
            castling = self._intersect_castling(self.game_board, obs_sq)
            cand = self.build_valid_board(obs_part, guessed_turn, castling_override=castling)
            if cand is not None:
                self.game_board = cand
                self.synced_mags = scan["cell_mags"]
                self.stable_fen = obs_part
                self._clear_hint()
                print(f"[RESYNC] Position recalculated | Turn: {'W' if cand.turn else 'B'} ([T] to toggle)")
                return True

        return False

    def _grade_tag_if_active(self):
        if self.last_grade_text and time.time() < self.last_grade_until:
            return f" [{self.last_grade_text}]"
        return ""

    def update_hint_for_current_state(self, sct):
        _, spd_cfg, prof = self._get_runtime_cfg()
        prefix = self._badge_prefix(spd_cfg, prof)

        if not self.board_synced_once or not self.game_board.is_valid():
            return

        if self.game_board.is_game_over():
            result = self.game_board.result()
            kind = "CHECKMATE" if self.game_board.is_checkmate() else "DRAW / STALEMATE"
            self.pgn_logger.save(result=result, reason=kind.lower())
            self.humanizer.log_summary_once(reason=kind.lower())
            self._clear_hint()
            self._set_overlay(f"{prefix} {kind} ({result}) — [I] / [C] FOR NEXT GAME", "#FFCC00", None)
            return

        if not self._is_my_turn():
            opp = "BLACK" if self.is_white else "WHITE"
            self._set_overlay(f"{prefix} WAITING FOR {opp}... ([T])", "#778DA9", None)
            return

        tkey = self._turn_key()
        if self.locked_turn_key == tkey and self.locked_move in self.game_board.legal_moves:
            grade_s = self._grade_tag_if_active()
            self._set_overlay(
                f"{prefix} {self.locked_icon} {self.locked_move.uci()} {self.locked_eval}{grade_s}",
                self.locked_color,
                self.locked_move,
                self.locked_icon,
            )
            return

        turn_start = time.time()
        movetime_ms = int(prof[spd_cfg["movetime_key"]])
        candidates, err = self.engine.get_multipv_moves(self.game_board, movetime_ms)
        if not candidates:
            self.sf_fail_streak += 1
            self._log_throttled(f"[!] Stockfish failure #{self.sf_fail_streak}: {err}")
            if self.sf_fail_streak >= 2 and (time.time() - self.last_sf_force_restart) >= 2.0:
                self.last_sf_force_restart = time.time()
                print("[!] Stockfish watchdog: forcing restart...")
                self.engine.start(force=True)
            if self.locked_move in self.game_board.legal_moves:
                self._set_overlay(
                    f"{prefix} {self.locked_icon} {self.locked_move.uci()} {self.locked_eval}",
                    self.locked_color,
                    self.locked_move,
                    self.locked_icon,
                )
            else:
                self._set_overlay(f"{prefix} RESTARTING SF...", "#FFCC00", None)
            return

        self.sf_fail_streak = 0
        move, eval_str, meta = self.humanizer.choose_move(candidates, prof)

        curr_cp = meta["cp_raw"]
        if self.played_different_move and self.last_my_eval_cp is not None:
            drop = self.last_my_eval_cp - curr_cp
            if drop >= 200.0:
                self.last_grade_text = f"?? -{drop / 100.0:.1f}"
                self.last_grade_until = time.time() + 4.0
            elif drop >= 100.0:
                self.last_grade_text = f"? -{drop / 100.0:.1f}"
                self.last_grade_until = time.time() + 3.5
            elif drop >= 50.0:
                self.last_grade_text = f"?! -{drop / 100.0:.1f}"
                self.last_grade_until = time.time() + 3.0
        self.played_different_move = False
        self.last_my_eval_cp = curr_cp

        self.locked_turn_key = tkey
        self.locked_move = move
        self.locked_eval = eval_str
        self.locked_icon = meta["icon"]
        self.locked_color = meta["color"]
        self.locked_turn_started_at = turn_start
        self.humanizer.commit_move(self._stat_key(), meta)

        avg_acc = self.humanizer.current_avg_acc()
        avg_s = f"{avg_acc:.1f}%" if avg_acc is not None else f"{meta['move_acc']:.1f}%"
        print(
            f" >>> {prefix} {meta['icon']} {move.uci()} {eval_str} "
            f"[PV{meta['pv_rank']}, d{meta['depth']}, -{meta['cp_loss']:.0f}cp, {meta['tag']}] | "
            f"avg~{avg_s}"
        )
        grade_s = self._grade_tag_if_active()
        self._set_overlay(
            f"{prefix} {meta['icon']} {move.uci()} {eval_str}{grade_s}",
            meta["color"],
            move,
            meta["icon"],
        )

    def hotkey_poller(self):
        keys = {
            0x47: self.trigger_g,
            0x48: self.trigger_h,
            0x5A: self.trigger_z,
            0x52: self.trigger_r,
            0x49: self.trigger_i,
            0x43: self.trigger_c,
            0x54: self.trigger_t,
            0x53: self.trigger_s,
        }
        prev = {vk: False for vk in keys}
        last_fire = {vk: 0.0 for vk in keys}
        while True:
            try:
                now = time.time()
                mod_held = any((user32.GetAsyncKeyState(m) & 0x8000) != 0 for m in (0x11, 0x12, 0x5B, 0x5C))
                for vk, fn in keys.items():
                    down = (user32.GetAsyncKeyState(vk) & 0x8000) != 0
                    if not mod_held and down and not prev[vk] and (now - last_fire[vk]) >= 0.25:
                        last_fire[vk] = now
                        fn()
                    prev[vk] = down
            except Exception:
                pass
            time.sleep(0.025)

    def _safe_close_mss(self, sct):
        if sct is not None:
            try:
                sct.close()
            except Exception:
                pass

    def vision_worker(self):
        self.engine.start(force=True)
        sct = None
        grab_errors = 0

        try:
            while True:
                try:
                    if sct is None:
                        sct = mss.mss()
                        grab_errors = 0

                    with self.state_lock:
                        selecting = (self.selecting_mode is not None)
                        region = dict(self.region) if self.region else None
                        spd_cfg = SPEED_MODES[self.speed_mode]
                        prof = ELO_PROFILES[self.elo_index]
                        do_rescan = self.rescan_flag
                        do_recalibrate = self.recalibrate_flag
                        do_snap_grid = self.snap_grid_flag
                        do_reanalyze = self.reanalyze_flag
                        do_toggle_turn = self.toggle_turn_flag
                        do_flip_side = self.flip_side_flag
                        reg_changed = self.region_changed_flag
                        self.rescan_flag = False
                        self.recalibrate_flag = False
                        self.snap_grid_flag = False
                        self.reanalyze_flag = False
                        self.toggle_turn_flag = False
                        self.flip_side_flag = False
                        self.region_changed_flag = False

                    if selecting:
                        time.sleep(0.08)
                        continue

                    loop_sleep = spd_cfg["loop_sleep"]
                    stable_req = spd_cfg["stable_req"]

                    if region is None:
                        time.sleep(0.15)
                        continue

                    if reg_changed:
                        self.board_synced_once = False
                        self.synced_mags = None
                        self.last_rescan_try = 0.0
                        self._clear_hint()
                        self.stable_fen = ""
                        self.stable_count = 0
                        self.stable_since = 0.0

                    try:
                        img_bgr = self.grab_board(sct, region)
                        grab_errors = 0
                    except Exception as ge:
                        grab_errors += 1
                        self._log_throttled(f"[!] Screen capture error ({grab_errors}): {ge}")
                        if grab_errors >= 2:
                            self._safe_close_mss(sct)
                            sct = None
                        time.sleep(0.12)
                        continue

                    if img_bgr.size == 0 or (float(np.mean(img_bgr)) < 2.0 and float(np.std(img_bgr)) < 2.0):
                        time.sleep(0.15)
                        continue

                    if do_snap_grid:
                        snapped, conf, err_msg = auto_snap_board_grid(img_bgr, region)
                        if snapped is not None:
                            old_reg = dict(region)
                            with self.state_lock:
                                self.region = dict(snapped)
                                self.pending_geometry_update = True
                            self.save_config()
                            self.synced_mags = None
                            self.debug_grid_until = time.time() + 2.2
                            region = dict(snapped)
                            print(
                                f"[G] Grid snapped (conf={conf:.2f}): "
                                f"({old_reg['left']},{old_reg['top']} {old_reg['width']}x{old_reg['height']}) -> "
                                f"({snapped['left']},{snapped['top']} {snapped['width']}x{snapped['height']}), "
                                f"square {snapped['width']/8:.1f}x{snapped['height']/8:.1f}px"
                            )
                            img_bgr = self.grab_board(sct, region)
                        else:
                            self.debug_grid_until = time.time() + 2.0
                            print(f"[G] Auto-snap not applied: {err_msg} — check the grid on screen.")
                        scan_after = self.scan_board_full(img_bgr)
                        if self.templates and self.rescan_position(img_bgr, scan=scan_after):
                            self.update_hint_for_current_state(sct)
                        time.sleep(loop_sleep)
                        continue

                    scan = self.scan_board_full(img_bgr)

                    if scan["total_pieces"] < 2:
                        self._set_overlay(f"[{spd_cfg['label']} | {prof['short_label']}] NO PIECES ON BOARD ([R]/[G])", "#FFCC00", None)
                        if do_rescan:
                            with self.state_lock:
                                self.rescan_flag = True
                        time.sleep(0.15)
                        continue

                    if do_recalibrate:
                        if self.calibrate_from_start_position(img_bgr, require_strict=False):
                            self.update_hint_for_current_state(sct)
                        else:
                            self._set_overlay(f"[{spd_cfg['label']} | {prof['short_label']}] NEED START POS FOR [C]", "#FF5555", None)
                        time.sleep(loop_sleep)
                        continue

                    if do_rescan:
                        self.last_rescan_try = time.time()
                        if self.rescan_position(img_bgr, scan=scan):
                            self.update_hint_for_current_state(sct)
                        time.sleep(loop_sleep)
                        continue

                    if do_flip_side:
                        self.is_white = not self.is_white
                        self.synced_mags = None
                        scan = self.scan_board_full(img_bgr)
                        if self.rescan_position(img_bgr, keep_side=True, scan=scan):
                            self.update_hint_for_current_state(sct)
                        time.sleep(loop_sleep)
                        continue

                    if do_toggle_turn:
                        if self.board_synced_once:
                            self.game_board.turn = not self.game_board.turn
                            self._clear_hint()
                            print(f"[T] Manual turn -> {'WHITE' if self.game_board.turn else 'BLACK'}")
                        self.update_hint_for_current_state(sct)
                        time.sleep(loop_sleep)
                        continue

                    if do_reanalyze:
                        self._clear_hint()
                        self.update_hint_for_current_state(sct)
                        time.sleep(loop_sleep)
                        continue

                    if not self.templates:
                        self._set_overlay(f"[{spd_cfg['label']} | {prof['short_label']}] NO TEMPLATES — OPEN START & PRESS [C]", "#FFCC00", None)
                        time.sleep(0.15)
                        continue

                    now = time.time()
                    if not self.board_synced_once:
                        if (now - self.last_rescan_try) >= 0.35:
                            self.last_rescan_try = now
                            if self.rescan_position(img_bgr, scan=scan):
                                self.update_hint_for_current_state(sct)
                        time.sleep(loop_sleep)
                        continue

                    obs_part = scan["obs_part"]
                    if obs_part == self.stable_fen:
                        self.stable_count += 1
                    else:
                        self.stable_fen = obs_part
                        self.stable_count = 1
                        self.stable_since = now

                    if self.stable_count >= stable_req:
                        synced = self.sync_position(scan, self.stable_count, now - self.stable_since, spd_cfg)
                        if not synced and obs_part != self.game_board.board_fen() and self.stable_count >= 5 and (now - self.stable_since) >= 1.0:
                            self.rescan_position(img_bgr, keep_side=True, scan=scan)
                        self.update_hint_for_current_state(sct)

                    time.sleep(loop_sleep)
                except Exception as e:
                    self._log_throttled(f"[DEBUG] {e}\n{traceback.format_exc()}", interval=4.0)
                    time.sleep(0.12)
        finally:
            self._safe_close_mss(sct)

    def run(self):
        self.render_overlay()
        threading.Thread(target=self.hotkey_poller, daemon=True).start()
        threading.Thread(target=self.vision_worker, daemon=True).start()
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            print("\n[=] Exiting on Ctrl+C...")
        finally:
            self.pgn_logger.save(result="*", reason="exit")
            self.humanizer.log_summary_once(reason="exit")
            self.save_config()
            self.engine.close()
            if winmm is not None:
                try:
                    winmm.timeEndPeriod(1)
                except Exception:
                    pass


if __name__ == "__main__":
    print("=================================================================")
    print(" Stockfish + MultiPV")
    print(" [G] - Snap 8x8 grid and show square centers")
    print(" [H] - Speed: FAST / DEEP")
    print(" [Z] - Strength: 1200 / 1450 / 1750 / ≤88% / 100%")
    print(" [R] - Select board region (exact 64 squares)")
    print(" [I] - Rescan position")
    print(" [C] - Calibrate templates for current board (from start)")
    print(" [T] - Manually toggle side to move (W/B)")
    print(" [S] - Manually flip board orientation")
    print("=================================================================")
    try:
        ChessHintApp(STOCKFISH_PATH).run()
    except KeyboardInterrupt:
        pass
