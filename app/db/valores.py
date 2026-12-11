"""Conversion de valores leidos del motor relacional a tipos que aceptan los destinos NoSQL."""
import datetime as dt
import json
import uuid
from decimal import Decimal


def para_mongo(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day)
    if isinstance(v, (dt.time, dt.timedelta)):
        return str(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v)
    if isinstance(v, set):
        return list(v)
    return v


def para_neo4j(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (dt.time, dt.timedelta, uuid.UUID)):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if isinstance(v, (dict, list)):
        return json.dumps(v, default=str)
    return v


def para_cassandra(v, tipo):
    if v is None:
        return None
    if tipo == "uuid":
        return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))
    if tipo == "json":
        return v if isinstance(v, str) else json.dumps(v, default=str)
    if tipo == "time":
        if isinstance(v, dt.timedelta):
            total = int(v.total_seconds())
            return "%02d:%02d:%02d" % (total // 3600, (total % 3600) // 60, total % 60)
        return str(v)
    if tipo == "decimal" and not isinstance(v, Decimal):
        return Decimal(str(v))
    if tipo == "timestamp" and isinstance(v, dt.date) and not isinstance(v, dt.datetime):
        return dt.datetime(v.year, v.month, v.day)
    if tipo == "blob":
        return bytes(v)
    if tipo in ("int", "bigint", "smallint", "tinyint"):
        return int(v)
    if tipo == "bool":
        return bool(v)
    if tipo == "text":
        return v if isinstance(v, str) else str(v)
    return v
