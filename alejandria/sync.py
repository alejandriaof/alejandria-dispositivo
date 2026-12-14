# SPDX-License-Identifier: GPL-3.0-or-later
"""Sincronización en segundo plano.

Cada pocos segundos:
  1. ¿Hay internet?  (si no, no pasa nada: se sigue grabando y guardando local)
  2. Si el dispositivo está vinculado, sube lo pendiente al Drive de Alejandría,
     de lo más antiguo a lo más nuevo (cada grabación llega a los borradores de la web).
  3. Cada ~30 s actualiza el perfil de la dueña (nombre, @usuario, foto).
  4. Si hay una vinculación en curso, pregunta si ya se completó.
"""
import subprocess
import threading
import time

from . import clock
from .cloud import CloudError


def wifi_ssid():
    """Nombre de la red wifi actual (iwgetid en Bookworm, nmcli en Trixie)."""
    try:
        out = subprocess.run(['iwgetid', '-r'], capture_output=True, text=True, timeout=3).stdout.strip()
        if out:
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        out = subprocess.run(['nmcli', '-t', '-f', 'active,ssid', 'dev', 'wifi'],
                             capture_output=True, text=True, timeout=4).stdout
        for line in out.splitlines():
            if line.startswith('yes:'):
                return line[4:]
    except (OSError, subprocess.SubprocessError):
        pass
    return ''


class Sync:
    def __init__(self, cfg, store, cloud, audio):
        self.cfg, self.store, self.cloud, self.audio = cfg, store, cloud, audio
        self.online = False
        self.ssid = ''
        self.uploading = None        # {id, sent, total}
        self.last_error = ''
        self.pair_status = ''        # '', 'pending', 'claimed', 'expired', 'error'
        self._profile_at = 0
        self._backoff = {}           # id -> timestamp del próximo intento
        self._wake = threading.Event()
        self._stop = threading.Event()
        threading.Thread(target=self._loop, name='sync', daemon=True).start()
        threading.Thread(target=self._pair_loop, name='pairing', daemon=True).start()

    def wake(self):
        self._wake.set()

    def state(self):
        pending = [m for m in self.store.all() if m.get('status') in ('pendiente', 'error', 'subiendo', 'convirtiendo')]
        return {
            'online': self.online,
            'ssid': self.ssid,
            'pending_count': len(pending),
            'uploading': self.uploading,
            'last_error': self.last_error,
            'clock_synced': clock.is_synced(),
        }

    # ----------------------------------------------------------------- subida
    def _loop(self):
        while not self._stop.is_set():
            try:
                self.ssid = wifi_ssid()
                self.online = self.cloud.online()
                if self.online and self.cloud.linked:
                    self._refresh_profile()
                    self._upload_pending()
                self.store.cleanup(self.cfg['delete_after_days'])
            except Exception as e:
                self.last_error = str(e)
            self._wake.wait(self.cfg['sync_interval_s'])
            self._wake.clear()

    def _upload_pending(self):
        for meta in self.store.pending():
            rec = self.audio.recording
            if rec and rec['id'] == meta['id']:
                continue
            if time.time() < self._backoff.get(meta['id'], 0):
                continue
            if clock.fix_times(meta):
                self.store.save(meta)
            self.store.update(meta['id'], status='subiendo')
            self.uploading = {'id': meta['id'], 'sent': 0, 'total': meta.get('bytes') or 1}
            try:
                file_id = self.cloud.upload(meta, progress=self._progress)
                self.store.update(meta['id'], status='en_borradores', drive_file=file_id, drive_session=None,
                                  uploaded_at=clock.now_iso(), uploaded_ts=time.time(), error='')
                self.last_error = ''
                self._backoff.pop(meta['id'], None)
            except (CloudError, OSError, Exception) as e:
                tries = int(meta.get('tries', 0)) + 1
                self.store.update(meta['id'], status='error', error=str(e)[:300], tries=tries)
                self._backoff[meta['id']] = time.time() + min(600, 15 * 2 ** min(tries, 6))
                self.last_error = str(e)
                if not self.cloud.online():
                    self.online = False
                    break
            finally:
                self.uploading = None

    def _refresh_profile(self, force=False):
        if not force and time.time() - self._profile_at < self.cfg.get('profile_interval_s', 30):
            return
        self._profile_at = time.time()
        try:
            self.cloud.refresh_profile()
        except Exception as e:      # sin perfil todavía o sin red: se muestra lo guardado
            self.last_error = f'Perfil: {e}'

    def _progress(self, sent, total):
        if self.uploading:
            self.uploading.update(sent=sent, total=total)

    def retry(self, rec_id):
        self._backoff.pop(rec_id, None)
        self.store.update(rec_id, status='pendiente', error='')
        self.wake()

    # ------------------------------------------------------------ vinculación
    def _pair_loop(self):
        while not self._stop.is_set():
            if self.cloud.pairing:
                try:
                    st = self.cloud.poll_pairing()
                    self.pair_status = st
                    if st == 'claimed':
                        self._profile_at = 0          # traer el perfil de inmediato (pantalla de bienvenida)
                        self.wake()                   # y subir lo que se grabó antes de vincular
                except Exception as e:
                    self.pair_status = 'error'
                    self.last_error = str(e)
            self._stop.wait(3)

    def shutdown(self):
        self._stop.set(); self._wake.set()
