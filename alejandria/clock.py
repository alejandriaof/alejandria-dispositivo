# SPDX-License-Identifier: GPL-3.0-or-later
"""Reloj del dispositivo.

La Raspberry no siempre sabe la hora: sin internet (y sin batería en el RTC) puede
arrancar con una fecha equivocada. Como la cédula depende de la hora de la grabación,
guardamos también el tiempo monotónico y el boot_id; si la hora se sincroniza más tarde
en el mismo encendido, corregimos las marcas de tiempo antes de subir.
"""
import subprocess
import time
from datetime import datetime, timezone


def boot_id():
    try:
        with open('/proc/sys/kernel/random/boot_id') as f:
            return f.read().strip()
    except OSError:
        return ''


def is_synced():
    try:
        out = subprocess.run(['timedatectl', 'show', '-p', 'NTPSynchronized', '--value'],
                             capture_output=True, text=True, timeout=3).stdout.strip()
        return out == 'yes'
    except (OSError, subprocess.SubprocessError):
        return False


def now_iso(ts=None):
    """Fecha ISO 8601 con zona horaria local, p. ej. 2026-11-24T20:35:01-06:00."""
    return datetime.fromtimestamp(ts if ts is not None else time.time()).astimezone().isoformat(timespec='seconds')


def fix_times(meta):
    """Corrige started_at/ended_at si la grabación se hizo sin hora sincronizada.

    Devuelve True si se modificó `meta`.
    """
    if meta.get('clock_synced') or not is_synced():
        return False
    if meta.get('boot_id') != boot_id() or meta.get('mono_start') is None:
        return False   # se reinició desde entonces: no hay forma segura de corregir
    real_start = time.time() - (time.monotonic() - meta['mono_start'])
    meta['started_at'] = now_iso(real_start)
    meta['ended_at'] = now_iso(real_start + float(meta.get('duration_s') or 0))
    meta['clock_synced'] = True
    meta['clock_corrected'] = True
    return True


def utc_iso(local_iso):
    return datetime.fromisoformat(local_iso).astimezone(timezone.utc).isoformat(timespec='seconds')
