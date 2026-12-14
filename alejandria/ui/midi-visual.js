/* Dispositivo Alejandría — «Cinta»: vista visual para grabar con teclado MIDI
 *
 * La cinta continua de la visualización de datos se vuelve instrumento:
 * 32 hebras (opacidad 0.30 + 0.24t, amplitud × (0.3 + 0.7t), misma geometría que
 * «Festivales · cinta continua»). En silencio la cinta se cierra en una banda de 11 px.
 * Cada nota la pulsa como a una cuerda:
 *   · dónde: la altura de la nota (grave a la izquierda, agudo a la derecha, como el teclado)
 *   · cuánto: la fuerza con que tocas; la onda se abre desde ese punto y se apaga como un piano
 *   · color: el registro, con la escala del medidor (violeta graves → magenta → terracota agudos)
 *   · el pedal sostiene las hebras, igual que sostiene las cuerdas
 * Abajo, el «sedimento»: cada nota deja una barra (las barras de las ondas de la marca)
 * que crece y no se borra. Es el archivo de la toma: nada de lo tocado se pierde.
 */
(() => {
  const W = 800, H = 424;
  const cv = document.getElementById('midi-canvas');
  const ctx = cv.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  cv.width = W * dpr; cv.height = H * dpr; ctx.scale(dpr, dpr);

  const STRANDS = 32, CY = 178, BAND = 112, REST = 11;
  const SED_BASE = 318, SED_MAX = 46;
  const X0 = 28, X1 = 772, LO = 21, HI = 108;          // las 88 teclas
  const FONT = '"Helvetica Neue LT Pro", "Helvetica Neue", Helvetica, Arial, sans-serif';
  const CREMA = '235,227,218';

  const reg = n => (Math.min(HI, Math.max(LO, n)) - LO) / (HI - LO);
  const xOf = n => X0 + reg(n) * (X1 - X0);
  const NAMES = ['Do', 'Do♯', 'Re', 'Re♯', 'Mi', 'Fa', 'Fa♯', 'Sol', 'Sol♯', 'La', 'La♯', 'Si'];
  const noteName = n => NAMES[n % 12] + (Math.floor(n / 12) - 1);
  const PAL = [[58, 53, 216], [213, 0, 168], [202, 98, 53]];   // violeta, magenta, terracota
  function colorOf(n) {
    const u = reg(n), s = u < 0.5 ? 0 : 1, f = u < 0.5 ? u / 0.5 : (u - 0.5) / 0.5;
    return PAL[s].map((v, i) => Math.round(v + (PAL[s + 1][i] - v) * f)).join(',');
  }

  let exciters = [];          // notas sonando: {n, x, vel, born, rel, col, u}
  let labels = [];            // nombres de nota que flotan
  let sed = new Float32Array(128), sedShown = new Float32Array(128), count = new Uint32Array(128);
  let pedal = false, energy = 0, lastNote = 0, running = false, recording = false;
  let summary = null;         // {notes, top, until}

  /* ----------------------------------------------------------- eventos */
  function handle(ev) {
    const now = performance.now();
    if (ev.type === 'on') {
      const col = colorOf(ev.note);
      exciters.push({ n: ev.note, x: xOf(ev.note), vel: ev.vel, born: now, rel: null, held: true, col, u: reg(ev.note) });
      if (exciters.length > 48) exciters.shift();
      // un nombre nuevo reemplaza a los que estén muy cerca, para que se lean al tocar rápido
      labels = labels.filter(l => Math.abs(l.x - xOf(ev.note)) > 34);
      labels.push({ text: noteName(ev.note), x: xOf(ev.note), born: now, col });
      if (labels.length > 8) labels.shift();
      sed[ev.note] += 0.35 + 0.65 * ev.vel / 127;
      count[ev.note]++;
      lastNote = now; summary = null;
    } else if (ev.type === 'off') {
      for (const e of exciters) if (e.n === ev.note && e.held) { e.held = false; if (!pedal) e.rel = now; }
    } else if (ev.type === 'pedal') {
      pedal = ev.on;
      if (!pedal) for (const e of exciters) if (!e.held && e.rel === null) e.rel = now;
      document.getElementById('mv-pedal').hidden = !pedal;
    }
  }

  function amp(e, now) {
    const age = (now - e.born) / 1000;
    let a = (0.25 + 0.75 * e.vel / 127) * 24 * Math.exp(-age / (2.4 - 1.4 * e.u)) * Math.min(1, age / 0.025);
    if (e.rel !== null) a *= Math.exp(-(now - e.rel) / 260);
    return a;
  }

  /* ------------------------------------------------------------ dibujo */
  function frame() {
    if (!running) return;
    const now = performance.now();
    ctx.clearRect(0, 0, W, H);

    // ondas activas
    const act = [];
    let total = 0;
    for (const e of exciters) {
      const a = amp(e, now);
      if (a < 0.25) continue;
      const age = (now - e.born) / 1000;
      act.push({ e, a, age, sigma: 16 + 130 * (1 - Math.exp(-age * 1.8)),
                 k: 2 * Math.PI / (96 - 70 * e.u), w: 2 * Math.PI * (1.1 + 2.6 * e.u) });
      total += a;
    }
    exciters = exciters.filter(e => amp(e, now) >= 0.25 || e.held);
    energy += (Math.min(1, total / 30) - energy) * 0.07;
    const spread = REST + (BAND - REST) * Math.max(energy, pedal ? 0.25 : 0);

    // hebras: base crema + color de cada nota donde vibra
    const disp = (x, t, phase) => {
      let d = 0;
      for (const o of act) {
        const dx = x - o.e.x;
        if (Math.abs(dx) > o.sigma * 3) continue;
        d += o.a * Math.exp(-(dx * dx) / (2 * o.sigma * o.sigma)) * Math.sin(dx * o.k - o.age * o.w + phase);
      }
      return d * (0.3 + 0.7 * t);
    };
    ctx.lineWidth = 1;
    for (let i = 0; i < STRANDS; i++) {
      const t = i / (STRANDS - 1), y0 = CY + (t - 0.5) * spread, phase = t * 1.3;
      ctx.beginPath();
      for (let x = X0 - 20; x <= X1 + 20; x += 6) {
        const y = y0 + disp(x, t, phase);
        x === X0 - 20 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      }
      ctx.strokeStyle = `rgba(${CREMA},${(0.30 + 0.24 * t) * 0.55})`;
      ctx.stroke();
      for (const o of act) {
        const half = o.sigma * 2.2, alpha = Math.min(1, o.a / 14) * (0.45 + 0.5 * t);
        ctx.beginPath();
        for (let x = o.e.x - half; x <= o.e.x + half; x += 4) {
          const y = y0 + disp(x, t, phase);
          x === o.e.x - half ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
        }
        ctx.strokeStyle = `rgba(${o.e.col},${alpha})`;
        ctx.stroke();
      }
    }

    // nombres de nota
    ctx.font = `600 13px ${FONT}`; ctx.textAlign = 'center';
    labels = labels.filter(l => now - l.born < 1600);
    for (const l of labels) {
      const p = (now - l.born) / 1600;
      ctx.fillStyle = `rgba(${l.col},${1 - p})`;
      ctx.fillText(l.text, l.x, CY - spread / 2 - 26 - 22 * p);
    }

    // sedimento: una barra de 2 px por tecla, crece con cada nota y no se borra
    ctx.fillStyle = `rgba(${CREMA},0.15)`;
    ctx.fillRect(X0, SED_BASE, X1 - X0, 1);
    for (let n = LO; n <= HI; n++) {
      if (n % 12 === 0) { ctx.fillStyle = `rgba(${CREMA},0.3)`; ctx.fillRect(xOf(n) - 0.5, SED_BASE + 3, 1, 4); }
      sedShown[n] += (sed[n] - sedShown[n]) * 0.15;
      if (sedShown[n] < 0.01) continue;
      const h = SED_MAX * (1 - Math.exp(-sedShown[n] / 5));
      ctx.fillStyle = `rgba(${colorOf(n)},0.9)`;
      ctx.fillRect(xOf(n) - 1, SED_BASE - h, 2, h);
    }

    // invitación / resumen de la toma
    ctx.textAlign = 'center';
    if (summary && now < summary.until) {
      ctx.fillStyle = 'rgb(213,0,168)'; ctx.font = `600 12px ${FONT}`;
      ctx.fillText('REGISTRO GUARDADO', W / 2, CY - 70);
      ctx.fillStyle = `rgb(${CREMA})`; ctx.font = `700 20px ${FONT}`;
      ctx.fillText(summary.text, W / 2, CY - 44);
    } else if (!recording && now - lastNote > 6000 && energy < 0.05) {
      ctx.fillStyle = `rgba(${CREMA},0.6)`; ctx.font = `14px ${FONT}`;
      ctx.fillText(sed.some(v => v) ? 'Toca «Grabar» para registrar' : 'Toca una tecla', W / 2, CY + 40);
    }
    requestAnimationFrame(frame);
  }

  function summarize() {
    let total = 0, top = -1;
    for (let n = 0; n < 128; n++) { total += count[n]; if (top < 0 || count[n] > count[top]) top = n; }
    if (!total) return null;
    let low = 0, mid = 0, high = 0;
    for (let n = 0; n < 128; n++) { const u = reg(n); (u < 0.38 ? (low += count[n]) : u < 0.62 ? (mid += count[n]) : (high += count[n])); }
    const where = low >= mid && low >= high ? 'graves' : high >= mid ? 'agudos' : 'medios';
    return `${total} ${total === 1 ? 'nota' : 'notas'} · más tocada: ${noteName(top)} · sobre todo en los ${where}`;
  }

  /* ------------------------------------------------------ API para app.js */
  window.MidiVisual = {
    start() { if (!running) { running = true; requestAnimationFrame(frame); } },
    stop() { running = false; },
    setRecording(active) {
      if (active && !recording) {               // empieza una toma: sedimento nuevo
        sed.fill(0); count.fill(0); summary = null;
      } else if (!active && recording) {
        const text = summarize();
        if (text) summary = { text, until: performance.now() + 12000 };
      }
      recording = active;
    },
    inject: evs => [].concat(evs).forEach(handle),   // para pruebas sin teclado
  };

  const es = new EventSource('/api/midi/stream');
  es.onmessage = e => { try { JSON.parse(e.data).forEach(handle); } catch (_) { /* mensaje incompleto */ } };
})();
