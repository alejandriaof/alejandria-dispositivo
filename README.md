# Dispositivo Alejandría

Software de código abierto del **Dispositivo Alejandría**, una grabadora basada en Raspberry Pi para registrar conciertos de la escena independiente. La grabación llega como **borrador privado** a tu cuenta en **[proyectoalejandria.org](https://proyectoalejandria.org)**, y desde ahí decides qué se publica.

- Graba desde una interfaz de audio USB, o desde un teclado MIDI, aunque no haya internet.
- Al terminar, convierte a MP3 de 320 kbps y sube a tu cuenta cuando hay wifi. Si la conexión se corta, la subida continúa donde se quedó.
- Se controla con una pantalla táctil de 800 × 480.
- Se conecta a redes de casa (WPA2/WPA3) **y a redes de escuelas o instituciones que piden usuario y contraseña** (802.1X, como eduroam).
- Nada se publica solo: tú decides qué registrar, conservar y compartir.

## Qué necesitas

| | |
|---|---|
| Raspberry Pi | Raspberry Pi 4 o 5 (2 GB o más) |
| Sistema | Raspberry Pi OS **64 bits con escritorio** (Trixie o Bookworm) |
| Pantalla | Pantalla táctil de 800 × 480 (por ejemplo, Raspberry Pi Touch Display) |
| Audio | Interfaz de audio USB compatible (*class compliant*) o teclado MIDI USB |
| Tarjeta | microSD de 32 GB o más |
| Cuenta | Una cuenta en [proyectoalejandria.org](https://proyectoalejandria.org) |

## Instalación

Se instala desde tu computadora (Windows, macOS o Linux), conectándote a la Raspberry por la red con SSH.

### 1. Prepara la tarjeta microSD

1. Descarga **Raspberry Pi Imager**: https://www.raspberrypi.com/software/
2. Elige tu modelo de Raspberry Pi y **Raspberry Pi OS (64-bit)**.
3. En **Personalización** o **Editar ajustes**:
   - **Nombre del equipo:** `alejandria`.
   - **Usuario y contraseña:** los que quieras. Anótalos.
   - **Wifi:** tu red, para la instalación.
   - **Servicios:** activa **SSH** con contraseña.
4. Graba la tarjeta, ponla en la Raspberry y enciéndela. Espera 2 o 3 minutos.

### 2. Conéctate desde tu computadora

En Windows abre **PowerShell** (o Terminal) y escribe, cambiando `usuario` por el tuyo:

```powershell
ssh usuario@alejandria.local
```

La primera vez pregunta si confías en el equipo: escribe `yes`. Luego pide tu contraseña; no se ve mientras escribes, es normal.

Si no encuentra `alejandria.local`, usa la IP de la Raspberry (la ves en tu módem o con una app como Fing): `ssh usuario@192.168.1.50`.

### 3. Descarga e instala Alejandría

Ya dentro de la Raspberry:

```bash
git clone https://github.com/alejandriaof/alejandria-dispositivo.git
cd alejandria-dispositivo
sudo bash install.sh
```

La instalación tarda de 5 a 15 minutos. Instala los paquetes, el servicio de Alejandría, los permisos para manejar el wifi y apagar desde la pantalla, la hora automática y la pantalla en modo kiosco.

Al terminar:

```bash
sudo reboot
```

Al reiniciar, la pantalla táctil abre Alejandría.

### 4. Vincula el dispositivo con tu cuenta

1. En la pantalla toca **Cuenta → Iniciar sesión**. Aparecen un código de 6 dígitos y un QR.
2. Escanea el QR con tu celular, o entra a **proyectoalejandria.org → Mi cuenta → Dispositivos**, y escribe el código.
3. Listo: lo que grabes llegará a tus borradores.

## Uso

- **Grabar:** conecta la interfaz de audio a la consola del foro y toca **Grabar**. El archivo se guarda en el dispositivo aunque no haya internet.
- **Subir:** con wifi, las grabaciones se suben solas. En **Grabaciones** ves el estado de cada una: *En el dispositivo*, *Subiendo*, *En borradores* o *No se subió*.
- **Wifi:** toca el indicador de wifi de la barra superior para elegir otra red.
  - **Red de casa:** elige la red y escribe la contraseña.
  - **Red de escuela o institución:** si la red es de tipo 802.1X (eduroam y muchas universidades), la pantalla te pide **usuario y contraseña**. Si tu red los pide pero la pantalla solo muestra contraseña, toca **«¿Tu red pide usuario?»**. El usuario suele llevar @ y dominio, por ejemplo `nombre@escuela.edu.mx`.
  - Las redes con **página de inicio de sesión en el navegador** (portal cautivo, como las de algunas cafeterías) no son compatibles: usa la de tu celular como hotspot.
- **Sacar archivos por cable o red:** en **Cuenta → Red e IP** ves la IP. Con FileZilla (SFTP, puerto 22, tu usuario y contraseña) entra a la carpeta **Grabaciones**.

## Actualizar

```bash
ssh usuario@alejandria.local
cd alejandria-dispositivo
git pull
sudo bash install.sh
sudo reboot
```

La actualización conserva tu configuración, tus grabaciones y la vinculación con tu cuenta.

## Configuración

Vive en `/etc/alejandria/config.json`. Las opciones principales:

| Opción | Para qué |
|---|---|
| `web_url` | Dirección de la web (`https://proyectoalejandria.org`). Va en el QR de vinculación. |
| `supabase_url`, `supabase_publishable_key` | Servidor de Alejandría. Son datos públicos. |
| `mp3_bitrate` | Calidad del MP3 final (320 kbps ≈ 144 MB por hora). |
| `web_bitrate` | Calidad de la copia que se publica en la web (128 kbps). |
| `wifi_eap_dominio` | Opcional. Dominio del servidor de autenticación de tu institución, por ejemplo `radius.escuela.edu.mx`. Con él, el dispositivo comprueba el certificado de la red antes de mandar tu contraseña. Pregúntalo al área de sistemas de tu escuela. |
| `delete_after_days` | Días para borrar del dispositivo lo ya subido (`0` = nunca). |

Después de editarla: `sudo systemctl restart alejandria`.

## Problemas comunes

- **No veo la interfaz en la pantalla:** revisa el servicio con `journalctl -u alejandria -f`.
- **«Falta el permiso para cambiar el wifi»:** corre de nuevo `sudo bash install.sh`.
- **No detecta la interfaz de audio:** desconéctala y conéctala de nuevo; revisa que sea *class compliant* (no requiere drivers).
- **Wifi de escuela que no conecta:** revisa usuario y contraseña. El dispositivo prueba PEAP y TTLS automáticamente; si tu institución usa certificados de cliente, por ahora no es compatible.

## Para desarrollo

```bash
python3 tests/test_red.py
python3 tests/test_dispositivo.py
python3 tests/test_midi.py
python3 tests/test_apagado.py
```

Estructura:
- `alejandria/`: servicio en Python (Flask), grabación, MP3, sincronización con la nube y wifi.
- `alejandria/ui/`: interfaz táctil (HTML, CSS y JS sin dependencias).
- `install.sh`: instalador.
- `systemd/` y `kiosk/`: servicio y pantalla en modo kiosco.

## Contacto

proyectoalejandriaa@gmail.com · [proyectoalejandria.org](https://proyectoalejandria.org)

## Licencia

Este software es libre: puedes usarlo, estudiarlo, modificarlo y compartirlo bajo los términos de la Licencia Pública General de GNU, versión 3 o cualquier versión posterior (GPL-3.0-or-later). Si distribuyes una versión modificada, debes compartir también su código bajo la misma licencia. Consulta el archivo LICENSE. © 2026 Proyecto Alejandría.
