import json
from datetime import date, timedelta

from app.services.client_billing_service import _substitute_placeholders, _today_local


def _make_row(overrides=None):
    """Monta uma linha no formato retornado por COBRANCA_SQL (35 colunas,
    indices 0-34 — ver client_billing_service.COBRANCA_SQL)."""
    overrides = overrides or {}
    row = [
        "01",                  # 0  empresa
        "Empresa Teste",       # 1  nome_fantasia
        "123",                 # 2  cliente
        "Fulano de Tal",       # 3  nome
        "000.000.000-00",      # 4  cpf_cnpj
        "5511999999999",       # 5  fone/phone
        "Rua X",               # 6  endereco
        "10",                  # 7  numero
        "Centro",               # 8  bairro
        "",                    # 9  regiao
        "Sao Paulo",           # 10 cidade
        5,                     # 11 dias_carencia
        1,                     # 12 id_documento
        "100/1",               # 13 documento
        "DUP",                 # 14 abreviatura
        0,                     # 15 atrazo (literal, nao usado)
        date(2026, 7, 1),      # 16 emissao
        None,                  # 17 vencimento (setado abaixo)
        1000.0,                # 18 valor
        0.0,                   # 19 capital_recebido
        1000.0,                # 20 valor_pendente
        2.0,                   # 21 multa (%)
        1.0,                   # 22 juros (%)
        "S",                   # 23 tipo_juro (simples)
        1,                     # 24 idtrecparcela
        "",                    # 25 portador
        1,                     # 26 parcela
        "",                    # 27 nosso_numero (literal, sobrescrito por 34)
        "",                    # 28 numero_boleto (literal, sobrescrito por 33)
        None,                  # 29 ultimo_recebimento
        "P",                   # 30 situacao
        "12345600000",         # 31 codigo_barras
        "12345.600000",        # 32 linha_digitavel
        "000111",              # 33 numero_boleto (real)
        "999888",               # 34 nosso_numero (real)
    ]
    for key, value in overrides.items():
        row[key] = value
    return tuple(row)


TEMPLATE = (
    '{"phone":"{{phone}}","nome":"{{nome}}","valor":"{{valor_cobranca}}",'
    '"vencimento":"{{vencimento}}","atraso":"{{atraso}}","juros":"{{valor_juros}}",'
    '"multa":"{{valor_multa}}","boleto":"{{numero_boleto}}","linha":"{{linha_digitavel}}"}'
)


def test_substitutes_basic_fields_and_produces_valid_json():
    venc = _today_local() - timedelta(days=10)
    row = _make_row({17: venc})

    result = _substitute_placeholders(TEMPLATE, row)
    payload = json.loads(result)  # nao deve levantar — template tem que virar JSON valido

    assert payload["phone"] == "5511999999999"
    assert payload["nome"] == "Fulano de Tal"
    # valor_cobranca vem de str(row[20]) direto (sem formatacao de casas
    # decimais) — comportamento atual, nao "arredondado" como valor_juros/multa.
    assert payload["valor"] == "1000.0"
    assert payload["vencimento"] == venc.strftime("%Y-%m-%d")
    assert payload["boleto"] == "000111"
    assert payload["linha"] == "12345.600000"


def test_atraso_and_juros_multa_calculados_quando_vencido():
    # vencido ha 10 dias, carencia de 5 dias -> deve cobrar juros
    venc = _today_local() - timedelta(days=10)
    row = _make_row({17: venc, 11: 5, 20: 1000.0, 21: 2.0, 22: 1.0, 23: "S"})

    result = _substitute_placeholders(TEMPLATE, row)
    payload = json.loads(result)

    atraso = int(payload["atraso"])
    assert atraso == 10
    # juros simples: pendente * (taxa/100) * atraso = 1000 * 0.01 * 10 = 100.00
    assert payload["juros"] == "100.00"
    # multa: pendente * (taxa/100) = 1000 * 0.02 = 20.00
    assert payload["multa"] == "20.00"


def test_sem_juros_quando_dentro_da_carencia():
    # vencido ha 2 dias, carencia de 5 dias -> ainda nao cobra juros
    venc = _today_local() - timedelta(days=2)
    row = _make_row({17: venc, 11: 5, 20: 1000.0, 21: 2.0, 22: 1.0, 23: "S"})

    result = _substitute_placeholders(TEMPLATE, row)
    payload = json.loads(result)

    assert payload["juros"] == "0.00"
    # multa nao depende de carencia, continua sendo cobrada
    assert payload["multa"] == "20.00"


def test_atraso_zero_quando_ainda_nao_venceu():
    venc = _today_local() + timedelta(days=5)
    row = _make_row({17: venc})

    result = _substitute_placeholders(TEMPLATE, row)
    payload = json.loads(result)

    assert payload["atraso"] == "0"
    assert payload["juros"] == "0.00"


def test_placeholder_sem_correspondencia_na_row_nao_quebra():
    row = _make_row({17: _today_local()})
    template = '{"desconhecido":"{{campo_que_nao_existe}}","nome":"{{nome}}"}'

    result = _substitute_placeholders(template, row)

    # placeholder sem mapeamento fica intacto (nao derruba o processamento)
    assert "{{campo_que_nao_existe}}" in result
    assert '"nome":"Fulano de Tal"' in result
