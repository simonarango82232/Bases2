"""Agente 1c - Correccion con Gemini dentro de un ciclo de reintentos."""
import re

from app.agents import llm
from app.db.relacional import MOTORES

SISTEMA = ("Eres un DBA experto. Corriges scripts SQL con errores de sintaxis y de semantica para que se ejecuten "
           "sin fallos en el motor indicado. Respondes unicamente con el script SQL completo corregido.")


def _prompt(script, dialecto, errores, anteriores):
    lineas = []
    for e in errores[:25]:
        lineas.append("- Sentencia #%s [%s]: %s\n    SQL: %s" % (e["sentencia"], e["origen"], e["mensaje"],
                                                              " ".join(e["sql"].split())[:200]))
    previos = ""
    if anteriores:
        previos = "\nIntentos anteriores que siguieron fallando (no repitas lo mismo):\n" + "\n".join(
            "- " + a for a in anteriores[-3:])
    return (
        "Motor de destino: %s.\n"
        "Reglas:\n"
        "1. Corrige TODOS los errores (comas o parentesis faltantes, palabras mal escritas, tipos invalidos, "
        "claves foraneas hacia tablas o columnas que no existen, orden incorrecto de creacion de tablas, "
        "tipos incompatibles entre FK y PK, sintaxis de otro motor).\n"
        "2. Conserva nombres de tablas y columnas, la intencion del modelo y los comentarios. No borres tablas.\n"
        "3. No cambies de motor y no inventes datos de ejemplo.\n"
        "4. Devuelve SOLO el script completo, sin explicaciones ni bloques markdown.\n\n"
        "Errores detectados:\n%s%s\n\nScript:\n%s" % (MOTORES[dialecto], "\n".join(lineas), previos, script))


def _quitar_markdown(txt):
    m = re.search(r"```(?:sql)?\s*\n(.*?)```", txt, re.S | re.I)
    return (m.group(1) if m else txt).strip() + "\n"


def corregir_script(script, dialecto, errores, anteriores=()):
    texto, modelo = llm.generar(_prompt(script, dialecto, errores, list(anteriores)), SISTEMA)
    corregido = _quitar_markdown(texto)
    if len(corregido) < 20 or "CREATE" not in corregido.upper():
        raise llm.ErrorLLM("Gemini devolvio algo que no parece un script SQL.")
    return corregido, modelo
