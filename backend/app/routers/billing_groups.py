import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from uuid import UUID
from datetime import datetime
from ..database import get_db, async_session
from ..deps import get_current_user, require_admin
from ..models.user import User
from ..models.client_billing import BillingGroup, BillingGroupClient, BillingGroupExcludedClient, BillingTemplate, ClientBillingConfig
from ..schemas.client_billing import (
    BillingGroupCreate, BillingGroupUpdate, BillingGroupResponse,
    GroupClientCreate, GroupClientResponse,
    GroupTypeSyncUpdate, ExcludeClientRequest, ExcludedClientResponse,
)
import logging
from ..services.audit_service import log_action
from ..services.client_billing_service import ClientBillingService, primeiros_vencimentos

logger = logging.getLogger("billing_groups")

router = APIRouter(prefix="/api/billing-groups", tags=["billing-groups"])


def _build_client_response(c) -> dict:
    return {
        "id": c.id,
        "client_code": c.client_code,
        "client_name": c.client_name,
        "client_phone": c.client_phone,
        "config_id": c.config_id,
        "next_check_date": str(c.config.next_check_date) if c.config and c.config.next_check_date else None,
        "created_at": c.created_at,
    }


def _build_group_response(g) -> dict:
    return {
        "id": g.id,
        "name": g.name,
        "eco_empresa": g.eco_empresa,
        "billing_template_id": g.billing_template_id,
        "template_name": g.template_name,
        "template_method": g.template_method,
        "template_url": g.template_url,
        "template_headers": g.template_headers,
        "template_body": g.template_body,
        "template_tag": g.template_tag,
        "api_token": g.api_token,
        "flow_id": g.flow_id,
        "offset_days": g.offset_days,
        "send_time": g.send_time,
        "status": g.status,
        "source_tipo_codes": g.source_tipo_codes,
        "auto_sync_enabled": g.auto_sync_enabled,
        "created_by": g.created_by,
        "created_at": g.created_at,
        "updated_at": g.updated_at,
        "clients": [_build_client_response(c) for c in g.clients],
    }


async def _attach_pendencia_dates(responses: list[dict], db: AsyncSession):
    """Preenche next_check_date vivo (vencimento da 1a pendencia + offset) nos
    clientes de grupo que ainda nao tem data vinda do config."""
    pendentes = []
    for resp in responses:
        for c in resp.get("clients", []):
            if not c.get("next_check_date"):
                pendentes.append((resp, c))
    if not pendentes:
        return
    empresa = (responses[0] or {}).get("eco_empresa") or "01"
    codigos = [c["client_code"] for _, c in pendentes]
    try:
        from ..models.company_config import CompanyConfig
        from ..config import settings as backend_settings
        result = await db.execute(
            select(CompanyConfig).where(CompanyConfig.company_code == empresa)
        )
        cc = result.scalar_one_or_none()
        if not cc:
            cc = CompanyConfig(
                company_code=empresa,
                fb_database=backend_settings.FB_DATABASE,
                fb_user=backend_settings.FB_USER,
                fb_password=backend_settings.FB_PASSWORD,
            )
        import fdb
        fb_conn = fdb.connect(
            dsn=cc.fb_database.replace("/", "\\"),
            user=cc.fb_user,
            password=cc.fb_password,
            charset="WIN1252",
        )
    except Exception:
        fb_conn = None
    if not fb_conn:
        return
    try:
        pv_map = primeiros_vencimentos(fb_conn, empresa, codigos)
    except Exception:
        pv_map = {}
    finally:
        fb_conn.close()
    from datetime import date, timedelta
    for resp, c in pendentes:
        pv = pv_map.get(str(c["client_code"]))
        if not pv:
            continue
        offset = int(resp.get("offset_days") or 0)
        c["next_check_date"] = str(pv + timedelta(days=offset))


@router.get("", response_model=list[BillingGroupResponse])
async def list_groups(
    status: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    empresa = current_user.eco_empresa or "01"
    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.eco_empresa == empresa)
        .order_by(BillingGroup.created_at.desc())
    )
    if status:
        query = query.where(BillingGroup.status == status)
    result = await db.execute(query)
    groups = result.scalars().all()
    responses = [_build_group_response(g) for g in groups]
    await _attach_pendencia_dates(responses, db)
    return responses


@router.get("/{group_id}", response_model=BillingGroupResponse)
async def get_group(
    group_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group_id)
    )
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")
    response = _build_group_response(g)
    await _attach_pendencia_dates([response], db)
    return response


@router.post("", response_model=BillingGroupResponse)
async def create_group(
    data: BillingGroupCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    eco_empresa = current_user.eco_empresa or "01"
    billing_template_id = data.billing_template_id

    if billing_template_id:
        tpl_result = await db.execute(
            select(BillingTemplate).where(BillingTemplate.id == billing_template_id)
        )
        tpl = tpl_result.scalar_one_or_none()
        if not tpl:
            raise HTTPException(status_code=404, detail="Template nao encontrado")
        group = BillingGroup(
            name=data.name,
            eco_empresa=eco_empresa,
            billing_template_id=billing_template_id,
            template_name=tpl.name,
            template_method=tpl.method,
            template_url=tpl.url,
            template_headers=tpl.headers,
            template_body=tpl.body,
            template_tag=tpl.tag,
            api_token=tpl.api_token,
            flow_id=tpl.flow_id,
            offset_days=tpl.offset_days,
            send_time=tpl.send_time,
            status="pending",
            created_by=current_user.id,
        )
    else:
        group = BillingGroup(
            name=data.name,
            eco_empresa=eco_empresa,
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
            status="pending",
            created_by=current_user.id,
        )
    group.offset_days = data.offset_days
    group.send_time = data.send_time
    db.add(group)
    await db.flush()

    for c in data.clients:
        client = BillingGroupClient(
            group_id=group.id,
            client_code=c.client_code,
            client_name=c.client_name,
            client_phone=c.client_phone,
        )
        db.add(client)

    await db.commit()
    await db.refresh(group)

    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group.id)
    )
    result = await db.execute(query)
    group = result.scalar_one()

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "create_billing_group", "billing_group", str(group.id),
                     {"name": group.name, "clients": len(data.clients)}, ip)
    response = _build_group_response(group)
    await _attach_pendencia_dates([response], db)
    return response


@router.put("/{group_id}", response_model=BillingGroupResponse)
async def update_group(
    group_id: UUID,
    data: BillingGroupUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group_id)
    )
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    update_data = data.model_dump(exclude_unset=True)
    clients_data = update_data.pop("clients", None)

    TEMPLATE_FIELDS = [
        "template_name", "template_method", "template_url",
        "template_headers", "template_body", "template_tag",
        "api_token", "flow_id", "offset_days", "send_time",
    ]

    billing_template_id = update_data.pop("billing_template_id", None)
    if billing_template_id is not None:
        tpl_result = await db.execute(
            select(BillingTemplate).where(BillingTemplate.id == billing_template_id)
        )
        tpl = tpl_result.scalar_one_or_none()
        if not tpl:
            raise HTTPException(status_code=404, detail="Template nao encontrado")
        g.billing_template_id = billing_template_id
        g.template_name = tpl.name
        g.template_method = tpl.method
        g.template_url = tpl.url
        g.template_headers = tpl.headers
        g.template_body = tpl.body
        g.template_tag = tpl.tag
        g.api_token = tpl.api_token
        g.flow_id = tpl.flow_id
        g.offset_days = tpl.offset_days
        g.send_time = tpl.send_time
        template_fields_updated = TEMPLATE_FIELDS[:]
    else:
        for key, value in update_data.items():
            setattr(g, key, value)
        template_fields_updated = [f for f in TEMPLATE_FIELDS if f in update_data]

    g.updated_at = datetime.utcnow()

    if "offset_days" in update_data:
        g.offset_days = update_data["offset_days"]
    if "send_time" in update_data:
        g.send_time = update_data["send_time"]

    if template_fields_updated:
        for client in g.clients:
            if client.config:
                for f in template_fields_updated:
                    setattr(client.config, f, getattr(g, f))
                if billing_template_id is not None:
                    client.config.billing_template_id = billing_template_id
                client.config.updated_at = datetime.utcnow()

    if clients_data is not None:
        existing_result = await db.execute(
            select(BillingGroupClient).where(BillingGroupClient.group_id == group_id)
        )
        existing_clients = {c.client_code: c for c in existing_result.scalars().all()}

        incoming_codes = set()
        for c in clients_data:
            client_code = c["client_code"] if isinstance(c, dict) else c.client_code
            client_name = c["client_name"] if isinstance(c, dict) else c.client_name
            client_phone = c["client_phone"] if isinstance(c, dict) else c.client_phone
            phone_field = c.get("phone_field", "") if isinstance(c, dict) else ""
            incoming_codes.add(client_code)

            if client_code in existing_clients:
                old = existing_clients[client_code]
                name_changed = old.client_name != client_name
                phone_changed = old.client_phone != client_phone
                if name_changed or phone_changed:
                    service = ClientBillingService(db)
                    await service.sync_client_to_firebird(client_code, client_name, client_phone, g.eco_empresa or "01", phone_field)
                old.client_name = client_name
                old.client_phone = client_phone
                old.config_id = old.config_id
            else:
                new_client = BillingGroupClient(
                    group_id=group_id,
                    client_code=client_code,
                    client_name=client_name,
                    client_phone=client_phone,
                )
                db.add(new_client)

        for code, old_client in existing_clients.items():
            if code not in incoming_codes:
                await db.delete(old_client)

    await db.commit()

    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group_id)
    )
    result = await db.execute(query)
    g = result.scalar_one()

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "update_billing_group", "billing_group", str(group_id),
                     {"fields": list(update_data.keys())}, ip)
    response = _build_group_response(g)
    await _attach_pendencia_dates([response], db)
    return response


@router.delete("/{group_id}")
async def delete_group(
    group_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group_id)
    )
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    await db.delete(g)
    await db.commit()

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "delete_billing_group", "billing_group", str(group_id),
                     {"name": g.name}, ip)
    return {"detail": "Grupo excluido"}


@router.post("/{group_id}/register")
async def register_group(
    group_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group_id)
    )
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")
    if not g.clients:
        raise HTTPException(status_code=400, detail="Grupo sem clientes")

    errors = []
    success_count = 0
    skipped_count = 0
    svc = ClientBillingService(db)
    for client in g.clients:
        if client.config_id:
            skipped_count += 1
            continue
        try:
            await svc.create_config_for_group_client(g, client, current_user.id)
            success_count += 1
        except Exception as e:
            logger.warning("Erro ao criar config para %s: %s", client.client_name, e)
            errors.append(f"{client.client_name}: erro ao registrar")

    if errors:
        g.status = "error"
    else:
        g.status = "registered"
    g.updated_at = datetime.utcnow()

    try:
        await db.commit()
    except Exception as e:
        logger.error("Erro no commit ao registrar grupo %s: %s", group_id, e)
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Erro ao salvar registros: {e}")

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "register_billing_group", "billing_group", str(group_id),
                     {"success": success_count, "errors": len(errors)}, ip)

    return {"status": g.status, "success": success_count, "errors": errors}


@router.post("/{group_id}/test")
async def test_group(
    group_id: UUID,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group_id)
    )
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    service = ClientBillingService(db)
    tested = 0
    errors_list = []

    for client in g.clients:
        if not client.config:
            continue
        try:
            await service.send_test(client.config)
            tested += 1
        except Exception as e:
            errors_list.append(f"{client.client_name}: {e}")

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "test_billing_group", "billing_group", str(group_id),
                     {"tested": tested, "errors": len(errors_list)}, ip)

    return {"tested": tested, "errors": errors_list}


@router.put("/{group_id}/type-sync", response_model=BillingGroupResponse)
async def update_group_type_sync(
    group_id: UUID,
    data: GroupTypeSyncUpdate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Vincula o grupo a um ou mais tipos de cliente (Firebird) e liga/desliga
    a auto-adicao de novos clientes desse(s) tipo(s) (_group_sync_loop, a cada 5min)."""
    query = (
        select(BillingGroup)
        .options(selectinload(BillingGroup.clients).selectinload(BillingGroupClient.config))
        .where(BillingGroup.id == group_id)
    )
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    g.source_tipo_codes = data.source_tipo_codes
    g.auto_sync_enabled = data.auto_sync_enabled
    g.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(g)

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "update_billing_group_type_sync", "billing_group", str(group_id),
                     {"source_tipo_codes": data.source_tipo_codes, "auto_sync_enabled": data.auto_sync_enabled}, ip)

    response = _build_group_response(g)
    await _attach_pendencia_dates([response], db)
    return response


@router.post("/{group_id}/exclude-client")
async def exclude_client_from_group(
    group_id: UUID,
    data: ExcludeClientRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Remove um cliente do grupo e registra a exclusao (reversivel) — o
    proximo ciclo de sync_groups_by_type nao vai readiciona-lo enquanto ele
    estiver na lista de descartados."""
    query = select(BillingGroup).where(BillingGroup.id == group_id)
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    client_result = await db.execute(
        select(BillingGroupClient).where(
            BillingGroupClient.group_id == group_id,
            BillingGroupClient.client_code == data.client_code,
        )
    )
    client = client_result.scalar_one_or_none()
    if client:
        if client.config_id:
            config_result = await db.execute(
                select(ClientBillingConfig).where(ClientBillingConfig.id == client.config_id)
            )
            config = config_result.scalar_one_or_none()
            if config:
                await db.delete(config)
        await db.delete(client)

    existing = await db.execute(
        select(BillingGroupExcludedClient).where(
            BillingGroupExcludedClient.group_id == group_id,
            BillingGroupExcludedClient.client_code == data.client_code,
        )
    )
    if not existing.scalar_one_or_none():
        db.add(BillingGroupExcludedClient(
            group_id=group_id,
            client_code=data.client_code,
            client_name=data.client_name,
            client_phone=data.client_phone,
            excluded_by=current_user.id,
        ))

    await db.commit()

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "exclude_billing_group_client", "billing_group", str(group_id),
                     {"client_code": data.client_code}, ip)

    return {"detail": "Cliente descartado"}


@router.get("/{group_id}/excluded", response_model=list[ExcludedClientResponse])
async def list_excluded_clients(
    group_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = select(BillingGroup).where(BillingGroup.id == group_id)
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    result = await db.execute(
        select(BillingGroupExcludedClient)
        .where(BillingGroupExcludedClient.group_id == group_id)
        .order_by(BillingGroupExcludedClient.excluded_at.desc())
    )
    return result.scalars().all()


@router.delete("/{group_id}/excluded/{client_code}")
async def reinclude_excluded_client(
    group_id: UUID,
    client_code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Tira o cliente da lista de descartados e o readiciona ao grupo
    imediatamente (recriando o ClientBillingConfig se o grupo ja estiver
    registrado), sem esperar o proximo ciclo de sync."""
    query = select(BillingGroup).where(BillingGroup.id == group_id)
    result = await db.execute(query)
    g = result.scalar_one_or_none()
    if not g:
        raise HTTPException(status_code=404, detail="Grupo nao encontrado")
    if current_user.eco_empresa and g.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    result = await db.execute(
        select(BillingGroupExcludedClient).where(
            BillingGroupExcludedClient.group_id == group_id,
            BillingGroupExcludedClient.client_code == client_code,
        )
    )
    excluded = result.scalar_one_or_none()
    if not excluded:
        raise HTTPException(status_code=404, detail="Cliente nao esta na lista de descartados")

    new_client = BillingGroupClient(
        group_id=group_id,
        client_code=excluded.client_code,
        client_name=excluded.client_name,
        client_phone=excluded.client_phone,
    )
    db.add(new_client)
    await db.delete(excluded)
    await db.flush()

    if g.status == "registered":
        svc = ClientBillingService(db)
        try:
            await svc.create_config_for_group_client(g, new_client, current_user.id)
        except Exception as e:
            logger.warning("Erro ao recriar config para %s: %s", new_client.client_name, e)

    await db.commit()

    ip = request.client.host if request.client else None
    await log_action(db, current_user.id, current_user.username,
                     "reinclude_billing_group_client", "billing_group", str(group_id),
                     {"client_code": client_code}, ip)

    return {"detail": "Cliente reincluido"}
