"""Company registration and domain verification endpoints."""

from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from asama.api.deps import require_admin
from asama.db.models import Company
from asama.db.models.company import utcnow
from asama.db.session import get_db_session
from asama.schemas.company import CompanyCreateRequest, CompanyResponse
from asama.schemas.moderation import CompanyVerifyRequest

router = APIRouter(prefix="/companies", tags=["companies"])


@router.post("", response_model=CompanyResponse, status_code=status.HTTP_201_CREATED)
async def create_company(
    body: CompanyCreateRequest,
    _: None = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> Company:
    """Register a B2B company (pending verification until domain or admin verified)."""
    existing = (
        await db.execute(select(Company).where((Company.slug == body.slug) | (Company.domain == body.domain)))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "COMPANY_EXISTS", "message": "Company slug or domain already exists"},
        )

    company = Company(
        name=body.name,
        slug=body.slug,
        domain=body.domain.lower(),
        industry=body.industry.lower(),
        country_code=body.country_code.upper(),
        verification_status="pending",
        verification_token=f"asama-verify={secrets.token_hex(16)}",
    )
    db.add(company)
    await db.commit()
    await db.refresh(company)
    return company


@router.post("/{company_id}/verify", response_model=CompanyResponse)
async def verify_company(
    company_id: uuid.UUID,
    body: CompanyVerifyRequest | None = Body(default=None),
    _: None = Depends(require_admin),
    db: AsyncSession = Depends(get_db_session),
) -> Company:
    """Mark a registered company as verified via admin approval or DNS TXT challenge."""
    company = await db.get(Company, company_id)
    if company is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "COMPANY_NOT_FOUND", "message": "Company not found"},
        )

    req = body or CompanyVerifyRequest()
    if req.method == "dns_txt" and (
        not company.verification_token or company.verification_token not in req.dns_txt_records
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "DNS_TXT_MISMATCH",
                "message": "Expected DNS TXT verification token not found",
            },
        )

    company.verification_status = "verified"
    company.verification_method = req.method
    company.verified_at = utcnow()
    await db.commit()
    await db.refresh(company)
    return company
