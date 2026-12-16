"""Motor LLM base del agente de ventas de FacturApp (Preentrega 2).

Recibe un mensaje de WhatsApp, lo valida, se lo pasa a un modelo real (OpenAI, Anthropic,
Google o Groq) y devuelve una respuesta validada con Pydantic, con tokens, costo y latencia.

Correlo con:  uv run python src/motor.py
Otro proveedor: uv run python src/motor.py --proveedor google
"""

import argparse
import json
import logging
import time
from datetime import datetime, timezone

from pydantic import ValidationError

from configuracion import CONFIG, RAIZ
from contratos import Entrada, Salida
from proveedores import (
    PROVEEDORES,
    clasificar_error,
    datos_proveedor,
    falta_clave,
    llamar_modelo,
    proveedor_activo,
)

logging.basicConfig(level=logging.WARNING, format="%(levelname)s | %(message)s")
log = logging.getLogger("motor")

LOG_LLAMADAS = RAIZ / "resultados" / "llamadas.jsonl"


# --- 1. Prompt: vive en un archivo aparte, no dentro de la función ----------
def armar_prompt_sistema(archivo: str | None = None) -> str:
    plantilla = (RAIZ / (archivo or CONFIG["prompt"]["archivo"])).read_text(encoding="utf-8")
    esquema = json.dumps(Salida.model_json_schema(), ensure_ascii=False, indent=2)
    return plantilla.replace("{esquema_json}", esquema)


def armar_mensaje(entrada: Entrada, fragmentos: list[dict] | None) -> str:
    """Al modelo le llega solo el texto del mensaje. El celular se queda de este lado.

    Con RAG se agregan los fragmentos que esa persona puede leer, cada uno con su id.
    """
    mensaje = entrada.model_dump_json(include={"mensaje"})
    if fragmentos is None:
        return mensaje
    bloques = "\n".join(
        f'<fragmento id="{f["fragmento_id"]}" documento="{f["documento"]}">\n{f["texto"]}\n</fragmento>'
        for f in fragmentos)
    return f"<contexto>\n{bloques}\n</contexto>\n<mensaje>\n{mensaje}\n</mensaje>"


# --- 2. Medición y errores ---------------------------------------------------
def calcular_costo(tokens_entrada: int, tokens_salida: int, proveedor: str) -> float:
    """Usa la tarifa paga del modelo. En un plan gratuito es lo que costaría pagando."""
    datos = datos_proveedor(proveedor)
    costo = (
        tokens_entrada / 1_000_000 * datos["precio_entrada"]
        + tokens_salida / 1_000_000 * datos["precio_salida"]
    )
    return round(costo, 6)


def describir_errores(error: ValidationError) -> list[dict]:
    """Convierte un ValidationError en una lista simple: qué campo y por qué."""
    return [
        {
            "campo": ".".join(str(parte) for parte in e["loc"]) or "(respuesta completa)",
            "problema": e["msg"],
        }
        for e in error.errors()
    ]


def extraer_json(texto: str) -> str:
    """Si el modelo envuelve el JSON en ```json ... ```, nos quedamos con el objeto."""
    inicio, fin = texto.find("{"), texto.rfind("}")
    return texto[inicio:fin + 1] if inicio != -1 and fin > inicio else texto


def armar_resultado(ok, etapa, proveedor, intentos, tokens_entrada, tokens_salida,
                    inicio, **datos):
    """Toda respuesta del motor, exitosa o no, lleva la misma medición."""
    conocido = proveedor in PROVEEDORES
    version = datos.pop("version_prompt", CONFIG["prompt"]["version"])
    return {
        "ok": ok,
        "etapa": etapa,
        **datos,
        "intentos": intentos,
        "tokens_entrada": tokens_entrada,
        "tokens_salida": tokens_salida,
        "costo_usd": calcular_costo(tokens_entrada, tokens_salida, proveedor) if conocido else 0,
        "latencia_ms": int((time.perf_counter() - inicio) * 1000),
        "proveedor": proveedor,
        "modelo": datos_proveedor(proveedor)["modelo"] if conocido else None,
        "plan": datos_proveedor(proveedor)["plan"] if conocido else None,
        "version_prompt": version,
    }


def registrar(resultado: dict) -> None:
    """Una línea por llamada real. De acá sale el KPI técnico de la PE1 (latencia).

    No guarda el mensaje ni el celular: solo la medición.
    """
    linea = {"fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             **{k: v for k, v in resultado.items() if k not in ("salida", "errores")}}
    LOG_LLAMADAS.parent.mkdir(exist_ok=True)
    with open(LOG_LLAMADAS, "a", encoding="utf-8") as archivo:
        archivo.write(json.dumps(linea, ensure_ascii=False) + "\n")


# --- 3. El motor -------------------------------------------------------------
def procesar(datos: dict, proveedor: str | None = None, llamar=None, recuperar=None) -> dict:
    """llamar sirve para las pruebas: les pasamos un modelo simulado y no se usa ninguna API.

    recuperar es el enganche del RAG (src/responder.py): recibe la Entrada y devuelve el rol
    de quien escribe y los fragmentos que puede leer. Sin recuperar, el motor es el de la PE2.
    """
    resultado = _procesar(datos, proveedor, llamar, recuperar)
    if llamar is None:  # las pruebas con modelo simulado no ensucian el log
        registrar(resultado)
    return resultado


def _procesar(datos: dict, proveedor: str | None, llamar, recuperar=None) -> dict:
    inicio = time.perf_counter()
    proveedor = proveedor_activo(proveedor)
    tokens_entrada = tokens_salida = 0
    intentos = 0

    # Etapa 1: validar la entrada ANTES de gastar tokens.
    try:
        entrada = Entrada(**datos)
    except ValidationError as error:
        log.warning("Entrada inválida: %s", describir_errores(error))
        return armar_resultado(False, "VALIDACION_ENTRADA", proveedor, 0, 0, 0, inicio,
                               errores=describir_errores(error))

    # Etapa 2: revisar que el proveedor exista y que su clave esté en .env.
    if proveedor not in PROVEEDORES:
        return armar_resultado(False, "CONFIGURACION", proveedor, 0, 0, 0, inicio,
                               errores=[{"campo": "proveedor", "problema":
                                         f"usá uno de estos: {', '.join(PROVEEDORES)}"}])
    if llamar is None:
        variable = falta_clave(proveedor)
        if variable:
            return armar_resultado(False, "CONFIGURACION", proveedor, 0, 0, 0, inicio,
                                   errores=[{"campo": variable,
                                             "problema": "falta la clave en el archivo .env"}])
        llamar = llamar_modelo

    # Etapa 2b (PE3): buscar en los documentos lo que esta persona puede leer.
    fragmentos = contexto = None
    extra = {}
    if recuperar is not None:
        try:
            rol, fragmentos = recuperar(entrada)
        except Exception as error:  # la búsqueda también llama a una API (embeddings)
            etapa, problema = clasificar_error(error)
            log.error("Error al buscar en los documentos (%s): %s", etapa, problema)
            return armar_resultado(False, etapa, proveedor, 0, 0, 0, inicio,
                                   errores=[{"campo": "busqueda", "problema": problema}])
        contexto = {"rol": rol, "mensaje": entrada.mensaje,
                    "fragmentos": {f["fragmento_id"]: f for f in fragmentos}}
        extra = {"rol": rol, "version_prompt": CONFIG["rag"]["version_prompt"],
                 "recuperados": [{"fragmento_id": f["fragmento_id"], "documento": f["documento"],
                                  "puntaje": f["puntaje"]} for f in fragmentos]}

    sistema = armar_prompt_sistema(CONFIG["rag"]["prompt"] if recuperar else None)
    mensajes = [{"role": "user", "content": armar_mensaje(entrada, fragmentos)}]

    # Etapa 3: llamar al modelo y validar. Si falla la validación, un reintento.
    max_intentos = 1 + CONFIG["motor"]["max_reintentos_validacion"]
    errores: list[dict] = []
    for intentos in range(1, max_intentos + 1):
        try:
            texto, t_in, t_out = llamar(sistema, mensajes, proveedor)
        except Exception as error:
            # Atrapamos cualquier error, pero SOLO alrededor de la llamada al proveedor
            # y sin esconderlo: lo clasificamos y guardamos su tipo y su mensaje.
            etapa, problema = clasificar_error(error)
            log.error("Intento %d: error de API (%s): %s", intentos, etapa, problema)
            return armar_resultado(False, etapa, proveedor, intentos, tokens_entrada,
                                   tokens_salida, inicio,
                                   errores=[{"campo": "api", "problema": problema}], **extra)

        tokens_entrada += t_in
        tokens_salida += t_out

        try:
            salida = Salida.model_validate_json(extraer_json(texto), context=contexto)
            return armar_resultado(True, "OK", proveedor, intentos, tokens_entrada,
                                   tokens_salida, inicio, salida=salida.model_dump(mode="json"),
                                   **extra)
        except ValidationError as error:
            errores = describir_errores(error)
            for e in errores:
                log.warning("Intento %d: falló el campo '%s': %s",
                            intentos, e["campo"], e["problema"])
            # Para el reintento, le mostramos al modelo su respuesta y qué corregir.
            mensajes.append({"role": "assistant", "content": texto})
            mensajes.append({"role": "user", "content":
                             "Tu respuesta no cumple el esquema. Corregí estos errores y "
                             "devolvé solo el JSON: " + json.dumps(errores, ensure_ascii=False)})

    # Si llegamos acá, falló la validación en todos los intentos.
    return armar_resultado(False, "VALIDACION_SALIDA", proveedor, intentos, tokens_entrada,
                           tokens_salida, inicio, errores=errores, **extra)


# --- 4. Prueba rápida: una ejecución exitosa y una con error -----------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prueba rápida del motor")
    parser.add_argument("--proveedor", choices=PROVEEDORES, help="por defecto, el de config.toml")
    proveedor = parser.parse_args().proveedor

    print("== Ejecución 1: consulta válida ==")
    ok = procesar({"mensaje": "Hola, quería saber cuánto cuesta el sistema. Tengo un almacén "
                              "y hago unas 15 facturas por mes.",
                   "celular": "+59899000001"}, proveedor)
    print(json.dumps(ok, ensure_ascii=False, indent=2))

    print("\n== Ejecución 2: entrada inválida (no gasta tokens) ==")
    error = procesar({"mensaje": "??", "celular": "099000001"}, proveedor)
    print(json.dumps(error, ensure_ascii=False, indent=2))
