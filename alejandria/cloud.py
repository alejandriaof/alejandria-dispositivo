# SPDX-License-Identifier: GPL-3.0-or-later
"""Conexión con el servidor de Alejandría (Supabase): vinculación, credencial y subida reanudable.

Servidor:   una sola Edge Function, {supabase_url}/functions/v1/alejandria, que recibe
            POST {"accion": ..., ...datos}.
Credencial: al vincularse, el dispositivo recibe una credencial larga y aleatoria (solo
            el servidor guarda su huella). Vive en DATA_DIR/credenciales.json (permisos 600)
            y se manda en el encabezado X-Dispositivo. Desvincular desde la web la invalida.
Subida:     cada grabación sube dos archivos directo al Drive de Alejandría: primero la
            copia web (más ligera, la que se publica) y luego el original MP3 320 kbps.
            El servidor (cuenta del proyecto) abre una subida reanudable y le da al
            dispositivo solo esa dirección de un solo uso; el dispositivo nunca tiene
            acceso a Drive. Si se cae el wifi, continúa desde el último byte confirmado.
Perfil:     pregunta cada ~30 s por el perfil de su dueña (nombre, @usuario, foto) y
            guarda una copia local para mostrarla sin internet.
"""
import json
import os
import secrets
import time
import uuid
from pathlib import Path

import requests

from . import clock, mp3

TIMEOUT = 20


class CloudError(Exception):
    pass


class Unlinked(CloudError):
    """El servidor ya no reconoce la credencial: se desvinculó desde la web."""


class Cloud:
    def __init__(self, cfg, store):
        self.cfg = cfg
        self.store = store
        self.data_dir = Path(cfg['data_dir'])
        self.creds_path = self.data_dir / 'credenciales.json'
        self.device_path = self.data_dir / 'dispositivo.json'
        self.device_id = self._device_id()
        self.creds = self._load_creds()
        self.pairing = None          # {code, nonce, expires_ts}

    # ------------------------------------------------------------ persistencia
    def _device_id(self):
        if self.device_path.exists():
            return json.loads(self.device_path.read_text())['device_id']
        did = str(uuid.uuid4())
        self.device_path.write_text(json.dumps({'device_id': did}))
        return did

    def _load_creds(self):
        if self.creds_path.exists():
            try:
                return json.loads(self.creds_path.read_text())
            except ValueError:
                return None
        return None

    def _save_creds(self, creds):
        tmp = self.creds_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(creds))
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.creds_path)
        self.creds = creds

    @property
    def linked(self):
        # (una credencial de la versión con Firebase no sirve aquí: hay que volver a vincular)
        return bool(self.creds and self.creds.get('device_token'))

    @property
    def owner_email(self):
        return (self.creds or {}).get('owner_email', '')

    # ------------------------------------------------------------------- HTTP
    @property
    def fn_url(self):
        return self.cfg['supabase_url'].rstrip('/') + '/functions/v1/alejandria'

    def call(self, accion, data=None, auth=False):
        """Llama una acción de la Edge Function y devuelve su resultado."""
        headers = {'Content-Type': 'application/json'}
        if self.cfg.get('supabase_publishable_key'):
            headers['apikey'] = self.cfg['supabase_publishable_key']
        if auth:
            if not self.linked:
                raise CloudError('Dispositivo no vinculado')
            headers['X-Dispositivo'] = self.creds['device_token']
        r = requests.post(self.fn_url, json={'accion': accion, **(data or {})}, headers=headers, timeout=TIMEOUT)
        try:
            body = r.json() if r.content else {}
        except ValueError:
            body = {}
        if r.status_code != 200 or 'error' in body:
            err = body.get('error') or {}
            msg = err.get('message') or f'HTTP {r.status_code}'
            if auth and err.get('code') == 'desvinculado':
                self._forget()
                raise Unlinked('El dispositivo fue desvinculado desde la web')
            raise CloudError(msg)
        return body.get('result')

    # ------------------------------------------------------------- vinculación
    def start_pairing(self):
        nonce = secrets.token_urlsafe(32)
        res = self.call('createPairing', {'deviceId': self.device_id, 'nonce': nonce})
        self.pairing = {'code': res['code'], 'nonce': nonce,
                        'expires_ts': time.time() + int(res.get('expiresInSec', 600))}
        return self.pairing

    def cancel_pairing(self):
        self.pairing = None

    def poll_pairing(self):
        """Devuelve 'pending' | 'claimed' | 'expired'."""
        p = self.pairing
        if not p:
            return 'expired'
        if time.time() > p['expires_ts']:
            self.pairing = None
            return 'expired'
        res = self.call('pairingStatus', {'code': p['code'], 'nonce': p['nonce']})
        if res['status'] != 'claimed':
            if res['status'] == 'expired':
                self.pairing = None
            return res['status']
        self._save_creds({'device_token': res['deviceToken'], 'owner_email': res.get('ownerEmail', ''),
                          'linked_at': clock.now_iso()})
        self.pairing = None
        return 'claimed'

    def unlink(self):
        try:
            if self.linked:
                self.call('deviceUnlink', {}, auth=True)
        except Exception:
            pass   # sin internet: se borra igual en el dispositivo; en la web se puede quitar después
        self._forget()

    def _forget(self):
        self.creds = None
        for p in (self.creds_path, self.data_dir / 'perfil.json', self.data_dir / 'perfil.jpg'):
            if p.exists():
                p.unlink()

    # ---------------------------------------------------------- conectividad
    @staticmethod
    def online():
        try:
            r = requests.get('https://www.gstatic.com/generate_204', timeout=4)
            return r.status_code == 204
        except requests.RequestException:
            return False

    # ------------------------------------------------- subida a Drive (reanudable)
    def upload(self, meta, progress=lambda sent, total: None):
        """Sube la copia web y el original al Drive de Alejandría y crea el borrador.

        Devuelve el id del original en Drive.
        """
        rec_id = meta['id']
        if not meta.get('drive_file_web') and not meta.get('web_skipped'):
            web = self.store.web_path(rec_id)
            try:
                if not web.exists():
                    kbps = mp3.web_bitrate(meta.get('duration_s', 0), self.cfg.get('web_bitrate', 128))
                    if kbps is None:
                        raise mp3.ConversionError('demasiado larga para una copia web de 50 MB')
                    mp3.web_copy(self.store.audio_path(rec_id), web, kbps)
                    meta = self.store.update(rec_id, web_bitrate=kbps)
                fid = self._upload_file(meta, 'web', web, progress)
                meta = self.store.update(rec_id, drive_file_web=fid, drive_session_web=None)
                web.unlink(missing_ok=True)
            except mp3.ConversionError as e:
                # sin copia web el borrador llega igual; solo podrá publicarse si el original pesa ≤ 50 MB
                meta = self.store.update(rec_id, web_skipped=str(e)[:200])
        fid = self._upload_file(meta, 'original', self.store.audio_path(rec_id), progress)
        return fid

    def _upload_file(self, meta, tipo, path, progress):
        key = 'drive_session' if tipo == 'original' else 'drive_session_web'
        total = path.stat().st_size
        # (una sesión abierta por la versión con Firebase no la conoce este servidor: se abre otra)
        url = meta.get(key) if meta.get('servidor') == 'supabase' else None
        offset = 0
        if url:
            r = requests.put(url, headers={'Content-Range': f'bytes */{total}', 'Content-Length': '0'}, timeout=TIMEOUT)
            if r.status_code in (200, 201):
                return self._finish(meta, tipo, r.json()['id'])
            if r.status_code == 308:
                offset = self._next_byte(r)
            else:
                url = None                       # la sesión venció (Drive las guarda ~1 semana)
        if not url:
            res = self.call('startDriveUpload', {
                'recId': meta['id'], 'tipo': tipo, 'size': total,
                'startedAt': clock.utc_iso(meta['started_at']),
                'endedAt': clock.utc_iso(meta['ended_at']) if meta.get('ended_at') else None,
                'durationSec': meta.get('duration_s', 0), 'input': meta.get('input', ''),
                'source': meta.get('source', 'audio'), 'clockSynced': bool(meta.get('clock_synced')),
                'bitrate': meta.get('web_bitrate', 128) if tipo == 'web' else meta.get('bitrate', self.cfg.get('mp3_bitrate', 320)),
            }, auth=True)
            if res.get('done'):
                return self._finish(meta, tipo, res['fileId'])
            url = res['sessionUrl']
            meta = self.store.update(meta['id'], **{key: url, 'servidor': 'supabase'})

        quantum = 256 * 1024                     # Drive pide partes múltiplos de 256 KB
        chunk = max(1, round(float(self.cfg['chunk_mb']) * 1024 * 1024 / quantum)) * quantum
        with open(path, 'rb') as f:
            while offset < total:
                f.seek(offset)
                data = f.read(chunk)
                end = offset + len(data) - 1
                r = requests.put(url, headers={'Content-Range': f'bytes {offset}-{end}/{total}'},
                                 data=data, timeout=max(TIMEOUT, 120))
                if r.status_code in (200, 201):
                    progress(total, total)
                    return self._finish(meta, tipo, r.json()['id'])
                if r.status_code != 308:
                    raise CloudError(f'Drive interrumpió la subida en {offset} bytes ({r.status_code})')
                offset = self._next_byte(r)
                progress(offset, total)
        raise CloudError('Drive no confirmó el final de la subida')

    @staticmethod
    def _next_byte(r):
        rng = r.headers.get('Range')             # "bytes=0-524287" → siguiente byte: 524288
        return int(rng.split('-')[1]) + 1 if rng else 0

    def _finish(self, meta, tipo, file_id):
        self.call('finishDriveUpload', {'recId': meta['id'], 'tipo': tipo, 'fileId': file_id}, auth=True)
        return file_id

    # ----------------------------------------------------------------- perfil
    @property
    def profile_path(self):
        return self.data_dir / 'perfil.json'

    @property
    def photo_path(self):
        return self.data_dir / 'perfil.jpg'

    def profile(self):
        try:
            return json.loads(self.profile_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None

    def refresh_profile(self):
        """Trae el perfil de la web; descarga la foto solo si cambió. Devuelve True si hubo cambios."""
        res = self.call('deviceProfile', {}, auth=True) or {}
        p = res.get('perfil')
        old = self.profile() or {}
        if not p:
            return False
        if p.get('foto') and (p['foto'] != old.get('foto') or not self.photo_path.exists()) and p.get('fotoUrl'):
            r = requests.get(p['fotoUrl'], timeout=TIMEOUT)
            if r.ok and r.content:
                tmp = self.photo_path.with_suffix('.tmp')
                tmp.write_bytes(r.content)
                os.replace(tmp, self.photo_path)
        if not p.get('foto') and self.photo_path.exists():
            self.photo_path.unlink()
        new = {k: p.get(k) for k in ('nombre', 'usuario', 'foto', 'actualizadoEn')}
        new['sincronizado'] = clock.now_iso()
        changed = {k: new[k] for k in ('nombre', 'usuario', 'foto', 'actualizadoEn')} != \
                  {k: old.get(k) for k in ('nombre', 'usuario', 'foto', 'actualizadoEn')}
        tmp = self.profile_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(new, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, self.profile_path)
        return changed
