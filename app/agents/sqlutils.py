"""Utilidades comunes sobre scripts SQL."""
import re

import sqlparse

from app.agents.detector import limpiar_sql


def dividir_sentencias(script):
    res = []
    for s in sqlparse.split(script):
        s = s.strip()
        if not s:
            continue
        if not limpiar_sql(s).strip().strip(";").strip():
            continue  # solo comentarios
        res.append(s)
    return res


def primera_palabra(sentencia):
    m = re.match(r"\s*([A-Za-z_\\]+)", limpiar_sql(sentencia))
    return m.group(1).upper() if m else ""


_CONTROL = {"BEGIN", "COMMIT", "ROLLBACK", "END", "START", "DELIMITER", "USE", "\\C", "\\CONNECT"}


def omitir_en_prueba(sentencia, dialecto):
    """Sentencias que administran la base (la gestiona el agente) o la transaccion."""
    p = primera_palabra(sentencia)
    if p in _CONTROL:
        return True
    limpio = limpiar_sql(sentencia).strip().upper()
    if re.match(r"(CREATE|DROP)\s+DATABASE\b", limpio):
        return True
    if dialecto == "mysql" and re.match(r"(CREATE|DROP)\s+SCHEMA\b", limpio):
        return True
    return False


def es_ddl(sentencia):
    return primera_palabra(sentencia) in {"CREATE", "ALTER", "DROP", "COMMENT", "RENAME"}
