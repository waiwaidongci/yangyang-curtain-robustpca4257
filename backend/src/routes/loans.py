from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from src.enums import Role, SignoffStatus, SwatchStatus
from src.principal import current_user, require
from src.schemas.loans import (
    SignoffInput,
    SignoffItem,
    SwatchItem,
    SwatchRegisterInput,
    SwatchReturnInput,
)
from src.services import loans, signoff_service


router = APIRouter(tags=["Loaned swatches and replacement lineage"])


@router.post("/curtain-inspection-segments/{dataset_id}/loaned-swatches",
             response_model=SwatchItem, status_code=201)
def register_swatch(
    dataset_id: UUID,
    data: SwatchRegisterInput,
    user=Depends(require(Role.ANALYST)),
):
    """Mark an observation row as an externally borrowed test swatch."""
    return loans.register_swatch(dataset_id, data, user["id"])


@router.get("/curtain-inspection-segments/{dataset_id}/loaned-swatches",
            response_model=list[SwatchItem])
def list_swatches(
    dataset_id: UUID,
    status: SwatchStatus | None = None,
    _user=Depends(current_user),
):
    return loans.list_swatches(dataset_id, status)


@router.post("/curtain-inspection-segments/{dataset_id}/swatch-returns", status_code=200)
def return_swatches(
    dataset_id: UUID,
    data: SwatchReturnInput,
    user=Depends(require(Role.ANALYST)),
):
    """Confirm swatch returns: withdraw affected reports and enqueue replacements."""
    return loans.return_swatches(dataset_id, data, user["id"])


@router.get("/runs/{run_id}/replacement-chain")
def replacement_chain(run_id: UUID, _user=Depends(current_user)):
    """Batch read-back of replacement reports rooted at a withdrawn run."""
    return loans.replacement_chain(run_id)


@router.post("/runs/{run_id}/signoffs", response_model=SignoffItem, status_code=201)
def create_signoff(
    run_id: UUID,
    data: SignoffInput,
    user=Depends(require(Role.REPAIR)),
):
    """Repair station signs off a segment against the original single run."""
    return signoff_service.sign(run_id, data, user["id"])


@router.get("/runs/{run_id}/signoffs", response_model=list[SignoffItem])
def run_signoffs(run_id: UUID, _user=Depends(current_user)):
    return signoff_service.list_for_run(run_id)


@router.get("/signoff-credentials", response_model=list[SignoffItem])
def signoff_credentials(
    dataset_id: UUID | None = None,
    status: SignoffStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    """Batch read-back of sign-off credentials, optionally scoped to one batch."""
    return signoff_service.list_credentials(dataset_id, status, limit, offset)
