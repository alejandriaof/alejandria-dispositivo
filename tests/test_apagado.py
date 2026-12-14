# SPDX-License-Identifier: GPL-3.0-or-later
"""Apagado desde la pantalla (sin apagar nada de verdad).

    python3 tests/test_apagado.py
"""
import pathlib
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_dispositivo as td   # noqa: E402  (audio falso)

from alejandria import app as A, cloud, config, midi as mm, power  # noqa: E402

mm.rtmidi = None
mm.list_midi_ports = lambda: []
cloud.Cloud.online = staticmethod(lambda: False)


def test_apagado():
    calls = []
    perm = {'ok': False}

    real_run = power.subprocess.run

    def fake_run(cmd, **k):
        if cmd[:1] != ['sudo']:          # wifi, MIDI, etc. siguen su curso
            return real_run(cmd, **k)
        calls.append(cmd)
        class R: returncode = 0 if perm['ok'] else 1
        return R()
    power.subprocess.run = fake_run

    cfg = dict(config.DEFAULTS, data_dir=pathlib.Path(tempfile.mkdtemp()), min_free_mb=1)
    (cfg['data_dir'] / 'grabaciones').mkdir(parents=True)
    app = A.create_app(cfg)
    rec = app.config['ALEJANDRIA']['audio']
    c = app.test_client()

    # 1. Sin el permiso de sudoers: avisa qué hacer y no apaga
    r = c.post('/api/power/off')
    assert r.status_code == 500 and 'install.sh' in r.get_json()['error']
    assert ['sudo', '-n', '/usr/bin/systemctl', 'poweroff'] not in calls

    # 2. Grabando: no deja apagar
    td.FAKE['cards'] = [{'card': 1, 'device': 0, 'id': 'C', 'name': 'USB Audio CODEC', 'usb': True}]
    assert td.wait(lambda: rec.audio.input_present)
    rec.start_recording(); time.sleep(0.2)
    perm['ok'] = True
    r = c.post('/api/power/off')
    assert r.status_code == 400 and 'Detén' in r.get_json()['error']
    m = rec.stop_recording()

    # 3. Con permiso: responde, guarda todo y apaga
    r = c.post('/api/power/off')
    assert r.get_json() == {'ok': True}
    assert td.wait(lambda: ['sudo', '-n', '/usr/bin/systemctl', 'poweroff'] in calls, 5), calls
    assert calls[-2][:3] == ['sudo', '-n', '-l'], 'debió revisar el permiso antes'
    assert not rec.audio.stream, 'no cerró la entrada de audio antes de apagar'
    st = app.config['ALEJANDRIA']['store'].load(m['id'])['status']
    assert st in ('convirtiendo', 'pendiente', 'error', 'error_conversion'), st
    td.FAKE['cards'] = []
    print('apagado: 3 escenarios ok')


if __name__ == '__main__':
    test_apagado()
