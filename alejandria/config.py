# SPDX-License-Identifier: GPL-3.0-or-later
"""Configuración del dispositivo Alejandría.

Se lee de /etc/alejandria/config.json (o de la variable ALEJANDRIA_CONFIG).
Los datos de grabaciones y credenciales viven en DATA_DIR.
"""
import json
import os
from pathlib import Path

CONFIG_PATH = Path(os.environ.get('ALEJANDRIA_CONFIG', '/etc/alejandria/config.json'))

DEFAULTS = {
    # Supabase (los mismos valores que js/supabase-config.js de la web)
    'supabase_url': '',                # https://TU-PROYECTO.supabase.co
    'supabase_publishable_key': '',    # sb_publishable_… (la pública; nunca la secret)
    'web_url': 'https://proyectoalejandria.org',  # dirección de la web: se muestra al vincular y va en el QR

    # Datos locales
    'data_dir': '/var/lib/alejandria',

    # Audio
    'sample_rate': 48000,          # se ajusta si la interfaz no lo soporta
    'max_channels': 2,
    'signal_threshold_db': -50.0,  # por encima de esto se considera que hay señal
    'min_free_mb': 500,            # espacio mínimo para empezar a grabar
    'stop_free_mb': 150,           # detiene la grabación si el disco baja de esto

    # Formato final
    'mp3_bitrate': 320,            # kbps (CBR). 320 ≈ 144 MB por hora
    'keep_lossless': False,        # True = conservar también el FLAC temporal en el dispositivo
    'web_bitrate': 128,            # copia web (la que se publica): 128 kbps o menos para que quepa en 50 MB

    # Teclado MIDI (ver midi.py)
    'preferred_source': 'audio',   # si hay interfaz de audio y teclado MIDI a la vez: 'audio' o 'midi'
    'midi_soundfont': '/usr/share/sounds/sf2/FluidR3_GM.sf2',
    'midi_program': 0,             # 0 piano · 4 piano eléctrico · 19 órgano · 48 cuerdas · 89 pad · null = lo que mande el teclado
    'midi_gain': 0.6,              # volumen del render (0.2 – 1.0; más alto puede saturar)
    'midi_reverb': True,
    'midi_tail_s': 3,              # segundos extra al final para que el sonido se apague natural

    # Sincronización
    'sync_interval_s': 15,
    'profile_interval_s': 30,      # cada cuánto pregunta si cambió el perfil en la web
    'chunk_mb': 8,                 # tamaño de cada parte en la subida reanudable
    'delete_after_days': 0,        # 0 = nunca borrar del dispositivo lo ya subido

    # Wifi de escuelas o instituciones (802.1X). Opcional: dominio del servidor de autenticación
    # (p. ej. "radius.escuela.edu.mx") para validar su certificado. Vacío = no se valida.
    'wifi_eap_dominio': '',

    # Interfaz táctil
    'ui_host': '127.0.0.1',
    'ui_port': 8080,
}


def load():
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding='utf-8')))
    cfg['data_dir'] = Path(cfg['data_dir'])
    (cfg['data_dir'] / 'grabaciones').mkdir(parents=True, exist_ok=True)
    return cfg
