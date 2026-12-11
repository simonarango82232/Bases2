"""Orquestador: encadena los seis agentes. La interfaz solo llama a estas fases (no sabe de SQL ni de motores)."""
import difflib
from dataclasses import dataclass, field

from app.agents import cassandra_agent, corrector, detector, inspector, llm, mongo_agent, neo4j_agent, poblador, validador
from app.config import cfg, cfg_int
from app.db import nosql
from app.db import relacional as rel


class ErrorPipeline(Exception):
    pass


@dataclass
class Contexto:
    original: str = ""
    registros: int = 10
    deteccion: dict = field(default_factory=dict)
    dialecto: str = ""
    corregido: str = ""
    valido: bool = False
    catalogo: dict = field(default_factory=dict)
    poblado: dict = field(default_factory=dict)
    resultados: dict = field(default_factory=dict)


class Pipeline:
    FASES = ["Deteccion y correccion SQL", "Inspeccion del catalogo", "Poblado sintetico",
             "Migracion a MongoDB", "Migracion a Cassandra", "Migracion a Neo4j"]

    def __init__(self, notificar=None):
        self.ctx = Contexto()
        self._cb = notificar or (lambda evento, datos: None)

    # --- canal hacia la interfaz --------------------------------------------------
    def log(self, msg):
        self._cb("log", {"msg": msg})

    def progreso(self, valor, texto=""):
        self._cb("progreso", {"valor": valor, "texto": texto})

    def resultado(self, nombre, datos):
        self.ctx.resultados[nombre] = datos
        self._cb("resultado", {"nombre": nombre, "datos": datos})

    def cargar(self, script, registros):
        self.ctx = Contexto(original=script, registros=registros)

    def _requiere(self, cond, msg):
        if not cond:
            raise ErrorPipeline(msg)

    # --- fase 1 -------------------------------------------------------------------
    def fase1(self):
        c = self.ctx
        self._requiere(c.original.strip(), "Primero carga un script .sql.")
        self.log("[1/6] Detectando el motor (se ignoran comentarios y textos entre comillas)...")
        det = detector.detectar_dialecto(c.original)
        d = det.dialecto
        self.log("  puntajes -> MySQL: %d | PostgreSQL: %d  => %s" % (det.puntajes["mysql"], det.puntajes["postgresql"], rel.MOTORES[d]))
        if det.ambiguo:
            self.log("  margen bajo (%d): pruebo el script en los dos motores y elijo el que da menos errores." % det.margen)
            res = {}
            for m in ("mysql", "postgresql"):
                try:
                    res[m] = len(validador.probar_en_motor(c.original, m)["errores"])
                except rel.ErrorConexion:
                    pass
            if len(res) == 2 and res["mysql"] != res["postgresql"]:
                d = min(res, key=res.get)
                det.dialecto = d
                self.log("  errores reales -> MySQL: %d | PostgreSQL: %d  => confirmo %s" % (res["mysql"], res["postgresql"], rel.MOTORES[d]))
        c.dialecto, c.deteccion = d, det.como_dict()
        self.resultado("deteccion", c.deteccion)

        script, historial, anteriores = c.original, [], []
        maximo = cfg_int("MAX_REINTENTOS", 4)
        valido = False
        for intento in range(maximo + 1):
            est = validador.validar_estatico(script, d)
            self.log("  intento %d: validacion estatica sqlglot -> %d aviso(s)" % (intento, len(est)))
            prueba = validador.probar_en_motor(script, d)
            eng = prueba["errores"]
            self.log("  prueba real en %s (transaccion + ROLLBACK) -> %d error(es), %d sentencias ejecutadas" % (
                rel.MOTORES[d], len(eng), prueba["ejecutadas"]))
            historial.append({"intento": intento, "estaticos": est, "motor": eng})
            if not eng:
                valido = True
                break
            if intento == maximo:
                break
            for e in eng[:5]:
                self.log("    - #%s %s" % (e["sentencia"], e["mensaje"]))
            self.log("  pidiendo correccion a Gemini...")
            anteriores.append("; ".join(e["mensaje"] for e in eng[:3]))
            script, modelo = corrector.corregir_script(script, d, eng + [x for x in est if x["sentencia"] not in {y["sentencia"] for y in eng}], anteriores[:-1])
            historial[-1]["modelo"] = modelo
            self.log("  correccion recibida (modelo %s)" % modelo)
        c.corregido, c.valido = script, valido
        diff = "".join(difflib.unified_diff(c.original.splitlines(True), script.splitlines(True), "original.sql", "corregido.sql"))
        self.resultado("correccion", {"original": c.original, "corregido": script, "valido": valido,
                                      "historial": historial, "diff": diff})
        self._requiere(valido, "El script sigue con errores tras %d reintentos. Revisa el historial." % maximo)
        self.log("  script VALIDO en %s." % rel.MOTORES[d])
        self.progreso(1 / 6, self.FASES[0])

    # --- fase 2 -------------------------------------------------------------------
    def fase2(self):
        c = self.ctx
        self._requiere(c.valido, "Ejecuta primero la fase 1 (el script debe quedar valido).")
        self.log("[2/6] Creando las tablas en la base sandbox del contenedor...")
        validador.materializar(c.corregido, c.dialecto, self.log)
        c.catalogo = inspector.inspeccionar(c.dialecto)
        self.log("  catalogo leido de information_schema:")
        for linea in inspector.resumen_texto(c.catalogo).splitlines():
            self.log("   " + linea)
        self.resultado("catalogo", c.catalogo)
        self.progreso(2 / 6, self.FASES[1])

    # --- fase 3 -------------------------------------------------------------------
    def fase3(self):
        c = self.ctx
        self._requiere(c.catalogo, "Ejecuta primero la fase 2.")
        self.log("[3/6] Poblando %d filas por tabla (padres primero)..." % c.registros)
        p = poblador.Poblador(c.catalogo, c.registros, self.log)
        c.poblado = p.ejecutar()
        malas = {t: v for t, v in c.poblado["tablas"].items() if v["contadas"] != c.registros}
        self.resultado("poblado", c.poblado)
        self.progreso(3 / 6, self.FASES[2])
        self._requiere(not malas, "No se alcanzo la cantidad exacta en: " + ", ".join(malas))

    def _datos(self):
        self._requiere(self.ctx.poblado, "Ejecuta primero la fase 3 (poblado).")
        return mongo_agent.leer_datos(self.ctx.catalogo)

    # --- fases 4-6 ----------------------------------------------------------------
    def fase4(self):
        self.log("[4/6] Migrando a MongoDB...")
        datos = self._datos()
        cliente = nosql.mongo_cliente()
        try:
            res = mongo_agent.migrar(self.ctx.catalogo, datos, nosql.mongo_base(cliente), self.log)
        finally:
            cliente.close()
        self.resultado("mongo", res)
        self.progreso(4 / 6, self.FASES[3])

    def fase5(self):
        self.log("[5/6] Migrando a Cassandra...")
        datos = self._datos()
        sesion = nosql.cassandra_sesion()
        try:
            res = cassandra_agent.migrar(self.ctx.catalogo, datos, sesion, self.log)
        finally:
            sesion.cluster.shutdown()
        self.resultado("cassandra", res)
        self.progreso(5 / 6, self.FASES[4])

    def fase6(self):
        self.log("[6/6] Migrando a Neo4j...")
        datos = self._datos()
        driver = nosql.neo4j_driver()
        try:
            res = neo4j_agent.migrar(self.ctx.catalogo, datos, driver, self.log)
        finally:
            driver.close()
        self.resultado("neo4j", res)
        self.progreso(1.0, self.FASES[5])

    def completo(self):
        for f in (self.fase1, self.fase2, self.fase3, self.fase4, self.fase5, self.fase6):
            f()
        self.log("FLUJO COMPLETO TERMINADO.")
