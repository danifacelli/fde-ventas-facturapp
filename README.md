# fde-ventas-facturapp

Agente de ventas por WhatsApp para FacturApp, el sistema de facturación de FATE Sistemas.
Es mi proyecto del curso Forward Deployed Engineer de Coderhouse y crece en cada preentrega.

Hoy las consultas de venta las contesta soporte, entre un caso y otro.
La respuesta puede demorar horas y no queda anotado a quién se le pasó precio.
El agente contesta en el momento y deja la ficha de cada interesado.

## Estado: Preentrega 2 (etiqueta `pe2`)

Está el motor base: recibe un mensaje, se lo pasa a un modelo de lenguaje y devuelve una
respuesta ordenada y validada, con lo que costó y lo que tardó.
Todavía no conoce los precios (llegan con los documentos en la PE3) ni escribe en ningún
sistema (PE4).

## Cómo correrlo

Necesitás Python 3.11 o más nuevo y la clave de un proveedor.
Con Groq o con Google alcanza el plan gratuito.

```bash
git clone https://github.com/danifacelli/fde-ventas-facturapp.git
cd fde-ventas-facturapp
git checkout pe2
cp .env.example .env        # completá la clave del proveedor que uses
```

Con uv:

```bash
uv sync
uv run pytest                          # 39 pruebas, no necesitan clave
uv run python src/demo_reintento.py    # el reintento, con un modelo simulado
uv run python src/motor.py             # una consulta válida y una inválida
uv run python src/medir.py             # las 5 consultas y la tabla de medición
```

Con pip:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python src/motor.py
python src/medir.py
```

El proveedor se elige en `config.toml` o al correr: `--proveedor openai`, `anthropic`,
`google` o `groq`.

## Estructura

```
config.toml              proveedor, modelos, precios por token, meta del KPI y franjas de planes
prompts/sistema_v1.txt   el prompt, fuera del código
src/contratos.py         Entrada y Salida (Pydantic) con las reglas del negocio
src/motor.py             valida, llama al modelo, reintenta una vez, mide y registra
src/proveedores.py       un adaptador por proveedor; el motor no sabe cuál usa
src/medir.py             las 5 consultas y la tabla de medición
src/demo_reintento.py    el manejo de errores, sin clave
src/modelo_simulado.py   modelo falso para las pruebas
tests/test_motor.py      pruebas sin red
resultados/              tablas de medición y log de llamadas
```

## Contrato de datos

Sale de la primera historia de usuario de la PE1: *como integrante de soporte, quiero que el
agente conteste las consultas de precio y deje anotado a cada interesado*.

**Entrada**

| Campo | Regla |
|---|---|
| `mensaje` | de 3 a 1000 caracteres, con texto legible |
| `celular` | con código de país: `+` y de 10 a 15 dígitos |

**Salida**

| Campo | Regla |
|---|---|
| `intencion` | una de: `precio`, `que_incluye`, `modulo`, `tecnica`, `hablar_con_persona`, `otra` |
| `prospecto.empresa`, `prospecto.rubro` | texto corto o `null` |
| `prospecto.rut` | 12 dígitos o `null` |
| `prospecto.comprobantes_mes` | entero de 1 a 100.000 o `null` |
| `prospecto.es_empresa_nueva` | sí, no o `null` |
| `respuesta_sugerida` | de 20 a 600 caracteres, sin montos ni porcentajes |
| `requiere_humano` | obligatorio en `true` si la intención es `tecnica` o `hablar_con_persona`, si la respuesta habla de descuentos o si la confianza es menor a 0,6 |
| `confianza` | de 0 a 1 |
| `plan_sugerido` | lo calcula el código con `comprobantes_mes` |
| `datos_faltantes` | lo calcula el código; incluye el RUT si el dígito verificador no cierra |

Si el modelo agrega un campo que no está en el contrato, la salida es inválida.

## Qué hace el modelo y qué hace el código

El modelo entiende el mensaje, extrae los datos y redacta.
Todo lo que se puede calcular lo calcula el código: el plan según los comprobantes, qué datos
faltan pedir y si el RUT es válido.
Así un error del modelo no termina en un plan mal asignado.

Si el mensaje no es sobre FacturApp, la respuesta también la pone el código, con un texto fijo
de `config.toml`. Lo agregué después de medir: un modelo clasificó bien una receta de cocina
como fuera de tema y la contestó igual.

El celular no se le manda al modelo. El log de llamadas guarda la medición, no el mensaje.

## Cuando algo falla

El motor siempre devuelve el mismo formato, con `ok`, `etapa` y la medición.

| Etapa | Qué pasó |
|---|---|
| `VALIDACION_ENTRADA` | el mensaje o el celular no cumplen el contrato; no se gastan tokens |
| `CONFIGURACION` | falta la clave o es inválida |
| `VALIDACION_SALIDA` | el modelo respondió mal dos veces; devuelve qué campo falló y por qué |
| `API_LIMITE`, `API_CONEXION`, `API_ERROR` | límite de uso, sin conexión u otro error del proveedor |

Si la respuesta del modelo no valida, el motor le muestra qué campos fallaron y reintenta
una sola vez.

## Medición

`src/medir.py` corre 5 consultas (dos típicas, un caso límite, una confusa y una fuera de
tema) y guarda la tabla en `resultados/medicion_<proveedor>.md`.
Los tokens salen del campo `usage` de cada respuesta y el costo se calcula con los precios
de `config.toml`.
La meta es el KPI técnico de la PE1: responder en 10 segundos o menos.

Las consultas están redactadas a partir de lo que contó soporte.
No llevan datos de clientes reales.

Resultado del 15/12/2026, con precios de lista de cada proveedor:

| Proveedor | Modelo | Validadas | Tokens promedio (entrada / salida) | Costo USD promedio | Latencia ms promedio | Latencia ms más alta |
|---|---|---|---|---|---|---|
| OpenAI (el elegido) | gpt-6-luna | 5 de 5 | 1352 / 330 | 0.000300 | 2836 | 3747 |
| Anthropic | claude-haiku-5-5 | 5 de 5 | 2067 / 556 | 0.000485 | 2938 | 4201 |

Las dos cumplen la meta de 10 segundos. El detalle, con la respuesta de cada consulta, está en
`resultados/medicion_openai.md` y `resultados/medicion_anthropic.md`.
