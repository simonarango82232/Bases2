"""Agente 5 - Migracion a Cassandra (modelo guiado por consultas, desnormalizado).

Cassandra no tiene JOIN: cada consulta de negocio obtiene su propia tabla.  Consultas que se modelan:
  Q1  obtener una entidad por su clave                      -> <tabla>_por_<pk>      (partition key = PK)
  Q2  listar los hijos de un padre (por cada FK)            -> <hija>_por_<padre>    (partition key = FK, clustering = PK hija)
      con columnas del padre copiadas (desnormalizacion)
  Q3  buscar por una columna UNIQUE (ej. email)             -> <tabla>_por_<col>
  Q4  N:M: dos tablas espejo, una por cada sentido          -> <a>_por_<b> y <b>_por_<a>
"""
import re

from app.agents.inspector import clasificar
from app.agents.neo4j_agent import singular_snake
from app.config import cfg
from app.db.valores import para_cassandra

TIPO_CQL = {"int": "int", "bigint": "bigint", "smallint": "smallint", "tinyint": "tinyint", "decimal": "decimal",
            "float": "float", "double": "double", "text": "text", "bool": "boolean", "date": "date",
            "timestamp": "timestamp", "time": "time", "uuid": "uuid", "json": "text", "blob": "blob",
            "enum": "text"}


def nid(txt):
    s = re.sub(r"\W+", "_", str(txt).lower()).strip("_") or "x"
    return s if not s[0].isdigit() else "c_" + s


def qc(x):
    return '"%s"' % nid(x)


def planificar(cat):
    tablas = cat["tables"]
    info = clasificar(cat)
    puentes = info["puentes"]
    tipos = {n: {c["name"]: c["tipo"] for c in t["columns"]} for n, t in tablas.items()}
    plan, J, vistos = [], [], set()

    def descriptivas(nombre, excluir, tope=3):
        t = tablas[nombre]
        return [c["name"] for c in t["columns"] if c["name"] not in excluir and c["tipo"] not in ("blob", "json")][:tope]

    def agregar(nombre, origen, columnas, pk, ck, consulta, razon, copiadas=None):
        if nombre in vistos:
            nombre = nombre + "_2"
        vistos.add(nombre)
        plan.append({"nombre": nombre, "origen": origen, "columnas": columnas, "partition": pk, "clustering": ck,
                     "consulta": consulta, "copiadas": copiadas or []})
        J.append("%s: %s  [partition key (%s)%s]" % (
            nombre, razon, ", ".join(c["alias"] for c in pk), (" + clustering (%s)" % ", ".join(c["alias"] for c in ck)) if ck else ""))

    for n, t in tablas.items():
        todas = [{"alias": c["name"], "src": c["name"], "tipo": c["tipo"], "de": n} for c in t["columns"]]
        if n in puentes:
            continue
        pk = [c for c in todas if c["src"] in t["pk"]] or todas[:1]
        agregar("%s_por_%s" % (nid(n), "_".join(nid(c["src"]) for c in pk)), n, todas, pk, [],
                "Q1: obtener %s por %s" % (n, ", ".join(c["src"] for c in pk)),
                "consulta puntual de %s por clave primaria" % n)
        for u in t["uniques"]:
            if len(u) == 1:
                pu = [c for c in todas if c["src"] == u[0]]
                ck = [c for c in todas if c["src"] in t["pk"] and c["src"] != u[0]]
                agregar("%s_por_%s" % (nid(n), nid(u[0])), n, todas, pu, ck,
                        "Q3: buscar %s por %s" % (n, u[0]),
                        "busqueda por columna unica %s (sin indice secundario)" % u[0])
        for fk in t["fks"]:
            if fk["ref_table"] == n:
                continue
            padre = fk["ref_table"]
            pcols = descriptivas(padre, set(tablas[padre]["pk"]) | set(fk["ref_cols"]))
            pk_p = [{"alias": c, "src": c, "tipo": tipos[n][c], "de": n} for c in fk["cols"]]
            ck = [c for c in todas if c["src"] in t["pk"] and c["src"] not in fk["cols"]]
            propias = [c for c in todas if c["src"] not in fk["cols"] and c["src"] not in {x["src"] for x in ck}]
            copiadas = [{"alias": "%s_%s" % (nid(padre), nid(c)), "src": c, "tipo": tipos[padre][c], "de": padre, "via": fk} for c in pcols]
            cols = pk_p + ck + [c for c in propias if c["src"] not in {x["src"] for x in ck}] + copiadas
            agregar("%s_por_%s" % (nid(n), nid(singular_snake(padre))), n, cols, pk_p, ck,
                    "Q2: listar %s de un %s" % (n, singular_snake(padre)),
                    "listar %s de un %s en una sola particion; copia %s de %s para evitar JOIN" % (
                        n, singular_snake(padre), ", ".join(pcols) or "(nada)", padre), copiadas)
    for b, extras in puentes.items():
        t = tablas[b]
        a, c = t["fks"][:2]
        for (x, y) in ((a, c), (c, a)):
            pcols = descriptivas(y["ref_table"], set(tablas[y["ref_table"]]["pk"]) | set(y["ref_cols"]))
            pk_p = [{"alias": col, "src": col, "tipo": tipos[b][col], "de": b} for col in x["cols"]]
            ck = [{"alias": col, "src": col, "tipo": tipos[b][col], "de": b} for col in y["cols"]]
            ext = [{"alias": col, "src": col, "tipo": tipos[b][col], "de": b} for col in extras]
            copiadas = [{"alias": "%s_%s" % (nid(y["ref_table"]), nid(col)), "src": col,
                         "tipo": tipos[y["ref_table"]][col], "de": y["ref_table"], "via": y} for col in pcols]
            agregar("%s_por_%s" % (nid(y["ref_table"]), nid(singular_snake(x["ref_table"]))), b, pk_p + ck + ext + copiadas, pk_p, ck,
                    "Q4: %s de un %s (N:M)" % (y["ref_table"], x["ref_table"]),
                    "N:M %s <-> %s: tabla espejo para el sentido %s -> %s" % (x["ref_table"], y["ref_table"], x["ref_table"], y["ref_table"]),
                    copiadas)
    return {"tablas": plan, "justificacion": J}


def cql_crear(plan, keyspace):
    ddl = ["CREATE KEYSPACE IF NOT EXISTS %s WITH replication = {'class': 'SimpleStrategy', 'replication_factor': 1}"
           % qc(keyspace)]
    for t in plan["tablas"]:
        cols = ", ".join("%s %s" % (qc(c["alias"]), TIPO_CQL[c["tipo"]]) for c in t["columnas"])
        part = ", ".join(qc(c["alias"]) for c in t["partition"])
        clu = "".join(", " + qc(c["alias"]) for c in t["clustering"])
        pkdef = ("(%s)" % part) if len(t["partition"]) > 1 else part
        ddl.append("CREATE TABLE IF NOT EXISTS %s.%s (%s, PRIMARY KEY (%s%s))" % (
            qc(keyspace), qc(t["nombre"]), cols, pkdef, clu))
    return ddl


def _indice_padres(cat, datos):
    idx = {}
    for n, t in cat["tables"].items():
        idx[n] = {}
        for fila in datos[n]:
            idx[n][tuple(fila[c] for c in t["pk"])] = fila
    return idx


def filas_de(cat, datos, t, indice):
    tablas = cat["tables"]
    for fila in datos[t["origen"]]:
        reg = {}
        for c in t["columnas"]:
            if c["de"] == t["origen"]:
                reg[c["alias"]] = fila[c["src"]]
            else:
                via = c.get("via")
                clave = tuple(fila[x] for x in via["cols"]) if via else None
                padre = indice[c["de"]].get(clave)
                reg[c["alias"]] = padre[c["src"]] if padre else None
        yield reg


def migrar(cat, datos, sesion, log=lambda m: None, keyspace=None):
    keyspace = keyspace or cfg("CASSANDRA_KEYSPACE", "poliglota")
    plan = planificar(cat)
    sesion.execute("DROP KEYSPACE IF EXISTS %s" % qc(keyspace))
    ddl = cql_crear(plan, keyspace)
    for s in ddl:
        sesion.execute(s)
    indice = _indice_padres(cat, datos)
    cuentas = {}
    for t in plan["tablas"]:
        cols = [c["alias"] for c in t["columnas"]]
        prep = sesion.prepare("INSERT INTO %s.%s (%s) VALUES (%s)" % (
            qc(keyspace), qc(t["nombre"]), ", ".join(qc(c) for c in cols), ", ".join(["?"] * len(cols))))
        claves = {c["alias"] for c in t["partition"] + t["clustering"]}
        n = 0
        for reg in filas_de(cat, datos, t, indice):
            if any(reg[k] is None for k in claves):
                continue
            tipos = {c["alias"]: c["tipo"] for c in t["columnas"]}
            sesion.execute(prep, [para_cassandra(reg[c], tipos[c]) for c in cols])
            n += 1
        cuentas[t["nombre"]] = n
        log("  tabla %-28s %d filas" % (t["nombre"], n))
    return {"justificacion": plan["justificacion"], "keyspace": keyspace, "cql": ddl, "tablas": cuentas}
