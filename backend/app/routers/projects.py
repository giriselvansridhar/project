from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..deps import get_current_user
from .organizations import _assert_member

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post("", response_model=schemas.ProjectOut, status_code=201)
def create_project(
    payload: schemas.ProjectCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    _assert_member(db, current_user.id, payload.organization_id)
    project = models.Project(
        organization_id=payload.organization_id, name=payload.name, description=payload.description
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@router.get("", response_model=list[schemas.ProjectOut])
def list_projects(
    organization_id: str | None = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = (
        db.query(models.Project)
        .join(models.Organization)
        .join(models.OrganizationMembership, models.OrganizationMembership.organization_id == models.Organization.id)
        .filter(models.OrganizationMembership.user_id == current_user.id)
    )
    if organization_id:
        q = q.filter(models.Project.organization_id == organization_id)
    return q.all()


def _get_project_or_404(db: Session, project_id: str, user_id: str) -> models.Project:
    project = db.get(models.Project, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    _assert_member(db, user_id, project.organization_id)
    return project


@router.get("/{project_id}", response_model=schemas.ProjectOut)
def get_project(
    project_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)
):
    return _get_project_or_404(db, project_id, current_user.id)
