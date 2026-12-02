# disco/ — Recuperación de bases .kdbx borradas de un disco ext4

Módulo **genérico** para rescatar bases KeePass (`.kdbx`) borradas de un
disco o imagen ext4: *carving* de firmas sobre el disco crudo + minado del
journal (JBD2). Todo es de **solo lectura** sobre el disco analizado
(`open(..., 'rb')`); solo se escribe en el directorio de salida que usted
indique. Sin datos personales ni rutas fijas: los parámetros van por CLI.

## 1. Qué hay aquí

| Archivo | Qué hace |
|---|---|
| `carver_kdbx.py` | Barre el dispositivo buscando la firma KDBX `03 D9 A2 9A 67 FB 4B B5`. Distingue cabeceras KDBX 2/3 (longitudes TLV de 2 bytes) y KDBX 4 (4 bytes). En KDBX 4 valida el hash de cabecera y recorre el stream HMAC; en KDBX 3 conserva una ventana candidata, porque el final está cifrado y no puede deducirse sin metadatos o clave. Todo hallazgo queda indexado en `kdbx.csv` |
| `journal_miner.py` | Localiza el journal ext4 (superbloque → grupo → descriptor → tabla de inodes → inode del journal y sus **extents**), recorre JBD2 respetando tags de 8/10/12/14/16 bytes según las features, UUID opcional, flags y anillo del journal, extrae dirents `*.kdbx` e imágenes de inode y reconstruye sus extents. Solo conserva candidatos KDBX; escribe `informe.txt`, `dirents_kdbx.txt` y `candidatos/` |
| `recuperar_kdbx.sh` | Orquestador con menú: pide dispositivo y destino, comprueba que el destino **no** esté en el disco analizado y que haya espacio, lanza el carver y después el minador, y ofrece validar los `.kdbx` con `lib/validar_kdbx.py` |
| `README.md` | Este documento |

## 2. Requisitos

- `python3` (solo la biblioteca estándar) y `bash`
- privilegios para **leer** el disco: el script se eleva con `sudo`
  (guarda `FORENSE_SUDO=1` para no buclear) o usa `pkexec` por comando
- destino con espacio suficiente (se exige 64 MiB; se recomienda ≥ 1 GiB y
  preferiblemente un USB montado en `/run/media/…`)
- ext4 con journal interno (lo habitual en discos Linux); el carver
  funciona sobre cualquier dato, sea o no ext4
- opcional: KeePassXC (`keepassxc-cli` o el snap) para validar al final

## 3. Uso paso a paso

```bash
cd disco  # desde la raíz del clon
bash recuperar_kdbx.sh
```

En una terminal, al iniciarlo sin argumentos se abre el asistente sencillo.
Elige el disco o la imagen, selecciona la carpeta de destino y confirma. Al
terminar, abre los candidatos en KeePassXC. La interfaz con argumentos sigue
disponible para automatizaciones. [Guía de inicio](../README.md).

Ejecución del minador por separado en una sesión nueva:

```bash
SAL=/run/media/USUARIO/VOLUMEN/rec
sudo python3 journal_miner.py --dispositivo /dev/sdb2 --salida "$SAL"
python3 ../lib/validar_kdbx.py --dir "$SAL/candidatos"
```

Si el destino ya existe, cada invocación crea una subcarpeta privada
`recuperacion-…` y muestra su ruta. Los componentes enlazados se rechazan.
El marcador `INCOMPLETA` identifica una sesión interrumpida o fallida.
El orquestador comparte una única sesión entre ambas fases.

Salida producida por el orquestador:

```
rec/
├── kdbx.csv            ← índice: archivo, versión, bytes, estado, offset, sha256
├── informe.txt         ← resumen del minado del journal
├── dirents_kdbx.txt    ← nombre → inode (descubiertos en el journal)
└── candidatos/         ← exclusivamente candidatos .kdbx
```

## 4. Advertencias

- **No analice el disco del sistema montado en escritura**: el kernel escribe
  continuamente (journal, caché) y sobrescribe los borrados. Apague el equipo
  y trabaje desde un live-USB. El orquestador se detiene si detecta una fuente
  `rw`; `--forzar-montado-rw` existe solo para asumir ese riesgo expresamente.
- **Haga siempre una copia primero** y analice la copia:
  véase el ejemplo de adquisición de una partición en el [README principal](../README.md).
- **Pare el uso del disco**: no lo monte, no abra archivos en él, no lo
  formatee ni limpie (nada de vaciar papelera ni `bleachbit`).
- El script se niega a continuar si el destino está en el mismo disco
  físico que el analizado (riesgo de sobrescritura).
- Los scripts son de solo lectura, pero leer un disco **físicamente dañado**
  puede empeorarlo: con sectores defectuosos use antes `ddrescue`.
- Recuperar datos de un equipo ajeno sin autorización puede ser ilegal:
  úselo solo en sistemas propios o con permiso expreso.
- `KDBX4 ESTRUCTURA COMPLETA` solo significa que se halló un terminador
  estructural coherente. **No garantiza** autenticidad ni apertura: la prueba
  definitiva es abrirlo con KeePassXC y la contraseña correcta.
- En KDBX 2/3 el carver no puede ver el terminador del stream cifrado. El
  minador sí puede obtener el tamaño exacto cuando recupera el inode.

## 5. Limitaciones

- Journal interno de ext4 (inode `s_journal_inum`). Journals externos y otros
  filesystems (XFS, Btrfs, FAT32) no están soportados.
- La distribución ext4 `META_BG` no está soportada; el programa se detiene con
  un error explícito en vez de interpretar descriptores incorrectamente.
- El carving solo recompone datos contiguos. Los archivos fragmentados
  requieren que el minador encuentre metadatos de extents utilizables.
- Las imágenes de inode se validan estrictamente (modo, tamaño, timestamps
  plausibles, extents de profundidad 0, bloques físicos dentro del disco);
  lo ya sobrescrito por el sistema no se puede recuperar.
- El minador deduplica contra `kdbx.csv`: un contenido hallado por el carver
  no se vuelve a guardar.
