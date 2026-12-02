#!/usr/bin/env bash
# estado.sh — Estado de la memoria y de los resultados forenses.
# Solo lectura: nunca modifica nada.
set -u

ME="${FORENSE_DEST:-}"
if [ -z "$ME" ]; then
  for d in /run/media/*/*/forense_memoria; do
    [ -d "$d" ] && ME="$d" && break
  done
fi

echo "=== Estado de la memoria ($(date '+%F %T')) ==="
echo
echo "-- RAM / swap --"
free -h | head -3
echo
swapon --show 2>/dev/null || cat /proc/swaps 2>/dev/null || echo "(sin swap activo)"
echo
echo "-- /proc/kcore --"
ls -l /proc/kcore 2>/dev/null || echo "(no disponible)"
echo
echo "-- Meminfo relevante --"
grep -E '^(MemTotal|MemFree|MemAvailable|SwapTotal|SwapFree|Dirty|Writeback|Cached|Buffers):' /proc/meminfo
echo
echo "-- Rangos 'System RAM' (/proc/iomem) --"
grep 'System RAM' /proc/iomem | sed 's/^/  /' || echo "  (sin permisos: ejecutar con root para verlos)"
echo
echo "-- Espacio libre de destinos --"
df -h / /run/media/*/* 2>/dev/null | grep -v tmpfs | sed 's/^/  /'
echo

if [ -n "$ME" ] && [ -d "$ME" ]; then
  echo "-- Resultados en: $ME --"
  if [ -f "$ME/memoria_00.bin" ] || [ -f "$ME/mapa.json" ]; then
    echo "  VOLCADO: sí ($(du -sh "$ME"/memoria_*.bin 2>/dev/null | awk '{s+=$1} END {print s" partes"}' 2>/dev/null || echo "?"))"
    ls -1 "$ME"/memoria_*.bin 2>/dev/null | wc -l | sed 's/^/    partes: /'
    [ -f "$ME/sha256.txt" ] && echo "  sha256.txt: presente"
    [ -f "$ME/mapa.json" ] && echo "  mapa.json: presente"
  else
    echo "  VOLCADO: aún no existe (opción 2)"
  fi
  n=$(ls -1 "$ME"/fotos/*.jpg "$ME"/fotos/*.png "$ME"/fotos/*.gif 2>/dev/null | wc -l)
  echo "  fotos extraídas: $n"
  [ -f "$ME/fotos/fotos.csv" ] && echo "  fotos.csv: presente"
  [ -f "$ME/informe_recuperabilidad.md" ] && echo "  informe_recuperabilidad.md: presente"
  [ -f "$ME/busquedas.txt" ] && echo "  busquedas.txt: presente"
  if [ -d "$ME" ] && [ -z "$(ls -A "$ME" 2>/dev/null)" ]; then
    echo "  (directorio vacío)"
  fi
else
  echo "-- Resultados --"
  echo "  aún no hay directorio de resultados (ejecute la opción 2)"
fi
echo
echo "=== Nota: todo lo anterior es de solo lectura ==="
