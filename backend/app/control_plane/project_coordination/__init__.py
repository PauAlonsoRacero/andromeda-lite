"""core/coordinator — PMN-011..015: coordinador de proyecto OPT-IN sobre las primitivas existentes.

No crea un segundo scheduler ni un segundo motor de aprobación: la ejecución (dependencias, leases, fencing, efectos, revocación,
UNA generación local activa) vive en `agent.mas_tasks.TaskRepository`; el estado de los runs y sus aprobaciones, en
`core.runs.store.RunStore`; las aprobaciones de alcance humano, en `agent.mas_plan`. Aquí solo se persiste lo que faltaba (bandeja,
objetivo, aceptación, snapshot de contexto, propuestas de integración, continuidad) y se DERIVA el tablero.
Un mensaje al coordinador es un dato: nunca aprueba una acción de un worker.
"""
