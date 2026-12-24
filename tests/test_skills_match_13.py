"""Elección automática de skill (1.3): conjunto de 48 mensajes escritos a mano (ES/EN), con la skill esperada o ninguna.

Antes de 1.3 acertaba 27/43 (sin la skill de investigación). Dos causas: el índice devuelve fragmentos y una skill larga «empataba consigo misma»
(se descartaba por ambigua), y casi todo el vocabulario de activación estaba solo en español.
Ahora: se deduplica por skill, las raíces comunes a ≥4 skills no cuentan, una palabra de activación larga y exclusiva de
una skill vale doble y los activadores llevan también inglés. Es un conjunto pequeño y escrito por quien arregló el
matcher: sirve de regresión, no como medida de precisión real.
"""
from pathlib import Path

CASES = [
("Me sale un TypeError: 'NoneType' object is not subscriptable en mi script","debugging"),
("my python app crashes with a traceback when I click save","debugging"),
("¿por qué mi función devuelve un resultado incorrecto?","debugging"),
("Hazme flashcards de este tema: la fotosíntesis","flashcards-y-test"),
("necesito un test tipo examen con preguntas de opción múltiple sobre redes","flashcards-y-test"),
("make me a quiz to review the French revolution","flashcards-y-test"),
("Redacta un correo para mi jefe pidiendo vacaciones","redaccion-de-correo"),
("write an email to a client apologizing for the delay","redaccion-de-correo"),
("Resume este documento en 5 puntos","resumen-de-documento"),
("summarize this document for me","resumen-de-documento"),
("Revisa este código: def f(x): return x+1 y dime mejoras","code-review"),
("review my pull request, anything wrong?","code-review"),
("esta consulta SQL es lenta, ¿cómo la optimizo?","sql-optimization"),
("optimize this slow SQL query with joins","sql-optimization"),
("Hazme un plan de estudio para el examen de AWS en 6 semanas","plan-de-estudio"),
("create a study plan for my linear algebra exam","plan-de-estudio"),
("Enséñame qué es un puntero paso a paso, no me des la respuesta directa","aprendizaje-guiado"),
("refactoriza esta función, está muy larga y repetida","refactoring"),
("diseña la API REST para un sistema de reservas","api-design"),
("analiza este CSV de ventas y dime tendencias","data-analysis"),
("haz un gráfico de barras con las ventas por trimestre: T1 120, T2 150","graficos-en-la-respuesta"),
("plot a pie chart of my expenses: rent 800, food 300","graficos-en-la-respuesta"),
("tenemos una caída en producción, el servicio no responde","incident-response"),
("escribe la documentación técnica de este módulo","technical-writing"),
("investiga y hazme un informe breve con fuentes citadas sobre energía solar","investigacion-profunda"),
("hazme un informe breve con fuentes sobre energía solar","informe-breve-con-citas"),
("investiga a fondo cómo están las ayudas al alquiler en Cataluña","investigacion-profunda"),
("do a deep research on the best local LLM runtimes","investigacion-profunda"),
("hola","None"),
("gracias!","None"),
("qué hora es","None"),
("cuéntame un chiste","None"),
("cuál es la capital de Francia","None"),
("¿cuánto es 15 por 23?","None"),
("recomiéndame una película de ciencia ficción","None"),
("cómo está el tiempo en Barcelona hoy","None"),
("traduce 'good morning' al francés","None"),
("dame ideas para el nombre de mi proyecto","None"),
("explícame qué es la inflación","learning"),
("escribe un poema corto sobre el mar","None"),
("gracias por el correo de ayer","None"),
("what is the capital of Japan","None"),
("tell me a fun fact about octopuses","None"),
("ponme una canción tranquila","None"),
("cuántos días faltan para navidad","None"),
("how do I make a good espresso","None"),
("me siento un poco cansado hoy","None"),
("organiza mis ideas para la cena del sábado","None"),
]
CONOCIDOS = {"refactoriza esta función, está muy larga y repetida", "Revisa este código: def f(x): return x+1 y dime mejoras"}


def _reg():
    from app.skills.loader import SkillRegistry
    return SkillRegistry(Path(__file__).resolve().parent.parent / "config" / "skills")


def test_acierta_casi_todo_y_nunca_activa_de_mas():
    reg = _reg()
    fallos, falsos = [], []
    for prompt, esperada in CASES:
        got = reg.match(prompt, k=1)
        got = got[0].id if got else "None"
        if got != esperada:
            fallos.append((prompt, esperada, got))
            if esperada == "None":
                falsos.append((prompt, got))
    assert not falsos, f"activó una skill donde no tocaba: {falsos}"
    nuevos = [f for f in fallos if f[0] not in CONOCIDOS]
    assert not nuevos, nuevos
    assert len(CASES) - len(fallos) >= 46


def test_saludos_y_charla_no_activan_nada():
    reg = _reg()
    for p in ("hola", "gracias!", "ok vale", "buenos días", "qué tal estás"):
        assert reg.match(p, k=1) == [], p


def test_una_skill_larga_no_empata_consigo_misma():
    reg = _reg()
    assert reg.match("Hazme flashcards de este tema: la fotosíntesis", k=1)[0].id == "flashcards-y-test"


def test_una_skill_auto_false_no_quita_exclusividad_a_las_demas():
    """Regresión (Fase 9): `investigacion-profunda-local` comparte palabras con `investigacion-profunda`; al no activarse sola
    no debe contar como dueña de esas palabras ni en la exclusividad ni en las raíces comunes."""
    reg = _reg()
    assert "investigacion-profunda-local" not in {i for ids in reg._trigger_owners().values() for i in ids}
    got = reg.match("investiga y hazme un informe breve con fuentes citadas sobre energía solar", k=1)
    assert got and got[0].id == "investigacion-profunda"
