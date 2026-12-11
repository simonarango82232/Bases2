"""Agente 6 - Migracion a Neo4j (grafo de propiedades).

  * Cada entidad (tabla normal)            -> nodo con etiqueta (nombre de la tabla en singular)
  * Cada FK hija -> padre                  -> relacion dirigida (hija)-[:PERTENECE_A]->(padre)
  * Tabla puente N:M                       -> relacion directa (a)-[:NOMBRE_TABLA {atributos}]->(b)
"""
import re

from app.agents.inspector import clasificar
from app.db.valores import para_neo4j


def singular_snake(nombre):
    n = re.sub(r"\W+", "_", nombre.strip().lower())
    for fin, rep in (("ones", "on"), ("ades", "ad"), ("ies", "y")):
        if n.endswith(fin):
            n = n[:-len(fin)] + rep
            break
    else:
        if re.search(r"[rlznjx]es$", n):
            n = n[:-2]
        elif n.endswith("s") and len(n) > 3 and not n.endswith("ss"):
            n = n[:-1]
    return n


def singular(nombre):
    return "".join(p.capitalize() for p in singular_snake(nombre).split("_") if p) or "Nodo"


def _rel_nombre(txt):
    return re.sub(r"\W+", "_", txt).upper()


def _quitar_id(col):
    c = re.sub(r"(^id_|_id$|^id$)", "", col.lower())
    return c or col.lower()


def planificar(cat):
    tablas = cat["tables"]
    puentes = clasificar(cat)["puentes"]
    nodos, rels, J = {}, [], []
    for n, t in tablas.items():
        if n in puentes:
            continue
        nodos[n] = {"etiqueta": singular(n), "tabla": n, "pk": t["pk"]}
        J.append("Nodo :%s  <- tabla %s (cada fila es un nodo; sus columnas son propiedades; PK %s -> propiedad unica _key)" % (
            nodos[n]["etiqueta"], n, ", ".join(t["pk"]) or "sin PK"))
    for n, t in tablas.items():
        if n in puentes:
            a, b = t["fks"][:2]
            tipo = _rel_nombre(n)
            rels.append({"tipo": tipo, "tabla": n, "desde": a, "hacia": b, "props": puentes[n], "modo": "puente"})
            J.append("Relacion (:%s)-[:%s]->(:%s)  <- tabla puente %s (N:M); %s" % (
                singular(a["ref_table"]), tipo, singular(b["ref_table"]), n,
                ("propiedades de la relacion: " + ", ".join(puentes[n])) if puentes[n] else "sin propiedades"))
            continue
        for fk in t["fks"]:
            if fk["ref_table"] not in nodos and fk["ref_table"] not in tablas:
                continue
            repetidas = [x for x in t["fks"] if x["ref_table"] == fk["ref_table"]]
            tipo = "PERTENECE_A" if len(repetidas) == 1 else "PERTENECE_A_" + _rel_nombre(_quitar_id(fk["cols"][0]))
            rels.append({"tipo": tipo, "tabla": n, "desde": fk, "hacia": None, "props": [], "modo": "fk"})
            J.append("Relacion (:%s)-[:%s]->(:%s)  <- FK %s.%s" % (
                singular(n), tipo, singular(fk["ref_table"]), n, ", ".join(fk["cols"])))
    return {"nodos": nodos, "relaciones": rels, "justificacion": J}


def _key(valores):
    return valores[0] if len(valores) == 1 else "|".join(str(v) for v in valores)


def construir(cat, plan, datos):
    tablas = cat["tables"]
    lotes_nodos, lotes_rels = {}, []
    llaves = {}  # (tabla, cols) -> {tupla: _key}
    for n, info in plan["nodos"].items():
        t = tablas[n]
        filas = []
        mapa_pk = {}
        for i, fila in enumerate(datos[n]):
            props = {k: para_neo4j(v) for k, v in fila.items() if v is not None}
            k = _key([fila[c] for c in t["pk"]]) if t["pk"] else "%s#%d" % (n, i)
            props["_key"] = para_neo4j(k) if not isinstance(k, (int, str)) else k
            filas.append(props)
            mapa_pk[tuple(fila[c] for c in t["pk"])] = props["_key"]
            for uk in [t["pk"]] + t["uniques"]:
                llaves.setdefault((n, tuple(uk)), {})[tuple(fila[c] for c in uk)] = props["_key"]
        lotes_nodos[info["etiqueta"]] = filas

    def clave_nodo(tabla, cols, valores):
        return llaves.get((tabla, tuple(cols)), {}).get(tuple(valores))

    for r in plan["relaciones"]:
        filas = []
        if r["modo"] == "puente":
            a, b = r["desde"], r["hacia"]
            for fila in datos[r["tabla"]]:
                ka = clave_nodo(a["ref_table"], a["ref_cols"], [fila[c] for c in a["cols"]])
                kb = clave_nodo(b["ref_table"], b["ref_cols"], [fila[c] for c in b["cols"]])
                if ka is None or kb is None:
                    continue
                filas.append({"a": ka, "b": kb, "props": {p: para_neo4j(fila[p]) for p in r["props"] if fila[p] is not None}})
            lotes_rels.append({"tipo": r["tipo"], "desde": singular(a["ref_table"]), "hacia": singular(b["ref_table"]), "filas": filas})
        else:
            fk, t = r["desde"], tablas[r["tabla"]]
            for fila in datos[r["tabla"]]:
                if any(fila[c] is None for c in fk["cols"]):
                    continue
                kh = _key([fila[c] for c in t["pk"]]) if t["pk"] else None
                kp = clave_nodo(fk["ref_table"], fk["ref_cols"], [fila[c] for c in fk["cols"]])
                if kh is None or kp is None:
                    continue
                filas.append({"a": kh, "b": kp, "props": {}})
            lotes_rels.append({"tipo": r["tipo"], "desde": singular(r["tabla"]), "hacia": singular(fk["ref_table"]), "filas": filas})
    return lotes_nodos, lotes_rels


def cypher_cargar(etiqueta):
    return "UNWIND $filas AS f CREATE (n:`%s`) SET n = f" % etiqueta


def cypher_relacion(r):
    return ("UNWIND $filas AS f MATCH (a:`%s` {_key: f.a}) MATCH (b:`%s` {_key: f.b}) "
            "MERGE (a)-[x:`%s`]->(b) SET x += f.props" % (r["desde"], r["hacia"], r["tipo"]))


def migrar(cat, datos, driver, log=lambda m: None):
    plan = planificar(cat)
    nodos, rels = construir(cat, plan, datos)
    cuentas = {"nodos": {}, "relaciones": {}}
    with driver.session() as s:
        s.run("MATCH (n) DETACH DELETE n").consume()
        for e in nodos:
            s.run("CREATE CONSTRAINT `uq_%s_key` IF NOT EXISTS FOR (n:`%s`) REQUIRE n._key IS UNIQUE" % (e, e)).consume()
        for e, filas in nodos.items():
            for i in range(0, len(filas), 500):
                s.run(cypher_cargar(e), filas=filas[i:i + 500]).consume()
            cuentas["nodos"][e] = s.run("MATCH (n:`%s`) RETURN count(n) AS c" % e).single()["c"]
            log("  nodos :%-18s %d" % (e, cuentas["nodos"][e]))
        for r in rels:
            if r["filas"]:
                s.run(cypher_relacion(r), filas=r["filas"]).consume()
            c = s.run("MATCH (:`%s`)-[x:`%s`]->(:`%s`) RETURN count(x) AS c" % (r["desde"], r["tipo"], r["hacia"])).single()["c"]
            cuentas["relaciones"]["(%s)-[:%s]->(%s)" % (r["desde"], r["tipo"], r["hacia"])] = c
            log("  relaciones %-36s %d" % ("[:%s]" % r["tipo"], c))
    return {"justificacion": plan["justificacion"], "conteos": cuentas,
            "consulta_demo": "MATCH p=()-[]->() RETURN p LIMIT 50"}
