/* Teclado en pantalla (usuario y contraseña del wifi). Sin dependencias.
   Teclado.montar(contenedor, { alEscribir(texto) }) · Teclado.poner(texto, { limite }) para cambiar de campo */
const Teclado = (() => {
  const LETRAS = [
    ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'],
    ['q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p'],
    ['a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', 'ñ'],
    ['⇧', 'z', 'x', 'c', 'v', 'b', 'n', 'm', '⌫'],
    ['?123', 'espacio', '.', '@', '-', '_'],
  ];
  const SIMBOLOS = [
    ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0'],
    ['!', '@', '#', '$', '%', '&', '*', '(', ')', '='],
    ['-', '_', '+', '/', '\\', ':', ';', '"', "'", '?'],
    ['¿', '¡', ',', '.', '<', '>', '[', ']', '⌫'],
    ['abc', 'espacio', '{', '}', '~', '|'],
  ];
  let texto = '', mayus = false, fijo = false, simbolos = false, op = {}, raiz = null, limite = 63;

  function pintar() {
    const filas = simbolos ? SIMBOLOS : LETRAS;
    raiz.innerHTML = '';
    for (const fila of filas) {
      const div = document.createElement('div');
      div.className = 'tk-fila';
      for (const t of fila) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'tk';
        b.dataset.t = t;
        if (t === '⇧') { b.classList.add('tk--acc'); b.classList.toggle('is-on', mayus); b.classList.toggle('is-fijo', fijo); b.textContent = '⇧'; }
        else if (t === '⌫') { b.classList.add('tk--acc'); b.textContent = '⌫'; b.setAttribute('aria-label', 'Borrar'); }
        else if (t === 'espacio') { b.classList.add('tk--espacio'); b.textContent = 'espacio'; }
        else if (t === '?123' || t === 'abc') { b.classList.add('tk--acc'); b.textContent = t; }
        else b.textContent = mayus && !simbolos ? t.toUpperCase() : t;
        div.appendChild(b);
      }
      raiz.appendChild(div);
    }
  }

  function pulsar(t) {
    if (t === '⌫') texto = texto.slice(0, -1);
    else if (t === '⇧') {
      // un toque: una mayúscula; dos toques seguidos: mayúsculas fijas
      if (mayus && !fijo) fijo = true; else if (fijo) { fijo = false; mayus = false; } else mayus = true;
      return pintar();
    } else if (t === '?123') { simbolos = true; return pintar(); }
    else if (t === 'abc') { simbolos = false; return pintar(); }
    else {
      const c = t === 'espacio' ? ' ' : (mayus && !simbolos ? t.toUpperCase() : t);
      if (texto.length < limite) texto += c;
      if (mayus && !fijo) { mayus = false; pintar(); }
    }
    op.alEscribir && op.alEscribir(texto);
  }

  // pointerdown: responde al toque sin esperar al «click» (más rápido en pantalla táctil)
  function alTocar(e) {
    const b = e.target.closest('.tk');
    if (!b) return;
    e.preventDefault();
    b.classList.add('is-press');
    setTimeout(() => b.classList.remove('is-press'), 120);
    pulsar(b.dataset.t);
  }

  return {
    montar(contenedor, opciones = {}) {
      raiz = contenedor; op = opciones;
      raiz.addEventListener('pointerdown', alTocar);
      pintar();
    },
    limpiar() { texto = ''; mayus = false; fijo = false; simbolos = false; limite = 63; if (raiz) pintar(); op.alEscribir && op.alEscribir(texto); },
    /** Cambia el texto que se edita (al pasar de «Usuario» a «Contraseña») sin avisar a alEscribir. */
    poner(t, opciones = {}) { texto = String(t || ''); if (opciones.limite) limite = opciones.limite; mayus = false; fijo = false; if (raiz) pintar(); },
    get texto() { return texto; },
    _pulsar: pulsar,   // para pruebas
  };
})();
