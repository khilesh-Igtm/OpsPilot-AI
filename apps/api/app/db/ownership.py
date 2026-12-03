from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import ColumnElement, SQLColumnExpression


@dataclass(frozen=True, slots=True)
class OwnerScope:
    """Scope repository queries to the user authenticated by the caller."""

    user_id: UUID

    def owns(self, column: SQLColumnExpression[UUID]) -> ColumnElement[bool]:
        return column == self.user_id
