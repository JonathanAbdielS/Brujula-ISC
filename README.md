# 🧭 Brújula ISC — Chatbot de la carrera

Chatbot que orienta a aspirantes y estudiantes de **Ingeniería en Sistemas Computacionales del Instituto Tecnológico de Ciudad Guzmán (ITCG)**: retícula, créditos, especialidad **Tecnologías de la Inteligencia Artificial** (ISIE-TIA-2025-01) y trámites. Combina una capa de intenciones por reglas, un modelo de lenguaje local (Ollama) y herramientas en Python que dan los datos exactos.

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
| Interfaz | HTML, CSS y JavaScript sin frameworks |
| Despliegue | VPS Hostinger KVM 8 · PM2 · HestiaCP (Nginx + Let's Encrypt) |

```
Mensaje ─► Capa de intenciones ─┬─ saludo / ayuda / agradecimiento / despedida ─► respuesta inmediata
                                │
                                └─ consulta ─► Modelo (con historial) ─¿necesita datos?─► Herramienta (Python)
                                                     ▲                                       │
                                                     └──────────── resultado JSON ◄──────────┘
                                                     │
                                                     └─► respuesta ─► se registra en SQLite
```

## 3. Funciones

1. **Capa de intenciones** (`app/intents.py`): normaliza el texto, quita relleno y detecta saludo, ayuda, agradecimiento y despedida. Si el mensaje trae además una consulta ("gracias, ¿y en 7.º?"), pasa al modelo.
2. **`consultar_reticula`**: materias por semestre (1.º a 10.º), clave, créditos, horas y liga al programa oficial. Si el nombre es ambiguo ("Cálculo", "Lenguajes y Autómatas") devuelve las opciones para que el bot pregunte cuál.
3. **`calcular_avance`**: créditos de 260, porcentaje, pendientes y si cumple el 70 % (servicio social) y el 80 % (residencia). No cuenta materias ambiguas o inexistentes y lo avisa.
4. **`recomendar_especialidad`**: explica la especialidad vigente y compara intereses con cinco perfiles profesionales.
5. **Contexto**: el historial de la conversación se envía al modelo, que resuelve referencias como "¿y en el siguiente?" o "¿cuántos créditos tiene?". Se conserva al recargar la página.
6. **Cierre**: despedida, tarjeta de conversación terminada y botón **Nueva conversación**.
7. **Registro y valoraciones**: cada pregunta y respuesta se guarda de forma anónima con intención, herramientas, tiempo y errores; el usuario puede marcar si una respuesta le sirvió. El panel `/admin` muestra estadísticas, conversaciones y exporta CSV.

## 4. Preguntas de ejemplo

| Tipo | Pregunta |
|---|---|
| Retícula | ¿Qué materias se llevan en 5.º semestre? · ¿De qué trata Visión Artificial? |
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
python -m pytest -q                      # 45 pruebas: herramientas, intenciones, API y registro
python tests/evaluar.py                  # 17 preguntas al bot real → docs/verificacion.md
```

Despliegue en la VPS: ver [DEPLOY.md](DEPLOY.md).

## 6. Estructura
```
app/
  intents.py    capa de intenciones (reglas)
  agent.py      prompt de sistema y bucle modelo + herramientas
  tools.py      herramientas (lógica determinista)
  db.py         registro en SQLite
  main.py       API: chat, valoraciones, cierre, panel de administración
data/           retícula, especialidad y trámites
static/         interfaz web y panel /admin
tests/          pruebas automáticas y verificación contra el bot real
deploy/         PM2, instalación y plantillas de HestiaCP
```

## 7. Privacidad
Las conversaciones se guardan sin nombre ni IP: la sesión es un identificador aleatorio del navegador y el visitante un hash con sal. La interfaz lo avisa y pide no escribir datos personales.
