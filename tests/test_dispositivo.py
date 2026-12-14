# SPDX-License-Identifier: GPL-3.0-or-later
"""Pruebas del software del dispositivo sin hardware ni internet reales.

Simula: la interfaz USB (sounddevice/soundfile falsos), el wifi que va y viene,
las Cloud Functions, la subida reanudable a Google Drive (incluido un corte a la mitad),
la conversión a MP3 y la sincronización del perfil.

    python3 -m pytest tests/  (o simplemente: python3 tests/test_dispositivo.py)
"""
import json
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------- audio falso
FAKE = {'cards': []}


class FakeStream:
    def __init__(self, device, channels, samplerate, dtype, blocksize, callback):
        self.cb, self.ch, self.sr = callback, channels, samplerate
        self.running = False

    def start(self):
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        t = 0
        while self.running:
            n = 480
            x = (0.2 * np.sin(2 * np.pi * 440 * (np.arange(n) + t) / self.sr)).astype('float32')
            self.cb(np.repeat(x[:, None], self.ch, axis=1), n, None, None)
            t += n
            time.sleep(0.01)

    def stop(self): self.running = False
    def close(self): pass


sd = types.ModuleType('sounddevice')
sd._terminate = lambda: None
sd._initialize = lambda: None
sd.query_devices = lambda idx=None: (
    [{'name': f"{c['name']}: USB Audio (hw:{c['card']},0)", 'max_input_channels': 2, 'default_samplerate': 48000}
     for c in FAKE['cards']] if idx is None else
    {'name': 'x', 'max_input_channels': 2, 'default_samplerate': 48000})
sd.check_input_settings = lambda **k: None
sd.InputStream = FakeStream
sys.modules['sounddevice'] = sd


class FakeSoundFile:
    def __init__(self, path, mode, samplerate, channels, format, subtype):
        self.f = open(path, 'wb')
    def write(self, block): self.f.write((block * 32767).astype('int16').tobytes())
    def flush(self): self.f.flush()
    def close(self): self.f.close()


sf = types.ModuleType('soundfile'); sf.SoundFile = FakeSoundFile
sys.modules['soundfile'] = sf

from alejandria import audio as audio_mod, clock, cloud as cloud_mod  # noqa: E402
from alejandria.store import Store  # noqa: E402
from alejandria.cloud import Cloud  # noqa: E402
from alejandria.sync import Sync  # noqa: E402

audio_mod.list_capture_cards = lambda: [dict(c) for c in FAKE['cards']]
clock.is_synced = lambda: True


# ------------------------------------------------------- Firebase / red falsos
class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}
        self.content = b'1' if body is not None else b''
        self.ok = 200 <= status < 300
        self.text = json.dumps(body) if body is not None else ''
    def json(self): return self._body
    def raise_for_status(self):
        if not self.ok: raise RuntimeError(self.status_code)


class FakeCloud:
    """Edge Function de Supabase + subida reanudable de Drive (protocolo Content-Range / 308)."""
    URL = 'https://proyecto.supabase.co/functions/v1/alejandria'

    def __init__(self):
        self.online = True
        self.pairings = {}
        self.token = None          # credencial vigente del dispositivo
        self.drive = {}            # fileId -> {data, recId, tipo, meta}
        self.sessions = {}         # url -> {recId, tipo, size, data, meta}
        self.finished = {}         # (recId, tipo) -> fileId
        self.orden = []            # orden de las subidas terminadas
        self.fail_after = None     # cortar la subida después de N bytes (una vez)
        self.profile = {'nombre': 'Laura Choch', 'usuario': 'laurachoch', 'foto': 'avatares/u/1.jpg',
                        'fotoUrl': 'https://storage/foto1', 'actualizadoEn': 1}
        self.photos = {'https://storage/foto1': b'JPG-1', 'https://storage/foto2': b'JPG-2'}

    def get(self, url, **k):
        if not self.online: raise cloud_mod.requests.ConnectionError('sin red')
        if url in self.photos: r = Resp(200); r.content = self.photos[url]; return r
        return Resp(204)

    def post(self, url, json=None, data=None, headers=None, timeout=None):
        if not self.online: raise cloud_mod.requests.ConnectionError('sin red')
        assert url == self.URL, url
        assert headers.get('apikey') == 'sb_publishable_x'
        d = dict(json); fn = d.pop('accion')
        dev = headers.get('X-Dispositivo')
        if fn in ('deviceUnlink', 'deviceProfile', 'startDriveUpload', 'finishDriveUpload'):
            if not dev or dev != self.token:
                return Resp(403, {'error': {'message': 'Este dispositivo ya no está vinculado.', 'code': 'desvinculado'}})
        if fn == 'createPairing':
            self.pairings['123456'] = {'nonce': d['nonce'], 'status': 'pending'}
            return Resp(200, {'result': {'code': '123456', 'expiresInSec': 600}})
        if fn == 'pairingStatus':
            p = self.pairings[d['code']]
            if p['status'] == 'claimed':
                self.token = 'credencial-' + 'x' * 40
                return Resp(200, {'result': {'status': 'claimed', 'deviceToken': self.token, 'ownerEmail': 'ana@ejemplo.mx'}})
            return Resp(200, {'result': {'status': p['status']}})
        if fn == 'deviceUnlink':
            self.token = None
            return Resp(200, {'result': {'ok': True}})
        if fn == 'deviceProfile':
            return Resp(200, {'result': {'perfil': dict(self.profile)}})
        if fn == 'startDriveUpload':
            key = (d['recId'], d['tipo'])
            if key in self.finished:
                return Resp(200, {'result': {'done': True, 'fileId': self.finished[key]}})
            u = f'https://drive/upload/{len(self.sessions)}'
            self.sessions[u] = {'recId': d['recId'], 'tipo': d['tipo'], 'size': d['size'], 'data': b'', 'meta': d}
            return Resp(200, {'result': {'sessionUrl': u}})
        if fn == 'finishDriveUpload':
            f = self.drive[d['fileId']]
            assert f['recId'] == d['recId'] and f['tipo'] == d['tipo']
            self.finished[(d['recId'], d['tipo'])] = d['fileId']
            self.orden.append((d['recId'], d['tipo']))
            return Resp(200, {'result': {'ok': True, 'recId': d['recId']}})
        raise AssertionError('acción no simulada: ' + fn)

    def put(self, url, data=None, headers=None, timeout=None):
        if not self.online: raise cloud_mod.requests.ConnectionError('sin red')
        s = self.sessions[url]
        assert 'Authorization' not in (headers or {}), 'la Raspberry no debe tener acceso a Drive'
        cr = headers['Content-Range']
        if cr.startswith('bytes */'):                      # consulta de estado
            if 'file' in s: return Resp(200, {'id': s['file']})
            return Resp(308, {}, {'Range': f"bytes=0-{len(s['data']) - 1}"} if s['data'] else {})
        a, b = map(int, cr.split(' ')[1].split('/')[0].split('-'))
        assert a == len(s['data']), f'offset incorrecto: {a} vs {len(s["data"])}'
        if self.fail_after is not None and len(s['data']) >= self.fail_after:
            self.fail_after = None
            self.online = False
            raise cloud_mod.requests.ConnectionError('se cayó el wifi')
        s['data'] += data
        if len(s['data']) == s['size']:
            fid = f'drive-{s["recId"]}-{s["tipo"]}'
            s['file'] = fid
            self.drive[fid] = {'data': s['data'], 'recId': s['recId'], 'tipo': s['tipo'], 'meta': s['meta']}
            return Resp(200, {'id': fid})
        return Resp(308, {}, {'Range': f"bytes=0-{len(s['data']) - 1}"})


from alejandria import mp3 as mp3_mod  # noqa: E402


def fake_encode(src, dst, bitrate=320):
    data = b'ID3' + Path(src).read_bytes()[:]
    Path(dst).write_bytes(data)
    return len(data)


mp3_mod.encode = fake_encode


def fake_web_copy(src, dst, bitrate=128):
    data = b'WEB' + Path(src).read_bytes()[: len(Path(src).read_bytes()) // 3]
    Path(dst).write_bytes(data)
    return len(data)


mp3_mod.web_copy = fake_web_copy


def wait(cond, secs=8):
    t = time.time()
    while time.time() - t < secs:
        if cond(): return True
        time.sleep(0.05)
    return False


def test_flujo_completo():
    tmp = Path(tempfile.mkdtemp())
    cfg = {'data_dir': tmp, 'sample_rate': 48000, 'max_channels': 2, 'signal_threshold_db': -50.0,
           'min_free_mb': 1, 'stop_free_mb': 0, 'sync_interval_s': 0.2, 'chunk_mb': 0.25, 'delete_after_days': 0,
           'supabase_url': 'https://proyecto.supabase.co/', 'supabase_publishable_key': 'sb_publishable_x',
           'profile_interval_s': 0.3, 'web_url': 'https://x', 'mp3_bitrate': 320, 'web_bitrate': 128}
    fake = FakeCloud()
    cloud_mod.requests.post = fake.post
    cloud_mod.requests.get = fake.get
    cloud_mod.requests.put = fake.put
    cloud_mod.Cloud.online = staticmethod(lambda: fake.online)

    store = Store(tmp)
    eng = audio_mod.AudioEngine(cfg, store)
    conv = mp3_mod.Converter(cfg, store)
    eng.on_stopped = conv.enqueue
    cl = Cloud(cfg, store)
    sync = Sync(cfg, store, cl, eng)
    conv.on_ready = sync.wake

    # 1. Sin interfaz: no se puede grabar
    time.sleep(0.3)
    assert not eng.input_present
    try:
        eng.start_recording(); assert False, 'debió fallar'
    except RuntimeError as e:
        assert 'interfaz' in str(e)

    # 2. Se conecta la interfaz USB → se detecta y hay señal
    FAKE['cards'] = [{'card': 1, 'device': 0, 'id': 'CODEC', 'name': 'USB Audio CODEC', 'usb': True}]
    assert wait(lambda: eng.input_present), 'no detectó la interfaz'
    assert wait(lambda: eng.signal_present), 'no detectó señal'

    # 3. Sin wifi y sin vincular: graba, convierte a MP3 y guarda local
    fake.online = False
    m1 = eng.start_recording(); time.sleep(0.6); m1 = eng.stop_recording()
    assert m1['status'] == 'convirtiendo' and m1['bytes'] > 0
    assert wait(lambda: store.load(m1['id'])['status'] == 'pendiente'), store.load(m1['id'])
    assert store.audio_path(m1['id']).read_bytes().startswith(b'ID3'), 'no quedó en MP3'
    assert not store.capture_path(m1['id']).exists(), 'no borró el temporal sin pérdida'
    assert store.load(m1['id'])['formato'] == 'MP3'

    # 4. Vuelve el wifi y se vincula desde la web
    fake.online = True
    cl.start_pairing()
    assert wait(lambda: sync.pair_status == 'pending')
    fake.pairings['123456']['status'] = 'claimed'
    assert wait(lambda: cl.linked), 'no se vinculó'
    assert cl.owner_email == 'ana@ejemplo.mx'

    # 5. Lo grabado antes de vincular se sube solo al Drive y queda en borradores
    assert wait(lambda: store.load(m1['id'])['status'] == 'en_borradores'), store.load(m1['id'])
    f1 = fake.drive[fake.finished[(m1['id'], 'original')]]
    w1 = fake.drive[fake.finished[(m1['id'], 'web')]]
    assert f1['data'] == store.audio_path(m1['id']).read_bytes()
    assert f1['meta']['startedAt'].endswith('+00:00') and f1['meta']['clockSynced'] is True and f1['meta']['bitrate'] == 320
    assert w1['data'].startswith(b'WEB') and w1['meta']['bitrate'] == 128, 'copia web a 128 kbps'
    assert fake.orden[:2] == [(m1['id'], 'web'), (m1['id'], 'original')], 'primero la copia web, luego el original'
    assert not store.web_path(m1['id']).exists(), 'borra la copia web local al terminar'

    # 5b. Llega el perfil de la web (nombre, @usuario y foto) y se guarda para usarlo sin internet
    assert wait(lambda: (tmp / 'perfil.jpg').exists()), 'no descargó la foto'
    assert cl.profile()['usuario'] == 'laurachoch' and (tmp / 'perfil.jpg').read_bytes() == b'JPG-1'
    fake.profile.update(usuario='laura.choch', foto='avatares/u/2.jpg', fotoUrl='https://storage/foto2', actualizadoEn=2)
    assert wait(lambda: (cl.profile() or {}).get('usuario') == 'laura.choch'), 'no actualizó el perfil'
    assert wait(lambda: (tmp / 'perfil.jpg').read_bytes() == b'JPG-2'), 'no actualizó la foto'

    # 6. Grabación grande; el wifi se cae a la mitad de la subida → se reanuda sin repetir bytes
    m2 = eng.start_recording(); time.sleep(3)
    fake.fail_after = 256 * 1024
    m2 = eng.stop_recording()
    assert m2['bytes'] > 2 * 256 * 1024, m2['bytes']
    assert wait(lambda: store.load(m2['id']).get('status') == 'error')
    sync._backoff.clear(); fake.online = True; sync.retry(m2['id'])
    assert wait(lambda: store.load(m2['id'])['status'] == 'en_borradores', 10), store.load(m2['id'])
    assert fake.drive[fake.finished[(m2['id'], 'original')]]['data'] == store.audio_path(m2['id']).read_bytes()
    assert len(fake.sessions) == 4, 'reanudó en la misma sesión de subida (2 archivos por grabación)'

    # 7. Apagón a media grabación → al reiniciar se convierte a MP3 y queda en la cola
    m3 = eng.start_recording(); time.sleep(0.3)
    eng.recording = None; time.sleep(0.4)      # simula que el proceso murió
    assert Store(tmp).recover() == 1
    assert store.load(m3['id'])['status'] == 'convirtiendo' and store.load(m3['id'])['interrumpida']
    mp3_mod.Converter(cfg, store).on_ready = sync.wake   # lo que hace el arranque
    assert wait(lambda: store.load(m3['id'])['status'] in ('pendiente', 'subiendo', 'en_borradores')), store.load(m3['id'])

    # 8. Se desconecta la interfaz durante una grabación → se guarda lo grabado
    m4 = eng.start_recording(); time.sleep(0.3)
    FAKE['cards'] = []
    assert wait(lambda: store.load(m4['id'])['status'] in ('pendiente', 'subiendo', 'en_borradores')), store.load(m4['id'])
    assert eng.recording is None and 'desconectó' in eng.error

    # 9. Desvincular desde la web → el dispositivo se entera y olvida la credencial y el perfil
    creds = json.loads((tmp / 'credenciales.json').read_text())
    assert creds['device_token'] == fake.token and 'refresh_token' not in creds
    fake.token = None
    assert wait(lambda: not cl.linked), 'no se enteró de que lo desvincularon'
    assert not (tmp / 'credenciales.json').exists()
    assert not (tmp / 'perfil.json').exists() and not (tmp / 'perfil.jpg').exists(), 'quedó el perfil de la persona'

    # 10. Vincular otra vez y cerrar sesión desde el dispositivo
    cl.start_pairing(); fake.pairings['123456']['status'] = 'claimed'
    assert wait(lambda: cl.linked)
    cl.unlink()
    assert not cl.linked and not (tmp / 'credenciales.json').exists() and fake.token is None

    eng.shutdown(); sync.shutdown()
    print('dispositivo: 10 escenarios ok')


def test_correccion_de_reloj():
    meta = {'clock_synced': False, 'boot_id': clock.boot_id(), 'mono_start': time.monotonic() - 100,
            'duration_s': 60, 'started_at': '2000-01-01T00:00:00-06:00'}
    assert clock.fix_times(meta)
    start = time.mktime(time.strptime(meta['started_at'][:19], '%Y-%m-%dT%H:%M:%S'))
    assert abs((time.time() - 100) - start) < 3, meta
    assert meta['clock_corrected']
    print('reloj: corrección ok')


def test_bitrate_copia_web():
    from alejandria.mp3 import web_bitrate
    assert web_bitrate(30 * 60) == 128          # media hora: 128 kbps
    assert web_bitrate(60 * 60) == 96           # una hora: baja para caber en 48 MB
    assert web_bitrate(2 * 3600) == 48
    assert web_bitrate(3 * 3600) == 32
    assert web_bitrate(4 * 3600) is None        # más de ~3.5 h: no cabe en el plan gratuito
    assert web_bitrate(600, max_kbps=96) == 96
    print('copia web: bitrate ok')


if __name__ == '__main__':
    test_bitrate_copia_web()
    test_correccion_de_reloj()
    test_flujo_completo()
