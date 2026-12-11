"""Agente 1b - Validacion estatica (sqlglot) y prueba real contra el contenedor, sin dejar rastro."""
import sqlglot

from app.agents.sqlutils import dividir_sentencias, es_ddl, omitir_en_prueba
from app.db import relacional as rel


def validar_estatico(script, dialecto):
    errores = []
    for idx, s in enumerate(dividir_sentencias(script), 1):
        try:
            sqlglot.parse(s, read=rel.SQLGLOT[dialecto])
        except Exception as e:
            msg = str(e).strip().splitlines()[0][:300]
            errores.append({"origen": "sqlglot", "sentencia": idx, "sql": s[:300], "mensaje": msg})
    return errores


def _msg(e):
    if hasattr(e, "diag") and getattr(e.diag, "message_primary", None):
        extra = ""
        if getattr(e.diag, "message_hint", None):
            extra = " | pista: " + e.diag.message_hint
        return e.diag.message_primary.strip() + extra
    if e.args and len(e.args) >= 2:
        return "(%s) %s" % (e.args[0], e.args[1])
    return str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__


def probar_en_motor(script, dialecto):
    """Ejecuta el script en el motor real.
    PostgreSQL: dentro de una transaccion con SAVEPOINT por sentencia y ROLLBACK final.
    MySQL: el DDL hace commit implicito, asi que se usa una base temporal que se borra al terminar."""
    sentencias = dividir_sentencias(script)
    errores, ejecutadas, omitidas = [], 0, 0
    if dialecto == "postgresql":
        conn = rel.conectar("postgresql", autocommit=False)
        cur = conn.cursor()
        try:
            for i, s in enumerate(sentencias, 1):
                if omitir_en_prueba(s, dialecto):
                    omitidas += 1
                    continue
                cur.execute("SAVEPOINT sp_prueba")
                try:
                    cur.execute(s)
                    cur.execute("RELEASE SAVEPOINT sp_prueba")
                    ejecutadas += 1
                except Exception as e:
                    errores.append({"origen": "motor", "sentencia": i, "sql": s[:300], "mensaje": _msg(e)})
                    cur.execute("ROLLBACK TO SAVEPOINT sp_prueba")
        finally:
            conn.rollback()
            conn.close()
    else:
        tmp = rel.nombre_temporal()
        conn = rel.conectar("mysql", autocommit=True)
        cur = conn.cursor()
        try:
            cur.execute("CREATE DATABASE `%s`" % tmp)
            cur.execute("USE `%s`" % tmp)
            for i, s in enumerate(sentencias, 1):
                if omitir_en_prueba(s, dialecto):
                    omitidas += 1
                    continue
                try:
                    cur.execute(s)
                    ejecutadas += 1
                except Exception as e:
                    errores.append({"origen": "motor", "sentencia": i, "sql": s[:300], "mensaje": _msg(e)})
        finally:
            try:
                cur.execute("DROP DATABASE IF EXISTS `%s`" % tmp)
            finally:
                conn.close()
    return {"errores": errores, "ejecutadas": ejecutadas, "omitidas": omitidas}


def materializar(script, dialecto, log=lambda m: None):
    """Fase 2: crea las tablas (solo DDL) en la base sandbox del contenedor."""
    rel.recrear_sandbox(dialecto)
    conn = rel.conectar(dialecto, rel.SANDBOX, autocommit=True)
    cur = conn.cursor()
    creadas = 0
    try:
        for s in dividir_sentencias(script):
            if omitir_en_prueba(s, dialecto) or not es_ddl(s):
                continue
            cur.execute(s)
            creadas += 1
    finally:
        conn.close()
    log("Sandbox '%s' creada en %s con %d sentencias DDL." % (rel.SANDBOX, rel.MOTORES[dialecto], creadas))
    return creadas
