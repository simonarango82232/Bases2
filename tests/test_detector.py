from app.agents.detector import detectar_dialecto, limpiar_sql


def test_comentarios_y_literales_no_cuentan():
    sql = """-- AUTO_INCREMENT ENGINE=InnoDB
    /* UNSIGNED ZEROFILL */ CREATE TABLE t (id SERIAL PRIMARY KEY, nota TEXT DEFAULT 'ENGINE=InnoDB AUTO_INCREMENT');"""
    d = detectar_dialecto(sql)
    assert d.dialecto == "postgresql" and d.puntajes["mysql"] == 0


def test_mysql_con_errores():
    sql = "CREATE TABLE `a` (id INT AUTO_INCREMNT PRIMARY KEY, x TINYINT UNSIGNED) ENGINE=InnoDB;"
    assert detectar_dialecto(sql).dialecto == "mysql"


def test_limpiar_literal_con_comilla_escapada():
    assert "ENGINE" not in limpiar_sql("SELECT 'it''s ENGINE=x';")


def test_dollar_quote_y_hash_comment():
    assert "AUTO_INCREMENT" not in limpiar_sql("# AUTO_INCREMENT\nSELECT $$ AUTO_INCREMENT $$;")
