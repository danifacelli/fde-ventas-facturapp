"""Responder con fuentes (Preentrega 3): el motor de la PE2 más los documentos de la empresa.

    uv run python src/responder.py "¿El reparto funciona sin internet?"
    uv run python src/responder.py "¿Qué descuento hay por pago anual?" --celular +59899000002

Recibe la misma Entrada de la PE2 (mensaje y celular) y devuelve la misma Salida, ahora con
la lista de fuentes. El celular define el rol, y el rol define qué documentos se pueden leer.
"""

import argparse
import json

from motor import procesar
from proveedores import PROVEEDORES
from recuperacion import buscar, rol_de


def responder(datos: dict, proveedor: str | None = None, llamar=None, k: int | None = None,
              col=None, embedder=None) -> dict:
    """llamar, col y embedder son para las pruebas: modelo simulado y base en una carpeta temporal."""

    def recuperar(entrada):
        fragmentos = buscar(entrada.mensaje, entrada.celular, k, col=col, embedder=embedder)
        return rol_de(entrada.celular), fragmentos

    return procesar(datos, proveedor, llamar, recuperar=recuperar)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Una consulta contra los documentos")
    parser.add_argument("mensaje")
    parser.add_argument("--celular", default="+59899000001")
    parser.add_argument("--proveedor", choices=PROVEEDORES)
    args = parser.parse_args()
    resultado = responder({"mensaje": args.mensaje, "celular": args.celular}, args.proveedor)
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
