Proveedor: openai · modelo: gpt-6-luna · plan: pago

| # | Consulta | ¿Validó? | Intención y plan, o error | Tokens (entrada / salida) | Costo USD | Latencia ms | Intentos |
|---|---|---|---|---|---|---|---|
| 1 | Caso típico | Sí | precio, hasta_20 | 1352 / 262 | 0.000266 | 2485 | 1 |
| 2 | Caso típico | Sí | que_incluye | 1351 / 266 | 0.000268 | 2737 | 1 |
| 3 | Caso límite | Sí | modulo, a una persona | 1355 / 333 | 0.000302 | 2616 | 1 |
| 4 | Confusa | Sí | tecnica, a una persona | 1358 / 472 | 0.000372 | 3747 | 1 |
| 5 | Fuera de tema | Sí | otra | 1344 / 316 | 0.000292 | 2594 | 1 |
| | **Promedio** | | | 1352 / 330 | 0.000300 | 2836 | |

Respuestas sugeridas:
1. ¡Hola! Ya te paso la información del precio. ¿Me compartís el nombre de la empresa y el RUT?
2. FacturApp se puede usar desde el celular y desde la computadora. Para contarte qué incluye, ¿me decís el nombre de tu empresa y a qué rubro se dedica?
3. Sobre el módulo de reparto, alguien del equipo te confirma si corresponde algún descuento por ser cliente. ¿Me pasás el nombre de la empresa y el RUT?
4. Sobre las boletas para DGI, alguien del equipo te confirma si FacturApp sirve para lo que necesitás. ¿Cómo se llama tu empresa y a qué rubro se dedica?
5. ¡Hola! Por este número atendemos consultas de FacturApp, el sistema de facturación de FATE Sistemas. ¿En qué te puedo ayudar con el sistema?

- Consultas validadas: 5 de 5
- Latencia más alta: 3747 ms. Meta de la PE1: 10000 ms → cumple
- Costo promedio por consulta: 0.000300 USD. La PE1 no fijó meta de costo: queda como línea de base.
