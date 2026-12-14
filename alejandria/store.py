# SPDX-License-Identifier: GPL-3.0-or-later
"""Almacenamiento local de grabaciones.

Cada grabación en DATA_DIR/grabaciones:
  <id>.flac   audio sin pérdida mientras se graba (temporal; se borra al convertir)
  <id>.mp3    audio final (MP3 320 kbps): es lo que se sube al Drive de Alejandría
  <id>.web.mp3  copia web (128 kbps o menos, ≤ 48 MB): se hace al subir y se borra al terminar
  <id>.json   metadatos y estado
  <id>.midlog / <id>.mid   solo en grabaciones de teclado MIDI (ver midi.py)

Estados: grabando → convirtiendo (procesando, en MIDI) → pendiente → subiendo → en_borradores
         (error vuelve a pendiente; error_conversion se puede reintentar)
"""
import json
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path

from . import clock


class Store:
    def __init__(self, data_dir):
        self.dir = Path(data_dir) / 'grabaciones'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    # -- rutas -----------------------------------------------------------------
    def audio_path(self, rec_id):
        return self.dir / f'{rec_id}.mp3'

    def web_path(self, rec_id):
        return self.dir / f'{rec_id}.web.mp3'

    def capture_path(self, rec_id):
        return self.dir / f'{rec_id}.flac'

    def meta_path(self, rec_id):
        return self.dir / f'{rec_id}.json'

    # -- CRUD ------------------------------------------------------------------
    @staticmethod
    def new_id():
        return datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3)

    def save(self, meta):
        with self.lock:
            path = self.meta_path(meta['id'])
            tmp = path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(tmp, path)        # escritura atómica: no se corrompe si se va la luz

    def load(self, rec_id):
        with self.lock:
            return json.loads(self.meta_path(rec_id).read_text(encoding='utf-8'))

    def update(self, rec_id, **fields):
        with self.lock:
            meta = self.load(rec_id)
            meta.update(fields)
            self.save(meta)
            return meta

    def all(self):
        with self.lock:
            out = []
            for p in sorted(self.dir.glob('*.json'), reverse=True):
                try:
                    out.append(json.loads(p.read_text(encoding='utf-8')))
                except (OSError, ValueError):
                    continue
            return out

    def pending(self):
        """Grabaciones listas para subir, de la más antigua a la más reciente."""
        return [m for m in reversed(self.all()) if m.get('status') in ('pendiente', 'error')]

    # -- recuperación tras un apagón -------------------------------------------
    def recover(self):
        """Al arrancar: lo que quedó 'grabando' o 'subiendo' vuelve a la cola."""
        fixed = 0
        for meta in self.all():
            if meta.get('source') == 'midi':
                continue                 # las grabaciones MIDI las recupera MidiEngine (las vuelve a procesar)
            if meta.get('status') == 'grabando':
                audio = self.capture_path(meta['id'])
                if audio.exists() and audio.stat().st_size > 0:
                    meta['status'] = 'convirtiendo'          # mp3.Converter la termina
                    meta['interrumpida'] = True
                    if not meta.get('duration_s'):
                        meta['duration_s'] = max(0, int(audio.stat().st_mtime - meta.get('started_ts', audio.stat().st_mtime)))
                    if not meta.get('ended_at'):
                        meta['ended_at'] = clock.now_iso(meta.get('started_ts', audio.stat().st_mtime - meta['duration_s'])
                                                         + meta['duration_s'])
                else:
                    meta['status'] = 'descartada'
                self.save(meta); fixed += 1
            elif meta.get('status') == 'subiendo':
                meta['status'] = 'pendiente'
                self.save(meta); fixed += 1
        return fixed

    def cleanup(self, delete_after_days):
        """Borra el audio local de lo ya subido después de N días (0 = nunca)."""
        if not delete_after_days:
            return 0
        limit = time.time() - delete_after_days * 86400
        n = 0
        for meta in self.all():
            if meta.get('status') in ('subido', 'en_borradores') and meta.get('uploaded_ts', time.time()) < limit:
                audio = self.audio_path(meta['id'])
                self.web_path(meta['id']).unlink(missing_ok=True)
                if audio.exists():
                    audio.unlink(); n += 1
                    self.update(meta['id'], local_deleted=True)
        return n
