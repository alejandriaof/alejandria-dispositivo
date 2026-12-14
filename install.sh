#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Instalación de Dispositivo Alejandría en Raspberry Pi OS 64 bits con escritorio (Trixie o Bookworm)
# Uso:  sudo ./install.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "Ejecuta con sudo: sudo ./install.sh"; exit 1; fi
USER_NAME="${SUDO_USER:-pi}"
USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/alejandria

echo "→ Paquetes del sistema"
apt-get update
apt-get install -y python3-venv python3-flask python3-numpy python3-soundfile python3-requests python3-cffi \
                   libportaudio2 alsa-utils curl \
                   fluidsynth fluid-soundfont-gm python3-rtmidi \
                   lame python3-qrcode
# Trixie (Debian 13) usa el paquete "chromium"; Bookworm, "chromium-browser"
if grep -q 'VERSION_CODENAME=bookworm' /etc/os-release; then
  apt-get install -y chromium-browser wireless-tools
else
  apt-get install -y chromium
  apt-get install -y wireless-tools || true
fi

# FluidSynth trae un servicio de usuario que se queda escuchando MIDI; aquí solo lo usamos para convertir archivos
systemctl --global disable fluidsynth.service 2>/dev/null || true
systemctl --global mask fluidsynth.service 2>/dev/null || true

echo "→ Código en $APP"
mkdir -p "$APP"
cp -r "$SRC/alejandria" "$APP/"
python3 -m venv --system-site-packages "$APP/venv"
"$APP/venv/bin/pip" install --quiet -r "$SRC/requirements.txt"

echo "→ Configuración"
mkdir -p /etc/alejandria /var/lib/alejandria
if [[ ! -f /etc/alejandria/config.json ]]; then
  cp "$SRC/config.example.json" /etc/alejandria/config.json
else
  # Actualización: conserva tus ajustes, quita los de Firebase y agrega lo nuevo (Supabase, copia web)
  cp /etc/alejandria/config.json "/etc/alejandria/config.json.respaldo-$(date +%Y%m%d-%H%M)"
  python3 - "$SRC/config.example.json" /etc/alejandria/config.json <<'PY'
import json, sys
nuevo, actual = json.load(open(sys.argv[1])), json.load(open(sys.argv[2]))
for k in ('firebase_api_key', 'firebase_project_id', 'functions_region'):
    actual.pop(k, None)
for k, v in nuevo.items():
    if k not in actual or (k.startswith('supabase_') and 'PEGA-AQUI' in str(actual[k])):
        actual[k] = v
if any(d in str(actual.get('web_url', '')) for d in ('web.app', 'firebaseapp.com', '127.0.0.1', 'localhost', 'devtunnels')):
    actual['web_url'] = nuevo['web_url']          # direcciones de prueba o de Firebase → el dominio publicado
json.dump(actual, open(sys.argv[2], 'w'), ensure_ascii=False, indent=2)
PY
fi
if grep -q 'PEGA-AQUI' /etc/alejandria/config.json; then
  echo "   ⚠ Edita /etc/alejandria/config.json con los datos de tu proyecto de Supabase (URL y llave publishable)."
fi
chown -R "$USER_NAME":"$USER_NAME" /var/lib/alejandria
usermod -aG audio "$USER_NAME"

echo "→ Carpeta «Grabaciones» en el inicio (para verla directo en FileZilla)"
mkdir -p /var/lib/alejandria/grabaciones
ln -sfn /var/lib/alejandria/grabaciones "$USER_HOME/Grabaciones"
chown -h "$USER_NAME":"$USER_NAME" "$USER_HOME/Grabaciones"

echo "→ Permiso para apagar desde la pantalla"
SUDOERS=/etc/sudoers.d/alejandria
echo "$USER_NAME ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" > "$SUDOERS.tmp"
chmod 0440 "$SUDOERS.tmp"
if visudo -cf "$SUDOERS.tmp" >/dev/null; then mv "$SUDOERS.tmp" "$SUDOERS"; else rm -f "$SUDOERS.tmp"; echo "   ⚠ No se pudo crear el permiso de apagado"; fi

echo "→ Permiso para elegir la red wifi desde la pantalla"
mkdir -p /etc/polkit-1/rules.d
cat > /etc/polkit-1/rules.d/50-alejandria-red.rules <<RULES
// Alejandría: la persona del dispositivo puede buscar redes y conectarse al wifi desde la pantalla táctil
polkit.addRule(function (action, subject) {
  if (subject.user == "$USER_NAME" && action.id.indexOf("org.freedesktop.NetworkManager.") == 0) {
    return polkit.Result.YES;
  }
});
RULES
systemctl restart polkit 2>/dev/null || true

echo "→ Zona horaria y hora por internet"
timedatectl set-timezone America/Mexico_City
timedatectl set-ntp true

echo "→ Servicio"
sed "s/__USER__/$USER_NAME/" "$SRC/systemd/alejandria.service" > /etc/systemd/system/alejandria.service
systemctl daemon-reload
systemctl enable --now alejandria.service

echo "→ Pantalla en modo kiosco"
AUTOSTART="$USER_HOME/.config/labwc/autostart"
mkdir -p "$(dirname "$AUTOSTART")"
grep -q "alejandria-kiosk" "$AUTOSTART" 2>/dev/null || cat "$SRC/kiosk/autostart" >> "$AUTOSTART"
chown -R "$USER_NAME":"$USER_NAME" "$USER_HOME/.config/labwc"

echo
echo "Listo. Reinicia la Raspberry (sudo reboot) para abrir la interfaz en la pantalla."
echo "Registro del servicio:  journalctl -u alejandria -f"
