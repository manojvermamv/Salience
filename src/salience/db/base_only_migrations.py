"""Base-only migrations keep the frozen publication rollback verifier v14.

The publication qualification code is frozen at migration 0067_base_contract
(rollback verifier v14). A migration after it may only touch base_* tables;
tests/unit/test_base_only_migrations.py enforces that by reading each
migration's SQL. The frozen head checks map a head reached from 0067 through
these revisions back to 0067, and refuse a head with any other revision in
between.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

FROZEN_HEAD: Final = "0067_base_contract"
BASE_ONLY_MIGRATIONS: Final[frozenset[str]] = frozenset(
    {
        "0068_base_safety", "0069_base_studio", "0070_base_posts", "0071_base_steady", "0072_base_delivery",
        "0073_base_talk", "0074_base_channel",
    }
)
# Each base-only revision's down_revision, for checks that see only a database
# head and no migration files. The migration walk test keeps it equal to the files.
BASE_ONLY_PARENTS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "0068_base_safety": FROZEN_HEAD,
        "0069_base_studio": "0068_base_safety",
        "0070_base_posts": "0069_base_studio",
        "0071_base_steady": "0070_base_posts",
        "0072_base_delivery": "0071_base_steady",
        "0073_base_talk": "0072_base_delivery",
        "0074_base_channel": "0073_base_talk",
    }
)


def frozen_head_for(head: str, parents: Mapping[str, str | None]) -> str | None:
    """Return the frozen head a migration head stands for.

    FROZEN_HEAD when head is FROZEN_HEAD, or when walking parents from head
    reaches FROZEN_HEAD through base-only revisions only. head unchanged when
    the walk never reaches FROZEN_HEAD (an earlier or unknown head). None when
    a non-base revision lies between head and FROZEN_HEAD, or the walk loops.
    """
    if head == FROZEN_HEAD:
        return FROZEN_HEAD
    only_base = True
    seen: set[str] = set()
    current: str | None = head
    while current is not None and current != FROZEN_HEAD:
        if current in seen:
            return None
        seen.add(current)
        only_base = only_base and current in BASE_ONLY_MIGRATIONS
        current = parents.get(current)
    if current is None:
        return head
    return FROZEN_HEAD if only_base else None
