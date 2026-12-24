# REL-02 · Puerta de lanzamiento (18-nov-2026)

`python scripts/release_gate.py` evalúa diez condiciones y escribe `release-gate-report.json` (versión, commit, fecha y, por condición, estado, motivo y segundos). Sale con 1 si la puerta queda cerrada. El workflow de release la ejecuta antes de publicar, sin `continue-on-error` ni `--allow-pending`, y adjunta el informe a la release.

| Id | Qué exige | Cómo lo comprueba |
|---|---|---|
| `suites` | Evaluaciones P52 en verde | las ejecuta |
| `regresiones` | 0 filas «Regresión» en `docs/STATE.md` | lee el archivo |
| `ollama` | Calidad y tool calling con modelos reales | **pendiente por naturaleza** (necesita Ollama): bloquea salvo `--allow-pending` o exención |
| `os` | Pruebas en verde en Linux, macOS y Windows **para este commit** | evidencia `tests-<so>.json` subida por cada job |
| `seguridad` | bandit sin medios ni altos | ejecuta bandit; informe ilegible = fallo |
| `dependencias` | pip-audit en los 4 locks y `npm audit` sin altos | los ejecuta; sin red = fallo |
| `visual` | Diseño 1.0/1.1 congelado y líneas base | `design_freeze --check` y `test_v10_vis01` |
| `presupuestos` | Tamaño del frontend y presupuestos de contexto | `test_v10_vis11_i18n`, `test_v10_har02_contexto` |
| `documentacion` | Enlaces, imágenes y versión coherentes; etiqueta = `VERSION` | `scripts/check_docs.py` |
| `firmados` | `SHA256SUMS` firmado y verificado; instaladores de Windows y macOS firmados | `release_artifacts.verificar` + `release-status.json` |

Estados: `ok`, `fail`, `pending`, `waived`. **Sin anulaciones silenciosas:** ninguna variable de entorno abre la puerta. Una condición solo se exime con una entrada de `docs/releases/waivers.json` (procedimiento completo en [docs/releases/README-waivers.md](../releases/README-waivers.md)).

**Esquema de una exención** (todos los campos obligatorios salvo el último): `id`, `check`, `version` (exacta), `reason` (≥ 20 caracteres), `owner` (`mantenedor`), `created`, `expires` (AAAA-MM-DD, posterior a `created` y a ≤ 180 días de ella), `removal_condition` y, opcional, `expires_at_version`. El verificador (`cargar_exenciones` / `validar_exencion`) **rechaza** —no la aplica y avisa— una exención incompleta, sin motivo, sin responsable, sin caducidad, caducada (por fecha o por versión), de otra versión, de un chequeo desconocido, de `seguridad` o `regresiones` (no eximibles), con `id` repetido o dos para el mismo chequeo; y un archivo que no es JSON no exime nada. Una exención aplicada se imprime con el resultado real, queda en `release-gate-report.json` (`exencion` con responsable, caducidad y condición de retirada) y se añade a las notas de la release. `python scripts/release_gate.py --verify-waivers` valida el archivo sin ejecutar nada.

**1.2.0:** `docs/releases/waivers.json` lleva `W-1.2.0-firmados` (firma de código y certificados de Windows/Apple no disponibles, clave de `SHA256SUMS` sin crear) y `W-1.2.0-ollama` (necesita un Ollama real), ambas del `mantenedor`, caducan el 2027-03-31 o en la 1.3.0 y no se renuevan. Los pasos manuales del propietario (reporte privado de vulnerabilidades, clave y certificados como secretos de Actions) están en [docs/releases/CHECKLIST-primera-release.md](../releases/CHECKLIST-primera-release.md).

Pruebas: `tests/test_v10_rel02_puerta.py` (cada condición con un caso que falla y uno que pasa; las órdenes pesadas se sustituyen por un ejecutor falso). **Sin probar:** la ejecución completa en un runner real, y que `pip-audit`/`npm audit` funcionen con red (aquí no se ejecutaron). Con el archivo de exenciones vacío la primera release se bloquea por `firmados` y `ollama`; la 1.2.0 las lleva documentadas y con caducidad (arriba).
