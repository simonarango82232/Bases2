"""Interfaz Tkinter. Solo presenta datos y lanza fases del pipeline en un hilo; no contiene logica de SQL."""
import difflib
import json
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

from app.config import RAIZ
from app.db import relacional as rel
from app.pipeline import Pipeline

REG_MIN, REG_MAX = 1, 50
COLORES = {"ok": "#1f8b3a", "mal": "#c62828", "gris": "#888888"}


class Aplicacion(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Migrador poliglota: SQL -> MongoDB / Cassandra / Neo4j")
        self.geometry("1280x820")
        self.minsize(1000, 700)
        self.cola = queue.Queue()
        self.pipeline = Pipeline(lambda ev, datos: self.cola.put((ev, datos)))
        self.ruta = None
        self.ocupado = False
        self._estilo()
        self._barra_servicios()
        self._barra_script()
        self._barra_control()
        self._consola()
        self._pestanas()
        self.after(100, self._sondear)
        self.after(300, self.verificar_servicios)

    # ------------------------------------------------------------------ construccion
    def _estilo(self):
        s = ttk.Style(self)
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        s.configure("Titulo.TLabel", font=("Helvetica", 11, "bold"))
        s.configure("Grande.TButton", font=("Helvetica", 11, "bold"), padding=6)

    def _barra_servicios(self):
        f = ttk.Frame(self, padding=(10, 8, 10, 0))
        f.pack(fill="x")
        ttk.Label(f, text="Servicios Docker:", style="Titulo.TLabel").pack(side="left")
        self.luces = {}
        for clave, nombre in (("postgresql", "PostgreSQL"), ("mysql", "MySQL"), ("mongo", "MongoDB"),
                              ("cassandra", "Cassandra"), ("neo4j", "Neo4j")):
            c = tk.Canvas(f, width=14, height=14, highlightthickness=0)
            c.pack(side="left", padx=(12, 2))
            c.create_oval(2, 2, 12, 12, fill=COLORES["gris"], outline="", tags="luz")
            ttk.Label(f, text=nombre).pack(side="left")
            self.luces[clave] = c
        ttk.Button(f, text="Verificar", command=self.verificar_servicios).pack(side="left", padx=14)

    def _barra_script(self):
        f = ttk.Frame(self, padding=10)
        f.pack(fill="x")
        ttk.Button(f, text="1. Seleccionar script .sql", command=self.elegir_script).pack(side="left")
        self.lbl_ruta = ttk.Label(f, text="(ningun archivo cargado)")
        self.lbl_ruta.pack(side="left", padx=10)

    def _barra_control(self):
        f = ttk.LabelFrame(self, text="2. Ejecucion", padding=10)
        f.pack(fill="x", padx=10)
        ttk.Label(f, text="Registros sinteticos por tabla (%d-%d):" % (REG_MIN, REG_MAX)).pack(side="left")
        self.var_n = tk.StringVar(value="10")
        vcmd = (self.register(lambda s: s == "" or (s.isdigit() and len(s) <= 3)), "%P")
        self.spin = ttk.Spinbox(f, from_=REG_MIN, to=REG_MAX, width=5, textvariable=self.var_n,
                                validate="key", validatecommand=vcmd)
        self.spin.pack(side="left", padx=8)
        self.btn_todo = ttk.Button(f, text="EJECUTAR FLUJO COMPLETO", style="Grande.TButton", command=self.ejecutar_todo)
        self.btn_todo.pack(side="left", padx=14)
        f_fases = ttk.Frame(f)
        f_fases.pack(side="left", padx=4)
        self.btns_fase = []
        nombres = ["1 Detectar/corregir", "2 Esquema", "3 Poblar", "4 MongoDB", "5 Cassandra", "6 Neo4j"]
        for i, nom in enumerate(nombres, 1):
            b = ttk.Button(f_fases, text=nom, command=lambda i=i: self.ejecutar_fase(i))
            b.grid(row=(i - 1) // 3, column=(i - 1) % 3, padx=2, pady=1, sticky="ew")
            self.btns_fase.append(b)
        f2 = ttk.Frame(self, padding=(10, 6, 10, 0))
        f2.pack(fill="x")
        self.barra = ttk.Progressbar(f2, maximum=100, mode="determinate")
        self.barra.pack(side="left", fill="x", expand=True)
        self.lbl_prog = ttk.Label(f2, text="Listo", width=34)
        self.lbl_prog.pack(side="left", padx=8)

    def _pestanas(self):
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=10, pady=8)
        # original
        self.txt_original = self._texto(self._tab("Script original"))
        # auditoria
        t = self._tab("Auditoria SQL")
        self.lbl_motor = ttk.Label(t, text="Motor detectado: -", style="Titulo.TLabel")
        self.lbl_motor.pack(anchor="w", pady=(6, 0))
        self.lbl_puntaje = ttk.Label(t, text="")
        self.lbl_puntaje.pack(anchor="w")
        cols = ("motor", "patron", "veces", "peso", "puntos")
        self.tv_pat = ttk.Treeview(t, columns=cols, show="headings", height=9)
        for c, w in zip(cols, (110, 330, 70, 60, 70)):
            self.tv_pat.heading(c, text=c.capitalize())
            self.tv_pat.column(c, width=w, anchor="w")
        self.tv_pat.pack(fill="x", pady=6)
        ttk.Label(t, text="Historial de validacion / correccion:", style="Titulo.TLabel").pack(anchor="w")
        self.txt_hist = self._texto(t)
        # diff
        t = self._tab("Original vs corregido")
        barra = ttk.Frame(t)
        barra.pack(fill="x", pady=4)
        self.lbl_valido = ttk.Label(barra, text="", style="Titulo.TLabel")
        self.lbl_valido.pack(side="left")
        ttk.Button(barra, text="Guardar script corregido...", command=self.guardar_corregido).pack(side="right")
        panel = ttk.PanedWindow(t, orient="horizontal")
        panel.pack(fill="both", expand=True)
        self.txt_a, self.txt_b = [self._texto(panel, panel=True) for _ in range(2)]
        for w in (self.txt_a, self.txt_b):
            w.tag_configure("cambio", background="#ffe9a8")
            w.tag_configure("solo", background="#ffd0d0")
        # esquema
        t = self._tab("Esquema verificado")
        self.lbl_esq = ttk.Label(t, text="Aun no se ha inspeccionado el esquema.", style="Titulo.TLabel")
        self.lbl_esq.pack(anchor="w", pady=4)
        cols = ("detalle", "tipo", "info", "filas")
        self.tv_esq = ttk.Treeview(t, columns=cols, show="tree headings")
        self.tv_esq.heading("#0", text="Tabla / columna / FK")
        self.tv_esq.column("#0", width=300)
        for c, w in zip(cols, (220, 120, 330, 90)):
            self.tv_esq.heading(c, text=c.capitalize())
            self.tv_esq.column(c, width=w)
        self.tv_esq.pack(fill="both", expand=True)
        # nosql
        self.txt_nosql = {}
        for clave, titulo in (("mongo", "MongoDB"), ("cassandra", "Cassandra"), ("neo4j", "Neo4j")):
            self.txt_nosql[clave] = self._texto(self._tab("Modelado " + titulo))

    def _tab(self, titulo):
        f = ttk.Frame(self.nb, padding=6)
        self.nb.add(f, text=titulo)
        return f

    def _texto(self, padre, panel=False):
        w = scrolledtext.ScrolledText(padre, wrap="none", font=("Menlo", 11) if True else None, height=10)
        if panel:
            padre.add(w, weight=1)
        else:
            w.pack(fill="both", expand=True)
        return w

    def _consola(self):
        f = ttk.LabelFrame(self, text="Consola de eventos", padding=4)
        f.pack(side="bottom", fill="x", padx=10, pady=(0, 10))
        self.consola = scrolledtext.ScrolledText(f, height=8, state="disabled", font=("Menlo", 10),
                                                 background="#101418", foreground="#d6e2ee")
        self.consola.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ acciones
    def escribir(self, w, txt):
        w.configure(state="normal")
        w.delete("1.0", "end")
        w.insert("1.0", txt)

    def log(self, msg):
        self.consola.configure(state="normal")
        self.consola.insert("end", msg + "\n")
        self.consola.see("end")
        self.consola.configure(state="disabled")

    def verificar_servicios(self):
        def tarea():
            for clave in self.luces:
                ok, det = rel.servicio_ok(clave)
                self.cola.put(("luz", {"clave": clave, "ok": ok, "detalle": det}))
        threading.Thread(target=tarea, daemon=True).start()

    def elegir_script(self):
        ruta = filedialog.askopenfilename(title="Script SQL", initialdir=str(RAIZ / "ejemplos_sql"),
                                          filetypes=[("SQL", "*.sql"), ("Todos", "*.*")])
        if ruta:
            self.cargar_ruta(ruta)

    def cargar_ruta(self, ruta):
        self.ruta = Path(ruta)
        texto = self.ruta.read_text(encoding="utf-8", errors="replace")
        self.lbl_ruta.config(text=self.ruta.name)
        self.escribir(self.txt_original, texto)
        self.nb.select(0)
        self.log("Script cargado: %s (%d caracteres)" % (self.ruta.name, len(texto)))

    def _registros(self):
        try:
            n = int(self.var_n.get())
        except ValueError:
            n = None
        if n is None or not REG_MIN <= n <= REG_MAX:
            messagebox.showerror("Cantidad invalida", "Escribe un numero entre %d y %d." % (REG_MIN, REG_MAX))
            return None
        return n

    def _preparar(self):
        if self.ocupado:
            return False
        texto = self.txt_original.get("1.0", "end").strip()
        if not texto:
            messagebox.showwarning("Falta el script", "Primero selecciona un archivo .sql.")
            return False
        n = self._registros()
        if n is None:
            return False
        return texto, n

    def ejecutar_todo(self):
        p = self._preparar()
        if p:
            self.pipeline.cargar(p[0], p[1])
            self.barra["value"] = 0
            self._lanzar(self.pipeline.completo)

    def ejecutar_fase(self, i):
        if self.ocupado:
            return
        if i == 1:
            p = self._preparar()
            if not p:
                return
            self.pipeline.cargar(p[0], p[1])
        else:
            n = self._registros()
            if n is None:
                return
            self.pipeline.ctx.registros = n
        self._lanzar(getattr(self.pipeline, "fase%d" % i))

    def _lanzar(self, fn):
        self.ocupado = True
        for b in [self.btn_todo] + self.btns_fase:
            b.state(["disabled"])
        self.lbl_prog.config(text="Trabajando...")

        def trabajo():
            try:
                fn()
                self.cola.put(("fin", {}))
            except Exception as e:  # noqa: BLE001
                self.cola.put(("error", {"msg": "%s: %s" % (type(e).__name__, e)}))
        threading.Thread(target=trabajo, daemon=True).start()

    def _sondear(self):
        try:
            while True:
                ev, d = self.cola.get_nowait()
                self._atender(ev, d)
        except queue.Empty:
            pass
        self.after(100, self._sondear)

    def _atender(self, ev, d):
        if ev == "log":
            self.log(d["msg"])
        elif ev == "progreso":
            self.barra["value"] = d["valor"] * 100
            self.lbl_prog.config(text="%d%%  %s" % (d["valor"] * 100, d["texto"]))
        elif ev == "luz":
            self.luces[d["clave"]].itemconfig("luz", fill=COLORES["ok" if d["ok"] else "mal"])
            if not d["ok"]:
                self.log("  [%s] no responde: %s" % (d["clave"], d["detalle"]))
        elif ev in ("fin", "error"):
            self.ocupado = False
            for b in [self.btn_todo] + self.btns_fase:
                b.state(["!disabled"])
            if ev == "error":
                self.log("ERROR -> " + d["msg"])
                self.lbl_prog.config(text="Se detuvo con error")
                messagebox.showerror("El flujo se detuvo", d["msg"])
            else:
                self.lbl_prog.config(text="Terminado")
        elif ev == "resultado":
            getattr(self, "_ver_" + d["nombre"])(d["datos"])

    # ------------------------------------------------------------------ visores
    def _ver_deteccion(self, d):
        self.lbl_motor.config(text="Motor detectado: %s   (margen %d%s)" % (
            rel.MOTORES[d["dialecto"]], d["margen"], " - ambiguo, se confirmo en el motor real" if d["ambiguo"] else ""))
        self.lbl_puntaje.config(text="Puntaje MySQL: %d   |   Puntaje PostgreSQL: %d   |   Texto ignorado (comentarios/literales): %d caracteres" % (
            d["puntajes"]["mysql"], d["puntajes"]["postgresql"], d["caracteres_descartados"]))
        self.tv_pat.delete(*self.tv_pat.get_children())
        for p in d["patrones"]:
            self.tv_pat.insert("", "end", values=(rel.MOTORES[p["motor"]], p["patron"], p["ocurrencias"], p["peso"], p["subtotal"]))
        self.nb.select(1)

    def _ver_correccion(self, d):
        lineas = []
        for h in d["historial"]:
            lineas.append("Intento %d: %d error(es) del motor, %d aviso(s) de sqlglot%s" % (
                h["intento"], len(h["motor"]), len(h["estaticos"]), ("  [modelo: %s]" % h["modelo"]) if "modelo" in h else ""))
            for e in h["motor"]:
                lineas.append("    sentencia #%s: %s" % (e["sentencia"], e["mensaje"]))
        lineas.append("")
        lineas.append("RESULTADO: " + ("script valido en el motor real" if d["valido"] else "sigue con errores"))
        self.escribir(self.txt_hist, "\n".join(lineas))
        self.lbl_valido.config(text="Valido en el motor" if d["valido"] else "Con errores",
                               foreground=COLORES["ok" if d["valido"] else "mal"])
        a, b = d["original"].splitlines(), d["corregido"].splitlines()
        self.escribir(self.txt_a, "\n".join(a))
        self.escribir(self.txt_b, "\n".join(b))
        sm = difflib.SequenceMatcher(None, a, b)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            for i in range(i1, i2):
                self.txt_a.tag_add("solo" if op == "delete" else "cambio", "%d.0" % (i + 1), "%d.end" % (i + 1))
            for j in range(j1, j2):
                self.txt_b.tag_add("cambio", "%d.0" % (j + 1), "%d.end" % (j + 1))
        self.corregido = d["corregido"]
        if d["original"].strip() != d["corregido"].strip():
            self.nb.select(2)

    def guardar_corregido(self):
        txt = self.txt_b.get("1.0", "end").strip()
        if not txt:
            return
        base = (self.ruta.stem if self.ruta else "script") + "_corregido.sql"
        ruta = filedialog.asksaveasfilename(initialfile=base, defaultextension=".sql", filetypes=[("SQL", "*.sql")])
        if ruta:
            Path(ruta).write_text(txt + "\n", encoding="utf-8")
            self.log("Script corregido guardado en " + ruta)

    def _ver_catalogo(self, cat):
        self.tv_esq.delete(*self.tv_esq.get_children())
        nfk = 0
        for nombre, t in cat["tables"].items():
            nfk += len(t["fks"])
            nodo = self.tv_esq.insert("", "end", iid="t_" + nombre, text=nombre, open=True,
                                      values=("PK: " + (", ".join(t["pk"]) or "-"), "tabla", "%d columnas" % len(t["columns"]), ""))
            for c in t["columns"]:
                marca = ("PK " if c["name"] in t["pk"] else "") + ("auto " if c["auto"] else "") + ("NOT NULL" if not c["nullable"] else "NULL")
                self.tv_esq.insert(nodo, "end", text="  " + c["name"], values=("", c["tipo_crudo"], marca, ""))
            for fk in t["fks"]:
                self.tv_esq.insert(nodo, "end", text="  FK " + ", ".join(fk["cols"]), values=(
                    "-> %s(%s)" % (fk["ref_table"], ", ".join(fk["ref_cols"])), "clave foranea", fk["name"], ""))
        self.lbl_esq.config(text="Verificado en %s real (information_schema): %d tablas, %d claves foraneas." % (
            rel.MOTORES[cat["dialecto"]], len(cat["tables"]), nfk))
        self.nb.select(3)

    def _ver_poblado(self, d):
        for nombre, v in d["tablas"].items():
            if self.tv_esq.exists("t_" + nombre):
                self.tv_esq.set("t_" + nombre, "filas", "%d / %d" % (v["contadas"], v["pedidas"]))
        if d["correcciones"]:
            self.log("Correcciones automaticas aplicadas: %d" % len(d["correcciones"]))

    def _ver_mongo(self, d):
        t = ["JUSTIFICACION DEL MODELO (agente MongoDB)", ""] + ["- " + j for j in d["justificacion"]]
        t += ["", "DOCUMENTOS INSERTADOS"] + ["  %s: %d" % (k, v) for k, v in d["colecciones"].items()]
        t += ["", "EJEMPLO DE DOCUMENTO", json.dumps(d["ejemplo"], indent=2, default=str, ensure_ascii=False)]
        t += ["", "VERIFICAR:  mongosh --port 27018  ->  use poliglota; show collections; db.<coleccion>.find().limit(2)"]
        self.escribir(self.txt_nosql["mongo"], "\n".join(t))

    def _ver_cassandra(self, d):
        t = ["JUSTIFICACION DEL MODELO (agente Cassandra, guiado por consultas)", ""] + ["- " + j for j in d["justificacion"]]
        t += ["", "FILAS CARGADAS"] + ["  %s: %d" % (k, v) for k, v in d["tablas"].items()]
        t += ["", "CQL EJECUTADO"] + [s + ";" for s in d["cql"]]
        t += ["", "VERIFICAR:  docker exec -it poli_cassandra cqlsh  ->  USE %s; DESCRIBE TABLES; SELECT * FROM <tabla> LIMIT 5;" % d["keyspace"]]
        self.escribir(self.txt_nosql["cassandra"], "\n".join(t))

    def _ver_neo4j(self, d):
        t = ["JUSTIFICACION DEL MODELO (agente Neo4j)", ""] + ["- " + j for j in d["justificacion"]]
        t += ["", "NODOS CARGADOS"] + ["  :%s  %d" % (k, v) for k, v in d["conteos"]["nodos"].items()]
        t += ["", "RELACIONES CARGADAS"] + ["  %s  %d" % (k, v) for k, v in d["conteos"]["relaciones"].items()]
        t += ["", "VERIFICAR en Neo4j Browser (http://localhost:7475, usuario neo4j):", "  " + d["consulta_demo"]]
        self.escribir(self.txt_nosql["neo4j"], "\n".join(t))


def iniciar():
    app = Aplicacion()
    app.mainloop()
