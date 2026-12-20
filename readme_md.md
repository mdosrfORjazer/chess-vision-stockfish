# Chess Screen Overlay & Engine Assistant

A lightweight Windows desktop overlay that captures a chess board from the screen, recognizes pieces using template matching, tracks moves in real time, and displays move suggestions powered by **Stockfish** with **MultiPV** and configurable accuracy profiles.

> **Disclaimer:** This tool is intended for educational use, post-game analysis, and offline/unrated experimentation. Do not use engine assistance in violation of any platform's Fair Play policy or Terms of Service.

---

## Features

- **Real-time screen capture & piece recognition** via `mss` and OpenCV (`Sobel` gradients + mask template matching).
- **Click-through, capture-excluded overlay** (`WDA_EXCLUDEFROMCAPTURE` with automatic fallback) that stays on top of the board.
- **Auto 8x8 Grid Snapping (`[G]`)** to align capture boundaries precisely to the 64 squares.
- **Multiple ELO / Accuracy Profiles (`[Z]`)**: `1200`, `1450`, `1750`, `MAX (≤88%)`, and `FULL 100%`.
- **Two Speed Modes (`[H]`)**: `FAST` (lower latency) and `DEEP` (higher search time).
- **Automatic PGN logging** of played games to `chesscom_games.pgn`.
- **Stockfish watchdog** that automatically restarts the engine if it hangs or crashes.

---

## Requirements

- **OS:** Windows 10 / 11
- **Python:** 3.10 or newer (must include `tkinter`, which is bundled with the official Windows installer)
- **Stockfish:** Windows 64-bit binary (`.exe`)

---

## Installation

### 1. Clone the repository

```bash
git clone https://github.com/YOUR_USERNAME/YOUR_REPO.git
cd YOUR_REPO
```

### 2. Install Python dependencies

Open a terminal (Command Prompt or PowerShell) and run:

```bash
pip install opencv-python numpy mss python-chess
```

### 3. Download Stockfish

1. Go to the official Stockfish download page: https://stockfishchess.org/download/
2. Download the **Windows (x86-64)** archive and extract it to a permanent folder (for example, `C:\Tools\stockfish\`).
3. Locate the `.exe` file inside (e.g., `stockfish-windows-x86-64-avx2.exe` or `stockfish-windows-x86-64-universal.exe`).

### 4. Configure the Stockfish path

Open `ro_chess_github.py` in any text editor and update line 30 with the full path to your Stockfish executable:

```python
STOCKFISH_PATH = r"C:\path\to\your\stockfish.exe"
```

Keep the `r` prefix before the opening quote so Windows backslashes are handled properly.

---

## How to Run

> **Important:** You **must** run your terminal **as Administrator**.  
> Windows requires elevated privileges for global hotkey detection (`GetAsyncKeyState`), window affinity (`SetWindowDisplayAffinity`), and topmost click-through overlay handling over certain windows.

1. Press `Win`, type **cmd** or **PowerShell**.
2. Right-click it and select **Run as administrator**.
3. Navigate to the project folder and start the script:

```bash
cd path\to\your\repo
python ro_chess_github.py
```

---

## First-Time Setup

1. Open a chess board on your screen (ideally in the **starting position**).
2. Press **`R`** and drag a rectangle over the **exact 64 squares** of the board (top-left corner to bottom-right corner; press `ESC` to cancel).
3. Press **`G`** to auto-snap the 8x8 grid to the board lines. You will see a temporary cyan grid overlay with square centers.
4. Press **`C`** while the board is in the **starting position** to calibrate the 12 piece templates. This generates `chesscom_templates.npz` in the script folder, so you only need to repeat this if you change the board theme or piece set.

---

## Hotkeys

| Key | Action |
| :--- | :--- |
| **`R`** | Select the 64-square board region with the mouse |
| **`G`** | Auto-snap the 8x8 grid and display square centers |
| **`C`** | Calibrate piece templates from the current starting position |
| **`I`** | Force a full position rescan |
| **`H`** | Toggle speed mode (`FAST` / `DEEP`) |
| **`Z`** | Cycle strength profile (`1200` / `1450` / `1750` / `≤88%` / `100%`) |
| **`T`** | Manually toggle side to move (White / Black) |
| **`S`** | Manually flip board orientation |

*Press `Ctrl+C` in the terminal to exit cleanly (this saves the current PGN and configuration).*

---

## Generated Files

Running the script creates the following files in the same directory:

- `chesscom_hint_config.json` — saved board coordinates, selected ELO profile, and speed mode.
- `chesscom_templates.npz` — calibrated piece templates and color thresholds.
- `chesscom_games.pgn` — append-only PGN log of tracked games.

---

## Troubleshooting

- **Hotkeys don't respond:** Make sure the terminal was launched **as Administrator**. Also avoid holding `Ctrl`, `Alt`, or `Win` when pressing hotkeys.
- **Stockfish not found:** Double-check `STOCKFISH_PATH` in `ro_chess_github.py` and make sure it points directly to the `.exe` file, not the folder.
- **Board read errors (`K=0, k=0` or wrong pieces):**
  - Re-select the exact 64 squares with **`R`** (exclude rank/file coordinates outside the board if possible).
  - Press **`G`** to snap the grid.
  - Recalibrate templates with **`C`** on a clean starting position whenever you switch piece themes or resize the browser window.
- **Overlay flickers or is invisible:** Ensure your display scaling is stable and Windows Desktop Window Manager (DWM) is active.