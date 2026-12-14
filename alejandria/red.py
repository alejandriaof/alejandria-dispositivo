# SPDX-License-Identifier: GPL-3.0-or-later
"""Red del dispositivo: wifi (NetworkManager / nmcli) y datos para entrar por FileZilla.

Redes de casa (WPA2/WPA3 con contraseña) y redes de escuelas o instituciones (WPA2/WPA3-Enterprise,
802.1X, como eduroam), que piden usuario y contraseña.

Raspberry Pi OS Bookworm y Trixie usan NetworkManager. El servicio corre como la persona
de la Raspberry; install.sh agrega una regla de polkit que le permite manejar el wifi sin sudo.
"""
import getpass
import re
import socket
import subprocess

NMCLI = 'nmcli'
TIMEOUT_ESCANEO = 20
TIMEOUT_CONEXION = 45
CARPETA = '/var/lib/alejandria/grabaciones'

# Redes de institución (802.1X): métodos que se prueban en orden hasta que uno funcione.
# PEAP/MSCHAPv2 es el más común (eduroam y la mayoría de escuelas); TTLS lo usan algunas universidades.
METODOS_EAP = [('peap', 'mschapv2'), ('ttls', 'mschapv2'), ('ttls', 'pap')]
TIMEOUT_EAP = 30
# Opcional (config.json → "wifi_eap_dominio"): dominio del servidor de la institución, p. ej. "radius.unam.mx".
# Con él se valida el certificado del servidor y la contraseña no se manda a una red falsa con el mismo nombre.
DOMINIO_EAP = ''


class RedError(Exception):
    pass


def _nmcli(*args, timeout=10):
    try:
        r = subprocess.run([NMCLI, *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise RedError('Este sistema no tiene NetworkManager (nmcli).')
    except subprocess.TimeoutExpired:
        raise RedError('La red tardó demasiado en responder. Intenta de nuevo.')
    return r


def _campos(linea):
    """Parte una línea de `nmcli -t` respetando los ':' escapados (\\:)."""
    partes, actual, i = [], '', 0
    while i < len(linea):
        c = linea[i]
        if c == '\\' and i + 1 < len(linea):
            actual += linea[i + 1]; i += 2; continue
        if c == ':':
            partes.append(actual); actual = ''
        else:
            actual += c
        i += 1
    partes.append(actual)
    return partes


def redes(reescanear=True):
    """Redes wifi visibles, sin repetir nombre (se queda la de mejor señal), la conectada primero."""
    args = ['-t', '-f', 'IN-USE,SSID,SIGNAL,SECURITY', 'device', 'wifi', 'list']
    if reescanear:
        args += ['--rescan', 'yes']
    r = _nmcli(*args, timeout=TIMEOUT_ESCANEO)
    if r.returncode != 0:
        raise RedError(_mensaje(r.stderr) or 'No se pudo buscar redes.')
    conocidas = guardadas()
    vistas = {}
    for linea in r.stdout.splitlines():
        f = _campos(linea)
        if len(f) < 4 or not f[1].strip():
            continue                                  # redes ocultas: sin nombre
        uso, ssid, senal, seg = f[0] == '*', f[1], int(f[2] or 0), f[3].strip()
        previa = vistas.get(ssid)
        if previa and not uso and previa['senal'] >= senal and not previa['conectada']:
            continue
        if previa and previa['conectada'] and not uso:
            continue
        vistas[ssid] = {'ssid': ssid, 'senal': senal, 'segura': seg not in ('', '--'),
                        'seguridad': seg if seg not in ('', '--') else 'Abierta',
                        'empresarial': '802.1X' in seg.upper(),       # pide usuario y contraseña
                        'conectada': uso, 'guardada': ssid in conocidas}
    return sorted(vistas.values(), key=lambda x: (not x['conectada'], not x['guardada'], -x['senal']))


def guardadas():
    r = _nmcli('-t', '-f', 'NAME,TYPE', 'connection', 'show')
    nombres = set()
    for linea in r.stdout.splitlines():
        f = _campos(linea)
        if len(f) >= 2 and f[1] in ('802-11-wireless', 'wifi'):
            nombres.add(f[0])
    return nombres


def _interfaz_wifi():
    r = _nmcli('-t', '-f', 'DEVICE,TYPE', 'device')
    for linea in r.stdout.splitlines():
        f = _campos(linea)
        if len(f) >= 2 and f[1] == 'wifi':
            return f[0]
    return 'wlan0'


def _seguridad(ssid):
    """'sae' si la red es solo WPA3; 'wpa-psk' para WPA/WPA2 (y WPA2/WPA3 mixta)."""
    try:
        for r in redes(reescanear=False):
            if r['ssid'] == ssid:
                s = r['seguridad'].upper()
                return 'sae' if 'WPA3' in s and 'WPA2' not in s and 'WPA1' not in s else 'wpa-psk'
    except RedError:
        pass
    return 'wpa-psk'


def _borrar_perfil(ssid):
    if ssid in guardadas():
        _nmcli('connection', 'delete', 'id', ssid)


def conectar(ssid, clave='', usuario=''):
    """Se conecta a `ssid`. Si ya estaba guardada y no se da clave, usa la guardada.

    Con `usuario`: red de institución (802.1X) → ver _conectar_empresa.

    Con clave nueva: borra cualquier perfil viejo con ese nombre (uno roto provoca el error
    «key-mgmt: property is missing»), busca redes y se conecta. Si NetworkManager no logra
    deducir la seguridad, crea el perfil a mano (WPA2 o WPA3) y lo activa.
    """
    ssid = str(ssid or '').strip()
    if not ssid:
        raise RedError('Elige una red.')
    usuario = str(usuario or '').strip()
    if usuario:
        return _conectar_empresa(ssid, usuario, clave)
    if clave and not (8 <= len(clave) <= 63):
        raise RedError('La contraseña del wifi tiene de 8 a 63 caracteres.')
    espera = ['--wait', str(TIMEOUT_CONEXION)]
    if not clave and ssid in guardadas():
        r = _nmcli(*espera, 'connection', 'up', 'id', ssid, timeout=TIMEOUT_CONEXION + 5)
        if r.returncode != 0:
            raise RedError(_mensaje(r.stderr + r.stdout))
        return True

    if clave:
        _borrar_perfil(ssid)
    _nmcli('device', 'wifi', 'rescan', timeout=TIMEOUT_ESCANEO)        # que la red esté en la lista reciente
    args = [*espera, 'device', 'wifi', 'connect', ssid] + (['password', clave] if clave else [])
    r = _nmcli(*args, timeout=TIMEOUT_CONEXION + 5)
    if r.returncode == 0:
        return True
    salida = r.stderr + r.stdout

    if clave and 'key-mgmt' in salida:
        # Plan B: perfil hecho a mano con la seguridad de la red
        _borrar_perfil(ssid)
        add = _nmcli('connection', 'add', 'type', 'wifi', 'ifname', _interfaz_wifi(), 'con-name', ssid, 'ssid', ssid,
                     'wifi-sec.key-mgmt', _seguridad(ssid), 'wifi-sec.psk', clave)
        if add.returncode == 0:
            up = _nmcli(*espera, 'connection', 'up', 'id', ssid, timeout=TIMEOUT_CONEXION + 5)
            if up.returncode == 0:
                return True
            salida = up.stderr + up.stdout
        else:
            salida = add.stderr + add.stdout

    # Lo que no conectó no se queda guardado (si no, el siguiente intento falla igual)
    if clave:
        _borrar_perfil(ssid)
    raise RedError(_mensaje(salida))


def _conectar_empresa(ssid, usuario, clave):
    """Red de escuela o institución (WPA2/WPA3-Enterprise, 802.1X): usuario + contraseña.

    Crea el perfil a mano y prueba los métodos de METODOS_EAP en orden. Lo que no conecta no se guarda.
    """
    if not clave:
        raise RedError('Escribe tu contraseña.')
    if len(usuario) > 128 or len(clave) > 128:
        raise RedError('El usuario o la contraseña son demasiado largos.')
    wifi = _interfaz_wifi()
    _nmcli('device', 'wifi', 'rescan', timeout=TIMEOUT_ESCANEO)
    salida = ''
    for eap, fase2 in METODOS_EAP:
        _borrar_perfil(ssid)
        args = ['connection', 'add', 'type', 'wifi', 'ifname', wifi, 'con-name', ssid, 'ssid', ssid,
                'wifi-sec.key-mgmt', 'wpa-eap', '802-1x.eap', eap, '802-1x.phase2-auth', fase2,
                '802-1x.identity', usuario, '802-1x.password', clave, 'connection.autoconnect', 'yes']
        if DOMINIO_EAP:
            args += ['802-1x.system-ca-certs', 'yes', '802-1x.domain-suffix-match', DOMINIO_EAP]
        add = _nmcli(*args)
        if add.returncode != 0:
            salida = add.stderr + add.stdout
            break                                   # el perfil ni siquiera se pudo crear: no tiene caso seguir
        up = _nmcli('--wait', str(TIMEOUT_EAP), 'connection', 'up', 'id', ssid, timeout=TIMEOUT_EAP + 5)
        if up.returncode == 0:
            return True
        salida = up.stderr + up.stdout
        if 'no network with ssid' in salida.lower():
            break
    _borrar_perfil(ssid)
    raise RedError(_mensaje_empresa(salida))


def _mensaje_empresa(err):
    e = (err or '').lower()
    if 'no network with ssid' in e:
        return 'Esa red ya no está disponible. Busca de nuevo.'
    if 'not authorized' in e or 'insufficient privileges' in e:
        return 'Falta el permiso para cambiar el wifi. En la Raspberry corre de nuevo: sudo bash install.sh'
    if 'certificate' in e or 'domain' in e:
        return 'El certificado del servidor no coincide con el dominio configurado. Revisa «wifi_eap_dominio».'
    return ('No se pudo entrar con ese usuario y contraseña. Revísalos: en muchas escuelas el usuario lleva '
            '@ y el dominio (por ejemplo, nombre@escuela.edu.mx).')


def olvidar(ssid):
    r = _nmcli('connection', 'delete', 'id', str(ssid))
    if r.returncode != 0:
        raise RedError(_mensaje(r.stderr) or 'No se pudo olvidar la red.')


def _mensaje(err):
    e = (err or '').lower()
    if any(x in e for x in ('secrets were required', '802-11-wireless-security.psk', 'wrong password', 'invalid password',
                            'property is invalid')):
        return 'La contraseña no es correcta.'
    if 'key-mgmt' in e:
        return 'No se pudo configurar la seguridad de esa red. Revisa la contraseña e intenta de nuevo.'
    if 'no network with ssid' in e:
        return 'Esa red ya no está disponible. Busca de nuevo.'
    if 'not authorized' in e or 'insufficient privileges' in e:
        return 'Falta el permiso para cambiar el wifi. En la Raspberry corre de nuevo: sudo bash install.sh'
    if 'timeout' in e or 'timed out' in e:
        return 'La red no respondió a tiempo. Acércate al módem e intenta de nuevo.'
    if 'activation failed' in e or 'connection activation failed' in e:
        return 'No se pudo conectar. Revisa la contraseña o intenta de nuevo.'
    return (err or '').strip().splitlines()[-1][:160] if (err or '').strip() else 'No se pudo conectar.'


def direcciones():
    """IPs del dispositivo (sin la local 127.x), con su interfaz: [{'interfaz', 'ip'}]."""
    try:
        out = subprocess.run(['ip', '-4', '-o', 'addr', 'show', 'scope', 'global'],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        out = ''
    res = []
    for linea in out.splitlines():
        m = re.match(r'\d+:\s+(\S+)\s+inet\s+([\d.]+)/', linea)
        if m:
            res.append({'interfaz': 'Wi-Fi' if m.group(1).startswith('wl') else 'Cable' if m.group(1).startswith(('eth', 'en')) else m.group(1),
                        'ip': m.group(2)})
    return res


def estado(carpeta=CARPETA):
    """Red actual + datos para FileZilla."""
    try:
        conectada = next((x for x in redes(reescanear=False) if x['conectada']), None)
    except RedError:
        conectada = None
    ips = direcciones()
    host = socket.gethostname()
    return {
        'wifi': conectada,
        'ips': ips,
        'host': f'{host}.local',
        'filezilla': {
            'protocolo': 'SFTP', 'servidor': ips[0]['ip'] if ips else '', 'puerto': 22,
            'usuario': getpass.getuser(), 'carpeta': str(carpeta),
            'acceso': 'Grabaciones',          # acceso directo en la carpeta de inicio (lo crea install.sh)
        },
    }
