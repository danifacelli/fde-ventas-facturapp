"""Ingesta (Preentrega 3): carpeta de documentos -> fragmentos con metadatos -> ChromaDB.

Un solo comando:  uv run python src/ingesta.py
Otra carpeta u otro tamaño:  uv run python src/ingesta.py docs_cliente --tamano 250 --solapamiento 0

Cada documento es un .md con un encabezado que dice quién lo puede leer:

    ---
    titulo: Módulo Reparto
    roles: interesado, equipo
    fuente: https://...
    ---

Un documento sin roles lo ve solo el equipo: se niega por defecto.
"""

import argparse
import re
from dataclasses import dataclass
from pathlib import Path

import chromadb

from configuracion import CONFIG, RAIZ

RAG = CONFIG["rag"]
ROLES = CONFIG["roles"]["todos"]
SEPARADORES = ["\n\n", "\n", ". ", " "]  # se corta primero por párrafo, después por línea...


@dataclass
class Documento:
    id: str
    titulo: str
    roles: list[str]
    fuente: str
    texto: str


# --- 1. Leer y limpiar -----------------------------------------------------------
def leer_documento(ruta: Path) -> Documento:
    crudo = ruta.read_text(encoding="utf-8")
    encabezado, cuerpo = {}, crudo
    coincidencia = re.match(r"^---\s*\n(.*?)\n---\s*\n", crudo, re.S)
    if coincidencia:
        cuerpo = crudo[coincidencia.end():]
        for linea in coincidencia.group(1).splitlines():
            clave, _, valor = linea.partition(":")
            encabezado[clave.strip()] = valor.strip()
    roles = [r.strip() for r in encabezado.get("roles", "").split(",") if r.strip() in ROLES]
    return Documento(
        id=ruta.stem,
        titulo=encabezado.get("titulo", ruta.stem),
        roles=roles or [CONFIG["roles"]["sin_roles"]],
        fuente=encabezado.get("fuente", ""),
        texto=limpiar(cuerpo),
    )


def limpiar(texto: str) -> str:
    texto = texto.replace("\r\n", "\n").replace("\t", " ")
    texto = re.sub(r"[^\S\n]+", " ", texto)   # espacios repetidos
    texto = re.sub(r"\n{3,}", "\n\n", texto)  # renglones en blanco repetidos
    return "".join(c for c in texto if c == "\n" or c.isprintable()).strip()


def leer_carpeta(carpeta: str | Path) -> list[Documento]:
    return [leer_documento(ruta) for ruta in sorted(Path(carpeta).glob("*.md"))]


# --- 2. Secciones y fragmentos ---------------------------------------------------
def dividir_secciones(texto: str) -> list[tuple[str, str]]:
    """Corta en los títulos de Markdown. Devuelve (ruta de la sección, cuerpo)."""
    pila: list[tuple[int, str]] = []
    secciones, renglones, actual = [], [], "General"

    def cerrar():
        cuerpo = "\n".join(renglones).strip()
        if cuerpo:
            secciones.append((actual, cuerpo))

    for linea in texto.splitlines():
        titulo = re.match(r"^(#{1,6})\s+(.*)", linea)
        if not titulo:
            renglones.append(linea)
            continue
        cerrar()
        renglones = []
        nivel, nombre = len(titulo.group(1)), titulo.group(2).strip()
        pila = [(n, t) for n, t in pila if n < nivel] + [(nivel, nombre)]
        actual = " > ".join(t for n, t in pila if n > 1) or nombre
    cerrar()
    return secciones


def _partir(texto: str, tamano: int, separadores: list[str]) -> list[str]:
    if len(texto) <= tamano:
        return [texto]
    separador = next((s for s in separadores if s in texto), None)
    if separador is None:
        return [texto[i:i + tamano] for i in range(0, len(texto), tamano)]
    resto = separadores[separadores.index(separador) + 1:]
    piezas, actual = [], ""
    for parte in texto.split(separador):
        candidato = f"{actual}{separador}{parte}" if actual else parte
        if len(candidato) <= tamano:
            actual = candidato
            continue
        if actual:
            piezas.append(actual)
        if len(parte) > tamano:
            piezas.extend(_partir(parte, tamano, resto))
            actual = ""
        else:
            actual = parte
    if actual:
        piezas.append(actual)
    return piezas


def fragmentar(texto: str, tamano: int, solapamiento: int) -> list[str]:
    """Corta por párrafo, línea, oración y palabra, en ese orden, sin pasarse del tamaño."""
    piezas = [p.strip() for p in _partir(texto, tamano, SEPARADORES) if p.strip()]
    salida = []
    for i, pieza in enumerate(piezas):
        if i and solapamiento:
            cola = piezas[i - 1][-solapamiento:]
            cola = cola.split(" ", 1)[1] if " " in cola else cola  # sin cortar palabras
            pieza = f"{cola} {pieza}"
        salida.append(pieza)
    return salida


# --- 3. Ingesta ------------------------------------------------------------------
def ingestar(carpeta: str | Path | None = None, embedder=None, tamano: int | None = None,
             solapamiento: int | None = None, ruta: str | Path | None = None,
             coleccion: str | None = None):
    """Recibe la carpeta de documentos y devuelve la colección de ChromaDB.

    Borra la colección anterior: cambiar el tamaño de fragmento no deja fragmentos viejos.
    """
    tamano = RAG["tamano_fragmento"] if tamano is None else tamano
    solapamiento = RAG["solapamiento"] if solapamiento is None else solapamiento
    if embedder is None:
        from embeddings import EmbedderOpenAI
        embedder = EmbedderOpenAI()

    ids, textos, metadatos = [], [], []
    for doc in leer_carpeta(carpeta or RAIZ / RAG["carpeta_docs"]):
        numero = 0
        for seccion, cuerpo in dividir_secciones(doc.texto):
            for fragmento in fragmentar(cuerpo, tamano, solapamiento):
                ids.append(f"{doc.id}#{numero}")
                # El título y la sección van dentro del texto: una respuesta como
                # "No. Es la misma app" no se entiende sin saber de qué módulo habla.
                textos.append(f"{doc.titulo} > {seccion}\n{fragmento}")
                metadatos.append({
                    "documento": doc.id, "titulo": doc.titulo, "seccion": seccion,
                    "fuente": doc.fuente, "roles": ", ".join(doc.roles),
                    # Un booleano por rol: es lo que filtra el where de Chroma.
                    **{f"rol_{rol}": rol in doc.roles for rol in ROLES},
                    "tamano": tamano, "solapamiento": solapamiento,
                })
                numero += 1

    cliente = chromadb.PersistentClient(path=str(ruta or RAIZ / RAG["carpeta_chroma"]))
    nombre = coleccion or RAG["coleccion"]
    if nombre in [c.name for c in cliente.list_collections()]:
        cliente.delete_collection(nombre)
    col = cliente.create_collection(
        nombre, embedding_function=None,  # los vectores los calcula el embedder, no Chroma
        metadata={"hnsw:space": "cosine", "modelo_embedding": embedder.nombre})
    if ids:
        col.add(ids=ids, documents=textos, metadatas=metadatos,
                embeddings=embedder.embed_documentos(textos))
    return col


def abrir_coleccion(ruta: str | Path | None = None, coleccion: str | None = None):
    cliente = chromadb.PersistentClient(path=str(ruta or RAIZ / RAG["carpeta_chroma"]))
    return cliente.get_collection(coleccion or RAG["coleccion"], embedding_function=None)


def resumen(col) -> list[dict]:
    """Una fila por documento: quién lo lee y en cuántos fragmentos quedó."""
    filas: dict[str, dict] = {}
    for meta in col.get(include=["metadatas"])["metadatas"]:
        fila = filas.setdefault(meta["documento"], {"documento": meta["documento"],
                                                    "roles": meta["roles"], "fragmentos": 0})
        fila["fragmentos"] += 1
    return list(filas.values())


if __name__ == "__main__":
    import json

    from embeddings import EmbedderOpenAI

    parser = argparse.ArgumentParser(description="Ingesta de los documentos a ChromaDB")
    parser.add_argument("carpeta", nargs="?", default=str(RAIZ / RAG["carpeta_docs"]))
    parser.add_argument("--tamano", type=int, default=RAG["tamano_fragmento"])
    parser.add_argument("--solapamiento", type=int, default=RAG["solapamiento"])
    args = parser.parse_args()

    embedder = EmbedderOpenAI()
    col = ingestar(args.carpeta, embedder, args.tamano, args.solapamiento)
    print(f"{'documento':<28} {'roles':<22} fragmentos")
    for fila in resumen(col):
        print(f"{fila['documento']:<28} {fila['roles']:<22} {fila['fragmentos']}")
    print(f"\nColección '{col.name}': {col.count()} fragmentos de hasta {args.tamano} caracteres "
          f"(solapamiento {args.solapamiento}).")
    print(f"Embeddings: {embedder.nombre}, {embedder.tokens} tokens, {embedder.costo_usd()} USD.")
    ejemplo = col.get(limit=1, include=["metadatas"])
    print(f"\nMetadatos del fragmento {ejemplo['ids'][0]}:")
    print(json.dumps(ejemplo["metadatas"][0], ensure_ascii=False, indent=2))
