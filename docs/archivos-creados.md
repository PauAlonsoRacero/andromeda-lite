# Archivos creados: verlos y abrirlos

## Por qué no se veían

1. En Code la interfaz quitaba las tarjetas a propósito, durante la respuesta y al terminar.
2. La ruta se buscaba en la carpeta de trabajo y no en la de Code: error 404, u otro archivo con el mismo nombre.
3. El hilo solo guardaba el texto del agente.
4. Presentaciones, copias, imágenes, archivos hechos por comandos y artefactos no avisaban de que habían creado algo.
5. Un fallo a mitad de la tarea borraba las tarjetas de lo ya creado.
6. Las portadas de Word, PDF, Excel y PowerPoint llevaban `X-Frame-Options: DENY`, y las páginas web no podían cargar su CSS dentro del iframe aislado.

## Contrato

Evento `output_created`:

| Campo | Qué es |
|---|---|
| `path`, `format`, `size` | El archivo, relativo a su carpeta |
| `folder` | Id de la carpeta de Code (solo en Code y en hilos) |
| `project` | Id del proyecto (solo en chats de proyecto) |
| `op: "edited"` | Ya existía y se retocó. Solo se avisa de documentos, páginas, hojas e imágenes |
| `artifact`, `title` | Artefacto del estudio: no tiene `path` |

Una herramienta nueva que cree archivos llama a `note_output(ctx, path, size)` (o `note_artifact`) de `execution/tools.py`. No tiene que indicar la carpeta: la añade el bucle.

Hilos: `message.data.files` es la lista final del turno (`collect_files`), sin lo que se movió o borró después. Máximo 40.

Interfaz: `<FileCards files={…} />` pinta la lista. `convPlace()` da la carpeta de la conversación abierta.

## Seguridad

- Todo pasa por `_resolve_inside` y por el filtro de archivos sensibles. Una carpeta de Code desconocida da 404; nunca se sustituye por otra.
- El iframe sigue aislado, sin scripts salvo permiso. El CSS y las imágenes relativas se incrustan en el servidor (`core/preview_inline.py`) en vez de relajar `Cross-Origin-Resource-Policy`.
- Tope de 4 MB por recurso y 16 MB por página.

## Límites

- En Code la vista previa es de solo lectura: se edita en el panel Archivos.
- Las respuestas de Code anteriores a esta versión no recuperan sus tarjetas, porque no se guardaron.
- Un comando avisa de documentos, páginas, hojas e imágenes (12 como mucho), no del código ni de lo que haya en `build` o `dist`.
