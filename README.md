# textrun

Generalized Wayland-compatible text reader with OCR and TTS.
Captures screen content via screenshots, extracts text with OCR, and reads it aloud.

**Repository:** [Codeberg](https://codeberg.org/marvin1099/textrun) (main) · [GitHub](https://github.com/marvin1099/textrun) (mirror)

**Created in heavy cooperation with AI**

## Features

- **OCR from screen** capture any region or full screen, extract text
- **Auto-scroll** scrolls and re-captures until no new content appears
- **Text stitching** deduplicates overlapping OCR frames into clean text
- **TTS output** reads extracted text aloud via system TTS or command fallback
- **Live reading** text is spoken while still capturing (`tts.live`), streaming or chunked
- **Configurable backends** every step (screenshot, scroll, OCR, TTS, audio) is swappable
- **Global shortcuts** control capture and reader navigation system-wide while the GUI or `--shortcuts` daemon runs (Wayland global-shortcuts portal or pynput on X11/Win/Mac)
- **Mixed-DPI aware** pixel-accurate captures across monitors with different scales
- **Chain fallback** if a backend fails, the next in chain is tried automatically
- **Profiles** per-app settings (Firefox, games, terminals) with inheritance from global
- **GUI** PySide6 config manager with region picker, profile editor, backend reorder
- **Wayland support** dotool/ydotool for scroll, grim for screenshots, speech-dispatcher for TTS

## Installation

### Recommended: uv

[uv](https://docs.astral.sh/uv/) is the fastest way to install Python tools.

```bash
# Install textrun for your platform
uv tool install 'textrun[wayland]'    # Wayland (Sway, Hyprland, GNOME, KDE)
uv tool install 'textrun[x11]'        # X11
uv tool install 'textrun[mac-win]'    # Windows / macOS
```

The GUI (PySide6) is a core dependency and always included.

#### From a local clone

Instead of PyPI you can install straight from a checkout:

```bash
git clone https://codeberg.org/marvin1099/textrun
cd textrun

# Same as above, but pointing at the cloned repo (.):
uv tool install --with 'textrun[wayland]' .
uv tool install --with 'textrun[x11]' .
uv tool install --with 'textrun[mac-win]' .
```

### Alternative: pipx

[pipx](https://pypa.github.io/pipx/) installs Python CLI tools in isolated environments.

```bash
# Install textrun for your platform
pipx install "textrun[wayland]"
pipx install "textrun[x11]"
pipx install "textrun[mac-win]"
```

### Last resort: pip

```bash
pip install --user "textrun[wayland]"
pip install --user "textrun[x11]"
pip install --user "textrun[mac-win]"
```

Make sure `~/.local/bin` is in your `PATH`.

## Usage

```bash
# Basic usage (global profile)
textrun

# Use a specific profile
textrun -p wayland
textrun -p firefox
textrun -p game-terminal

# Capture a specific region (logical desktop coordinates)
textrun -p wayland --region 100,200,800,600

# Save text to file
textrun -p firefox -o output.txt

# Disable TTS
textrun --no-tts

# Override settings
textrun --scroll-amount 5 --max-scrolls 100

# List available profiles
textrun --list-profiles

# Launch the GUI
textrun --gui
textrun -p wayland --gui

# Daemon-like: wait for global shortcuts only, no window
textrun --shortcuts

# Verbose logging
textrun -v -p wayland
```

### Desktop entry

`textrun --install-desktop` installs a menu entry, so textrun can also be
used from the app launcher without a terminal: launching it opens the GUI,
and a secondary "Shortcuts daemon" action starts `--shortcuts`.

## Configuration

Config file: `~/.config/textrun/config.toml`

### Backend types

Every backend in the config has a `type` field:

| Type | Description | Example |
|------|-------------|---------|
| `command` | Runs an external program via subprocess | grim, dotool, piper |
| `library` | Calls a Python library function directly | pytesseract, rapidocr |
| `adapter` | Calls a textrun adapter for stateful libraries | speechd, pyttsx3 |

### Config example

```toml
# Global defaults (inherited by all profiles)
[global]
scroll_amount = 3
scroll_delay = 1.0
max_scroll_attempts = 50
language = "eng"
tts_enabled = true
tts_volume = 100               # percent; {tts_volume}/{tts_volume_pa} placeholders

# Screenshot backend chain
[global.screenshot]
chain = ["pyscreenshot", "grim", "spectacle"]

[global.screenshot.backends.grim]
type = "command"
program = "grim"
args = ["{output_path}"]

# Scroll backend chain
[global.scroll]
chain = ["pyautogui", "xdotool", "dotool", "ydotool"]

[global.scroll.backends.dotool]
type = "command"
program = "dotoolc"
args = []
stdin = "wheel -{scroll_amount}"

# OCR backend chain
[global.ocr]
chain = ["tesseract", "rapidocr"]
layout = true

[global.ocr.backends.tesseract]
type = "library"
library = "pytesseract"
function = "image_to_string"
args = { image = "{image_path}", lang = "{language}" }

# TTS backend chain
[global.tts]
chain = ["speechd", "pyttsx3", "piper", "espeak-ng"]
prefetch_depth = 3

[global.tts.backends.speechd]
type = "adapter"
adapter = "textrun.adapters"
function = "speechd_say"
```

Tesseract uses word positions to keep visual rows and insert paragraph breaks
where it sees larger gaps, including headings separated by whitespace. Set
`layout = false` under `[global.ocr]` to use Tesseract's plain-text output.
Other OCR backends continue to use their configured output.

The reader joins wrapped rows and splits speech at sentence or paragraph
boundaries, while keeping the transcript's visual line numbers. File-based TTS
such as Piper prepares up to `prefetch_depth` upcoming utterances, one at a time,
during playback. Set it to `0` to disable prefetch or up to `8` to look further
ahead. Pausing, skipping, or jumping discards queued speech.

### Placeholders

Placeholders like `{key}` are resolved from the runtime context:

| Placeholder | Source |
|-------------|--------|
| `{scroll_amount}` | config `scroll_amount` |
| `{output_path}` | generated per run |
| `{image_path}` | generated per run |
| `{text}` | OCR output |
| `{audio_path}` | generated per run |
| `{language}` | config `language` |
| `{region_str}` | formatted region |

### Commands

Command backends support these fields:

```toml
[backends.my-command]
type = "command"
program = "dotoolc"           # binary name, resolved via PATH
args = ["arg1", "{var}"]     # list, placeholders resolved
stdin = "text {var}"         # string template: piped to stdin
env = { KEY = "val" }        # extra environment variables
stdout = true                # capture stdout
stderr = true                # capture stderr
```

`stdin` accepts a string template (recommended, e.g. `"{text}"` for TTS) or `true`
(pipes the internal `stdin_text` context key). Stream backends (`type = "stream"`)
can also use `stdin` for the text sent to their producer; the producer is piped
to the configured audio player and the whole utterance is cancellable.

## Profiles

Profiles inherit from `global` by default. Override only what differs.

### Built-in profiles

| Profile | Description |
|---------|-------------|
| `global` | Base defaults for all settings |
| `wayland` | dotool scroll, grim screenshots |
| `firefox` | Larger scroll amount, slower delay |
| `game-terminal` | Arrow key scroll, no TTS, fast timing |

### Profile example

```toml
[profiles.firefox]
inherits = "global"
scroll_amount = 5
scroll_delay = 1.5

[profiles.firefox.scroll]
chain = ["dotool"]
```

### Region in profiles

Set a capture region per profile:

```toml
[profiles.firefox]
inherits = "global"
scroll_amount = 5

[profiles.firefox.region]
x = 100
y = 200
width = 800
height = 600
```

The GUI also saves two companion keys for pixel-accurate captures:

```toml
[profiles.firefox.screen_size]
width = 2560
height = 1440

[[profiles.firefox.monitors]]
x = 0
y = 0
width = 2560
height = 1440
scale = 1.5
```

`region` uses logical desktop coordinates; `monitors` records each
monitor's layout and scale so crops stay correct on mixed-DPI setups.
Both are written by the GUI region picker, set them by hand only if you
must.

## GUI

Ships with PySide6 as a core dependency, no extra install needed.

```bash
textrun --gui
```

Features:
- **Profile selector** switch between profiles
- **Region picker** click and drag to select capture area
- **Backend reorder** drag and drop to change fallback order
- **Start/Stop buttons + global shortcuts** capture without touching the CLI
- **Reader controls** pause/resume, skip, go back/forward by line, and jump to
  5-line boundaries
- **Read-along window** shows the transcript and highlights the current line; move it to another screen
- **Copy command** copies `textrun -p <profile>` to clipboard
- **Save config** writes settings to `~/.config/textrun/config.toml`

Headless variant: `textrun --shortcuts` registers the configured global
shortcuts and waits without showing a window; captures run with the selected
profile's saved config.

Tip: run `textrun --install-desktop` once. The Wayland global-shortcuts
portal attributes shortcuts to the launching app, started from a
terminal they appear under e.g. "Konsole"; with the desktop entry
installed and textrun launched from the app menu, they register under
"textrun" with its own icon.

## Backend defaults

### Screenshot

| Order | Backend | Type | Notes |
|-------|---------|------|-------|
| 1 | pyscreenshot | adapter | Auto-detects Wayland/X11 |
| 2 | grim | command | Wayland native (wlroots) |
| 3 | spectacle | command | KDE native |

### Scroll

| Order | Backend | Type | Notes |
|-------|---------|------|-------|
| 1 | pyautogui | adapter | X11, may prompt on Wayland |
| 2 | xdotool | command | X11 only |
| 3 | dotool | command | Wayland, needs /dev/uinput |
| 4 | ydotool | command | Wayland, needs ydotoold |

**Wayland profile order:** dotool → ydotool → pyautogui → xdotool

### OCR

| Order | Backend | Type | Notes |
|-------|---------|------|-------|
| 1 | tesseract | library | Fast, good for clean text |
| 2 | rapidocr | library | Better accuracy, heavier |

### TTS

| Order | Backend | Type | Notes |
|-------|---------|------|-------|
| 1 | speechd | adapter | Linux system standard |
| 2 | pyttsx3 | adapter | Cross-platform (Win/Mac/Linux) |
| 3 | piper | command | Neural quality, needs model |
| 4 | espeak-ng | command | Robotic, always available |

### Audio playback

| Order | Backend | Type | Notes |
|-------|---------|------|-------|
| 1 | playsound3 | adapter | Cross-platform via GStreamer (no volume support) |
| 2 | mpv | command | Plays anything, honors `tts_volume` |
| 3 | ffplay | command | Fallback, honors `tts_volume` |

### Volume

`tts_volume` (percent, default 100) is set in `[global]` and inherited by
profiles. It reaches backends as template placeholders:

- `{tts_volume}` percent, for ffplay (`-volume`) and mpv (`--volume=`)
- `{tts_volume_pa}` linear 0–65536, for paplay (`--volume=`) and pactl

The piper-stream player and the mpv/ffplay audio backends use these by
default. Native TTS engines (speechd, pyttsx3) and playsound3 ignore it.

### Live reading

New config files enable `tts.live` by default, so text starts playing while
capture is still running instead of after the last frame. Existing config files
keep their saved values; set `live = true` under `[global.tts]` to enable it
for an older config:

```toml
[global.tts]
live = true             # read incrementally during capture
live_queue_chunks = true  # see below
```

- Confirmed OCR rows are joined through recognized sentence boundaries where
  possible, avoiding an artificial stop at a known visual line wrap.
  Navigation still uses transcript row positions, and the reader highlights
  the active row range.
- In live mode, buffered unfinished text is also read before capture ends once
  at least two confirmed rows are available; it no longer waits for a sentence
  terminator that may not appear in the captured text.
- `piper-stream` streams each sentence utterance into playback, which can still
  be cancelled or skipped through the reader controls.
- File-based TTS backends prepare the next utterance while the current audio
  plays. Direct-audio and streaming backends are left on their normal path.
- With `live_queue_chunks = false`, readback waits until capture finishes.

The stitcher holds back the last two lines until later frames confirm
them; when capture ends they are flushed and read too. **Stop Capture**
stops scrolling and finishes reading the collected text. **Pause Reading**
interrupts the current sentence and resumes it from the beginning. **Stop Reading**
cancels active and queued speech but leaves capture running. **Stop All**
ends both immediately while preserving the collected text. **Skip Line**
is available as a global shortcut and skips the active line (or the next
pending line while idle); **Line ▶** reads the next pending line.

Global shortcuts can be edited in the GUI using **Global Shortcuts…**; clear
an entry there to disable it. On Wayland, saving changed shortcuts also opens
the compositor's native shortcut configuration. The defaults are:

| Action | Shortcut |
|--------|----------|
| Start capture | `CTRL+ALT+X` |
| Stop capture, finish readback | `CTRL+ALT+Z` |
| Stop reading only | `CTRL+ALT+V` |
| Pause / resume reading | `CTRL+ALT+P` |
| Skip current line | `CTRL+ALT+C` |
| Stop capture and readback | `CTRL+ALT+SHIFT+X` |
| Previous line | `CTRL+ALT+LEFT` |
| Next line | `CTRL+ALT+RIGHT` |
| Previous 5-line boundary | `CTRL+ALT+SHIFT+LEFT` |
| Next 5-line boundary | `CTRL+ALT+SHIFT+RIGHT` |

Shortcut bindings are configurable in `[global]`. Reader buttons also provide
previous/next line and previous/next 5-line boundary navigation. Navigation
clamps to the available transcript.

Each run writes intermediate screenshots and text to a private, unique
subdirectory under `output_dir`, preventing concurrent runs from overwriting
one another. The CLI removes these files on clean shutdown. The GUI retains them
for the current reader session and removes them when you start another capture
or close Textrun. Set `keep_artifacts = true` in `[global]` to keep these files
for debugging, or use `--output FILE` to save just the CLI transcript.

Capture/scroll and OCR overlap through a bounded queue, while OCR results remain
in capture order. **Stop Capture** drains frames already captured before
finishing; **Stop All** discards queued OCR work and stops readback.

## Optional dependencies

Platform bundles include everything needed for that platform:

```bash
uv pip install "textrun[wayland]"     # OCR + screenshots for Wayland
uv pip install "textrun[x11]"         # OCR + pyautogui for X11
uv pip install "textrun[mac-win]"     # OCR + pyttsx3 for Windows/macOS
uv pip install "textrun[all]"         # Everything
```

Or install individual extras:

```bash
uv pip install "textrun[ocr-tesseract]"     # Tesseract OCR
uv pip install "textrun[ocr-rapid]"         # RapidOCR
uv pip install "textrun[scroll-pyautogui]"  # pyautogui scroll
uv pip install "textrun[tts-pyttsx3]"       # pyttsx3 TTS
uv pip install "textrun[screenshots-pyscreenshot]"  # pyscreenshot
```

PySide6 (GUI), Pillow, imagehash and playsound3 are core dependencies
and always installed.
