"""Agente 4 - Migracion a MongoDB (orientado a documentos).

Regla de modelado (documentada y justificada por cada coleccion):
  * 1:N fuerte  -> EMBEBER: la tabla hija no se consulta sin su padre y nadie mas la referencia.
  * N:M puro (tabla puente solo con las 2 FK) -> REFERENCIAR con arreglos de ids en ambos lados.
  * N:M con atributos propios -> coleccion aparte con referencias a ambos lados.
  * Entidad independiente o referenciada por varias tablas -> coleccion propia, relacion por referencia.
"""
from collections import defaultdict

from app.agents.inspector import clasificar
from app.db import relacional as rel
from app.db.valores import para_mongo


def planificar(cat):
    tablas = cat["tables"]
    info = clasificar(cat)
    ref_por, puentes = info["referenciada_por"], info["puentes"]
    embebidas = {}  # hija -> (padre, fk)
    razones = {}
    for n, t in tablas.items():
        if n in puentes and not puentes[n]:
            continue
        if n in puentes:
            continue
        propias = [fk for fk in t["fks"] if fk["ref_table"] != n]
        if not propias or ref_por.get(n):
            continue
        # el dueno es el padre "transaccional": primero FK dentro de la PK, luego el padre con mas FK salientes
        def puntaje(fk):
            en_pk = set(fk["cols"]) <= set(t["pk"])
            return (en_pk, len(tablas[fk["ref_table"]]["fks"]))
        dueno = max(propias, key=puntaje)
        embebidas[n] = (dueno["ref_table"], dueno)
    # evitar ciclos de embebido
    for n in list(embebidas):
        vistos, x = {n}, embebidas[n][0]
        while x in embebidas:
            if x in vistos:
                del embebidas[n]
                break
            vistos.add(x)
            x = embebidas[x][0]
    colecciones = {}
    for n, t in tablas.items():
        if n in embebidas or (n in puentes and not puentes[n]):
            continue
        colecciones[n] = {"embebe": [h for h, (p, _) in embebidas.items() if p == n]}
    plan = {"colecciones": colecciones, "embebidas": embebidas, "puentes": puentes, "justificacion": []}
    J = plan["justificacion"]
    for n in colecciones:
        t = tablas[n]
        hijas = colecciones[n]["embebe"]
        partes = []
        if hijas:
            partes.append("embebe %s (relacion 1:N fuerte: esas filas solo se consultan junto a %s y ninguna otra tabla las referencia; "
                          "una sola lectura trae todo el agregado)" % (", ".join(hijas), n))
        for fk in t["fks"]:
            if fk["ref_table"] != n and not (n in embebidas):
                partes.append("referencia a %s por %s (entidad independiente: se actualiza y consulta por separado)" % (
                    fk["ref_table"], ", ".join(fk["cols"])))
        for b, extras in puentes.items():
            if any(fk["ref_table"] == n for fk in tablas[b]["fks"]):
                if extras:
                    partes.append("participa en N:M via coleccion '%s' (la relacion tiene atributos propios: %s)" % (b, ", ".join(extras)))
                else:
                    otro = [fk["ref_table"] for fk in tablas[b]["fks"] if fk["ref_table"] != n]
                    partes.append("N:M con %s resuelto con arreglo de ids (se elimina la tabla puente '%s')" % (", ".join(otro) or n, b))
        if not partes:
            partes.append("coleccion independiente (sin relaciones que obliguen a embeber)")
        J.append("Coleccion '%s': %s." % (n, "; ".join(partes)))
    return plan


def _clave(fila, cols):
    return tuple(fila[c] for c in cols)


def construir_documentos(cat, plan, datos):
    tablas = cat["tables"]
    embebidas, puentes = plan["embebidas"], plan["puentes"]
    # indice de hijas por padre
    indice = {}
    for h, (p, fk) in embebidas.items():
        idx = defaultdict(list)
        for fila in datos[h]:
            idx[_clave(fila, fk["cols"])].append(fila)
        indice[h] = idx
    # arreglos N:M puros
    arr = defaultdict(lambda: defaultdict(list))  # (tabla, clave) -> campo -> ids
    for b, extras in puentes.items():
        if extras:
            continue
        fks = tablas[b]["fks"][:2]
        a, c = fks
        for fila in datos[b]:
            ka, kc = _clave(fila, a["cols"]), _clave(fila, c["cols"])
            arr[(a["ref_table"], ka)]["%s_ids" % c["ref_table"]].append(kc[0] if len(kc) == 1 else list(kc))
            arr[(c["ref_table"], kc)]["%s_ids" % a["ref_table"]].append(ka[0] if len(ka) == 1 else list(ka))

    def doc(nombre, fila, omitir=()):
        t = tablas[nombre]
        d = {c["name"]: para_mongo(fila[c["name"]]) for c in t["columns"] if c["name"] not in omitir}
        for h in [h for h, (p, _) in embebidas.items() if p == nombre]:
            fk = embebidas[h][1]
            clave = _clave(fila, fk["ref_cols"])
            d[h] = [doc(h, x, omitir=fk["cols"]) for x in indice[h].get(clave, [])]
        pk = tuple(fila[c] for c in t["pk"]) if t["pk"] else None
        for campo, ids in arr.get((nombre, pk), {}).items():
            d[campo] = ids
        return d

    salida = {}
    for n in plan["colecciones"]:
        t = tablas[n]
        docs = []
        for fila in datos[n]:
            d = doc(n, fila)
            if len(t["pk"]) == 1:
                d["_id"] = d.pop(t["pk"][0])
            elif len(t["pk"]) > 1:
                d["_id"] = {c: d.pop(c) for c in t["pk"]}
            docs.append(d)
        salida[n] = docs
    return salida


def migrar(cat, datos, db, log=lambda m: None):
    plan = planificar(cat)
    docs = construir_documentos(cat, plan, datos)
    for nombre in db.list_collection_names():
        db.drop_collection(nombre)
    cuentas = {}
    for n, lista in docs.items():
        if lista:
            db[n].insert_many(lista)
        cuentas[n] = db[n].count_documents({})
        log("  coleccion %-20s %d documentos" % (n, cuentas[n]))
    ejemplo = {}
    for n, lista in docs.items():
        if lista:
            ejemplo[n] = {k: (str(v) if k == "_id" else v) for k, v in lista[0].items()}
            break
    return {"justificacion": plan["justificacion"], "colecciones": cuentas, "ejemplo": ejemplo,
            "embebidas": {h: p for h, (p, _) in plan["embebidas"].items()}}


def leer_datos(cat):
    conn = rel.conectar(cat["dialecto"], rel.SANDBOX, autocommit=True)
    try:
        return {t: rel.leer_tabla(conn, cat["dialecto"], t) for t in cat["tables"]}
    finally:
        conn.close()
