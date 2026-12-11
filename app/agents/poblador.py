"""Agente 3 - Poblado sintetico con la cantidad EXACTA de filas por tabla.

- Orden topologico (padres primero) segun las FK reales del catalogo.
- Valores coherentes con tipo, longitud, UNIQUE y CHECK (se leen y se interpretan las restricciones).
- Si el motor rechaza una fila (NOT NULL / UNIQUE / CHECK / FK / tamano) el agente ajusta y reintenta.
"""
import datetime as dt
import json
import random
import re
import uuid
from collections import defaultdict

from faker import Faker

from app.db import relacional as rel

HOY = dt.date.today()


def orden_topologico(cat):
    tablas = cat["tables"]
    deps = {n: {fk["ref_table"] for fk in t["fks"] if fk["ref_table"] != n and fk["ref_table"] in tablas}
            for n, t in tablas.items()}
    orden, pendientes = [], dict(deps)
    while pendientes:
        listos = sorted(n for n, d in pendientes.items() if not (d - set(orden)))
        if not listos:  # ciclo entre tablas: se rompe por la primera
            listos = [sorted(pendientes)[0]]
        for n in listos:
            orden.append(n)
            pendientes.pop(n)
    return orden


def _num(s):
    return float(s) if "." in s else int(s)


def analizar_checks(tabla):
    """Convierte CHECKs simples en restricciones por columna: min/max, lista de valores, relaciones col op col."""
    restr = defaultdict(dict)
    relaciones = []
    cols = {c["name"].lower(): c["name"] for c in tabla["columns"]}
    for chk in tabla["checks"]:
        txt = chk["clause"].replace("`", "").replace('"', "")
        txt = re.sub(r"::\s*[a-z_ ]+(\[\])?", "", txt, flags=re.I)
        txt = re.sub(r"_[a-z0-9]+\\?'", "'", txt)  # MySQL: _utf8mb4'x'
        for _ in range(3):
            txt = re.sub(r"\(\s*(\w+)\s*\)", r"\1", txt)
        txt = txt.replace("(", " ( ").replace(")", " ) ")
        for m in re.finditer(r"\b(\w+)\s+between\s+\(?\s*(-?\d+(?:\.\d+)?)\s*\)?\s+and\s+\(?\s*(-?\d+(?:\.\d+)?)", txt, re.I):
            if m.group(1).lower() in cols:
                r = restr[cols[m.group(1).lower()]]
                r["min"], r["max"] = _num(m.group(2)), _num(m.group(3))
        for m in re.finditer(r"\b(\w+)\s*(>=|<=|>|<|=)\s*\(?\s*(-?\d+(?:\.\d+)?)\s*\)?(?!\s*[\w.])", txt):
            nombre = m.group(1).lower()
            if nombre not in cols:
                continue
            r, op, v = restr[cols[nombre]], m.group(2), _num(m.group(3))
            esp = isinstance(v, int)
            if op in (">=", ">"):
                r["min"] = max(r.get("min", v), v + (0 if op == ">=" else (1 if esp else 0.01)))
            elif op in ("<=", "<"):
                r["max"] = min(r.get("max", v), v - (0 if op == "<=" else (1 if esp else 0.01)))
            else:
                r["min"] = r["max"] = v
        for m in re.finditer(r"\b(\w+)\s+in\s*\(([^)]*)\)", txt, re.I):
            if m.group(1).lower() in cols:
                valores = re.findall(r"'([^']*)'", m.group(2)) or [_num(x) for x in re.findall(r"-?\d+(?:\.\d+)?", m.group(2))]
                if valores:
                    restr[cols[m.group(1).lower()]]["in"] = valores
        for m in re.finditer(r"\b(\w+)\s*=\s*any\s*\(\s*(?:\(\s*)*array\s*\[(.*?)\]", txt, re.I | re.S):
            if m.group(1).lower() in cols:
                valores = re.findall(r"'([^']*)'", m.group(2))
                if valores:
                    restr[cols[m.group(1).lower()]]["in"] = valores
        for m in re.finditer(r"\b(\w+)\s*(>=|<=|>|<)\s*(\w+)\b", txt):
            a, op, b = m.group(1).lower(), m.group(2), m.group(3).lower()
            if a in cols and b in cols and a != b:
                relaciones.append((cols[a], op, cols[b]))
        for m in re.finditer(r"\b(\w+)\s*(?:<>|!=)\s*''", txt):
            if m.group(1).lower() in cols:
                restr[cols[m.group(1).lower()]]["no_vacio"] = True
    return restr, relaciones


def _acotar(lo, hi, r, conv):
    mn, mx = r.get("min"), r.get("max")
    if mn is not None and mx is not None:
        return conv(mn), conv(mx)
    if mn is not None:
        return conv(mn), max(conv(hi), conv(mn) + 100)
    if mx is not None:
        return min(conv(lo), conv(mx)), conv(mx)
    return lo, hi


class Poblador:
    def __init__(self, cat, n, log=lambda m: None, avanzar=lambda i, total, t: None, semilla=7):
        self.cat, self.n, self.log, self.avanzar = cat, n, log, avanzar
        self.d = cat["dialecto"]
        self.rnd = random.Random(semilla)
        try:
            self.fk = Faker("es_CO")
        except Exception:
            self.fk = Faker("es_ES")
        self.fk.seed_instance(semilla)
        self.salto = defaultdict(int)
        self.conservador = defaultdict(set)
        self.recorte = {}
        self.rango_chico = set()
        self.claves = {}
        self.usados = defaultdict(set)
        self.correcciones = []
        self.rot = defaultdict(int)
        self.restr = {}
        self.rels = {}
        for nombre, t in cat["tables"].items():
            self.restr[nombre], self.rels[nombre] = analizar_checks(t)

    # ------------------------------------------------------------------ flujo
    def ejecutar(self):
        conn = rel.conectar(self.d, rel.SANDBOX, autocommit=False)
        resultado = {}
        try:
            self._vaciar(conn)
            orden = orden_topologico(self.cat)
            for i, t in enumerate(orden, 1):
                self.avanzar(i - 1, len(orden), t)
                ok, intentos = self._poblar(conn, t)
                conn.commit()
                resultado[t] = {"pedidas": self.n, "insertadas": ok}
                self.claves = {k: v for k, v in self.claves.items() if k[0] != t}
                self.log("  %-22s %d/%d filas%s" % (t, ok, self.n, "" if ok == self.n else "  <-- NO se alcanzo la cantidad"))
            self.avanzar(len(orden), len(orden), "")
            for t in orden:  # verificacion real: contar en el motor
                resultado[t]["contadas"] = rel.consultar(conn, "SELECT COUNT(*) AS n FROM " + rel.q(self.d, t))[0]["n"]
        finally:
            conn.close()
        return {"tablas": resultado, "correcciones": self.correcciones}

    def _vaciar(self, conn):
        cur = conn.cursor()
        nombres = list(self.cat["tables"])
        if self.d == "postgresql":
            cur.execute("TRUNCATE " + ", ".join(rel.q(self.d, t) for t in nombres) + " RESTART IDENTITY CASCADE")
        else:
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            for t in nombres:
                cur.execute("TRUNCATE TABLE " + rel.q(self.d, t))
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
        conn.commit()

    def _poblar(self, conn, t):
        tabla = self.cat["tables"][t]
        ok, intentos_totales, i = 0, 0, 0
        cur = conn.cursor()
        while ok < self.n and intentos_totales < self.n * 40:
            fila = None
            for intento in range(8):
                intentos_totales += 1
                fila = self._fila(conn, t, tabla, i, intento)
                if fila is None:
                    break
                cols = list(fila)
                sql = "INSERT INTO %s (%s) VALUES (%s)" % (
                    rel.q(self.d, t), ", ".join(rel.q(self.d, c) for c in cols), ", ".join(["%s"] * len(cols)))
                try:
                    if self.d == "postgresql":
                        cur.execute("SAVEPOINT fila")
                    cur.execute(sql, [self._adaptar(fila[c], t, c) for c in cols])
                    if self.d == "postgresql":
                        cur.execute("RELEASE SAVEPOINT fila")
                    self._registrar(t, tabla, fila)
                    ok += 1
                    break
                except Exception as e:  # noqa: BLE001
                    if self.d == "postgresql":
                        cur.execute("ROLLBACK TO SAVEPOINT fila")
                    if not self._ajustar(t, tabla, e):
                        raise
            i += 1
            if fila is None and ok < self.n:
                break
        return ok, intentos_totales

    # ------------------------------------------------------------------ filas
    def _claves_padre(self, conn, ref_table, ref_cols):
        k = (ref_table, tuple(ref_cols))
        if k not in self.claves:
            filas = rel.consultar(conn, "SELECT DISTINCT %s FROM %s" % (
                ", ".join(rel.q(self.d, c) for c in ref_cols), rel.q(self.d, ref_table)))
            self.claves[k] = [tuple(f[c.lower()] for c in ref_cols) for f in filas]
        return self.claves[k]

    def _fila(self, conn, t, tabla, i, intento):
        fila = {}
        cols = {c["name"]: c for c in tabla["columns"]}
        for fk in tabla["fks"]:
            padres = self._claves_padre(conn, fk["ref_table"], fk["ref_cols"])
            anulable = all(cols[c]["nullable"] for c in fk["cols"])
            if not padres:
                if anulable:
                    for c in fk["cols"]:
                        fila[c] = None
                    continue
                self.log("  ! %s: la tabla padre %s no tiene filas" % (t, fk["ref_table"]))
                return None
            if len(fk["cols"]) == 1 and len(tabla["pk"]) == 1 and tabla["pk"][0] == fk["cols"][0]:
                elegido = padres[(i + intento) % len(padres)]       # PK que es FK (1 a 1): sin repetir
            elif len(tabla["pk"]) > 1 and set(fk["cols"]) <= set(tabla["pk"]):
                elegido = self.rnd.choice(padres)
            else:
                elegido = self.rnd.choice(padres)
            for c, v in zip(fk["cols"], elegido):
                fila[c] = v
        unicas = {u[0] for u in tabla["uniques"] if len(u) == 1}
        if len(tabla["pk"]) == 1:
            unicas.add(tabla["pk"][0])
        for nombre, col in cols.items():
            if nombre in fila or (col["auto"]):
                continue
            fila[nombre] = self._valor(t, col, i, intento, nombre in unicas)
        self._ordenar_relaciones(t, fila)
        # Unicidad compuesta (PK/UNIQUE de varias columnas): se evita repetir antes de llegar al motor
        for k, cols_u in enumerate([tabla["pk"]] + tabla["uniques"]):
            if len(cols_u) > 1 and all(c in fila for c in cols_u):
                clave = tuple(fila[c] for c in cols_u)
                if clave in self.usados[(t, k)]:
                    return self._fila(conn, t, tabla, i, intento + 1) if intento < 30 else None
        return fila

    def _registrar(self, t, tabla, fila):
        for k, cols_u in enumerate([tabla["pk"]] + tabla["uniques"]):
            if len(cols_u) > 1 and all(c in fila for c in cols_u):
                self.usados[(t, k)].add(tuple(fila[c] for c in cols_u))
        if any(fk["ref_table"] == t for fk in tabla["fks"]):
            self.claves = {k: v for k, v in self.claves.items() if k[0] != t}

    def _adaptar(self, v, t, c):
        if isinstance(v, (dict, list)):
            if self.d == "postgresql":
                from psycopg2.extras import Json
                return Json(v)
            return json.dumps(v)
        return v

    def _ordenar_relaciones(self, t, fila):
        """CHECK entre dos columnas (fecha_fin >= fecha_inicio, precio_oferta < precio...)."""
        for a, op, b in self.rels[t]:
            va, vb = fila.get(a), fila.get(b)
            if va is None or vb is None:
                continue
            try:
                if op in (">=", ">") and va < vb or op in ("<=", "<") and va > vb:
                    fila[a], fila[b] = vb, va
                    va, vb = fila[a], fila[b]
                if va == vb and op in (">", "<"):
                    paso = dt.timedelta(days=1) if isinstance(va, (dt.date, dt.datetime)) else 1
                    if op == ">":
                        fila[a] = va + paso
                    else:
                        fila[b] = vb + paso
            except TypeError:
                continue

    # ------------------------------------------------------------------ valores
    def _valor(self, t, col, i, intento, unico):
        nombre, tipo = col["name"].lower(), col["tipo"]
        r = self.restr[t].get(col["name"], {})
        uid = i + 1 + self.salto[(t, col["name"])]
        cons = col["name"] in self.conservador[t]
        self.rot_actual = self.rot[t]
        if r.get("in"):
            v = r["in"]
            return v[(uid + intento) % len(v)] if unico else self.rnd.choice(v)
        if tipo == "enum" and col.get("enum"):
            return self.rnd.choice(col["enum"])
        if tipo in ("int", "bigint", "smallint", "tinyint"):
            return self._entero(t, col, nombre, r, uid, intento, unico, cons)
        if tipo in ("decimal", "float", "double"):
            return self._decimal(col, nombre, r, tipo, intento, cons)
        if tipo == "bool":
            return self.rnd.random() < 0.5
        if tipo == "date":
            return self._fecha(nombre)
        if tipo == "timestamp":
            d = self._fecha(nombre)
            return dt.datetime(d.year, d.month, d.day, self.rnd.randint(0, 23), self.rnd.randint(0, 59), self.rnd.randint(0, 59))
        if tipo == "time":
            return dt.time(self.rnd.randint(7, 20), self.rnd.choice([0, 15, 30, 45]))
        if tipo == "uuid":
            return str(uuid.UUID(int=self.rnd.getrandbits(128), version=4))
        if tipo == "json":
            return {"clave": self.fk.word(), "valor": self.rnd.randint(1, 100)}
        if tipo == "blob":
            return bytes(self.rnd.getrandbits(8) for _ in range(8))
        return self._texto(t, col, nombre, r, uid, intento, unico, cons)

    def _entero(self, t, col, nombre, r, uid, intento, unico, cons):
        tipo = col["tipo"]
        tope = {"tinyint": 255 if col["unsigned"] else 127, "smallint": 32000, "int": 2_000_000_000, "bigint": 10 ** 12}[tipo]
        if re.search(r"edad|age", nombre):
            lo, hi = 18, 70
        elif re.search(r"anio|ano\b|year|año", nombre):
            lo, hi = 1990, HOY.year
        elif re.search(r"cantidad|stock|unidades|existencias", nombre):
            lo, hi = 1, 50
        elif re.search(r"nota|calificacion|puntaje", nombre):
            lo, hi = 0, 5
        elif re.search(r"semestre|credito|nivel", nombre):
            lo, hi = 1, 10
        else:
            lo, hi = 1, 1000
        lo, hi = _acotar(lo, hi, r, int)
        if (t, col["name"]) in self.rango_chico:
            hi = min(hi, lo + 20)
        hi = min(hi, tope)
        if unico:
            base = max(lo, 1)
            return min(base + uid - 1, tope)
        if cons:
            cand = [x for x in (1, 0, 10, 100, 5, 2, 50) if lo <= x <= hi] or [lo]
            return cand[(intento + self.rot[t]) % len(cand)]
        return self.rnd.randint(lo, max(lo, hi))

    def _decimal(self, col, nombre, r, tipo, intento, cons):
        escala = col["escala"] if col["escala"] is not None else 2
        precision = col["precision"] or 10
        if tipo != "decimal":
            escala = 2
            tope = 10 ** 6
        else:
            tope = 10 ** max(1, precision - escala) - 1
        if re.search(r"precio|valor|monto|costo|total|salario|saldo|tarifa", nombre):
            lo, hi = 1000, 500000
        elif re.search(r"nota|calificacion|promedio", nombre):
            lo, hi = 0, 5
        elif re.search(r"descuento|porcentaje|impuesto|iva", nombre):
            lo, hi = 0, 30
        else:
            lo, hi = 1, 1000
        lo, hi = _acotar(lo, hi, r, float)
        hi = min(hi, tope)
        lo = min(lo, hi)
        if cons:
            cand = [x for x in (1, 0, 10, 100, 5) if lo <= x <= hi] or [lo]
            v = cand[(intento + self.rot_actual) % len(cand)]
        else:
            v = self.rnd.uniform(lo, hi)
        v = round(v, escala)
        from decimal import Decimal
        return Decimal(str(v)) if tipo == "decimal" else float(v)

    def _fecha(self, nombre):
        if re.search(r"nacimiento|birth", nombre):
            ini, fin = dt.date(1960, 1, 1), dt.date(2005, 12, 31)
        elif re.search(r"fin|vencimiento|entrega", nombre):
            ini, fin = HOY, HOY + dt.timedelta(days=365)
        else:
            ini, fin = dt.date(2022, 1, 1), HOY
        return ini + dt.timedelta(days=self.rnd.randint(0, (fin - ini).days))

    def _texto(self, t, col, nombre, r, uid, intento, unico, cons):
        v = self._texto_base(t, col, nombre, r, uid, intento, unico, cons)
        L = int(self.recorte.get((t, col["name"])) or col["longitud"] or 255)
        if r.get("like"):
            pat = r["like"]
            core = pat.strip("%").replace("%", "x").replace("_", "x")
            if not pat.startswith("%"):
                v = core
            elif not pat.endswith("%") and not v.endswith(core):
                v = v + core
            elif core not in v:
                v = v[:max(1, L - len(core))] + core
        if r.get("min_len") and len(v) < r["min_len"]:
            v = (v + "x" * r["min_len"])[:max(r["min_len"], 1)]
        return v[:L] if len(v) > L else v

    def _texto_base(self, t, col, nombre, r, uid, intento, unico, cons):
        L = self.recorte.get((t, col["name"])) or col["longitud"] or 255
        L = int(L)
        if cons:
            base = ["A", "Activo", "ABC", "x"][(intento + self.rot[t]) % 4]
            v = base
        elif "email" in nombre or "correo" in nombre:
            v = "%s.%s%d@example.com" % (self.fk.first_name().lower(), self.fk.last_name().lower(), uid)
            v = v.encode("ascii", "ignore").decode()
            return v[:L] if len(v) <= L else ("u%d@e.co" % uid)[:L]
        elif re.search(r"telefono|celular|phone|movil", nombre):
            v = "3%09d" % self.rnd.randint(0, 999999999)
        elif re.search(r"apellido|last_?name", nombre):
            v = self.fk.last_name()
        elif re.search(r"nombre|name", nombre) and not re.search(r"usuario|user", nombre):
            if re.search(r"producto|articulo|item|curso|materia|asignatura|categoria|departamento|programa", nombre + " " + t.lower()):
                v = self.fk.catch_phrase().split()[0].capitalize() + " " + self.fk.word().capitalize()
            else:
                v = self.fk.first_name()
        elif re.search(r"direccion|address|calle", nombre):
            v = self.fk.street_address()
        elif re.search(r"ciudad|city|municipio", nombre):
            v = self.fk.city()
        elif re.search(r"pais|country", nombre):
            v = "Colombia"
        elif re.search(r"descripcion|detalle|comentario|observacion|texto", nombre):
            v = self.fk.sentence(nb_words=6)
        elif re.search(r"titulo|title", nombre):
            v = self.fk.sentence(nb_words=3).rstrip(".")
        elif re.search(r"estado|status", nombre):
            v = self.rnd.choice(["activo", "pendiente", "completado"])
        elif re.search(r"codigo|code|sku|ref", nombre):
            v = "COD%s" % self.rnd.randint(100, 999)
        elif re.search(r"documento|cedula|dni|nit", nombre):
            v = str(self.rnd.randint(10_000_000, 1_999_999_999))
        elif re.search(r"usuario|username|user", nombre):
            v = self.fk.user_name()
        elif re.search(r"password|clave|contrasena", nombre):
            v = self.fk.sha256()[:60]
        else:
            v = self.fk.word()
        if unico:
            suf = str(uid)
            if L <= len(suf) + 1:
                return suf.zfill(L)[-L:]
            v = ("%s%s" % (v[:L - len(suf) - 1], " " + suf)) if " " in v or len(v) > 3 else v + suf
            return v[:L]
        return v[:L]

    # ------------------------------------------------------------------ auto-correccion
    def _ajustar(self, t, tabla, e):
        pgcode = getattr(e, "pgcode", None)
        msg = str(getattr(getattr(e, "diag", None), "message_primary", None) or e)
        codigo = e.args[0] if (not pgcode and e.args and isinstance(e.args[0], int)) else None
        colerr = getattr(getattr(e, "diag", None), "column_name", None)
        constr = getattr(getattr(e, "diag", None), "constraint_name", None)
        m = re.search(r"Column '(\w+)'|Field '(\w+)'|for column '(\w+)'|column `?(\w+)`?", msg)
        if not colerr and m:
            colerr = next(g for g in m.groups() if g)
        if not constr:
            m2 = re.search(r"[Cc]onstraint '?`?([\w.]+)`?'?", msg)
            constr = m2.group(1).split(".")[-1] if m2 else None
        nombres = [c["name"] for c in tabla["columns"]]

        def anotar(txt):
            clave = "%s: %s" % (t, txt)
            if clave not in self.correcciones:
                self.correcciones.append(clave)
                self.log("    auto-ajuste en %s: %s" % (t, txt))

        if pgcode == "23505" or codigo == 1062:
            cols = set()
            for u in [tabla["pk"]] + tabla["uniques"]:
                if u and (constr is None or any(constr.lower() in (x or "").lower() for x in (constr,))):
                    cols.update(u)
            for c in (cols or set(nombres)):
                self.salto[(t, c)] += self.n + 5
            anotar("valor duplicado (UNIQUE/PK) -> genero valores distintos y reintento")
            return True
        if pgcode == "23502" or codigo in (1048, 1364):
            if colerr in nombres:
                for c in tabla["columns"]:
                    if c["name"] == colerr:
                        c["auto"] = False
                anotar("columna %s no admite NULL -> se llenara siempre" % colerr)
                return True
            return False
        if pgcode == "23503" or codigo == 1452:
            self.claves = {}
            anotar("FK rechazada -> recargo las claves reales del padre y reintento")
            return True
        if pgcode == "23514" or codigo in (3819, 4025):
            texto = ""
            for ch in tabla["checks"]:
                if constr and ch["name"] == constr:
                    texto = ch["clause"]
            cols = [c for c in nombres if re.search(r"\b%s\b" % re.escape(c), texto, re.I)] if texto else nombres
            self.conservador[t].update(cols)
            self.rot[t] += 1
            anotar("CHECK %s violado -> uso valores conservadores en %s" % (constr or "?", ", ".join(cols)))
            return True
        if pgcode == "22001" or codigo == 1406:
            for c in tabla["columns"]:
                if colerr == c["name"] or colerr is None:
                    act = self.recorte.get((t, c["name"])) or c["longitud"] or 20
                    self.recorte[(t, c["name"])] = max(2, int(act) // 2)
            anotar("texto demasiado largo en %s -> acorto" % colerr)
            return True
        if pgcode in ("22003", "22P02", "22007", "22008") or codigo in (1264, 1366, 1292):
            for c in nombres:
                if colerr is None or c == colerr:
                    self.rango_chico.add((t, c))
                    self.conservador[t].add(c)
            anotar("valor fuera de rango/formato en %s -> uso valores pequenos" % colerr)
            return True
        return False
