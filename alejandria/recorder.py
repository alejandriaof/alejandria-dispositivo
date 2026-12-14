# SPDX-License-Identifier: GPL-3.0-or-later
"""Une las dos fuentes de grabación con la misma interfaz que usan app.py y sync.py.

- audio: interfaz de audio USB (micrófono, línea, salida de audífonos del piano)
- midi:  teclado MIDI por USB; se graba la interpretación y se convierte a audio

Si solo hay una conectada, se usa esa. Si están las dos, manda la que se eligió en
pantalla (por defecto, la interfaz de audio).
"""
from .audio import AudioEngine
from .midi import MidiEngine
from .mp3 import Converter


class Recorder:
    def __init__(self, cfg, store):
        self.audio = AudioEngine(cfg, store)
        self.converter = Converter(cfg, store)             # FLAC temporal → MP3
        self.audio.on_stopped = self.converter.enqueue
        self.midi = MidiEngine(cfg, store)
        self.choice = cfg.get('preferred_source', 'audio')

    # la grabación en curso, venga de donde venga (sync.py la usa para no subirla a medias)
    @property
    def recording(self):
        return self.audio.recording or self.midi.recording

    @property
    def source(self):
        if self.midi.recording is not None:
            return 'midi'
        if self.audio.recording is not None:
            return 'audio'
        present = {'audio': self.audio.input_present, 'midi': self.midi.input_present}
        if present.get(self.choice):
            return self.choice
        return next((k for k in ('audio', 'midi') if present[k]), 'audio')

    @property
    def engine(self):
        return self.midi if self.source == 'midi' else self.audio

    def set_source(self, source):
        if source not in ('audio', 'midi'):
            raise ValueError('Fuente desconocida')
        if self.recording is not None:
            raise RuntimeError('Detén la grabación para cambiar de fuente.')
        self.choice = source

    def state(self):
        eng, other = self.engine, (self.audio if self.engine is self.midi else self.midi)
        st = eng.state()
        st['input'].setdefault('kind', 'audio')
        st['error'] = eng.error or other.error
        st['source'] = self.source
        st['sources'] = {
            'audio': {'present': self.audio.input_present, 'name': self.audio.card['name'] if self.audio.card else ''},
            'midi': {'present': self.midi.input_present, 'name': self.midi.port['name'] if self.midi.port else ''},
        }
        return st

    def start_recording(self):
        if not (self.audio.input_present or self.midi.input_present):
            raise RuntimeError('Conecta una interfaz de audio o un teclado MIDI para grabar.')
        return self.engine.start_recording()

    def stop_recording(self):
        return self.audio.stop_recording() or self.midi.stop_recording()

    def shutdown(self):
        self.audio.shutdown()
        self.midi.shutdown()
