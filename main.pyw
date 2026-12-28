"""
HK's Voice Timer
System-tray voice-activated countdown timer.

Requirements (install once):
    pip install -r requirements.txt
"""

from __future__ import annotations

import math
import json
import queue
import re
import sys
import threading
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
import ctypes

try:
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtWidgets import QMainWindow, QWidget
except ImportError:
    Qt = None
    QMainWindow = object
    QWidget = object
    QObject = object
    Signal = None

if Signal is not None:
    class UiDispatcher(QObject):
        requested = Signal(object, object)

        def __init__(self):
            super().__init__()
            self.requested.connect(self._invoke, Qt.QueuedConnection)

        def _invoke(self, callback, args):
            callback(*args)

# ---------------------------------------------------------------------------
# Paths & constants
# ---------------------------------------------------------------------------
def _runtime_dirs() -> tuple[Path, Path]:
    """Folder for user files, and folder that holds bundled files."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        bundle_dir = Path(getattr(sys, "_MEIPASS", exe_dir))
        return exe_dir, bundle_dir
    here = Path(__file__).resolve().parent
    return here, here


def _resource(name: str) -> Path:
    """Prefer a file copied next to the app, then the bundled copy."""
    external = APP_DIR / name
    if external.exists():
        return external
    bundled = BUNDLE_DIR / name
    if bundled.exists():
        return bundled
    return external


APP_DIR, BUNDLE_DIR = _runtime_dirs()
ICON_PATH = _resource("icon.ico")
FONT_PATH = _resource("GoogleSans-VariableFont_GRAD,opsz,wght.ttf")
FONT_FAMILY = "Google Sans"
MODEL_DIR = APP_DIR / "faster-whisper-base.en"
MODEL_ID = "Systran/faster-whisper-base.en"
SETTINGS_PATH = APP_DIR / "settings.json"
MIC_IDLE_ICON_PATH = _resource("assets/microphone.svg")
MIC_ACTIVE_ICON_PATH = _resource("assets/microphone-active.svg")
CHECK_ICON_PATH = _resource("assets/check.png")
DEFAULT_HOTKEY = "shift + f1"
APP_NAME = "HK's Voice Timer"
NOTIFICATION_PROTOCOL_ID = "hk-voice-timer"

# Refined dark palette – slightly deeper panels, clearer hierarchy
BG = "#1E1E1E"
FG = "#F2F2F2"
ACCENT = "#FFFFFF"
ACCENT_SOFT = "#E8E8E8"
PANEL = "#2A2A2A"
PANEL_ALT = "#333333"
PANEL_HOVER = "#3A3A3A"
LINE = "#3F3F3F"
MUTED = "#9A9A9A"
SUCCESS = "#6FAFA5"
DEFAULT_RECORD_SECONDS = 3
DEFAULT_TTS_SPEED = 100
MIN_TTS_SPEED = 50
MAX_TTS_SPEED = 200
SAMPLE_RATE = 16000

# ---------------------------------------------------------------------------
# Global shortcut (Windows RegisterHotKey)
# ---------------------------------------------------------------------------
def parse_shortcut(text: str) -> tuple[int, int]:
    """Turn "shift + f1" into Windows (modifier flags, virtual key code)."""
    mods = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "windows": 0x8, "meta": 0x8}
    keys = {
        "space": 0x20, "tab": 0x09, "return": 0x0D, "enter": 0x0D, "esc": 0x1B,
        "backspace": 0x08, "ins": 0x2D, "insert": 0x2D, "del": 0x2E, "delete": 0x2E,
        "home": 0x24, "end": 0x23, "pgup": 0x21, "pgdown": 0x22,
        "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "pause": 0x13,
    }
    keys.update({f"f{n}": 0x6F + n for n in range(1, 25)})
    keys.update({c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
    *modifiers, key = [part.strip() for part in text.lower().split("+")]
    flags = 0
    for name in modifiers:
        if name not in mods:
            raise ValueError(f"unknown modifier '{name}'")
        flags |= mods[name]
    if key not in keys:
        raise ValueError(f"unsupported key '{key}'")
    return flags, keys[key]


class GlobalHotkey:
    """Owns one registered shortcut and the thread that receives it."""

    def __init__(self, combo: tuple[int, int], callback):
        self.combo = combo
        self._callback = callback
        self._error = 0
        self._thread_id = 0
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._error:
            raise OSError(f"Windows refused the shortcut (error {self._error}); another app may be using it")

    def _run(self):
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # create the message queue
        flags, key = self.combo
        if not user32.RegisterHotKey(None, 1, flags | 0x4000, key):  # 0x4000 = no auto-repeat
            self._error = ctypes.get_last_error()
            self._ready.set()
            return
        self._ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                self._callback()
        user32.UnregisterHotKey(None, 1)

    def stop(self):
        ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
        self._thread.join(timeout=1)


# ---------------------------------------------------------------------------
# Dark title-bar helper (Windows)
# ---------------------------------------------------------------------------
def set_dark_title_bar(window) -> None:
    """Try to force a dark title bar on Windows 10/11."""
    if sys.platform != "win32":
        return
    try:
        if hasattr(window, "winId"):
            hwnd = int(window.winId())
        else:
            hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Duration parser – handles many spoken variants
# ---------------------------------------------------------------------------
WORD_NUMBERS = {
    "zero": 0, "oh": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3,
    "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
}

def _word_to_int(text: str) -> int | None:
    text = text.lower().strip()
    if text.isdigit():
        return int(text)
    if text in WORD_NUMBERS:
        return WORD_NUMBERS[text]
    # simple compounds: twenty five, thirty two, …
    parts = re.split(r"[\s\-]+", text)
    total = 0
    for p in parts:
        if p in WORD_NUMBERS:
            n = WORD_NUMBERS[p]
            if n == 100 and total:
                total *= 100
            else:
                total += n
        else:
            return None
    return total if total else None


def voice_model_installed() -> bool:
    return (
        MODEL_DIR.is_dir()
        and (MODEL_DIR / "config.json").is_file()
        and (MODEL_DIR / "model.bin").is_file()
    )


def parse_spoken_duration(transcript: str) -> int | None:
    """
    Convert a spoken duration into seconds.
    Examples that work:
        "set a timer for 1 hour and 30 minutes"
        "timer for one hour thirty minutes"
        "set timer 45 minutes"
        "remind me in 2 hours"
        "5 minutes 30 seconds"
        "ninety seconds"
    Returns None if nothing useful was found.
    """
    t = transcript.lower()
    t = re.sub(r"[^\w\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()

    # Clock times such as "2 pm", "2:30 in the afternoon", or "four pm".
    time_match = re.search(
        r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve)\s*(?::\s*(\d{1,2}))?\s*"
        r"(a m|am|p m|pm)\b",
        t,
    )
    if time_match:
        hour = _word_to_int(time_match.group(1))
        minute = int(time_match.group(2) or 0)
        meridiem = time_match.group(3).replace(" ", "")
        if hour is not None and 1 <= hour <= 12 and 0 <= minute <= 59:
            hour = hour % 12 + (12 if meridiem == "pm" else 0)
            now = datetime.now()
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            return int((target - now).total_seconds())

    hours = minutes = seconds = 0

    # Explicit numeric patterns first: 1h30m, 1:30, 1 hour 30, etc.
    # hours
    matches = re.finditer(
        r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
        r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
        r"eighty|ninety|hundred)\s*(?:hours?|hrs?|h)\b",
        t,
    )
    hours = sum(_word_to_int(m.group(1)) or 0 for m in matches)

    # minutes
    matches = re.finditer(
        r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
        r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
        r"eighty|ninety|hundred)\s*(?:minutes?|mins?|m)\b",
        t,
    )
    minutes = sum(_word_to_int(m.group(1)) or 0 for m in matches)

    # seconds
    matches = re.finditer(
        r"(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|"
        r"eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|"
        r"eighty|ninety|hundred)\s*(?:seconds?|secs?|s)\b",
        t,
    )
    seconds = sum(_word_to_int(m.group(1)) or 0 for m in matches)

    # Fallback: pure number + unit-less "timer for 90" → treat as minutes
    if hours == 0 and minutes == 0 and seconds == 0:
        m = re.search(
            r"(?:timer|for|in)\s+(\d+|one|two|three|four|five|six|seven|"
            r"eight|nine|ten|fifteen|twenty|thirty|forty|fifty|sixty|"
            r"ninety)\b",
            t,
        )
        if m:
            minutes = _word_to_int(m.group(1)) or 0

    if hours == 0 and minutes == 0 and seconds == 0:
        return None

    return hours * 3600 + minutes * 60 + seconds


def format_timer_confirmation(duration_seconds: int) -> str:
    hours, remainder = divmod(duration_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    parts = [
        f"{value} {unit}{'s' if value != 1 else ''}"
        for value, unit in (
            (hours, "hour"),
            (minutes, "minute"),
            (seconds, "second"),
        )
        if value
    ]
    if not parts:
        parts.append("0 seconds")
    if len(parts) > 1:
        duration = ", ".join(parts[:-1]) + f" and {parts[-1]}"
    else:
        duration = parts[0]
    return f"Your timer for {duration} has been set."


# ---------------------------------------------------------------------------
# Audio recording
# ---------------------------------------------------------------------------
def record_audio(
    seconds: float,
    speaking_cb=None,
) -> "np.ndarray":
    import sounddevice as sd
    import numpy as np

    chunks = []
    speaking = False

    def capture(indata, frame_count, time_info, status):
        nonlocal speaking
        chunk = indata.copy()
        chunks.append(chunk)
        if speaking_cb:
            level = float(np.sqrt(np.mean(np.square(chunk))))
            next_speaking = level > (0.012 if speaking else 0.02)
            if next_speaking != speaking:
                speaking = next_speaking
                speaking_cb(speaking)

    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="float32",
        callback=capture,
    ):
        sd.sleep(int(seconds * 1000))
    return np.concatenate(chunks).flatten()


# ---------------------------------------------------------------------------
# ASR with faster-whisper (local folder preferred)
# ---------------------------------------------------------------------------
_model = None
_model_lock = threading.Lock()


def load_model(status_cb=None) -> bool:
    global _model
    with _model_lock:
        if _model is not None:
            return True
        if not voice_model_installed():
            if status_cb:
                status_cb("Voice model is not installed.")
            return False
        try:
            if status_cb:
                status_cb("Loading speech model…")

            from faster_whisper import WhisperModel

            model = WhisperModel(
                str(MODEL_DIR),
                device="cpu",
                compute_type="int8",
            )
            _model = model
            if status_cb:
                status_cb("Speech model loaded.")
            if status_cb:
                status_cb("Model ready.")
            return True
        except Exception as e:
            if status_cb:
                status_cb(f"Model load failed: {e}")
            return False


def transcribe(audio) -> str:
    if _model is None:
        raise RuntimeError("Model not loaded")

    segments, _info = _model.transcribe(audio, language="en", vad_filter=True)
    return "".join(segment.text for segment in segments).strip()


# ---------------------------------------------------------------------------
# Download helpers
# ---------------------------------------------------------------------------
def download_model(status_cb=None) -> bool:
    try:
        from huggingface_hub import snapshot_download
        if status_cb:
            status_cb("Downloading Whisper base.en model (this may take a while)…")
        snapshot_download(
            repo_id=MODEL_ID,
            local_dir=str(MODEL_DIR),
        )
        if not voice_model_installed():
            raise RuntimeError("Downloaded files are incomplete.")
        if status_cb:
            status_cb("Model downloaded successfully.")
        return True
    except Exception as e:
        if status_cb:
            status_cb(f"Download failed: {e}")
        return False


def _beep_wav() -> bytes:
    import io
    import struct
    import wave

    sample_rate = 8000
    tone_samples = [
        int(12000 * math.sin(2 * math.pi * 880 * sample / sample_rate))
        for sample in range(sample_rate // 4)
    ]
    samples = tone_samples + [0] * (sample_rate // 4)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(sample_rate)
        sound.writeframes(b"".join(struct.pack("<h", sample) for sample in samples))
    return buffer.getvalue()


def create_timer_window(app, duration_seconds):
    import time
    from PySide6.QtCore import Qt

    class TimerWindow(QMainWindow):
        def __init__(self):
            from PySide6.QtCore import QTimer
            from PySide6.QtGui import QFont, QIcon
            from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget, QFrame

            super().__init__()
            self.app = app
            self.duration_seconds = duration_seconds
            self.deadline = None
            self.finished = False
            self.player = None
            self.audio_output = None
            self.beep_path = None
            self.closing = False
            self.notification_callback_name = None
            self._was_maximized_before_fullscreen = False

            hours, remainder = divmod(duration_seconds, 3600)
            minutes = remainder // 60
            self.setWindowTitle(f"Timer · {hours}h {minutes}m")
            if ICON_PATH.exists():
                self.setWindowIcon(QIcon(str(ICON_PATH)))
            set_dark_title_bar(self)
            self.resize(380, 220)
            self.setMinimumSize(300, 180)

            central = QWidget()
            central.setObjectName("timerRoot")
            layout = QVBoxLayout(central)
            layout.setContentsMargins(28, 26, 28, 26)
            layout.setSpacing(8)

            layout.addStretch(1)

            self.countdown_label = QLabel()
            self.countdown_label.setObjectName("timerDigits")
            self.countdown_label.setAlignment(Qt.AlignCenter)
            self.countdown_label.setFont(QFont(FONT_FAMILY, 42, QFont.Bold))
            layout.addWidget(self.countdown_label)

            layout.addStretch(1)
            self.setCentralWidget(central)

            self.setStyleSheet(f"""
                QMainWindow, QWidget#timerRoot {{
                    background-color: {BG};
                }}
                QLabel#timerCaption {{
                    color: {MUTED};
                    font-size: 11px;
                    font-weight: 700;
                    letter-spacing: 1.2px;
                }}
                QLabel#timerDigits {{
                    color: {FG};
                    font-weight: 700;
                    letter-spacing: -1px;
                }}
                QLabel#timerStatus {{
                    color: {MUTED};
                    font-size: 13px;
                }}
            """)

            self._update_countdown_font()

            self.clock = QTimer(self)
            self.clock.setInterval(200)
            self.clock.timeout.connect(self._update_countdown)
            self.deadline = time.monotonic() + duration_seconds
            self._update_countdown()
            self.clock.start()

        def resizeEvent(self, event):
            super().resizeEvent(event)
            self._update_countdown_font()

        def keyPressEvent(self, event):
            if event.key() == Qt.Key_F11 and event.modifiers() == Qt.NoModifier:
                if self.isFullScreen():
                    if self._was_maximized_before_fullscreen:
                        self.showMaximized()
                    else:
                        self.showNormal()
                else:
                    self._was_maximized_before_fullscreen = self.isMaximized()
                    self.showFullScreen()
                event.accept()
                return
            super().keyPressEvent(event)

        def _update_countdown_font(self):
            if not hasattr(self, "countdown_label"):
                return
            font = self.countdown_label.font()
            font.setPointSizeF(max(24.0, min(self.width() * 0.11, self.height() * 0.22)))
            self.countdown_label.setFont(font)

        def _update_countdown(self):
            remaining = max(
                0, math.ceil(self.deadline - time.monotonic() - 1e-6)
            )
            hours, remainder = divmod(remaining, 3600)
            minutes, seconds = divmod(remainder, 60)
            self.countdown_label.setText(
                f"{hours:02d}:{minutes:02d}:{seconds:02d}"
            )
            if remaining == 0 and not self.finished:
                self._finish()

        def _finish(self):
            self.finished = True
            self.clock.stop()
            self.countdown_label.setStyleSheet(f"color: {SUCCESS};")
            self.state_label.setText(
                "Timer complete — close this window to stop the alarm."
            )
            self.state_label.setStyleSheet(f"color: {FG}; font-weight: 600;")
            self._play_alarm()
            self.app.timer_finished(self)

        def _play_alarm(self):
            sound_path = self.app.alarm_sound_path
            if sound_path:
                if not Path(sound_path).is_file():
                    self.app.settings.set_status(
                        "The selected alarm file is missing; using default beeps."
                    )
                else:
                    try:
                        from PySide6.QtCore import QUrl
                        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

                        self.player = QMediaPlayer(self)
                        self.audio_output = QAudioOutput(self)
                        self.player.setAudioOutput(self.audio_output)
                        self.player.errorOccurred.connect(self._audio_error)
                        self.player.setSource(QUrl.fromLocalFile(sound_path))
                        self.player.setLoops(QMediaPlayer.Loops.Infinite)
                        self.player.play()
                        return
                    except (ImportError, RuntimeError) as error:
                        self.app.settings.set_status(
                            f"Could not play the selected alarm file: {error}"
                        )
            self._play_default_beeps()

        def _audio_error(self, error, error_string):
            if self.player is None or self.closing or self.beep_path is not None:
                return
            self.player.stop()
            self.app.settings.set_status(
                f"Could not play the selected alarm file: {error_string}"
            )
            self._play_default_beeps()

        def _play_default_beeps(self):
            import tempfile
            import winsound

            try:
                with tempfile.NamedTemporaryFile(
                    prefix="hk_voice_timer_", suffix=".wav", delete=False
                ) as alarm_file:
                    self.beep_path = Path(alarm_file.name)
                    alarm_file.write(_beep_wav())
                winsound.PlaySound(
                    str(self.beep_path),
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP,
                )
            except (OSError, RuntimeError) as error:
                self._remove_beep_file()
                self.app.settings.set_status(
                    f"Could not play the default alarm: {error}"
                )

        def _remove_beep_file(self):
            if self.beep_path is None:
                return
            try:
                self.beep_path.unlink(missing_ok=True)
            except OSError as error:
                self.app.settings.set_status(
                    f"Could not remove temporary alarm file: {error}"
                )
            self.beep_path = None

        def closeEvent(self, event):
            self.closing = True
            self.clock.stop()
            if self.player is not None:
                self.player.stop()
            if self.beep_path is not None:
                import winsound
                try:
                    winsound.PlaySound(None, winsound.SND_PURGE)
                except RuntimeError as error:
                    self.app.settings.set_status(
                        f"Could not stop the default alarm: {error}"
                    )
                self._remove_beep_file()
            self.app.timer_closed(self)
            event.accept()

    return TimerWindow()


def create_notification_registry():
    from winotify import Registry

    executable = sys.executable
    script_path = "" if getattr(sys, "frozen", False) else str(
        Path(__file__).resolve()
    )
    if not getattr(sys, "frozen", False):
        pythonw = Path(executable).with_name("pythonw.exe")
        if pythonw.is_file():
            executable = str(pythonw)

    return Registry(
        NOTIFICATION_PROTOCOL_ID,
        executable=f'"{executable}"',
        script_path=f'"{script_path}"' if script_path else "",
    )


def create_notification_notifier():
    from winotify import Notifier

    return Notifier(create_notification_registry())


# ---------------------------------------------------------------------------
# GUI – Settings / status window
# ---------------------------------------------------------------------------
class CreditLinkFilter(QObject):
    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.MouseButtonRelease:
            webbrowser.open("https://github.com/Hiroshi-Kelner")
            return True
        return super().eventFilter(watched, event)


class MicIndicator(QWidget):
    def __init__(self):
        super().__init__()
        self.listening = False
        self.speaking = False
        self.phase = 0.0
        self.setFixedSize(84, 84)
        self._idle_renderer = None
        self._active_renderer = None
        self._load_renderers()

        from PySide6.QtCore import QTimer

        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._tick)

    def _load_renderers(self):
        from PySide6.QtSvg import QSvgRenderer

        idle_svg = MIC_IDLE_ICON_PATH.read_text(encoding="utf-8").replace(
            "currentColor", MUTED
        )
        active_svg = MIC_ACTIVE_ICON_PATH.read_text(encoding="utf-8").replace(
            "currentColor", FG
        )
        self._idle_renderer = QSvgRenderer(idle_svg.encode("utf-8"))
        self._active_renderer = QSvgRenderer(active_svg.encode("utf-8"))

    def set_state(self, listening=False, speaking=False):
        self.listening = listening
        self.speaking = speaking
        if speaking:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self.phase = 0.0
        self.update()

    def _tick(self):
        self.phase += 0.28
        self.update()

    def paintEvent(self, event):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Soft circular background
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(PANEL_ALT))
        painter.drawEllipse(4, 4, 76, 76)

        cx, cy = 42.0, 42.0

        if self.speaking:
            # Pulsing outer ring
            pulse = 0.5 + 0.5 * math.sin(self.phase)
            radius = 28.0 + 6.0 * pulse
            pen = QPen(QColor(255, 255, 255, int(80 + 100 * pulse)))
            pen.setWidth(2)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(QRectF(cx - radius, cy - radius, radius * 2, radius * 2))

            # Soft glow
            glow = QRadialGradient(cx, cy, 36)
            glow.setColorAt(0.0, QColor(255, 255, 255, 30))
            glow.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(QRectF(cx - 36, cy - 36, 72, 72))

        renderer = self._active_renderer if self.listening or self.speaking else self._idle_renderer
        if renderer is not None:
            renderer.render(painter, QRectF(18, 18, 48, 48))


class SettingsWindow:
    def __init__(self, app: "VoiceTimerApp"):
        self.app = app
        self.root = None
        self._model_button = None
        self._status_label = None
        self._transcript_label = None
        self._mic_indicator = None
        self._listen_button = None
        self._hotkey_edit = None
        self._model_action = None
        self._alarm_sound_label = None
        self._model_label = None
        self._record_seconds = None
        self._tts_speed = None
        self._tts_volume = None
        self._tts_voice = None
        self._announce_timer = None
        self._state_badge = None

    def show(self):
        from PySide6.QtCore import QSize, Qt
        from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPalette, QPainter, QPen
        from PySide6.QtWidgets import (
            QApplication,
            QFrame,
            QCheckBox,
            QComboBox,
            QFileDialog,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QMainWindow,
            QPushButton,
            QScrollArea,
            QSpinBox,
            QStyle,
            QStyleOptionButton,
            QToolButton,
            QVBoxLayout,
            QWidget,
        )

        class TimerCheckBox(QCheckBox):
            def paintEvent(self, event):
                super().paintEvent(event)
                if not self.isChecked():
                    return
                option = QStyleOptionButton()
                self.initStyleOption(option)
                rect = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
                painter = QPainter(self)
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(QPen(Qt.black, 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawLine(rect.left() + 4, rect.center().y(), rect.left() + 7, rect.bottom() - 4)
                painter.drawLine(rect.left() + 7, rect.bottom() - 4, rect.right() - 3, rect.top() + 4)

        if self.root is not None:
            self.root.show()
            self.root.raise_()
            self.root.activateWindow()
            self._refresh_model_status()
            return

        if FONT_PATH.exists():
            font_id = QFontDatabase.addApplicationFont(str(FONT_PATH))
            if font_id >= 0:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    globals()["FONT_FAMILY"] = families[0]

        app = QApplication.instance()
        palette = app.palette()
        palette.setColor(QPalette.Window, QColor(BG))
        palette.setColor(QPalette.WindowText, QColor(FG))
        palette.setColor(QPalette.Base, QColor(PANEL_ALT))
        palette.setColor(QPalette.AlternateBase, QColor(PANEL))
        palette.setColor(QPalette.Text, QColor(FG))
        palette.setColor(QPalette.Button, QColor(PANEL_ALT))
        palette.setColor(QPalette.ButtonText, QColor(FG))
        palette.setColor(QPalette.Highlight, QColor(ACCENT))
        palette.setColor(QPalette.HighlightedText, QColor(BG))
        app.setPalette(palette)
        app.setFont(QFont(FONT_FAMILY, 12))

        self.root = QMainWindow()
        self.root.setWindowTitle(APP_NAME)
        if ICON_PATH.exists():
            self.root.setWindowIcon(QIcon(str(ICON_PATH)))
        self.root.resize(520, 620) ### Window Size
        self.root.setMinimumSize(440, 480)
        set_dark_title_bar(self.root)

        central = QWidget()
        central.setObjectName("central")
        layout = QVBoxLayout(central)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(14)
        # Scroll on short screens instead of squeezing the cards over the button
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(central)
        self.root.setCentralWidget(scroll)

        # ── Header ────────────────────────────────────────────────────────
        title_row = QHBoxLayout()
        title_row.setSpacing(12)
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        title_row.addWidget(title)
        title_row.addStretch()
        layout.addLayout(title_row)

        self._listen_button = QToolButton()
        self._listen_button.setText("Listen")
        self._listen_button.setObjectName("primaryButton")
        self._listen_button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self._listen_button.setIcon(QIcon(str(MIC_IDLE_ICON_PATH)))
        self._listen_button.setIconSize(QSize(16, 16))
        self._listen_button.setCursor(Qt.PointingHandCursor)
        self._listen_button.clicked.connect(lambda: self.app._on_listen())
        title_row.addWidget(self._listen_button)

        # ── Shortcut card ─────────────────────────────────────────────────
        shortcut = QFrame()
        shortcut.setObjectName("panel")
        shortcut_layout = QVBoxLayout(shortcut)
        shortcut_layout.setContentsMargins(16, 14, 16, 14)
        shortcut_layout.setSpacing(10)

        shortcut_label = QLabel("GENERAL SETTINGS")
        shortcut_label.setObjectName("sectionLabel")
        shortcut_layout.addWidget(shortcut_label)

        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        self._hotkey_edit = QLineEdit(self.app.hotkey)
        self._hotkey_edit.setObjectName("hotkey")
        self._hotkey_edit.setMinimumHeight(36)
        key_row.addWidget(self._hotkey_edit, 1)
        capture = QPushButton("Capture")
        capture.setObjectName("secondaryButton")
        capture.setCursor(Qt.PointingHandCursor)
        capture.clicked.connect(self._begin_hotkey_capture)
        key_row.addWidget(capture)
        save = QPushButton("Save")
        save.setObjectName("accentButton")
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save_hotkey)
        key_row.addWidget(save)
        shortcut_layout.addLayout(key_row)

        record_row = QHBoxLayout()
        record_label = QLabel("Recording duration")
        record_label.setObjectName("rowLabel")
        record_row.addWidget(record_label, 1)
        self._record_seconds = QSpinBox()
        self._record_seconds.setRange(1, 60)
        self._record_seconds.setValue(self.app.record_seconds)
        self._record_seconds.setSuffix(" s")
        self._record_seconds.setMinimumHeight(32)
        self._record_seconds.valueChanged.connect(self.app.set_record_seconds)
        record_row.addWidget(self._record_seconds)
        shortcut_layout.addLayout(record_row)

        tts_speed_row = QHBoxLayout()
        tts_speed_label = QLabel("Speech speed")
        tts_speed_label.setObjectName("rowLabel")
        tts_speed_row.addWidget(tts_speed_label, 1)
        self._tts_speed = QSpinBox()
        self._tts_speed.setRange(MIN_TTS_SPEED, MAX_TTS_SPEED)
        self._tts_speed.setValue(self.app.tts_speed)
        self._tts_speed.setSuffix(" %")
        self._tts_speed.setMinimumHeight(32)
        self._tts_speed.valueChanged.connect(self.app.set_tts_speed)
        tts_speed_row.addWidget(self._tts_speed)
        shortcut_layout.addLayout(tts_speed_row)

        tts_volume_row = QHBoxLayout()
        tts_volume_label = QLabel("Speech volume")
        tts_volume_label.setObjectName("rowLabel")
        tts_volume_row.addWidget(tts_volume_label, 1)
        self._tts_volume = QSpinBox()
        self._tts_volume.setRange(0, 100)
        self._tts_volume.setValue(self.app.tts_volume)
        self._tts_volume.setSuffix(" %")
        self._tts_volume.setMinimumHeight(32)
        self._tts_volume.valueChanged.connect(self.app.set_tts_volume)
        tts_volume_row.addWidget(self._tts_volume)
        shortcut_layout.addLayout(tts_volume_row)

        tts_voice_row = QHBoxLayout()
        tts_voice_label = QLabel("Voice")
        tts_voice_label.setObjectName("rowLabel")
        tts_voice_row.addWidget(tts_voice_label, 1)
        self._tts_voice = QComboBox()
        self._tts_voice.addItem("Female", "female")
        self._tts_voice.addItem("Male", "male")
        self._tts_voice.setCurrentIndex(self._tts_voice.findData(self.app.tts_voice))
        self._tts_voice.setMinimumHeight(32)
        self._tts_voice.currentIndexChanged.connect(
            lambda: self.app.set_tts_voice(self._tts_voice.currentData())
        )
        tts_voice_row.addWidget(self._tts_voice)
        shortcut_layout.addLayout(tts_voice_row)

        self._announce_timer = TimerCheckBox("Speak with timer confirmation")
        self._announce_timer.setChecked(self.app.announce_timer)
        self._announce_timer.toggled.connect(self.app.set_announce_timer)
        shortcut_layout.addWidget(self._announce_timer)
        layout.addWidget(shortcut)

        # ── Setup card ────────────────────────────────────────────────────
        setup = QFrame()
        setup.setObjectName("panel")
        setup_layout = QVBoxLayout(setup)
        setup_layout.setContentsMargins(16, 14, 16, 14)
        setup_layout.setSpacing(10)

        setup_label = QLabel("SETUP")
        setup_label.setObjectName("sectionLabel")
        setup_layout.addWidget(setup_label)

        model_row = QHBoxLayout()
        model_text = QVBoxLayout()
        model_text.setSpacing(2)
        model_title = QLabel("Voice model")
        model_title.setObjectName("rowTitle")
        model_text.addWidget(model_title)
        self._model_label = QLabel()
        self._model_label.setObjectName("muted")
        model_text.addWidget(self._model_label)
        model_row.addLayout(model_text, 1)
        self._model_button = QPushButton("Install")
        self._model_button.setObjectName("secondaryButton")
        self._model_button.setCursor(Qt.PointingHandCursor)
        self._model_button.clicked.connect(
            lambda: self._model_action() if self._model_action else None
        )
        model_row.addWidget(self._model_button)
        setup_layout.addLayout(model_row)

        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setObjectName("separator")
        setup_layout.addWidget(separator)

        alarm_row = QHBoxLayout()
        alarm_text = QVBoxLayout()
        alarm_text.setSpacing(2)
        alarm_title = QLabel("Alarm sound")
        alarm_title.setObjectName("rowTitle")
        alarm_text.addWidget(alarm_title)
        self._alarm_sound_label = QLabel()
        self._alarm_sound_label.setObjectName("muted")
        alarm_text.addWidget(self._alarm_sound_label)
        alarm_row.addLayout(alarm_text, 1)
        choose_alarm = QPushButton("Choose")
        choose_alarm.setObjectName("secondaryButton")
        choose_alarm.setCursor(Qt.PointingHandCursor)
        choose_alarm.clicked.connect(self._choose_alarm_sound)
        alarm_row.addWidget(choose_alarm)
        default_alarm = QPushButton("Default")
        default_alarm.setObjectName("secondaryButton")
        default_alarm.setCursor(Qt.PointingHandCursor)
        default_alarm.clicked.connect(self._reset_alarm_sound)
        alarm_row.addWidget(default_alarm)
        setup_layout.addLayout(alarm_row)
        layout.addWidget(setup)
        self._refresh_alarm_sound()

        # ── Transcript card ───────────────────────────────────────────────
        transcript = QFrame()
        transcript.setObjectName("transcript")
        transcript_layout = QHBoxLayout(transcript)
        transcript_layout.setContentsMargins(16, 14, 16, 14)
        transcript_layout.setSpacing(12)
        transcript_text = QVBoxLayout()
        transcript_text.setSpacing(4)
        transcript_label = QLabel("LAST TRANSCRIPT")
        transcript_label.setObjectName("sectionLabel")
        transcript_text.addWidget(transcript_label)
        self._transcript_label = QLabel(self.app.transcript or "—")
        self._transcript_label.setObjectName("transcriptText")
        self._transcript_label.setWordWrap(True)
        transcript_text.addWidget(self._transcript_label)
        transcript_layout.addLayout(transcript_text, 1)
        test = QPushButton("Test")
        test.setObjectName("secondaryButton")
        test.setCursor(Qt.PointingHandCursor)
        test.clicked.connect(self._test_listen)
        transcript_layout.addWidget(test)
        layout.addWidget(transcript)

        layout.addStretch()

        credit = QLabel("App by Hiroshi Kelner")
        credit.setObjectName("credit")
        credit.setAlignment(Qt.AlignCenter)
        credit.setCursor(Qt.PointingHandCursor)
        self._credit_filter = CreditLinkFilter(credit)
        credit.installEventFilter(self._credit_filter)
        layout.addWidget(credit)

        self._apply_styles()
        self.root.closeEvent = lambda event: (event.ignore(), self.root.hide())
        self._refresh_model_status()
        self._set_listening(self.app.listening)
        self._set_speaking(self.app.speaking)
        self.root.show()
        return

    def _apply_styles(self):
        self.root.setStyleSheet(f"""
            QMainWindow, QWidget#central {{
                background-color: {BG};
            }}
            QLabel {{
                color: {FG};
                background: transparent;
            }}
            QLabel#appTitle {{
                font-size: 22px;
                font-weight: 700;
                letter-spacing: -0.3px;
            }}
            QLabel#stateBadge {{
                color: {MUTED};
                background-color: {PANEL};
                border: 1px solid {LINE};
                border-radius: 11px;
                padding: 5px 12px;
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 0.8px;
            }}
            QLabel#sectionLabel {{
                color: {MUTED};
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 1px;
            }}
            QLabel#statusText {{
                font-size: 15px;
                font-weight: 600;
                line-height: 1.3;
            }}
            QLabel#rowTitle {{
                font-size: 13px;
                font-weight: 600;
            }}
            QLabel#rowLabel {{
                font-size: 13px;
                color: {FG};
            }}
            QLabel#muted {{
                color: {MUTED};
                font-size: 12px;
            }}
            QLabel#hint {{
                color: {MUTED};
                font-size: 12px;
                padding: 2px 0 4px 0;
            }}
            QLabel#transcriptText {{
                color: {FG};
                font-size: 13px;
            }}
            QLabel#credit {{
                color: {MUTED};
                font-size: 11px;
                text-decoration: underline;
                padding-top: 4px;
            }}
            QFrame#console {{
                background-color: {PANEL};
                border: 1px solid {LINE};
                border-radius: 14px;
            }}
            QFrame#panel {{
                background-color: {PANEL};
                border: 1px solid {LINE};
                border-radius: 14px;
            }}
            QFrame#transcript {{
                background-color: {PANEL};
                border: 1px solid {LINE};
                border-radius: 14px;
            }}
            QFrame#separator {{
                background-color: {LINE};
                border: none;
                max-height: 1px;
                margin: 4px 0;
            }}
            QLineEdit#hotkey {{
                background-color: {PANEL_ALT};
                color: {FG};
                border: 1px solid {LINE};
                border-radius: 9px;
                padding: 8px 12px;
                font-size: 13px;
                selection-background-color: {ACCENT};
                selection-color: {BG};
            }}
            QLineEdit#hotkey:focus {{
                border: 1px solid {ACCENT};
            }}
            QSpinBox {{
                background-color: {PANEL_ALT};
                color: {FG};
                border: 1px solid {LINE};
                border-radius: 8px;
                padding: 4px 8px;
                min-width: 70px;
            }}
            QSpinBox::up-button, QSpinBox::down-button {{
                width: 0px;
                border: none;
            }}
            QSpinBox:focus {{
                border: 1px solid {ACCENT};
            }}
            QCheckBox {{
                color: {FG};
                spacing: 8px;
                font-size: 13px;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 4px;
                border: 1px solid {LINE};
                background: {PANEL_ALT};
            }}
            QCheckBox::indicator:checked {{
                background-color: {ACCENT};
                border-color: {ACCENT};
            }}
            QPushButton {{
                color: {FG};
                background-color: {PANEL_ALT};
                border: 1px solid {LINE};
                border-radius: 9px;
                padding: 8px 14px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                background-color: {PANEL_HOVER};
                border-color: #555555;
            }}
            QPushButton:pressed {{
                background-color: {LINE};
            }}
            QPushButton:disabled {{
                color: {MUTED};
                background-color: {PANEL};
            }}
            QToolButton#primaryButton {{
                color: {BG};
                background-color: {ACCENT};
                border: none;
                font-size: 12px;
                font-weight: 600;
                border-radius: 9px;
                padding: 8px 14px;
            }}
            QToolButton#primaryButton:hover {{
                background-color: {ACCENT_SOFT};
            }}
            QToolButton#primaryButton:disabled {{
                color: {MUTED};
                background-color: {PANEL_ALT};
            }}
            QPushButton#accentButton {{
                color: {BG};
                background-color: {ACCENT};
                border: none;
            }}
            QPushButton#accentButton:hover {{
                background-color: {ACCENT_SOFT};
            }}
            QPushButton#secondaryButton {{
                background-color: {PANEL_ALT};
                color: {FG};
            }}
            QScrollBar:vertical {{ background: {BG}; width: 8px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 4px; min-height: 30px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: {BG}; }}
            *:focus {{
                outline: none;
            }}
        """)

    def _refresh_model_status(self):
        if self._model_label is None or self.root is None:
            return
        installed = voice_model_installed()
        loaded = _model is not None
        self._model_label.setText(
            "Voice model ready" if loaded else
            "Voice model installed" if installed else
            "Voice model not installed"
        )
        action = self._load_voice_model if installed else self._install_voice_model
        label = "Load" if installed else "Install"
        self._model_action = action
        self._model_button.setEnabled(True)
        self._model_button.setText(label)
        self._model_button.setVisible(not loaded)

    def set_status(self, msg: str):
        self.app.status = msg
        self.app.post_ui(self._set_status, msg)

    def _set_status(self, msg: str):
        if self.root is not None and self._status_label is not None:
            self._status_label.setText(msg)

    def set_transcript(self, text: str):
        self.app.transcript = text or "—"
        self.app.post_ui(self._set_transcript, self.app.transcript)

    def _set_transcript(self, text: str):
        if self.root is not None and self._transcript_label is not None:
            self._transcript_label.setText(text)

    def set_listening(self, listening: bool):
        self.app.listening = listening
        self.app.post_ui(self._set_listening, listening)

    def _set_listening(self, listening: bool):
        from PySide6.QtGui import QIcon

        if self.root is None:
            return
        self._listen_button.setIcon(QIcon(str(MIC_ACTIVE_ICON_PATH if listening else MIC_IDLE_ICON_PATH)))
        self._listen_button.setEnabled(not listening)
        self._listen_button.setText("Listening…" if listening else "Listen")

    def set_speaking(self, speaking: bool):
        self.app.speaking = speaking
        self.app.post_ui(self._set_speaking, speaking)

    def _set_speaking(self, speaking: bool):
        pass

    def _install_voice_model(self):
        self._model_button.setEnabled(False)
        self._model_button.setText("Installing…")
        self._model_label.setText("Downloading voice model…")

        def work():
            if download_model(self.set_status):
                if load_model(self.set_status):
                    self.app.post_ui(self._refresh_model_status)
                else:
                    self.app.post_ui(
                        self._set_model_error,
                        "Voice model downloaded, but could not be loaded.",
                    )
            else:
                self.app.post_ui(self._refresh_model_status)

        threading.Thread(target=work, daemon=True).start()

    def _set_model_error(self, message: str):
        if self.root is None:
            return
        self._refresh_model_status()
        self._model_label.setText(message)

    def _alarm_sound_text(self):
        path = self.app.alarm_sound_path
        return Path(path).name if path else "Repeating default beeps"

    def _refresh_alarm_sound(self):
        text = self._alarm_sound_text()
        if self._alarm_sound_label is not None:
            self._alarm_sound_label.setText(text)

    def _choose_alarm_sound(self):
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(
            self.root,
            "Choose alarm sound",
            "",
            "Audio files (*.wav *.mp3 *.ogg *.flac *.m4a *.aac);;All files (*)",
        )
        if not path:
            return
        try:
            self.app.set_alarm_sound(path)
            self._refresh_alarm_sound()
            self.set_status(f"Alarm sound set to {Path(path).name}")
        except OSError as error:
            self.set_status(f"Could not save alarm sound: {error}")

    def _reset_alarm_sound(self):
        try:
            self.app.set_alarm_sound(None)
            self._refresh_alarm_sound()
            self.set_status("Using repeating default beeps")
        except OSError as error:
            self.set_status(f"Could not save alarm sound: {error}")

    def _load_voice_model(self):
        self._model_button.setEnabled(False)
        self._model_button.setText("Loading…")

        def work():
            load_model(self.set_status)
            self.app.post_ui(self._refresh_model_status)
        threading.Thread(target=work, daemon=True).start()

    def _test_listen(self):
        self.app.listen_and_act(test_mode=True)

    def _save_hotkey(self):
        try:
            self.app.set_hotkey(self._hotkey_edit.text().strip())
            self.set_status(f"Shortcut set to {self.app.hotkey}")
        except Exception as e:
            self.set_status(f"Invalid shortcut: {e}")

    def _begin_hotkey_capture(self):
        from PySide6.QtCore import QEvent, QObject, Qt
        from PySide6.QtGui import QKeySequence
        from PySide6.QtWidgets import QApplication

        self._hotkey_edit.setText("Press shortcut…")
        self._capturing_hotkey = True

        class HotkeyCaptureFilter(QObject):
            def __init__(inner, owner):
                super().__init__(owner.root)
                inner.owner = owner

            def eventFilter(inner, watched, event):
                if event.type() != QEvent.KeyPress:
                    return False
                key = event.key()
                if key in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
                    return True
                modifiers = []
                if event.modifiers() & Qt.ControlModifier:
                    modifiers.append("ctrl")
                if event.modifiers() & Qt.AltModifier:
                    modifiers.append("alt")
                if event.modifiers() & Qt.ShiftModifier:
                    modifiers.append("shift")
                key_text = QKeySequence(key).toString().lower()
                if key_text:
                    inner.owner._hotkey_edit.setText("+".join(modifiers + [key_text]))
                    QApplication.instance().removeEventFilter(inner)
                    inner.owner._capturing_hotkey = False
                    return True
                return False

        self._hotkey_filter = HotkeyCaptureFilter(self)
        QApplication.instance().installEventFilter(self._hotkey_filter)


# ---------------------------------------------------------------------------
# Main application
# ---------------------------------------------------------------------------
class VoiceTimerApp:
    def __init__(self):
        self.listening = False
        self.speaking = False
        self.icon = None
        self._tk_root = None
        self._qt_app = None
        self._notifier = None
        self._notification_error = None
        self._ui_dispatcher = UiDispatcher()
        self.timer_windows = []
        self._ui_queue = queue.Queue()
        self.status = "Ready"
        self.transcript = "—"
        self._listen_lock = threading.Lock()
        self.hotkey = DEFAULT_HOTKEY
        self._hotkey_handle = None
        self.record_seconds = DEFAULT_RECORD_SECONDS
        self.tts_speed = DEFAULT_TTS_SPEED
        self.tts_volume = 100
        self.tts_voice = "female"
        try:
            saved_settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if not isinstance(saved_settings, dict):
                saved_settings = {}
        except (OSError, ValueError):
            saved_settings = {}
        self.hotkey = saved_settings.get("hotkey", DEFAULT_HOTKEY)
        try:
            self.record_seconds = max(1, min(60, int(saved_settings.get("record_seconds", DEFAULT_RECORD_SECONDS))))
        except (TypeError, ValueError):
            self.record_seconds = DEFAULT_RECORD_SECONDS
        try:
            self.tts_speed = max(
                MIN_TTS_SPEED,
                min(MAX_TTS_SPEED, int(saved_settings.get("tts_speed", DEFAULT_TTS_SPEED))),
            )
        except (TypeError, ValueError):
            self.tts_speed = DEFAULT_TTS_SPEED
        try:
            self.tts_volume = max(0, min(100, int(saved_settings.get("tts_volume", 100))))
        except (TypeError, ValueError):
            self.tts_volume = 100
        self.tts_voice = saved_settings.get("tts_voice", "female")
        if self.tts_voice not in ("female", "male"):
            self.tts_voice = "female"
        self.alarm_sound_path = saved_settings.get("alarm_sound")
        self.announce_timer = bool(saved_settings.get("announce_timer", True))
        if not isinstance(self.alarm_sound_path, str):
            self.alarm_sound_path = None
        self.settings = SettingsWindow(self)

    def post_ui(self, callback, *args):
        self._ui_queue.put((callback, args))

    def _poll_ui_queue(self):
        try:
            while True:
                try:
                    callback, args = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                callback(*args)
            if self._notifier is not None:
                self._notifier.update()
        finally:
            if self._qt_app is not None:
                from PySide6.QtCore import QTimer
                QTimer.singleShot(40, self._poll_ui_queue)

    # ---- tray icon image ----
    def _create_icon_image(self):
        from PIL import Image

        return Image.open(ICON_PATH).convert("RGBA")

    def run(self):
        import pystray
        from pystray import MenuItem as item
        from PySide6.QtCore import QTimer

        if self._notification_error is not None:
            self.settings.set_status(
                f"Timer notifications unavailable: {self._notification_error}"
            )

        QTimer.singleShot(40, self._poll_ui_queue)

        image = self._create_icon_image()
        menu = pystray.Menu(
            item(
                "Tray icon action",
                self._on_tray_click,
                default=True,
                visible=False,
            ),
            item("Open Settings", self._on_settings),
            item("Quit", self._on_quit),
        )
        self.icon = pystray.Icon("hks_voice_timer", image, APP_NAME, menu)
        if voice_model_installed():
            load_model(self.settings.set_status)
        self.icon.run_detached()
        self._register_hotkey()

    def set_hotkey(self, hotkey: str):
        if not hotkey:
            raise ValueError("enter a key combination")
        combo = parse_shortcut(hotkey)
        if self._hotkey_handle is None or self._hotkey_handle.combo != combo:
            new_handle = GlobalHotkey(combo, self._on_hotkey)
            if self._hotkey_handle is not None:
                self._hotkey_handle.stop()
            self._hotkey_handle = new_handle
        self.hotkey = hotkey
        self._save_settings()

    def _on_hotkey(self):
        import winsound

        if not self.listening:
            winsound.MessageBeep()  # audible proof that the shortcut fired
            self._on_listen()

    def _save_settings(self):
        try:
            saved_settings = json.loads(
                SETTINGS_PATH.read_text(encoding="utf-8")
            )
            if not isinstance(saved_settings, dict):
                saved_settings = {}
        except (OSError, ValueError):
            saved_settings = {}
        saved_settings["hotkey"] = self.hotkey
        saved_settings["alarm_sound"] = self.alarm_sound_path
        saved_settings["record_seconds"] = self.record_seconds
        saved_settings["announce_timer"] = self.announce_timer
        saved_settings["tts_speed"] = self.tts_speed
        saved_settings["tts_volume"] = self.tts_volume
        saved_settings["tts_voice"] = self.tts_voice
        SETTINGS_PATH.write_text(
            json.dumps(saved_settings, indent=2), encoding="utf-8"
        )

    def set_record_seconds(self, seconds: int):
        self.record_seconds = max(1, min(60, int(seconds)))
        try:
            self._save_settings()
        except Exception as e:
            self.settings.set_status(f"Could not save recording duration: {e}")

    def set_tts_speed(self, speed_percent: int):
        self.tts_speed = max(MIN_TTS_SPEED, min(MAX_TTS_SPEED, int(speed_percent)))
        try:
            self._save_settings()
        except Exception as e:
            self.settings.set_status(f"Could not save speech speed: {e}")

    def set_tts_volume(self, volume_percent: int):
        self.tts_volume = max(0, min(100, int(volume_percent)))
        try:
            self._save_settings()
        except Exception as e:
            self.settings.set_status(f"Could not save speech volume: {e}")

    def set_tts_voice(self, voice: str):
        if voice not in ("female", "male"):
            return
        self.tts_voice = voice
        try:
            self._save_settings()
        except Exception as e:
            self.settings.set_status(f"Could not save voice: {e}")

    def set_alarm_sound(self, path):
        previous_path = self.alarm_sound_path
        self.alarm_sound_path = str(Path(path).resolve()) if path else None
        try:
            self._save_settings()
        except OSError:
            self.alarm_sound_path = previous_path
            raise

    def start_timer(self, duration_seconds):
        timer_window = create_timer_window(self, duration_seconds)
        self.timer_windows.append(timer_window)
        timer_window.show()
        if self.announce_timer:
            def speak_confirmation():
                import pyttsx3
                engine = pyttsx3.init()
                default_rate = engine.getProperty("rate")
                engine.setProperty(
                    "rate", round(default_rate * self.tts_speed / 100)
                )
                engine.setProperty("volume", self.tts_volume / 100)
                voices = engine.getProperty("voices") or []
                for voice in voices:
                    gender = str(getattr(voice, "gender", "") or "").lower()
                    details = f"{getattr(voice, 'name', '')} {getattr(voice, 'id', '')}".lower()
                    if self.tts_voice in gender or self.tts_voice in details:
                        engine.setProperty("voice", voice.id)
                        break
                engine.say(format_timer_confirmation(duration_seconds))
                engine.runAndWait()
                engine.stop()
            threading.Thread(target=speak_confirmation, daemon=True).start()

    def set_announce_timer(self, enabled):
        self.announce_timer = bool(enabled)
        self._save_settings()

    def timer_finished(self, timer_window):
        if self._notifier is None:
            self.settings.set_status(
                "Timer finished, but its notification could not be sent."
            )
            return

        def close_timer():
            timer_window.close()

        close_timer.__name__ = f"close_timer_{id(timer_window)}"
        try:
            self._notifier.register_callback(
                close_timer, run_in_main_thread=True
            )
            timer_window.notification_callback_name = close_timer.__name__
            notification = self._notifier.create_notification(
                title="Timer is done",
                msg="Your countdown timer has finished.",
                duration="long",
            )
            notification.add_actions("Close timer", close_timer)
            notification.show()
        except Exception as error:
            self.settings.set_status(f"Could not send timer notification: {error}")

    def timer_closed(self, timer_window):
        if timer_window in self.timer_windows:
            self.timer_windows.remove(timer_window)
        if self._notifier and timer_window.notification_callback_name:
            self._notifier.callbacks.pop(
                timer_window.notification_callback_name, None
            )

    def _register_hotkey(self):
        try:
            self.set_hotkey(self.hotkey)
        except Exception as e:
            self.settings.show()
            self.settings.set_status(f"Shortcut unavailable: {e}")

    def _on_listen(self, icon=None, item=None):
        if self.listening:
            return
        threading.Thread(target=self.listen_and_act, daemon=True).start()

    def _on_settings(self, icon=None, item=None):
        self._ui_dispatcher.requested.emit(self.settings.show, ())

    def _on_tray_click(self, icon=None, item=None):
        self._on_listen()

    def _on_quit(self, icon=None, item=None):
        if self._hotkey_handle is not None:
            self._hotkey_handle.stop()
        if self.icon:
            self.icon.stop()
        self.post_ui(self._quit_ui)

    def _quit_ui(self):
        for timer_window in self.timer_windows[:]:
            timer_window.close()
        if self.settings.root is not None:
            self.settings.root.close()
        if self._qt_app is not None:
            self._qt_app.quit()

    def listen_and_act(self, test_mode: bool = False):
        with self._listen_lock:
            if self.listening:
                return
            self.listening = True
        self.settings.set_listening(True)
        try:
            self.settings.set_status("Listening… speak now")
            if self.icon:
                self.icon.title = f"{APP_NAME} – Listening…"

            if _model is None and not voice_model_installed():
                self.settings.set_status(
                    "Voice model is not installed. Open the app to install it."
                )
                return

            audio = record_audio(
                self.record_seconds,
                speaking_cb=self.settings.set_speaking,
            )

            self.settings.set_status("Transcribing…")
            if self.icon:
                self.icon.title = f"{APP_NAME} – Transcribing…"

            if not load_model(self.settings.set_status):
                self.settings.set_status("Cannot transcribe – model missing.")
                return

            text = transcribe(audio)
            self.settings.set_transcript(text)
            self.settings.set_status(f"Heard: {text}")

            duration = parse_spoken_duration(text)
            if duration is None:
                self.settings.set_status(
                    "Could not understand a duration. Try again."
                )
                return

            hours, remainder = divmod(duration, 3600)
            minutes, seconds = divmod(remainder, 60)
            self.settings.set_status(
                f"Starting timer for {hours} hours, {minutes} minutes"
                + (f", {seconds} seconds" if seconds else "")
            )
            if not test_mode:
                self.post_ui(self.start_timer, duration)
            else:
                self.settings.set_status(
                    "[Test] Would open the countdown timer window."
                )

        except Exception as e:
            self.settings.set_status(f"Error: {e}")
        finally:
            with self._listen_lock:
                self.listening = False
            self.settings.set_listening(False)
            self.settings.set_speaking(False)
            if self.icon:
                self.icon.title = APP_NAME


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main():
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPalette
    from PySide6.QtWidgets import (
        QApplication,
        QLabel,
        QProgressBar,
        QVBoxLayout,
        QWidget,
    )

    qt_app = QApplication.instance() or QApplication(sys.argv)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setQuitOnLastWindowClosed(False)

    notifier = None
    notification_error = None
    try:
        notifier = create_notification_notifier()
        protocol_prefix = f"{notifier.app_id}:".casefold()
        if any(protocol_prefix in argument.casefold() for argument in sys.argv[1:]):
            return
        notifier.start()
    except Exception as error:
        notifier = None
        notification_error = error

    if FONT_PATH.exists():
        font_id = QFontDatabase.addApplicationFont(str(FONT_PATH))
        if font_id >= 0:
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                globals()["FONT_FAMILY"] = families[0]
    qt_app.setFont(QFont(FONT_FAMILY, 10))

    palette = qt_app.palette()
    palette.setColor(QPalette.Window, QColor(BG))
    palette.setColor(QPalette.WindowText, QColor(FG))
    palette.setColor(QPalette.Base, QColor(PANEL_ALT))
    palette.setColor(QPalette.AlternateBase, QColor(PANEL))
    palette.setColor(QPalette.Text, QColor(FG))
    palette.setColor(QPalette.Button, QColor(PANEL_ALT))
    palette.setColor(QPalette.ButtonText, QColor(FG))
    palette.setColor(QPalette.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.HighlightedText, QColor(BG))
    qt_app.setPalette(palette)

    status_queue = queue.Queue()
    splash = QWidget()
    splash.setWindowTitle(APP_NAME)
    splash.setWindowFlag(Qt.MSWindowsFixedSizeDialogHint)
    splash.setFixedSize(400, 160)
    if ICON_PATH.exists():
        splash.setWindowIcon(QIcon(str(ICON_PATH)))
    set_dark_title_bar(splash)

    layout = QVBoxLayout(splash)
    layout.setContentsMargins(28, 24, 28, 24)
    layout.setSpacing(12)
    title = QLabel(APP_NAME)
    title.setObjectName("appTitle")
    layout.addWidget(title)
    status = QLabel("Starting…")
    status.setObjectName("statusText")
    status.setWordWrap(True)
    layout.addWidget(status)
    progress = QProgressBar()
    progress.setRange(0, 0)
    progress.setTextVisible(False)
    progress.setFixedHeight(5)
    layout.addWidget(progress)
    splash.setStyleSheet(f"""
        QWidget {{
            background-color: {BG};
        }}
        QLabel {{
            color: {FG};
            background: transparent;
        }}
        QLabel#appTitle {{
            font-size: 16px;
            font-weight: 700;
        }}
        QLabel#statusText {{
            color: {MUTED};
            font-size: 12px;
        }}
        QProgressBar {{
            background: {PANEL};
            border: none;
            border-radius: 2px;
        }}
        QProgressBar::chunk {{
            background: {SUCCESS};
            border-radius: 2px;
        }}
    """)
    splash.show()

    def report(message):
        status_queue.put(message)

    def load_startup_model():
        if voice_model_installed():
            load_model(report)
        status_queue.put(None)

    threading.Thread(target=load_startup_model, daemon=True).start()

    application = {"app": None}

    def poll_status():
        finished = False
        while True:
            try:
                message = status_queue.get_nowait()
            except queue.Empty:
                break
            if message is None:
                finished = True
            else:
                status.setText(message)
        if finished:
            splash.close()
            from winotify import Notification
            Notification(
                app_id=APP_NAME,
                title="Done!",
                msg="HK's Voice Timer is ready to use.",
                duration="short",
            ).show()
            app = VoiceTimerApp()
            app._qt_app = qt_app
            app._notifier = notifier
            app._notification_error = notification_error
            application["app"] = app
            app.run()
        else:
            QTimer.singleShot(80, poll_status)

    QTimer.singleShot(80, poll_status)
    qt_app.exec()


if __name__ == "__main__":
    main()
