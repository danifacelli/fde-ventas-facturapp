"""Búsqueda (Preentrega 3): celular -> rol -> filtro en la base -> vectorial + BM25 -> fusión.

El filtro por rol va en la consulta a ChromaDB (where), en las dos búsquedas.
Un fragmento que el rol no puede leer nunca sale de la base: no se filtra después.
"""

import re
import unicodedata
from functools import lru_cache

from rank_bm25 import BM25Okapi

from configuracion import CONFIG

RAG = CONFIG["rag"]
VACIAS = set("""a al algo como con de del el en es esta este hay la las lo los me mi para por que
se si sin su sus te tengo un una y o cual cuando cuanto cuantos cuantas hago puedo""".split())


def rol_de(celular: str) -> str:
    """Los números del equipo están en config.toml. Cualquier otro es un interesado."""
    return CONFIG["roles"]["celulares"].get(celular, CONFIG["roles"]["por_defecto"])


def filtro(rol: str) -> dict:
    return {f"rol_{rol}": True}


def palabras(texto: str) -> list[str]:
    plano = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    return [p for p in re.findall(r"\w+", plano) if p not in VACIAS]


def _vectorial(col, embedder, consulta: str, rol: str, n: int) -> list[str]:
    respuesta = col.query(query_embeddings=[embedder.embed_consulta(consulta)], n_results=n,
                          where=filtro(rol), include=[])
    return respuesta["ids"][0]


def _bm25(permitidos: dict, consulta: str, n: int) -> list[str]:
    # ponytail: el índice se arma en cada búsqueda; con cientos de fragmentos son milisegundos.
    # Si la base crece, guardarlo por rol y rehacerlo en cada ingesta.
    indice = BM25Okapi([palabras(texto) for texto in permitidos["documents"]])
    puntajes = indice.get_scores(palabras(consulta))
    orden = sorted(range(len(puntajes)), key=lambda i: puntajes[i], reverse=True)
    return [permitidos["ids"][i] for i in orden if puntajes[i] > 0][:n]


def fusionar(rankings: dict[str, list[str]], rrf_k: int) -> list[tuple[str, float, dict]]:
    """RRF: cada búsqueda aporta 1 / (rrf_k + puesto). Gana el que queda arriba en las dos."""
    puntajes: dict[str, float] = {}
    puestos: dict[str, dict] = {}
    for nombre, ranking in rankings.items():
        for puesto, fragmento_id in enumerate(ranking, start=1):
            puntajes[fragmento_id] = puntajes.get(fragmento_id, 0) + 1 / (rrf_k + puesto)
            puestos.setdefault(fragmento_id, {})[nombre] = puesto
    orden = sorted(puntajes, key=puntajes.get, reverse=True)
    return [(fid, round(puntajes[fid], 5), puestos[fid]) for fid in orden]


@lru_cache(maxsize=1)
def _por_defecto():
    """La colección y el embedder reales, abiertos una sola vez."""
    from embeddings import EmbedderOpenAI
    from ingesta import abrir_coleccion
    return abrir_coleccion(), EmbedderOpenAI()


def buscar(consulta: str, usuario: str, k: int | None = None, modo: str = "hibrida",
           col=None, embedder=None) -> list[dict]:
    """usuario es el celular de quien escribe. modo: hibrida, vectorial o bm25.

    Devuelve hasta k fragmentos con documento, fragmento_id, texto y puntaje.
    """
    if col is None or embedder is None:
        col, embedder = _por_defecto()
    k = k or RAG["k"]
    rol = rol_de(usuario)
    # Todo lo que este rol puede leer. Sale de la base ya filtrado.
    permitidos = col.get(where=filtro(rol), include=["documents", "metadatas"])
    if not permitidos["ids"]:
        return []
    candidatos = min(max(3 * k, 10), len(permitidos["ids"]))

    rankings = {}
    if modo in ("hibrida", "vectorial"):
        rankings["vectorial"] = _vectorial(col, embedder, consulta, rol, candidatos)
    if modo in ("hibrida", "bm25"):
        rankings["bm25"] = _bm25(permitidos, consulta, candidatos)

    lugar = {fragmento_id: i for i, fragmento_id in enumerate(permitidos["ids"])}
    resultados = []
    for fragmento_id, puntaje, puestos in fusionar(rankings, RAG["rrf_k"])[:k]:
        meta = permitidos["metadatas"][lugar[fragmento_id]]
        resultados.append({
            "documento": meta["documento"], "fragmento_id": fragmento_id,
            "texto": permitidos["documents"][lugar[fragmento_id]], "puntaje": puntaje,
            "seccion": meta["seccion"], "fuente": meta["fuente"], "puestos": puestos,
        })
    return resultados


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Probar una búsqueda")
    parser.add_argument("consulta")
    parser.add_argument("--celular", default="+59899000001")
    parser.add_argument("--modo", default="hibrida", choices=["hibrida", "vectorial", "bm25"])
    args = parser.parse_args()
    print(f"rol: {rol_de(args.celular)} · modo: {args.modo}")
    for r in buscar(args.consulta, args.celular, modo=args.modo):
        print(f"{r['puntaje']:.5f}  {r['fragmento_id']:<28} {r['seccion'][:50]}  {r['puestos']}")
