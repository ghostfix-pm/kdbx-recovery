#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Carving de bases KeePass (.kdbx) en el volcado — SOLO LECTURA de la copia.

Carver genérico para volcados creados por este proyecto:

  firma (8)   = 03 D9 A2 9A 67 FB 4B B5
  KDBX4       = firma + ver(4) + TLVs [tipo1][len4][val] hasta tipo 0
                + SHA256(cabecera, 32) + HMAC-SHA256(32)
                + bloques [HMAC(32)][len(4)][datos] ... terminador len=0
  KDBX3       = firma + ver(4) + TLVs [tipo1][len2][val] hasta tipo 0
                + payload cifrado (el final no es visible sin clave/metadatos)

Valida la cabecera con SHA-256 real (descarta firmas falsas), camina el
stream de bloques hasta el terminador y clasifica:

  ESTRUCTURA COMPLETA → KDBX4 con terminador; todavía hay que abrirlo
  KDBX3 CANDIDATO     → cabecera plausible, longitud desconocida
  CABECERA OK    → cabecera válida pero stream cortado (¿página parcial?)
  FALSA          → la firma no corresponde a un KDBX válido

Solo guarda los que tienen cabecera válida, para no generar basura.
"""
import argparse
import csv
import hashlib
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from comun import Volcado, find_offsets  # noqa: E402

KDBX = bytes([0x03, 0xD9, 0xA2, 0x9A, 0x67, 0xFB, 0x4B, 0xB5])
MAX_STREAM = 128 << 20     # 128 MiB máx. por base (KDBX grandes son raros)


def log(*a):
    print(*a, flush=True)


# --------------------------------------------------------------- parsers
def _tlvs(head, pos, major):
    """Recorre TLVs KDBX 2/3 (len2) o KDBX4 (len4)."""
    ancho = 4 if major >= 4 else 2
    fmt = "<I" if ancho == 4 else "<H"
    campos = {}
    while pos + 1 + ancho <= len(head):
        t = head[pos]
        ln = struct.unpack_from(fmt, head, pos + 1)[0]
        ini = pos + 1 + ancho
        if ln > (1 << 20) or ini + ln > len(head):
            return None, campos
        campos.setdefault(t, []).append(head[ini:ini + ln])
        pos = ini + ln
        if t == 0:                      # EndOfHeader
            return pos, campos
    return None, campos


def _plausible(major, campos):
    req = {2, 3, 4, 7, 11} if major >= 4 else {2, 3, 4, 5, 6, 7, 8, 9, 10}
    return (req.issubset(campos) and len(campos[2][0]) == 16
            and len(campos[3][0]) == 4 and len(campos[4][0]) == 32)


def inspeccionar(dump, off):
    """Devuelve (estado, version) o None si no es KDBX real."""
    head = dump.read(off, 1 << 20)
    if len(head) < 44 or head[:8] != KDBX:
        return None
    minor, major = struct.unpack_from("<HH", head, 8)
    if major not in (3, 4) or minor > 9:
        return None

    fin, campos = _tlvs(head, 12, major)
    if fin is None:
        return "CABECERA PARCIAL", f"v{major}.{minor}"
    if not _plausible(major, campos):
        return "FALSA (campos implausibles)", f"v{major}.{minor}"

    if major < 4:
        return "KDBX3 CANDIDATO, LONGITUD DESCONOCIDA", f"v{major}.{minor}"

    # ---- validación criptográfica de la cabecera
    if hashlib.sha256(head[:fin]).digest() != head[fin:fin + 32]:
        return "FALSA (sha256 no coincide)", f"v{major}.{minor}"

    p = fin + 64                        # 32 hash + 32 HMAC
    hdr_estado = "CABECERA OK"

    # ---- caminar bloques hasta terminador
    # bloque = HMAC(32) + len(4) + datos  →  cabecera 36 B
    while True:
        blk = dump.read(off + p, 36)
        if len(blk) < 36:
            return (hdr_estado + " / STREAM CORTADO", f"v{major}.{minor}")
        blen = struct.unpack_from("<I", blk, 32)[0]
        if blen == 0:
            return ("KDBX4 ESTRUCTURA COMPLETA", f"v{major}.{minor}")
        if blen > (64 << 20):           # defensa ante longitud corrupta
            return (hdr_estado + " / STREAM CORRUPTO", f"v{major}.{minor}")
        p += 36 + blen
        if p > MAX_STREAM:
            return (hdr_estado + " / STREAM >128MiB", f"v{major}.{minor}")


def extraer(dump, off, tam=None):
    """Extrae [0..tam) desde offset. tam=None → hasta terminador (+margen)."""
    if tam is None:
        estado, ver = inspeccionar(dump, off) or ("?", "?")
        # calcula el fin exacto caminando de nuevo
        head = dump.read(off, 1 << 20)
        major = struct.unpack_from("<H", head, 10)[0]
        fin, _campos = _tlvs(head, 12, major)
        if major < 4:
            return dump.read(off, MAX_STREAM)
        p = fin + 64
        while True:
            blk = dump.read(off + p, 36)
            if len(blk) < 36:
                break
            blen = struct.unpack_from("<I", blk, 32)[0]
            if blen == 0:
                return dump.read(off, p + 36 - off)
            if blen > (64 << 20):
                break
            p += 36 + blen
        return dump.read(off, min(MAX_STREAM, p - off + 4096))
    return dump.read(off, tam)


# ------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description="Carving de .kdbx (solo lectura)")
    ap.add_argument("--volcado", required=True, help="dir con mapa.json")
    ap.add_argument("--out", default=None, help="dir de salida")
    ap.add_argument("--todos", action="store_true",
                    help="guardar también cabeceras incompletas")
    args = ap.parse_args()

    outdir = args.out or os.path.join(args.volcado, "kdbx")
    os.makedirs(outdir, exist_ok=True)
    dump = Volcado(args.volcado)

    log(f"=== Carving KeePass (.kdbx) {time.strftime('%F %T')} ===")
    log(f"  volcado: {dump.size / 2**30:.2f} GiB")

    csv_path = os.path.join(outdir, "kdbx.csv")
    completos = incompletos = falsos = 0
    vistos = set()
    cont = 0
    t0 = time.time()

    with open(csv_path, "w", newline="") as cf:
        w = csv.writer(cf)
        w.writerow(["archivo", "version", "bytes", "estado", "offset_dump",
                    "phys", "sha256_cabecera"])

        for off in find_offsets(dump, KDBX):
            try:
                res = inspeccionar(dump, off)
            except Exception:
                continue
            if res is None:
                continue
            estado, ver = res
            if estado.startswith("FALSA"):
                falsos += 1
                continue

            es_completo = estado == "KDBX4 ESTRUCTURA COMPLETA"
            es_kdbx3 = estado.startswith("KDBX3 CANDIDATO")
            if not es_completo and not es_kdbx3 and not args.todos:
                incompletos += 1
                # aún así lo contamos, pero solo guardamos cabeceras OK
                if "CABECERA" not in estado:
                    continue

            data = extraer(dump, off)
            if len(data) < 44:
                continue
            h = hashlib.sha256(data[:512]).hexdigest()
            if h in vistos:                 # deduplicar
                continue
            vistos.add(h)

            cont += 1
            pref = "kdbx_estructura" if es_completo else \
                   "kdbx3_longitud_desconocida" if es_kdbx3 else "kdbx_parcial"
            nombre = f"{pref}_{cont:03d}_{ver.replace('.', '')}.kdbx"
            with open(os.path.join(outdir, nombre), "wb") as f:
                f.write(data)

            if es_completo:
                completos += 1
            else:
                incompletos += 1
            phys = dump.phys(off)
            w.writerow([nombre, ver, len(data), estado, off,
                        hex(phys) if phys is not None else "", h])

            if es_completo:
                log(f"  ✅ {nombre}  {len(data)} B  {estado}  "
                    f"phys={hex(phys) if phys else '?'}")

    dump.close()
    log("=== Fin .kdbx ===")
    log(f"  ✅ KDBX4 con estructura completa: {completos}")
    log(f"  ⚠  cabeceras válidas / streams cortados: {incompletos}")
    log(f"  ❌ firmas falsas descartadas: {falsos}")
    log(f"  índice: {csv_path}")
    if completos:
        log("  → Confirme cada candidato abriéndolo con KeePassXC.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
