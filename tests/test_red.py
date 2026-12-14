# SPDX-License-Identifier: GPL-3.0-or-later
"""Pruebas de la red (wifi con nmcli, IP para FileZilla) sin tocar la red real.

    python3 tests/test_red.py
"""
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alejandria import red  # noqa: E402

LISTA = '\n'.join([
    r'*:Casa Gilardi:72:WPA2',
    r':Casa Gilardi:40:WPA2',                 # mismo nombre, peor señal: se ignora
    r':Foro\:Café 5G:88:WPA2 WPA3',           # dos puntos escapados en el nombre
    r':INFINITUM-ABC:55:WPA2',
    r':Biblioteca libre:30:--',
    r':eduroam:61:WPA2 802.1X',               # red de institución: usuario y contraseña
    r'::90:WPA2',                              # red oculta: sin nombre
])
GUARDADAS = 'Casa Gilardi:802-11-wireless\nINFINITUM-ABC:802-11-wireless\nWired connection 1:802-3-ethernet\n'
IP = ('2: eth0    inet 192.168.100.60/24 brd 192.168.100.255 scope global dynamic eth0\\       valid_lft 86000sec\n'
      '3: wlan0    inet 192.168.100.56/24 brd 192.168.100.255 scope global dynamic noprefixroute wlan0\\  valid_lft 1sec\n')


class FakeRun:
    def __init__(self):
        self.llamadas = []
        self.clave_ok = 'secreta123'
        self.guardadas = GUARDADAS
        self.sin_keymgmt = {'INFINITUM-XYZ'}
        self.agregados = []
        self.eap_ok = 'ttls'          # la escuela de prueba usa TTLS: hay que llegar al segundo método

    def __call__(self, args, **kw):
        self.llamadas.append(args)
        out = err = ''; rc = 0
        if args[0] == 'ip':
            out = IP
        elif args[:2] == ['nmcli', '-t'] and 'list' in args:
            out = LISTA
        elif args[:2] == ['nmcli', '-t'] and 'connection' in args:
            out = self.guardadas
        elif args[:2] == ['nmcli', '-t'] and args[-1] == 'device':
            out = 'eth0:ethernet\nwlan0:wifi\nlo:loopback\n'
        elif 'rescan' in args:
            rc = 0
        elif 'add' in args:
            ssid = args[args.index('con-name') + 1]
            self.agregados.append(args)
            self.guardadas += f'{ssid}:802-11-wireless\n'
        elif 'connect' in args:
            ssid = args[args.index('connect') + 1]
            clave = args[args.index('password') + 1] if 'password' in args else ''
            if ssid in self.sin_keymgmt:
                rc, err = 4, 'Error: 802-11-wireless-security.key-mgmt: property is missing.'
                self.guardadas += f'{ssid}:802-11-wireless\n'
            elif clave != self.clave_ok:
                rc, err = 4, 'Error: Connection activation failed: Secrets were required, but not provided.'
                self.guardadas += f'{ssid}:802-11-wireless\n'     # nmcli deja la conexión creada
            else:
                self.guardadas += f'{ssid}:802-11-wireless\n'
        elif 'up' in args:
            ssid = args[-1]
            add = next((a for a in reversed(self.agregados) if a[a.index('con-name') + 1] == ssid), None)
            if add and 'wifi-sec.psk' in add and add[add.index('wifi-sec.psk') + 1] != self.clave_ok:
                rc, err = 4, 'Error: Connection activation failed: Secrets were required, but not provided.'
            elif add and '802-1x.eap' in add:
                v = lambda k: add[add.index(k) + 1]
                bien = (v('802-1x.identity'), v('802-1x.password')) == ('ana@escuela.edu.mx', 'Clave Escuela')
                if not bien or v('802-1x.eap') != self.eap_ok:
                    rc, err = 4, 'Error: Connection activation failed: (7) Secrets were required, but not provided.'
        elif 'delete' in args:
            ssid = args[-1]
            self.guardadas = '\n'.join(l for l in self.guardadas.splitlines() if not l.startswith(ssid + ':')) + '\n'
        return SimpleNamespace(returncode=rc, stdout=out, stderr=err)


def main():
    fake = FakeRun()
    red.subprocess.run = fake

    redes = red.redes()
    nombres = [r['ssid'] for r in redes]
    assert nombres[0] == 'Casa Gilardi' and redes[0]['conectada'] and redes[0]['senal'] == 72, redes[0]
    assert 'Foro:Café 5G' in nombres, 'los «:» escapados se leen bien'
    assert nombres.count('Casa Gilardi') == 1 and '' not in nombres, 'sin repetidos ni redes ocultas'
    assert nombres[1] == 'INFINITUM-ABC', 'las guardadas van después de la conectada'
    libre = next(r for r in redes if r['ssid'] == 'Biblioteca libre')
    assert not libre['segura'] and libre['seguridad'] == 'Abierta'
    assert any('--rescan' in c for c in fake.llamadas)
    print('redes: lista ok')

    # Contraseña equivocada → mensaje claro y no deja una conexión rota guardada
    try:
        red.conectar('Foro:Café 5G', 'equivocada1'); raise AssertionError('debió fallar')
    except red.RedError as e:
        assert str(e) == 'La contraseña no es correcta.', e
    assert 'Foro:Café 5G' not in red.guardadas(), 'se borró la conexión que no sirve'
    # Contraseña correcta
    assert red.conectar('Foro:Café 5G', 'secreta123') is True
    c = fake.llamadas[-1] if 'connect' in fake.llamadas[-1] else next(x for x in reversed(fake.llamadas) if 'connect' in x)
    assert c[-2:] == ['password', 'secreta123'] and 'Foro:Café 5G' in c
    # NetworkManager no deduce la seguridad («key-mgmt: property is missing») → perfil a mano
    assert red.conectar('INFINITUM-XYZ', 'secreta123') is True
    add = fake.agregados[-1]
    assert add[add.index('wifi-sec.key-mgmt') + 1] == 'wpa-psk' and add[add.index('ifname') + 1] == 'wlan0', add
    try:
        red.conectar('INFINITUM-XYZ', 'otraclave9'); raise AssertionError('debió fallar')
    except red.RedError as e:
        assert str(e) == 'La contraseña no es correcta.', e
    assert 'INFINITUM-XYZ' not in red.guardadas(), 'no deja perfiles rotos'
    assert any('rescan' in c for c in fake.llamadas), 'busca redes antes de conectar'
    # Guardada sin clave → «connection up»
    red.conectar('INFINITUM-ABC')
    assert any(x[-3:] == ['up', 'id', 'INFINITUM-ABC'] for x in fake.llamadas)
    # Validaciones
    for ssid, clave, msg in [('', '', 'Elige una red.'), ('X', 'corta', 'La contraseña del wifi tiene de 8 a 63 caracteres.')]:
        try:
            red.conectar(ssid, clave); raise AssertionError('debió fallar')
        except red.RedError as e:
            assert str(e) == msg, e
    print('redes: conectar ok')

    # Red de escuela o institución (802.1X): usuario + contraseña
    edu = next(r for r in red.redes(reescanear=False) if r['ssid'] == 'eduroam')
    assert edu['empresarial'] and edu['segura'], edu
    assert not next(r for r in red.redes(reescanear=False) if r['ssid'] == 'INFINITUM-ABC')['empresarial']
    n = len(fake.agregados)
    assert red.conectar('eduroam', 'Clave Escuela', usuario='  ana@escuela.edu.mx ') is True
    intentos = fake.agregados[n:]
    assert [a[a.index('802-1x.eap') + 1] for a in intentos] == ['peap', 'ttls'], 'prueba PEAP y luego TTLS'
    ult = intentos[-1]
    assert ult[ult.index('wifi-sec.key-mgmt') + 1] == 'wpa-eap'
    assert ult[ult.index('802-1x.identity') + 1] == 'ana@escuela.edu.mx', 'quita espacios del usuario'
    assert ult[ult.index('802-1x.phase2-auth') + 1] == 'mschapv2'
    assert '802-1x.system-ca-certs' not in ult, 'sin dominio configurado no se pide certificado'
    assert 'eduroam' in red.guardadas()
    n = len(fake.agregados)
    try:
        red.conectar('eduroam', 'mala', usuario='ana@escuela.edu.mx'); raise AssertionError('debió fallar')
    except red.RedError as e:
        assert 'usuario y contraseña' in str(e), e
    assert len(fake.agregados) - n == 3, 'probó los tres métodos'
    assert 'eduroam' not in red.guardadas(), 'no deja perfiles rotos'
    try:
        red.conectar('eduroam', '', usuario='ana'); raise AssertionError('debió fallar')
    except red.RedError as e:
        assert str(e) == 'Escribe tu contraseña.'
    assert red.conectar('eduroam', 'Clave Escuela', usuario='ana@escuela.edu.mx')     # contraseñas de cualquier largo
    red.DOMINIO_EAP = 'radius.escuela.edu.mx'
    red.conectar('eduroam', 'Clave Escuela', usuario='ana@escuela.edu.mx')
    ult = fake.agregados[-1]
    assert ult[ult.index('802-1x.domain-suffix-match') + 1] == 'radius.escuela.edu.mx' and ult[ult.index('802-1x.system-ca-certs') + 1] == 'yes'
    red.DOMINIO_EAP = ''
    print('redes: escuela / institución (802.1X) ok')

    st = red.estado('/var/lib/alejandria/grabaciones')
    assert st['wifi']['ssid'] == 'Casa Gilardi'
    assert st['ips'] == [{'interfaz': 'Cable', 'ip': '192.168.100.60'}, {'interfaz': 'Wi-Fi', 'ip': '192.168.100.56'}], st['ips']
    assert st['filezilla']['protocolo'] == 'SFTP' and st['filezilla']['puerto'] == 22 and st['filezilla']['servidor'] == '192.168.100.60'
    assert st['host'].endswith('.local')
    print('red: estado e IP ok')

    # Sin NetworkManager
    def sin_nmcli(args, **kw):
        if args[0] == 'nmcli':
            raise FileNotFoundError
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    red.subprocess.run = sin_nmcli
    try:
        red.redes(); raise AssertionError('debió fallar')
    except red.RedError as e:
        assert 'NetworkManager' in str(e)
    assert red.estado()['wifi'] is None
    print('red: sin nmcli ok')

    # Mensajes del servidor al iniciar sesión
    import types
    for m in ('sounddevice', 'soundfile'):
        sys.modules.setdefault(m, types.ModuleType(m))   # sin PortAudio en las pruebas
    from alejandria.app import mensaje_servidor
    assert 'todavía no está instalado' in mensaje_servidor(Exception('HTTP 404'))
    assert 'No hay conexión' in mensaje_servidor(Exception('HTTPSConnectionPool: Max retries exceeded'))
    print('iniciar sesión: mensajes ok')


if __name__ == '__main__':
    main()
