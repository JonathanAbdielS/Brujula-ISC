# Despliegue en la VPS con HestiaCP

Resultado final: `https://isc.jnhtn.com.mx` servido por HestiaCP (dominio + SSL) que reenvía todo a FastAPI en `127.0.0.1:8010`, que a su vez usa Ollama en `127.0.0.1:11434`.

```
Navegador ──HTTPS──► Nginx (HestiaCP, plantilla "brujula") ──► FastAPI :8010 (PM2) ──► Ollama :11434
```

> **¿Hay que "hacer la web" en Hestia?** Sí, pero sólo para registrar el dominio y obtener el certificado SSL. **No se sube nada a `public_html`**: la plantilla `brujula` hace que Nginx mande todas las peticiones a FastAPI, que es quien sirve la página. Tampoco se toca `/etc/nginx/sites-available`, porque Hestia regenera la configuración de Nginx y borraría los cambios manuales.

---

## Paso 0. Verificar el DNS

En tu computadora:

```bash
nslookup isc.jnhtn.com.mx
```

Debe responder con la IP de la VPS. Si usas Cloudflare, deja el registro en **"DNS only"** (nube gris) mientras se emite el certificado.

## Paso 1. Subir el código a GitHub

La entrega pide el código o su URL, y además así es más fácil actualizar la VPS.

```bash
cd brujula-isc
git init
git add .
git commit -m "Brújula ISC: agente conversacional de la carrera"
git branch -M main
git remote add origin https://github.com/TU_USUARIO/brujula-isc.git
git push -u origin main
```

(Crea antes el repositorio vacío `brujula-isc` en GitHub. `.env` y `venv/` ya están en `.gitignore`.)

## Paso 2. Clonar en la VPS

Entra por SSH **con el mismo usuario que corre PM2 para tu bot de Discord** (revísalo con `pm2 ls`; si el bot aparece ahí, ese es el usuario correcto).

```bash
ssh root@IP_DE_LA_VPS
sudo git clone https://github.com/TU_USUARIO/brujula-isc.git /opt/brujula-isc
sudo chown -R $USER:$USER /opt/brujula-isc
cd /opt/brujula-isc
```

Se pone en `/opt` y no dentro de `/home/<usuario>/web/...` para que el código y los datos no queden expuestos como archivos públicos.

## Paso 3. Instalar Ollama, el modelo y la app

```bash
bash deploy/setup.sh
```

El script:

1. Instala Ollama (si no está) como servicio de systemd y descarga `qwen2.5:7b` (~4.7 GB, tarda unos minutos).
2. Crea el entorno virtual `venv/` e instala FastAPI, Uvicorn, httpx y python-dotenv.
3. Crea `.env` a partir de `.env.example`.
4. Arranca la app con PM2 (`brujula-isc`) en `127.0.0.1:8010` y hace `pm2 save`.
5. Prueba `/api/health`. Debe salir algo como:
   `{"ok":true,"modelo":"qwen2.5:7b","modelo_descargado":true}`

Comprobaciones:

```bash
pm2 ls                          # brujula-isc en "online", junto a tu bot
ollama list                     # aparece qwen2.5:7b
ss -tlnp | grep -E "8010|11434" # ambos deben escuchar en 127.0.0.1, NO en 0.0.0.0
```

Prueba real del agente, todavía sin dominio:

```bash
curl -s -X POST http://127.0.0.1:8010/api/chat \
  -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"¿Qué materias hay en 8.º semestre?"}]}' | python3 -m json.tool
```

En `herramientas` debe aparecer `consultar_reticula`. La primera respuesta tarda más porque el modelo se carga en RAM; después se queda cargado (`OLLAMA_KEEP_ALIVE=-1`).

Si `pm2` no arrancó al reiniciar la VPS en el pasado, ejecuta una vez `pm2 startup` y sigue la instrucción que imprime (probablemente ya lo hiciste para el bot).

## Paso 4. Crear el dominio en HestiaCP

1. Entra al panel: `https://IP_DE_LA_VPS:8083` (o la URL que uses).
2. Ve a la pestaña **Web** → **Add Web Domain**.
3. Domain: `isc.jnhtn.com.mx`.
4. Desmarca **Create DNS zone** si tu DNS lo administras fuera de Hestia (por ejemplo en el panel de Hostinger). Si tus nameservers apuntan a Hestia, déjalo marcado.
5. Desmarca **Enable mail for this domain**.
6. Abre **Advanced Options** y marca:
   - **Enable SSL for this domain**
   - **Use Let's Encrypt to obtain SSL certificate**
   - **Enable automatic HTTPS redirection**
   - (opcional) **Enable HTTP Strict Transport Security (HSTS)**
7. **Save**. Hestia crea el dominio y saca el certificado. Si marca error de Let's Encrypt, el DNS todavía no propaga: espera unos minutos y vuelve a intentarlo desde *Edit → SSL*.

En este punto `https://isc.jnhtn.com.mx` muestra la página por defecto de Hestia. Es normal.

## Paso 5. Instalar y aplicar la plantilla "brujula"

```bash
cd /opt/brujula-isc
sudo bash deploy/hestia/instalar-plantillas.sh
```

El script lee `/usr/local/hestia/conf/hestia.conf` y detecta tu configuración:

- **Nginx + Apache** (lo más común): instala `brujula` como **Proxy Template**.
- **Sólo Nginx + PHP-FPM**: instala `brujula` como **Web Template (NGINX)**.

Después, en el panel: **Web** → `isc.jnhtn.com.mx` → **Edit** → **Advanced Options** y elige `brujula` en el campo que corresponda según lo que dijo el script (*Proxy Template* o *Web Template*). Luego **Save**.

Alternativa por consola (cambia `admin` por tu usuario de Hestia):

```bash
# Si el script dijo PROXY TEMPLATE:
sudo /usr/local/hestia/bin/v-change-web-domain-proxy-tpl admin isc.jnhtn.com.mx brujula
# Si el script dijo WEB TEMPLATE:
sudo /usr/local/hestia/bin/v-change-web-domain-tpl admin isc.jnhtn.com.mx brujula
```

La plantilla conserva las líneas `include .../nginx.conf_*` y `nginx.ssl.conf_*`, que Hestia usa para la redirección a HTTPS y para renovar el certificado automáticamente.

## Paso 6. Verificar

```bash
curl -I https://isc.jnhtn.com.mx            # HTTP/2 200 (o HTTP/1.1 200)
curl https://isc.jnhtn.com.mx/api/health    # {"ok":true,...}
```

Abre `https://isc.jnhtn.com.mx` en el navegador y prueba las sugerencias. También queda la documentación automática de la API en `https://isc.jnhtn.com.mx/docs`.

## Paso 7. Evidencias para la entrega

Toma capturas (o un video corto) de:

1. La pantalla inicial.
2. "¿Qué materias hay en 8.º semestre?" (se resalta la fila en la retícula).
3. "¿De qué trata Visión Artificial?" (responde con la liga al programa oficial).
4. Marcar materias en *Mi retícula* → **Calcular mi avance**.
5. "Me gustan los robots y la IA, ¿qué me conviene?".
6. El apartado desplegable "El agente…" abierto, mostrando la herramienta usada.

Guárdalas en `docs/capturas/` y súbelas al repositorio.

---

## Actualizar a la versión 3.2 (enrutador por reglas)

Agrega el enrutador que reconoce semestres, materias y trámites en la pregunta y elige la herramienta sin depender del modelo, aclara materias ambiguas al instante y mejora la búsqueda entre materias del RAG. No cambia `.env` ni el índice.

1. En tu computadora: copia `brujula-isc-v3.2.zip` encima del repositorio, `git add .`, `git commit -m "v3.2: enrutador por reglas"`, `git push`.
2. En la VPS:
   ```bash
   cd /opt/brujula-isc
   git pull
   pm2 restart brujula-isc
   pm2 logs brujula-isc --lines 30      # espera "Prompt precalentado en Ollama" y sal con Ctrl+C
   venv/bin/python -m pytest -q         # deben salir 88 passed
   venv/bin/python tests/evaluar.py
   ```

---

## Actualizar a la versión 3.1 (velocidad en CPU)

Corrige el error 503 por tiempo de espera: *prompt* más corto, prefijo en la caché de Ollama al arrancar, resultados del RAG más compactos, tope de tokens por respuesta y espera de 280 s.

**En tu computadora:** copia el contenido de `brujula-isc-v3.1.zip` encima de tu repositorio y haz `git add .`, `git commit -m "v3.1: velocidad en CPU"` y `git push`.

**En la VPS:**

1. `cd /opt/brujula-isc && git pull`
2. `nano .env` y deja así estas líneas (cámbialas o agrégalas):
   ```
   OLLAMA_TIMEOUT=280
   NUM_THREAD=8
   NUM_PREDICT=350
   ```
   `NUM_THREAD` debe ser el número que da el comando `nproc`.
3. `pm2 restart brujula-isc`
4. Espera a que el prompt quede en caché (de 1 a 3 minutos):
   ```bash
   pm2 logs brujula-isc --lines 30
   ```
   Cuando aparezca `Prompt precalentado en Ollama`, sal con Ctrl+C.
5. No hagas pruebas con `curl` directo a Ollama mientras usas el bot: Ollama atiende una petición a la vez y una petición ajena saca el prompt de la caché.
6. `venv/bin/python tests/evaluar.py` y pégame la salida.

---

## Actualizar a la versión 3 (RAG y monitoreo)

La versión 3 agrega la búsqueda en los PDF de los programas oficiales (RAG), la verificación que quita materias inventadas y el monitoreo por dispositivo, tema, día y hora. Tu base de datos se migra sola, sin perder conversaciones.

**En tu computadora**

1. Descomprime `brujula-isc-v3.zip` y copia **el contenido** de su carpeta `brujula-isc` encima de tu carpeta del repositorio (la que tiene `.git`). Acepta reemplazar.
2. Sube los cambios:
   ```bash
   git add .
   git commit -m "Versión 3: RAG de programas oficiales, verificación y monitoreo"
   git push
   ```
   Usa `git push` normal, **sin** `--force`.

**En la VPS**

3. Descarga los cambios:
   ```bash
   cd /opt/brujula-isc
   git pull
   ```
   Debe decir `Fast-forward`. Si vuelve a decir `divergent branches`, haz `git fetch` y `git reset --hard origin/main`.
4. Instala las librerías nuevas (pypdf y numpy):
   ```bash
   venv/bin/pip install -r requirements-dev.txt
   ```
5. Descarga el modelo de embeddings (unos 1.2 GB):
   ```bash
   ollama pull bge-m3
   ```
6. Ajusta la configuración:
   ```bash
   nano .env
   ```
   Cambia `NUM_CTX=8192` por `NUM_CTX=12288` (si no existe la línea, agrégala) y agrega al final:
   ```
   EMBED_MODEL=bge-m3
   TZ_LOCAL=America/Mexico_City
   ```
   Guarda con Ctrl+O, Enter, y sal con Ctrl+X.
7. Construye el índice de los programas oficiales. Descarga los 51 PDF del sitio del ITCG y calcula los embeddings; tarda unos minutos:
   ```bash
   venv/bin/python scripts/indexar_programas.py
   ```
   Al final imprime algo como `Índice: 1200 fragmentos de 51 programas` y el conteo por sección. Revisa dos cosas:
   - **Si alguna materia aparece en "Sin programa"**, su PDF no se pudo descargar. Vuelve a correr el comando: los que ya bajaron no se descargan otra vez.
   - **Si alguna dice "sin temario detectado"**, mándame el nombre de la materia para ajustar la lectura de ese PDF.
8. Reinicia y revisa:
   ```bash
   pm2 restart brujula-isc
   pm2 logs brujula-isc --lines 20
   ```
   No debe haber errores; sal con Ctrl+C.
9. Corre las pruebas (deben salir **64 passed**):
   ```bash
   venv/bin/python -m pytest -q
   ```
10. Corre la verificación contra el bot real (ahora son 20 preguntas):
    ```bash
    venv/bin/python tests/evaluar.py
    ```
    Pégame la salida completa.
11. Prueba en el navegador `https://isc.jnhtn.com.mx` (Ctrl+F5): pregunta "¿De qué trata Visión Artificial?" y abre "El agente…": debe decir que **buscó en los programas oficiales** y mostrar los fragmentos. Después abre `https://isc.jnhtn.com.mx/admin` para ver las gráficas nuevas.

**Si el ITCG actualiza un programa:** borra su PDF de `var/programas/` (se llama como la clave, p. ej. `TID-2502.pdf`), vuelve a correr el paso 7 y reinicia con `pm2 restart brujula-isc`.

---

## Actualizar a la versión 2 (chatbot de PLN)

La versión 2 agrega la capa de intenciones, aclaraciones, cierre, registro en SQLite, valoraciones, el panel `/admin` y las pruebas. Pasos:

**En tu computadora**

1. Descomprime el zip nuevo y copia su contenido **encima** de tu carpeta `brujula-isc` (la que tiene `.git`). Acepta reemplazar archivos.
2. Sube los cambios:
   ```bash
   cd brujula-isc
   git add .
   git commit -m "Versión 2: intenciones, contexto, registro y pruebas"
   git push
   ```

**En la VPS**

3. Descarga los cambios:
   ```bash
   cd /opt/brujula-isc
   git pull
   venv/bin/pip install -r requirements-dev.txt
   ```
4. Genera un token para el panel:
   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(24))"
   ```
   Cópialo. Luego abre la configuración:
   ```bash
   nano .env
   ```
   Agrega al final estas tres líneas (pega tu token y escribe cualquier frase larga como sal), guarda con Ctrl+O, Enter y sal con Ctrl+X:
   ```
   ADMIN_TOKEN=el-token-que-generaste
   HASH_SALT=una-frase-larga-cualquiera
   TEMPERATURE=0.2
   ```
   Si ya existía una línea `TEMPERATURE=0.3`, bórrala o cámbiala a 0.2.
5. Reinicia y revisa:
   ```bash
   pm2 restart brujula-isc
   pm2 logs brujula-isc --lines 20     # no debe haber errores; sal con Ctrl+C
   curl -s http://127.0.0.1:8010/api/health
   ```
6. Corre las pruebas automáticas (deben salir **45 passed**):
   ```bash
   venv/bin/python -m pytest -q
   ```
7. Corre la verificación contra el bot real (tarda unos minutos; espera a que termine):
   ```bash
   venv/bin/python tests/evaluar.py
   ```
   Al final imprime cuántas respuestas fueron correctas y crea `docs/verificacion.md`. Para ver el resultado:
   ```bash
   cat docs/verificacion.md
   ```
   Copia esa tabla al reporte. Si alguna sale "Revisar", mándamela para ajustarla.
8. Abre `https://isc.jnhtn.com.mx/admin`, pega tu token y presiona **Ver registro**. Ahí aparecen las conversaciones de la verificación: esa es la evidencia del registro de datos.

---

## Actualizar después de un cambio

```bash
cd /opt/brujula-isc
git pull
venv/bin/pip install -r requirements-dev.txt   # sólo si cambiaron las dependencias
pm2 restart brujula-isc
```

Los cambios en `data/` (retícula, trámites, perfiles) también requieren `pm2 restart brujula-isc`.

## Ajustes de rendimiento

- Con 8 vCPU, `qwen2.5:7b` genera aproximadamente 8 a 12 tokens por segundo: una respuesta típica tarda de 10 a 25 s. Si te parece lento, cambia en `.env` a `OLLAMA_MODEL=qwen2.5:3b` (el doble de rápido), ejecuta `ollama pull qwen2.5:3b` y `pm2 restart brujula-isc`.
- La RAM no es problema: el modelo de 7B ocupa unos 5 GB de tus 32 GB.

## Problemas comunes

| Síntoma | Causa probable | Solución |
|---|---|---|
| Sigue apareciendo la página de Hestia | La plantilla no se aplicó | Repite el paso 5 y revisa que el campo correcto diga `brujula` |
| **502 Bad Gateway** | La app no está corriendo | `pm2 logs brujula-isc` y `pm2 restart brujula-isc` |
| **503** "El asistente tardó demasiado" | El modelo tardó más de `OLLAMA_TIMEOUT` | Espera el `Prompt precalentado` tras reiniciar, sube `NUM_THREAD` a `nproc` o usa `qwen2.5:3b` |
| **504 Gateway Timeout** | El modelo tardó más de 300 s | Usa `qwen2.5:3b` o revisa la carga con `htop` |
| El bot dice que no puede describir el contenido de una materia | No se construyó el índice RAG | Paso 7 de la versión 3 y `pm2 restart brujula-isc` |
| "El modelo no está disponible" en el chat | Ollama detenido o modelo sin descargar | `systemctl status ollama`, `ollama list`, `ollama pull qwen2.5:7b` |
| Let's Encrypt falla | DNS sin propagar o proxy de Cloudflare activo | Verifica el paso 0 y repite desde *Edit → SSL* |
| "Demasiadas preguntas en un minuto" | Límite por IP | Sube `RATE_LIMIT_PER_MIN` en `.env` y reinicia |
| El agente responde sin usar herramientas | Modelo pequeño | Usa `qwen2.5:7b`; el botón **Calcular mi avance** siempre fuerza la herramienta |

Logs útiles:

```bash
pm2 logs brujula-isc --lines 100
journalctl -u ollama -n 100
tail -f /var/log/nginx/domains/isc.jnhtn.com.mx.error.log
```

## Alternativa sin HestiaCP

En un servidor con Nginx "puro", crea un `server` con el mismo bloque `location /` que está en `deploy/hestia/brujula-web.tpl` y saca el certificado con `sudo certbot --nginx -d isc.jnhtn.com.mx`.
