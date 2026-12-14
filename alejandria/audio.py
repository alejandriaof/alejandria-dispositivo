# SPDX-License-Identifier: GPL-3.0-or-later
"""Audio: detecta la interfaz USB, mide el nivel y graba (FLAC temporal → MP3 al detener, ver mp3.py).

- Revisa cada 2 s qué tarjetas de captura hay (arecord -l). Si conectas o
  desconectas la interfaz, lo detecta sin reiniciar.
- Prefiere una entrada USB; si no hay, usa cualquier otra entrada.
- Mantiene un stream abierto para el medidor de nivel; al grabar, ese mismo
  stream escribe a disco (sin cortes al empezar).
"""
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf

from . import clock

CARD_RE = re.compile(r'^card (\d+): (\S+) \[(.+?)\], device (\d+): (.+?) \[(.*?)\]')


def list_capture_cards():
    """Tarjetas de captura de ALSA: [{card, device, id, name, usb}]."""
    try:
        out = subprocess.run(['arecord', '-l'], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    cards = []
    for line in out.splitlines():
        m = CARD_RE.match(line.strip())
        if not m:
            continue
        card = int(m.group(1))
        cards.append({
            'card': card,
            'device': int(m.group(4)),
            'id': m.group(2),
            'name': m.group(3),
            'usb': Path(f'/proc/asound/card{card}/usbid').exists(),
        })
    return cards


def choose_card(cards):
    usb = [c for c in cards if c['usb']]
    return (usb or cards or [None])[0]


class AudioEngine:
    def __init__(self, cfg, store):
        self.cfg = cfg
        self.store = store
        self.on_stopped = lambda rec_id: None
        self.lock = threading.RLock()
        self.card = None            # tarjeta elegida (dict) o None
        self.sd_index = None
        self.samplerate = None
        self.channels = None
        self.stream = None
        self.level_db = -120.0
        self.last_signal = 0.0
        self.error = ''

        self.recording = None       # meta de la grabación en curso
        self._q = queue.Queue()
        self._writer = None
        self._stop = threading.Event()
        self._signature = None

        threading.Thread(target=self._watch, name='audio-watch', daemon=True).start()

    # ------------------------------------------------------------------ estado
    @property
    def input_present(self):
        return self.stream is not None

    @property
    def signal_present(self):
        return time.time() - self.last_signal < 2.0

    def state(self):
        rec = self.recording
        return {
            'input': {
                'present': self.input_present,
                'name': self.card['name'] if self.card else '',
                'usb': bool(self.card and self.card['usb']),
                'samplerate': self.samplerate,
                'channels': self.channels,
            },
            'level_db': round(self.level_db, 1),
            'signal': self.signal_present,
            'error': self.error,
            'recording': {
                'active': rec is not None,
                'id': rec['id'] if rec else None,
                'elapsed_s': round(time.monotonic() - rec['mono_start'], 1) if rec else 0,
            },
            'disk_free_mb': self.free_mb(),
        }

    def free_mb(self):
        return int(shutil.disk_usage(self.store.dir).free / 1024 / 1024)

    # ---------------------------------------------------- detección de entrada
    def _watch(self):
        while not self._stop.is_set():
            try:
                cards = list_capture_cards()
                sig = tuple((c['card'], c['device'], c['name']) for c in cards)
                if sig != self._signature and self.recording is None:
                    self._signature = sig
                    self._open(choose_card(cards))
                elif self.recording is not None and not any(c == (self.card or {}).get('card') for c, *_ in sig):
                    # la interfaz se desconectó a media grabación
                    self.error = 'La interfaz de audio se desconectó. Grabación guardada.'
                    self.stop_recording()
                    self._signature = None
                if self.recording is not None and self.free_mb() < self.cfg['stop_free_mb']:
                    self.error = 'Disco casi lleno: grabación detenida.'
                    self.stop_recording()
            except Exception as e:     # nunca dejar morir el vigilante
                self.error = f'Audio: {e}'
            self._stop.wait(2.0)

    def _open(self, card):
        with self.lock:
            self._close()
            self.card = card
            if card is None:
                self.error = ''
                return
            # PortAudio solo ve dispositivos nuevos si se reinicia
            sd._terminate(); sd._initialize()
            idx = None
            for i, d in enumerate(sd.query_devices()):
                if d['max_input_channels'] > 0 and f"(hw:{card['card']},{card['device']})" in d['name']:
                    idx = i; break
            if idx is None:
                self.error = f"No se pudo abrir {card['name']}"
                self.card = None
                return
            info = sd.query_devices(idx)
            channels = int(min(self.cfg['max_channels'], info['max_input_channels']))
            rate = int(self.cfg['sample_rate'])
            try:
                sd.check_input_settings(device=idx, channels=channels, samplerate=rate, dtype='float32')
            except Exception:
                rate = int(info['default_samplerate'])
            self.sd_index, self.channels, self.samplerate = idx, channels, rate
            self.stream = sd.InputStream(device=idx, channels=channels, samplerate=rate,
                                         dtype='float32', blocksize=0, callback=self._callback)
            self.stream.start()
            self.error = ''

    def _close(self):
        if self.stream is not None:
            try:
                self.stream.stop(); self.stream.close()
            except Exception:
                pass
        self.stream = None
        self.level_db = -120.0

    def _callback(self, indata, frames, time_info, status):
        peak = float(np.max(np.abs(indata))) if frames else 0.0
        db = 20 * np.log10(peak) if peak > 1e-6 else -120.0
        # caída suave del medidor
        self.level_db = db if db > self.level_db else self.level_db - 1.5
        if db > self.cfg['signal_threshold_db']:
            self.last_signal = time.time()
        if self.recording is not None:
            self._q.put(indata.copy())

    # --------------------------------------------------------------- grabación
    def start_recording(self):
        with self.lock:
            if self.recording is not None:
                return self.recording
            if not self.input_present:
                raise RuntimeError('Conecta una interfaz de audio para grabar.')
            if self.free_mb() < self.cfg['min_free_mb']:
                raise RuntimeError('No hay espacio suficiente en el dispositivo.')
            rec_id = self.store.new_id()
            meta = {
                'id': rec_id,
                'status': 'grabando',
                'started_at': clock.now_iso(),
                'started_ts': time.time(),
                'ended_at': None,
                'duration_s': 0,
                'mono_start': time.monotonic(),
                'boot_id': clock.boot_id(),
                'clock_synced': clock.is_synced(),
                'input': self.card['name'],
                'samplerate': self.samplerate,
                'channels': self.channels,
                'bytes': 0,
            }
            self.store.save(meta)
            while not self._q.empty():
                self._q.get_nowait()
            sfile = sf.SoundFile(self.store.capture_path(rec_id), 'w', samplerate=self.samplerate,
                                 channels=self.channels, format='FLAC', subtype='PCM_24')
            self._writer = threading.Thread(target=self._write, args=(sfile,), daemon=True)
            self.recording = meta
            self._writer.start()
            self.error = ''
            return meta

    def _write(self, sfile):
        last_flush = time.monotonic()
        while self.recording is not None or not self._q.empty():
            try:
                block = self._q.get(timeout=0.25)
            except queue.Empty:
                continue
            sfile.write(block)
            if time.monotonic() - last_flush > 5:
                sfile.flush(); last_flush = time.monotonic()
        sfile.close()

    def stop_recording(self):
        with self.lock:
            meta = self.recording
            if meta is None:
                return None
            duration = time.monotonic() - meta['mono_start']
            self.recording = None
        if self._writer:
            self._writer.join(timeout=10)
        meta.update({
            'status': 'convirtiendo',
            'duration_s': round(duration, 1),
            'ended_at': clock.now_iso(meta['started_ts'] + duration),
            'bytes': self.store.capture_path(meta['id']).stat().st_size,
        })
        self.store.save(meta)
        self.on_stopped(meta['id'])          # → mp3.Converter
        return meta

    def shutdown(self):
        self.stop_recording()
        self._stop.set()
        self._close()
