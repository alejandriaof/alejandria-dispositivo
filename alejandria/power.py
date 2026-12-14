# SPDX-License-Identifier: GPL-3.0-or-later
"""Apagado seguro desde la pantalla.

Desconectar la Raspberry de golpe puede dañar la tarjeta SD. Antes de apagar:
se detiene y guarda la grabación en curso y se cierran los archivos; luego
`systemctl poweroff` apaga el sistema ordenadamente.

El servicio corre sin privilegios. install.sh agrega una regla en
/etc/sudoers.d/alejandria que solo permite este comando, sin contraseña:
    <usuario> ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff
"""
import subprocess
import threading
import time

CMD = ['sudo', '-n', '/usr/bin/systemctl', 'poweroff']


def allowed():
    """¿El servicio tiene permiso para apagar? (sin ejecutar nada)"""
    try:
        r = subprocess.run(['sudo', '-n', '-l', *CMD[2:]], capture_output=True, text=True, timeout=5)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def poweroff(before=lambda: None, delay=1.5):
    """Deja que la pantalla muestre «Apagando…», guarda todo y apaga."""
    def run():
        time.sleep(delay)
        try:
            before()
        finally:
            subprocess.run(CMD, capture_output=True, timeout=30)
    threading.Thread(target=run, name='poweroff', daemon=False).start()
