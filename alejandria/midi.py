# SPDX-License-Identifier: GPL-3.0-or-later
"""MIDI: graba lo que tocas en un teclado USB (p. ej. el KSR) y lo convierte en audio.

Un teclado que solo manda MIDI por USB no produce audio: manda notas (qué tecla,
con qué fuerza, cuándo la sueltas, el pedal). Aquí:

1. Se detecta el teclado como puerto MIDI de ALSA (amidi -l / /dev/snd/midiC*D*),
   sin reiniciar si lo conectas o desconectas.
2. Al grabar, cada mensaje se escribe al instante en <id>.midlog con su tiempo.
   Si se va la luz, lo tocado no se pierde.
3. Al detener se arma <id>.mid (archivo MIDI estándar) y FluidSynth lo
   interpreta con un SoundFont (piano por defecto) → <id>.mp3, que sube a la web
   igual que una grabación de audio y genera su cédula.

Lectura: primero por el secuenciador de ALSA con python3-rtmidi (convive con PipeWire,
que en el escritorio de la Pi suele tener el puerto abierto); si no está, lee el puerto
crudo /dev/snd/midiC*D*. El .mid se escribe a mano, sin librerías extra.
En el sistema: apt install fluidsynth fluid-soundfont-gm python3-rtmidi (install.sh lo hace).
"""
import errno
import os
import queue
import re
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import clock

try:
    import rtmidi                    # python3-rtmidi (opcional)
except Exception:                    # noqa: BLE001 — sin rtmidi se usa el puerto crudo
    rtmidi = None

AMIDI_RE = re.compile(r'^(\S+)\s+hw:(\d+),(\d+)(?:,(\d+))?\s+(.+)$')

INSTRUMENTS = {0: 'Piano', 4: 'Piano eléctrico', 19: 'Órgano', 48: 'Cuerdas', 89: 'Pad'}


# ------------------------------------------------------------------ detección
def list_midi_ports():
    """Puertos MIDI de entrada: [{card, device, name, path}]."""
    ports = []
    try:
        out = subprocess.run(['amidi', '-l'], capture_output=True, text=True, timeout=3).stdout
        for line in out.splitlines():
            m = AMIDI_RE.match(line.strip())
            if m and 'I' in m.group(1):
                card, dev = int(m.group(2)), int(m.group(3))
                ports.append({'card': card, 'device': dev, 'name': m.group(5).strip(),
                              'path': f'/dev/snd/midiC{card}D{dev}'})
    except (OSError, subprocess.SubprocessError):
        pass
    if not ports:                      # sin amidi: buscar los nodos directamente
        for p in sorted(Path('/dev/snd').glob('midiC*D*')):
            m = re.match(r'midiC(\d+)D(\d+)', p.name)
            card = int(m.group(1))
            try:
                name = Path(f'/proc/asound/card{card}/id').read_text().strip()
            except OSError:
                name = f'MIDI {card}'
            ports.append({'card': card, 'device': int(m.group(2)), 'name': name, 'path': str(p)})
    return [p for p in ports if 'through' not in p['name'].lower()]


# ------------------------------------------------------- lectura de MIDI crudo
DATA_LEN = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2}
SYS_LEN = {0xF1: 1, 0xF2: 2, 0xF3: 1, 0xF6: 0}


class MidiParser:
    """Convierte bytes MIDI en mensajes completos. Maneja running status,
    ignora SysEx y los mensajes de tiempo real (clock, active sensing…)."""

    def __init__(self):
        self.status = None
        self.data = []
        self.sysex = False

    def feed(self, chunk):
        out = []
        for b in chunk:
            if b >= 0xF8:                       # tiempo real: puede llegar en cualquier momento
                continue
            if b == 0xF0:
                self.sysex, self.status = True, None; continue
            if b == 0xF7:
                self.sysex = False; continue
            if self.sysex:
                continue
            if b & 0x80:                        # byte de estado
                self.data = []
                if b >= 0xF0:
                    self.status = b if SYS_LEN.get(b, 0) else None
                    continue                    # los mensajes de sistema no se graban
                self.status = b
                continue
            if self.status is None:
                continue
            self.data.append(b)
            need = DATA_LEN.get(self.status & 0xF0) if self.status < 0xF0 else SYS_LEN.get(self.status, 0)
            if len(self.data) == need:
                if self.status < 0xF0:
                    out.append(bytes([self.status, *self.data]))
                else:
                    self.status = None          # sin running status para mensajes de sistema
                self.data = []
        return out


# ------------------------------------------------------ archivo MIDI estándar
TPQ = 480                    # ticks por negra
TEMPO = 500000               # 120 bpm → 960 ticks por segundo
TICKS_PER_S = TPQ * 1_000_000 / TEMPO


def _vlq(n):
    n = max(0, int(n))
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def write_smf(path, events, end_s):
    """events: [(segundos, bytes)] ordenados. Escribe un MIDI tipo 0 que dura end_s."""
    track = bytearray(b'\x00\xFF\x51\x03' + TEMPO.to_bytes(3, 'big'))
    last = 0
    for t, msg in events:
        tick = round(t * TICKS_PER_S)
        track += _vlq(tick - last) + msg
        last = max(last, tick)
    end_tick = max(last, round(end_s * TICKS_PER_S))
    # un evento inocuo al final para que el sintetizador no corte la cola del sonido
    track += _vlq(end_tick - last) + b'\xB0\x6E\x00' + b'\x00\xFF\x2F\x00'
    data = b'MThd' + (6).to_bytes(4, 'big') + (0).to_bytes(2, 'big') + (1).to_bytes(2, 'big') + TPQ.to_bytes(2, 'big')
    data += b'MTrk' + len(track).to_bytes(4, 'big') + bytes(track)
    Path(path).write_bytes(data)


def read_midlog(path):
    """<id>.midlog → [(segundos, bytes)]. Tolera una última línea cortada."""
    events = []
    try:
        for line in Path(path).read_text().splitlines():
            parts = line.split()
            if len(parts) != 2:
                continue
            try:
                events.append((float(parts[0]), bytes.fromhex(parts[1])))
            except ValueError:
                continue
    except OSError:
        pass
    return events


def close_open_notes(events, end_s):
    """Suelta las teclas y el pedal que quedaron apretados al detener."""
    on = set()
    for _, m in events:
        kind, ch = m[0] & 0xF0, m[0] & 0x0F
        if kind == 0x90 and m[2] > 0:
            on.add((ch, m[1]))
        elif kind == 0x80 or (kind == 0x90 and m[2] == 0):
            on.discard((ch, m[1]))
    tail = [(end_s, bytes([0x80 | ch, note, 0])) for ch, note in sorted(on)]
    chans = {m[0] & 0x0F for _, m in events} or {0}
    tail += [(end_s, bytes([0xB0 | ch, 64, 0])) for ch in sorted(chans)]
    return events + tail


# ------------------------------------------------------------- render a audio
class RenderError(Exception):
    pass


def render(cfg, mid_path, out_path):
    """MIDI → WAV con FluidSynth → MP3 con LAME. Devuelve (samplerate, canales)."""
    import soundfile as sf
    from . import mp3
    exe = shutil.which('fluidsynth')
    if not exe:
        raise RenderError('Falta FluidSynth. En la Raspberry: sudo apt install fluidsynth fluid-soundfont-gm')
    sf2 = cfg['midi_soundfont']
    if not Path(sf2).exists():
        raise RenderError(f'No encuentro el sonido {sf2}. Instala fluid-soundfont-gm o cambia midi_soundfont.')
    rate = int(cfg['sample_rate'])
    wav = Path(out_path).with_suffix('.render.wav')
    cmd = [exe, '-ni', '-q', '-r', str(rate), '-g', str(cfg['midi_gain']), '-O', 's24',
           '-o', f"synth.reverb.active={'1' if cfg['midi_reverb'] else '0'}",
           '-F', str(wav), sf2, str(mid_path)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        raise RenderError('FluidSynth tardó demasiado.')
    if p.returncode != 0 or not wav.exists() or wav.stat().st_size < 100:
        raise RenderError('FluidSynth no pudo convertir el MIDI: ' + (p.stderr or p.stdout).strip()[:200])
    try:
        info = sf.info(str(wav))
        try:
            mp3.encode(wav, out_path, cfg.get('mp3_bitrate', 320))
        except mp3.ConversionError as e:
            raise RenderError(str(e))
        return info.samplerate, info.channels
    finally:
        wav.unlink(missing_ok=True)


# ------------------------------------------------------------------- motor
class MidiEngine:
    def __init__(self, cfg, store):
        self.cfg = cfg
        self.store = store
        self.lock = threading.RLock()
        self.port = None
        self.fd = None
        self._seq = None
        self.parser = MidiParser()
        self.error = ''
        self.recording = None
        self.on_ready = lambda: None     # se llama cuando un .mp3 queda listo para subir
        self._log = None
        self._last_flush = 0.0
        self._held = set()
        self._last_note = 0.0
        self._last_db = -120.0
        self._stop = threading.Event()
        self._signature = None
        self._render_q = []
        self._render_cv = threading.Condition()
        self._feed_lock = threading.Lock()
        self._subs = []                  # pantallas escuchando las notas en vivo

        threading.Thread(target=self._render_loop, name='midi-render', daemon=True).start()
        self._recover()
        threading.Thread(target=self._watch, name='midi-watch', daemon=True).start()
        threading.Thread(target=self._read_loop, name='midi-read', daemon=True).start()

    # -------------------------------------------------------------- estado
    @property
    def input_present(self):
        return self.port is not None and (self.fd is not None or self._seq is not None)

    @property
    def signal_present(self):
        return bool(self._held) or time.time() - self._last_note < 2.0

    @property
    def instrument(self):
        prog = self.cfg.get('midi_program')
        return INSTRUMENTS.get(prog, f'Programa {prog}') if prog is not None else 'Sonido del teclado (GM)'

    def level_db(self):
        # el "medidor" sigue la fuerza de la última nota y cae suave
        return max(-120.0, self._last_db - 25 * (time.time() - self._last_note))

    def state(self):
        rec = self.recording
        return {
            'input': {
                'present': self.input_present,
                'name': self.port['name'] if self.port else '',
                'usb': True,
                'kind': 'midi',
                'instrument': self.instrument,
                'samplerate': int(self.cfg['sample_rate']),
                'channels': 2,
            },
            'level_db': round(self.level_db(), 1),
            'signal': self.signal_present,
            'error': self.error,
            'recording': {
                'active': rec is not None,
                'id': rec['id'] if rec else None,
                'elapsed_s': round(time.monotonic() - rec['mono_start'], 1) if rec else 0,
                'notes': rec['notes'] if rec else 0,
            },
            'disk_free_mb': int(shutil.disk_usage(self.store.dir).free / 1024 / 1024),
        }

    # ---------------------------------------------------------- detección
    def _watch(self):
        while not self._stop.is_set():
            try:
                ports = list_midi_ports()
                sig = tuple((p['card'], p['device'], p['name']) for p in ports)
                if self.recording is not None and self.port and not any(
                        (p['card'], p['device']) == (self.port['card'], self.port['device']) for p in ports):
                    self.error = 'El teclado MIDI se desconectó. Grabación guardada.'
                    self.stop_recording()
                    self._signature = None
                elif sig != self._signature and self.recording is None:
                    self._signature = sig
                    self._open(ports[0] if ports else None)
            except Exception as e:
                self.error = f'MIDI: {e}'
            self._stop.wait(2.0)

    def _open(self, port):
        with self.lock:
            self._close()
            self.port = None
            if port is None:
                return
            self.parser = MidiParser()
            if self._open_seq(port) or self._open_raw(port):
                self.port = port
                self.error = ''

    def _open_seq(self, port):
        """Secuenciador ALSA vía rtmidi. Devuelve True si quedó abierto."""
        if rtmidi is None:
            return False
        try:
            m = rtmidi.MidiIn(rtmidi.API_LINUX_ALSA, name='Alejandria')
            names = m.get_ports()
            try:
                card_id = Path(f"/proc/asound/card{port['card']}/id").read_text().strip().lower()
            except OSError:
                card_id = ''
            wanted = [i for i, n in enumerate(names) if 'through' not in n.lower() and (
                port['name'].lower() in n.lower() or (card_id and card_id in n.lower().replace(' ', '')))]
            if not wanted:
                m.delete(); return False
            m.ignore_types(sysex=True, timing=True, active_sense=True)
            m.set_callback(lambda ev, _data: self._feed(bytes(ev[0])))
            m.open_port(wanted[port['device']] if port['device'] < len(wanted) else wanted[0])
            self._seq = m
            return True
        except Exception:            # noqa: BLE001 — si falla, probamos el puerto crudo
            return False

    def _open_raw(self, port):
        try:
            self.fd = os.open(port['path'], os.O_RDONLY | os.O_NONBLOCK)
            return True
        except OSError as e:
            hint = ' (otro programa lo tiene abierto; instala python3-rtmidi)' if e.errno == errno.EBUSY else ''
            self.error = f"No se pudo abrir {port['name']}: {e.strerror}{hint}"
            return False

    def _close(self):
        if self._seq is not None:
            try:
                self._seq.cancel_callback(); self._seq.close_port(); self._seq.delete()
            except Exception:        # noqa: BLE001
                pass
        self._seq = None
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd = None
        self._held.clear()

    # ------------------------------------------------------------- lectura
    def _read_loop(self):
        while not self._stop.is_set():
            fd = self.fd
            if fd is None:                 # sin puerto crudo (o leyendo por el secuenciador)
                self._flush(); self._stop.wait(0.25); continue
            try:
                r, _, _ = select.select([fd], [], [], 0.25)
                if not r:
                    self._flush(); continue
                chunk = os.read(fd, 1024)
            except (OSError, ValueError) as e:
                if isinstance(e, OSError) and e.errno == errno.EAGAIN:
                    continue
                with self.lock:            # teclado desconectado: el vigilante decide qué hacer
                    if self.fd == fd:
                        os.close(fd); self.fd = None; self._signature = None
                continue
            if not chunk:
                time.sleep(0.05); continue
            self._feed(chunk)

    def _feed(self, chunk):
        with self._feed_lock:
            for msg in self.parser.feed(chunk):
                self._handle(msg)

    def _handle(self, msg):
        kind, now = msg[0] & 0xF0, time.time()
        if kind == 0x90 and msg[2] > 0:
            self._held.add((msg[0] & 0x0F, msg[1]))
            self._last_note = now
            self._last_db = -48 + 48 * msg[2] / 127
        elif kind == 0x80 or kind == 0x90:
            self._held.discard((msg[0] & 0x0F, msg[1]))
        self._publish(msg)
        rec = self.recording
        if rec is not None and self._log is not None:
            t = time.monotonic() - rec['mono_start']
            self._log.write(f'{t:.4f} {msg.hex()}\n')
            if kind == 0x90 and msg[2] > 0:
                rec['notes'] += 1
            self._flush(1.0)

    # ------------------------------------------------- notas en vivo (pantalla)
    def subscribe(self):
        q = queue.Queue(maxsize=512)
        self._subs.append(q)
        return q

    def unsubscribe(self, q):
        try:
            self._subs.remove(q)
        except ValueError:
            pass

    def _publish(self, msg):
        kind = msg[0] & 0xF0
        if kind == 0x90 and msg[2] > 0:
            ev = {'type': 'on', 'note': msg[1], 'vel': msg[2]}
        elif kind in (0x80, 0x90):
            ev = {'type': 'off', 'note': msg[1]}
        elif kind == 0xB0 and msg[1] == 64:
            ev = {'type': 'pedal', 'on': msg[2] >= 64}
        else:
            return
        for q in list(self._subs):
            try:
                q.put_nowait(ev)
            except queue.Full:       # una pantalla lenta no frena la grabación
                pass

    def _flush(self, every=0.0):
        log = self._log
        if log is not None and time.monotonic() - self._last_flush >= every:
            try:
                log.flush(); os.fsync(log.fileno())
            except (OSError, ValueError):
                pass
            self._last_flush = time.monotonic()

    # ----------------------------------------------------------- grabación
    def paths(self, rec_id):
        base = self.store.dir / rec_id
        return base.with_suffix('.midlog'), base.with_suffix('.mid'), self.store.audio_path(rec_id)

    def start_recording(self):
        with self.lock:
            if self.recording is not None:
                return self.recording
            if not self.input_present:
                raise RuntimeError('Conecta un teclado MIDI para grabar.')
            if shutil.disk_usage(self.store.dir).free / 1048576 < self.cfg['min_free_mb']:
                raise RuntimeError('No hay espacio suficiente en el dispositivo.')
            rec_id = self.store.new_id()
            meta = {
                'id': rec_id,
                'source': 'midi',
                'status': 'grabando',
                'started_at': clock.now_iso(),
                'started_ts': time.time(),
                'ended_at': None,
                'duration_s': 0,
                'mono_start': time.monotonic(),
                'boot_id': clock.boot_id(),
                'clock_synced': clock.is_synced(),
                'input': f"{self.port['name']} (MIDI) · {self.instrument}",
                'samplerate': int(self.cfg['sample_rate']),
                'channels': 2,
                'bytes': 0,
                'notes': 0,
            }
            self.store.save(meta)
            self._log = open(self.paths(rec_id)[0], 'w', buffering=1)
            self.recording = meta
            self.error = ''
            return meta

    def stop_recording(self):
        with self.lock:
            meta = self.recording
            if meta is None:
                return None
            duration = time.monotonic() - meta['mono_start']
            self.recording = None
            log, self._log = self._log, None
        if log:
            try:
                log.flush(); os.fsync(log.fileno()); log.close()
            except (OSError, ValueError):
                pass
        meta.update({
            'status': 'procesando',
            'duration_s': round(duration, 1),
            'ended_at': clock.now_iso(meta['started_ts'] + duration),
        })
        self.store.save(meta)
        self._queue(meta['id'])
        return meta

    # -------------------------------------------------- MIDI → audio (cola)
    def _queue(self, rec_id):
        with self._render_cv:
            if rec_id not in self._render_q:
                self._render_q.append(rec_id)
            self._render_cv.notify()

    def rerender(self, rec_id):
        self.store.update(rec_id, status='procesando', error=None)
        self._queue(rec_id)

    def _render_loop(self):
        while not self._stop.is_set():
            with self._render_cv:
                while not self._render_q and not self._stop.is_set():
                    self._render_cv.wait(1.0)
                if self._stop.is_set():
                    return
                rec_id = self._render_q.pop(0)
            self._render_one(rec_id)

    def _render_one(self, rec_id):
        log, mid, mp3_out = self.paths(rec_id)
        try:
            meta = self.store.load(rec_id)
            end = float(meta.get('duration_s') or 0)
            events = read_midlog(log)
            if not end and events:
                end = events[-1][0]
            events = close_open_notes(events, end)
            prog = self.cfg.get('midi_program')
            if prog is not None:      # el sonido elegido; si el teclado cambia de sonido a media toma, se respeta
                events = [(0.0, bytes([0xC0 | ch, prog])) for ch in range(16) if ch != 9] + events
            write_smf(mid, events, end + float(self.cfg['midi_tail_s']))
            rate, ch = render(self.cfg, mid, mp3_out)
            self.store.update(rec_id, status='pendiente', bytes=mp3_out.stat().st_size, formato='MP3',
                              samplerate=rate, channels=ch, error=None)
            self.on_ready()
        except Exception as e:
            self.store.update(rec_id, status='error_render', error=str(e))

    def _recover(self):
        """Tras un apagón: lo que se estaba grabando o procesando se vuelve a procesar."""
        for meta in self.store.all():
            if meta.get('source') != 'midi':
                continue
            if meta.get('status') == 'grabando':
                events = read_midlog(self.paths(meta['id'])[0])
                if not events:
                    self.store.update(meta['id'], status='descartada'); continue
                dur = meta.get('duration_s') or round(events[-1][0] + 1, 1)
                self.store.update(meta['id'], status='procesando', interrumpida=True, duration_s=dur,
                                  ended_at=clock.now_iso(meta.get('started_ts', time.time()) + dur))
                self._queue(meta['id'])
            elif meta.get('status') == 'procesando':
                self._queue(meta['id'])

    def shutdown(self):
        self.stop_recording()
        self._stop.set()
        with self._render_cv:
            self._render_cv.notify_all()
        self._close()
