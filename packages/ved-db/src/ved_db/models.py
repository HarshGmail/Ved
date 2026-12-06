import calendar
import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Literal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Integer,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    Sequence,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

MessageRole = Literal["user", "assistant"]
DocumentStatus = Literal["pending", "indexed", "failed"]
PendingActionStatus = Literal["pending", "approved", "denied", "expired"]
PENDING_ACTION_STATUSES: tuple[PendingActionStatus, ...] = (
    "pending",
    "approved",
    "denied",
    "expired",
)
DOCUMENT_STATUSES: tuple[DocumentStatus, ...] = ("pending", "indexed", "failed")
SHA256_HEX_LENGTH = 64
EMAIL_MAX_LENGTH = 320
CONNECTION_NAME_MAX_LENGTH = 20
FAMILY_NOTE_MAX_LENGTH = 1000
FAMILY_PERSON_ID_MAX_LENGTH = 100
DEFAULT_BRIEFING_TIME = time(7, 30)
PRIVATE_NOTE_MAX_LENGTH = 1000
CUSTOM_VOICE_NAME_MAX_LENGTH = 40
CUSTOM_VOICE_GENDERS = ("male", "female")
PENDING_ACTION_TOOL_MAX_LENGTH = 200
PENDING_ACTION_SUMMARY_MAX_LENGTH = 500

CONVERSATION_MESSAGE_SEQUENCE = Sequence("conversation_messages_sequence_seq")

EMBEDDING_DIMENSIONS = 768
HNSW_GRAPH_DEGREE = 16
HNSW_BUILD_CANDIDATES = 64

LEAP_DAY = (2, 29)
LEAP_DAY_FALLBACK = 28


def birthday_in(year: int, month: int, day: int) -> date:
    if (month, day) == LEAP_DAY and not calendar.isleap(year):
        return date(year, month, LEAP_DAY_FALLBACK)
    return date(year, month, day)


class Base(DeclarativeBase):
    pass


def owner_column(table_name: str) -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
            name=f"fk_{table_name}_user_id_users",
        ),
        index=True,
        nullable=False,
    )


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(EMAIL_MAX_LENGTH), unique=True)
    name: Mapped[str | None] = mapped_column(String(200), default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Person(Base):
    __tablename__ = "people"
    __table_args__ = (
        Index("uq_people_user_name_lower", "user_id", text("lower(name)"), unique=True),
        CheckConstraint(
            "(birth_month IS NULL) = (birth_day IS NULL)",
            name="ck_people_birthday_month_and_day_together",
        ),
        CheckConstraint(
            "birth_month BETWEEN 1 AND 12", name="ck_people_birth_month_range"
        ),
        CheckConstraint("birth_day BETWEEN 1 AND 31", name="ck_people_birth_day_range"),
        CheckConstraint(
            "birthday_notice_days >= 0", name="ck_people_birthday_notice_days_positive"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("people")
    name: Mapped[str] = mapped_column(String(200))
    relation: Mapped[str | None] = mapped_column(String(100), default=None)
    birth_month: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    birth_day: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    birth_year: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    birthday_notice_days: Mapped[int] = mapped_column(
        SmallInteger, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def next_birthday(self, on_or_after: date) -> date | None:
        if self.birth_month is None or self.birth_day is None:
            return None
        this_year = birthday_in(on_or_after.year, self.birth_month, self.birth_day)
        if this_year >= on_or_after:
            return this_year
        return birthday_in(on_or_after.year + 1, self.birth_month, self.birth_day)

    def age_on(self, day: date) -> int | None:
        if self.birth_year is None:
            return None
        return day.year - self.birth_year


class Reminder(Base):
    __tablename__ = "reminders"
    __table_args__ = (
        UniqueConstraint(
            "person_id",
            "birthday_on",
            "lead_days",
            name="uq_reminders_person_birthday_lead",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("reminders")
    text: Mapped[str] = mapped_column(String(500))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "people.id", ondelete="CASCADE", name="fk_reminders_person_id_people"
        ),
        default=None,
    )
    birthday_on: Mapped[date | None] = mapped_column(Date, default=None)
    lead_days: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "conversations.id",
            ondelete="SET NULL",
            name="fk_reminders_conversation_id_conversations",
        ),
        default=None,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PushSubscription(Base):
    __tablename__ = "push_subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("push_subscriptions")
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    keys: Mapped[dict[str, Any]] = mapped_column(JSONB)
    label: Mapped[str | None] = mapped_column(String(200), default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )


class MCPConnection(Base):
    __tablename__ = "mcp_connections"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_mcp_connections_user_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("mcp_connections")
    name: Mapped[str] = mapped_column(String(CONNECTION_NAME_MAX_LENGTH))
    url: Mapped[str] = mapped_column(Text)
    token_encrypted: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class FamilyNote(Base):
    __tablename__ = "family_notes"
    __table_args__ = (
        CheckConstraint(
            f"char_length(text) BETWEEN 1 AND {FAMILY_NOTE_MAX_LENGTH}",
            name="ck_family_notes_text_length",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    text: Mapped[str] = mapped_column(Text)
    author_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
            name="fk_family_notes_author_user_id_users",
        ),
        index=True,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class PrivateNote(Base):
    __tablename__ = "private_notes"
    __table_args__ = (
        CheckConstraint(
            f"char_length(text) BETWEEN 1 AND {PRIVATE_NOTE_MAX_LENGTH}",
            name="ck_private_notes_text_length",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("private_notes")
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class CustomVoice(Base):
    __tablename__ = "custom_voices"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_custom_voices_user_id_name"),
        CheckConstraint(
            f"char_length(name) BETWEEN 1 AND {CUSTOM_VOICE_NAME_MAX_LENGTH}",
            name="ck_custom_voices_name_length",
        ),
        CheckConstraint(
            "gender IN ('male', 'female')", name="ck_custom_voices_gender"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("custom_voices")
    name: Mapped[str] = mapped_column(String(CUSTOM_VOICE_NAME_MAX_LENGTH))
    gender: Mapped[str] = mapped_column(String(6))
    duration_seconds: Mapped[float] = mapped_column(Numeric(6, 2))
    consented_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class BriefingSettings(Base):
    __tablename__ = "briefing_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
            name="fk_briefing_settings_user_id_users",
        ),
        primary_key=True,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    send_at: Mapped[time] = mapped_column(
        Time, default=DEFAULT_BRIEFING_TIME, server_default=text("'07:30:00'")
    )
    birthday_alerts: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )
    last_briefing_on: Mapped[date | None] = mapped_column(Date, default=None)


class FamilyBirthdayAlert(Base):
    __tablename__ = "family_birthday_alerts"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "family_person_id",
            "year",
            name="uq_family_birthday_alerts_user_person_year",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("family_birthday_alerts")
    family_person_id: Mapped[str] = mapped_column(String(FAMILY_PERSON_ID_MAX_LENGTH))
    year: Mapped[int] = mapped_column(SmallInteger)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PendingAction(Base):
    __tablename__ = "pending_actions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'denied', 'expired')",
            name="ck_pending_actions_status_known",
        ),
        Index("ix_pending_actions_conversation", "conversation_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("pending_actions")
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "conversations.id",
            ondelete="CASCADE",
            name="fk_pending_actions_conversation_id_conversations",
        ),
        default=None,
    )
    tool_name: Mapped[str] = mapped_column(String(PENDING_ACTION_TOOL_MAX_LENGTH))
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    summary: Mapped[str] = mapped_column(String(PENDING_ACTION_SUMMARY_MAX_LENGTH))
    status: Mapped[PendingActionStatus] = mapped_column(
        String(16), default="pending", server_default="pending"
    )
    result: Mapped[str | None] = mapped_column(Text, default=None)
    result_failed: Mapped[bool | None] = mapped_column(Boolean, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("conversations")
    title: Mapped[str | None] = mapped_column(String(200), default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    messages: Mapped[list["ConversationMessage"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="ConversationMessage.sequence",
    )


class ConversationMessage(Base):
    __tablename__ = "conversation_messages"
    __table_args__ = (
        Index("ix_conversation_messages_thread", "conversation_id", "sequence"),
        Index(
            "ix_conversation_messages_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={
                "m": HNSW_GRAPH_DEGREE,
                "ef_construction": HNSW_BUILD_CANDIDATES,
            },
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence: Mapped[int] = mapped_column(
        BigInteger,
        CONVERSATION_MESSAGE_SEQUENCE,
        server_default=CONVERSATION_MESSAGE_SEQUENCE.next_value(),
    )
    role: Mapped[MessageRole] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(100), default=None)
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS), default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    conversation: Mapped[Conversation] = relationship(back_populates="messages")


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("user_id", "sha256", name="uq_documents_user_sha256"),
        CheckConstraint(
            "status IN ('pending', 'indexed', 'failed')",
            name="ck_documents_status_known",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = owner_column("documents")
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(SHA256_HEX_LENGTH))
    page_count: Mapped[int | None] = mapped_column(Integer, default=None)
    status: Mapped[DocumentStatus] = mapped_column(
        String(16), default="pending", server_default="pending", index=True
    )
    error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="DocumentChunk.ordinal",
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        UniqueConstraint(
            "document_id", "ordinal", name="uq_document_chunks_document_ordinal"
        ),
        Index(
            "ix_document_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={
                "m": HNSW_GRAPH_DEGREE,
                "ef_construction": HNSW_BUILD_CANDIDATES,
            },
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "documents.id",
            ondelete="CASCADE",
            name="fk_document_chunks_document_id_documents",
        ),
        nullable=False,
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    page_number: Mapped[int | None] = mapped_column(Integer, default=None)
    embedding: Mapped[list[float] | None] = mapped_column(
        Vector(EMBEDDING_DIMENSIONS), default=None
    )

    document: Mapped[Document] = relationship(back_populates="chunks")


class LlmUsage(Base):
    __tablename__ = "llm_usage"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int] = mapped_column(Integer)
    cache_creation_input_tokens: Mapped[int] = mapped_column(Integer)
    cache_read_input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), default=None)


class LlmBalance(Base):
    __tablename__ = "llm_balance"
    __table_args__ = (CheckConstraint("id = 1", name="ck_llm_balance_single_row"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    balance_usd: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
