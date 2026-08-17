import asyncio
import json
import os
import sys
from datetime import datetime, date, timedelta
from uuid import UUID
from pathlib import Path

from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from ..models.client_billing import ClientBillingConfig, BillingTemplate, BillingGroup, BillingGroupClient, BillingGroupExcludedClient
from ..models.company_config import CompanyConfig
from ..schemas.client_billing import ClientBillingConfigCreate, ClientBillingConfigUpdate
from ..config import settings as _cbs_settings
from ..fb_utils import fb_connect_timeout
from .dispatch_service import dispatch_http

def primeiros_vencimentos(fb_conn, empresa: str, codigos: list[str]) -> dict[str, date]:
    """Retorna {codigo_cliente: menor vencimento pendente} para o lote de codigos.

    Filtra as mesmas pendencias usadas em COBRANCA_SQL: parcelas a vencer ou
    vencidas ainda em aberto, sem renegociacao.
    """
    out: dict[str, date] = {}
    unicos = list(dict.fromkeys(str(c or "").strip() for c in codigos))
    unicos = [c for c in unicos if c]
    if not unicos:
        return out
    chunk = 300
    for i in range(0, len(unicos), chunk):
        parte = unicos[i:i + chunk]
        placeholders = ", ".join("?" * len(parte))
        sql = f"""
            SELECT Par.Cliente, MIN(Par.Vencimento)
              FROM TRecParcela Par
             WHERE Par.Empresa = ?
               AND Par.ValorPendente > 0
               AND Par.Situacao <> 'A'
               AND Par.IdRenegociacao IS NULL
               AND Par.Cliente IN ({placeholders})
             GROUP BY Par.Cliente
        """
        cursor = fb_conn.cursor()
        cursor.execute(sql, [empresa] + parte)
        for codigo, venc in cursor.fetchall():
            if venc is not None:
                out[str(codigo)] = venc if isinstance(venc, date) else date.fromisoformat(str(venc)[:10])
    return out


COBRANCA_SQL = """
SELECT Par.Empresa,
       Emp.NomeFantasia,
       Clg.Codigo                                          AS Cliente,
       Clg.Nome,
       Clg.CpfCnpj,
        COALESCE(NULLIF(TRIM(Clg.FoneCelular), ''), NULLIF(TRIM(Clg.Fone), '')) AS Fone,
       Clg.Endereco,
       Clg.NumeroEndereco,
       Clg.Bairro,
       Clg.Regiao,
       Clg.Cidade,
       COALESCE(Cli.DiasCarenciaJuros, 0)                  AS DiasCarenciaJuros,
       Doc.IdDocumento,
       Par.Documento||'/'||Par.Parcela                     AS Documento,
       Tpd.Abreviatura,
       0                                                    AS Atrazo,
       Doc.Emissao,
       Par.Vencimento,
       Par.Valor,
       (Par.Valor - Par.ValorPendente)                     AS CapitalRecebido,
       Par.ValorPendente,
       COALESCE(Pmt.Multa, 0)                              AS Multa,
       COALESCE(NULLIF(Cli.JurosAtraso, 0), Pmt.Juros, 0)  AS Juros,
       COALESCE(Pmt.TipoJuro, '')                           AS TipoJuro,
       Par.IDTRECPARCELA,
       Par.PORTADOR,
       Par.PARCELA                                          AS Parcela,
       ''                                                   AS NossoNumero,
       ''                                                   AS NumeroBoleto,
       Par.UltimoRecebimento,
       Par.Situacao,
       (SELECT FIRST 1 Bg.CODIGOBARRAS   FROM BOLETO_GERADO Bg WHERE Bg.IDPARCELA = Par.IDTRECPARCELA) AS CodigoBarras,
       (SELECT FIRST 1 Bg.LINHADIGITAVEL FROM BOLETO_GERADO Bg WHERE Bg.IDPARCELA = Par.IDTRECPARCELA) AS LinhaDigitavel,
       (SELECT FIRST 1 Bg.NUMEROBOLETO   FROM BOLETO_GERADO Bg WHERE Bg.IDPARCELA = Par.IDTRECPARCELA) AS NumeroBoleto,
       (SELECT FIRST 1 Bg.NOSSONUMERO    FROM BOLETO_GERADO Bg WHERE Bg.IDPARCELA = Par.IDTRECPARCELA) AS NossoNumero
  FROM TRecParcela Par
 INNER JOIN TRecDocumento Doc
    ON Doc.Empresa   = Par.Empresa
   AND Doc.Cliente   = Par.Cliente
   AND Doc.Tipo      = Par.Tipo
   AND Doc.Documento = Par.Documento
 INNER JOIN TRecTipoDocumento Tpd
    ON Tpd.Codigo    = Par.Tipo
   AND COALESCE(Tpd.Cartao, 'N') = 'N'
 INNER JOIN TRecCliente Cli
    ON Cli.Empresa   = Par.Empresa
   AND Cli.Codigo    = Par.Cliente
 INNER JOIN TRecClienteGeral Clg
    ON Clg.Codigo    = Cli.Codigo
 INNER JOIN TGerEmpresa Emp
    ON Emp.Codigo    = Par.Empresa
  LEFT JOIN TRecParametro Pmt
    ON Pmt.Empresa   = Emp.Codigo
  WHERE Par.Empresa          = ?
    AND Par.ValorPendente > 0
    AND Par.Situacao <> 'A'
    AND Par.IdRenegociacao  IS NULL
    AND Clg.Codigo = ?
  ORDER BY Par.Vencimento ASC
"""

SIMPLE_COUNT_SQL = """
SELECT COUNT(*) FROM TRecParcela
 WHERE Empresa = ? AND Cliente = ?
   AND Situacao <> 'A' AND IdRenegociacao IS NULL
   AND ValorPendente > 0
"""


def _log_cbs(msg: str, level: str = "INFO") -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]
    try:
        if getattr(sys, "frozen", False):
            log_file = Path(sys.executable).parent / "econnect.log"
        else:
            log_file = Path(__file__).parent.parent.parent / "econnect.log"
        with open(str(log_file), "a", encoding="utf-8") as f:
            f.write(f"{ts} [{level}] cbs: {msg}\n")
            f.flush()
    except Exception:
        pass


def _now_local() -> datetime:
    """Hora atual no fuso configurado (TIMEZONE_OFFSET, ex.: -4 = Cuiaba/Amazonas)."""
    return datetime.utcnow() + timedelta(hours=_cbs_settings.TIMEZONE_OFFSET)


def _today_local() -> date:
    return _now_local().date()


def _get_fb_connection(empresa: str, configs: list[CompanyConfig]):
    for c in configs:
        if c.company_code == empresa:
            return fb_connect_timeout(
                dsn=c.fb_database.replace("/", "\\"),
                user=c.fb_user,
                password=c.fb_password,
            )
    from ..config import settings as backend_settings
    return fb_connect_timeout(
        dsn=backend_settings.FB_DATABASE.replace("/", "\\"),
        user=backend_settings.FB_USER,
        password=backend_settings.FB_PASSWORD,
    )


def _fetch_client_pendencias_sync(empresa: str, client_code: str, empresa_configs: list[CompanyConfig]):
    """Bloqueante — deve rodar via asyncio.to_thread. Abre conexao Firebird,
    consulta pendencias do cliente e fecha. Retorna (count, rows)."""
    fb_conn = _get_fb_connection(empresa, empresa_configs)
    try:
        cursor = fb_conn.cursor()
        cursor.execute(SIMPLE_COUNT_SQL, (empresa, client_code))
        count = cursor.fetchone()[0]
        rows = []
        if count > 0:
            cursor.execute(COBRANCA_SQL, (empresa, client_code))
            rows = cursor.fetchall()
        fb_conn.commit()
        return count, rows
    except Exception:
        fb_conn.rollback()
        raise
    finally:
        fb_conn.close()


def _fetch_clients_by_tipo_sync(empresa: str, tipo_codes: list[str], empresa_configs: list[CompanyConfig]):
    """Bloqueante — deve rodar via asyncio.to_thread. Retorna [(codigo, nome, fone), ...]
    para todos os clientes da empresa cujo TipoCliente esteja em tipo_codes.
    Usado por sync_groups_by_type (auto-adicao de novos clientes por tipo)."""
    codigos = [str(t).strip() for t in tipo_codes if str(t).strip()]
    if not codigos:
        return []
    placeholders = ", ".join(["?"] * len(codigos))
    sql = f"""
        SELECT Clg.Codigo, Clg.Nome,
               COALESCE(NULLIF(TRIM(Clg.FoneCelular), ''), NULLIF(TRIM(Clg.Fone), '')) AS Fone
          FROM TRecClienteGeral Clg
          JOIN TGerEmpresa Emp ON Emp.Codigo = ?
         WHERE Clg.TipoCliente IN ({placeholders})
         ORDER BY Clg.Nome
    """
    fb_conn = _get_fb_connection(empresa, empresa_configs)
    try:
        cursor = fb_conn.cursor()
        cursor.execute(sql, tuple([empresa] + codigos))
        rows = cursor.fetchall()
        fb_conn.commit()
        return rows
    except Exception:
        fb_conn.rollback()
        raise
    finally:
        fb_conn.close()


def _format_date(raw) -> str:
    if raw is None:
        return ""
    if isinstance(raw, datetime):
        return raw.strftime("%Y-%m-%d")
    d = str(raw)[:10]
    return d


def _format_valor(raw) -> str:
    if raw is None:
        return "0"
    try:
        return f"{float(raw):.2f}"
    except (ValueError, TypeError):
        return str(raw)


PLACEHOLDER_MAP = {
    "phone": 5,
    "nome": 3,
    "nome_cliente": 3,
    "cliente": 2,
    "codigo_cliente": 2,
    "cpf_cnpj": 4,
    "empresa": 0,
    "nome_fantasia": 1,
    "valor_cobranca": 20,
    "valor_total": 18,
    "capital_recebido": 19,
    "status_cobranca": 30,
    "vencimento": 17,
    "data_vencimento": 17,
    "emissao": 16,
    "documento": 13,
    "id_documento": 12,
    "abreviatura": 14,
    "parcela": 26,
    "portador": 25,
    "endereco": 6,
    "numero": 7,
    "bairro": 8,
    "cidade": 10,
    "regiao": 9,
    "dias_carencia": 11,
    "juros_taxa": 22,
    "multa_taxa": 21,
    "tipo_juro": 23,
    "nosso_numero": 34,
    "numero_boleto": 33,
    "num_boleto": 33,
    "first_name": 3,
    "celular": 5,
}


def _substitute_placeholders(template: str, row: tuple) -> str:
    result = template
    for placeholder, col_idx in PLACEHOLDER_MAP.items():
        if col_idx < len(row) and row[col_idx] is not None:
            val = row[col_idx]
            if isinstance(val, (datetime, date)):
                val = _format_date(val)
            else:
                val = str(val)
            result = result.replace("{{" + placeholder + "}}", val)
            result = result.replace("{" + placeholder + "}", val)

    def _cell(idx: int):
        return row[idx] if idx < len(row) else None

    venc = _cell(17)
    ult_rec = _cell(29)
    atraso = 0
    if venc:
        if isinstance(venc, datetime):
            venc_d = venc.date()
        elif isinstance(venc, date):
            venc_d = venc
        else:
            venc_d = None
        if venc_d:
            if ult_rec and venc_d < _as_date(ult_rec):
                atraso = (_today_local() - _as_date(ult_rec)).days
            else:
                atraso = (_today_local() - venc_d).days
        atraso = max(atraso, 0)

    pendente = float(_cell(20) or 0)
    multa_taxa = float(_cell(21) or 0)
    juros_taxa = float(_cell(22) or 0)
    tipo_juro = str(_cell(23) or "")
    dias_carencia = float(_cell(11) or 0)
    valor_juros = 0.0
    if atraso > dias_carencia and pendente and juros_taxa:
        if tipo_juro.upper() == "S":
            valor_juros = pendente * (juros_taxa / 100.0) * atraso
        elif tipo_juro.upper() == "C":
            valor_juros = pendente * (pow(1 + (juros_taxa / 100.0), atraso) - 1)
    valor_multa = pendente * (multa_taxa / 100.0) if pendente else 0.0

    bc = _cell(31)
    ld = _cell(32)

    special = {
        "atraso": str(atraso),
        "dias_atraso": str(atraso),
        "valor_juros": f"{valor_juros:.2f}",
        "valor_multa": f"{valor_multa:.2f}",
        "codigo_barras": str(bc or ""),
        "linha_digitavel": str(ld or ""),
        "numero_boleto": str(_cell(33) or ""),
        "num_boleto": str(_cell(33) or ""),
        "nosso_numero": str(_cell(34) or ""),
    }
    for placeholder, val in special.items():
        result = result.replace("{{" + placeholder + "}}", val)
        result = result.replace("{" + placeholder + "}", val)
    return result


def _as_date(raw) -> date:
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    d = str(raw)[:10]
    return date.fromisoformat(d)


class ClientBillingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def sync_client_to_firebird(self, client_code: str, client_name: str, client_phone: str, eco_empresa: str, phone_field: str = ""):
        try:
            result = await self.db.execute(
                select(CompanyConfig).where(CompanyConfig.company_code == eco_empresa)
            )
            company = result.scalar_one_or_none()
            if not company:
                from ..config import settings as backend_settings
                company = CompanyConfig(
                    company_code=eco_empresa,
                    fb_database=backend_settings.FB_DATABASE,
                    fb_user=backend_settings.FB_USER,
                    fb_password=backend_settings.FB_PASSWORD,
                )
                self.db.add(company)
                await self.db.commit()
                await self.db.refresh(company)
            fb_conn = fdb.connect(
                dsn=company.fb_database.replace("/", "\\"),
                user=company.fb_user,
                password=company.fb_password,
                charset="WIN1252",
            )
            try:
                cursor = fb_conn.cursor()
                cursor.execute(
                    "SELECT Fone, FoneCelular FROM TRecClienteGeral WHERE Codigo = ?",
                    (client_code,),
                )
                row = cursor.fetchone()
                cur_fone = str(row[0] or "").strip() if row else ""
                cur_cel = str(row[1] or "").strip() if row else ""

                target = phone_field or "auto"
                if target == "both":
                    pass
                elif target not in ("Fone", "FoneCelular"):
                    if not cur_fone and not cur_cel:
                        target = "both"
                    elif cur_cel and cur_fone and (client_phone == cur_cel or not cur_fone):
                        target = "FoneCelular"
                    elif client_phone == cur_fone:
                        target = "Fone"
                    elif client_phone == cur_cel:
                        target = "FoneCelular"
                    else:
                        target = "FoneCelular"

                if target == "Fone":
                    cursor.execute(
                        "UPDATE TRecClienteGeral SET Nome = ?, Fone = ? WHERE Codigo = ?",
                        (client_name, client_phone, client_code),
                    )
                elif target == "FoneCelular":
                    cursor.execute(
                        "UPDATE TRecClienteGeral SET Nome = ?, FoneCelular = ? WHERE Codigo = ?",
                        (client_name, client_phone, client_code),
                    )
                else:
                    cursor.execute(
                        "UPDATE TRecClienteGeral SET Nome = ?, Fone = ?, FoneCelular = ? WHERE Codigo = ?",
                        (client_name, client_phone, client_phone, client_code),
                    )
                fb_conn.commit()
            except Exception:
                fb_conn.rollback()
            finally:
                fb_conn.close()
        except Exception as e:
            print(f"[sync_client_to_firebird] Erro ao atualizar {client_code}: {e}")

    async def get_client_pendencia_info(
        self, eco_empresa: str, client_code: str, offset_days: int
    ) -> tuple[bool, date | None]:
        result = await self.db.execute(select(CompanyConfig))
        empresa_configs = result.scalars().all()

        empresa = eco_empresa or "01"
        _log_cbs(f"get_client_pendencia_info: empresa={empresa}, client_code={client_code}, offset={offset_days}")

        count, rows = await asyncio.to_thread(
            _fetch_client_pendencias_sync, empresa, client_code, empresa_configs
        )
        _log_cbs(f"count={count} rows={len(rows)} para {client_code}")
        if count == 0:
            return (False, None)

        for row in rows:
            venc = row[17]
            if venc is None:
                continue
            if isinstance(venc, datetime):
                venc_date = venc.date()
            elif isinstance(venc, date):
                venc_date = venc
            else:
                continue
            send_date = venc_date + timedelta(days=offset_days)
            _log_cbs(f"primeiro venc={venc_date}, send_date={send_date}")
            return (True, send_date)

        _log_cbs("nenhum vencimento valido encontrado")
        return (False, None)

    async def create_config_for_group_client(
        self, group: BillingGroup, client: BillingGroupClient, created_by
    ) -> ClientBillingConfig:
        """Cria o ClientBillingConfig de um BillingGroupClient a partir dos
        dados do grupo (template/token/agenda) e vincula client.config_id.
        Usado por POST /billing-groups/{id}/register e por sync_groups_by_type
        (auto-adicao de novos clientes por tipo)."""
        config = ClientBillingConfig(
            client_code=client.client_code,
            client_name=client.client_name,
            client_phone=client.client_phone,
            eco_empresa=group.eco_empresa,
            billing_template_id=group.billing_template_id,
            template_name=group.template_name,
            template_method=group.template_method,
            template_url=group.template_url,
            template_headers=group.template_headers,
            template_body=group.template_body,
            template_tag=group.template_tag,
            api_token=group.api_token,
            flow_id=group.flow_id,
            offset_days=group.offset_days,
            send_time=group.send_time,
            created_by=created_by,
        )
        try:
            has_pendencias, next_date = await self.get_client_pendencia_info(
                group.eco_empresa, client.client_code, group.offset_days
            )
            config.is_active = has_pendencias
            config.next_check_date = next_date
        except Exception as e:
            _log_cbs(f"create_config_for_group_client: {client.client_code} erro ao verificar pendencias: {e}", "WARNING")
        self.db.add(config)
        await self.db.flush()
        client.config_id = config.id
        await self.db.flush()
        return config

    async def sync_groups_by_type(self):
        """Roda periodicamente (_group_sync_loop, main.py): para cada grupo
        com auto_sync_enabled, busca no Firebird clientes do(s) tipo(s)
        configurado(s) que ainda nao estao no grupo (nem foram descartados
        manualmente) e os adiciona — criando o ClientBillingConfig na hora
        se o grupo ja estiver registrado."""
        result = await self.db.execute(
            select(BillingGroup)
            .options(
                selectinload(BillingGroup.clients),
                selectinload(BillingGroup.excluded_clients),
            )
            .where(BillingGroup.auto_sync_enabled == True)
        )
        groups = result.scalars().all()
        if not groups:
            return

        empresa_configs_result = await self.db.execute(select(CompanyConfig))
        empresa_configs = empresa_configs_result.scalars().all()

        for group in groups:
            tipo_codes = group.source_tipo_codes or []
            if not tipo_codes:
                continue
            try:
                known_codes = {c.client_code for c in group.clients} | {
                    c.client_code for c in group.excluded_clients
                }
                empresa = group.eco_empresa or "01"
                rows = await asyncio.to_thread(
                    _fetch_clients_by_tipo_sync, empresa, tipo_codes, empresa_configs
                )
                added = 0
                for codigo, nome, fone in rows:
                    codigo = str(codigo or "").strip()
                    if not codigo or codigo in known_codes:
                        continue
                    client = BillingGroupClient(
                        group_id=group.id,
                        client_code=codigo,
                        client_name=str(nome or ""),
                        client_phone=str(fone or "").strip(),
                    )
                    self.db.add(client)
                    await self.db.flush()
                    if group.status == "registered":
                        await self.create_config_for_group_client(group, client, group.created_by)
                    known_codes.add(codigo)
                    added += 1
                if added:
                    group.updated_at = datetime.utcnow()
                    _log_cbs(f"sync_groups_by_type: grupo {group.id} ({group.name}) +{added} cliente(s) novo(s)")
                await self.db.commit()
            except Exception as e:
                await self.db.rollback()
                _log_cbs(f"sync_groups_by_type: ERRO grupo {group.id}: {e}", "ERROR")

    async def _resolve_template_data(self, config: ClientBillingConfig) -> dict:
        if config.billing_template_id:
            result = await self.db.execute(
                select(BillingTemplate).where(BillingTemplate.id == config.billing_template_id)
            )
            tpl = result.scalar_one_or_none()
            if tpl:
                return {
                    "url": tpl.url,
                    "method": tpl.method,
                    "headers": tpl.headers,
                    "body": tpl.body,
                    "tag": tpl.tag,
                    "api_token": tpl.api_token,
                    "flow_id": tpl.flow_id,
                    "offset_days": tpl.offset_days,
                    "send_time": tpl.send_time,
                }
        name = config.template_name or "sem nome"
        raise ValueError(f"Config '{name}' (cliente {config.client_name}) não possui billing_template_id. Edite o grupo, selecione o template correto e salve.")

    async def create_config(
        self, data: ClientBillingConfigCreate, user_id: UUID, eco_empresa: str
    ) -> ClientBillingConfig:
        config = ClientBillingConfig(
            client_code=data.client_code,
            client_name=data.client_name,
            client_phone=data.client_phone,
            eco_empresa=eco_empresa,
            billing_template_id=data.billing_template_id,
            template_name=data.template_name,
            template_method=data.template_method,
            template_url=data.template_url,
            template_headers=data.template_headers,
            template_body=data.template_body,
            template_tag=data.template_tag,
            api_token=data.api_token,
            flow_id=data.flow_id,
            offset_days=data.offset_days,
            send_time=data.send_time,
            created_by=user_id,
        )
        try:
            has_pendencias, next_date = await self.get_client_pendencia_info(
                eco_empresa, data.client_code, data.offset_days
            )
            config.is_active = has_pendencias
            config.next_check_date = next_date
            _log_cbs(f"create_config: {data.client_code} has_pendencias={has_pendencias} next_date={next_date}")
        except Exception as e:
            _log_cbs(f"create_config: Erro ao verificar pendências para {data.client_code}: {e}", "ERROR")
        self.db.add(config)
        await self.db.commit()
        await self.db.refresh(config)
        _log_cbs(f"create_config: config.id={config.id} next_check_date={config.next_check_date}")
        return config

    async def list_configs(
        self, eco_empresa: str | None = None, is_active: bool | None = None
    ) -> list[ClientBillingConfig]:
        query = select(ClientBillingConfig).options(selectinload(ClientBillingConfig.creator))
        conditions = []
        if eco_empresa:
            conditions.append(ClientBillingConfig.eco_empresa == eco_empresa)
        if is_active is not None:
            conditions.append(ClientBillingConfig.is_active == is_active)
        if conditions:
            query = query.where(and_(*conditions))
        query = query.order_by(ClientBillingConfig.client_name)
        result = await self.db.execute(query)
        return result.scalars().all()

    async def get_config(self, config_id: UUID) -> ClientBillingConfig | None:
        query = (
            select(ClientBillingConfig)
            .where(ClientBillingConfig.id == config_id)
            .options(selectinload(ClientBillingConfig.creator))
        )
        result = await self.db.execute(query)
        return result.scalar_one_or_none()

    async def update_config(
        self, config_id: UUID, data: ClientBillingConfigUpdate
    ) -> ClientBillingConfig | None:
        config = await self.get_config(config_id)
        if not config:
            return None
        update_data = data.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(config, key, value)
        config.updated_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(config)
        return config

    async def delete_config(self, config_id: UUID) -> bool:
        config = await self.get_config(config_id)
        if not config:
            return False
        await self.db.delete(config)
        await self.db.commit()
        return True

    async def check_due_configs(self):
        today = _today_local()
        current_time = _now_local().strftime("%H:%M")
        _log_cbs(f"check_due_configs: today={today}, current_time={current_time}, now_local={_now_local()}")

        query = select(ClientBillingConfig).where(
            and_(
                ClientBillingConfig.is_active == True,
            )
        )
        result = await self.db.execute(query)
        configs = result.scalars().all()

        _log_cbs(f"check_due_configs: {len(configs)} configs ativos encontrados")

        if not configs:
            return

        empresa_configs_result = await self.db.execute(
            select(CompanyConfig)
        )
        empresa_configs = empresa_configs_result.scalars().all()

        # so vale a pena buscar em lote quem ja passaria no primeiro filtro local
        # (next_check_date <= today); os demais ja seriam pulados sem tocar o Firebird.
        candidates = [c for c in configs if not (c.next_check_date and c.next_check_date > today)]
        pv_map = await self._batch_first_vencimentos(candidates, empresa_configs) if candidates else {}

        processed = 0
        skipped = 0
        sent = 0
        errors = 0
        for config in configs:
            try:
                empresa = config.eco_empresa or "01"
                pv_hint = pv_map.get((empresa, config.client_code))
                result = await self._process_config(config, empresa_configs, today, current_time, pv_hint=pv_hint)
                if result == "sent":
                    sent += 1
                elif result == "skipped":
                    skipped += 1
                processed += 1
                # commit por config: se o processo cair no meio do ciclo, o que ja foi
                # enviado/atualizado nao se perde nem e reenviado no proximo ciclo.
                await self.db.commit()
            except Exception as e:
                errors += 1
                await self.db.rollback()
                _log_cbs(f"check_due_configs: ERRO processando {config.client_code} ({config.client_name}): {e}", "ERROR")
                import traceback
                _log_cbs(f"check_due_configs: TRACEBACK: {traceback.format_exc()}", "ERROR")

        _log_cbs(f"check_due_configs: ciclo concluido - processed={processed}, sent={sent}, skipped={skipped}, errors={errors}")

    async def check_single_config(self, config: ClientBillingConfig):
        today = _today_local()
        current_time = _now_local().strftime("%H:%M")
        empresa_configs_result = await self.db.execute(
            select(CompanyConfig)
        )
        empresa_configs = empresa_configs_result.scalars().all()
        try:
            await self._process_config(config, empresa_configs, today, current_time)
        except Exception as e:
            import traceback
            traceback.print_exc()
        await self.db.commit()

    async def send_test(self, config: ClientBillingConfig):
        tpl = await self._resolve_template_data(config)
        body_template = tpl["body"] or ""

        empresa = config.eco_empresa or "01"
        fb_row = None
        try:
            empresa_configs_result = await self.db.execute(
                select(CompanyConfig)
            )
            empresa_configs = empresa_configs_result.scalars().all()
            count, rows = await asyncio.to_thread(
                _fetch_client_pendencias_sync, empresa, config.client_code, empresa_configs
            )
            for row in rows:
                if row[17] is not None:
                    fb_row = row
                    break
        except Exception:
            pass

        if fb_row:
            body_template = _substitute_placeholders(body_template, fb_row)
        else:
            test_row = (
                empresa, "", config.client_code, config.client_name, "",
                config.client_phone, "", "", "", "", "",
                "0", "", "", "", "0", "", "", "0", "0", "0",
                "0", "0", "", "", "", "", "", "", "", "",
            )
            body_template = _substitute_placeholders(body_template, test_row)

        try:
            payload = json.loads(body_template)
        except (json.JSONDecodeError, ValueError, TypeError) as e:
            raise ValueError(f"JSON inválido no template body de '{config.client_name}': {e}")

        headers = {"Content-Type": "application/json"}
        if tpl["headers"]:
            for h in tpl["headers"]:
                if isinstance(h, (list, tuple)) and len(h) >= 2 and h[0]:
                    headers[str(h[0])] = str(h[1])
        headers["X-ACCESS-TOKEN"] = tpl["api_token"]

        return await dispatch_http(tpl["url"], payload=payload, headers=headers, timeout=30)


    async def _batch_first_vencimentos(
        self, configs: list[ClientBillingConfig], empresa_configs: list[CompanyConfig]
    ) -> dict[tuple[str, str], date]:
        """1 conexao/consulta em lote por empresa (nao 1 por cliente) para saber o
        vencimento mais proximo de cada cliente ativo. Usado por check_due_configs
        para poupar a consulta detalhada de clientes claramente ainda nao due."""
        by_empresa: dict[str, list[str]] = {}
        for c in configs:
            empresa = c.eco_empresa or "01"
            by_empresa.setdefault(empresa, []).append(c.client_code)

        pv_map: dict[tuple[str, str], date] = {}
        for empresa, codigos in by_empresa.items():
            try:
                def _fetch(empresa=empresa, codigos=codigos):
                    fb_conn = _get_fb_connection(empresa, empresa_configs)
                    try:
                        return primeiros_vencimentos(fb_conn, empresa, codigos)
                    finally:
                        fb_conn.close()
                result = await asyncio.to_thread(_fetch)
                for codigo, venc in result.items():
                    pv_map[(empresa, codigo)] = venc
            except Exception as e:
                _log_cbs(f"_batch_first_vencimentos: ERRO empresa={empresa}: {e}", "WARNING")
        return pv_map

    async def _process_config(
        self,
        config: ClientBillingConfig,
        empresa_configs: list[CompanyConfig],
        today: date,
        current_time: str,
        pv_hint: date | None = None,
    ):
        _log_cbs(f"_process_config: {config.client_code} ({config.client_name}) | next_check={config.next_check_date} send_time={config.send_time} offset={config.offset_days} last_venc={config.last_pendencia_vencimento}")

        if config.next_check_date and config.next_check_date > today:
            _log_cbs(f"_process_config: {config.client_code} SKIP next_check_date({config.next_check_date}) > today({today})")
            return "skipped"

        if config.send_time and current_time < config.send_time:
            _log_cbs(f"_process_config: {config.client_code} SKIP current_time({current_time}) < send_time({config.send_time})")
            return "skipped"

        # pv_hint = vencimento mais proximo do cliente, ja calculado em lote (1 query
        # por empresa, nao 1 por cliente) antes do loop. Se nem a pendencia mais
        # proxima estiver due, nenhuma outra estara (elas so tem vencimento maior) —
        # da pra pular sem abrir conexao/consultar o Firebird individualmente.
        if pv_hint is not None:
            estimate_send = pv_hint + timedelta(days=config.offset_days)
            if estimate_send > today:
                _log_cbs(f"_process_config: {config.client_code} SKIP (lote) estimate_send({estimate_send}) > today({today})")
                config.next_check_date = estimate_send
                return "skipped"

        empresa = config.eco_empresa or "01"
        try:
            count, rows = await asyncio.to_thread(
                _fetch_client_pendencias_sync, empresa, config.client_code, empresa_configs
            )
        except Exception as e:
            _log_cbs(f"_process_config: {config.client_code} ERRO Firebird: {e}", "ERROR")
            raise

        _log_cbs(f"_process_config: {config.client_code} firebird pendencias={count}")
        if count == 0:
            config.is_active = False
            config.next_check_date = None
            _log_cbs(f"_process_config: {config.client_code} DESATIVADO (sem pendencias no Firebird)")
            return "skipped"

        target_date = None
        target_row = None
        for row in rows:
            venc = row[17]
            if venc is None:
                continue
            if isinstance(venc, datetime):
                venc_date = venc.date()
            elif isinstance(venc, date):
                venc_date = venc
            else:
                continue

            if config.last_pendencia_vencimento and venc_date <= config.last_pendencia_vencimento:
                continue

            target_date = venc_date
            target_row = row
            break

        if target_date is None:
            _log_cbs(f"_process_config: {config.client_code} target_date=None (todas parcelas ja processadas ou vencimento nulo)")
            config.last_pendencia_vencimento = None
            config.next_check_date = None
            return "skipped"

        send_date = target_date + timedelta(days=config.offset_days)
        _log_cbs(f"_process_config: {config.client_code} target_venc={target_date} offset={config.offset_days} send_date={send_date} today={today}")

        if send_date > today:
            _log_cbs(f"_process_config: {config.client_code} SKIP send_date({send_date}) > today({today})")
            config.next_check_date = send_date
            return "skipped"

        _log_cbs(f"_process_config: {config.client_code} ENVIANDO! send_date={send_date} <= today={today}")
        await self._send_message(config, target_row)
        config.last_pendencia_vencimento = target_date
        config.last_sent_at = _now_local()
        _log_cbs(f"_process_config: {config.client_code} ENVIO OK! last_sent_at={config.last_sent_at}")

        next_pendencia_target = self._find_next_pendencia(rows, target_date)
        if next_pendencia_target:
            next_send = next_pendencia_target + timedelta(days=config.offset_days)
            config.next_check_date = next_send
            _log_cbs(f"_process_config: {config.client_code} proxima pendencia={next_pendencia_target} next_check={next_send}")
        else:
            config.is_active = False
            config.next_check_date = None
            _log_cbs(f"_process_config: {config.client_code} SEM mais pendencias, desativando")

        return "sent"

    def _find_next_pendencia(self, rows: list[tuple], last_venc: date) -> date | None:
        for row in rows:
            venc = row[17]
            if venc is None:
                continue
            if isinstance(venc, datetime):
                venc_date = venc.date()
            elif isinstance(venc, date):
                venc_date = venc
            else:
                continue
            if venc_date > last_venc:
                return venc_date
        return None

    async def _send_message(self, config: ClientBillingConfig, row: tuple):
        tpl = await self._resolve_template_data(config)
        _log_cbs(f"_send_message: {config.client_code} template_url={tpl['url']} method={tpl['method']}")
        body_template = tpl["body"] or ""
        processed_body = _substitute_placeholders(body_template, row)
        # nao logar o corpo com dados reais do cliente (nome, valores, telefone) —
        # so o tamanho, suficiente pra debugar template vazio/malformado.
        _log_cbs(f"_send_message: {config.client_code} body_len={len(processed_body)}")

        try:
            payload = json.loads(processed_body)
        except (json.JSONDecodeError, ValueError, TypeError) as e:
            _log_cbs(f"_send_message: {config.client_code} ERRO JSON: {e}", "ERROR")
            raise ValueError(f"JSON inválido no template body de '{config.client_name}': {e}")

        headers = {"Content-Type": "application/json"}
        if tpl["headers"]:
            for h in tpl["headers"]:
                if isinstance(h, (list, tuple)) and len(h) >= 2 and h[0]:
                    headers[str(h[0])] = str(h[1])
        headers["X-ACCESS-TOKEN"] = tpl["api_token"]

        _log_cbs(f"_send_message: {config.client_code} POST para {tpl['url']}")
        result = await dispatch_http(tpl["url"], payload=payload, headers=headers, timeout=30)
        _log_cbs(f"_send_message: {config.client_code} enviado OK")
        return result
