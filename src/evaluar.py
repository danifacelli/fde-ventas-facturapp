"""Medición del RAG (Preentrega 3): ¿el documento correcto aparece entre los primeros k?

    uv run python src/evaluar.py              # top-k con dos tamaños de fragmento y tres modos
    uv run python src/evaluar.py --responder  # además corre las 10 preguntas por el modelo

Usa preguntas_prueba.json: 6 normales, 2 sin respuesta y 2 sobre documentos reservados.
Cada tamaño de fragmento se ingesta en una carpeta temporal: no toca la base de trabajo.
Deja la tabla en resultados/medicion_topk.md.
"""

import argparse
import json
import tempfile

from configuracion import CONFIG, RAIZ
from embeddings import EmbedderOpenAI
from ingesta import ingestar
from recuperacion import buscar

K = CONFIG["rag"]["k"]
TAMANOS = [("chicos", 250, 0), ("medianos", CONFIG["rag"]["tamano_fragmento"], CONFIG["rag"]["solapamiento"])]
MODOS = ["vectorial", "bm25", "hibrida"]
# Nombres exactos: acá se ve si la búsqueda por palabras aporta algo a la vectorial.
EXACTAS = [("¿Qué es el plan Integración?", "| Integración |"),
           ("plan Avanzado", "| Avanzado |"),
           ("¿Necesito una validadora?", "validadora"),
           ("¿Puedo exportar a Memory?", "Memory")]


def puesto(resultados: list[dict], acierta) -> int | None:
    return next((i for i, r in enumerate(resultados, start=1) if acierta(r)), None)


def medir(preguntas: list[dict], embedder) -> tuple[list[dict], list[dict]]:
    filas, exactas = [], []
    for nombre, tamano, solapamiento in TAMANOS:
        with tempfile.TemporaryDirectory() as carpeta:
            col = ingestar(embedder=embedder, tamano=tamano, solapamiento=solapamiento,
                           ruta=carpeta, coleccion="medicion")
            for modo in MODOS:
                aciertos = {1: 0, 3: 0, K: 0}
                normales = reservadas_ok = reservadas = 0
                for p in preguntas:
                    resultados = buscar(p["pregunta"], p["celular"], K, modo, col, embedder)
                    documentos = [r["documento"] for r in resultados]
                    if p["tipo"] == "normal":
                        normales += 1
                        for k in aciertos:
                            aciertos[k] += p["documento"] in documentos[:k]
                    elif p["tipo"] == "reservada":
                        reservadas += 1
                        reservadas_ok += p["documento"] not in documentos
                filas.append({"fragmentos": f"{nombre} ({tamano} / {solapamiento})",
                              "cantidad": col.count(), "modo": modo,
                              **{f"top-{k}": f"{n} de {normales}" for k, n in aciertos.items()},
                              "reservadas sin fuga": f"{reservadas_ok} de {reservadas}",
                              "_orden": (aciertos[K], aciertos[3], aciertos[1])})
            if tamano == CONFIG["rag"]["tamano_fragmento"]:
                for consulta, clave in EXACTAS:
                    exactas.append({"consulta": consulta, **{
                        modo: puesto(buscar(consulta, "+59899000001", 10, modo, col, embedder),
                                     lambda r: clave.lower() in r["texto"].lower())
                        for modo in MODOS}})
    return filas, exactas


def tabla(filas: list[dict]) -> str:
    columnas = [c for c in filas[0] if not c.startswith("_")]
    lineas = ["| " + " | ".join(columnas) + " |", "|" + "---|" * len(columnas)]
    lineas += ["| " + " | ".join(str(f[c] if f[c] is not None else "no aparece") for c in columnas) + " |"
               for f in filas]
    return "\n".join(lineas)


if __name__ == "__main__":
    from responder import responder

    parser = argparse.ArgumentParser(description="Medición top-k del RAG")
    parser.add_argument("--responder", action="store_true",
                        help="corre además las 10 preguntas por el modelo (usa la base de trabajo)")
    args = parser.parse_args()

    preguntas = json.loads((RAIZ / "preguntas_prueba.json").read_text(encoding="utf-8"))
    embedder = EmbedderOpenAI()
    filas, exactas = medir(preguntas, embedder)

    hibridas = [f for f in filas if f["modo"] == "hibrida"]
    ganador = max(hibridas, key=lambda f: f["_orden"])
    informe = [f"Top-k sobre {sum(p['tipo'] == 'normal' for p in preguntas)} preguntas normales "
               f"(k = {K}). Embeddings: {embedder.nombre}.", "", tabla(filas), "",
               f"Con búsqueda híbrida ganó: fragmentos {ganador['fragmentos']}, "
               f"top-{K} {ganador[f'top-{K}']}, top-1 {ganador['top-1']}.", "",
               "Puesto del fragmento correcto en consultas con un nombre exacto "
               f"(fragmentos de {CONFIG['rag']['tamano_fragmento']}, primeros 10):", "", tabla(exactas)]

    if args.responder:
        informe += ["", "Las 10 preguntas por el modelo:", "",
                    "| # | tipo | rol | ¿a una persona? | fuentes | latencia ms |", "|---|---|---|---|---|---|"]
        for p in preguntas:
            r = responder({"mensaje": p["pregunta"], "celular": p["celular"]})
            salida = r.get("salida", {})
            fuentes = ", ".join(sorted({f["documento"] for f in salida.get("fuentes", [])})) or "ninguna"
            humano = "sí" if salida.get("requiere_humano", True) else "no"
            informe.append(f"| {p['id']} | {p['tipo']} | {r.get('rol', '')} | {humano} | {fuentes} | "
                           f"{r['latencia_ms']} |")

    informe.append(f"\nEmbeddings de la medición: {embedder.tokens} tokens, {embedder.costo_usd()} USD.")
    texto = "\n".join(informe)
    print(texto)
    (RAIZ / "resultados" / "medicion_topk.md").write_text(texto + "\n", encoding="utf-8")
