from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.post("", response_model=schemas.OrganizationOut, status_code=201)
def create_organization(
    payload: schemas.OrganizationCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    org = models.Organization(name=payload.name)
    db.add(org)
    db.flush()
    membership = models.OrganizationMembership(
        user_id=current_user.id, organization_id=org.id, role=models.OrgRole.owner.value
    )
    db.add(membership)
    db.commit()
    db.refresh(org)
    return org


@router.get("", response_model=list[schemas.OrganizationOut])
def list_organizations(
    db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)
):
    return (
        db.query(models.Organization)
        .join(models.OrganizationMembership)
        .filter(models.OrganizationMembership.user_id == current_user.id)
        .all()
    )


def _assert_member(db: Session, user_id: str, organization_id: str):
    m = (
        db.query(models.OrganizationMembership)
        .filter_by(user_id=user_id, organization_id=organization_id)
        .first()
    )
    if not m:
        raise HTTPException(status_code=403, detail="Not a member of this organization")
    return m


@router.get("/{organization_id}", response_model=schemas.OrganizationOut)
def get_organization(
    organization_id: str,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    _assert_member(db, current_user.id, organization_id)
    org = db.get(models.Organization, organization_id)
    if not org:
        raise HTTPException(status_code=404, detail="Organization not found")
    return org
