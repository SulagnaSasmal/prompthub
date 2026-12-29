import uuid
from datetime import UTC, datetime

from sqlalchemy import TIMESTAMP, Column, ForeignKey, String, Text, Uuid
from sqlalchemy.orm import relationship

from app.core.database import Base

# Every version needs one of each before it can be approved.
CHECK_TYPES = ("PII", "Compliance", "Bias", "Hallucination", "Ownership")


class GovernanceCheck(Base):
    __tablename__ = "governance_checks"

    check_id = Column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id = Column(Uuid(as_uuid=True), ForeignKey("versions.version_id"), nullable=False)
    # One of CHECK_TYPES
    check_type = Column(String(30), nullable=False)
    # Pass / Flag / Fail
    result = Column(String(10), nullable=False)
    notes = Column(Text, nullable=True)
    checked_by = Column(Uuid(as_uuid=True), ForeignKey("users.user_id"), nullable=False)
    checked_at = Column(TIMESTAMP(timezone=True), default=lambda: datetime.now(UTC))

    version = relationship("Version", back_populates="governance_checks")
    checker = relationship("User", foreign_keys=[checked_by])
