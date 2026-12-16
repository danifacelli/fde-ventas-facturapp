"""Embedder para las pruebas: sin red y sin clave. Cuenta palabras y trigramas en un vector."""

import hashlib
import math
import re
import unicodedata


class EmbedderFalso:
    nombre = "hash-para-pruebas"

    def __init__(self, dim: int = 256):
        self.dim = dim

    def _vector(self, texto: str) -> list[float]:
        plano = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
        vector = [0.0] * self.dim
        for palabra in re.findall(r"\w+", plano):
            for trozo in [palabra] + [palabra[i:i + 3] for i in range(max(len(palabra) - 2, 0))]:
                h = int(hashlib.md5(trozo.encode()).hexdigest(), 16)
                vector[h % self.dim] += 1.0 if (h >> 8) & 1 else -1.0
        norma = math.sqrt(sum(x * x for x in vector)) or 1.0
        return [x / norma for x in vector]

    def embed_documentos(self, textos: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in textos]

    def embed_consulta(self, texto: str) -> list[float]:
        return self._vector(texto)
