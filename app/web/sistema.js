/* Engrane del menú (solo perfil admin): «Salud del sistema» y «Acerca de».
   Todo se pide al servidor con la sesión del admin (/api/admin/salud-sistema, /logs, /acerca): esta página no lleva nada del sistema escrito dentro,
   así que quien no ha iniciado sesión como admin no ve ni la arquitectura. Solo lee: no hay botones que cambien algo. */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const PERIODO_MS = 20000;
  const ZONA = 'America/Mexico_City';

  /* Construye elementos sin innerHTML: todo texto entra como texto. */
  const h = (tag, attrs, ...hijos) => {
    const el = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (v === null || v === undefined || v === false) return;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k in el && k !== 'list' && k !== 'form') el[k] = v;
      else el.setAttribute(k, v === true ? '' : v);
    });
    hijos.flat().forEach((c) => { if (c !== null && c !== undefined && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c))); });
    return el;
  };
  const vaciar = (el) => { while (el && el.firstChild) el.removeChild(el.firstChild); };

  const api = async (ruta, sondeo) => {
    let r;
    try {
      r = await fetch(ruta, { credentials: 'same-origin', cache: 'no-store', headers: sondeo ? { 'X-Sondeo': '1' } : {} });
    } catch (e) {
      return { ok: false, status: 0, datos: { error: 'No hay conexión con el servidor.' } };
    }
    let datos = {};
    try { datos = await r.json(); } catch (e) { /* sin cuerpo */ }
    if (r.status === 401) window.dispatchEvent(new Event('dash:sesion-vencida'));
    return { ok: r.ok, status: r.status, datos };
  };

  /* ---------- formatos ---------- */
  const num = new Intl.NumberFormat('es-MX');
  const fechaHora = (iso) => {
    if (!iso) return '—';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('es-MX', { timeZone: ZONA, day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }).format(d).replace(/\./g, '');
  };
  const dur = (seg) => {
    if (seg === null || seg === undefined) return '—';
    if (seg < 90) return Math.round(seg) + ' s';
    if (seg < 5400) return Math.round(seg / 60) + ' min';
    if (seg < 172800) return (seg / 3600).toFixed(1).replace(/\.0$/, '') + ' h';
    return Math.floor(seg / 86400) + ' días';
  };
  const hace = (seg) => (seg === null || seg === undefined ? '—' : 'hace ' + dur(seg));
  const bytes = (n) => {
    if (n === null || n === undefined) return '—';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0, v = n;
    while (v >= 1024 && i < u.length - 1) { v /= 1024; i += 1; }
    return (i === 0 ? String(Math.round(v)) : v.toFixed(v >= 100 ? 0 : 1)) + ' ' + u[i];
  };
  const horasTexto = (horas) => {
    if (horas === null || horas === undefined) return '—';
    const d = Math.floor(horas / 24), r = Math.round(horas - d * 24);
    return num.format(horas) + ' h' + (horas >= 24 ? ' (' + d + ' d ' + r + ' h)' : '');
  };
  const siNo = (v) => (v ? 'Sí' : 'No');

  /* ---------- piezas ---------- */
  const SEMAFORO = { ok: ['verde', '✓', 'En orden'], aviso: ['amarillo', '!', 'Atención'], error: ['rojo', '✕', 'Falla'], sin_datos: ['', '–', 'Sin datos'] };
  const pill = (estado, texto) => {
    const [clase, icono, defecto] = SEMAFORO[estado] || SEMAFORO.sin_datos;
    return h('span', { class: 'fg-pill adm-pill sis-pill' + (clase ? ' fg-pill--' + clase : ''), 'data-estado': estado },
      h('span', { class: 'ic', 'aria-hidden': 'true', text: icono }), texto || defecto);
  };
  const filas = (pares) => h('dl', { class: 'fg-rows' }, pares.filter(Boolean).map(([k, v]) => h('div', null, h('dt', { text: k }), h('dd', null, v))));
  const tarjeta = (id, titulo, estado, ...hijos) => h('section', { class: 'fg-card sis-card', id }, h('div', { class: 'sis-card-cab' }, h('h2', { class: 'fg-h', text: titulo }), estado ? pill(estado) : null), hijos);
  const tabla = (cabecera, cuerpo, numericas) => h('div', { class: 'fg-scroll' }, h('table', { class: 'fg-table' },
    h('thead', null, h('tr', null, cabecera.map((c, i) => h('th', { class: (numericas || []).includes(i) ? 'num' : '', text: c })))),
    h('tbody', null, cuerpo.map((f) => h('tr', null, f.map((c, i) => h('td', { class: (numericas || []).includes(i) ? 'num' : '' }, c)))))));

  /* ---------- estado ---------- */
  const est = { perfil: null, activo: false, sub: 'salud', timer: null, auto: true, armada: false, ocupado: { salud: false, logs: false, acerca: false },
                filtro: { servicio: 'todos', nivel: 'todo', n: 200, buscar: '' }, busca: null };

  /* ---------- Salud del sistema ---------- */
  const armarSalud = () => {
    const raiz = $('sis-salud');
    vaciar(raiz);
    const selServ = h('select', { class: 'dash-select', id: 'sis-log-servicio', 'aria-label': 'Servicio' },
      h('option', { value: 'todos', text: 'Todos los servicios' }), h('option', { value: 'tablero', text: 'Tablero' }),
      h('option', { value: 'telegram', text: 'Receptor de Telegram' }), h('option', { value: 'ia', text: 'Lectura con Claude' }));
    const selNivel = h('select', { class: 'dash-select', id: 'sis-log-nivel', 'aria-label': 'Nivel' },
      h('option', { value: 'todo', text: 'Todo' }), h('option', { value: 'aviso', text: 'Avisos y errores' }), h('option', { value: 'error', text: 'Solo errores' }));
    const selN = h('select', { class: 'dash-select', id: 'sis-log-n', 'aria-label': 'Cantidad de líneas' },
      h('option', { value: '100', text: '100 líneas' }), h('option', { value: '200', text: '200 líneas', selected: true }), h('option', { value: '500', text: '500 líneas' }));
    const buscar = h('input', { class: 'fg-in', id: 'sis-log-buscar', type: 'search', placeholder: 'Buscar en el log…', 'aria-label': 'Buscar en el log', autocomplete: 'off', maxLength: 60 });
    const recargarLogs = () => cargarLogs(false);
    selServ.addEventListener('change', () => { est.filtro.servicio = selServ.value; recargarLogs(); });
    selNivel.addEventListener('change', () => { est.filtro.nivel = selNivel.value; recargarLogs(); });
    selN.addEventListener('change', () => { est.filtro.n = +selN.value; recargarLogs(); });
    buscar.addEventListener('input', () => { est.filtro.buscar = buscar.value.trim(); clearTimeout(est.busca); est.busca = setTimeout(recargarLogs, 350); });
    const auto = h('input', { type: 'checkbox', id: 'sis-auto', checked: est.auto });
    auto.addEventListener('change', () => { est.auto = auto.checked; });
    raiz.append(
      h('section', { class: 'fg-card sis-card', id: 'sis-resumen' }),
      h('div', { class: 'sis-cabbar' },
        h('span', { class: 'fg-cap', id: 'sis-hora', role: 'status', text: 'Cargando…' }),
        h('label', { class: 'adm-ver', for: 'sis-auto' }, auto, 'Actualizar solo cada ' + PERIODO_MS / 1000 + ' s'),
        h('button', { type: 'button', class: 'adm-accion', id: 'sis-actualizar', text: 'Actualizar ahora', onclick: () => { cargarSalud(false); cargarLogs(false); } })),
      h('div', { class: 'sis-tarjetas', id: 'sis-tarjetas' }),
      h('section', { class: 'fg-card sis-card', id: 'sis-logs' },
        h('div', { class: 'sis-card-cab' }, h('h2', { class: 'fg-h', text: 'Registro de eventos (log)' })),
        h('div', { class: 'sis-log-ctl' }, selServ, selNivel, selN, buscar),
        h('div', { class: 'sis-log-lista', id: 'sis-log-lista', tabindex: '0', role: 'region', 'aria-label': 'Líneas del log' }),
        h('p', { class: 'fg-cap', id: 'sis-log-pie' })));
    est.armada = true;
  };

  const pintarResumen = (d) => {
    const c = $('sis-resumen');
    vaciar(c);
    const n = d.puntos.length;
    const titulo = d.general === 'ok' ? 'Todo en orden' : n === 1 ? '1 punto requiere atención' : n + ' puntos requieren atención';
    c.append(h('div', { class: 'sis-card-cab' }, h('h2', { class: 'fg-h', text: 'Estado general' }), pill(d.general, titulo)));
    if (!n) {
      c.append(h('p', { class: 'fg-cap', text: 'Los servicios responden, los respaldos están al día, hay espacio en disco y no hay pendientes por atender.' }));
      return;
    }
    c.append(h('ul', { class: 'sis-puntos' }, d.puntos.map((p) => h('li', { class: 'sis-punto sis-punto--' + p.nivel }, pill(p.nivel, p.nivel === 'error' ? 'Falla' : 'Atención'), h('span', null, h('b', { text: p.donde + ': ' }), p.texto)))));
  };

  const pintarServicios = (d) => h('section', { class: 'fg-card sis-card sis-servicios', id: 'sis-servicios' },
    h('div', { class: 'sis-card-cab' }, h('h2', { class: 'fg-h', text: 'Servicios' })),
    h('div', { class: 'sis-serv-grid' }, d.servicios.map((s) => h('div', { class: 'sis-serv', id: 'sis-serv-' + s.id },
      h('div', { class: 'sis-serv-cab' }, h('b', { text: s.nombre }), pill(s.estado)),
      h('p', { class: 'fg-cap', text: s.detalle }),
      filas([['Última señal', s.visto_seg === null ? '—' : s.id === 'tablero' ? 'ahora' : hace(s.visto_seg)], ['Límite sano', s.limite_seg ? 'menos de ' + dur(s.limite_seg) : '—'], ['En línea', s.en_linea_seg === null ? '—' : dur(s.en_linea_seg)]])))));

  const pintarTarjetas = (d) => {
    const t = d.telegram, r = d.revision, p = d.pagos, b = d.respaldos, k = d.disco, bd = d.base, cf = d.config;
    const cont = $('sis-tarjetas');
    vaciar(cont);
    cont.append(pintarServicios(d));
    cont.append(tarjeta('sis-revision', 'Registros por revisar', r.estado,
      h('p', { class: 'fg-cap', text: r.detalle }),
      tabla(['Tabla', 'Rojo', 'Amarillo', 'El más viejo'], r.tablas.map((x) => [x.tabla === 'ingresos' ? 'Ingresos' : 'Egresos', String(x.rojo), String(x.amarillo), x.desde ? x.desde + ' (' + x.dias + ' d)' : '—']), [1, 2, 3])));
    cont.append(tarjeta('sis-telegram', 'Telegram y lectura', t.estado,
      h('p', { class: 'fg-cap', text: t.detalle }),
      t.estado === 'sin_datos' ? null : filas([
        ['Mensajes sin leer', t.pendientes + (t.pendiente_seg !== null && t.pendientes ? ' · el más viejo ' + hace(t.pendiente_seg) : '')],
        ['Mensajes del bot por salir', t.salida_pendiente + (t.salida_seg !== null && t.salida_pendiente ? ' · el más viejo ' + hace(t.salida_seg) : '')],
        ['Envíos fallidos (24 h)', String(t.salida_errores)],
        ['Reportes en «Error tablero»', t.reportes_con_error + ' con error · ' + t.reportes_reintentando + ' reintentando'],
        ['Aclaraciones esperando respuesta', String(t.aclaraciones)],
        ['Último mensaje del bot', hace(t.bot_ultimo_seg)]]),
      t.chats && t.chats.length ? tabla(['Chat', 'Último mensaje', 'Mensajes'], t.chats.map((x) => [x.titulo, hace(x.ultimo_seg), String(x.mensajes)]), [2]) : null));
    cont.append(tarjeta('sis-pagos', 'Pagos automáticos', p.estado,
      h('p', { class: 'fg-cap', text: p.detalle }),
      filas([['Proceso', p.activos ? 'Activo' : 'Apagado'], ['Última corrida', p.ultima_corrida || '—'], ['Pendientes', String(p.pendientes)],
             ['Abandonados (30 días)', String(p.abandonados_recientes)], ['Generados (30 días)', String(p.generados_ultimos_30)]])));
    cont.append(tarjeta('sis-respaldos', 'Respaldos', b.estado,
      h('p', { class: 'fg-cap', text: b.detalle }),
      filas([['Último', b.ultimo || '—'], ['Hace', hace(b.ultimo_seg)], ['Tamaño', b.ultimo ? bytes(b.tamano) : '—'], ['Guardados', b.cuantos + ' de ' + b.conservar],
             ['Frecuencia', b.cada_horas > 0 ? 'cada ' + num.format(b.cada_horas) + ' h' : 'apagado']])));
    const usado = k.total ? Math.min(100, Math.round(100 * k.usado / k.total)) : 0;
    cont.append(tarjeta('sis-disco', 'Disco y datos', k.estado,
      h('p', { class: 'fg-cap', text: k.detalle }),
      k.total ? h('div', { class: 'sis-barra', role: 'img', 'aria-label': usado + '% del disco usado' }, h('span', { style: 'width:' + usado + '%' })) : null,
      k.total ? filas([['Libre', bytes(k.libre) + ' de ' + bytes(k.total)], ['Base de datos', bytes(k.base)], ['Respaldos', bytes(k.respaldos)],
                       ['Telegram (mensajes y fotos)', bytes(k.telegram)], ['Logs', bytes(k.logs)]]) : null));
    cont.append(tarjeta('sis-base', 'Base de datos', null,
      filas([['Ingresos', num.format(bd.ingresos)], ['Egresos', num.format(bd.egresos)], ['Usuarios activos', String(bd.usuarios_activos)], ['Versión del esquema', String(bd.esquema)]])));
    cont.append(tarjeta('sis-config', 'Configuración activa', null,
      filas([['Ambiente', cf.ambiente === 'qa' ? 'QA' : 'Producción'], ['Versión', cf.version || '—'], ['Pagos automáticos', cf.pagos_activos ? 'Activos (' + String(cf.pagos_hora).replace('.', ':') + ' h)' : 'Apagados'],
             ['Sesión', cf.sesion_min + ' min sin actividad'], ['Cookie solo HTTPS', siNo(cf.cookie_segura)], ['Clave de la API (escritura)', cf.api_escritura ? 'Definida' : 'No definida'],
             ['Clave de la API (lectura)', cf.api_lectura ? 'Definida' : 'No definida'], ['Aviso a monitor externo', cf.monitor_push ? 'Configurado (tablero)' : 'No configurado (tablero)'],
             ['Log en archivo', cf.log_archivo ? 'Sí, ' + cf.log_dias + ' días' : 'Apagado']])));
  };

  const cargarSalud = async (sondeo) => {
    if (est.ocupado.salud || !est.armada) return;
    est.ocupado.salud = true;
    const r = await api('/api/admin/salud-sistema', sondeo);
    est.ocupado.salud = false;
    if (!est.armada) return;
    if (!r.ok) { $('sis-hora').textContent = r.datos.error || 'No se pudo leer la salud del sistema.'; return; }
    pintarResumen(r.datos);
    pintarTarjetas(r.datos);
    $('sis-hora').textContent = 'Actualizado a las ' + r.datos.generado.slice(11);
  };

  const pintarLogs = (r) => {
    const lista = $('sis-log-lista');
    const alFinal = lista.scrollHeight - lista.scrollTop - lista.clientHeight < 40;
    const antes = lista.scrollTop;
    vaciar(lista);
    const NOMBRE = { tablero: 'Tablero', telegram: 'Telegram', ia: 'Claude' };
    if (!r.lineas.length) lista.append(h('p', { class: 'fg-empty', text: r.activo === false ? 'El log en archivo está apagado (LOGS_ARCHIVO=false); sigue disponible con docker logs.' : 'No hay líneas con ese filtro (el archivo de log empieza cuando arranca la versión que lo escribe).' }));
    r.lineas.forEach((l) => lista.append(h('div', { class: 'sis-log sis-log--' + l.nivel },
      h('time', { text: l.hora.slice(5) }), h('span', { class: 'sis-chip', text: NOMBRE[l.servicio] || l.servicio }),
      h('span', { class: 'sis-txt' }, l.nivel === 'info' ? null : h('span', { class: 'fg-sr', text: l.nivel === 'error' ? 'Error: ' : 'Aviso: ' }), l.texto))));
    lista.scrollTop = alFinal ? lista.scrollHeight : antes;
    $('sis-log-pie').textContent = r.lineas.length + ' línea(s)' + (r.recortado ? ' (hay más antiguas: sube la cantidad o filtra)' : '') + ' · se guardan ' + r.dias + ' días · ocupan ' + bytes(r.tamano) + '. La más reciente va al final.';
  };

  const cargarLogs = async (sondeo) => {
    if (est.ocupado.logs || !est.armada) return;
    est.ocupado.logs = true;
    const f = est.filtro;
    const q = new URLSearchParams({ servicio: f.servicio, nivel: f.nivel, n: String(f.n) });
    if (f.buscar) q.set('buscar', f.buscar);
    const r = await api('/api/admin/logs?' + q.toString(), sondeo);
    est.ocupado.logs = false;
    if (!est.armada) return;
    if (!r.ok) { $('sis-log-pie').textContent = r.datos.error || 'No se pudo leer el log.'; return; }
    pintarLogs(r.datos);
  };

  /* ---------- Acerca de ---------- */
  const pintarAcerca = (d) => {
    const raiz = $('sis-acerca');
    vaciar(raiz);
    const svg = (() => {
      if (!d.diagrama) return h('p', { class: 'fg-empty', text: 'No se encontró el diagrama.' });
      const doc = new DOMParser().parseFromString(d.diagrama, 'image/svg+xml');
      return doc.documentElement.nodeName === 'svg' ? document.importNode(doc.documentElement, true) : h('p', { class: 'fg-empty', text: 'No se pudo leer el diagrama.' });
    })();
    const manual = d.manual && d.manual.existe
      ? h('a', { class: 'adm-accion', id: 'btn-manual', href: '/api/admin/manual.pdf', target: '_blank', rel: 'noopener', text: 'Manual de usuario' })
      : h('button', { type: 'button', class: 'adm-accion', id: 'btn-manual', disabled: true, text: 'Manual de usuario', title: 'No hay manual.pdf en la carpeta de datos' });
    raiz.append(
      h('section', { class: 'fg-card sis-card', id: 'ac-datos' },
        h('div', { class: 'sis-card-cab' }, h('h2', { class: 'fg-h', text: 'Acerca de este sistema' })),
        filas([['Versión (sha)', d.version ? h('code', { text: d.version }) : '—'], ['Publicación de la imagen', fechaHora(d.publicacion)], ['Fecha del paquete', fechaHora(d.paquete)],
               ['Ambiente', d.ambiente === 'qa' ? 'QA' : 'Producción'], ['Esquema de la base', String(d.esquema)], ['Python', d.python], ['Zona horaria del servidor', d.zona || '—']]),
        h('h3', { class: 'sis-sub', text: 'Horas en línea' }),
        filas(d.en_linea.map((s) => [s.nombre, s.horas === null ? '—' : horasTexto(s.horas) + ' · desde ' + fechaHora(s.desde)]))),
      h('section', { class: 'fg-card sis-card', id: 'ac-arq' },
        h('div', { class: 'sis-card-cab' }, h('h2', { class: 'fg-h', text: 'Arquitectura' })),
        h('p', { class: 'sis-desc', text: d.descripcion }),
        h('div', { class: 'fg-scroll sis-diagrama' }, svg),
        h('div', { class: 'fg-legend' },
          h('span', null, h('i', { class: 'sis-sw' }), 'Parte del sistema'),
          h('span', null, h('i', { class: 'sis-sw sis-sw--tercero' }), 'Servicio de terceros'))),
      h('div', { class: 'sis-pie' }, h('p', { class: 'sis-leyenda', text: d.leyenda }), manual,
        d.manual && d.manual.existe ? null : h('p', { class: 'fg-cap', text: 'Aún no hay manual.pdf en la carpeta de datos.' })));
  };

  const cargarAcerca = async (sondeo) => {
    if (est.ocupado.acerca) return;
    est.ocupado.acerca = true;
    const r = await api('/api/admin/acerca', sondeo);
    est.ocupado.acerca = false;
    if (!r.ok) { vaciar($('sis-acerca')); $('sis-acerca').append(h('p', { class: 'fg-msg fg-msg--bad', role: 'alert', text: r.datos.error || 'No se pudo leer «Acerca de».' })); return; }
    pintarAcerca(r.datos);
  };

  /* ---------- submenú y ciclo de vida ---------- */
  const SUBS = ['salud', 'acerca'];
  const mostrarSub = (nombre) => {
    est.sub = SUBS.includes(nombre) ? nombre : 'salud';
    SUBS.forEach((n) => {
      $('sis-' + n).classList.toggle('is-off', n !== est.sub);
      $('btn-sis-' + n).classList.toggle('is-on', n === est.sub);
      $('btn-sis-' + n).setAttribute('aria-selected', n === est.sub ? 'true' : 'false');
    });
    if (est.sub === 'salud') { if (!est.armada) armarSalud(); cargarSalud(false); cargarLogs(false); }
    else cargarAcerca(false);
  };
  SUBS.forEach((n) => $('btn-sis-' + n).addEventListener('click', () => mostrarSub(n)));

  const tick = () => {
    if (!est.activo || !est.auto || document.hidden) return;
    if (est.sub === 'salud') { cargarSalud(true); cargarLogs(true); } else cargarAcerca(true);
  };

  window.Sistema = {
    iniciar(perfil) { est.perfil = perfil; },
    /* Se llama al abrir el engrane: entra siempre en «Salud del sistema». */
    activar() {
      if (est.perfil !== 'admin') return;
      est.activo = true;
      clearInterval(est.timer);
      est.timer = setInterval(tick, PERIODO_MS);
      mostrarSub('salud');
    },
    pausar() { est.activo = false; clearInterval(est.timer); est.timer = null; },
    detener() {
      this.pausar();
      est.perfil = null; est.armada = false; est.sub = 'salud';
      est.filtro = { servicio: 'todos', nivel: 'todo', n: 200, buscar: '' };
      clearTimeout(est.busca);
      ['sis-salud', 'sis-acerca'].forEach((id) => vaciar($(id)));
    },
  };
})();
