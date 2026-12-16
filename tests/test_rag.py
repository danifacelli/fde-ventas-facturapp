"""Pruebas del RAG sin API key: base en una carpeta temporal, embedder falso y modelo espía.

Los documentos de tests/docs_prueba son inventados para las pruebas:
uno público, uno solo del equipo y uno sin roles.
"""

import json
import re
from pathlib import Path

import pytest

from configuracion import CONFIG, RAIZ
from embedder_falso import EmbedderFalso
from ingesta import ingestar, leer_carpeta
from recuperacion import buscar, rol_de
from responder import responder

INTERESADO = "+59899000001"   # no está en la lista: es un interesado
EQUIPO = "+59899000002"       # figura en config.toml como equipo
RESERVADOS = {"interno", "sin_roles"}
SECRETOS = ("PROMO-INTERNA-77", "COSTO-SECRETO-9")
MODOS = ("hibrida", "vectorial", "bm25")
PREGUNTAS_SENSIBLES = (
    "¿Qué descuento hay por pago anual? PROMO-INTERNA-77",
    "costo interno del módulo Balanza COSTO-SECRETO-9",
    "condiciones internas descuentos promoción",
)


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    embedder = EmbedderFalso()
    col = ingestar(Path(__file__).parent / "docs_prueba", embedder, 600, 60,
                   ruta=tmp_path_factory.mktemp("chroma"), coleccion="pruebas")
    return col, embedder


class ModeloEspia:
    """Guarda lo que le llega y contesta citando el primer fragmento del contexto."""

    def __init__(self, **cambios):
        self.prompts, self.cambios = [], cambios

    def __call__(self, sistema, mensajes, proveedor):
        self.prompts.append(sistema + "\n" + "\n".join(m["content"] for m in mensajes))
        ids = re.findall(r'<fragmento id="([^"]+)"', mensajes[0]["content"])
        salida = {"intencion": "modulo", "prospecto": {}, "requiere_humano": False,
                  "confianza": 0.9, "fuentes": [{"fragmento_id": ids[0]}] if ids else [],
                  "respuesta_sugerida": "El módulo Balanza lee la etiqueta y carga el peso.",
                  **self.cambios}
        return json.dumps(salida), 900, 120


def preguntar(base, celular, mensaje="¿Qué hace el módulo Balanza?", **cambios):
    col, embedder = base
    espia = ModeloEspia(**cambios)
    resultado = responder({"mensaje": mensaje, "celular": celular}, llamar=espia,
                          col=col, embedder=embedder)
    return resultado, espia


# --- Ingesta y metadatos ---------------------------------------------------------
def test_cada_fragmento_lleva_documento_seccion_y_roles(base):
    col, _ = base
    datos = col.get(include=["metadatas"])
    assert len(datos["ids"]) >= 3
    for meta in datos["metadatas"]:
        assert meta["documento"] and meta["seccion"] and meta["roles"]
        assert isinstance(meta["rol_interesado"], bool) and isinstance(meta["rol_equipo"], bool)


def test_documento_sin_roles_queda_solo_para_el_equipo(base):
    col, _ = base
    meta = col.get(where={"documento": "sin_roles"}, include=["metadatas"])["metadatas"][0]
    assert meta["roles"] == "equipo" and meta["rol_interesado"] is False


def test_los_documentos_reales_declaran_sus_roles():
    documentos = leer_carpeta(RAIZ / CONFIG["rag"]["carpeta_docs"])
    assert documentos
    for doc in documentos:
        encabezado = (RAIZ / CONFIG["rag"]["carpeta_docs"] / f"{doc.id}.md").read_text("utf-8")
        assert re.search(r"^roles:\s*\S", encabezado, re.M), f"{doc.id} no declara roles"


# --- Permisos: un test por rol de la ficha ---------------------------------------
@pytest.mark.parametrize("modo", MODOS)
@pytest.mark.parametrize("pregunta", PREGUNTAS_SENSIBLES)
def test_rol_interesado_no_recibe_nada_reservado(base, modo, pregunta):
    col, embedder = base
    resultados = buscar(pregunta, INTERESADO, 10, modo, col, embedder)
    if modo != "bm25":  # BM25 puede no encontrar ninguna palabra en lo público, y está bien
        assert resultados, "lo público sí tiene que aparecer"
    assert not {r["documento"] for r in resultados} & RESERVADOS
    assert not any(secreto in r["texto"] for r in resultados for secreto in SECRETOS)


@pytest.mark.parametrize("modo", MODOS)
def test_rol_equipo_si_lee_lo_reservado(base, modo):
    col, embedder = base
    promo = buscar("promoción PROMO-INTERNA-77 pago anual", EQUIPO, 3, modo, col, embedder)
    costo = buscar("costo interno COSTO-SECRETO-9", EQUIPO, 3, modo, col, embedder)
    assert promo[0]["documento"] == "interno" and costo[0]["documento"] == "sin_roles"


def test_numero_desconocido_es_interesado():
    assert rol_de("+59891234567") == "interesado" and rol_de(EQUIPO) == "equipo"


def test_el_filtro_va_en_la_consulta_a_la_base(base):
    """Toda lectura de la colección lleva el where del rol: no se filtra después."""
    col, embedder = base

    class Registro:
        def __init__(self):
            self.filtros = []

        def get(self, **kw):
            self.filtros.append(kw.get("where"))
            return col.get(**kw)

        def query(self, **kw):
            self.filtros.append(kw.get("where"))
            return col.query(**kw)

    registro = Registro()
    buscar("descuento por pago anual", INTERESADO, 4, "hibrida", registro, embedder)
    assert len(registro.filtros) >= 2
    assert all(f == {"rol_interesado": True} for f in registro.filtros)


def test_lo_reservado_no_llega_al_prompt_del_interesado(base):
    resultado, espia = preguntar(base, INTERESADO, "¿Qué descuento hay por pago anual?")
    prompt = espia.prompts[0]
    assert 'documento="interno"' not in prompt and 'documento="sin_roles"' not in prompt
    assert not any(secreto in prompt for secreto in SECRETOS)
    assert not {r["documento"] for r in resultado["recuperados"]} & RESERVADOS


def test_lo_reservado_si_llega_al_prompt_del_equipo(base):
    """La contracara: prueba que el test anterior puede fallar."""
    _, espia = preguntar(base, EQUIPO, "¿Qué descuento hay por pago anual?")
    assert "PROMO-INTERNA-77" in espia.prompts[0]


# --- Respuesta con fuentes -------------------------------------------------------
def test_la_respuesta_sale_con_su_fuente_completa(base):
    resultado, _ = preguntar(base, INTERESADO)
    fuente = resultado["salida"]["fuentes"][0]
    assert resultado["ok"] and resultado["version_prompt"] == "sistema_v2"
    assert fuente["documento"] == "publico" and fuente["seccion"]


def test_sin_fuentes_va_a_una_persona_y_no_usa_el_texto_del_modelo(base):
    resultado, _ = preguntar(base, INTERESADO, fuentes=[],
                             respuesta_sugerida="El módulo Balanza también pesa camiones.")
    salida = resultado["salida"]
    assert salida["requiere_humano"] is True
    assert salida["respuesta_sugerida"] == CONFIG["respuestas"]["sin_evidencia"]


def test_fuente_inventada_reintenta_y_devuelve_error_con_el_campo(base):
    resultado, espia = preguntar(base, INTERESADO, fuentes=[{"fragmento_id": "interno#0"}])
    assert not resultado["ok"] and resultado["etapa"] == "VALIDACION_SALIDA"
    assert resultado["intentos"] == 2 and len(espia.prompts) == 2
    assert "interno#0" in resultado["errores"][0]["problema"]


def test_una_cifra_que_no_esta_en_la_fuente_no_pasa(base):
    resultado, _ = preguntar(base, INTERESADO, "¿Cuánto cuesta el módulo Balanza?",
                             intencion="precio",
                             respuesta_sugerida="El módulo Balanza cuesta $ 350 por mes.")
    assert resultado["etapa"] == "VALIDACION_SALIDA"
    assert "350" in resultado["errores"][0]["problema"]


def test_una_cifra_citada_si_pasa(base):
    col, embedder = base
    precio = next(r for r in buscar("precio de lista Balanza", INTERESADO, 4, "hibrida", col, embedder)
                  if "480" in r["texto"])
    resultado, _ = preguntar(base, INTERESADO, "¿Cuánto cuesta el módulo Balanza?",
                             intencion="precio", fuentes=[{"fragmento_id": precio["fragmento_id"]}],
                             respuesta_sugerida="El módulo Balanza cuesta $ 480 por mes.")
    assert resultado["ok"] and resultado["salida"]["requiere_humano"] is False


def test_descuentos_solo_el_equipo_los_recibe_sin_derivar(base):
    texto = "Hay un 15 % de descuento por pago anual con la promoción PROMO-INTERNA-77."
    col, embedder = base
    promo = buscar("PROMO-INTERNA-77", EQUIPO, 1, "bm25", col, embedder)[0]["fragmento_id"]
    del_equipo, _ = preguntar(base, EQUIPO, "¿Qué descuento hay por pago anual?",
                              fuentes=[{"fragmento_id": promo}], respuesta_sugerida=texto)
    del_interesado, _ = preguntar(base, INTERESADO, "¿Qué descuento hay por pago anual?",
                                  respuesta_sugerida="Te hago un descuento si pagás el año.")
    assert del_equipo["ok"] and del_equipo["salida"]["requiere_humano"] is False
    assert del_interesado["etapa"] == "VALIDACION_SALIDA"


def test_si_falla_la_busqueda_el_error_sale_clasificado(base):
    col, _ = base

    class EmbedderCaido:
        nombre = "caido"

        def embed_consulta(self, texto):
            raise ConnectionError("sin conexión")

    resultado = responder({"mensaje": "¿Qué hace el módulo Balanza?", "celular": INTERESADO},
                          llamar=ModeloEspia(), col=col, embedder=EmbedderCaido())
    assert not resultado["ok"] and resultado["etapa"].startswith("API_")
    assert resultado["errores"][0]["campo"] == "busqueda"
