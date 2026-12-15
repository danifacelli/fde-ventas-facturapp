"""Pruebas sin API key: corren con  uv run pytest"""

import json

import pytest
from pydantic import ValidationError

import motor
from contratos import Entrada, Salida, plan_para, rut_verificado
from modelo_simulado import ModeloSimulado
from motor import procesar
from proveedores import PROVEEDORES, datos_proveedor

RUT_BUENO = "219999990016"  # el dígito verificador coincide
BIEN = json.dumps({
    "intencion": "precio",
    "prospecto": {"rubro": "almacén", "comprobantes_mes": 15},
    "respuesta_sugerida": "¡Hola! Te paso el precio en un momento. ¿Me decís el nombre "
                          "de la empresa y el RUT?",
    "requiere_humano": False,
    "confianza": 0.9,
})
MAL = json.dumps({
    "intencion": "venta",
    "prospecto": {"comprobantes_mes": 15},
    "respuesta_sugerida": "El plan te sale $ 990 por mes y te hago 20% de descuento.",
    "requiere_humano": False,
    "confianza": 1.4,
})
CONSULTA = {"mensaje": "Hola, ¿cuánto cuesta? Hago 15 facturas por mes.",
            "celular": "+59899000001"}


def salida(**cambios) -> dict:
    return {**json.loads(BIEN), **cambios}


# --- Contrato: entrada ---------------------------------------------------------
def test_entrada_rechaza_celular_sin_codigo_de_pais():
    with pytest.raises(ValidationError):
        Entrada(mensaje="¿Cuánto cuesta el sistema?", celular="099000001")


@pytest.mark.parametrize("mensaje", ["ok", "   ", "???!!", "12345"])
def test_entrada_rechaza_mensajes_sin_contenido(mensaje):
    with pytest.raises(ValidationError):
        Entrada(mensaje=mensaje, celular="+59899000001")


def test_entrada_acepta_un_saludo():
    assert Entrada(mensaje="  Hola  ", celular="+59899000001").mensaje == "Hola"


# --- Contrato: salida ----------------------------------------------------------
def test_salida_marca_cada_campo_que_falla():
    with pytest.raises(ValidationError) as info:
        Salida.model_validate_json(MAL)
    campos = {e["loc"][0] for e in info.value.errors()}
    assert {"intencion", "respuesta_sugerida", "confianza"} <= campos


@pytest.mark.parametrize("texto", [
    "El plan básico cuesta $ 990 por mes, ¿te sirve?",
    "Te queda en 25 USD mensuales con todo incluido.",
    "Por pago anual tenés un 10 % menos en el total.",
])
def test_la_respuesta_no_puede_llevar_montos(texto):
    with pytest.raises(ValidationError):
        Salida(**salida(respuesta_sugerida=texto))


def test_hablar_de_descuentos_exige_una_persona():
    texto = "Lo del descuento te lo confirma alguien del equipo en un rato."
    with pytest.raises(ValidationError):
        Salida(**salida(respuesta_sugerida=texto, requiere_humano=False))
    assert Salida(**salida(respuesta_sugerida=texto, requiere_humano=True)).requiere_humano


@pytest.mark.parametrize("intencion", ["tecnica", "hablar_con_persona"])
def test_lo_tecnico_y_el_pedido_de_hablar_van_a_una_persona(intencion):
    with pytest.raises(ValidationError):
        Salida(**salida(intencion=intencion, requiere_humano=False))


def test_poca_confianza_exige_una_persona():
    with pytest.raises(ValidationError):
        Salida(**salida(confianza=0.4, requiere_humano=False))


def test_salida_rechaza_campos_inventados():
    with pytest.raises(ValidationError):
        Salida(**salida(precio_mensual=990))
    with pytest.raises(ValidationError):  # el plan lo calcula el código, no el modelo
        Salida(**salida(plan_sugerido="ilimitado"))


def test_rut_tiene_que_tener_12_digitos():
    with pytest.raises(ValidationError):
        Salida(**salida(prospecto={"rut": "21.999.999.0010"}))


def test_fuera_de_tema_no_usa_el_texto_del_modelo():
    receta = "¡Sí! Mezclá 500 g de harina con sal, grasa y agua tibia, y freí las tortas."
    s = Salida(**salida(intencion="otra", respuesta_sugerida=receta))
    assert "harina" not in s.respuesta_sugerida and "FacturApp" in s.respuesta_sugerida


# --- Lo que calcula el código ----------------------------------------------------
@pytest.mark.parametrize("cantidad, plan", [
    (1, "hasta_5"), (5, "hasta_5"), (6, "hasta_10"), (10, "hasta_10"),
    (11, "hasta_20"), (20, "hasta_20"), (21, "ilimitado"), (5000, "ilimitado"),
])
def test_plan_segun_comprobantes(cantidad, plan):
    assert plan_para(cantidad) == plan


def test_el_plan_y_los_datos_faltantes_salen_del_prospecto():
    s = Salida.model_validate_json(BIEN)
    assert s.plan_sugerido == "hasta_20"
    assert s.datos_faltantes == ["empresa", "rut"]
    sin_cantidad = Salida(**salida(prospecto={"empresa": "Almacén Sur"}))
    assert sin_cantidad.plan_sugerido is None
    assert sin_cantidad.datos_faltantes == ["rubro", "comprobantes_mes", "rut"]


def test_rut_digito_verificador():
    assert rut_verificado(RUT_BUENO)
    assert not rut_verificado("219999990017")  # último dígito cambiado
    assert not rut_verificado("2199999900")    # corto


def test_rut_mal_tipeado_se_vuelve_a_pedir():
    s = Salida(**salida(prospecto={"empresa": "Almacén Sur", "rubro": "almacén",
                                   "comprobantes_mes": 15, "rut": "219999990017"}))
    assert s.datos_faltantes == ["rut"]
    s = Salida(**salida(prospecto={"empresa": "Almacén Sur", "rubro": "almacén",
                                   "comprobantes_mes": 15, "rut": RUT_BUENO}))
    assert s.datos_faltantes == []


# --- Motor ---------------------------------------------------------------------
@pytest.mark.parametrize("proveedor", PROVEEDORES)
def test_ok_en_el_primer_intento_con_cada_proveedor(proveedor):
    r = procesar(CONSULTA, proveedor, llamar=ModeloSimulado([BIEN]))
    assert r["ok"] and r["intentos"] == 1 and r["proveedor"] == proveedor
    assert r["modelo"] == datos_proveedor(proveedor)["modelo"]
    assert r["costo_usd"] > 0
    assert r["salida"]["plan_sugerido"] == "hasta_20"


def test_reintenta_una_vez_y_se_corrige():
    modelo = ModeloSimulado([MAL, BIEN])
    r = procesar(CONSULTA, "groq", llamar=modelo)
    assert r["ok"] and r["intentos"] == 2 and modelo.llamadas == 2
    assert r["tokens_entrada"] == 1800  # suma los tokens de los dos intentos


def test_si_falla_dos_veces_devuelve_error_estructurado():
    r = procesar(CONSULTA, "groq", llamar=ModeloSimulado([MAL, MAL]))
    assert not r["ok"] and r["etapa"] == "VALIDACION_SALIDA"
    assert {"intencion", "respuesta_sugerida", "confianza"} <= {e["campo"] for e in r["errores"]}


def test_acepta_json_envuelto_en_bloque_de_codigo():
    r = procesar(CONSULTA, "anthropic", llamar=ModeloSimulado(["```json\n" + BIEN + "\n```"]))
    assert r["ok"]


def test_entrada_invalida_no_llama_al_modelo():
    modelo = ModeloSimulado([BIEN])
    r = procesar({"mensaje": "??", "celular": "099000001"}, "groq", llamar=modelo)
    assert not r["ok"] and r["etapa"] == "VALIDACION_ENTRADA" and modelo.llamadas == 0
    assert {e["campo"] for e in r["errores"]} == {"mensaje", "celular"}


def test_el_celular_no_se_le_manda_al_modelo():
    visto = {}

    def espia(sistema, mensajes, proveedor):
        visto["mensajes"] = json.dumps(mensajes)
        return BIEN, 900, 120

    procesar(CONSULTA, "groq", llamar=espia)
    assert "59899000001" not in visto["mensajes"]
    assert "cuesta" in visto["mensajes"]


def test_error_de_api_se_devuelve_clasificado():
    class RateLimitError(Exception):
        status_code = 429

    def sin_cupo(sistema, mensajes, proveedor):
        raise RateLimitError("too many requests")

    r = procesar(CONSULTA, "groq", llamar=sin_cupo)
    assert not r["ok"] and r["etapa"] == "API_LIMITE" and r["errores"][0]["campo"] == "api"


def test_sin_clave_avisa_cual_falta(monkeypatch, tmp_path):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(motor, "LOG_LLAMADAS", tmp_path / "llamadas.jsonl")
    r = procesar(CONSULTA, "groq")
    assert not r["ok"] and r["etapa"] == "CONFIGURACION"
    assert r["errores"][0]["campo"] == "GROQ_API_KEY"
    linea = json.loads((tmp_path / "llamadas.jsonl").read_text())
    assert "salida" not in linea and "mensaje" not in linea  # el log no guarda el texto
