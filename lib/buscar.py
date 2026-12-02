#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Búsqueda de cadenas en el volcado de memoria (SOLO LECTURA de la copia).

Busca texto literal o regex (UTF-8 y Latin-1) en todo el volcado y reporta
la dirección física donde se encontró cada coincidencia.

Ejemplos:
  python3 buscar.py --volcado DIR --texto 'mi@correo.com'
  python3 buscar.py --volcado DIR --regex '[A-Za-z0-9+/]{40,}={0,2}'
  python3 buscar.py --volcado DIR --regex '-----BEGIN' --contexto 128
"""
import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from comun import Volcado  # noqa: E402


def log(*a):
    print(*a, flush=True)


def main():
    ap = argparse.ArgumentParser(description="Buscar cadenas en el volcado")
    ap.add_argument("--volcado", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--texto", help="cadena literal (case-insensitive)")
    g.add_argument("--regex", help="expresión regular Python")
    ap.add_argument("--max", type=int, default=200,
                    help="máximo de coincidencias a mostrar (200)")
    ap.add_argument("--contexto", type=int, default=0,
                    help="bytes de contexto a mostrar alrededor (0=ninguno)")
    ap.add_argument("--out", default=None, help="fichero de salida")
    args = ap.parse_args()

    dump = Volcado(args.volcado)
    if args.texto:
        pat = re.compile(re.escape(args.texto).encode("utf-8"), re.I)
        etiqueta = f"texto {args.texto!r}"
    else:
        try:
            pat = re.compile(args.regex.encode("utf-8"), re.I | re.S)
        except re.error as e:
            log(f"ERROR: regex inválida: {e}")
            return 1
        etiqueta = f"regex {args.regex!r}"

    log(f"=== Búsqueda: {etiqueta} ===")
    log(f"  volcado: {dump.size / 2**30:.2f} GiB")
    t0 = time.time()

    # lectura por tramos con solape para no partir coincidencias
    CH = 8 << 20
    ov = 4096
    pos = 0
    n = 0
    lineas = []
    while pos < dump.size:
        data = dump.read(pos, CH + ov)
        if not data:
            break
        for m in pat.finditer(data):
            off = pos + m.start()
            if off < pos and pos > 0:
                continue          # coincidencia del solape ya contada
            n += 1
            if n > args.max:
                break
            phys = dump.phys(off)
            ctx = b""
            if args.contexto:
                a = max(0, m.start() - args.contexto)
                b = min(len(data), m.end() + args.contexto)
                ctx = data[a:b]
            linea = (f"[{n}] off={off} "
                     f"phys={hex(phys) if phys is not None else 'swap/?'} "
                     f"len={m.end() - m.start()}")
            if ctx:
                safe = bytes(c if 32 <= c < 127 else 46 for c in ctx)
                linea += f"\n     ctx: {safe.decode('ascii')}"
            else:
                safe = bytes(c if 32 <= c < 127 else 46
                             for c in data[m.start():m.end()])
                linea += f"  {safe.decode('ascii')}"
            lineas.append(linea)
            if n % 20 == 0:
                log(f"  ... {n} coincidencias ({time.time() - t0:.0f} s)")
            if n >= args.max:
                break
        if n >= args.max:
            log("  (límite alcanzado; use --max para ampliar)")
            break
        pos += CH
    dump.close()

    out = args.out or os.path.join(args.volcado, "busquedas.txt")
    with open(out, "a", encoding="utf-8") as f:
        f.write(f"\n### {etiqueta} — {time.strftime('%F %T')}\n")
        f.write("\n".join(lineas) if lineas else "(sin coincidencias)")
        f.write("\n")

    log(f"=== Fin: {n} coincidencia(s) en {time.time() - t0:.1f} s ===")
    log(f"  resultado añadido a: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
