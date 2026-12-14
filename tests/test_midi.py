# SPDX-License-Identifier: GPL-3.0-or-later
"""Pruebas de la grabación por teclado MIDI, sin teclado ni FluidSynth reales.

El teclado se simula con un FIFO que hace de /dev/snd/midiC1D0.

    python3 tests/test_midi.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_dispositivo as td      # noqa: E402  (instala sounddevice/soundfile falsos)

from alejandria import midi as midi_mod  # noqa: E402
from alejandria.midi import MidiEngine, MidiParser, write_smf, close_open_notes  # noqa: E402
from alejandria.recorder import Recorder  # noqa: E402
from alejandria.store import Store  # noqa: E402

midi_mod.rtmidi = None               # forzar la lectura del puerto crudo (el FIFO)
td.FAKE['cards'] = []


def parse_smf(data):
    """Lector mínimo de MIDI tipo 0 → [(segundos, bytes)], duración en segundos."""
    assert data[:4] == b'MThd' and data[8:10] == b'\x00\x00'
    tpq = int.from_bytes(data[12:14], 'big')
    assert data[14:18] == b'MTrk'
    trk, i, tick, out, status = data[22:], 0, 0, [], None
    while i < len(trk):
        d = 0
        while True:
            b = trk[i]; i += 1; d = (d << 7) | (b & 0x7F)
            if not b & 0x80: break
        tick += d
        if trk[i] == 0xFF:
            ln = trk[i + 2]; i += 3 + ln; continue
        status = trk[i]; n = {0xC0: 1, 0xD0: 1}.get(status & 0xF0, 2)
        out.append((tick / (tpq * 2), bytes(trk[i:i + 1 + n]))); i += 1 + n
    return out, tick / (tpq * 2)


def test_parser():
    p = MidiParser()
    # running status + clock (F8) en medio + sysex que se ignora + note on con velocidad 0
    msgs = p.feed(bytes([0x90, 60, 100, 0xF8, 64, 90, 0xF0, 1, 2, 3, 0xF7, 0x90, 60, 0, 0xB0, 64, 127, 0xC0, 5]))
    assert msgs == [b'\x90\x3c\x64', b'\x90\x40\x5a', b'\x90\x3c\x00', b'\xb0\x40\x7f', b'\xc0\x05'], msgs
    # un mensaje partido en dos lecturas
    assert p.feed(bytes([0x80, 60])) == [] and p.feed(bytes([0])) == [b'\x80\x3c\x00']


def test_smf():
    tmp = Path(tempfile.mkdtemp()) / 'x.mid'
    ev = close_open_notes([(0.5, b'\x90\x3c\x64'), (1.25, b'\x90\x40\x50'), (2.0, b'\x80\x3c\x00')], 3.0)
    write_smf(tmp, ev, 6.0)
    got, dur = parse_smf(tmp.read_bytes())
    assert got[0] == (0.5, b'\x90\x3c\x64') and got[1] == (1.25, b'\x90\x40\x50')
    assert (3.0, b'\x80\x40\x00') in got, 'no soltó la nota que quedó apretada'
    assert (3.0, b'\xb0\x40\x00') in got, 'no levantó el pedal'
    assert abs(dur - 6.0) < 0.01, dur


def wait(cond, secs=8):
    return td.wait(cond, secs)


def test_flujo_midi():
    tmp = Path(tempfile.mkdtemp())
    fifo = tmp / 'midiC1D0'
    os.mkfifo(fifo)
    writer = os.open(fifo, os.O_RDWR)             # el "teclado"
    ports = {'list': []}
    midi_mod.list_midi_ports = lambda: [dict(p) for p in ports['list']]
    KSR = {'card': 1, 'device': 0, 'name': 'USB DEVIC MIDI 1', 'path': str(fifo)}

    rendered = []
    def fake_render(cfg, mid, flac):
        rendered.append(parse_smf(Path(mid).read_bytes()))
        Path(flac).write_bytes(b'fLaC' + b'\0' * 1000)
        return 48000, 2
    real_render = midi_mod.render

    cfg = {'data_dir': tmp, 'sample_rate': 48000, 'max_channels': 2, 'signal_threshold_db': -50.0,
           'min_free_mb': 1, 'stop_free_mb': 0, 'midi_soundfont': '/no/existe.sf2', 'midi_program': 0,
           'midi_gain': 0.6, 'midi_reverb': True, 'midi_tail_s': 3, 'preferred_source': 'audio'}
    store = Store(tmp)
    rec = Recorder(cfg, store)
    ready = []
    rec.midi.on_ready = lambda: ready.append(1)
    key = lambda *b: os.write(writer, bytes(b))

    # 1. Nada conectado
    time.sleep(0.3)
    try:
        rec.start_recording(); assert False
    except RuntimeError as e:
        assert 'teclado MIDI' in str(e)

    # 2. Se conecta el KSR → se detecta como fuente MIDI
    ports['list'] = [KSR]
    assert wait(lambda: rec.midi.input_present), rec.midi.error
    st = rec.state()
    assert st['source'] == 'midi' and st['input']['kind'] == 'midi' and st['input']['instrument'] == 'Piano'
    key(0x90, 60, 110)
    assert wait(lambda: rec.midi.signal_present)

    # 3. Grabar unas notas (con running status y el pedal); la pantalla las recibe en vivo
    live = rec.midi.subscribe()
    m = rec.start_recording()
    time.sleep(0.2); key(0x90, 64, 90)
    time.sleep(0.2); key(67, 80)                  # running status
    time.sleep(0.1); key(0xB0, 64, 127)
    time.sleep(0.2); key(0x80, 64, 0)
    assert wait(lambda: rec.state()['recording']['notes'] == 2)
    got = [live.get(timeout=1) for _ in range(4)]
    assert got == [{'type': 'on', 'note': 64, 'vel': 90}, {'type': 'on', 'note': 67, 'vel': 80},
                   {'type': 'pedal', 'on': True}, {'type': 'off', 'note': 64}], got
    rec.midi.unsubscribe(live)
    midi_mod.render = fake_render
    m = rec.stop_recording()
    assert m['status'] == 'procesando' and m['source'] == 'midi'
    assert wait(lambda: store.load(m['id'])['status'] == 'pendiente'), store.load(m['id'])
    assert ready, 'no avisó a la sincronización'
    events, dur = rendered[-1]
    notes = [e for e in events if e[1][0] == 0x90 and e[1][2]]
    assert [n[1][1] for n in notes] == [64, 67], notes
    assert 0.15 < notes[0][0] < 0.35, notes[0]
    assert (0.0, b'\xc0\x00') in events, 'no puso el piano'
    assert any(e[1] == b'\x80\x43\x00' for e in events), 'no soltó la nota 67 al detener'
    assert abs(dur - (store.load(m['id'])['duration_s'] + 3)) < 0.05
    assert store.load(m['id'])['bytes'] == 1004
    assert m['id'] in [p['id'] for p in store.pending()]

    # 4. Sin FluidSynth → "No se convirtió"; al reintentar con FluidSynth, queda lista
    midi_mod.render = real_render
    midi_mod.shutil.which = lambda _: None
    m2 = rec.start_recording(); key(0x90, 72, 100); time.sleep(0.2); m2 = rec.stop_recording()
    assert wait(lambda: store.load(m2['id'])['status'] == 'error_render')
    assert 'FluidSynth' in store.load(m2['id'])['error']
    assert m2['id'] not in [p['id'] for p in store.pending()], 'intentó subir algo sin audio'
    midi_mod.render = fake_render
    rec.midi.rerender(m2['id'])
    assert wait(lambda: store.load(m2['id'])['status'] == 'pendiente')

    # 5. Apagón a media grabación → al arrancar se vuelve a convertir lo tocado
    m3 = rec.start_recording(); key(0x90, 48, 100); time.sleep(0.3)
    rec.midi._flush(); rec.midi.recording = None  # el proceso "murió"
    assert Store(tmp).recover() == 0, 'Store no debe tocar las grabaciones MIDI'
    eng2 = MidiEngine(cfg, store)
    assert wait(lambda: store.load(m3['id'])['status'] == 'pendiente'), store.load(m3['id'])
    assert store.load(m3['id'])['interrumpida'] and store.load(m3['id'])['ended_at']
    eng2.shutdown()

    # 6. Se desconecta el teclado a media grabación → se guarda
    rec.midi._signature = None
    assert wait(lambda: rec.midi.input_present)
    m4 = rec.start_recording(); key(0x90, 50, 100); time.sleep(0.3)
    ports['list'] = []
    assert wait(lambda: store.load(m4['id'])['status'] == 'pendiente'), store.load(m4['id'])
    assert 'desconectó' in rec.midi.error

    # 7. Con interfaz de audio y teclado a la vez se puede elegir
    ports['list'] = [KSR]
    td.FAKE['cards'] = [{'card': 2, 'device': 0, 'id': 'CODEC', 'name': 'USB Audio CODEC', 'usb': True}]
    assert wait(lambda: rec.audio.input_present and rec.midi.input_present)
    assert rec.source == 'audio'
    rec.set_source('midi'); assert rec.state()['source'] == 'midi'
    a = rec.start_recording()
    try:
        rec.set_source('audio'); assert False
    except RuntimeError:
        pass
    rec.stop_recording()
    rec.set_source('audio'); assert rec.state()['input']['kind'] == 'audio'

    rec.shutdown(); os.close(writer)
    td.FAKE['cards'] = []
    print('midi: 7 escenarios ok')


if __name__ == '__main__':
    test_parser(); test_smf(); print('parser y .mid ok')
    test_flujo_midi()
