"""Capa de conexion a los motores NoSQL (MongoDB, Cassandra, Neo4j)."""
from app.config import cfg, cfg_int


def mongo_cliente():
    from pymongo import MongoClient
    return MongoClient(cfg("MONGO_URI", "mongodb://localhost:27018"), serverSelectionTimeoutMS=5000)


def mongo_base(cliente=None):
    cliente = cliente or mongo_cliente()
    return cliente[cfg("MONGO_DB", "poliglota")]


def cassandra_sesion(keyspace=None):
    from cassandra.cluster import Cluster
    cluster = Cluster([cfg("CASSANDRA_HOST", "127.0.0.1")], port=cfg_int("CASSANDRA_PORT", 9043),
                      connect_timeout=15)
    sesion = cluster.connect(keyspace) if keyspace else cluster.connect()
    sesion.default_timeout = 60  # crear/borrar keyspaces en Cassandra es lento
    return sesion


def neo4j_driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(cfg("NEO4J_URI", "bolt://localhost:7688"),
                                auth=(cfg("NEO4J_USER", "neo4j"), cfg("NEO4J_PASSWORD", "neo4j_lab_123")))
