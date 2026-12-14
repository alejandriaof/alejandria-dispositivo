/* Dispositivo Alejandría — lógica de la pantalla táctil */
const $ = id => document.getElementById(id);
let S = null;            // último estado del servidor
let view = 'main';
let skipLink = sessionStorage.getItem('skipLink') === '1';

async function api(path, method = 'GET', payload) {
  const opts = { method };
  if (payload) { opts.headers = { 'Content-Type': 'application/json' }; opts.body = JSON.stringify(payload); }
  const r = await fetch(path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || 'Error');
  return body;
}

let antesDeRed = 'main';   // a dónde vuelve «Regresar» desde la pantalla de red

function show(name) {
  if (name === 'red' && view !== 'red' && view !== 'clave') antesDeRed = view;
  view = name;
  document.querySelectorAll('.view').forEach(v => v.classList.toggle('on', v.id === 'view-' + name));
  if (name === 'list') loadList();
  if (name === 'red') cargarRed(true);
  name === 'midi' ? MidiVisual.start() : MidiVisual.stop();
  updateBack();
}

/* ---------------------------------------------------- Regresar (barra superior)
   Igual que el prototipo de Figma:
   02 Código → 01 Inicio · 03/04/08 Principal → 01 (si no está vinculado)
   05 Grabando → deshabilitado · 06 Grabaciones → Principal · 07 Cuenta → la pantalla de antes */
const accountOpen = () => !$('modal-account').hidden || !$('modal-power').hidden;

function backAction() {
  if (!$('modal-power').hidden) return closePower;
  if (accountOpen()) return closeModal;
  if (view === 'code') return cancelPair;
  if (view === 'list') return () => show('main');
  if (view === 'clave') return conectando ? null : () => show('red');
  if (view === 'red') return () => show(antesDeRed === 'red' ? 'main' : antesDeRed);
  if ((view === 'main' || view === 'midi') && S && !S.linked) return () => {
    skipLink = false; sessionStorage.removeItem('skipLink'); show('link');
  };
  return null;
}

function updateBack() {
  const b = $('btn-nav-back');
  b.hidden = (view === 'link' || view === 'welcome') && !accountOpen();
  const recording = !!(S && S.recording.active);
  b.disabled = (recording && !accountOpen()) || !backAction();
}

function toast(msg) {
  for (const id of ['toast', 'toast-midi']) {
    $(id).textContent = msg || '';
    if (msg) setTimeout(() => { if ($(id).textContent === msg) $(id).textContent = ''; }, 5000);
  }
}

const hms = s => [s / 3600, (s % 3600) / 60, s % 60].map(n => String(Math.floor(n)).padStart(2, '0')).join(':');
const mmss = s => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

/* ------------------------------------------------------------------ estado */
async function poll() {
  try { S = await api('/api/state'); render(); } catch (_) { /* el servidor se está reiniciando */ }
  setTimeout(poll, 250);
}

function render() {
  // barra superior
  $('st-wifi-txt').textContent = S.online ? (S.ssid || 'En línea') : (S.ssid ? `${S.ssid} · sin internet` : 'Sin wifi');
  $('st-wifi').classList.toggle('ok', S.online);
  $('st-wifi').disabled = S.recording.active;
  const sync = $('st-sync');
  if (S.uploading) {
    sync.textContent = `Subiendo ${Math.round(100 * S.uploading.sent / Math.max(1, S.uploading.total))}%`;
    sync.className = 'pill busy';
  } else if (S.pending_count) {
    sync.textContent = `${S.pending_count} por subir`;
    sync.className = 'pill';
  } else {
    sync.textContent = S.linked ? 'Todo en la web' : 'Sin vincular';
    sync.className = S.linked ? 'pill ok' : 'pill';
  }

  // perfil (viene de la web): foto y @usuario en la barra, en lugar de «Cuenta»
  const P = S.linked && S.profile;
  $('btn-profile').hidden = !P;
  $('btn-account').hidden = !!P;
  if (P) {
    $('profile-user').textContent = P.username ? '@' + P.username : (P.name || 'Mi cuenta');
    setPhoto($('profile-img'), P);
  }
  document.querySelector('.bar').classList.toggle('bar--compact', !!P && !$('btn-nav-back').hidden);

  // recién vinculado: bienvenida (una vez)
  if (S.linked && S.pair_status === 'claimed' && P && sessionStorage.getItem('welcomed') !== P.username) {
    sessionStorage.setItem('welcomed', P.username || '1');
    $('welcome-hello').textContent = `¡Hola, ${(P.name || '').split(' ')[0] || 'bienvenida'}!`;
    $('welcome-user').textContent = P.username ? '@' + P.username : '';
    setPhoto($('welcome-img'), P);
    show('welcome');
  }

  // vinculación
  if (S.pairing) {
    if (view !== 'code') show('code');
    $('pair-code').textContent = S.pairing.code.replace(/(\d{3})(\d{3})/, '$1 $2');
    $('pair-url').textContent = S.pairing.url.replace(/^https?:\/\//, '').replace(/\.html$/, '');
    $('pair-qr-box').hidden = !S.pairing.qr;
    const qrSrc = `/api/qr.svg?c=${S.pairing.code}`;
    if (S.pairing.qr && $('pair-qr').getAttribute('src') !== qrSrc) $('pair-qr').src = qrSrc;
    $('pair-expire').textContent = `El código vence en ${mmss(Math.max(0, S.pairing.expires_ts - Date.now() / 1000))}`;
  } else if (view === 'code') {
    show(S.linked ? 'main' : 'link');
    if (S.linked) toast('');
    if (S.pair_status === 'expired') toast('El código venció. Genera uno nuevo.');
  } else if (!S.linked && !skipLink && (view === 'main' || view === 'midi') && !S.recording.active && view !== 'red') {
    show('link');
  }

  // con teclado MIDI, la pantalla principal es la vista visual
  const midiNow = S.input.present && S.input.kind === 'midi';
  if (view === 'main' && midiNow) show('midi');
  else if (view === 'midi' && !midiNow) show('main');

  // entrada: interfaz de audio o teclado MIDI
  const inp = S.input;
  const midi = inp.kind === 'midi';
  $('input-dot').classList.toggle('ok', inp.present);
  $('input-label').textContent = !inp.present ? 'Entrada'
    : midi ? 'Teclado MIDI detectado' : (inp.usb ? 'Interfaz USB detectada' : 'Entrada detectada');
  $('input-name').textContent = !inp.present ? 'Conecta una interfaz de audio o un teclado MIDI por USB'
    : midi ? `${inp.name} · se grabará como ${inp.instrument}`
    : `${inp.name} · ${inp.samplerate / 1000} kHz · ${inp.channels === 1 ? 'mono' : 'estéreo'}`;

  // con las dos fuentes conectadas se puede elegir
  const both = S.sources && S.sources.audio.present && S.sources.midi.present;
  const sw = $('btn-source');
  sw.hidden = !both;
  sw.disabled = S.recording.active;
  sw.textContent = S.source === 'midi' ? 'Usar audio' : 'Usar MIDI';

  // medidor: −60 dB … 0 dB (en MIDI sigue la fuerza con que tocas)
  const pct = Math.max(0, Math.min(100, (S.level_db + 60) / 60 * 100));
  $('meter').style.width = (inp.present ? pct : 0) + '%';
  $('signal-label').textContent = !inp.present ? 'Sin entrada'
    : midi ? (S.recording.active ? `Tocando · ${S.recording.notes || 0} notas` : (S.signal ? 'Tocando' : 'Teclado conectado: toca una tecla'))
    : S.signal ? `Señal ${S.level_db.toFixed(0)} dB` : 'Entrada conectada, sin señal';

  // grabación
  const rec = S.recording;
  const btn = $('btn-rec');
  btn.disabled = !inp.present && !rec.active;
  btn.classList.toggle('is-on', rec.active);
  btn.querySelector('.rec__text').textContent = rec.active ? 'Detener' : 'Grabar';
  $('timer').textContent = hms(rec.active ? rec.elapsed_s : 0);
  $('btn-list').disabled = rec.active;

  // vista MIDI
  MidiVisual.setRecording(rec.active && midi);
  const mb = $('btn-rec-midi');
  mb.classList.toggle('is-on', rec.active);
  mb.querySelector('.rec__text').textContent = rec.active ? 'Detener' : 'Grabar';
  $('btn-list-midi').disabled = rec.active;
  $('mv-timer').textContent = hms(rec.active ? rec.elapsed_s : 0);
  $('mv-notes').textContent = rec.active ? `Grabando · ${rec.notes || 0} ${rec.notes === 1 ? 'nota' : 'notas'}` : 'Listo para grabar';
  $('mv-label').textContent = `Teclado MIDI · ${inp.instrument || 'Piano'}`;
  $('mv-name').textContent = inp.name || '';
  const swm = $('btn-source-midi');
  swm.hidden = !both; swm.disabled = rec.active;
  if (S.error) toast(S.error);
  $('btn-power').disabled = rec.active;
  if (rec.active && !$('modal-power').hidden) closePower();
  updateBack();
}

/* ------------------------------------------------------------- grabaciones */
const STATUS = {
  pendiente: ['En el dispositivo', 'chip--local'],
  subiendo: ['Subiendo', 'chip--up'],
  subido: ['En la web', 'chip--web'],
  error: ['No se subió', 'chip--err'],
  grabando: ['Grabando', 'chip--up'],
  procesando: ['Convirtiendo MIDI', 'chip--up'],
  error_render: ['No se convirtió', 'chip--err'],
  convirtiendo: ['Convirtiendo a MP3', 'chip--up'],
  error_conversion: ['No se convirtió', 'chip--err'],
  en_borradores: ['En borradores', 'chip--web'],
};

async function loadList() {
  const items = await api('/api/recordings');
  const ul = $('list');
  ul.innerHTML = '';
  if (!items.length) { ul.innerHTML = '<li class="empty">Aún no hay grabaciones.</li>'; return; }
  for (const m of items) {
    const d = new Date(m.started_at);
    const [label, cls] = STATUS[m.status] || [m.status, 'chip--local'];
    const li = document.createElement('li');
    li.innerHTML = `
      <div>
        <p class="t">${d.toLocaleDateString('es-MX', { day: '2-digit', month: 'short' })} · ${d.toLocaleTimeString('es-MX', { hour: '2-digit', minute: '2-digit' })}</p>
        <p class="s">${m.source === 'midi' ? `MIDI · ${m.notes || 0} notas · ` : ''}${hms(m.duration_s || 0)} · ${((m.bytes || 0) / 1048576).toFixed(1)} MB${m.clock_synced ? '' : ' · hora sin confirmar'}${m.interrumpida ? ' · interrumpida' : ''}</p>
      </div>
      <span class="chip ${cls}">${label}</span>
      <span></span>`;
    if (['error', 'error_render', 'error_conversion'].includes(m.status)) {
      const b = document.createElement('button');
      b.className = 'retry'; b.type = 'button'; b.textContent = 'Reintentar';
      b.onclick = async () => { await api(`/api/recordings/${m.id}/retry`, 'POST'); loadList(); };
      li.lastElementChild.replaceWith(b);
    }
    ul.appendChild(li);
  }
}
setInterval(() => { if (view === 'list') loadList(); }, 3000);

/* ----------------------------------------------------------------- botones */
async function toggleRec() {
  try {
    if (S.recording.active) { await api('/api/record/stop', 'POST'); toast('Grabación guardada en el dispositivo.'); }
    else { await api('/api/record/start', 'POST'); toast(''); }
  } catch (e) { toast(e.message); }
}
$('btn-rec').onclick = toggleRec;
$('btn-rec-midi').onclick = toggleRec;
$('btn-list').onclick = () => show('list');
$('btn-list-midi').onclick = () => show('list');
$('btn-source-midi').onclick = () => $('btn-source').onclick();
$('btn-source').onclick = async () => {
  try { await api('/api/source', 'POST', { source: S.source === 'midi' ? 'audio' : 'midi' }); }
  catch (e) { toast(e.message); }
};
$('btn-nav-back').onclick = () => { const go = backAction(); if (go && !$('btn-nav-back').disabled) go(); };
$('btn-skip').onclick = () => { skipLink = true; sessionStorage.setItem('skipLink', '1'); show('main'); };

async function startPair() {
  try { await api('/api/pair/start', 'POST'); closeModal(); } catch (e) { show('main'); toast(e.message); }
}
$('btn-pair').onclick = startPair;
$('btn-login').onclick = startPair;
async function cancelPair() { await api('/api/pair/cancel', 'POST'); show(S && S.linked ? 'main' : 'link'); }
$('btn-pair-cancel').onclick = cancelPair;

function setPhoto(img, P) {
  const src = `/api/perfil/foto?v=${P.v || 0}`;
  img.hidden = !P.photo;
  if (P.photo && img.getAttribute('src') !== src) img.src = src;
}

function closeModal() { $('modal-account').hidden = true; updateBack(); }
$('btn-close').onclick = closeModal;
$('btn-profile').onclick = () => $('btn-account').onclick();
$('btn-welcome').onclick = () => show('main');
$('btn-account').onclick = () => {
  const P = S.linked && S.profile;
  $('account-profile').hidden = !P;
  if (P) {
    $('account-name').textContent = P.name || 'Tu cuenta';
    $('account-user').textContent = P.username ? '@' + P.username : '';
    setPhoto($('account-img'), P);
  }
  $('account-text').hidden = !!P;
  $('account-text').textContent = S.linked ? `Vinculado a ${S.owner_email || 'tu cuenta'}.` : 'Este dispositivo no está vinculado.';
  $('account-device').textContent = S.linked
    ? 'Perfil sincronizado con la web. Para cambiar tu foto o tu nombre, entra a tu perfil en la web. Lo que grabes llega a tus borradores.'
    : 'Las grabaciones se guardan aquí hasta que lo vincules.';
  $('btn-unlink').hidden = !S.linked;
  $('btn-login').hidden = S.linked;
  cargarEstadoRed();
  $('modal-account').hidden = false;
  updateBack();
};
/* -------------------------------------------------------- red: wifi e IP */
let conectando = false, redElegida = null, verClave = false;

function barras(senal) {
  const n = senal >= 75 ? 4 : senal >= 50 ? 3 : senal >= 25 ? 2 : 1;
  return `<span class="barras" aria-label="Señal ${senal}%">${[1, 2, 3, 4].map(i => `<i class="${i <= n ? 'on' : ''}" style="height:${4 + i * 4}px"></i>`).join('')}</span>`;
}
const candado = '<svg class="candado" width="12" height="14" viewBox="0 0 12 14" aria-label="Con contraseña"><rect x="1" y="6" width="10" height="7" rx="1.5" fill="currentColor"/><path d="M3.5 6V4.2a2.5 2.5 0 0 1 5 0V6" fill="none" stroke="currentColor" stroke-width="1.4"/></svg>';

async function cargarEstadoRed() {
  try {
    const r = await api('/api/red');
    $('red-ssid').textContent = r.wifi ? r.wifi.ssid : 'Sin wifi';
    const ip = r.ips.length ? r.ips.map(x => r.ips.length > 1 ? `${x.ip} (${x.interfaz})` : x.ip).join(' · ') : 'Sin conexión';
    $('red-ip').textContent = ip;
    $('account-ip').textContent = r.ips.length ? r.ips[0].ip : 'sin conexión';
    $('red-user').textContent = r.filezilla.usuario;
    $('red-host').textContent = r.host;
    $('red-dir').textContent = r.filezilla.carpeta;
  } catch (_) { /* sin servidor local, se reintenta al volver */ }
}

async function cargarRed(buscar) {
  cargarEstadoRed();
  const ul = $('redes');
  if (buscar) { ul.innerHTML = '<li class="empty">Buscando redes…</li>'; $('btn-red-buscar').disabled = true; }
  try {
    const r = await api(`/api/red/redes?buscar=${buscar ? 1 : 0}`);
    pintarRedes(r.redes);
  } catch (e) {
    ul.innerHTML = `<li class="empty">${e.message}</li>`;
  } finally { $('btn-red-buscar').disabled = false; }
}

function pintarRedes(lista) {
  const ul = $('redes');
  ul.innerHTML = '';
  if (!lista.length) { ul.innerHTML = '<li class="empty">No se encontraron redes. Toca «Buscar de nuevo».</li>'; return; }
  for (const r of lista) {
    const li = document.createElement('li');
    li.className = 'red' + (r.conectada ? ' is-on' : '');
    li.innerHTML = `${barras(r.senal)}
      <span class="red__nombre">${r.ssid.replace(/[<>&]/g, '')}</span>
      ${r.conectada ? '<span class="chip chip--web">Conectada</span>' : r.guardada ? '<span class="chip chip--local">Guardada</span>' : ''}
      ${r.segura ? candado : '<span class="abierta">Abierta</span>'}`;
    li.onclick = () => elegirRed(r);
    ul.appendChild(li);
  }
}

function elegirRed(r) {
  if (conectando) return;
  if (r.conectada) return toastRed(`Ya estás conectado a ${r.ssid}.`);
  if ((r.guardada || !r.segura) && !r.pedirDatos) return conectarRed(r.ssid, '');
  redElegida = r;
  $('clave-ssid').textContent = r.ssid;
  prepararClave(!!r.empresarial);
  show('clave');
}

/* Pantalla de contraseña: modo normal (solo contraseña) o de institución (usuario + contraseña) */
let empresa = false, campo = 'clave', usuarioTxt = '', claveTxt = '';

function prepararClave(esEmpresa) {
  empresa = esEmpresa;
  usuarioTxt = ''; claveTxt = ''; verClave = false;
  $('btn-clave-ver').textContent = 'Mostrar';
  $('view-clave').classList.toggle('is-empresa', empresa);
  $('clave-eyebrow').textContent = empresa ? 'Wifi de escuela o institución' : 'Contraseña del wifi';
  $('btn-clave-empresa').textContent = empresa ? 'Mi red solo pide contraseña' : '¿Tu red pide usuario?';
  avisoClave(empresa ? 'Escribe el usuario y la contraseña que te dio tu escuela o institución.' : 'Mínimo 8 caracteres.', true);
  Teclado.limpiar();
  campo = null;
  elegirCampo(empresa ? 'usuario' : 'clave');
}

function elegirCampo(c) {
  if (campo === 'usuario') usuarioTxt = Teclado.texto;
  else if (campo === 'clave') claveTxt = Teclado.texto;
  campo = c;
  $('campo-usuario').classList.toggle('is-activo', c === 'usuario');
  $('campo-clave').classList.toggle('is-activo', c === 'clave');
  Teclado.poner(c === 'usuario' ? usuarioTxt : claveTxt, { limite: empresa ? 128 : 63 });
  pintarCampos();
}

function datosListos() {
  return empresa ? usuarioTxt.trim().length > 0 && claveTxt.length > 0 : claveTxt.length >= 8;
}

function pintarCampos() {
  $('usuario-valor').textContent = usuarioTxt;
  $('clave-valor').textContent = verClave ? claveTxt : '•'.repeat(claveTxt.length);
  $('btn-clave-conectar').disabled = !datosListos() || conectando;
}

function toastRed(msg) {
  $('toast-red').textContent = msg || '';
  if (msg) setTimeout(() => { if ($('toast-red').textContent === msg) $('toast-red').textContent = ''; }, 6000);
}

async function conectarRed(ssid, clave, usuario = '') {
  conectando = true; updateBack();
  const enClave = view === 'clave';
  const aviso = enClave ? (m, info) => avisoClave(m, info) : toastRed;
  aviso(`Conectando a ${ssid}… puede tardar unos segundos.`, true);
  $('btn-clave-conectar').disabled = true;
  try {
    await api('/api/red/conectar', 'POST', { ssid, clave, usuario });
    conectando = false;
    show('red');
    toastRed(`Conectado a ${ssid}.`);
  } catch (e) {
    conectando = false;
    aviso(e.message);
    if (!enClave && /contraseña/i.test(e.message)) { redElegida = { ssid, segura: true, pedirDatos: true }; elegirRed(redElegida); avisoClave(e.message); }
  } finally {
    $('btn-clave-conectar').disabled = !datosListos() || conectando;
    updateBack();
  }
}

function avisoClave(msg, info = false) {
  $('clave-estado').textContent = msg || '';
  $('clave-estado').classList.toggle('is-info', info);
}

function pintarClave(t) {
  if (campo === 'usuario') usuarioTxt = t; else claveTxt = t;
  pintarCampos();
}
Teclado.montar($('teclado'), { alEscribir: pintarClave });
$('btn-clave-ver').onclick = (e) => { e.stopPropagation(); verClave = !verClave; $('btn-clave-ver').textContent = verClave ? 'Ocultar' : 'Mostrar'; pintarCampos(); };
$('campo-usuario').onclick = () => { if (empresa) elegirCampo('usuario'); };
$('campo-clave').onclick = () => elegirCampo('clave');
$('btn-clave-empresa').onclick = () => { if (!conectando) prepararClave(!empresa); };
$('btn-clave-cancelar').onclick = () => { if (!conectando) show('red'); };
$('btn-clave-conectar').onclick = () => {
  if (redElegida && datosListos()) conectarRed(redElegida.ssid, claveTxt, empresa ? usuarioTxt.trim() : '');
};
$('btn-red-buscar').onclick = () => cargarRed(true);
$('st-wifi').onclick = () => { if (!(S && S.recording.active)) { closeModal(); closePower(); show('red'); } };
$('btn-account-red').onclick = () => { closeModal(); show('red'); };
setInterval(() => { if (view === 'red' && !conectando) cargarEstadoRed(); }, 5000);

/* ------------------------------------------------------------------ apagar */
function closePower() { $('modal-power').hidden = true; updateBack(); }
$('btn-power').onclick = () => {
  if (S && S.recording.active) return toast('Detén la grabación antes de apagar.');
  closeModal();
  const n = S ? S.pending_count : 0;
  $('power-text').textContent = n
    ? `Tus grabaciones están guardadas. ${n === 1 ? 'Una' : n} por subir: se ${n === 1 ? 'subirá' : 'subirán'} sola${n === 1 ? '' : 's'} la próxima vez que lo enciendas con wifi.`
    : 'Tus grabaciones están guardadas en el dispositivo.';
  $('modal-power').hidden = false;
  updateBack();
};
$('btn-power-cancel').onclick = closePower;
$('btn-power-off').onclick = async () => {
  try {
    await api('/api/power/off', 'POST');
    closePower();
    MidiVisual.stop();
    $('screen-off').hidden = false;
  } catch (e) { closePower(); toast(e.message); }
};

$('btn-unlink').onclick = async () => {
  try { await api('/api/unlink', 'POST'); closeModal(); skipLink = false; sessionStorage.removeItem('skipLink'); show('link'); }
  catch (e) { closeModal(); toast(e.message); }
};

show('main');
poll();
