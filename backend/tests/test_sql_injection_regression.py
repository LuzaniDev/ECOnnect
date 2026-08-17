"""Teste de regressao estatico para o achado de SQL injection em
GET /api/client-billing/clientes (backend/app/routers/client_billing.py).

Nao levanta um servidor real; le o codigo-fonte e garante que os padroes
vulneraveis (interpolacao direta de `nome`/`tipo` na string SQL) nao voltem,
e que o padrao seguro (placeholders `?` + params na tupla) continua em uso.
"""
from pathlib import Path

SOURCE = (Path(__file__).parent.parent / "app" / "routers" / "client_billing.py").read_text(encoding="utf-8")


def test_tipo_nao_e_interpolado_direto_na_query():
    assert "quoted = " not in SOURCE
    assert 'f"AND Clg.TipoCliente IN ({quoted})"' not in SOURCE


def test_nome_nao_usa_escaping_manual():
    assert "nome.replace(\"'\", \"''\")" not in SOURCE


def test_query_de_clientes_usa_placeholders_parametrizados():
    assert "AND UPPER(Clg.Nome) STARTING WITH UPPER(?)" in SOURCE
    assert "AND Clg.Nome CONTAINING ?" in SOURCE
    assert "cursor.execute(sql, tuple(params))" in SOURCE
