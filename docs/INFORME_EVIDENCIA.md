# Informe de evidencia tecnica - Migrador poliglota multi-agente

**Autor:** Simon Arango Uribe  
**Asignatura:** Bases de Datos II - Politecnico Colombiano Jaime Isaza Cadavid  
**Docente:** Manolo Pajaro Borras  
**Fecha:** 11 de diciembre de 2026

## 1. Descripcion del proyecto

Aplicacion de escritorio en Python (Tkinter) que recibe un script SQL de MySQL o PostgreSQL, aunque tenga errores, y ejecuta un flujo de seis agentes sobre contenedores Docker: (1) detecta el motor y corrige el script con ayuda de Gemini, validandolo contra el motor real; (2) crea las tablas en una base sandbox e inspecciona el catalogo; (3) las puebla con datos sinteticos en la cantidad exacta pedida; (4) migra a MongoDB; (5) migra a Cassandra; (6) migra a Neo4j. Cada agente NoSQL explica en la interfaz por que modelo los datos de esa manera.

La prueba que se documenta aqui uso el script ejemplos_sql/tienda_postgres.sql (5 tablas, 4 claves foraneas, con errores intencionales) y 10 registros por tabla.

## 2. Arquitectura

El codigo esta separado en capas: interfaz (app/ui), orquestador (app/pipeline.py), agentes (app/agents) y conexion a bases de datos (app/db). La interfaz solo muestra datos y lanza las fases en un hilo aparte, por eso no se congela mientras trabaja. La clave de Gemini se lee de la variable de entorno GEMINI_API_KEY (archivo .env fuera de git).

| Servicio | Contenedor | Puerto en el equipo |
|---|---|---|
| PostgreSQL 16 | poli_postgres | 5433 |
| MySQL 8.4 | poli_mysql | 3307 |
| MongoDB 7 | poli_mongo | 27018 |
| Cassandra 5.0 | poli_cassandra | 9043 |
| Neo4j 5 | poli_neo4j | 7475 (navegador) / 7688 (bolt) |

| Fase | Agente | Que hace |
|---|---|---|
| 1 | Deteccion y correccion | Quita comentarios y textos entre comillas, puntua patrones por motor, valida con sqlglot, prueba el script en el motor real (transaccion con ROLLBACK) y pide la correccion a Gemini en un ciclo de reintentos |
| 2 | Inspeccion | Crea las tablas en la base sandbox y lee information_schema: tablas, tipos, PK, FK, UNIQUE y CHECK |
| 3 | Poblado sintetico | Inserta exactamente N filas por tabla, padres primero, respetando UNIQUE, CHECK y FK |
| 4 | MongoDB | Embebe relaciones 1:N fuertes y referencia las N:M o independientes |
| 5 | Cassandra | Modelo guiado por consultas: una tabla por consulta, con partition key y clustering explicitos |
| 6 | Neo4j | Tablas a nodos; claves foraneas y tablas puente a relaciones dirigidas |

## 3. Evidencia de la interfaz

### 3.1 Deteccion del motor y correccion del script

La aplicacion detecto PostgreSQL con 12 puntos contra 0 de MySQL (patron SERIAL). El script original traia comentarios y un texto por defecto que mencionan AUTO_INCREMENT y ENGINE=InnoDB; esos 231 caracteres de comentarios y literales se ignoran antes de puntuar, por eso no confunden la deteccion. El motor real encontro 4 errores en la primera prueba (coma faltante, tabla categoria_producto inexistente, tipo timestampz inexistente y el error en cascada de pedidos); tras la correccion con Gemini el script quedo valido.

![Figura 1. Auditoria SQL: motor detectado, puntajes, patrones e historial de correccion. Se ven los cinco servicios en verde, el control de registros y los botones por fase.](capturas/01_auditoria.png)

*Figura 1. Auditoria SQL: motor detectado, puntajes, patrones e historial de correccion. Se ven los cinco servicios en verde, el control de registros y los botones por fase.*

![Figura 2. Original vs corregido: la linea modificada (coma que faltaba despues de nombre VARCHAR(80) NOT NULL) aparece resaltada; el estado dice Valido en el motor.](capturas/02_original_vs_corregido.png)

*Figura 2. Original vs corregido: la linea modificada (coma que faltaba despues de nombre VARCHAR(80) NOT NULL) aparece resaltada; el estado dice Valido en el motor.*

### 3.2 Esquema verificado en el motor

Despues de crear las tablas en la base sandbox, la aplicacion lee information_schema y muestra 5 tablas y 4 claves foraneas. La columna Filas confirma que cada tabla quedo con 10 de 10 registros.

![Figura 3. Esquema verificado en PostgreSQL real: PK, FK, tipos y filas por tabla (10/10).](capturas/03_esquema_verificado.png)

*Figura 3. Esquema verificado en PostgreSQL real: PK, FK, tipos y filas por tabla (10/10).*

### 3.3 Justificacion de los agentes NoSQL

![Figura 4. Modelado MongoDB: coleccion pedidos con detalle_pedido embebido; categorias, clientes y productos como colecciones independientes (10 documentos cada una).](capturas/04_modelado_mongodb.png)

*Figura 4. Modelado MongoDB: coleccion pedidos con detalle_pedido embebido; categorias, clientes y productos como colecciones independientes (10 documentos cada una).*

![Figura 5. Modelado Cassandra: una tabla por consulta (por clave primaria, por columna unica y por clave foranea) con partition key y clustering indicados.](capturas/05_modelado_cassandra.png)

*Figura 5. Modelado Cassandra: una tabla por consulta (por clave primaria, por columna unica y por clave foranea) con partition key y clustering indicados.*

![Figura 6. Modelado Neo4j: 5 etiquetas de nodo y 4 relaciones PERTENECE_A dirigidas, de la tabla hija hacia la tabla padre.](capturas/06_modelado_neo4j.png)

*Figura 6. Modelado Neo4j: 5 etiquetas de nodo y 4 relaciones PERTENECE_A dirigidas, de la tabla hija hacia la tabla padre.*

## 4. Verificacion de los datos migrados en cada motor

### 4.1 PostgreSQL

Conteo de filas en la base poli_sandbox del contenedor poli_postgres: 10 clientes, 10 pedidos y 10 productos.

![Figura 7. Consulta con psql dentro del contenedor poli_postgres.](capturas/07_postgresql.png)

*Figura 7. Consulta con psql dentro del contenedor poli_postgres.*

### 4.2 MongoDB

El pedido 1 se guardo como un solo documento con su arreglo detalle_pedido embebido (2 lineas de detalle), de modo que una lectura trae el agregado completo.

![Figura 8. mongosh: db.pedidos.findOne() en la base poliglota.](capturas/08_mongodb.png)

*Figura 8. mongosh: db.pedidos.findOne() en la base poliglota.*

### 4.3 Cassandra

El keyspace poliglota tiene 11 tablas. La consulta pedidos_por_cliente usa id_cliente como partition key e id_pedido como clustering key, y trae copiados el nombre, el email y la ciudad del cliente para no necesitar un JOIN.

![Figura 9. cqlsh: DESCRIBE TABLES y SELECT sobre pedidos_por_cliente (5 filas).](capturas/09_cassandra.png)

*Figura 9. cqlsh: DESCRIBE TABLES y SELECT sobre pedidos_por_cliente (5 filas).*

### 4.4 Neo4j

Neo4j Browser informa 50 nodos (5 etiquetas por 10 nodos) y 40 relaciones PERTENECE_A (4 claves foraneas por 10 filas). La consulta MATCH p=()-[]->() RETURN p LIMIT 50 devuelve 40 caminos, es decir, todas las relaciones.

![Figura 10. Neo4j Browser: grafo resultante con nodos Categoria, Cliente, DetallePedido, Pedido y Producto.](capturas/10_neo4j.png)

*Figura 10. Neo4j Browser: grafo resultante con nodos Categoria, Cliente, DetallePedido, Pedido y Producto.*

## 5. Decisiones de modelado

- MongoDB: detalle_pedido se embebe en pedidos porque es una relacion 1:N fuerte (una linea de detalle no se consulta sin su pedido y ninguna otra tabla la referencia). clientes, categorias y productos quedan como colecciones aparte porque se consultan y actualizan por su cuenta; productos conserva la referencia id_categoria.
- Cassandra: no hay JOIN, asi que cada consulta de negocio tiene su tabla. Por cada FK hay una tabla 'hijas por padre' (por ejemplo pedidos_por_cliente) con la clave foranea como partition key y la clave de la hija como clustering key; las columnas del padre se copian (desnormalizacion). Las columnas UNIQUE (email, nombre) tienen su propia tabla de busqueda.
- Neo4j: cada tabla de entidad es un nodo con etiqueta en singular y sus columnas como propiedades; cada clave foranea es una relacion dirigida (hija)-[:PERTENECE_A]->(padre). Las tablas puente N:M, cuando existen, se convierten en una relacion directa con sus atributos como propiedades.

## 6. Pruebas

Las pruebas automaticas (pytest) cubren el detector de dialecto (comentarios y literales ignorados) y el flujo completo contra PostgreSQL y MySQL reales con los dos scripts de ejemplo; en ellas Gemini y los motores NoSQL se simulan. Ademas se probo el poblado con 1, 5 y 50 registros por tabla en ambos motores relacionales, con claves compuestas, auto-referencias, ENUM, UUID y restricciones CHECK. El recorrido completo con los cinco contenedores reales es el que muestran las capturas de este informe.

## 7. Limitaciones conocidas

- Solo se inspecciona el esquema public en PostgreSQL y la base activa en MySQL.
- Las sentencias INSERT del script se validan pero no se cargan: los datos de la sandbox son sinteticos.
- Los CHECK con expresiones muy complejas (expresiones regulares, funciones) se resuelven por ensayo y error y no por analisis.
- La correccion depende de la disponibilidad de la API de Gemini; el sistema prueba varios modelos en orden si alguno esta saturado o retirado.

## 8. Conclusiones

Separar la interfaz, los agentes y la conexion a datos permitio probar cada parte por su cuenta y mantener la interfaz fluida mientras corren los agentes. Validar el script contra el motor real, y no solo con un analizador de sintaxis, detecta errores semanticos como una clave foranea hacia una tabla que no existe. Los tres modelos NoSQL parten de las mismas tablas pero responden a preguntas distintas: documentos para leer agregados completos, tablas por consulta para lecturas rapidas sin JOIN y grafo para recorrer relaciones. Como mejora futura queda cargar tambien los INSERT originales del script y soportar varios esquemas en PostgreSQL.

## 9. Enlaces

- Repositorio: https://github.com/simonarango82232/Bases2
