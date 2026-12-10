"""Construye el índice RAG de los programas oficiales de las materias.

Pasos: descarga cada PDF de data/reticula.json (se guardan en var/programas/), extrae el
texto, lo divide en secciones y fragmentos, calcula embeddings con Ollama y guarda
var/indice/fragmentos.json (+ embeddings.npy).

Uso (en la VPS, desde la raíz del proyecto):
  ollama pull bge-m3                                  # modelo de embeddings (una vez)
  venv/bin/python scripts/indexar_programas.py        # tarda unos minutos
  venv/bin/python scripts/indexar_programas.py --sin-embeddings   # sólo BM25
Después: pm2 restart brujula-isc
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from pypdf import PdfReader  # noqa: E402

from app import config, rag  # noqa: E402
from app.tools import MATERIAS  # noqa: E402


def descargar(materia: dict, cliente: httpx.Client) -> Path | None:
    destino = config.PROGRAMAS_DIR / f"{materia['clave']}.pdf"
    if destino.exists() and destino.stat().st_size > 1000:
        return destino
    url = materia.get("programa_url")
    if not url:
        return None
    try:
        r = cliente.get(url, follow_redirects=True)
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise ValueError("la respuesta no es un PDF")
        destino.write_bytes(r.content)
        return destino
    except Exception as exc:
        print(f"   ! no se pudo descargar: {exc}")
        return None


def extraer(pdf: Path) -> str:
    lector = PdfReader(str(pdf))
    return "\n".join((p.extract_text() or "") for p in lector.pages)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sin-embeddings", action="store_true", help="sólo índice léxico (BM25)")
    ap.add_argument("--modelo", default=config.EMBED_MODEL, help="modelo de embeddings de Ollama")
    args = ap.parse_args()

    config.PROGRAMAS_DIR.mkdir(parents=True, exist_ok=True)
    config.INDEX_DIR.mkdir(parents=True, exist_ok=True)

    fragmentos, fallas = [], []
    print(f"1/3 Descargando y leyendo {len(MATERIAS)} programas…")
    with httpx.Client(timeout=60, headers={"User-Agent": "BrujulaISC/3 (indexador)"}) as cliente:
        for i, m in enumerate(MATERIAS, 1):
            print(f"[{i:2}/{len(MATERIAS)}] {m['nombre'][:55]:55}", end=" ", flush=True)
            pdf = descargar(m, cliente)
            if not pdf:
                fallas.append(m["nombre"])
                print("FALLA")
                continue
            texto = extraer(pdf)
            frags = rag.fragmentos_de_programa(texto, m)
            secciones = Counter(f["seccion"] for f in frags)
            aviso = "" if "Temario" in secciones else "  (sin temario detectado: revisar PDF)"
            print(f"{len(frags):3} fragmentos{aviso}")
            fragmentos.extend(frags)
            time.sleep(0.3)  # no saturar el sitio del ITCG

    modelo = ""
    if not args.sin_embeddings and args.modelo:
        print(f"2/3 Calculando embeddings con {args.modelo} ({len(fragmentos)} fragmentos)…")
        try:
            import numpy as np
            vectores = []
            for j in range(0, len(fragmentos), 16):
                lote = [f"{f['materia']} · {f['seccion']}\n{f['texto']}" for f in fragmentos[j:j + 16]]
                vectores.extend(rag.embeber(lote, args.modelo))
                print(f"   {min(j + 16, len(fragmentos))}/{len(fragmentos)}", end="\r", flush=True)
            mat = np.asarray(vectores, dtype="float32")
            mat /= np.linalg.norm(mat, axis=1, keepdims=True).clip(min=1e-9)
            np.save(config.INDEX_DIR / "embeddings.npy", mat)
            modelo = args.modelo
            print(f"\n   listo: {mat.shape[0]} vectores de {mat.shape[1]} dimensiones")
        except Exception as exc:
            print(f"\n   ! sin embeddings ({exc}). ¿Hiciste 'ollama pull {args.modelo}'? Se usará sólo BM25.")
            (config.INDEX_DIR / "embeddings.npy").unlink(missing_ok=True)
    else:
        print("2/3 Embeddings omitidos: se usará sólo BM25.")
        (config.INDEX_DIR / "embeddings.npy").unlink(missing_ok=True)

    print("3/3 Guardando índice…")
    (config.INDEX_DIR / "fragmentos.json").write_text(json.dumps({
        "creado": datetime.now().isoformat(timespec="seconds"), "modelo_embeddings": modelo,
        "materias": len(MATERIAS) - len(fallas), "fragmentos": fragmentos}, ensure_ascii=False), "utf-8")
    por_seccion = Counter(f["seccion"] for f in fragmentos)
    print(f"\nÍndice: {len(fragmentos)} fragmentos de {len(MATERIAS) - len(fallas)} programas.")
    print("Por sección:", ", ".join(f"{s} {n}" for s, n in por_seccion.most_common()))
    if fallas:
        print("Sin programa:", ", ".join(fallas))
    print("Ahora reinicia el bot:  pm2 restart brujula-isc")
    return 0


if __name__ == "__main__":
    sys.exit(main())
