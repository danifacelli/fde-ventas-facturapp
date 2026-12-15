"""Muestra el manejo de errores sin API key, con un modelo simulado.

Correlo con:  uv run python src/demo_reintento.py

Caso A: el modelo responde mal, el motor registra el campo, reintenta y se corrige.
Caso B: el modelo responde mal dos veces y el motor devuelve un error estructurado.
"""

import json

from modelo_simulado import ModeloSimulado
from motor import procesar

# Tres errores a propósito: intención inventada, un precio con descuento y confianza fuera de rango.
MAL = ('{"intencion": "venta", "prospecto": {"comprobantes_mes": 15}, '
       '"respuesta_sugerida": "El plan te sale $ 990 por mes y te hago 20% de descuento.", '
       '"requiere_humano": false, "confianza": 1.4}')
BIEN = ('{"intencion": "precio", "prospecto": {"rubro": "almacén", "comprobantes_mes": 15}, '
        '"respuesta_sugerida": "¡Hola! Te paso el precio en un momento. ¿Me decís el nombre '
        'de la empresa y el RUT?", "requiere_humano": false, "confianza": 0.9}')
CONSULTA = {"mensaje": "Hola, ¿cuánto cuesta? Tengo un almacén y hago 15 facturas por mes.",
            "celular": "+59899000001"}

print("== Caso A: falla el primer intento y el reintento lo corrige ==")
print(json.dumps(procesar(CONSULTA, llamar=ModeloSimulado([MAL, BIEN])),
                 ensure_ascii=False, indent=2))

print("\n== Caso B: falla dos veces y devuelve un error estructurado ==")
print(json.dumps(procesar(CONSULTA, llamar=ModeloSimulado([MAL, MAL])),
                 ensure_ascii=False, indent=2))
