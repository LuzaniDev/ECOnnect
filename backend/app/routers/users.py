from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from uuid import UUID
from ..database import get_db
from ..deps import require_admin
from ..models.user import User
from ..schemas.user import UserResponse, UserUpdate, UserPermissionsUpdate

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/", response_model=list[UserResponse])
async def list_users(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    query = select(User).order_by(User.created_at.desc())
    if current_user.eco_empresa:
        query = query.where(User.eco_empresa == current_user.eco_empresa)
    result = await db.execute(query)
    return result.scalars().all()


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
    user_id: UUID,
    data: UserUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if current_user.eco_empresa and user.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    if data.email is not None:
        user.email = data.email
    if data.role is not None:
        user.role = data.role
    if data.is_active is not None:
        user.is_active = data.is_active
    if data.cobranca_cooldown_hours is not None:
        user.cobranca_cooldown_hours = data.cobranca_cooldown_hours

    await db.commit()
    await db.refresh(user)
    return user


@router.put("/{user_id}/permissions", response_model=UserResponse)
async def update_user_permissions(
    user_id: UUID,
    data: UserPermissionsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if current_user.eco_empresa and user.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    user.tab_permissions = data.tab_permissions
    await db.commit()
    await db.refresh(user)
    return user


@router.delete("/{user_id}")
async def delete_user(
    user_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if current_user.eco_empresa and user.eco_empresa != current_user.eco_empresa:
        raise HTTPException(status_code=403, detail="Acesso negado")

    await db.delete(user)
    await db.commit()
    return {"message": "User deleted successfully"}
