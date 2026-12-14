# SPDX-License-Identifier: GPL-3.0-or-later
"""MP3: el formato final de cada grabación.

Mientras se graba, el audio va a un archivo sin pérdida (<id>.flac): si se va la
luz a la mitad, lo grabado sigue ahí. Al detener, se convierte a MP3 de 320 kbps
con LAME (sin internet) y el temporal se borra. La Pi 5 convierte una hora en ~1 min.

En el sistema: apt install lame (install.sh lo hace).
"""
import os
import queue
import shutil
import subprocess
import threading
from pathlib import Path


class ConversionError(Exception):
    pass


def encode(src, dst, bitrate=320):
    """Convierte cualquier archivo que lea soundfile (FLAC, WAV) a MP3 CBR. Devuelve el tamaño."""
    import soundfile as sf
    exe = shutil.which('lame')
    if not exe:
        raise ConversionError('Falta LAME para convertir a MP3. En la Raspberry: sudo apt install lame')
    dst = Path(dst)
    part = dst.with_name(dst.name + '.part')
    with sf.SoundFile(str(src)) as f:
        rate, ch = f.samplerate, f.channels
        cmd = [exe, '--quiet', '-r', '-s', f'{rate / 1000:g}', '--bitwidth', '16', '--signed', '--little-endian',
               '-m', 'm' if ch == 1 else 'j', '-b', str(int(bitrate)), '--cbr', '-q', '2', '-', str(part)]
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            for block in f.blocks(blocksize=65536, dtype='int16', always_2d=True):
                if ch > 2:
                    block = block[:, :2]
                p.stdin.write(block.tobytes())
            p.stdin.close()
        except BrokenPipeError:
            pass
        err = p.stderr.read().decode(errors='replace')
        rc = p.wait()
    if rc != 0 or not part.exists() or part.stat().st_size == 0:
        part.unlink(missing_ok=True)
        raise ConversionError('LAME no pudo convertir el audio: ' + err.strip()[:200])
    os.replace(part, dst)
    return dst.stat().st_size


# --------------------------------------------------------------- copia web
WEB_LIMIT = 48 * 1024 * 1024            # Storage gratuito acepta hasta 50 MB por archivo (se deja margen)
WEB_RATES = (128, 112, 96, 80, 64, 56, 48, 40, 32)


def web_bitrate(duration_s, max_kbps=128):
    """Mayor bitrate (≤ max_kbps) con el que la copia web cabe en 48 MB. None si ni a 32 kbps cabe (~3.5 h)."""
    dur = max(1.0, float(duration_s or 0)) * 1.02 + 2         # margen por encabezados y redondeo
    for kbps in WEB_RATES:
        if kbps <= max_kbps and kbps * 1000 / 8 * dur <= WEB_LIMIT:
            return kbps
    return None


def web_copy(src_mp3, dst, bitrate=128):
    """Copia más ligera para publicar en la web, hecha a partir del MP3 final (LAME lo decodifica)."""
    exe = shutil.which('lame')
    if not exe:
        raise ConversionError('Falta LAME para la copia web. En la Raspberry: sudo apt install lame')
    dst = Path(dst)
    part = dst.with_name(dst.name + '.part')
    r = subprocess.run([exe, '--quiet', '--mp3input', '-b', str(int(bitrate)), '--cbr', '-q', '2', str(src_mp3), str(part)],
                       capture_output=True, timeout=3600)
    if r.returncode != 0 or not part.exists() or part.stat().st_size == 0:
        part.unlink(missing_ok=True)
        raise ConversionError('LAME no pudo hacer la copia web: ' + r.stderr.decode(errors='replace').strip()[:200])
    os.replace(part, dst)
    return dst.stat().st_size


class Converter:
    """Cola de conversión en segundo plano: convirtiendo → pendiente (lista para subir)."""

    def __init__(self, cfg, store):
        self.cfg, self.store = cfg, store
        self.on_ready = lambda: None
        self._q = queue.Queue()
        self.current = None
        threading.Thread(target=self._run, name='mp3', daemon=True).start()
        for meta in store.all():                  # tras un apagón: lo que quedó a medias
            if meta.get('status') == 'convirtiendo' and meta.get('source') != 'midi':
                self.enqueue(meta['id'])

    def enqueue(self, rec_id):
        self._q.put(rec_id)

    def _run(self):
        while True:
            rec_id = self._q.get()
            try:
                meta = self.store.load(rec_id)
            except OSError:
                continue
            src = self.store.capture_path(rec_id)
            if not src.exists():
                if self.store.audio_path(rec_id).exists():
                    self.store.update(rec_id, status='pendiente')
                else:
                    self.store.update(rec_id, status='descartada', error='No se encontró el audio grabado.')
                continue
            self.current = rec_id
            self.store.update(rec_id, status='convirtiendo', error=None)
            try:
                size = encode(src, self.store.audio_path(rec_id), self.cfg.get('mp3_bitrate', 320))
                self.store.update(rec_id, status='pendiente', bytes=size, formato='MP3',
                                  bitrate=int(self.cfg.get('mp3_bitrate', 320)), error=None)
                if not self.cfg.get('keep_lossless'):
                    src.unlink(missing_ok=True)
                self.on_ready()
            except Exception as e:
                self.store.update(rec_id, status='error_conversion', error=str(e)[:300])
            finally:
                self.current = None
                _ = meta
