"""Builds the soundtrack: voice-over + background music from the music folder + sound effects.

Put royalty-free tracks (e.g. from YouTube Studio > Audio Library) in music/.
Each video picks one of them; the music dips automatically while the voice is speaking.
"""
import glob
import os
import subprocess
import wave
import zlib

import numpy as np

SR = 44100


def _decode(path, channels):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "-ac", str(channels),
                          "-ar", str(SR), "-"], check=True, capture_output=True).stdout
    a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return a.reshape(-1, channels) if channels > 1 else a


def load_mp3(path):
    return _decode(path, 1)


# ---------------------------------------------------------------- sound effects

def whoosh(dur=0.5):
    rng = np.random.default_rng(7)
    noise = rng.standard_normal(int(dur * SR)).astype(np.float32)
    t = np.linspace(0, 1, len(noise))
    win = (70 - 60 * np.sin(np.pi * t)).astype(int)
    c = np.cumsum(np.insert(noise, 0, 0))
    idx = np.arange(len(noise))
    lo = np.maximum(0, idx - win)
    out = (c[idx + 1] - c[lo]) / (idx + 1 - lo)
    return out * np.sin(np.pi * t) ** 2 * 2.2


def pop(dur=0.09):
    t = np.arange(int(dur * SR)) / SR
    f = 600 + 1000 * t / dur
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 45) * 0.5


def tick(dur=0.06):
    t = np.arange(int(dur * SR)) / SR
    return np.sin(2 * np.pi * 1800 * t) * np.exp(-t * 90) * 0.6


def ding(dur=1.2):
    t = np.arange(int(dur * SR)) / SR
    w = sum(a * np.sin(2 * np.pi * f * t) for f, a in [(1318.5, 1), (1975.5, 0.5), (2637, 0.25)])
    w2 = sum(a * np.sin(2 * np.pi * f * np.clip(t - 0.11, 0, None)) for f, a in [(1760, 0.8), (2637, 0.3)])
    return (w * np.exp(-t * 5) + w2 * np.exp(-np.clip(t - 0.11, 0, None) * 5) * (t > 0.11)) * 0.25


SFX = {"whoosh": (whoosh, 0.55), "pop": (pop, 0.7), "tick": (tick, 0.65), "ding": (ding, 0.8)}


# ---------------------------------------------------------------- music

def pick_music(music_dir, seed):
    if not music_dir or not os.path.isdir(music_dir):
        return None
    files = sorted(p for ext in ("mp3", "m4a", "wav", "ogg", "flac")
                   for p in glob.glob(os.path.join(music_dir, "*." + ext)))
    if not files:
        return None
    return files[zlib.crc32(seed.encode()) % len(files)]


def music_track(path, n, seed):
    m = _decode(path, 2)
    if len(m) == 0:
        return None
    # start somewhere in the first third of the track so videos don't all sound the same
    start = (zlib.crc32(seed.encode()) % max(1, len(m) // 3)) if len(m) > n * 1.5 else 0
    m = m[start:]
    reps = int(np.ceil(n / len(m)))
    m = np.tile(m, (reps, 1))[:n]
    rms = np.sqrt(np.mean(m ** 2)) + 1e-9
    m = m * (0.1 / rms)                    # normalise loudness
    fi, fo = int(0.4 * SR), int(1.5 * SR)
    m[:fi] *= np.linspace(0, 1, fi)[:, None]
    m[-fo:] *= np.linspace(1, 0, fo)[:, None]
    return m


def mix(duration, voice_clips, sfx_times, out_wav, music_dir=None, seed="x"):
    """voice_clips: [(start_seconds, mono samples)]; sfx_times: {"whoosh": [t, ...], ...}"""
    n = int(duration * SR)
    voice = np.zeros(n, dtype=np.float32)
    for start, clip in voice_clips:
        s = int(start * SR)
        voice[s:s + len(clip)] += clip[:max(0, n - s)]
    fx = np.zeros(n, dtype=np.float32)
    for name, times in sfx_times.items():
        fn, gain = SFX[name]
        snd = fn()
        for t in times:
            s = int(t * SR)
            if 0 <= s < n:
                fx[s:s + len(snd)] += snd[:n - s] * gain
    total = np.repeat((voice + fx)[:, None], 2, axis=1)
    track = pick_music(music_dir, seed)
    if track:
        m = music_track(track, n, seed)
        if m is not None:
            env = np.convolve(np.abs(voice), np.ones(int(0.3 * SR)) / int(0.3 * SR), mode="same")
            speaking = np.clip(env / (env.max() + 1e-9) * 5, 0, 1)
            gain = 0.55 - 0.33 * speaking           # louder in pauses, quieter under the voice
            total += m * gain[:, None]
    total /= max(1.0, np.abs(total).max() / 0.95)
    with wave.open(out_wav, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes((total * 32767).astype(np.int16).tobytes())
    return track
