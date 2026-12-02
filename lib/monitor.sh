#!/usr/bin/env bash
# monitor.sh — Estado de la memoria EN VIVO (solo lectura, pantalla aparte).
# Uso:  bash lib/monitor.sh [segundos]   (default 5)
# Sale con Ctrl-C. No modifica nada: sirve para vigilar que el volcado
# no agote la RAM ni ralentice la máquina mientras trabajas con normalidad.
set -u
SEC="${1:-5}"

limpiar(){ printf '\033[H\033[2J'; }

while true; do
  limpiar
  printf '\033[1;36m%s\033[0m\n' "═══ MONITOR DE MEMORIA (cada ${SEC}s) — Ctrl-C para salir ═══"
  printf '\033[2m%s\033[0m\n' "  Solo lectura. Nada se escribe aquí."
  echo
  free -h
  echo
  # barra de uso de RAM y swap (%)
  read -r _ tot used free _ <<< "$(free -m | awk '/^Mem:/{print $2,$3,$4}')"
  read -r stot sused _ <<< "$(free -m | awk '/^Swap:/{print $2,$3}')"
  barra(){ # $1=usado $2=total
    local p=0; [ "$2" -gt 0 ] && p=$(( $1 * 100 / $2 ))
    local n=$(( p / 5 )); local s=""
    for ((i=0;i<20;i++)); do [ $i -lt $n ] && s="$s█" || s="$s·"; done
    printf '  %-5s [%s] %3d%%  (%s/%s MiB)\n' "$3" "$s" "$p" "$1" "$2"
  }
  barra "$used" "$tot" "RAM"
  barra "${sused:-0}" "${stot:-0}" "swap"
  echo
  # presión / carga
  printf '  carga: %s\n' "$(cut -d' ' -f1-3 /proc/loadavg)"
  if [ -f /proc/pressure/memory ]; then
    printf '  presión mem (some avg10): %s\n' "$(awk '/some/{print $2}' /proc/pressure/memory)"
  fi
  echo
  echo "  ── volcado activo ──"
  last=$(ls -t /run/media/*/*/forense_memoria/memoria_*.bin 2>/dev/null | head -1)
  if [ -n "$last" ]; then
    printf '  última parte: %s (%s)\n' "$(basename "$last")" "$(du -h "$last" | cut -f1)"
    printf '  total volcado: %s\n' "$(du -ch /run/media/*/*/forense_memoria/memoria_*.bin 2>/dev/null | tail -1 | cut -f1)"
    # proceso python activo
    pgrep -af 'volcado.py' | sed 's/^/  ▸ /' || true
  else
    echo "  (sin volcado en curso)"
  fi
  echo
  printf '\033[2m%s\033[0m\n' "  Si 'RAM disponible' cae mucho o la carga sube demasiado,"
  echo "  detenga el volcado (Ctrl-C en su terminal) y relánzelo más tarde."
  sleep "$SEC"
done
