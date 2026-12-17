"""Push-to-talk: record from the microphone and turn speech into text with a local Whisper model.

Audio never leaves the PC. The speech model (~150 MB for "base") downloads once, on first use.

Try it:  python voice.py            (records 5 seconds, prints what it heard)
         python voice.py clip.wav   (transcribes a file)
"""
import threading
import time

import numpy as np
import sounddevice as sd

import config

RATE = 16000  # Whisper works at 16 kHz mono

# Whisper spells unfamiliar words by sound ("Notepad" -> "north pad"). A short example of the
# kind of thing people say helps it pick the right words. Add your own with SILL_VOICE_HINT.
HINT = ("Open Notepad and type hello. Open Chrome, File Explorer, Paint, Calculator, Settings, "
        "Word, Excel, VS Code, Terminal. Click the Start button. Close the window. "
        "Go to TradingView, YouTube, Google News, Gmail, GitHub, Google, Amazon, Wikipedia, LinkedIn, ChatGPT. "
        "Open Downloads, Documents, Bluetooth settings, Wi-Fi. Nifty chart. "
        + config.VOICE_HINT).strip()

_model = None
_model_lock = threading.Lock()


def load_model():
    """Load (and on first run, download) the speech model. Safe to call from any thread."""
    global _model
    with _model_lock:
        if _model is None:
            from faster_whisper import WhisperModel  # slow import, so only when needed
            _model = WhisperModel(config.VOICE_MODEL, device="cpu", compute_type="int8")
    return _model


def load_wav(path: str) -> np.ndarray:
    """Read a .wav file as 16 kHz mono float32 (avoids faster-whisper's file decoder)."""
    import wave
    with wave.open(path, "rb") as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("only 16-bit .wav files are supported")
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != RATE:
        n = int(len(audio) * RATE / rate)
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio)
    return audio.astype(np.float32)


def transcribe(audio) -> str:
    """audio: a float32 numpy array at 16 kHz, or a path to a .wav file."""
    if isinstance(audio, str):
        audio = load_wav(audio)
    segments, _info = load_model().transcribe(
        audio,
        language=config.VOICE_LANGUAGE or None,  # None = detect the language
        beam_size=1,           # fastest; plenty for short commands
        vad_filter=True,       # skip silence at the start and end
        condition_on_previous_text=False,
        initial_prompt=HINT,   # nudges it towards words commands actually use
    )
    return " ".join(s.text.strip() for s in segments).strip()


class Recorder:
    """Start, then stop: returns what the microphone heard in between."""

    def __init__(self):
        self._chunks: list[np.ndarray] = []
        self._stream = None
        self.started_at = 0.0

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def start(self):
        self._chunks = []
        self._stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                      callback=lambda data, frames, t, status: self._chunks.append(data.copy()))
        self._stream.start()
        self.started_at = time.monotonic()

    def stop(self) -> np.ndarray:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        if not self._chunks:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._chunks)[:, 0]


def is_silent(audio: np.ndarray) -> bool:
    """True when nothing worth transcribing was picked up (a quiet room peaks around 0.002)."""
    return audio.size < RATE * 0.3 or float(np.abs(audio).max()) < 0.005


def is_blocked(audio: np.ndarray) -> bool:
    """Exact digital silence usually means Windows is blocking the microphone, or it's muted."""
    return audio.size > 0 and float(np.abs(audio).max()) == 0.0


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        t = time.monotonic()
        print(repr(transcribe(sys.argv[1])), f"({time.monotonic() - t:.1f}s)")
    else:
        print("Loading speech model...")
        load_model()
        r = Recorder()
        print("Speak now (5 seconds)...")
        r.start()
        time.sleep(5)
        audio = r.stop()
        if is_blocked(audio):
            print("No sound at all. Check the mic isn't muted, and Windows Settings > Privacy & security > Microphone.")
        elif is_silent(audio):
            print("Heard nothing. Speak louder or closer.")
        else:
            t = time.monotonic()
            print("Heard:", repr(transcribe(audio)), f"({time.monotonic() - t:.1f}s)")
