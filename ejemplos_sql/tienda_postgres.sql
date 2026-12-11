-- Tienda en linea (PostgreSQL)
-- OJO: este comentario menciona AUTO_INCREMENT y ENGINE=InnoDB de una version vieja en MySQL,
-- pero eso no debe contar para detectar el motor.
CREATE TABLE categorias (
    id_categoria SERIAL PRIMARY KEY,
    nombre VARCHAR(60) NOT NULL UNIQUE,
    descripcion TEXT DEFAULT 'migrado con ENGINE=InnoDB y AUTO_INCREMENT'
);

CREATE TABLE clientes (
    id_cliente SERIAL PRIMARY KEY,
    nombre VARCHAR(80) NOT NULL
    email VARCHAR(120) NOT NULL UNIQUE,
    ciudad VARCHAR(60),
    fecha_registro DATE DEFAULT CURRENT_DATE
);

CREATE TABLE productos (
    id_producto SERIAL PRIMARY KEY,
    nombre VARCHAR(100) NOT NULL,
    precio NUMERIC(10,2) NOT NULL CHECK (precio > 0),
    stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
    id_categoria INTEGER NOT NULL REFERENCES categoria_producto(id_categoria)
);

CREATE TABLE pedidos (
    id_pedido SERIAL PRIMARY KEY,
    id_cliente INTEGER NOT NULL REFERENCES clientes(id_cliente),
    fecha TIMESTAMPZ NOT NULL DEFAULT NOW(),
    estado VARCHAR(20) NOT NULL CHECK (estado IN ('pendiente','pagado','enviado'))
);

CREATE TABLE detalle_pedido (
    id_detalle SERIAL PRIMARY KEY,
    id_pedido INTEGER NOT NULL REFERENCES pedidos(id_pedido),
    id_producto INTEGER NOT NULL REFERENCES productos(id_producto),
    cantidad INTEGER NOT NULL CHECK (cantidad BETWEEN 1 AND 20),
    precio_unitario NUMERIC(10,2) NOT NULL
);
