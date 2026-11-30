# Duplicate Folder Finder

## 0.1.2 — 2026-11-30

- La búsqueda compara únicamente las carpetas inmediatas de cada raíz seleccionada. La lista muestra el nombre y la ruta. Las columnas **Bytes** y **Archivos** del CSV se conservan vacías porque calcular esos totales requiere recorrer niveles más profundos.

## 0.1.1 — 2026-11-30

- La búsqueda conserva la agrupación por nombre, la opción de ignorar mayúsculas y el conteo recursivo de archivos y bytes. Se puede cancelar durante el recorrido. Los errores de lectura y las cancelaciones marcan la búsqueda como parcial.
- Mover, fusionar y enviar a la papelera vuelven a validar la identidad del origen. Las operaciones sobre directorios se ejecutan en segundo plano.
- El movimiento rechaza destinos existentes y selecciones que producirían el mismo destino. Los traslados entre sistemas de archivos publican una copia completa antes de enviar el original a la papelera. Si la papelera falla, se conservan ambos y se informa el resultado.
- La fusión conserva los archivos que chocan en el origen, informa los conflictos y retira las carpetas que quedaron vacías. Los enlaces simbólicos se tratan como entradas y no se recorren.
- La exportación CSV se prepara primero en un temporal y solo después se publica en el destino. Conserva las columnas y UTF-8 con BOM. Ante nombres con prefijos que pueden interpretarse como fórmulas, agrega un apóstrofo inicial.
- El paquete mantiene el comando `duplicate-folder-finder` y la entrada del menú de XFCE.

## 0.1.0 alfa

- Primera versión para Debian con Python 3 y GTK 3. Busca carpetas homónimas debajo de varias raíces, calcula tamaños y archivos recursivamente, permite abrir, mover, fusionar, enviar a la papelera y exportar resultados a CSV.
