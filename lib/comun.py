# -*- coding: utf-8 -*-
"""Utilidades comunes del toolkit forense.

- Volcado: lector de solo lectura del volcado partido (partes + mapa.json).
- Escáner de firmas que cruza los límites entre partes.
"""
import bisect
import json
import os


class Volcado:
    """Acceso en flujo global a un volcado partido. SOLO LECTURA."""

    def __init__(self, base):
        self.base = base
        with open(os.path.join(base, "mapa.json"), encoding="utf-8") as f:
            self.mapa = json.load(f)
        self.partes = []          # [(ruta, bytes)]
        for p in self.mapa["partes"]:
            ruta = os.path.join(base, p["nombre"])
            self.partes.append((ruta, os.path.getsize(ruta)))
        self._acums = []
        t = 0
        for _, tam in self.partes:
            self._acums.append(t)
            t += tam
        self.size = t
        self._rangos = self.mapa.get("rangos", [])
        self._rkeys = [r["dump_off"] for r in self._rangos]
        self._fh = {}

    # ------------------------------------------------------------ lectura
    def _archivo(self, i):
        fh = self._fh.get(i)
        if fh is None:
            fh = open(self.partes[i][0], "rb")   # 'rb' = solo lectura
            self._fh[i] = fh
        return fh

    def read(self, off, ln):
        """Lee ln bytes desde el offset global del volcado."""
        if off < 0 or ln <= 0 or off >= self.size:
            return b""
        out = bytearray()
        while ln > 0 and off < self.size:
            i = bisect.bisect_right(self._acums, off) - 1
            if i < 0:
                break
            loc = off - self._acums[i]
            tam = self.partes[i][1]
            if loc >= tam:            # frontera exacta de parte
                off += 1
                continue
            fh = self._archivo(i)
            fh.seek(loc)
            b = fh.read(min(ln, tam - loc))
            if not b:
                break
            out += b
            off += len(b)
            ln -= len(b)
        return bytes(out)

    def close(self):
        for fh in self._fh.values():
            try:
                fh.close()
            except Exception:
                pass
        self._fh.clear()

    # -------------------------------------------------- dirección física
    def phys(self, off):
        """Offset global → dirección física (None si es swap o desconocido)."""
        i = bisect.bisect_right(self._rkeys, off) - 1
        if i < 0:
            return None
        r = self._rangos[i]
        if off >= r["dump_off"] + r["len"]:
            return None
        if r.get("tipo") == "ram":
            return r["phys"] + (off - r["dump_off"])
        return None

    def rango_de(self, off):
        i = bisect.bisect_right(self._rkeys, off) - 1
        if i < 0:
            return None
        r = self._rangos[i]
        if off >= r["dump_off"] + r["len"]:
            return None
        return r


# --------------------------------------------------------------- escáner
def find_offsets(dump, sig, start=0, end=None, chunk=8 << 20):
    """Genera offsets absolutos de `sig` (cruza fronteras de partes)."""
    end = dump.size if end is None else min(end, dump.size)
    ov = len(sig) - 1
    pos = max(0, start)
    tail = b""
    while pos < end:
        data = dump.read(pos, min(chunk, end - pos))
        if not data:
            break
        buf = tail + data
        bbase = pos - len(tail)
        idx = 0
        while True:
            i = buf.find(sig, idx)
            if i < 0:
                break
            abs_off = bbase + i
            if abs_off >= start:
                yield abs_off
            idx = i + 1
        tail = buf[-ov:] if ov else b""
        pos += len(data)


def find_marker(dump, frm, to, marker, window=8 << 20):
    """Primera aparición de `marker` en [frm, to); None si no está."""
    to = min(to, dump.size)
    ov = len(marker) - 1
    pos = max(0, frm)
    tail = b""
    while pos < to:
        chunk = dump.read(pos, min(window, to - pos))
        if not chunk:
            break
        buf = tail + chunk
        bbase = pos - len(tail)
        j = 0
        while True:
            i = buf.find(marker, j)
            if i < 0:
                break
            off = bbase + i
            if off >= frm:
                return off
            j = i + 1
        tail = buf[-ov:] if ov else b""
        pos += len(chunk)
    return None


def find_byte(dump, frm, to, byte, window=8 << 20):
    """Primera aparición de un byte suelto en [frm, to)."""
    return find_marker(dump, frm, to, bytes([byte]), window)


def cajas_fin(dump, off, max_bytes=256 << 20):
    """Recorre cajas ISO-BMFF (HEIC/MP4) desde off. Devuelve fin o None."""
    import struct
    pos = off
    fin = None
    tope = off + max_bytes
    while pos + 8 <= tope:
        hdr = dump.read(pos, 16)
        if len(hdr) < 8:
            break
        sz = struct.unpack_from(">I", hdr, 0)[0]
        if sz == 1:
            if len(hdr) < 16:
                break
            sz = struct.unpack_from(">Q", hdr, 8)[0]
        if sz < 8 or pos + sz > tope:
            break
        fin = pos + sz
        pos += sz
    return fin
