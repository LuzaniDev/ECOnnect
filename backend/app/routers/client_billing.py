import uuid
import asyncio
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from uuid import UUID
from ..database import get_db, async_session
from ..deps import get_current_user, require_admin
from ..models.user import User
from ..models.company_config import CompanyConfig
from ..models.client_billing import ClientBillingConfig, BillingTemplate
from ..schemas.client_billing import (
    ClientBillingConfigCreate,
    ClientBillingConfigUpdate,
    ClientBillingConfigResponse,
    BillingTemplateCreate,
    BillingTemplateUpdate,
    BillingTemplateResponse,
)
from ..services.client_billing_service import ClientBillingService, primeiros_vencimentos
from ..services.audit_service import log_action

router = APIRouter(prefix="/api/client-billing", tags=["client-billing"])


@router.get("/ping")
async def client_billing_ping():
    return {"status": "ok", "router": "client_billing"}


_batch_progress: dict[str, dict] = {}


def _build_template_response(t: BillingTemplate) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "method": t.method,
        "url": t.url,
        "headers": t.headers,
        "body": t.body,
        "tag": t.tag,
        "api_token": t.api_token,
        "flow_id": t.flow_id,
        "offset_days": t.offset_days,
        "send_time": t.send_time,
        "eco_empresa": t.eco_empresa,
        "created_by": t.created_by,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
    }


@router.get("/templates", response_model=list[BillingTemplateResponse])
async def list_templates(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(BillingTemplate)
        .where(BillingTemplate.eco_empresa == current_user.eco_empresa)
        .order_by(BillingTemplate.name)
    )
    return [_build_template_response(t) for t in result.scalars().all()]


@router.post("/templates", response_model=BillingTemplateResponse)
async def create_template(
    data: BillingTemplateCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    t = BillingTemplate(
        name=data.name,
        method=data.method,
        url=data.url,
        headers=data.headers,
        body=data.body,
        tag=data.tag,
        api_token=data.api_token,
        flow_id=data.flow_id,
        offset_days=data.offset_days,
        send_time=data.send_time,
        eco_empresa=current_user.eco_empresa,
        created_by=current_user.id,
    )
    db.add(t)
    await db.commit()
    await db.refresh(t)
    return _build_template_response(t)


@router.put("/templates/{template_id}", response_model=BillingTemplateResponse)
async def update_template(
    template_id: UUID,
    data: BillingTemplateUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    result = await db.execute(
        select(BillingTemplate).where(BillingTemplate.id == template_id)
    )
    t = result.scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail="Template nao encontrado")
    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(t, key, value)
    t.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(t)
    return _build_template_response(t)


@router.delete("/templates/{template_id}")
async def delete_template(
    template_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    result = await db.execute(
        select(BillingTemplate).where(BillingTemplate.id == template_id)
    )
    t = result.scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail="Template nao encontrado")
    await db.delete(t)
    await db.commit()
    return {"detail": "Template excluido"}


async def _process_batch(
    batch_id: str,
    data: list[dict],
    user_id: UUID,
    eco_empresa: str,
    request: Request,
):
    async with async_session() as db:
        total = len(data)
        for i, item in enumerate(data):
            try:
                config_data = ClientBillingConfigCreate(**item)
                service = ClientBillingService(db)
                config = await service.create_config(config_data, user_id, eco_empresa)
                ip = request.client.host if request.client else None
                await log_action(db, user_id, "", "create_client_billing", "client_billing",
                                 str(config.id), {"client_code": config.client_code, "client_name": config.client_name}, ip)
            except Exception:
                pass
            _batch_progress[batch_id]["current"] = i + 1
        _batch_progress[batch_id]["done"] = True


def _build_response(config) -> dict:
    return {
        "id": config.id,
        "client_code": config.client_code,
        "client_name": config.client_name,
        "client_phone": config.client_phone,
        "eco_empresa": config.eco_empresa,
        "billing_template_id": config.billing_template_id,
        "template_name": config.template_name,
        "template_method": config.template_method,
        "template_url": config.template_url,
        "template_headers": config.template_headers,
        "template_body": config.template_body,
        "template_tag": config.template_tag,
        "api_token": config.api_token,
        "flow_id": config.flow_id,
        "offset_days": config.offset_days,
        "send_time": config.send_time,
        "is_active": config.is_active,
        "last_pendencia_vencimento": config.last_pendencia_vencimento,
        "last_sent_at": config.last_sent_at,
        "next_check_date": config.next_check_date,
        "created_by": config.created_by,
        "created_at": config.created_at,
        "updated_at": config.updated_at,
    }


@router.get("/configs", response_model=list[ClientBillingConfigResponse])
async def list_configs(
    is_active: bool | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = ClientBillingService(db)
    configs = await service.list_configs(
        eco_empresa=current_user.eco_empresa,
        is_active=is_active,
    )
    return [_build_response(c) for c in configs]


@router.get("/configs/{config_id}", response_model=ClientBillingConfigResponse)
async def get_config(
    config_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = ClientBillingService(db)
    config = await service.get_config(config_id)
    if not config:
        raise HTTPException(status_code=404, detail="Configuracao nao encontrada")
    if current_user.eco_empresa and config.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")
    return _build_response(config)


@router.post("/configs", response_model=ClientBillingConfigResponse)
async def create_config(
    data: ClientBillingConfigCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    service = ClientBillingService(db)
    config = await service.create_config(
        data, current_user.id, eco_empresa=current_user.eco_empresa or "01"
    )
    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "create_client_billing", "client_billing", str(config.id),
                     {"client_code": config.client_code, "client_name": config.client_name}, ip)
    return _build_response(config)


@router.post("/configs/batch")
async def create_configs_batch(
    data: list[dict],
    request: Request,
    current_user: User = Depends(require_admin),
):
    batch_id = str(uuid.uuid4())
    total = len(data)
    _batch_progress[batch_id] = {"total": total, "current": 0, "done": False}

    asyncio.create_task(_process_batch(
        batch_id, data, current_user.id, current_user.eco_empresa or "01", request
    ))

    return {"batch_id": batch_id, "total": total}


@router.get("/batch-status/{batch_id}")
async def get_batch_status(batch_id: str):
    status = _batch_progress.get(batch_id)
    if not status:
        raise HTTPException(status_code=404, detail="Batch nao encontrado")
    return status


@router.put("/configs/{config_id}", response_model=ClientBillingConfigResponse)
async def update_config(
    config_id: UUID,
    data: ClientBillingConfigUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    service = ClientBillingService(db)
    existing = await service.get_config(config_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Configuracao nao encontrada")
    if current_user.eco_empresa and existing.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")
    config = await service.update_config(config_id, data)
    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "update_client_billing", "client_billing", str(config_id),
                     {"fields": list(data.model_dump(exclude_unset=True).keys())}, ip)
    return _build_response(config)


@router.delete("/configs/{config_id}")
async def delete_config(
    config_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    service = ClientBillingService(db)
    existing = await service.get_config(config_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Configuracao nao encontrada")
    if current_user.eco_empresa and existing.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")
    deleted = await service.delete_config(config_id)
    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "delete_client_billing", "client_billing", str(config_id),
                     {"client_name": existing.client_name}, ip)
    return {"detail": "Configuracao excluida"}


@router.post("/check")
async def trigger_check(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = ClientBillingService(db)
    await service.check_due_configs()
    return {"detail": "Verificacao concluida"}


async def _get_fb_conn(db: AsyncSession, empresa: str):
    result = await db.execute(
        select(CompanyConfig).where(CompanyConfig.company_code == empresa)
    )
    cc = result.scalar_one_or_none()
    if not cc:
        from ..config import settings as backend_settings
        cc = CompanyConfig(
            company_code=empresa,
            fb_database=backend_settings.FB_DATABASE,
            fb_user=backend_settings.FB_USER,
            fb_password=backend_settings.FB_PASSWORD,
        )
        db.add(cc)
        await db.commit()
        await db.refresh(cc)
    from ..fb_utils import fb_connect_timeout
    return await asyncio.to_thread(
        fb_connect_timeout,
        cc.fb_database.replace("/", "\\"),
        cc.fb_user,
        cc.fb_password,
    )


@router.get("/tipos")
async def list_tipos_cliente(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    empresa = current_user.eco_empresa or "01"
    fb_conn = await _get_fb_conn(db, empresa)
    try:
        cursor = fb_conn.cursor()
        cursor.execute("SELECT COD_TIPO, DESCR_TIPO FROM TRecTipoCliente WHERE ATIVO = 1 ORDER BY COD_TIPO")
        rows = cursor.fetchall()
        fb_conn.commit()
    except Exception:
        fb_conn.rollback()
        raise
    finally:
        fb_conn.close()

    return [
        {"cod_tipo": str(r[0] or "").strip(), "descr_tipo": str(r[1] or "").strip()}
        for r in rows
    ]


@router.get("/clientes")
async def list_clientes(
    page: int = Query(0, ge=0),
    nome: str = Query(""),
    page_size: int = Query(100, ge=1, le=500),
    tipo: str = Query(""),
    offset_days: int = Query(0),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    empresa = current_user.eco_empresa or "01"
    fb_conn = await _get_fb_conn(db, empresa)

    params = [empresa]
    filtros = []
    if nome:
        if len(nome) >= 3:
            filtros.append("AND UPPER(Clg.Nome) STARTING WITH UPPER(?)")
        else:
            filtros.append("AND Clg.Nome CONTAINING ?")
        params.append(nome)

    if tipo:
        codigos = [t.strip() for t in tipo.split(",") if t.strip()]
        if codigos:
            placeholders = ", ".join(["?"] * len(codigos))
            filtros.append(f"AND Clg.TipoCliente IN ({placeholders})")
            params.extend(codigos)

    sql = f"""
        SELECT FIRST {page_size} SKIP {page * page_size}
               Emp.Codigo,
               Clg.Codigo                                          AS Cliente,
               Clg.Nome,
               COALESCE(NULLIF(TRIM(Clg.FoneCelular), ''), NULLIF(TRIM(Clg.Fone), '')) AS Fone,
               Clg.Fone                                            AS FoneFixo,
               Clg.FoneCelular                                     AS FoneCelular
          FROM TRecClienteGeral Clg
          JOIN TGerEmpresa Emp ON Emp.Codigo = ?
         WHERE 1=1 {' '.join(filtros)}
         ORDER BY Clg.Nome
    """
    try:
        cursor = fb_conn.cursor()
        cursor.execute(sql, tuple(params))
        rows = cursor.fetchall()
        pv_map = primeiros_vencimentos(fb_conn, empresa, [str(r[1] or "") for r in rows])
        fb_conn.commit()
    except Exception:
        fb_conn.rollback()
        raise
    finally:
        fb_conn.close()

    from datetime import date, timedelta

    def _next_check(pv):
        if not pv:
            return None
        return str(pv + timedelta(days=offset_days))

    return {
        "data": [
            {
                "codigo": str(r[1] or ""),
                "nome": str(r[2] or ""),
                "fone": str(r[3] or "").strip(),
                "fone_fixo": str(r[4] or "").strip(),
                "fone_celular": str(r[5] or "").strip(),
                "primeiro_vencimento": str(pv_map.get(str(r[1] or ""), "") or ""),
                "next_check_date": _next_check(pv_map.get(str(r[1] or ""))),
            }
            for r in rows
        ],
        "page": page,
        "page_size": page_size,
        "has_more": len(rows) >= page_size,
    }


@router.get("/pendencias/{client_code}")
async def get_client_pendencias(
    client_code: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    empresa = current_user.eco_empresa or "01"
    fb_conn = await _get_fb_conn(db, empresa)

    from ..services.client_billing_service import COBRANCA_SQL
    try:
        cursor = fb_conn.cursor()
        cursor.execute("""
            SELECT Clg.Nome, Clg.CpfCnpj, Clg.Fone, Clg.FoneCelular,
                   Clg.Endereco, Clg.NumeroEndereco, Clg.Bairro, Clg.Cidade, Clg.Regiao
              FROM TRecClienteGeral Clg
             WHERE Clg.Codigo = ?
        """, (client_code,))
        client_row = cursor.fetchone()

        cursor.execute(COBRANCA_SQL, (empresa, client_code))
        rows = cursor.fetchall()
        fb_conn.commit()
    except Exception:
        fb_conn.rollback()
        raise
    finally:
        fb_conn.close()

    client_info = {
        "client_code": client_code,
        "client_name": client_row[0] if client_row else "",
        "cpf_cnpj": client_row[1] if client_row else "",
        "fone": str(client_row[3] or client_row[2] or "").strip() if client_row else "",
        "fone_fixo": str(client_row[2] or "").strip() if client_row else "",
        "fone_celular": str(client_row[3] or "").strip() if client_row else "",
        "endereco": client_row[4] if client_row else "",
        "numero": client_row[5] if client_row else "",
        "bairro": client_row[6] if client_row else "",
        "cidade": client_row[7] if client_row else "",
        "regiao": client_row[8] if client_row else "",
    }

    result_list = []
    for r in rows:
        venc = str(r[17])[:10] if r[17] else ""
        emissao = str(r[16])[:10] if r[16] else ""
        item = {
            "documento_str": r[13] if r[13] else "",
            "emissao": emissao,
            "vencimento": venc,
            "valor_total": float(r[18] or 0),
            "valor_pendente": float(r[20] or 0),
            "multa": float(r[21] or 0),
            "juros": float(r[22] or 0),
            "situacao": r[30] if r[30] else "",
        }
        result_list.append(item)

    return {**client_info, "pendencias": result_list}


@router.get("/scheduler-status")
async def scheduler_status(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    from ..services.client_billing_service import _now_local, _today_local
    from datetime import timedelta

    now = _now_local()
    today = _today_local()
    current_time = now.strftime("%H:%M")

    result = await db.execute(select(ClientBillingConfig))
    all_configs = result.scalars().all()

    active_configs = [c for c in all_configs if c.is_active]
    inactive_configs = [c for c in all_configs if not c.is_active]

    configs_info = []
    for c in active_configs:
        next_check = c.next_check_date
        send_time = c.send_time or "09:00"
        would_send = False
        reason = ""

        if next_check and next_check > today:
            reason = f"next_check_date({next_check}) > today({today})"
        elif current_time < send_time:
            reason = f"current_time({current_time}) < send_time({send_time})"
        else:
            would_send = True
            reason = "pronto para enviar"

        configs_info.append({
            "id": str(c.id),
            "client_code": c.client_code,
            "client_name": c.client_name,
            "offset_days": c.offset_days,
            "send_time": c.send_time,
            "next_check_date": str(c.next_check_date) if c.next_check_date else None,
            "last_sent_at": str(c.last_sent_at) if c.last_sent_at else None,
            "last_pendencia_vencimento": str(c.last_pendencia_vencimento) if c.last_pendencia_vencimento else None,
            "would_send_now": would_send,
            "reason": reason,
        })

    return {
        "now_local": str(now),
        "today": str(today),
        "current_time": current_time,
        "timezone_offset": _cbs_settings.TIMEZONE_OFFSET,
        "total_configs": len(all_configs),
        "active_configs": len(active_configs),
        "inactive_configs": len(inactive_configs),
        "configs": configs_info,
    }


from ..config import settings as _cbs_settings


@router.post("/reprocess")
async def reprocess_all_configs(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    from ..services.client_billing_service import ClientBillingService, _now_local

    result = await db.execute(
        select(ClientBillingConfig).where(ClientBillingConfig.is_active == True)
    )
    configs = result.scalars().all()

    svc = ClientBillingService(db)
    reprocessed = 0
    errors = []

    for config in configs:
        try:
            has_pendencias, next_date = await svc.get_client_pendencia_info(
                config.eco_empresa or "01", config.client_code, config.offset_days
            )
            config.next_check_date = next_date
            config.is_active = has_pendencias
            reprocessed += 1
        except Exception as e:
            errors.append(f"{config.client_code}: {e}")

    await db.commit()

    return {
        "reprocessed": reprocessed,
        "errors": errors,
        "timestamp": str(_now_local()),
    }
