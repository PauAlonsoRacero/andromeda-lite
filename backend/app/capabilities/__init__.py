"""capabilities — enrutado de capacidades (skills, plugins, herramientas MCP, subagentes, flujos). Maestro de routing r2 (AND-309…330).

Pipeline (cada fase SOLO puede estrechar el conjunto):
  observar → filtros duros (filters) → recuperación híbrida (retrieval) → verificación (verifier) → decisión de tres estados
  (decision) → requisitos del modelo → entrega (auto / bajo demanda) → divulgación progresiva.
Todo es local, determinista y se prueba con embebedores falsos. Nada instala dependencias ni llama a servicios externos.
"""
