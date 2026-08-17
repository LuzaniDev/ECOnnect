from datetime import date, timedelta

import pytest

from app.services import client_billing_service as cbs
from app.models.client_billing import ClientBillingConfig


def _make_config(**overrides):
    defaults = dict(
        client_code="123",
        client_name="Fulano de Tal",
        client_phone="5511999999999",
        eco_empresa="01",
        template_name="Template Teste",
        template_method="POST",
        template_url="https://example.test/send",
        template_body='{"phone":"{{phone}}"}',
        api_token="tok",
        flow_id="",
        offset_days=0,
        send_time="00:00",
        is_active=True,
        last_pendencia_vencimento=None,
        next_check_date=None,
    )
    defaults.update(overrides)
    return ClientBillingConfig(**defaults)


def _make_row(vencimento, valor_pendente=100.0):
    row = [None] * 35
    row[17] = vencimento
    row[20] = valor_pendente
    return tuple(row)


def _refuse_firebird_call(*args, **kwargs):
    raise AssertionError("nao deveria consultar o Firebird para este caso")


def _refuse_send(self, config, row):
    raise AssertionError("nao deveria enviar mensagem para este caso")


async def test_skips_without_tocar_firebird_quando_next_check_date_futuro(monkeypatch):
    monkeypatch.setattr(cbs, "_fetch_client_pendencias_sync", _refuse_firebird_call)
    svc = cbs.ClientBillingService(db=None)

    today = date(2026, 1, 10)
    config = _make_config(next_check_date=date(2026, 1, 15))

    result = await svc._process_config(config, [], today, "00:00")

    assert result == "skipped"


async def test_skips_quando_current_time_antes_do_send_time(monkeypatch):
    monkeypatch.setattr(cbs, "_fetch_client_pendencias_sync", _refuse_firebird_call)
    svc = cbs.ClientBillingService(db=None)

    config = _make_config(send_time="18:00")

    result = await svc._process_config(config, [], date(2026, 1, 10), "08:00")

    assert result == "skipped"


async def test_envia_quando_send_date_devido_hoje(monkeypatch):
    today = date(2026, 1, 10)
    venc = today - timedelta(days=2)
    row = _make_row(venc)
    monkeypatch.setattr(cbs, "_fetch_client_pendencias_sync", lambda *a, **kw: (1, [row]))

    sent = []

    async def _fake_send(self, config, row):
        sent.append((config.client_code, row))

    monkeypatch.setattr(cbs.ClientBillingService, "_send_message", _fake_send)
    svc = cbs.ClientBillingService(db=None)

    config = _make_config(offset_days=0)
    result = await svc._process_config(config, [], today, "00:00")

    assert result == "sent"
    assert len(sent) == 1
    assert config.last_pendencia_vencimento == venc
    assert config.last_sent_at is not None


async def test_nao_envia_quando_send_date_ainda_no_futuro(monkeypatch):
    today = date(2026, 1, 10)
    venc = today + timedelta(days=5)
    row = _make_row(venc)
    monkeypatch.setattr(cbs, "_fetch_client_pendencias_sync", lambda *a, **kw: (1, [row]))
    monkeypatch.setattr(cbs.ClientBillingService, "_send_message", _refuse_send)
    svc = cbs.ClientBillingService(db=None)

    config = _make_config(offset_days=0)
    result = await svc._process_config(config, [], today, "00:00")

    assert result == "skipped"
    assert config.next_check_date == venc


async def test_nao_reenvia_pendencia_ja_processada(monkeypatch):
    today = date(2026, 1, 10)
    venc = today - timedelta(days=2)
    row = _make_row(venc)
    monkeypatch.setattr(cbs, "_fetch_client_pendencias_sync", lambda *a, **kw: (1, [row]))
    monkeypatch.setattr(cbs.ClientBillingService, "_send_message", _refuse_send)
    svc = cbs.ClientBillingService(db=None)

    # last_pendencia_vencimento ja cobre a unica parcela retornada pelo Firebird
    config = _make_config(last_pendencia_vencimento=venc)
    result = await svc._process_config(config, [], today, "00:00")

    assert result == "skipped"
    assert config.next_check_date is None


async def test_desativa_quando_sem_pendencias_no_firebird(monkeypatch):
    monkeypatch.setattr(cbs, "_fetch_client_pendencias_sync", lambda *a, **kw: (0, []))
    monkeypatch.setattr(cbs.ClientBillingService, "_send_message", _refuse_send)
    svc = cbs.ClientBillingService(db=None)

    config = _make_config(is_active=True)
    result = await svc._process_config(config, [], date(2026, 1, 10), "00:00")

    assert result == "skipped"
    assert config.is_active is False


async def test_pv_hint_evita_consulta_ao_firebird_quando_ainda_nao_devido(monkeypatch):
    # pv_hint (calculado em lote) ja indica que a pendencia mais proxima nao
    # esta due -> nao deveria nem abrir conexao/consultar o Firebird individualmente.
    monkeypatch.setattr(cbs, "_fetch_client_pendencias_sync", _refuse_firebird_call)
    svc = cbs.ClientBillingService(db=None)

    today = date(2026, 1, 10)
    pv_hint = today + timedelta(days=3)
    config = _make_config(offset_days=0)

    result = await svc._process_config(config, [], today, "00:00", pv_hint=pv_hint)

    assert result == "skipped"
    assert config.next_check_date == pv_hint
