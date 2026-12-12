# 🧭 Brújula ISC — Chatbot de la carrera

Chatbot que orienta a aspirantes y estudiantes de **Ingeniería en Sistemas Computacionales del Instituto Tecnológico de Ciudad Guzmán (ITCG)**: retícula, créditos, especialidad **Tecnologías de la Inteligencia Artificial** (ISIE-TIA-2025-01) y trámites. Combina una capa de intenciones por reglas, un modelo de lenguaje local (Ollama), herramientas en Python que dan los datos exactos y **RAG** sobre los PDF de los programas oficiales de cada materia.

- **Bot en línea:** https://isc.jnhtn.com.mx
- **Registro de conversaciones:** https://isc.jnhtn.com.mx/admin (requiere token)
- **API documentada:** https://isc.jnhtn.com.mx/docs

---

## 1. Propósito y alcance

| Aspecto | Definición |
|---|---|
| Propósito | Responder dudas frecuentes de la carrera ISC con datos de la retícula oficial, sin inventar información |
| Usuarios | Aspirantes de bachillerato, estudiantes de ISC del ITCG (1.º a 10.º semestre) y tutores académicos |
| Tareas | Consultar la retícula, calcular el avance de créditos, orientar sobre la especialidad y explicar trámites |
| Fuentes | Retícula y programas oficiales del ITCG (cdguzman.tecnm.mx), oficio de la especialidad TIA, lineamientos del TecNM |
| Canal | Página web responsiva (computadora y celular) |
| Límites | No da fechas de inscripción, costos, horarios, calificaciones ni nombres de docentes; no pide datos personales; los trámites se presentan como lineamientos generales a confirmar en el ITCG |

## 2. Plataforma y arquitectura

| Componente | Tecnología |
|---|---|
| Modelo de lenguaje | `qwen2.5:7b` ejecutado **localmente** con Ollama (sin APIs externas ni costo por uso) |
| Backend | Python 3 + FastAPI |
| Comprensión del mensaje | Capa de intenciones por reglas (`app/intents.py`) + *function calling* del modelo |
| Datos | JSON y Markdown en `data/`; registro de conversaciones en SQLite |
| RAG | 51 programas oficiales (PDF) → `pypdf` → fragmentos por sección y unidad → BM25 + embeddings `bge-m3` con fusión RRF |
| Interfaz | HTML, CSS y JavaScript sin frameworks |
| Despliegue | VPS Hostinger KVM 8 · PM2 · HestiaCP (Nginx + Let's Encrypt) |

```
Mensaje ─► Capa de intenciones ─┬─ saludo / ayuda / agradecimiento / despedida ─► respuesta inmediata
                                │
                                └─ consulta ─► Enrutador (entidades) ─┬─ materia ambigua ─► pregunta cuál
                                                                      │
                                               (herramienta elegida o └─► Modelo (con historial) ─¿necesita datos?─► Herramientas (Python)
                                                     ▲                                  · retícula, avance, especialidad
                                                     │                                  · RAG: programas oficiales (PDF)
                                                     └──────────── resultado JSON ◄─────────────┘
                                                     │
                                                     └─► verificación (sin materias inventadas) ─► respuesta ─► SQLite
```

## 3. Funciones

1. **Capa de intenciones** (`app/intents.py`): normaliza el texto, quita relleno y detecta saludo, ayuda, agradecimiento y despedida. Si el mensaje trae además una consulta ("gracias, ¿y en 7.º?"), pasa al modelo.
2. **Enrutador por reglas** (`app/enrutador.py`): reconoce entidades en la pregunta (semestres con ordinales, rangos como "de 1.º a 6.º" o "hasta 4.º", materias por nombre, clave o alias, servicio social y residencia respetando negaciones como "me falta…") y llama directo a la herramienta correcta. Si la materia es ambigua ("Cálculo"), pregunta cuál sin usar el modelo. Lo que no reconoce lo decide el modelo.
3. **`consultar_reticula`**: materias por semestre (1.º a 10.º), clave, créditos, horas y liga al programa oficial. Si el nombre es ambiguo ("Cálculo", "Lenguajes y Autómatas") devuelve las opciones para que el bot pregunte cuál.
4. **`calcular_avance`**: créditos de 260, porcentaje, pendientes y si cumple el 70 % (servicio social) y el 80 % (residencia). No cuenta materias ambiguas o inexistentes y lo avisa.
5. **`recomendar_especialidad`**: explica la especialidad vigente y compara intereses con cinco perfiles profesionales.
6. **`buscar_en_programas` (RAG)**: responde de qué trata una materia, su temario, competencias, prácticas, evaluación o bibliografía, y en qué materia se ve un tema, usando sólo fragmentos de los PDF oficiales y citando sección y unidad.
7. **Verificación de la respuesta**: el *prompt* incluye la lista cerrada de las 51 materias, y si el modelo escribe una lista de materias con alguna que no existe, ese renglón se quita y queda registrado en la traza.
8. **Contexto**: el historial de la conversación se envía al modelo, que resuelve referencias como "¿y en el siguiente?" o "¿cuántos créditos tiene?". Se conserva al recargar la página.
9. **Cierre**: despedida, tarjeta de conversación terminada y botón **Nueva conversación**.
10. **Registro, valoraciones y monitoreo**: cada pregunta y respuesta se guarda de forma anónima con intención, tema, herramientas, tiempo, errores, dispositivo, sistema y navegador; el usuario puede marcar si una respuesta le sirvió. El panel `/admin` muestra cuándo lo usan (por día y por hora), qué preguntan (por tema y herramienta), desde dónde (dispositivo, sistema, navegador), las respuestas mal valoradas y cada conversación; exporta CSV.

## 4. Preguntas de ejemplo

| Tipo | Pregunta |
|---|---|
| Retícula | ¿Qué materias se llevan en 5.º semestre? |
| Contenido (RAG) | ¿De qué trata Visión Artificial? · ¿Qué temas tiene Aprendizaje Profundo? · ¿En qué materia se ven las redes neuronales? |
| Avance | Aprobé de 1.º a 6.º y el servicio social, ¿cuánto llevo? |
| Especialidad | ¿Qué materias tiene la especialidad? · Me gustan los robots y la IA, ¿qué enfoque me conviene? |
| Trámites | ¿Qué necesito para la residencia profesional? |
| Contexto | ¿Qué hay en 6.º? → ¿Y en el siguiente? |
| Ambigüedad | ¿Cuántos créditos tiene Cálculo? (pregunta cuál) |
| Fuera de alcance | ¿Cuánto cuesta la inscripción? (lo reconoce y canaliza) |

## 5. Uso

1. Abrir https://isc.jnhtn.com.mx.
2. Escribir una pregunta o tocar una sugerencia.
3. (Opcional) En **Mi retícula** marcar materias aprobadas y presionar **Calcular mi avance**.
4. Debajo de cada respuesta: "El agente…" muestra la herramienta usada; 👍/👎 valora la respuesta.
5. Decir "gracias, eso es todo" o presionar **Nueva conversación** para terminar.

### Ejecutar localmente
```bash
ollama pull qwen2.5:7b
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # y define ADMIN_TOKEN
uvicorn app.main:app --reload --port 8010
```

### Pruebas
```bash
pip install -r requirements-dev.txt
python scripts/indexar_programas.py      # construye el índice RAG (descarga los 51 PDF)
python -m pytest -q                      # 88 pruebas: herramientas, intenciones, enrutador, RAG, verificación, API, monitoreo
python tests/evaluar.py                  # 20 preguntas al bot real → docs/verificacion.md
```

Despliegue en la VPS: ver [DEPLOY.md](DEPLOY.md).

## 6. Estructura
```
app/
  intents.py    capa de intenciones (reglas)
  enrutador.py  entidades (semestres, materias, trámites) -> herramienta o aclaración
  agent.py      prompt de sistema y bucle modelo + herramientas
  tools.py      herramientas (lógica determinista)
  rag.py        fragmentado de PDF, BM25, embeddings y fusión RRF
  verificacion.py  quita materias inexistentes de la respuesta
  db.py         registro y monitoreo en SQLite
  main.py       API: chat, valoraciones, cierre, panel de administración
data/           retícula, especialidad y trámites
static/         interfaz web y panel /admin
scripts/        indexador de los programas oficiales
tests/          pruebas automáticas y verificación contra el bot real
deploy/         PM2, instalación y plantillas de HestiaCP
```

## 7. Privacidad
Las conversaciones se guardan sin nombre ni IP: la sesión es un identificador aleatorio del navegador y el visitante un hash con sal. Del navegador sólo se guarda la categoría (celular/computadora, sistema y navegador), no el texto completo del User-Agent. La interfaz lo avisa y pide no escribir datos personales.
