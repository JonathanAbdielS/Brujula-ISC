const $ = (s) => document.querySelector(s);
const log = $("#log"), input = $("#input"), sendBtn = $("#send"), calcBtn = $("#calc");

/* ---------- estado y persistencia (por navegador) ---------- */
const K_SESION = "brujula.sesion", K_CONV = "brujula.conv", K_MARCAS = "brujula.marcas";
const leer = (k, def) => { try { return JSON.parse(localStorage.getItem(k)) ?? def; } catch { return def; } };
const escribir = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* modo privado */ } };
const borrar = (k) => { try { localStorage.removeItem(k); } catch { /* nada */ } };
function nuevoId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return "10000000-1000-4000-8000-100000000000".replace(/[018]/g, (c) =>
    (c ^ (crypto.getRandomValues(new Uint8Array(1))[0] & (15 >> (c / 4)))).toString(16));
}

let sesion = leer(K_SESION, null) || nuevoId();
escribir(K_SESION, sesion);
// conversación: [{role, content, herramientas?, mensaje_id?, valor?, fin?}]
let conv = leer(K_CONV, []);
const historial = () => conv.map(({ role, content }) => ({ role, content }));
const aprobadas = new Set(leer(K_MARCAS, []));
let materias = [];
let ocupado = false;
let terminada = false;

/* ---------- markdown mínimo y seguro ---------- */
function esc(t) { return t.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function inline(t) {
  return esc(t)
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, '$1<a href="$2" target="_blank" rel="noopener">enlace</a>')
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/(^|[^*])\*(?!\s)(.+?)\*/g, "$1<em>$2</em>").replace(/`([^`]+)`/g, "<code>$1</code>"); }
function md(texto) {
  const out = []; let lista = null;
  for (const linea of texto.split("\n")) {
    const ul = linea.match(/^\s*[-*•]\s+(.*)/), ol = linea.match(/^\s*\d+[.)]\s+(.*)/);
    if (ul || ol) {
      const tipo = ul ? "ul" : "ol";
      if (lista !== tipo) { if (lista) out.push(`</${lista}>`); out.push(`<${tipo}>`); lista = tipo; }
      out.push(`<li>${inline((ul || ol)[1])}</li>`);
      continue;
    }
    if (lista) { out.push(`</${lista}>`); lista = null; }
    if (linea.trim()) out.push(`<p>${inline(linea.replace(/^#+\s*/, ""))}</p>`);
  }
  if (lista) out.push(`</${lista}>`);
  return out.join("");
}

/* ---------- mensajes ---------- */
function agregar(rol, html, extraClase = "") {
  const div = document.createElement("div");
  div.className = `msg ${rol} ${extraClase}`.trim();
  div.innerHTML = `<div class="bubble">${html}</div>`;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}

const NOMBRES_TOOL = {
  consultar_reticula: "consultó la retícula",
  calcular_avance: "calculó tu avance",
  recomendar_especialidad: "comparó áreas de especialidad",
  buscar_en_programas: "buscó en los programas oficiales",
  verificacion: "quitó materias que no existen",
};

function trazaHerramientas(div, herramientas) {
  if (!herramientas?.length) return;
  const d = document.createElement("details");
  d.className = "tools";
  const etiquetas = herramientas.map((h) => `<span class="tool-name">${esc(h.nombre)}</span>`).join(" ");
  d.innerHTML = `<summary>El agente ${esc(herramientas.map((h) => NOMBRES_TOOL[h.nombre] || h.nombre).join(" y "))} ${etiquetas}</summary>` +
    herramientas.map((h) => `<pre>${esc(h.nombre)}(${esc(JSON.stringify(h.argumentos))})\n→ ${esc(JSON.stringify(h.resultado, null, 1))}</pre>`).join("");
  div.appendChild(d);
}

/* ---------- sincronizar la retícula con lo que hizo el agente ---------- */
function aplicarHerramientas(herramientas = []) {
  for (const h of herramientas) {
    const r = h.resultado || {};
    if (h.nombre === "calcular_avance" && Array.isArray(r.claves_aprobadas)) {
      aprobadas.clear(); r.claves_aprobadas.forEach((c) => aprobadas.add(c));
      $("#ss").checked = !!r.desglose?.servicio_social;
      $("#res").checked = !!r.desglose?.residencia;
      $("#ac").checked = !!r.desglose?.actividades_complementarias;
      pintarChips(); actualizarMedidor(r.creditos_aprobados);
    }
    if (h.nombre === "consultar_reticula" && r.semestre) resaltarSemestre(r.semestre);
    if (h.nombre === "consultar_reticula" && r.materia) resaltarSemestre(r.materia.semestre);
    if (h.nombre === "recomendar_especialidad" && r.perfiles_afines?.length) {
      const rel = new Set(r.perfiles_afines[0].materias_relacionadas);
      document.querySelectorAll(".chip[data-nombre]").forEach((c) => c.classList.toggle("related", rel.has(c.dataset.nombre)));
    }
  }
}

function resaltarSemestre(n) {
  const fila = document.querySelector(`.semester[data-sem="${n}"]`);
  if (!fila) return;
  fila.scrollIntoView({ behavior: "smooth", block: "center" });
  fila.classList.add("flash");
  setTimeout(() => fila.classList.remove("flash"), 2200);
}

/* ---------- valoraciones ---------- */
function botonesValoracion(div, item) {
  if (!item.mensaje_id || item.intencion !== "consulta") return;   // sólo se valoran respuestas del modelo
  const caja = document.createElement("div");
  caja.className = "rate";
  caja.innerHTML = `<span>¿Te sirvió?</span>
    <button type="button" data-v="1" aria-label="Respuesta útil" aria-pressed="${item.valor === 1}">👍 Sí</button>
    <button type="button" data-v="-1" aria-label="Respuesta no útil" aria-pressed="${item.valor === -1}">👎 No</button>
    <span class="gracias" aria-live="polite"></span>`;
  caja.addEventListener("click", async (e) => {
    const b = e.target.closest("button[data-v]");
    if (!b) return;
    const valor = Number(b.dataset.v);
    try {
      const r = await fetch("/api/feedback", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sesion, mensaje_id: item.mensaje_id, valor }) });
      if (!r.ok) throw new Error();
      item.valor = valor; escribir(K_CONV, conv);
      caja.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(Number(x.dataset.v) === valor)));
      caja.querySelector(".gracias").textContent = "Gracias por tu opinión.";
    } catch { caja.querySelector(".gracias").textContent = "No se pudo guardar."; }
  });
  div.appendChild(caja);
}

/* ---------- pintar un turno ---------- */
function pintar(item, animar = true) {
  if (item.role === "user") return agregar("user", `<p>${esc(item.content)}</p>`);
  const div = agregar("bot", md(item.content || "(sin respuesta)"));
  trazaHerramientas(div, item.herramientas);
  botonesValoracion(div, item);
  if (animar) aplicarHerramientas(item.herramientas);
  if (item.fin) mostrarCierre();
  return div;
}

function mostrarCierre() {
  terminada = true;
  input.disabled = sendBtn.disabled = true;
  input.placeholder = "Conversación terminada. Inicia una nueva para seguir.";
  $("#suggestions").hidden = true;
  const div = document.createElement("div");
  div.className = "cierre";
  div.innerHTML = '<p>Conversación terminada. Gracias por usar Brújula.</p><button type="button" class="primary">Nueva conversación</button>';
  div.querySelector("button").addEventListener("click", nuevaConversacion);
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

/* ---------- envío ---------- */
async function enviar(texto, forzar = null) {
  texto = texto.trim();
  if (!texto || ocupado || terminada) return;
  ocupado = true; sendBtn.disabled = calcBtn.disabled = true;
  $("#suggestions").hidden = true;

  const pregunta = { role: "user", content: texto };
  conv.push(pregunta);
  pintar(pregunta);
  const typing = agregar("bot", '<span class="dot"></span><span class="dot"></span><span class="dot"></span><span class="espera" aria-live="polite"></span>', "typing");
  const avisos = [
    setTimeout(() => { typing.querySelector(".espera").textContent = "Pensando… el modelo corre en un servidor propio, sin GPU."; }, 6000),
    setTimeout(() => { typing.querySelector(".espera").textContent = "Consultando las fuentes… puede tardar hasta un minuto."; }, 25000),
  ];

  try {
    const r = await fetch("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sesion, messages: historial(), forzar }),
    });
    const data = await r.json().catch(() => ({}));
    typing.remove();
    if (!r.ok) throw new Error(data.detail || `Error ${r.status}`);
    const item = { role: "assistant", content: data.respuesta || "", herramientas: data.herramientas || [],
                   mensaje_id: data.mensaje_id, intencion: data.intencion, fin: !!data.fin };
    conv.push(item);
    escribir(K_CONV, conv);
    pintar(item);
  } catch (e) {
    typing.remove();
    agregar("bot", `<p>${esc(e.message === "Failed to fetch" ? "No hay conexión con el servidor. Revisa tu internet e intenta de nuevo." : e.message)}</p>`, "error");
    conv.pop(); // que el mensaje fallido no contamine el contexto
    escribir(K_CONV, conv);
  } finally {
    avisos.forEach(clearTimeout);
    ocupado = false; calcBtn.disabled = false;
    if (!terminada) { sendBtn.disabled = false; input.focus(); }
  }
}

/* ---------- nueva conversación ---------- */
function nuevaConversacion() {
  if (conv.length && !terminada) {
    fetch("/api/cerrar", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sesion }) }).catch(() => {});
  }
  sesion = nuevoId(); escribir(K_SESION, sesion);
  conv = []; borrar(K_CONV);
  terminada = false;
  input.disabled = sendBtn.disabled = false;
  input.placeholder = "Pregunta sobre la carrera…";
  log.innerHTML = "";
  log.appendChild($("#bienvenida").content.cloneNode(true));
  $("#suggestions").hidden = false;
  document.querySelectorAll(".chip.related").forEach((c) => c.classList.remove("related"));
  input.focus();
}

function restaurar() {
  log.appendChild($("#bienvenida").content.cloneNode(true));
  if (!conv.length) return;
  $("#suggestions").hidden = true;
  conv.forEach((item) => pintar(item, false));
}

/* ---------- retícula ---------- */
function creditosLocales() {
  let c = materias.filter((m) => aprobadas.has(m.clave)).reduce((a, m) => a + m.creditos, 0);
  if ($("#ss").checked) c += 10;
  if ($("#res").checked) c += 10;
  if ($("#ac").checked) c += 5;
  return c;
}
function actualizarMedidor(c = creditosLocales()) {
  const pct = Math.round((1000 * c) / 260) / 10;
  $("#gaugeFill").style.width = `${Math.min(100, pct)}%`;
  $("#gaugeCred").textContent = c;
  $("#gaugePct").textContent = `(${pct} %)`;
}
function pintarChips() {
  escribir(K_MARCAS, [...aprobadas]);
  document.querySelectorAll(".chip[data-clave]").forEach((c) => c.setAttribute("aria-pressed", aprobadas.has(c.dataset.clave)));
}

async function cargarReticula() {
  const data = await (await fetch("/api/reticula")).json();
  materias = data.materias;
  const cont = $("#semesters");
  for (let s = 1; s <= 10; s++) {
    const fila = document.createElement("div");
    fila.className = "semester"; fila.dataset.sem = s;
    const chips = materias.filter((m) => m.semestre === s).map((m) =>
      `<button type="button" class="chip${m.especialidad ? " esp" : ""}" data-clave="${m.clave}" data-nombre="${esc(m.nombre)}" aria-pressed="false" title="${m.clave} · ${m.htp}">${esc(m.nombre)}<small>${m.creditos}</small></button>`);
    if (s === 10) (data.semestre_10 || []).forEach((t) => chips.push(`<span class="chip fixed">${esc(t)}</span>`));
    fila.innerHTML = `<div class="sem-num">${s}</div><div class="chips">${chips.join("")}</div>`;
    cont.appendChild(fila);
  }
  cont.addEventListener("click", (e) => {
    const chip = e.target.closest(".chip[data-clave]");
    if (!chip) return;
    const k = chip.dataset.clave;
    aprobadas.has(k) ? aprobadas.delete(k) : aprobadas.add(k);
    pintarChips(); actualizarMedidor();
  });
}

/* ---------- eventos ---------- */
sendBtn.addEventListener("click", () => { const t = input.value; input.value = ""; autoAlto(); enviar(t); });
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendBtn.click(); } });
function autoAlto() { input.style.height = "auto"; input.style.height = `${input.scrollHeight}px`; }
input.addEventListener("input", autoAlto);

$("#suggestions").addEventListener("click", (e) => { if (e.target.matches("button")) enviar(e.target.textContent); });

["#ss", "#res", "#ac"].forEach((id) => $(id).addEventListener("input", () => actualizarMedidor()));

calcBtn.addEventListener("click", () => {
  const nombres = materias.filter((m) => aprobadas.has(m.clave)).map((m) => m.nombre);
  const args = {
    materias_aprobadas: nombres,
    servicio_social: $("#ss").checked, residencia: $("#res").checked,
    actividades_complementarias: $("#ac").checked,
  };
  const texto = nombres.length
    ? `Calcula mi avance. Marqué ${nombres.length} materias aprobadas en mi retícula.`
    : "Calcula mi avance (todavía no marco materias).";
  cerrarPanel();
  enviar(texto, { nombre: "calcular_avance", argumentos: args });
});

$("#clear").addEventListener("click", () => {
  aprobadas.clear(); ["#ss", "#res", "#ac"].forEach((id) => ($(id).checked = false));
  document.querySelectorAll(".chip.related").forEach((c) => c.classList.remove("related"));
  pintarChips(); actualizarMedidor();
});

const panel = $("#panel"), toggle = $("#togglePanel");
function cerrarPanel() { panel.classList.remove("open"); toggle.setAttribute("aria-expanded", "false"); }
toggle.addEventListener("click", () => {
  const abierto = panel.classList.toggle("open");
  toggle.setAttribute("aria-expanded", String(abierto));
});

$("#nueva").addEventListener("click", nuevaConversacion);

restaurar();
cargarReticula().then(() => { pintarChips(); actualizarMedidor(); });
