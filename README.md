# Migrador poliglota multi-agente (SQL -> MongoDB, Cassandra y Neo4j)

Proyecto final de Bases de Datos II. Aplicacion de escritorio (Tkinter) que recibe un script SQL de **MySQL o PostgreSQL**, aunque tenga errores, y orquesta seis agentes sobre contenedores Docker:

| # | Agente | Que hace |
|---|--------|----------|
| 1 | Deteccion y correccion | Quita comentarios y textos entre comillas, puntua patrones por motor, valida con `sqlglot`, ejecuta el script en el motor real (transaccion + ROLLBACK) y pide a **Gemini** que lo corrija en un ciclo de reintentos |
| 2 | Inspeccion | Crea las tablas en una base sandbox y lee `information_schema` (tablas, tipos, PK, FK, UNIQUE, CHECK) |
| 3 | Poblado sintetico | Inserta **exactamente** N filas por tabla (padres primero), respetando UNIQUE/CHECK/FK y corrigiendo solo los rechazos del motor |
| 4 | MongoDB | Embebe 1:N fuerte y referencia N:M / entidades independientes |
| 5 | Cassandra | Modelo guiado por consultas: una tabla por consulta, particion y clustering explicitos |
| 6 | Neo4j | Tablas -> nodos, FK y tablas puente -> relaciones dirigidas con propiedades |

## Estructura

```
main.py                 punto de entrada
docker-compose.yml      PostgreSQL, MySQL, MongoDB, Cassandra y Neo4j
app/ui/                 interfaz (solo presenta y lanza hilos)
app/pipeline.py         orquestador de las 6 fases
app/agents/             logica de cada agente
app/db/                 capa de conexion (relacional y NoSQL)
ejemplos_sql/           scripts de prueba con errores (1 MySQL y 1 PostgreSQL)
docs/                   informe de evidencia tecnica (PDF y Markdown) y capturas
tests/                  pruebas (pytest)
```

## Instalacion paso a paso (macOS, Apple Silicon)

1. **Docker Desktop**: instalalo, abrelo y espera a que diga *Engine running*.
2. **Python 3.12 con Tkinter**:
   ```bash
   brew install python@3.12 python-tk@3.12
   ```
3. **Clonar el repositorio y entrar**:
   ```bash
   git clone https://github.com/simonarango82232/Bases2.git
   cd Bases2
   ```
4. **Entorno virtual y dependencias**:
   ```bash
   python3.12 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```
5. **Clave de Gemini** (nunca va en el codigo):
   ```bash
   cp .env.example .env
   open -e .env
   ```
   Pega tu clave despues de `GEMINI_API_KEY=` (se saca gratis en https://aistudio.google.com/apikey), guarda y cierra. El archivo `.env` esta en `.gitignore`, no se sube.
6. **Levantar los 5 contenedores** (Cassandra tarda 1-2 minutos en estar lista):
   ```bash
   docker compose up -d
   docker compose ps
   ```
   Espera a que los cinco digan `healthy`.
7. **Abrir la aplicacion**:
   ```bash
   python main.py
   ```
   Los cinco puntos de arriba deben ponerse verdes (boton *Verificar*).

## Uso

1. *Seleccionar script .sql* (por ejemplo `ejemplos_sql/tienda_postgres.sql`). Se ve el texto original.
2. Escribir cuantos registros por tabla (1 a 50).
3. *Ejecutar flujo completo* (o cada fase por separado con los botones 1-6). La barra y la consola avanzan sin congelar la ventana.
4. Revisar las pestanas: **Auditoria SQL** (motor, patrones, puntaje, historial), **Original vs corregido** (con boton para guardar), **Esquema verificado** (tablas, PK, FK y filas) y **Modelado MongoDB / Cassandra / Neo4j** (justificacion de cada agente).

## Puertos y credenciales de laboratorio

Usan puertos distintos a los habituales para no chocar con servicios instalados en el Mac.

| Servicio | Puerto | Usuario / clave |
|----------|--------|-----------------|
| PostgreSQL | 5433 | postgres / postgres_lab (base `poli_sandbox`) |
| MySQL | 3307 | root / mysql_lab (base `poli_sandbox`) |
| MongoDB | 27018 | sin clave (base `poliglota`) |
| Cassandra | 9043 | sin clave (keyspace `poliglota`) |
| Neo4j Browser | http://localhost:7475 (bolt 7688) | neo4j / neo4j_lab_123 |

## Como verificar los datos migrados

- **PostgreSQL / MySQL (DBeaver)**: conectar con los datos de arriba, base `poli_sandbox`.
- **MongoDB**: `docker exec -it poli_mongo mongosh` -> `use poliglota` -> `show collections` -> `db.<coleccion>.find().limit(2)`
- **Cassandra**: `docker exec -it poli_cassandra cqlsh` -> `USE poliglota; DESCRIBE TABLES; SELECT * FROM <tabla> LIMIT 5;`
- **Neo4j**: abrir http://localhost:7475 y ejecutar `MATCH p=()-[]->() RETURN p LIMIT 50`

## Pruebas

```bash
pytest -q
```
Las pruebas de integracion usan los motores reales (si no estan arriba se omiten) y simulan a Gemini, MongoDB, Cassandra y Neo4j.

## Seguridad

- La clave de Gemini solo se lee de la variable de entorno `GEMINI_API_KEY` (archivo `.env` local, excluido de git).
- Las credenciales de Docker son de laboratorio y se pueden cambiar en `.env`.
- Las pruebas sobre el script del usuario se hacen en transaccion con ROLLBACK (PostgreSQL) o en una base temporal que se elimina (MySQL, porque su DDL hace commit implicito).

## Limitaciones conocidas

- Solo se inspecciona el esquema `public` en PostgreSQL y la base activa en MySQL.
- Las sentencias `INSERT` del script se validan pero no se cargan: los datos de la sandbox son los sinteticos.
- Los CHECK con expresiones muy complejas (regex, funciones) se resuelven por ensayo y error (auto-ajuste), no por analisis.
