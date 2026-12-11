"""Agente 2 - Inspecciona el catalogo REAL del motor (information_schema) y arma el mapa de tablas/PK/FK."""
from collections import defaultdict

from app.db import relacional as rel

_TIPOS = {
    "tinyint": "tinyint", "smallint": "smallint", "int": "int", "integer": "int", "mediumint": "int",
    "bigint": "bigint", "year": "int", "decimal": "decimal", "numeric": "decimal", "float": "float",
    "real": "float", "double": "double", "double precision": "double",
    "varchar": "text", "character varying": "text", "char": "text", "character": "text", "text": "text",
    "tinytext": "text", "mediumtext": "text", "longtext": "text", "citext": "text", "name": "text",
    "boolean": "bool", "bool": "bool", "bit": "bool",
    "date": "date", "datetime": "timestamp", "timestamp": "timestamp",
    "timestamp without time zone": "timestamp", "timestamp with time zone": "timestamp",
    "time": "time", "time without time zone": "time", "time with time zone": "time",
    "uuid": "uuid", "json": "json", "jsonb": "json",
    "blob": "blob", "tinyblob": "blob", "mediumblob": "blob", "longblob": "blob", "binary": "blob",
    "varbinary": "blob", "bytea": "blob", "enum": "enum", "user-defined": "enum",
}


def normalizar_tipo(dialecto, data_type, column_type=""):
    t, ct = (data_type or "").lower(), (column_type or "").lower()
    if dialecto == "mysql" and t == "tinyint" and ct.startswith("tinyint(1)"):
        return "bool"
    return _TIPOS.get(t, "text")


def inspeccionar(dialecto):
    conn = rel.conectar(dialecto, rel.SANDBOX, autocommit=True)
    try:
        return _pg(conn) if dialecto == "postgresql" else _my(conn)
    finally:
        conn.close()


def _armar(dialecto, columnas, unicos, fks, checks, enums=None):
    tablas = {}
    for c in columnas:
        t = tablas.setdefault(c["table_name"], {"columns": [], "pk": [], "fks": [], "uniques": [], "checks": []})
        if dialecto == "postgresql":
            tipo = normalizar_tipo(dialecto, c["data_type"])
            auto = (c["column_default"] or "").startswith("nextval(") or c["is_identity"] == "YES" \
                or c["is_generated"] == "ALWAYS"
            lista_enum = (enums or {}).get(c["udt_name"]) if tipo == "enum" else None
            sin = False
            tipo_crudo = c["udt_name"] if c["data_type"] in ("USER-DEFINED", "ARRAY") else c["data_type"]
        else:
            tipo = normalizar_tipo(dialecto, c["data_type"], c["column_type"])
            auto = "auto_increment" in (c["extra"] or "").lower() or "generated" in (c["extra"] or "").lower()
            ct = c["column_type"] or ""
            lista_enum = None
            if tipo == "enum":
                lista_enum = [x.strip("'") for x in ct[ct.find("(") + 1:ct.rfind(")")].split("','")]
            sin = "unsigned" in ct.lower()
            tipo_crudo = ct
        t["columns"].append({
            "name": c["column_name"], "tipo": tipo, "tipo_crudo": tipo_crudo,
            "nullable": c["is_nullable"] == "YES", "default": c["column_default"], "auto": bool(auto),
            "longitud": c.get("longitud"), "precision": c.get("numeric_precision"),
            "escala": c.get("numeric_scale"), "enum": lista_enum, "unsigned": sin})
    for (tabla, _n, tipo), cols in unicos.items():
        if tabla not in tablas:
            continue
        if tipo == "PRIMARY KEY":
            tablas[tabla]["pk"] = cols
        else:
            tablas[tabla]["uniques"].append(cols)
    for (tabla, nombre), d in fks.items():
        if tabla in tablas:
            tablas[tabla]["fks"].append({"name": nombre, "cols": d["cols"], "ref_table": d["ref_table"],
                                         "ref_cols": d["ref_cols"]})
    for tabla, nombre, clausula in checks:
        if tabla in tablas:
            tablas[tabla]["checks"].append({"name": nombre, "clause": clausula})
    return {"dialecto": dialecto, "base": rel.SANDBOX, "tables": tablas}


def _agrupar_unicos(filas):
    d = defaultdict(list)
    for f in filas:
        d[(f["table_name"], f["constraint_name"], f["constraint_type"])].append(f["column_name"])
    return d


def _agrupar_fks(filas):
    d = {}
    for f in filas:
        x = d.setdefault((f["table_name"], f["constraint_name"]),
                         {"cols": [], "ref_cols": [], "ref_table": f["ref_table"]})
        x["cols"].append(f["column_name"])
        x["ref_cols"].append(f["ref_column"])
    return d


def _pg(conn):
    esq = "public"
    cols = rel.consultar(conn, """
        SELECT c.table_name, c.column_name, c.data_type, c.udt_name, c.is_nullable, c.column_default,
               c.character_maximum_length AS longitud, c.numeric_precision, c.numeric_scale,
               c.is_identity, c.is_generated
        FROM information_schema.columns c
        JOIN information_schema.tables t ON t.table_schema=c.table_schema AND t.table_name=c.table_name
        WHERE c.table_schema=%s AND t.table_type='BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position""", (esq,))
    uni = rel.consultar(conn, """
        SELECT tc.table_name, tc.constraint_name, tc.constraint_type, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_name=tc.constraint_name AND kcu.constraint_schema=tc.constraint_schema
         AND kcu.table_name=tc.table_name
        WHERE tc.table_schema=%s AND tc.constraint_type IN ('PRIMARY KEY','UNIQUE')
        ORDER BY tc.table_name, tc.constraint_name, kcu.ordinal_position""", (esq,))
    # En PostgreSQL los nombres de constraint solo son unicos por tabla; para FKs compuestas pg_constraint es exacto.
    fks = rel.consultar(conn, """
        SELECT con.conname AS constraint_name, cl.relname AS table_name, a.attname AS column_name,
               ra.attname AS ref_column, rcl.relname AS ref_table
        FROM pg_constraint con
        JOIN pg_class cl ON cl.oid=con.conrelid
        JOIN pg_namespace n ON n.oid=cl.relnamespace
        JOIN pg_class rcl ON rcl.oid=con.confrelid
        CROSS JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS u(k, rk, ord)
        JOIN pg_attribute a ON a.attrelid=con.conrelid AND a.attnum=u.k
        JOIN pg_attribute ra ON ra.attrelid=con.confrelid AND ra.attnum=u.rk
        WHERE con.contype='f' AND n.nspname=%s ORDER BY con.conname, u.ord""", (esq,))
    chk = rel.consultar(conn, """
        SELECT tc.table_name, cc.constraint_name, cc.check_clause
        FROM information_schema.check_constraints cc
        JOIN information_schema.table_constraints tc
          ON tc.constraint_name=cc.constraint_name AND tc.constraint_schema=cc.constraint_schema
        WHERE tc.table_schema=%s AND tc.constraint_type='CHECK'""", (esq,))
    checks = [(r["table_name"], r["constraint_name"], r["check_clause"]) for r in chk
              if " IS NOT NULL" not in r["check_clause"].upper()]
    en = rel.consultar(conn, "SELECT t.typname, e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid=e.enumtypid "
                             "ORDER BY t.typname, e.enumsortorder")
    enums = defaultdict(list)
    for r in en:
        enums[r["typname"]].append(r["enumlabel"])
    return _armar("postgresql", cols, _agrupar_unicos(uni), _agrupar_fks(fks), checks, enums)


def _my(conn):
    cols = rel.consultar(conn, """
        SELECT c.TABLE_NAME AS table_name, c.COLUMN_NAME AS column_name, c.DATA_TYPE AS data_type,
               c.COLUMN_TYPE AS column_type, c.IS_NULLABLE AS is_nullable, c.COLUMN_DEFAULT AS column_default,
               c.CHARACTER_MAXIMUM_LENGTH AS longitud, c.NUMERIC_PRECISION AS numeric_precision,
               c.NUMERIC_SCALE AS numeric_scale, c.EXTRA AS extra
        FROM information_schema.COLUMNS c
        JOIN information_schema.TABLES t ON t.TABLE_SCHEMA=c.TABLE_SCHEMA AND t.TABLE_NAME=c.TABLE_NAME
        WHERE c.TABLE_SCHEMA=DATABASE() AND t.TABLE_TYPE='BASE TABLE'
        ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION""")
    uni = rel.consultar(conn, """
        SELECT tc.TABLE_NAME AS table_name, tc.CONSTRAINT_NAME AS constraint_name,
               tc.CONSTRAINT_TYPE AS constraint_type, k.COLUMN_NAME AS column_name
        FROM information_schema.TABLE_CONSTRAINTS tc
        JOIN information_schema.KEY_COLUMN_USAGE k
          ON k.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND k.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
         AND k.TABLE_NAME=tc.TABLE_NAME
        WHERE tc.TABLE_SCHEMA=DATABASE() AND tc.CONSTRAINT_TYPE IN ('PRIMARY KEY','UNIQUE')
        ORDER BY tc.TABLE_NAME, tc.CONSTRAINT_NAME, k.ORDINAL_POSITION""")
    fks = rel.consultar(conn, """
        SELECT TABLE_NAME AS table_name, CONSTRAINT_NAME AS constraint_name, COLUMN_NAME AS column_name,
               REFERENCED_TABLE_NAME AS ref_table, REFERENCED_COLUMN_NAME AS ref_column
        FROM information_schema.KEY_COLUMN_USAGE
        WHERE TABLE_SCHEMA=DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL
        ORDER BY TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION""")
    checks = []
    try:
        chk = rel.consultar(conn, """
            SELECT tc.TABLE_NAME AS table_name, cc.CONSTRAINT_NAME AS constraint_name,
                   cc.CHECK_CLAUSE AS check_clause
            FROM information_schema.TABLE_CONSTRAINTS tc
            JOIN information_schema.CHECK_CONSTRAINTS cc
              ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
            WHERE tc.TABLE_SCHEMA=DATABASE() AND tc.CONSTRAINT_TYPE='CHECK'""")
        checks = [(r["table_name"], r["constraint_name"], r["check_clause"]) for r in chk]
    except Exception:
        pass
    return _armar("mysql", cols, _agrupar_unicos(uni), _agrupar_fks(fks), checks)


def resumen_texto(cat):
    lineas = []
    for nombre, t in cat["tables"].items():
        lineas.append("%s  (PK: %s)" % (nombre, ", ".join(t["pk"]) or "-"))
        for fk in t["fks"]:
            lineas.append("    FK %s -> %s(%s)" % (", ".join(fk["cols"]), fk["ref_table"], ", ".join(fk["ref_cols"])))
    return "\n".join(lineas)


def clasificar(cat):
    """Util para los agentes NoSQL: tablas puente (N:M), referenciadas, etc."""
    tablas = cat["tables"]
    referenciada_por = defaultdict(set)
    for n, t in tablas.items():
        for fk in t["fks"]:
            if fk["ref_table"] != n:
                referenciada_por[fk["ref_table"]].add(n)
    puentes = {}
    for n, t in tablas.items():
        fk_cols = {c for fk in t["fks"] for c in fk["cols"]}
        if len(t["fks"]) >= 2 and t["pk"] and set(t["pk"]) <= fk_cols:
            extras = [c["name"] for c in t["columns"] if c["name"] not in fk_cols]
            puentes[n] = extras
        elif len(t["fks"]) == 2 and not t["pk"] and all(c["name"] in fk_cols for c in t["columns"]):
            puentes[n] = []
    return {"referenciada_por": referenciada_por, "puentes": puentes}
