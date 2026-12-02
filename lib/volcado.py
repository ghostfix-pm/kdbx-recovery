#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Volcado forense de memoria RAM + swap — SOLO LECTURA de la fuente.

- RAM:   parsea el ELF64 de /proc/kcore y extrae los PT_LOAD cuyo
         p_paddr cae en los rangos "System RAM" de /proc/iomem.
- Swap:  lee en bruto los dispositivos de /proc/swaps.

Garantías:
  * /proc/kcore y los dispositivos de swap se abren con os.O_RDONLY.
  * Solo se escribe en --dest (el USB). No se toca /proc, /sys ni /dev.
  * No se ejecuta swapoff, no se purga caché, no se libera nada:
    la memoria queda exactamente como está.
  * Cada parte se sella con sha256 y se registra en mapa.json.

Uso (root): python3 volcado.py --dest /run/media/.../forense_memoria
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import time

LIMITE_PARTE_DEF = 3900  # MB (<4 GiB por FAT32)
CHUNK = 8 << 20


def log(*a):
    print(*a, flush=True)


# ------------------------------------------------------------------ fuentes
def rangos_ram():
    out = []
    with open("/proc/iomem", encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"\s*([0-9a-fA-F]+)-([0-9a-fA-F]+)\s*:\s*(.+)", line)
            if m and "System RAM" in m.group(3):
                a = int(m.group(1), 16)
                b = int(m.group(2), 16)
                out.append((a, b - a + 1))
    out.sort()
    return out


def rangos_swap():
    """[(dispositivo, bytes)] de /proc/swaps."""
    devs = []
    with open("/proc/swaps", encoding="utf-8") as f:
        next(f, None)
        for line in f:
            p = line.split()
            if len(p) >= 3:
                devs.append((p[0], int(p[2]) * 1024))
    return devs


def abrir_kcore(ram):
    """Abre /proc/kcore O_RDONLY y devuelve (fd, plan).

    plan = [(phys, len, kcore_off), ...] ordenado y sin solapes.
    """
    fd = os.open("/proc/kcore", os.O_RDONLY)   # ← solo lectura
    try:
        hdr = b""
        while len(hdr) < 64:
            b = os.read(fd, 64 - len(hdr))
            if not b:
                raise RuntimeError("kcore truncado")
            hdr += b
        if hdr[:4] != b"\x7fELF" or hdr[4] != 2 or hdr[5] != 1:
            raise RuntimeError("kcore no es ELF64 little-endian")
        phoff = struct.unpack_from("<Q", hdr, 32)[0]
        phentsize, phnum = struct.unpack_from("<HH", hdr, 54)
        segs = []
        for i in range(phnum):
            os.lseek(fd, phoff + i * phentsize, os.SEEK_SET)
            ph = b""
            while len(ph) < phentsize:
                b2 = os.read(fd, phentsize - len(ph))
                if not b2:
                    break
                ph += b2
            if len(ph) < phentsize:
                break
            if struct.unpack_from("<I", ph, 0)[0] != 1:   # PT_LOAD
                continue
            p_offset, p_vaddr, p_paddr, p_filesz, _ = struct.unpack_from(
                "<QQQQQ", ph, 8)
            segs.append((p_offset, p_vaddr, p_paddr, p_filesz))
    except Exception:
        os.close(fd)
        raise

    # Filtra segmentos: el direct-map de x86_64 tiene vaddr - paddr constante.
    # Así se descartan los segmentos de vmalloc con p_paddr=0 que, si no,
    # "cubrirían" físicamente toda la RAM baja con datos falsos.
    from collections import Counter
    bases = Counter(
        sv - sp for (_, sv, sp, sf) in segs
        if sf > 0 and 0 < sp < (1 << 46) and sv >= 0xFFFF800000000000)
    base = bases.most_common(1)[0][0] if bases else None
    validos = [s for s in segs
               if s[3] > 0 and 0 < s[2] < (1 << 46)
               and (base is None or (s[1] >= 0xFFFF800000000000
                                     and s[1] - s[2] == base))]
    log(f"  kcore: {len(segs)} PT_LOAD, {len(validos)} de RAM "
        f"(direct-map base=0x{base:x})" if base is not None else
        f"  kcore: {len(segs)} PT_LOAD, {len(validos)} de RAM")

    plan = []
    for (a, l) in ram:
        for (poff, _, pa, fs) in validos:
            s = max(a, pa)
            e = min(a + l, pa + fs)
            if s < e:
                plan.append((s, e - s, poff + (s - pa)))
    plan.sort()
    # recorta solapes
    limpio = []
    cubierto = -1
    for (p, l, o) in plan:
        if p <= cubierto:
            d = cubierto + 1 - p
            if d >= l:
                continue
            p, l, o = p + d, l - d, o + d
        limpio.append((p, l, o))
        cubierto = p + l - 1
    return fd, limpio


def leer_todo(fd, off, ln):
    os.lseek(fd, off, os.SEEK_SET)
    buf = bytearray()
    while len(buf) < ln:
        b = os.read(fd, min(CHUNK, ln - len(buf)))
        if not b:
            break
        buf += b
    return bytes(buf)


# ---------------------------------------------------------------- escritor
class Escritor:
    """Escribe en partes ≤ limite_mb, sellando cada una con sha256."""

    def __init__(self, dest, limite_mb):
        self.dest = dest
        self.limite = limite_mb * 1024 * 1024
        self.partes = []
        self.fh = None
        self.h = None
        self.usados = 0
        self.glob = 0
        self.total = 0

    def _abrir(self):
        nombre = f"memoria_{len(self.partes):02d}.bin"
        ruta = os.path.join(self.dest, nombre)
        self.fh = open(ruta, "wb")          # única escritura: en el destino
        self.h = hashlib.sha256()
        self.usados = 0
        self._nombre = nombre

    def escribir(self, data):
        self.glob += len(data)
        self.total += len(data)
        pos = 0
        while pos < len(data):
            if self.fh is None or self.usados >= self.limite:
                self._cerrar()
                self._abrir()
            n = min(len(data) - pos, self.limite - self.usados)
            self.fh.write(data[pos:pos + n])
            self.h.update(data[pos:pos + n])
            self.usados += n
            pos += n

    def _cerrar(self):
        if self.fh:
            self.fh.close()
            self.partes.append({"nombre": self._nombre,
                                "bytes": self.usados,
                                "sha256": self.h.hexdigest()})
            self.fh = None

    def cerrar(self):
        self._cerrar()
        return self.partes


# -------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Volcado RAM+swap (solo lectura)")
    ap.add_argument("--dest", required=True, help="directorio de salida (USB)")
    ap.add_argument("--parte-mb", type=int, default=LIMITE_PARTE_DEF)
    ap.add_argument("--sin-swap", action="store_true")
    args = ap.parse_args()

    if os.geteuid() != 0:
        log("ERROR: se necesitan permisos root (pkexec).")
        return 1

    dest = os.path.abspath(args.dest)
    if dest in ("/", "/proc", "/sys", "/dev") or dest.startswith(("/proc", "/sys", "/dev")):
        log(f"ERROR: destino no permitido: {dest}")
        return 1
    os.makedirs(dest, exist_ok=True)

    log(f"=== Volcado de memoria {datetime.datetime.now():%F %T} ===")
    log("  modo: SOLO LECTURA sobre /proc/kcore y swap; escritura solo en "
        f"{dest}")

    # rangos de RAM
    ram = rangos_ram()
    if not ram:
        log("ERROR: sin rangos 'System RAM' en /proc/iomem")
        return 1
    ram_total = sum(l for _, l in ram)
    log(f"  RAM: {len(ram)} rangos, {ram_total / 2**30:.2f} GiB")

    swap = [] if args.sin_swap else rangos_swap()
    swap_total = sum(t for _, t in swap)
    if swap:
        for d, t in swap:
            log(f"  swap: {d} {t / 2**30:.2f} GiB")

    # espacio libre
    need = ram_total + swap_total
    free = shutil.disk_usage(dest).free
    if free < need * 1.03:
        log(f"ERROR: destino sin espacio: "
            f"necesito {need / 2**30:.1f} GiB + 3%, hay {free / 2**30:.1f} GiB")
        return 1
    if os.stat(dest).st_dev == os.stat("/").st_dev:
        log("  AVISO: destino en el disco del sistema (¿USB montado?)")

    # plan del kcore
    fd, plan = abrir_kcore(ram)
    plan_bytes = sum(l for _, l, _ in plan)
    faltantes_antes = ram_total - plan_bytes
    log(f"  kcore: plan de volcado {plan_bytes / 2**30:.2f} GiB "
        f"({len(plan)} tramos)")
    if faltantes_antes > 0:
        log(f"  AVISO: {faltantes_antes / 2**20:.1f} MiB de RAM sin "
            f"mapear en kcore (no recuperables)")

    escritor = Escritor(dest, args.parte_mb)
    rangos_out = []
    faltantes = []
    t0 = time.time()
    ultimo = t0

    # ---- RAM
    for (phys, ln, koff) in plan:
        data = leer_todo(fd, koff, ln)
        if len(data) < ln:
            faltantes.append({"phys": phys, "esperado": ln,
                              "leido": len(data)})
        rangos_out.append({"tipo": "ram", "phys": phys, "len": len(data),
                           "dump_off": escritor.glob})
        escritor.escribir(data)
        ahora = time.time()
        if ahora - ultimo > 5:
            vel = escritor.total / max(ahora - t0, 1) / 2**20
            log(f"  {escritor.glob / 2**30:.2f} / "
                f"{(plan_bytes + swap_total) / 2**30:.2f} GiB  "
                f"({vel:.0f} MiB/s)")
            ultimo = ahora
    os.close(fd)
    log(f"  RAM volcada: {plan_bytes / 2**30:.2f} GiB "
        f"en {time.time() - t0:.0f} s")

    # ---- swap (O_RDONLY)
    for (disp, tam) in swap:
        try:
            sfd = os.open(disp, os.O_RDONLY)
        except OSError as e:
            log(f"  AVISO: no pude abrir swap {disp}: {e}")
            faltantes.append({"disp": disp, "esperado": tam, "leido": 0,
                              "error": str(e)})
            continue
        rangos_out.append({"tipo": "swap", "disp": disp, "len": 0,
                           "dump_off": escritor.glob})
        leido = 0
        try:
            while leido < tam:
                b = os.read(sfd, min(CHUNK, tam - leido))
                if not b:
                    break
                escritor.escribir(b)
                leido += len(b)
        finally:
            os.close(sfd)
        rangos_out[-1]["len"] = leido
        if leido < tam:
            faltantes.append({"disp": disp, "esperado": tam, "leido": leido})
        log(f"  swap {disp}: {leido / 2**30:.2f} GiB volcados")

    partes = escritor.cerrar()

    # ---- metadatos
    with open(os.path.join(dest, "sha256.txt"), "w") as f:
        for p in partes:
            f.write(f"{p['sha256']}  {p['nombre']}\n")
    mapa = {
        "version": 1,
        "fecha": datetime.datetime.now().isoformat(timespec="seconds"),
        "host": os.uname().nodename,
        "kcore": "/proc/kcore",
        "partes": partes,
        "rangos": rangos_out,
        "total_bytes": escritor.total,
        "ram_bytes": plan_bytes,
        "swap_bytes": swap_total,
        "faltantes": faltantes,
        "kcore_sin_mapear": faltantes_antes,
    }
    with open(os.path.join(dest, "mapa.json"), "w") as f:
        json.dump(mapa, f, indent=1)

    info = {
        "fecha": mapa["fecha"],
        "meminfo": {},
        "iomem_ram": [[a, l] for a, l in ram],
        "swap": swap,
        "partes": len(partes),
        "total_bytes": escritor.total,
        "faltantes": len(faltantes),
    }
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k = line.split(":")[0]
                if k in ("MemTotal", "MemFree", "MemAvailable", "SwapTotal",
                         "SwapFree", "Dirty", "Writeback"):
                    info["meminfo"][k] = line.split(":")[1].strip()
    except Exception:
        pass
    with open(os.path.join(dest, "volcado.info.json"), "w") as f:
        json.dump(info, f, indent=1)

    log(f"=== Listo: {escritor.total / 2**30:.2f} GiB en {len(partes)} "
        f"parte(s), sha256 en sha256.txt ===")
    if faltantes:
        log(f"  AVISO: {len(faltantes)} tramo(s) parciales — ver "
            f"volcado.info.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
