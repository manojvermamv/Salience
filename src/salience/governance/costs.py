from enum import StrEnum


class BudgetExceeded(ValueError):
    pass


class ReservationNotFound(KeyError):
    pass


class IdempotencyConflict(ValueError):
    pass


class CostSettlementStatus(StrEnum):
    RESERVED = "reserved"
    PENDING_ACTUAL = "pending_actual"
    SETTLED = "settled"
    RELEASED = "released"
    OVERAGE_PENDING_APPROVAL = "overage_pending_approval"

