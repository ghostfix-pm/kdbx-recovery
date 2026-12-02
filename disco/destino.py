"""Prepara una salida privada desde descriptores de directorio en Linux."""
import argparse
from contextlib import nullcontext, redirect_stdout
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys


def topologia(dev, visitados=frozenset()):
    nodo = Path("/sys/dev/block", f"{os.major(dev)}:{os.minor(dev)}").resolve(strict=True)
    if nodo in visitados:
        raise ValueError("ciclo en la topología de bloques")
    if (nodo / "partition").exists():
        nodo = nodo.parent
    backing = nodo / "loop/backing_file"
    if backing.exists():
        archivo = os.stat(backing.read_text().rstrip("\n"))
        discos, imagenes = topologia(archivo.st_dev, visitados | {nodo})
        return discos, imagenes | {(archivo.st_dev, archivo.st_ino)}
    hijos = list((nodo / "slaves").iterdir())
    if not hijos:
        if "/virtual/" in str(nodo):
            raise ValueError(f"dispositivo virtual sin respaldo identificable: {nodo.name}")
        return {nodo}, set()
    discos, imagenes = set(), set()
    for hijo in hijos:
        mayor, menor = (hijo / "dev").read_text().split(":")
        d, i = topologia(os.makedev(int(mayor), int(menor)), visitados | {nodo})
        discos.update(d)
        imagenes.update(i)
    return discos, imagenes


def comprobar(fuente, directorio):
    dev = os.fstat(directorio).st_dev
    if not Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}").exists():
        # tmpfs admite imágenes regulares de laboratorio. Un FS sin topología
        # visible (p. ej. overlay o Btrfs multidispositivo) es indeterminado.
        mount_id = next(line.split()[1] for line in
                        Path(f"/proc/self/fdinfo/{directorio}").read_text().splitlines()
                        if line.startswith("mnt_id:"))
        mounts = Path("/proc/self/mountinfo").read_text().splitlines()
        if not any(line.split()[0] == mount_id and " - tmpfs " in line for line in mounts):
            raise ValueError("no se puede identificar el dispositivo del destino")
        if stat.S_ISREG(fuente.st_mode):
            return
    if stat.S_ISBLK(fuente.st_mode):
        if topologia(fuente.st_rdev)[0] & topologia(dev)[0]:
            raise ValueError("el destino comparte disco físico con la fuente")
    elif not stat.S_ISREG(fuente.st_mode):
        raise ValueError("la fuente debe ser una imagen regular o un dispositivo")
    elif Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}").exists():
        if (fuente.st_dev, fuente.st_ino) in topologia(dev)[1]:
            raise ValueError("el destino está montado sobre la imagen fuente")


def preparar(dispositivo, salida):
    """Entra en una carpeta nueva. Un destino existente aloja una sesión nueva."""
    fuente = os.stat(dispositivo)
    partes = Path(salida).parts
    if ".." in partes:
        raise ValueError("el destino contiene '..'")
    ruta = Path(salida).absolute()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    os.umask(0o077)
    try:
        nueva = False
        for nombre in ruta.parts[1:]:
            try:
                siguiente = os.open(nombre, flags, dir_fd=fd)
                nueva = False
            except FileNotFoundError:
                comprobar(fuente, fd)
                os.mkdir(nombre, 0o700, dir_fd=fd)
                siguiente = os.open(nombre, flags, dir_fd=fd)
                nueva = True
            os.close(fd)
            fd = siguiente
        comprobar(fuente, fd)
        if not nueva:
            nombre = "recuperacion-" + secrets.token_hex(8)
            os.mkdir(nombre, 0o700, dir_fd=fd)
            siguiente = os.open(nombre, flags, dir_fd=fd)
            os.close(fd)
            fd = siguiente
            ruta /= nombre
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077 or os.listdir(fd):
            raise ValueError("la carpeta de sesión no es privada y nueva")
        os.fchdir(fd)
        Path("INCOMPLETA").write_text("Ejecución en curso o interrumpida.\n")
    finally:
        os.close(fd)
    print(f"Directorio de resultados: {ruta}", file=sys.stderr)
    return ruta


def fases():
    import carver_kdbx
    import journal_miner

    parser = argparse.ArgumentParser()
    parser.add_argument("--dispositivo", required=True)
    parser.add_argument("--salida", required=True)
    parser.add_argument("--todos", action="store_true")
    parser.add_argument("--asistente", action="store_true")
    args = parser.parse_args()
    dispositivo = os.path.realpath(args.dispositivo)
    # stdout devuelve la ruta al asistente. Los diagnósticos van a stderr.
    with redirect_stdout(sys.stderr):
        if args.asistente and stat.S_ISBLK(os.stat(dispositivo).st_mode):
            montaje = subprocess.run(["findmnt", "-rn", "-S", dispositivo],
                                     capture_output=True, text=True)
            if montaje.returncode != 1 or montaje.stderr:
                raise ValueError("elige una partición desmontada para empezar")
        ruta = preparar(dispositivo, args.salida)
        espacio = os.statvfs(".")
        if espacio.f_bavail * espacio.f_frsize < 64 << 20:
            raise ValueError("espacio libre inferior a 64 MiB")
        argumentos = ["--dispositivo", dispositivo, "--salida", "."]
        if args.asistente:
            print("Buscando archivos de KeePass…", file=sys.stderr, flush=True)
        registro = open("busqueda.log", "w") if args.asistente else nullcontext(sys.stderr)
        with registro as log, redirect_stdout(log):
            rc = carver_kdbx.main(argumentos + (["--todos"] if args.todos else []), preparada=True)
            if not rc:
                if args.asistente:
                    print("Buscando versiones guardadas antes del borrado…", file=sys.stderr, flush=True)
                rc = journal_miner.main(argumentos, preparada=True)
        if not rc:
            os.unlink("INCOMPLETA")
        # Entregar solo los archivos creados dentro de esta sesión privada.
        if os.geteuid() == 0 and "SUDO_UID" in os.environ:
            uid, gid = int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"])
            for _, dirs, files, parent in os.fwalk(".", topdown=False):
                for name in files + dirs:
                    os.chown(name, uid, gid, dir_fd=parent, follow_symlinks=False)
            os.chown(".", uid, gid)
    print(ruta)
    return rc


if __name__ == "__main__":
    try:
        sys.exit(fases())
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(f"Destino o lectura: {exc}")
