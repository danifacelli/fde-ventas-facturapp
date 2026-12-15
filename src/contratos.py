"""Contrato de datos del agente de ventas de FacturApp: qué entra al motor y qué sale.

Historia de usuario (PE1):
    Como integrante de soporte, quiero que el agente conteste las consultas de precio
    y deje anotado a cada interesado, para no cortar el caso que estoy atendiendo y
    saber a quién se le pasó precio y cuándo.

Reparto del trabajo: el modelo entiende el mensaje y extrae los datos.
Lo que se puede calcular (plan, datos que faltan, dígito del RUT) lo calcula el código.
"""

import re
from enum import Enum

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from configuracion import CONFIG

LIMITES_PLAN = CONFIG["planes"]["limites"]  # comprobantes por mes de cada franja
RESPUESTA_FUERA_DE_TEMA = CONFIG["respuestas"]["fuera_de_tema"]

# Un monto o un porcentaje en la respuesta: "$ 990", "USD 20", "10 %", "500 pesos".
PATRON_MONTO = re.compile(r"\$|\d\s*%|\b(usd|uyu|pesos|d[oó]lares)\b", re.IGNORECASE)
PATRON_DESCUENTO = re.compile(r"descuent|promoci|bonific", re.IGNORECASE)


def rut_verificado(rut: str) -> bool:
    """RUT uruguayo: 12 dígitos y el último es el verificador (módulo 11)."""
    if not re.fullmatch(r"\d{12}", rut):
        return False
    pesos = (4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    resto = sum(int(digito) * peso for digito, peso in zip(rut, pesos)) % 11
    verificador = 0 if resto == 0 else 11 - resto  # si da 10, el RUT no existe
    return verificador == int(rut[-1])


def plan_para(comprobantes_mes: int) -> str:
    """La franja más chica que cubre esa cantidad de comprobantes."""
    for limite in LIMITES_PLAN:
        if comprobantes_mes <= limite:
            return f"hasta_{limite}"
    return "ilimitado"


class Entrada(BaseModel):
    """Lo que llega de WhatsApp."""

    model_config = ConfigDict(str_strip_whitespace=True)

    # Regla 1 (largo): no pagamos tokens por mensajes vacíos ni por textos enormes.
    mensaje: str = Field(min_length=3, max_length=1000,
                         description="Mensaje del interesado, tal como lo escribió")
    # Regla 2 (formato): el número viene de WhatsApp con código de país, ej. +59899000001.
    # Sirve para reconocer al que vuelve a escribir. No se le manda al modelo.
    celular: str = Field(pattern=r"^\+\d{10,15}$",
                         description="Número de WhatsApp con código de país")

    @field_validator("mensaje")
    @classmethod
    def con_texto_legible(cls, valor: str) -> str:
        if not any(caracter.isalpha() for caracter in valor):
            raise ValueError("el mensaje tiene que incluir texto, no solo números o símbolos")
        return valor


class Intencion(str, Enum):
    """Regla 3 (valores permitidos): el modelo no puede inventar intenciones."""

    precio = "precio"
    que_incluye = "que_incluye"
    modulo = "modulo"
    tecnica = "tecnica"
    hablar_con_persona = "hablar_con_persona"
    otra = "otra"


class Prospecto(BaseModel):
    """La ficha del interesado. Lo que no dijo queda en null: no se adivina."""

    model_config = ConfigDict(extra="forbid")

    empresa: str | None = Field(default=None, min_length=2, max_length=120)
    # Regla 4 (formato): 12 dígitos, sin puntos ni espacios.
    rut: str | None = Field(default=None, pattern=r"^\d{12}$")
    rubro: str | None = Field(default=None, min_length=2, max_length=80)
    # Regla 5 (rango): cantidad de comprobantes que emite por mes.
    comprobantes_mes: int | None = Field(default=None, ge=1, le=100_000)
    es_empresa_nueva: bool | None = None


class Salida(BaseModel):
    """Lo que el motor le devuelve al agente (y, por ahora, a soporte)."""

    # extra="forbid": si el modelo agrega campos que no pedimos, la salida es inválida.
    model_config = ConfigDict(extra="forbid")

    intencion: Intencion = Field(description="Qué pide el mensaje")
    prospecto: Prospecto = Field(description="Datos de la empresa que la persona escribió")
    respuesta_sugerida: str = Field(min_length=20, max_length=600,
                                    description="Respuesta breve y amable, sin precios")
    requiere_humano: bool = Field(description="True si lo tiene que ver alguien de FATE")
    # Regla 6 (rango): la confianza va de 0 a 1.
    confianza: float = Field(ge=0, le=1, description="Qué tan seguro está el modelo, de 0 a 1")

    # Regla 7 (riesgo 1 de la PE1): el modelo no pasa precios. Salen de la lista del portal.
    @field_validator("respuesta_sugerida")
    @classmethod
    def sin_montos(cls, valor: str) -> str:
        if PATRON_MONTO.search(valor):
            raise ValueError("no puede incluir montos ni porcentajes: el precio sale de la lista")
        return valor

    # Regla 8 (reglas de negocio que cruzan campos): qué pasa siempre por una persona.
    @model_validator(mode="after")
    def revisar_derivacion(self) -> "Salida":
        if not self.requiere_humano:
            if self.intencion in (Intencion.tecnica, Intencion.hablar_con_persona):
                raise ValueError(f"si la intencion es '{self.intencion.value}', "
                                 "requiere_humano debe ser true")
            if PATRON_DESCUENTO.search(self.respuesta_sugerida):
                raise ValueError("si la respuesta habla de descuentos, "
                                 "requiere_humano debe ser true")
            if self.confianza < 0.6:
                raise ValueError("si la confianza es menor a 0.6, requiere_humano debe ser true")
        # Fuera de tema: la respuesta la pone el código. Midiendo, un modelo clasificó bien
        # una receta de cocina como "otra" y la contestó igual.
        if self.intencion == Intencion.otra:
            self.respuesta_sugerida = RESPUESTA_FUERA_DE_TEMA
        return self

    # --- Lo que calcula el código, no el modelo ---------------------------------
    @computed_field
    @property
    def plan_sugerido(self) -> str | None:
        cantidad = self.prospecto.comprobantes_mes
        return plan_para(cantidad) if cantidad else None

    @computed_field
    @property
    def datos_faltantes(self) -> list[str]:
        p = self.prospecto
        faltan = [campo for campo in ("empresa", "rubro", "comprobantes_mes")
                  if getattr(p, campo) is None]
        if p.rut is None or not rut_verificado(p.rut):  # un RUT mal tipeado se vuelve a pedir
            faltan.append("rut")
        return faltan
