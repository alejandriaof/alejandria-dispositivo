# SPDX-License-Identifier: GPL-3.0-or-later
"""Servidor local de la interfaz táctil (solo escucha en 127.0.0.1).

Chromium en modo kiosco abre http://localhost:8080 en la pantalla de 800×480.
"""
import json
import queue
import signal
import sys
from pathlib import Path

from flask import Flask, Response, jsonify, request, send_from_directory

from . import config, power, red
from .recorder import Recorder
from .cloud import Cloud, CloudError
from .store import Store
from .sync import Sync

UI_DIR = Path(__file__).parent / 'ui'


def create_app(cfg=None):
    cfg = cfg or config.load()
    red.DOMINIO_EAP = str(cfg.get('wifi_eap_dominio') or '').strip()
    store = Store(cfg['data_dir'])
    recovered = store.recover()
    audio = Recorder(cfg, store)          # interfaz de audio o teclado MIDI
    cloud = Cloud(cfg, store)
    sync = Sync(cfg, store, cloud, audio)
    audio.midi.on_ready = sync.wake       # un MIDI recién convertido se sube enseguida
    audio.converter.on_ready = sync.wake  # igual con un MP3 recién convertido

    app = Flask(__name__, static_folder=None)
    app.config['ALEJANDRIA'] = {'cfg': cfg, 'store': store, 'audio': audio, 'cloud': cloud, 'sync': sync}

    def err(msg, code=400):
        return jsonify({'ok': False, 'error': msg}), code

    @app.get('/')
    def index():
        return send_from_directory(UI_DIR, 'index.html')

    @app.get('/ui/<path:name>')
    def ui(name):
        return send_from_directory(UI_DIR, name)

    @app.get('/api/state')
    def state():
        p = cloud.pairing
        prof = cloud.profile() if cloud.linked else None
        return jsonify({
            **audio.state(),
            **sync.state(),
            'linked': cloud.linked,
            'owner_email': cloud.owner_email,
            'pairing': {'code': p['code'], 'expires_ts': p['expires_ts'], 'url': cfg['web_url'].rstrip('/') + '/vincular.html',
                        'qr': qr_available()} if p else None,
            'profile': {'name': prof.get('nombre') or '', 'username': prof.get('usuario') or '',
                        'photo': cloud.photo_path.exists(), 'synced_at': prof.get('sincronizado'),
                        'v': prof.get('actualizadoEn') or 0} if prof else None,
            'pair_status': sync.pair_status,
            'recovered': recovered,
        })

    @app.get('/api/perfil/foto')
    def profile_photo():
        if not cloud.photo_path.exists():
            return err('Sin foto', 404)
        r = send_from_directory(cloud.photo_path.parent, cloud.photo_path.name)
        r.headers['Cache-Control'] = 'no-cache'
        return r

    @app.get('/api/qr.svg')
    def qr_svg():
        """QR con la dirección de vinculación y el código ya escrito (se genera aquí, sin internet)."""
        p = cloud.pairing
        if not p or not qr_available():
            return err('Sin código', 404)
        url = f"{cfg['web_url'].rstrip('/')}/vincular.html?codigo={p['code']}"
        return Response(qr_svg_for(url), mimetype='image/svg+xml', headers={'Cache-Control': 'no-store'})

    @app.get('/api/midi/stream')
    def midi_stream():
        """Las notas del teclado en vivo (Server-Sent Events) para la vista visual."""
        q = audio.midi.subscribe()

        def gen():
            try:
                yield 'retry: 1000\n\n'
                while True:
                    try:
                        evs = [q.get(timeout=15)]
                    except queue.Empty:
                        yield ': ping\n\n'; continue
                    while len(evs) < 64:          # acordes: varias notas en un solo envío
                        try:
                            evs.append(q.get_nowait())
                        except queue.Empty:
                            break
                    yield f'data: {json.dumps(evs)}\n\n'
            finally:
                audio.midi.unsubscribe(q)

        return Response(gen(), mimetype='text/event-stream',
                        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    @app.post('/api/source')
    def source():
        try:
            audio.set_source((request.get_json(silent=True) or {}).get('source'))
            return jsonify({'ok': True, 'source': audio.source})
        except (ValueError, RuntimeError) as e:
            return err(str(e))

    @app.post('/api/record/start')
    def record_start():
        try:
            meta = audio.start_recording()
            return jsonify({'ok': True, 'id': meta['id']})
        except RuntimeError as e:
            return err(str(e))

    @app.post('/api/record/stop')
    def record_stop():
        meta = audio.stop_recording()
        sync.wake()
        return jsonify({'ok': True, 'recording': meta})

    @app.get('/api/recordings')
    def recordings():
        items = [m for m in store.all() if m.get('status') != 'descartada']
        keep = ('id', 'status', 'started_at', 'duration_s', 'bytes', 'input', 'error', 'clock_synced',
                'interrumpida', 'local_deleted', 'source', 'notes')
        return jsonify([{k: m.get(k) for k in keep} for m in items])

    @app.post('/api/recordings/<rec_id>/retry')
    def retry(rec_id):
        try:
            meta = store.load(rec_id)
        except OSError:
            return err('No existe esa grabación.', 404)
        if meta.get('status') == 'error_render':
            audio.midi.rerender(rec_id)        # volver a convertir el MIDI a audio
        elif meta.get('status') == 'error_conversion':
            audio.converter.enqueue(rec_id)    # volver a convertir a MP3
        else:
            sync.retry(rec_id)
        return jsonify({'ok': True})

    # ------------------------------------------------------------------ red
    @app.get('/api/red')
    def red_estado():
        """Red actual, IP y datos para entrar por FileZilla."""
        return jsonify(red.estado(store.dir))

    @app.get('/api/red/redes')
    def red_redes():
        try:
            return jsonify({'ok': True, 'redes': red.redes(reescanear=request.args.get('buscar') != '0')})
        except red.RedError as e:
            return err(str(e))

    @app.post('/api/red/conectar')
    def red_conectar():
        d = request.get_json(silent=True) or {}
        try:
            red.conectar(d.get('ssid'), d.get('clave') or '', d.get('usuario') or '')
        except red.RedError as e:
            return err(str(e))
        sync.wake()
        return jsonify({'ok': True, **red.estado(store.dir)})

    @app.post('/api/red/olvidar')
    def red_olvidar():
        try:
            red.olvidar((request.get_json(silent=True) or {}).get('ssid'))
            return jsonify({'ok': True})
        except red.RedError as e:
            return err(str(e))

    @app.post('/api/pair/start')
    def pair_start():
        if not sync.online:
            return err('Se necesita wifi para vincular el dispositivo. Toca el botón de wifi para conectarte.')
        try:
            p = cloud.start_pairing()
            sync.pair_status = 'pending'
            return jsonify({'ok': True, 'code': p['code']})
        except Exception as e:
            return err(mensaje_servidor(e))

    @app.post('/api/pair/cancel')
    def pair_cancel():
        cloud.cancel_pairing()
        sync.pair_status = ''
        return jsonify({'ok': True})

    @app.post('/api/unlink')
    def unlink():
        if audio.recording:
            return err('Detén la grabación antes de cerrar sesión.')
        cloud.unlink()
        return jsonify({'ok': True})

    @app.post('/api/power/off')
    def power_off():
        if audio.recording:
            return err('Detén la grabación antes de apagar.')
        if not power.allowed():
            return err('Falta el permiso para apagar. En la Raspberry corre de nuevo: sudo ./install.sh', 500)
        power.poweroff(before=lambda: (audio.shutdown(), sync.shutdown()))
        return jsonify({'ok': True})

    def shutdown(*_):
        audio.shutdown(); sync.shutdown(); sys.exit(0)

    signal.signal(signal.SIGTERM, shutdown)
    return app


def mensaje_servidor(e):
    """Explica en palabras simples por qué no se pudo hablar con el servidor de Alejandría."""
    t = str(e)
    if 'HTTP 404' in t or 'not found' in t.lower() or 'Requested function was not found' in t:
        return 'El servidor de Alejandría todavía no está instalado (falta subir la función en Supabase).'
    if 'HTTP 5' in t or 'Falta autorizar' in t:
        return f'El servidor de Alejandría tuvo un problema: {t}'
    if any(x in t for x in ('Connection', 'Max retries', 'timed out', 'Name or service')):
        return 'No hay conexión con el servidor de Alejandría. Revisa el wifi e intenta de nuevo.'
    if 'PEGA-AQUI' in t or 'Invalid URL' in t or 'No connection adapters' in t:
        return 'Falta configurar la dirección de Supabase en /etc/alejandria/config.json.'
    return f'No se pudo generar el código: {t}'


def qr_available():
    try:
        import qrcode  # noqa: F401  (python3-qrcode)
        return True
    except ImportError:
        return False


def qr_svg_for(text):
    """SVG del QR, oscuro sobre crema (se lee bien en la pantalla negra)."""
    import qrcode
    q = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(text); q.make(fit=True)
    m = q.get_matrix()
    n = len(m)
    path = ''.join(f'M{x},{y}h1v1h-1z' for y, row in enumerate(m) for x, v in enumerate(row) if v)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" shape-rendering="crispEdges">'
            f'<rect width="{n}" height="{n}" fill="#EBE3DA"/><path d="{path}" fill="#0C0C0C"/></svg>')


def main():
    cfg = config.load()
    app = create_app(cfg)
    app.run(host=cfg['ui_host'], port=int(cfg['ui_port']), threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()
