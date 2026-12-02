from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"
    REPAIR = "repair"


class RunState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"


class Verdict(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


class SwatchStatus(StrEnum):
    ON_LOAN = "on_loan"
    RETURNED = "returned"


class SignoffStatus(StrEnum):
    ACTIVE = "active"
    VOIDED = "voided"
