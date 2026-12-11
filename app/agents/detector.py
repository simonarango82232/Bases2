"""Agente 1a - Deteccion estricta del dialecto.

Antes de puntuar se eliminan comentarios y literales de texto: una palabra como AUTO_INCREMENT dentro de un
comentario o de un string NO debe contar como evidencia del motor.
"""
import re
from dataclasses import dataclass, field

import sqlglot

from app.db.relacional import SQLGLOT


def limpiar_sql(texto):
    """Quita comentarios (--, #, /* */) y contenido de literales ('...', $$...$$, "..." y `...`)."""
    out, i, n = [], 0, len(texto)
    while i < n:
        c = texto[i]
        nx = texto[i + 1] if i + 1 < n else ""
        if c == "-" and nx == "-":
            j = texto.find("\n", i)
            i = n if j == -1 else j
            continue
        if c == "#" and (i == 0 or not texto[i - 1].isalnum()) and nx not in (">", "-"):
            j = texto.find("\n", i)
            i = n if j == -1 else j
            continue
        if c == "/" and nx == "*":
            j = texto.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.append(" /*!*/ " if texto[i:j].startswith("/*!") else " ")
            i = j
            continue
        if c == "'":
            j = _fin_literal(texto, i, True)
            if j is None:
                j = _fin_literal(texto, i, False)
            if j is None:
                j = n
            out.append(" '' ")
            i = j + 1
            continue
        if c in ('"', "`"):
            j = i + 1
            while j < n:
                if texto[j] == c:
                    if j + 1 < n and texto[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            out.append(' %s_%s ' % (c, c))
            i = j + 1
            continue
        if c == "$":
            m = re.match(r"\$([A-Za-z_]\w*)?\$", texto[i:])
            if m and (i == 0 or not (texto[i - 1].isalnum() or texto[i - 1] == "_")):
                cierre = texto.find(m.group(0), i + len(m.group(0)))
                if cierre != -1:
                    out.append(" $$ ")
                    i = cierre + len(m.group(0))
                    continue
        out.append(c)
        i += 1
    return "".join(out)


def _fin_literal(texto, i, con_escape):
    n, j = len(texto), i + 1
    while j < n:
        if con_escape and texto[j] == "\\":
            j += 2
            continue
        if texto[j] == "'":
            if j + 1 < n and texto[j + 1] == "'":
                j += 2
                continue
            return j
        j += 1
    return None


# (motor, nombre legible, regex, peso)
_P = [
    ("mysql", "AUTO_INCREMENT", r"\bAUTO_INCREMENT\b", 4),
    ("mysql", "ENGINE=", r"\bENGINE\s*=", 3),
    ("mysql", "Identificadores con `acentos graves`", r"`_`", 3),
    ("mysql", "UNSIGNED / ZEROFILL", r"\b(UNSIGNED|ZEROFILL)\b", 3),
    ("mysql", "TINYINT / MEDIUMINT", r"\b(TINYINT|MEDIUMINT)\b", 2),
    ("mysql", "MEDIUMTEXT / LONGTEXT", r"\b(MEDIUMTEXT|LONGTEXT|TINYTEXT)\b", 3),
    ("mysql", "DATETIME", r"\bDATETIME\b", 2),
    ("mysql", "ENUM(...) en columna", r"(?<!AS\s)\bENUM\s*\(", 2),
    ("mysql", "CHARSET / CHARACTER SET / COLLATE", r"\b(CHARSET|CHARACTER\s+SET|COLLATE)\b", 2),
    ("mysql", "INT(n) con ancho de pantalla", r"\b(TINYINT|SMALLINT|MEDIUMINT|INT|BIGINT)\s*\(\s*\d+\s*\)", 2),
    ("mysql", "UNIQUE KEY / KEY nombre (...)", r"\b(UNIQUE\s+KEY|KEY\s+\w+\s*\()", 2),
    ("mysql", "ON UPDATE CURRENT_TIMESTAMP", r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP\b", 3),
    ("mysql", "DELIMITER", r"\bDELIMITER\b", 3),
    ("mysql", "Comentario condicional /*! */", r"/\*!\*/", 3),
    ("mysql", "USE basedatos", r"(?im)^\s*USE\s+\w+", 1),
    ("postgresql", "SERIAL / BIGSERIAL", r"\b(SMALL|BIG)?SERIAL\b", 4),
    ("postgresql", "Casts ::tipo", r"::\s*\w+", 3),
    ("postgresql", "RETURNING", r"\bRETURNING\b", 2),
    ("postgresql", "TIMESTAMPTZ / WITH TIME ZONE", r"\b(TIMESTAMPTZ|WITH(OUT)?\s+TIME\s+ZONE)\b", 3),
    ("postgresql", "CREATE EXTENSION", r"\bCREATE\s+EXTENSION\b", 4),
    ("postgresql", "JSONB", r"\bJSONB\b", 3),
    ("postgresql", "Cuerpo entre $$ ... $$", r"\$\$", 3),
    ("postgresql", "Arreglos tipo[]", r"\b\w+\s*\[\s*\]", 3),
    ("postgresql", "GENERATED ... AS IDENTITY", r"\bGENERATED\s+(ALWAYS|BY\s+DEFAULT)\s+AS\s+IDENTITY\b", 3),
    ("postgresql", "BYTEA", r"\bBYTEA\b", 3),
    ("postgresql", "UUID", r"\bUUID\b", 2),
    ("postgresql", "CREATE TYPE / SEQUENCE", r"\bCREATE\s+(TYPE|SEQUENCE)\b", 3),
    ("postgresql", "CHARACTER VARYING / DOUBLE PRECISION", r"\b(CHARACTER\s+VARYING|DOUBLE\s+PRECISION)\b", 2),
    ("postgresql", "COMMENT ON", r"\bCOMMENT\s+ON\b", 3),
    ("postgresql", "plpgsql", r"\bPLPGSQL\b", 4),
    ("postgresql", "ILIKE", r"\bILIKE\b", 3),
    ("postgresql", "SET search_path / esquema public.", r"(\bSET\s+search_path\b|\bpublic\s*\.)", 3),
    ("postgresql", "BOOLEAN", r"\bBOOLEAN\b", 1),
    ("postgresql", 'Identificadores entre "comillas"', r'"_"', 1),
]
PATRONES = [(m, n, re.compile(r, re.I), p) for m, n, r, p in _P]
TOPE_OCURRENCIAS = 3  # una misma palabra repetida 20 veces no debe dominar


@dataclass
class Deteccion:
    dialecto: str
    puntajes: dict
    patrones: list = field(default_factory=list)
    margen: int = 0
    ambiguo: bool = False
    caracteres_descartados: int = 0

    def como_dict(self):
        return self.__dict__.copy()


def _errores_sqlglot(script, dialecto):
    from app.agents.sqlutils import dividir_sentencias
    malos = 0
    for s in dividir_sentencias(script):
        try:
            sqlglot.parse(s, read=SQLGLOT[dialecto])
        except Exception:
            malos += 1
    return malos


def detectar_dialecto(script):
    limpio = limpiar_sql(script)
    puntajes = {"mysql": 0, "postgresql": 0}
    patrones = []
    for motor, nombre, rx, peso in PATRONES:
        n = len(rx.findall(limpio))
        if n:
            sub = peso * min(n, TOPE_OCURRENCIAS)
            puntajes[motor] += sub
            patrones.append({"motor": motor, "patron": nombre, "ocurrencias": n, "peso": peso, "subtotal": sub})
    patrones.sort(key=lambda p: -p["subtotal"])
    margen = abs(puntajes["mysql"] - puntajes["postgresql"])
    if margen == 0:  # empate: gana el motor con el que sqlglot encuentra menos errores
        e_my, e_pg = _errores_sqlglot(script, "mysql"), _errores_sqlglot(script, "postgresql")
        dialecto = "mysql" if e_my < e_pg else "postgresql"
    else:
        dialecto = max(puntajes, key=puntajes.get)
    return Deteccion(dialecto, puntajes, patrones, margen, margen < 4,
                     max(0, len(script) - len(limpio)))
