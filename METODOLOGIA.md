# Cómo recupera KDBX Recovery una base de KeePass

Para iniciar el asistente desde la carpeta del proyecto, ejecuta `python3 recuperar`. Elige la partición ext4 desmontada o su imagen y una carpeta de destino en otro disco. El asistente muestra la ubicación de la sesión al empezar. [Guía de uso](README.md#empezar).

## Cómo encuentra los archivos

El buscador localiza la firma de KeePass y examina los bytes que la siguen. Si una KDBX4 ocupa bloques contiguos, puede identificar su cabecera y el final del archivo. En KDBX3 el final está cifrado y la longitud de una copia encontrada solo por firma es incierta.

El minador del journal de ext4 busca versiones anteriores de los metadatos del archivo. Si encuentra el tamaño y el mapa de bloques del inodo, puede colocar cada tramo en su posición y reconstruir una base fragmentada. Se necesita un journal interno y un mapa de tramos almacenado directamente en el inodo. La sobrescritura de bloques, el descarte por TRIM y la rotación del journal pueden impedir la recuperación.

## Cómo reconocer tu base

Abre las copias de la carpeta `candidatos/` en KeePassXC con tu contraseña y los demás factores que utilizabas. Puede haber varias versiones. Revisa una entrada conocida para identificar la que quieres conservar. Si tienes un SHA-256 de la base anterior al borrado, compáralo con el del archivo recuperado.

El informe de sesión indica la procedencia de los candidatos. El marcador `INCOMPLETA` señala una búsqueda en curso o interrumpida. Guarda la base que abra correctamente y conserva la imagen de origen mientras revisas los resultados. [Opciones del módulo de disco](disco/README.md).
