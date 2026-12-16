"""Embeddings con OpenAI. La misma clase se usa en la ingesta y en la consulta."""

from openai import OpenAI

from configuracion import CONFIG

LOTE = 256  # textos por llamada


class EmbedderOpenAI:
    def __init__(self, modelo: str | None = None):
        self.nombre = modelo or CONFIG["rag"]["modelo_embedding"]
        self.tokens = 0  # los que se van usando, para calcular el costo
        self._cliente = OpenAI(timeout=CONFIG["motor"]["timeout_segundos"])

    def embed_documentos(self, textos: list[str]) -> list[list[float]]:
        vectores = []
        for i in range(0, len(textos), LOTE):
            respuesta = self._cliente.embeddings.create(model=self.nombre, input=textos[i:i + LOTE])
            self.tokens += respuesta.usage.total_tokens
            vectores += [dato.embedding for dato in respuesta.data]
        return vectores

    def embed_consulta(self, texto: str) -> list[float]:
        return self.embed_documentos([texto])[0]

    def costo_usd(self) -> float:
        return round(self.tokens / 1_000_000 * CONFIG["rag"]["precio_embedding"], 6)
