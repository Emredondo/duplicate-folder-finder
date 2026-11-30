# Duplicate Folder Finder

Aplicación de escritorio para Debian 13 y XFCE. Encuentra carpetas con el mismo nombre entre las que cuelgan directamente de las raíces seleccionadas. El programa usa GTK 3 y no requiere una GPU.

## Instalar y ejecutar

```sh
sudo apt install ./duplicate-folder-finder_0.1.2_all.deb
duplicate-folder-finder
```

También se puede abrir desde el menú de aplicaciones de XFCE.

Para ejecutar desde el fuente, instalá `python3`, `python3-gi` y `gir1.2-gtk-3.0`. Después ejecutá `/usr/bin/python3 duplicate-folder-finder.py`.

## Uso

1. Agregá una o varias raíces y pulsá **Buscar**. Si elegís `/DIRECTORIO`, la búsqueda examina los nombres de sus carpetas inmediatas. Para comparar el contenido de otro nivel, agregá esa carpeta como raíz. Activá **Ignorar mayúsculas** para agrupar nombres como `Fotos` y `fotos`.
2. Seleccioná una fila de carpeta o un encabezado para elegir todas las carpetas del grupo.
3. **Mover** coloca cada carpeta dentro del destino. **Fusionar** mueve su contenido al destino y deja en el origen las entradas con conflicto. **Enviar a papelera** usa la papelera del sistema.
4. **Exportar CSV** guarda los resultados de la búsqueda. Los bytes de nombres que no se pueden representar en UTF-8 aparecen escapados en la interfaz y en el CSV. Las columnas **Bytes** y **Archivos** quedan vacías porque la búsqueda solo lee el primer nivel.

Entre sistemas de archivos, se completa la copia antes de retirar el original a la papelera. Si la papelera no está disponible para ese volumen, quedan ambas carpetas y se muestra un aviso. Una fusión puede avanzar por entradas antes de encontrar un conflicto o un error.

## Compilar el DEB

```sh
sh ./build-deb.sh
/usr/bin/python3 -m unittest discover -s tests -v
```

El script usa `dpkg-deb` y genera el paquete en `dist/`. Se puede pasar otro directorio de salida como primer argumento.
