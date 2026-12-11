"""Capa de conexion a los motores relacionales (PostgreSQL y MySQL) que corren en Docker."""
import uuid

import psycopg2
import psycopg2.extras
import pymysql
import pymysql.cursors

from app.config import cfg, cfg_int

SANDBOX = "poli_sandbox"
MOTORES = {"mysql": "MySQL", "postgresql": "PostgreSQL"}
SQLGLOT = {"mysql": "mysql", "postgresql": "postgres"}


class ErrorConexion(Exception):
    pass


def descripcion(dialecto):
    if dialecto == "postgresql":
        return "PostgreSQL en %s:%s" % (cfg("POSTGRES_HOST", "localhost"), cfg("POSTGRES_PORT", "5433"))
    return "MySQL en %s:%s" % (cfg("MYSQL_HOST", "127.0.0.1"), cfg("MYSQL_PORT", "3307"))


def conectar(dialecto, base=None, autocommit=False):
    try:
        if dialecto == "postgresql":
            kw = dict(host=cfg("POSTGRES_HOST", "localhost"), port=cfg_int("POSTGRES_PORT", 5433),
                      user=cfg("POSTGRES_USER", "postgres"), dbname=base or "postgres",
                      connect_timeout=5, cursor_factory=psycopg2.extras.RealDictCursor)
            if cfg("POSTGRES_PASSWORD"):
                kw["password"] = cfg("POSTGRES_PASSWORD")
            c = psycopg2.connect(**kw)
            c.autocommit = autocommit
            return c
        return pymysql.connect(host=cfg("MYSQL_HOST", "127.0.0.1"), port=cfg_int("MYSQL_PORT", 3307),
                               user=cfg("MYSQL_USER", "root"), password=cfg("MYSQL_PASSWORD"),
                               database=base, autocommit=autocommit, charset="utf8mb4",
                               connect_timeout=5, cursorclass=pymysql.cursors.DictCursor)
    except Exception as e:
        raise ErrorConexion("No pude conectar con %s (%s). Revisa que el contenedor este arriba: "
                            "docker compose up -d" % (descripcion(dialecto), str(e).strip().splitlines()[0])) from e


def q(dialecto, ident):
    """Cita un identificador segun el motor."""
    if dialecto == "mysql":
        return "`" + ident.replace("`", "``") + "`"
    return '"' + ident.replace('"', '""') + '"'


def consultar(conn, sql, params=None):
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        return [{k.lower(): v for k, v in fila.items()} for fila in cur.fetchall()]
    finally:
        cur.close()


def leer_tabla(conn, dialecto, tabla):
    return consultar(conn, "SELECT * FROM " + q(dialecto, tabla))


def recrear_sandbox(dialecto):
    """Borra y crea la base de datos de trabajo (poli_sandbox) en el contenedor."""
    conn = conectar(dialecto, autocommit=True)
    try:
        cur = conn.cursor()
        if dialecto == "postgresql":
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname=%s AND pid<>pg_backend_pid()", (SANDBOX,))
            cur.execute('DROP DATABASE IF EXISTS "%s"' % SANDBOX)
            cur.execute('CREATE DATABASE "%s"' % SANDBOX)
        else:
            cur.execute("DROP DATABASE IF EXISTS `%s`" % SANDBOX)
            cur.execute("CREATE DATABASE `%s` CHARACTER SET utf8mb4" % SANDBOX)
    finally:
        conn.close()


def nombre_temporal():
    return "val_" + uuid.uuid4().hex[:10]


def servicio_ok(nombre):
    """Chequeo rapido de que un servicio responde (para el semaforo de la interfaz)."""
    try:
        if nombre in ("postgresql", "mysql"):
            conectar(nombre).close()
        elif nombre == "mongo":
            from app.db.nosql import mongo_cliente
            mongo_cliente().admin.command("ping")
        elif nombre == "cassandra":
            from app.db.nosql import cassandra_sesion
            s = cassandra_sesion()
            s.cluster.shutdown()
        elif nombre == "neo4j":
            from app.db.nosql import neo4j_driver
            d = neo4j_driver()
            d.verify_connectivity()
            d.close()
        return True, ""
    except Exception as e:
        return False, str(e).strip().splitlines()[0][:120] if str(e).strip() else type(e).__name__
