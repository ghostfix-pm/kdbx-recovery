#!/usr/bin/env bash
# ============================================================
#  forense.sh — Menú principal del toolkit de forense de memoria
#  Recuperación de datos de RAM/swap SIN alterar la memoria.
#
#  Uso:
#    ./forense.sh              → menú; la opción 2 usa pkexec (diálogo)
#    sudo ./forense.sh         → todo el menú como root (sin pkexec)
#    FORENSE_NO_SUDO=1 ./forense.sh   → NO elevarse automáticamente
# ============================================================
set -u

# ── elevación a root con sudo ─────────────────────────────────────────
# Si se lanza como usuario normal, se re-eleva con sudo. Así se puede
# usar con sudo directamente. La opción 2 seguirá funcionando igual.
if [ "${FORENSE_NO_SUDO:-0}" != "1" ] && [ "${FORENSE_SUDO:-}" != "1" ] \
   && [ "$(id -u)" -ne 0 ]; then
  if [ -t 0 ] && command -v sudo >/dev/null 2>&1; then
    echo "  → Re-ejecutando con sudo (se pedirá la contraseña)…"
    echo "    (para evitarlo:  FORENSE_NO_SUDO=1 ./forense.sh )"
    if sudo env FORENSE_SUDO=1 FORENSE_NO_SUDO=1 \
         FORENSE_DEST="${FORENSE_DEST:-}" DISPLAY="${DISPLAY:-:0}" \
         XAUTHORITY="${XAUTHORITY:-}" bash "$0" "$@"; then
      exit $?
    fi
    # si el usuario cancela o no hay sudo: seguimos como usuario normal
    echo "  ⚠ No se pudo elevar. Continúo como usuario"
    echo "    (la opción 2 pedirá contraseña con el diálogo pkexec)."
    echo
  fi
fi

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB="$DIR/lib"
export PYTHONPATH="$LIB${PYTHONPATH:+:$PYTHONPATH}"

# --- destino: USB montado con prioridad, si no, el propio proyecto ---
if [ -z "${FORENSE_DEST:-}" ]; then
  for d in /run/media/*/*/forense_memoria; do
    [ -d "$(dirname "$d")" ] && FORENSE_DEST="$d" && break
  done
  [ -z "${FORENSE_DEST:-}" ] && FORENSE_DEST="$DIR/resultados"
fi
export FORENSE_DEST

# --- usuario actual (informativo) ---
MI_USUARIO="${SUDO_USER:-$USER}"

# ---------------------------------------------------------- utilidades
c(){ printf '\033[1;36m%s\033[0m\n' "$*"; }
g(){ printf '\033[1;32m%s\033[0m\n' "$*"; }
r(){ printf '\033[1;31m%s\033[0m\n' "$*"; }
y(){ printf '\033[1;33m%s\033[0m\n' "$*"; }
sep(){ printf '%s\n' "──────────────────────────────────────────────────"; }

verificar_volcado(){
  [ -f "$FORENSE_DEST/mapa.json" ] && [ -n "$(ls -1 "$FORENSE_DEST"/memoria_*.bin 2>/dev/null)" ]
}

# Si corremos con sudo, devuelve la propiedad de lo creado al usuario real
# (para que luego puedas leer/escribir los resultados sin permisos raros).
fix_owner(){
  [ "$(id -u)" -eq 0 ] || return 0
  [ -n "${SUDO_USER:-}" ] || return 0
  for p in "$@"; do
    [ -e "$p" ] || continue
    chown -R "$SUDO_USER":"$SUDO_USER" "$p" 2>/dev/null || true
  done
}

# ¿Estamos ya como root? (para evitar pkexec innecesario)
soy_root(){ [ "$(id -u)" -eq 0 ]; }

# ---------------------------------------------------------- funciones
f_estado(){
  bash "$LIB/estado.sh"
}

f_volcar(){
  c "═══ VOLCADO DE MEMORIA (solo lectura) ═══"
  echo "Destino: $FORENSE_DEST"
  echo
  y "Se leerá /proc/kcore y el swap en modo SOLO LECTURA."
  y "La memoria NO se altera: no se ejecuta swapoff ni se limpia nada."
  echo
  # espacio necesario
  python3 - "$FORENSE_DEST" <<'PY'
import sys, shutil, re, os
dest = sys.argv[1]
ram = 0
try:
    for line in open("/proc/iomem"):
        if "System RAM" in line:
            m = re.match(r"\s*([0-9a-f]+)-([0-9a-f]+)", line)
            if m: ram += int(m.group(2),16) - int(m.group(1),16) + 1
except Exception: pass
swap = 0
try:
    lines = open("/proc/swaps").read().splitlines()[1:]
    swap = sum(int(l.split()[2]) for l in lines if len(l.split())>=3) * 1024
except Exception: pass
free = shutil.disk_usage(dest).free if os.path.isdir(dest) else 0
need = ram + swap
print(f"  RAM+swap a volcar : {need/2**30:.2f} GiB")
print(f"  Libre en destino  : {free/2**30:.2f} GiB")
if free < need*1.03:
    print("  ERROR: espacio insuficiente en el destino.")
    sys.exit(1)
PY
  if [ $? -ne 0 ]; then r "Abortado: sin espacio en $FORENSE_DEST"; return 1; fi
  echo
  read -r -p "¿Volcar ahora? [s/N] " resp
  case "$resp" in s|S|si|Si|sí) ;; *) echo "Cancelado."; return 0;; esac
  echo
  y "Se pedirá la contraseña de root (diálogo gráfico pkexec)…"
  if soy_root; then
    # ya somos root (lanzado con sudo): sin pkexec
    python3 "$LIB/volcado.py" --dest "$FORENSE_DEST"
    rc=$?
  else
    # pkexec sin --user: ejecuta como root (es su propósito).
    pkexec env DISPLAY="${DISPLAY:-:0}" XAUTHORITY="${XAUTHORITY:-}" \
      PYTHONPATH="$PYTHONPATH" \
      python3 "$LIB/volcado.py" --dest "$FORENSE_DEST"
    rc=$?
  fi
  fix_owner "$FORENSE_DEST"
  [ $rc -ne 0 ] && r "Volcado terminó con errores (rc=$rc). Ver salida arriba."
}

f_verificar(){
  c "═══ VERIFICACIÓN DE INTEGRIDAD (sha256) ═══"
  if ! verificar_volcado; then r "No hay volcado en $FORENSE_DEST"; return 1; fi
  (cd "$FORENSE_DEST" && sha256sum -c sha256.txt)
}

f_fotos(){
  c "═══ CARVING DE FOTOS ═══"
  if ! verificar_volcado; then r "No hay volcado en $FORENSE_DEST"; return 1; fi
  python3 "$LIB/carvar_fotos.py" --volcado "$FORENSE_DEST"
  fix_owner "$FORENSE_DEST/fotos"
}

f_kdbx(){
  c "═══ CARVING DE BASES KeePass (.kdbx) ═══"
  if ! verificar_volcado; then r "No hay volcado en $FORENSE_DEST"; return 1; fi
  echo "Valida cabecera con SHA-256 real y camina el stream hasta el terminador."
  echo "Solo guarda con cabecera válida (sin basura de firmas falsas)."
  echo
  read -r -p "¿Guardar también streams cortados (incompletos)? [s/N]: " t
  if [ "$t" = "s" ] || [ "$t" = "S" ]; then
    python3 "$LIB/carvar_kdbx.py" --volcado "$FORENSE_DEST" --todos
  else
    python3 "$LIB/carvar_kdbx.py" --volcado "$FORENSE_DEST"
  fi
  fix_owner "$FORENSE_DEST/kdbx"
  echo
  y "Los kdbx_ok_* son abribles con KeePassXC + tu contraseña."
  echo
  read -r -p "¿Validar AHORA abriéndolos con KeePassXC? [S/n]: " v
  case "$v" in
    n|N) ;;
    *) f_validar ;;
  esac
}

# Validación REAL: abre las bases con KeePassXC y comprueba nº de apuntes.
# NO descifra nada: la contraseña la pone el usuario en el prompt.
f_validar(){
  c "═══ VALIDAR .kdbx CON KEEPASSXC (prueba real) ═══"
  if [ -n "${1:-}" ]; then
    d="$1"
  elif [ -d "$FORENSE_DEST/kdbx" ]; then
    d="$FORENSE_DEST/kdbx"
  elif [ -d "$FORENSE_DEST/kdbx_candidatos" ]; then
    d="$FORENSE_DEST/kdbx_candidatos"
  else
    read -r -p "Carpeta con los .kdbx: " d
  fi
  [ -n "$d" ] || { r "Sin carpeta."; return 1; }
  [ -d "$d" ] || { r "No existe: $d"; return 1; }
  echo "Carpeta: $d"
  echo "Se le pedirá la contraseña (sin eco) para cada base."
  echo
  python3 "$LIB/validar_kdbx.py" --dir "$d"
  local rc=$?
  echo
  if [ $rc -eq 0 ]; then
    g "✅ Las bases ABRÍAN con esa contraseña → recuperación correcta."
  else
    y "⚠ Alguna no abrió (contraseña distinta o archivo dañado)."
  fi
  return $rc
}

f_monitor(){
  c "═══ MONITOR EN VIVO ═══"
  read -r -p "Refresco en segundos [5]: " s || { echo; return 0; }
  bash "$LIB/monitor.sh" "${s:-5}"
}

# Ejecuta carving+informe en 2º plano, con log, para seguir usando la PC
f_background(){
  c "═══ EJECUCIÓN EN SEGUNDO PLANO ═══"
  if ! verificar_volcado; then r "No hay volcado en $FORENSE_DEST"; return 1; fi
  LOG="$FORENSE_DEST/tarea_en_segundo_plano.log"
  y "Arranco fotos + kdbx + informe en background. Log en:"
  echo "  $LOG"
  echo "  (puedes seguir usando la PC; el análisis es sobre la copia, no sobre RAM)"
  echo
  nohup bash -c '
    set -u
    echo "=== tarea inicio $(date "+%F %T") ==="
    python3 "'"$LIB"'/carvar_fotos.py"  --volcado "'"$FORENSE_DEST"'"
    python3 "'"$LIB"'/carvar_kdbx.py"   --volcado "'"$FORENSE_DEST"'"
    python3 "'"$LIB"'/informe.py"        --volcado "'"$FORENSE_DEST"'"
    echo "=== tarea fin $(date "+%F %T") ==="
  ' >> "$LOG" 2>&1 &
  disown 2>/dev/null || true
  g "Lanzado (PID $!). Consulta con:  tail -f '$LOG'"
  echo "Opción 11) Ver progreso de la tarea."
}

f_progreso(){
  c "═══ PROGRESO DE LA TAREA EN 2º PLANO ═══"
  LOG="$FORENSE_DEST/tarea_en_segundo_plano.log"
  [ -f "$LOG" ] || { r "No hay log todavía."; return 1; }
  tail -25 "$LOG"
  echo
  if pgrep -af 'carvar_|informe.py' | grep -v grep >/dev/null; then
    y "▸ la tarea sigue activa"
    pgrep -af 'carvar_|informe.py' | sed 's/^/    /'
  else
    g "▸ la tarea terminó (revisa los resultados arriba)"
  fi
}

f_informe(){
  c "═══ INFORME DE RECUPERABILIDAD ═══"
  if ! verificar_volcado; then r "No hay volcado en $FORENSE_DEST"; return 1; fi
  python3 "$LIB/informe.py" --volcado "$FORENSE_DEST"
  echo
  y "Informe completo en: $FORENSE_DEST/informe_recuperabilidad.md"
}

f_buscar(){
  c "═══ BUSCAR CADENAS ═══"
  if ! verificar_volcado; then r "No hay volcado en $FORENSE_DEST"; return 1; fi
  echo "1) Texto literal   2) Regex (avanzado)"
  read -r -p "Tipo [1/2]: " t
  if [ "$t" = "2" ]; then
    read -r -p "Expresión regular: " rx
    read -r -p "Contexto (bytes, 0=none) [0]: " ctx
    python3 "$LIB/buscar.py" --volcado "$FORENSE_DEST" --regex "$rx" --contexto "${ctx:-0}"
  else
    read -r -p "Texto a buscar: " tx || return 0
    [ -n "$tx" ] || { r "Sin texto."; return 1; }
    python3 "$LIB/buscar.py" --volcado "$FORENSE_DEST" --texto "$tx"
  fi
}

f_destino(){
  c "═══ CAMBIAR DESTINO ═══"
  echo "Actual: $FORENSE_DEST"
  read -r -p "Nueva ruta: " nueva
  [ -n "$nueva" ] && mkdir -p "$nueva" && export FORENSE_DEST="$nueva" && g "Destino = $FORENSE_DEST"
}

f_ayuda(){
  for doc in README.md METODOLOGIA.md; do
    [ -f "$DIR/$doc" ] || continue
    echo; c "═══ $doc ═══"
    less "$DIR/$doc" 2>/dev/null || cat "$DIR/$doc"
  done
}

# ------------------------------------------------------------- menú
while true; do
  echo
  c "╔══════════════════════════════════════════════════╗"
  c "║   FORENSE DE MEMORIA — recuperar sin alterar    ║"
  c "╚══════════════════════════════════════════════════╝"
  sep
  echo "  Destino: $FORENSE_DEST"
  sep
  echo "  1) Estado de la memoria"
  echo "  2) Volcar memoria (RAM+swap)  ← pide contraseña"
  echo "  3) Verificar volcado (sha256)"
  echo "  4) Recuperar fotos (carving)"
  echo "  5) Recuperar bases .kdbx (carving KeePass)"
  echo "  6) Validar .kdbx abriéndolos con KeePassXC  ← prueba real"
  echo "  7) Informe: qué se puede / qué no"
  echo "  8) Buscar cadenas (contraseñas, textos…)"
  echo "  9) Monitor en vivo de la memoria"
  echo " 10) Ejecutar análisis en 2º plano (puedes seguir en la PC)"
  echo " 11) Ver progreso de la tarea en 2º plano"
  echo " 12) Cambiar destino"
  echo " 13) Ver README / METODOLOGÍA"
  echo "   0) Salir"
  sep
  if soy_root; then g "  ▸ ejecutando como ROOT (sudo)"; else
    y "  ▸ ejecutando como usuario (la opción 2 usará pkexec)"
  fi
  sep
  read -r -p "Opción: " op || { echo; g "Entrada cerrada. ¡Hasta luego!"; exit 0; }
  [ -n "$op" ] || { echo; g "Entrada vacía. ¡Hasta luego!"; exit 0; }
  case "$op" in
    1) f_estado ;;
    2) f_volcar ;;
    3) f_verificar ;;
    4) f_fotos ;;
    5) f_kdbx ;;
    6) f_validar ;;
    7) f_informe ;;
    8) f_buscar ;;
    9) f_monitor ;;
    10) f_background ;;
    11) f_progreso ;;
    12) f_destino ;;
    13) f_ayuda ;;
    0) echo "¡Hasta luego!"; exit 0 ;;
    *) r "Opción inválida" ;;
  esac
done
