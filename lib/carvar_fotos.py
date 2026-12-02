#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Carving de imágenes en el volcado de memoria (SOLO LECTURA de la copia).

Valida estructura real antes de guardar:
  JPEG  : firma FFD8FF + marcador SOI válido + cierre FFD9 (EOI)
  PNG   : firma 89504E47... + cierre IEND
  GIF   : GIF87a/GIF89a + trailer 0x3B (heurístico)
  WebP  : RIFF + tamaño en cabecera
  BMP   : 'BM' + tamaño de fichero + cabecera DIB coherente
  HEIC/AVIF: ftabx + recorrido de cajas ISO-BMFF

Clasifica cada hallazgo como completo/parcial, deduplica por sha1 y
traduce el offset a dirección física usando mapa.json.
"""
import argparse
import csv
import hashlib
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from comun import Volcado, find_offsets, find_marker, cajas_fin  # noqa: E402

KDBX = bytes([0x03, 0xD9, 0xA2, 0x9A, 0x67, 0xFB, 0x4B, 0xB5])
JPEG_MARCADORES = set(range(0xC0, 0xD0)) | {0xC4, 0xC8, 0xCC, 0xDB, 0xDD,
                                            0xDE, 0xDF, 0xFE} | set(range(0xE0, 0xF0))
MAX = 64 << 20   # 64 MiB máx. por foto


def log(*a):
    print(*a, flush=True)


# ------------------------------------------------------------- validadores
def extraer_jpeg(dump, off):
    head = dump.read(off, 4)
    if len(head) < 4 or head[3] not in JPEG_MARCADORES:
        return None
    fin = find_marker(dump, off + 4, off + MAX, b"\xff\xd9")
    if fin is None:
        return None
    return dump.read(off, fin + 2 - off), "completo"


def extraer_png(dump, off):
    fin = find_marker(dump, off + 8, off + MAX,
                      b"IEND\xae\x42\x60\x82")
    if fin is None:
        return None
    return dump.read(off, fin + 8 - off), "completo"


def extraer_gif(dump, off):
    fin = find_marker(dump, off + 6, min(off + (16 << 20), off + MAX),
                      b"\x3b")
    if fin is None:
        return None
    return dump.read(off, fin + 1 - off), "completo (heurístico)"


def extraer_webp(dump, off):
    head = dump.read(off, 16)
    if len(head) < 16 or head[8:12] != b"WEBP":
        return None
    sz = struct.unpack_from("<I", head, 4)[0]
    total = sz + 8
    if total < 16 or total > MAX:
        return None
    data = dump.read(off, total)
    if len(data) < total:
        return data, "parcial (cortado por fin de volcado)"
    return data, "completo"


def extraer_bmp(dump, off):
    head = dump.read(off, 32)
    if len(head) < 32:
        return None
    sz = struct.unpack_from("<I", head, 2)[0]
    dib = struct.unpack_from("<I", head, 14)[0]
    if dib not in (12, 40, 52, 56, 64, 108, 124):
        return None
    if not (1024 <= sz <= MAX):
        return None
    data = dump.read(off, sz)
    if len(data) < sz:
        return data, "parcial (cortado por fin de volcado)"
    return data, "completo"


def extraer_heic(dump, off):
    head = dump.read(off, 16)
    if len(head) < 16 or head[4:8] != b"ftyp":
        return None
    fin = cajas_fin(dump, off)
    if fin is None:
        data = dump.read(off, min(MAX, dump.size - off))
        return data, "parcial (cajas incompletas)"
    data = dump.read(off, min(fin - off, MAX))
    if fin - off > MAX:
        return data, "parcial (>64MiB)"
    return data, "completo (cajas)"


FORMATOS = [
    ("jpeg", b"\xff\xd8\xff", extraer_jpeg, "jpg"),
    ("png", b"\x89PNG\r\n\x1a\n", extraer_png, "png"),
    ("gif", b"GIF87a", extraer_gif, "gif"),
    ("gif", b"GIF89a", extraer_gif, "gif"),
    ("webp", b"RIFF", extraer_webp, "webp"),
    ("bmp", b"BM", extraer_bmp, "bmp"),
    ("heic", b"\x00\x00\x00\x18ftyp", extraer_heic, "heic"),
    ("heic", b"\x00\x00\x00\x1cftyp", extraer_heic, "heic"),
    ("heic", b"\x00\x00\x00\x20ftyp", extraer_heic, "heic"),
    ("avif", b"\x00\x00\x00\x1cftypavif", extraer_heic, "avif"),
    ("avif", b"\x00\x00\x00\x20ftypavif", extraer_heic, "avif"),
]


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description="Carving de fotos (solo lectura)")
    ap.add_argument("--volcado", required=True, help="dir con mapa.json")
    ap.add_argument("--out", default=None, help="dir de salida de fotos")
    ap.add_argument("--min-bytes", type=int, default=2048)
    args = ap.parse_args()

    outdir = args.out or os.path.join(args.volcado, "fotos")
    os.makedirs(outdir, exist_ok=True)

    dump = Volcado(args.volcado)
    log(f"=== Carving de fotos {time.strftime('%F %T')} ===")
    log(f"  volcado: {dump.size / 2**30:.2f} GiB en {len(dump.partes)} "
        f"parte(s), {len(dump._rangos)} rango(s)")

    csv_path = os.path.join(outdir, "fotos.csv")
    nuevas = 0
    parciales = 0
    vistos = set()
    cont = 0
    t0 = time.time()

    with open(csv_path, "w", newline="") as cf:
        w = csv.writer(cf)
        w.writerow(["archivo", "formato", "bytes", "estado", "offset_dump",
                    "phys", "sha1"])

        for (fmt, sig, extractor, ext) in FORMATOS:
            ult_fin = -1
            for off in find_offsets(dump, sig):
                if off < ult_fin:          # dentro de la foto anterior
                    continue
                try:
                    res = extractor(dump, off)
                except Exception:
                    continue
                if not res:
                    continue
                data, estado = res
                if len(data) < args.min_bytes:
                    continue
                sha1 = hashlib.sha1(data).hexdigest()
                if sha1 in vistos:
                    continue
                vistos.add(sha1)
                cont += 1
                nombre = f"{fmt}_{cont:05d}.{ext}"
                with open(os.path.join(outdir, nombre), "wb") as f:
                    f.write(data)           # única escritura: en salida
                if estado.startswith("completo"):
                    nuevas += 1
                else:
                    parciales += 1
                    ult_fin = off + len(data)
                phys = dump.phys(off)
                w.writerow([nombre, fmt, len(data), estado, off,
                            hex(phys) if phys is not None else "", sha1])
                if cont % 100 == 0:
                    log(f"  ... {cont} fotos "
                        f"({(time.time() - t0):.0f} s)")

    dump.close()
    log(f"=== Fin: {nuevas} completas, {parciales} parciales, "
        f"{len(vistos)} únicas (duplicados omitidos) ===")
    log(f"  salida: {outdir}")
    log(f"  índice: {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
