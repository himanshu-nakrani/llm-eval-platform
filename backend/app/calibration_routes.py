from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import Identity, get_tenant_object, require_roles
from app.calibration_service import calibration_to_dict, latest_calibration
from app.database import get_db
from app.errors import APIError
from app.models import Calibration

router = APIRouter(prefix="/v1/calibrations", tags=["calibration"])


@router.get("")
def get_latest_calibration(
    grader_revision: str = Query(min_length=1, max_length=128),
    rubric_revision: int = Query(ge=0),
    baseline_prompt_revision: str = Query(min_length=1, max_length=128),
    candidate_prompt_revision: str = Query(min_length=1, max_length=128),
    identity: Identity = Depends(require_roles("reader", "reviewer")),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    calibration = latest_calibration(
        session,
        tenant_id=identity.tenant_id,
        grader_revision=grader_revision,
        rubric_revision=rubric_revision,
        baseline_prompt_revision=baseline_prompt_revision,
        candidate_prompt_revision=candidate_prompt_revision,
    )
    if calibration is None:
        raise APIError(404, "not_found", "Calibration not found")
    return calibration_to_dict(calibration)


@router.get("/{calibration_id}")
def get_calibration(
    calibration_id: str,
    identity: Identity = Depends(require_roles("reader", "reviewer")),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    calibration = get_tenant_object(
        session, Calibration, identity, id=calibration_id
    )
    return calibration_to_dict(calibration)
