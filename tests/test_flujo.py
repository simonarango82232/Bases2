"""Pruebas de integracion: usan PostgreSQL y MySQL reales (los del docker-compose) y simulan Gemini y los NoSQL.
Ejecutar:  pytest -q   (con los contenedores arriba)"""
from pathlib import Path

import mongomock
import pytest

from app.agents import cassandra_agent, llm, neo4j_agent
from app.db import nosql
from app.db import relacional as rel
from app.pipeline import Pipeline

EJ = Path(__file__).resolve().parent.parent / "ejemplos_sql"


def arreglar(script, dialecto):
    """Simula a Gemini arreglando los errores de los ejemplos."""
    s = script.replace("nombre VARCHAR(80) NOT NULL\n    email", "nombre VARCHAR(80) NOT NULL,\n    email")
    s = s.replace("categoria_producto", "categorias").replace("TIMESTAMPZ", "TIMESTAMPTZ")
    s = s.replace("REFERENCES departamentos(id_dpto)", "REFERENCES departamentos(id_departamento)")
    s = s.replace("observacion VARCHAR DEFAULT", "observacion VARCHAR(100) DEFAULT")
    return s


@pytest.fixture(autouse=True)
def falso_gemini(monkeypatch):
    def gen(prompt, sistema=None):
        script = prompt.split("Script:\n", 1)[1]
        return arreglar(script, None), "modelo-simulado"
    monkeypatch.setattr(llm, "generar", gen)


@pytest.mark.parametrize("archivo,dialecto,n", [("tienda_postgres.sql", "postgresql", 7), ("universidad_mysql.sql", "mysql", 12)])
def test_flujo_relacional_y_nosql(archivo, dialecto, n, monkeypatch):
    try:
        rel.conectar(dialecto).close()
    except rel.ErrorConexion:
        pytest.skip("motor no disponible")
    eventos = []
    p = Pipeline(lambda e, d: eventos.append((e, d)))
    p.cargar((EJ / archivo).read_text(), n)
    p.fase1()
    assert p.ctx.dialecto == dialecto and p.ctx.valido
    p.fase2()
    assert p.ctx.catalogo["tables"]
    p.fase3()
    for t, v in p.ctx.poblado["tablas"].items():
        assert v["contadas"] == n, (t, v)
    # MongoDB simulado
    cliente = mongomock.MongoClient()
    monkeypatch.setattr(nosql, "mongo_cliente", lambda: cliente)
    p.fase4()
    docs = p.ctx.resultados["mongo"]
    assert docs["colecciones"] and all(c == n for c in docs["colecciones"].values() if c)
    # Cassandra / Neo4j: planes y sentencias generadas
    plan = cassandra_agent.planificar(p.ctx.catalogo)
    ddl = cassandra_agent.cql_crear(plan, "poliglota")
    assert ddl[0].startswith("CREATE KEYSPACE") and len(ddl) > 3
    nodos, rels = neo4j_agent.construir(p.ctx.catalogo, neo4j_agent.planificar(p.ctx.catalogo), mongo_leer(p))
    assert nodos and rels


def mongo_leer(p):
    from app.agents import mongo_agent
    return mongo_agent.leer_datos(p.ctx.catalogo)
