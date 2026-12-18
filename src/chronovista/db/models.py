"""
Database models for chronovista.

This module contains SQLAlchemy models for the enhanced multi-language
YouTube analytics database schema.
"""

from __future__ import annotations

import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)

# First ARRAY columns in this schema (ADR-011 fields_written). JSONB is the
# house pattern for structured columns, but a flat list of column names is
# what a Postgres array is for, and it queries with = ANY(...) directly.
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func, text
from uuid_utils import uuid7

from chronovista.models.enums import (
    REPAIR_NOTE,
    TagOperationType,
    entity_type_in_clause,
)

# `TranscriptSegment` declares a column named `text`, which shadows the imported
# `text()` inside that class body. This alias is how its `__table_args__` reach
# the SQL construct; everywhere else `text` is unambiguous.
sql_text = text


class Base(DeclarativeBase):
    """Base class for all database models."""

    pass


# The GIN trigram indexes declared below use the `gin_trgm_ops` operator class,
# which only exists once `pg_trgm` is installed. Migrations create the extension
# (052, 056), but `create_all()` does not run migrations — so without this hook a
# schema built straight from the ORM fails with:
#
#     operator class "gin_trgm_ops" does not exist for access method "gin"
#
# Registered on the metadata rather than at each call site: `create_all()` is
# invoked from the app, the integration conftests and the model unit tests, and
# any future caller would hit the same wall. Guarded on the dialect so the
# SQLite path used by some model tests is untouched.
@event.listens_for(Base.metadata, "before_create")
def _ensure_pg_trgm(target: Any, connection: Any, **kwargs: Any) -> None:
    """Install `pg_trgm` before `create_all()` builds the GIN trigram indexes."""
    if connection.dialect.name == "postgresql":
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))


class Channel(Base):
    """YouTube channel model with subscription tracking."""

    __tablename__ = "channels"

    # Primary key
    channel_id: Mapped[str] = mapped_column(String(24), primary_key=True)

    # Channel metadata
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    subscriber_count: Mapped[int | None] = mapped_column(BigInteger)
    video_count: Mapped[int | None] = mapped_column(Integer)
    default_language: Mapped[str | None] = mapped_column(
        String(10)
    )  # LanguageCode enum value
    country: Mapped[str | None] = mapped_column(String(2))
    thumbnail_url: Mapped[str | None] = mapped_column(String(500))

    # Subscription status
    is_subscribed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Status tracking
    availability_status: Mapped[str] = mapped_column(String(20), default="available")
    recovered_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    recovery_source: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default=None
    )
    unavailability_first_detected: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    videos: Mapped[list[Video]] = relationship("Video", back_populates="channel")
    keywords: Mapped[list[ChannelKeyword]] = relationship(
        "ChannelKeyword", back_populates="channel"
    )
    channel_topics: Mapped[list[ChannelTopic]] = relationship(
        "ChannelTopic", back_populates="channel"
    )

    # Table indexes (declared so autogenerate round-trips them)
    __table_args__ = (
        Index("idx_channels_availability_status", "availability_status"),
        Index(
            "idx_channels_needs_enrichment",
            "channel_id",
            postgresql_where=text("subscriber_count IS NULL"),
        ),
    )


class VideoCategory(Base):
    """YouTube video category model."""

    __tablename__ = "video_categories"

    # Primary key
    category_id: Mapped[str] = mapped_column(
        String(10),
        primary_key=True,
        comment="YouTube category ID",
    )

    # Category metadata
    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Category name",
    )
    assignable: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        comment="Whether creators can select this category",
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        comment="Record creation timestamp",
    )

    # Relationship to videos
    videos: Mapped[list[Video]] = relationship("Video", back_populates="category")


class Video(Base):
    """Enhanced video model with language support and content restrictions."""

    __tablename__ = "videos"

    # Primary key
    video_id: Mapped[str] = mapped_column(String(20), primary_key=True)

    # Foreign keys
    channel_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("channels.channel_id"), nullable=True
    )
    channel_name_hint: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Original channel name when channel_id is NULL",
    )
    category_id: Mapped[str | None] = mapped_column(
        String(10),
        ForeignKey("video_categories.category_id"),
        nullable=True,
        comment="YouTube video category ID",
    )

    # Video metadata
    title: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    upload_date: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    duration: Mapped[int] = mapped_column(
        Integer, nullable=False
    )  # Duration in seconds

    # Content restrictions
    made_for_kids: Mapped[bool] = mapped_column(Boolean, default=False)
    self_declared_made_for_kids: Mapped[bool] = mapped_column(Boolean, default=False)

    # Language support (LanguageCode enum values stored as strings)
    default_language: Mapped[str | None] = mapped_column(
        String(10)
    )  # LanguageCode enum value
    default_audio_language: Mapped[str | None] = mapped_column(
        String(10)
    )  # LanguageCode enum value
    available_languages: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB
    )  # JSONB array of BCP-47 codes

    # Regional and content restrictions
    region_restriction: Mapped[dict[str, list[str] | str] | None] = mapped_column(JSONB)
    content_rating: Mapped[dict[str, str] | None] = mapped_column(JSONB)

    # Engagement metrics
    like_count: Mapped[int | None] = mapped_column(Integer)
    view_count: Mapped[int | None] = mapped_column(BigInteger)
    comment_count: Mapped[int | None] = mapped_column(Integer)

    # Status tracking
    availability_status: Mapped[str] = mapped_column(String(20), default="available")
    alternative_url: Mapped[str | None] = mapped_column(
        String(500), nullable=True, default=None
    )
    recovered_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    recovery_source: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default=None
    )
    unavailability_first_detected: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    channel: Mapped[Channel | None] = relationship("Channel", back_populates="videos")
    category: Mapped[VideoCategory | None] = relationship(
        "VideoCategory", back_populates="videos"
    )
    transcripts: Mapped[list[VideoTranscript]] = relationship(
        "VideoTranscript", back_populates="video"
    )
    tags: Mapped[list[VideoTag]] = relationship("VideoTag", back_populates="video")
    localizations: Mapped[list[VideoLocalization]] = relationship(
        "VideoLocalization", back_populates="video"
    )
    user_videos: Mapped[list[UserVideo]] = relationship(
        "UserVideo", back_populates="video"
    )
    video_topics: Mapped[list[VideoTopic]] = relationship(
        "VideoTopic", back_populates="video"
    )
    playlist_memberships: Mapped[list[PlaylistMembership]] = relationship(
        "PlaylistMembership", back_populates="video"
    )

    # Table indexes (declared so autogenerate round-trips them)
    __table_args__ = (
        Index("idx_videos_availability_status", "availability_status"),
        Index("idx_videos_category_id", "category_id"),
        Index("idx_videos_channel_id", "channel_id"),
        Index(
            "idx_videos_channel_hint",
            "channel_name_hint",
            postgresql_where=text(
                "channel_id IS NULL AND channel_name_hint IS NOT NULL"
            ),
        ),
        Index(
            "idx_videos_null_channel",
            "video_id",
            postgresql_where=text("channel_id IS NULL"),
        ),
    )


class UserLanguagePreference(Base):
    """User language preferences for content consumption and learning."""

    __tablename__ = "user_language_preferences"

    # Composite primary key
    user_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    language_code: Mapped[str] = mapped_column(
        String(10), primary_key=True
    )  # LanguageCode enum value

    # Preference details
    preference_type: Mapped[str] = mapped_column(
        String(20)
    )  # FLUENT, LEARNING, INTERESTED
    priority: Mapped[int] = mapped_column(Integer)
    auto_download_transcripts: Mapped[bool] = mapped_column(Boolean, default=False)
    learning_goal: Mapped[str | None] = mapped_column(Text)

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class VideoTranscript(Base):
    """Multi-language video transcripts with quality indicators."""

    __tablename__ = "video_transcripts"

    # Composite primary key
    video_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("videos.video_id"), primary_key=True
    )
    language_code: Mapped[str] = mapped_column(
        String(10), primary_key=True
    )  # LanguageCode enum value

    # Transcript content
    transcript_text: Mapped[str] = mapped_column(Text, nullable=False)

    # Transcript metadata
    transcript_type: Mapped[str] = mapped_column(String(20))  # AUTO, MANUAL, TRANSLATED
    download_reason: Mapped[str] = mapped_column(
        String(30)
    )  # USER_REQUEST, AUTO_PREFERRED, LEARNING_LANGUAGE
    confidence_score: Mapped[float | None] = mapped_column(Float)

    # Quality indicators
    is_cc: Mapped[bool] = mapped_column(
        Boolean, default=False
    )  # Closed captions (higher quality)
    is_auto_synced: Mapped[bool] = mapped_column(
        Boolean, default=True
    )  # Auto-generated flag
    track_kind: Mapped[str] = mapped_column(
        String(20), default="standard"
    )  # standard, ASR, forced
    caption_name: Mapped[str | None] = mapped_column(
        String(255)
    )  # Caption track name/description

    # Timestamps
    downloaded_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Raw transcript data with timestamps (Feature 007)
    raw_transcript_data: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True, comment="Complete raw API response with timestamps"
    )
    has_timestamps: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="Whether raw data includes timing information",
    )
    segment_count: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Number of transcript segments"
    )
    total_duration: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="Total transcript duration in seconds"
    )
    source: Mapped[str] = mapped_column(
        String(50),
        default="youtube_transcript_api",
        nullable=False,
        comment="Source: youtube_transcript_api, youtube_data_api_v3, manual_upload, unknown",
    )

    # Correction metadata (Feature 033)
    has_corrections: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        server_default=text("false"),
        comment="Whether any segment has active corrections",
    )
    last_corrected_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Timestamp of most recent correction",
    )
    correction_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        server_default=text("0"),
        comment="Count of active (non-reverted) corrections",
    )

    # Relationships
    video: Mapped[Video] = relationship("Video", back_populates="transcripts")
    segments: Mapped[list[TranscriptSegment]] = relationship(
        "TranscriptSegment",
        back_populates="transcript",
        order_by="TranscriptSegment.sequence_number",
        cascade="all, delete-orphan",
    )
    corrections: Mapped[list[TranscriptCorrection]] = relationship(
        "TranscriptCorrection",
        back_populates="transcript",
        order_by="TranscriptCorrection.corrected_at.desc()",
    )

    # Table indexes (declared so autogenerate round-trips them)
    __table_args__ = (
        Index(
            "ix_video_transcripts_has_timestamps_true",
            "has_timestamps",
            postgresql_where=text("has_timestamps = true"),
        ),
        Index("ix_video_transcripts_segment_count", "segment_count"),
        Index("ix_video_transcripts_source", "source"),
        Index("ix_video_transcripts_total_duration", "total_duration"),
    )


# NOTE (#255): three layers deliberately share the name `TranscriptSegment`
# (this domain model, the `db/models.py` ORM, the `api/schemas` schema). Kept
# as-is; the ORM is disambiguated at import via the repo-wide `as TranscriptSegmentDB`.
class TranscriptSegment(Base):
    """Individual timed text segment from a video transcript."""

    __tablename__ = "transcript_segments"

    # Primary key
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Composite foreign key columns
    video_id: Mapped[str] = mapped_column(String(20), nullable=False)
    language_code: Mapped[str] = mapped_column(String(10), nullable=False)

    # Segment content
    text: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    has_correction: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    # Timing information
    start_time: Mapped[float] = mapped_column(Float, nullable=False)
    duration: Mapped[float] = mapped_column(Float, nullable=False)
    end_time: Mapped[float] = mapped_column(Float, nullable=False)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Composite foreign key constraint and CHECK constraints
    __table_args__ = (
        ForeignKeyConstraint(
            ["video_id", "language_code"],
            ["video_transcripts.video_id", "video_transcripts.language_code"],
            ondelete="CASCADE",
        ),
        CheckConstraint("start_time >= 0", name="chk_segment_start_time_non_negative"),
        CheckConstraint("duration >= 0", name="chk_segment_duration_non_negative"),
        CheckConstraint(
            "sequence_number >= 0", name="chk_segment_sequence_non_negative"
        ),
        Index(
            "idx_segments_corrected_text_trgm",
            "corrected_text",
            postgresql_using="gin",
            postgresql_ops={"corrected_text": "gin_trgm_ops"},
            postgresql_where=sql_text("corrected_text IS NOT NULL"),
        ),
        Index(
            "idx_segments_text_trgm",
            "text",
            postgresql_using="gin",
            postgresql_ops={"text": "gin_trgm_ops"},
        ),
        Index(
            "idx_transcript_segments_corrected",
            "video_id",
            "language_code",
            "has_correction",
        ),
        Index(
            "idx_transcript_segments_lookup", "video_id", "language_code", "start_time"
        ),
        Index(
            "idx_transcript_segments_time_range",
            "video_id",
            "language_code",
            "start_time",
            "end_time",
        ),
    )

    # Relationships
    transcript: Mapped[VideoTranscript] = relationship(
        "VideoTranscript", back_populates="segments"
    )
    entity_mentions: Mapped[list[EntityMention]] = relationship(
        "EntityMention",
        back_populates="segment",
        lazy="select",
        foreign_keys="EntityMention.segment_id",
    )


class VideoTag(Base):
    """Video-level tags for content analysis."""

    __tablename__ = "video_tags"

    # Composite primary key
    video_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("videos.video_id"), primary_key=True
    )
    tag: Mapped[str] = mapped_column(String(500), primary_key=True)

    # Tag metadata
    tag_order: Mapped[int | None] = mapped_column(Integer)  # Order from YouTube API

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    video: Mapped[Video] = relationship("Video", back_populates="tags")

    # Table indexes (declared so autogenerate round-trips them)
    __table_args__ = (Index("idx_video_tags_tag", "tag"),)


class VideoLocalization(Base):
    """Multi-language video content variants."""

    __tablename__ = "video_localizations"

    # Composite primary key
    video_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("videos.video_id"), primary_key=True
    )
    language_code: Mapped[str] = mapped_column(
        String(10), primary_key=True
    )  # LanguageCode enum value

    # Localized content
    localized_title: Mapped[str] = mapped_column(Text, nullable=False)
    localized_description: Mapped[str | None] = mapped_column(Text)

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    video: Mapped[Video] = relationship("Video", back_populates="localizations")


class ChannelKeyword(Base):
    """Channel keywords for topic analysis."""

    __tablename__ = "channel_keywords"

    # Composite primary key
    channel_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("channels.channel_id"), primary_key=True
    )
    keyword: Mapped[str] = mapped_column(String(100), primary_key=True)

    # Keyword metadata
    keyword_order: Mapped[int | None] = mapped_column(
        Integer
    )  # Order from channel branding

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    channel: Mapped[Channel] = relationship("Channel", back_populates="keywords")


class TopicCategory(Base):
    """YouTube topic classification system with dynamic resolution support."""

    __tablename__ = "topic_categories"

    # Primary key
    topic_id: Mapped[str] = mapped_column(String(50), primary_key=True)

    # Topic metadata
    category_name: Mapped[str] = mapped_column(String(255), nullable=False)
    parent_topic_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("topic_categories.topic_id")
    )
    topic_type: Mapped[str] = mapped_column(
        String(20), default="youtube"
    )  # youtube, custom

    # Dynamic topic resolution fields (Option 4 implementation)
    # Uniqueness comes from the partial unique index in __table_args__
    # (idx_topic_categories_wikipedia_url, WHERE wikipedia_url IS NOT NULL),
    # which is what the migrations actually build. `unique=True` here would
    # additionally declare a UNIQUE *constraint* that no migration created.
    wikipedia_url: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Full Wikipedia URL (e.g., https://en.wikipedia.org/wiki/Music)",
    )
    normalized_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Lowercase category name with no underscores for lookups",
    )
    source: Mapped[str] = mapped_column(
        String(20),
        default="seeded",
        nullable=False,
        comment="Origin of topic: 'seeded' or 'dynamic'",
    )
    last_seen_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Last time this topic was seen in API response",
    )
    occurrence_count: Mapped[int] = mapped_column(
        Integer,
        default=1,
        comment="Number of times this topic has been encountered",
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Self-referential relationship for hierarchical topics
    children: Mapped[list[TopicCategory]] = relationship(
        "TopicCategory", back_populates="parent"
    )
    parent: Mapped[TopicCategory | None] = relationship(
        "TopicCategory", back_populates="children", remote_side="TopicCategory.topic_id"
    )

    # Junction table relationships
    video_topics: Mapped[list[VideoTopic]] = relationship(
        "VideoTopic", back_populates="topic_category"
    )
    channel_topics: Mapped[list[ChannelTopic]] = relationship(
        "ChannelTopic", back_populates="topic_category"
    )
    aliases: Mapped[list[TopicAlias]] = relationship(
        "TopicAlias", back_populates="topic_category", cascade="all, delete-orphan"
    )

    # Table indexes (declared so autogenerate round-trips them)
    __table_args__ = (
        Index("idx_topic_categories_normalized_name", "normalized_name"),
        Index("idx_topic_categories_source", "source"),
        Index(
            "idx_topic_categories_wikipedia_url",
            "wikipedia_url",
            unique=True,
            postgresql_where=text("wikipedia_url IS NOT NULL"),
        ),
    )


class TopicAlias(Base):
    """Alias mappings for topic name variations (spelling, redirects, synonyms)."""

    __tablename__ = "topic_aliases"

    # Primary key - the alias itself (e.g., "humour")
    alias: Mapped[str] = mapped_column(
        String(255), primary_key=True, comment="Alias name (e.g., 'humour')"
    )

    # Foreign key to the canonical topic
    topic_id: Mapped[str] = mapped_column(
        String(50),
        ForeignKey("topic_categories.topic_id", ondelete="CASCADE"),
        nullable=False,
        comment="Reference to canonical topic",
    )

    # Alias type for categorization
    alias_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="Type: 'spelling', 'redirect', or 'synonym'",
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        comment="When this alias was created",
    )

    # Relationship back to topic
    topic_category: Mapped[TopicCategory] = relationship(
        "TopicCategory", back_populates="aliases"
    )

    # Table indexes (declared so autogenerate round-trips them)
    __table_args__ = (Index("idx_topic_aliases_topic_id", "topic_id"),)


class VideoTopic(Base):
    """Video-topic relationships for content classification."""

    __tablename__ = "video_topics"

    # Composite primary key
    video_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("videos.video_id"), primary_key=True
    )
    topic_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("topic_categories.topic_id"), primary_key=True
    )

    # Relationship metadata
    relevance_type: Mapped[str] = mapped_column(
        String(20), default="primary"
    )  # primary, relevant, suggested

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    video: Mapped[Video] = relationship("Video", back_populates="video_topics")
    topic_category: Mapped[TopicCategory] = relationship(
        "TopicCategory", back_populates="video_topics"
    )

    # Table indexes (declared so autogenerate round-trips them)
    __table_args__ = (Index("idx_video_topics_topic_id", "topic_id"),)


class ChannelTopic(Base):
    """Channel-topic relationships for channel classification."""

    __tablename__ = "channel_topics"

    # Composite primary key
    channel_id: Mapped[str] = mapped_column(
        String(24), ForeignKey("channels.channel_id"), primary_key=True
    )
    topic_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("topic_categories.topic_id"), primary_key=True
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    channel: Mapped[Channel] = relationship("Channel", back_populates="channel_topics")
    topic_category: Mapped[TopicCategory] = relationship(
        "TopicCategory", back_populates="channel_topics"
    )


class UserVideo(Base):
    """User interaction tracking with videos."""

    __tablename__ = "user_videos"

    # Composite primary key
    user_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    video_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("videos.video_id"), primary_key=True
    )

    # Interaction metadata
    watched_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    rewatch_count: Mapped[int] = mapped_column(Integer, default=0)

    # User actions
    liked: Mapped[bool] = mapped_column(Boolean, default=False)
    saved_to_playlist: Mapped[bool] = mapped_column(Boolean, default=False)

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    video: Mapped[Video] = relationship("Video", back_populates="user_videos")

    __table_args__ = (
        # The primary key is (user_id, video_id), so a lookup keyed on
        # video_id alone cannot use it — the leading column is absent from the
        # predicate. The playlist detail page batch-loads the watched flag for
        # its current page with `WHERE video_id IN (...)`, which therefore
        # seq-scanned the whole table to resolve at most 100 ids.
        #
        # Feature 060 sharpened this: it collapsed watch history to a single
        # identity, so `user_id` now has cardinality 1 and the primary key
        # discriminates nothing at all.
        Index("ix_user_videos_video_id", "video_id"),
    )


class AppIdentity(Base):
    """Singleton row holding the canonical local-user identity (Feature 060).

    Only one row ever exists (enforced by ``CHECK (id = 1)``). It records the
    resolved ``user_id`` and how it was resolved (``source``), so every writer
    and reader of user-scoped data can obtain a single, persisted identity
    instead of deriving one from ambient auth state.
    """

    __tablename__ = "app_identities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(50), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Explicit, named constraint so create_all() (test schema) and the Alembic
    # migration produce the same constraint name (uq_app_identities_user_id).
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_app_identities_user_id"),
        CheckConstraint("id = 1", name="chk_app_identities_singleton"),
    )


class Playlist(Base):
    """Enhanced playlists with language support."""

    __tablename__ = "playlists"

    # Primary key - either YouTube ID (PL prefix, 30-50 chars) or internal (int_ prefix, 36 chars)
    playlist_id: Mapped[str] = mapped_column(String(50), primary_key=True)

    # Playlist metadata
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)

    # Language and privacy (LanguageCode enum values stored as strings)
    default_language: Mapped[str | None] = mapped_column(
        String(10)
    )  # LanguageCode enum value
    privacy_status: Mapped[str] = mapped_column(
        String(20), default="private"
    )  # private, public, unlisted

    # Channel association (nullable to support system playlists)
    channel_id: Mapped[str | None] = mapped_column(
        String(24), ForeignKey("channels.channel_id"), nullable=True
    )

    # Metadata
    video_count: Mapped[int] = mapped_column(Integer, default=0)

    # Playlist creation date from YouTube API
    published_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Status tracking (similar to Video model)
    deleted_flag: Mapped[bool] = mapped_column(Boolean, default=False)

    # Set when an enrichment run first fails to find this playlist; a second
    # consecutive miss is what actually sets deleted_flag. Videos have carried
    # the identically named column since the availability_status migration;
    # playlists were left without it, which is why one bad run could hide the
    # whole library (#149).
    unavailability_first_detected: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    # Playlist type (for system playlist handling)
    playlist_type: Mapped[str] = mapped_column(
        String(20),
        default="regular",
        comment="PlaylistType enum: regular, liked, watch_later, history, favorites",
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    channel: Mapped[Channel | None] = relationship("Channel")
    memberships: Mapped[list[PlaylistMembership]] = relationship(
        "PlaylistMembership",
        back_populates="playlist",
        order_by="PlaylistMembership.position",
    )


class PlaylistMembership(Base):
    """Playlist-video relationships with position tracking."""

    __tablename__ = "playlist_memberships"

    # Composite primary key
    playlist_id: Mapped[str] = mapped_column(
        String(50),
        ForeignKey("playlists.playlist_id", ondelete="CASCADE"),
        primary_key=True,
    )
    video_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("videos.video_id", ondelete="CASCADE"), primary_key=True
    )

    # Position in playlist (critical for playlist ordering)
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    # Metadata from takeout
    added_at: Mapped[datetime.datetime | None] = mapped_column(DateTime(timezone=True))

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Relationships
    playlist: Mapped[Playlist] = relationship("Playlist", back_populates="memberships")
    video: Mapped[Video] = relationship("Video", back_populates="playlist_memberships")


class NamedEntity(Base):
    """Named entities extracted from video tags (people, places, organizations, etc.)."""

    __tablename__ = "named_entities"

    # Primary key
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Entity identification
    canonical_name: Mapped[str] = mapped_column(String(500), nullable=False)
    canonical_name_normalized: Mapped[str] = mapped_column(String(500), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_subtype: Mapped[str | None] = mapped_column(String(100), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # External references (JSONB for flexibility)
    external_ids: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    # Knowledge-base enrichment property bag (Feature 067). Keyed by property name; each
    # value is an open, heterogeneous dict from the entity-resolution pipeline (commonly
    # values / qids / literals / source, accumulated across pipeline versions). Stored and
    # mirrored verbatim — see models.entity_enrichment for why no rigid sub-schema is imposed.
    properties: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    # Exclusion patterns for entity mention detection
    exclusion_patterns: Mapped[list[Any]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), nullable=False
    )

    # Statistics
    mention_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    video_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Discovery and quality
    discovery_method: Mapped[str] = mapped_column(
        String(30), nullable=False, default="manual"
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)

    # Status and merging
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    merged_into_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("named_entities.id"), nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Manual entity image (Feature 092). Stored in dedicated columns OUTSIDE the
    # `properties` JSONB so enrichment (refetch/backfill/reground, which clears
    # `properties`) can never clobber an operator-uploaded image. `manual_image_ext`
    # NULL means no uploaded image; the file lives at data_dir/entity_images/{id}.{ext}.
    manual_image_ext: Mapped[str | None] = mapped_column(String(8), nullable=True)
    manual_image_uploaded_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    image_source_preference: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="wikidata"
    )

    # Table constraints
    __table_args__ = (
        UniqueConstraint(
            "canonical_name_normalized", "entity_type", name="uq_named_entity_canonical"
        ),
        CheckConstraint(
            "image_source_preference IN ('manual', 'wikidata')",
            name="chk_named_entity_image_source_valid",
        ),
        CheckConstraint(
            entity_type_in_clause("entity_type", include_tag_only=False),
            name="chk_entity_type_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'merged', 'deprecated')",
            name="chk_entity_status_valid",
        ),
        CheckConstraint(
            "discovery_method IN ('manual', 'spacy_ner', 'tag_bootstrap', 'llm_extraction', 'user_created')",
            name="chk_entity_discovery_method_valid",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="chk_entity_confidence_range",
        ),
        Index("idx_named_entities_normalized", "canonical_name_normalized"),
        Index("idx_named_entities_status", "status"),
        Index("idx_named_entities_type", "entity_type"),
    )

    # Relationships
    aliases: Mapped[list[EntityAlias]] = relationship(
        "EntityAlias", back_populates="entity", cascade="all, delete-orphan"
    )
    canonical_tags: Mapped[list[CanonicalTag]] = relationship(
        "CanonicalTag", back_populates="entity", foreign_keys="CanonicalTag.entity_id"
    )
    merged_into: Mapped[NamedEntity | None] = relationship(
        "NamedEntity", remote_side="NamedEntity.id"
    )
    # The database's ON DELETE CASCADE removes an entity's mentions. Without
    # passive_deletes the ORM would first set their NOT NULL entity_id to NULL,
    # so deleting an entity that has mentions would fail (Feature 121, FR-005a).
    mentions: Mapped[list[EntityMention]] = relationship(
        "EntityMention", back_populates="entity", lazy="select", passive_deletes=True
    )


class EntityAlias(Base):
    """Alternative names and variations for named entities."""

    __tablename__ = "entity_aliases"

    # Primary key
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Foreign key to parent entity
    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Alias information
    alias_name: Mapped[str] = mapped_column(String(500), nullable=False)
    alias_name_normalized: Mapped[str] = mapped_column(String(500), nullable=False)
    alias_type: Mapped[str] = mapped_column(
        String(30), nullable=False, default="name_variant"
    )

    # Matching behaviour. False (the default, and every alias historically)
    # means case-insensitive. True restricts this one alias to the exact
    # casing in alias_name — for aliases that collide with an ordinary word.
    case_sensitive: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        comment=(
            "When true, this alias matches only the exact casing stored in "
            "alias_name. Defaults to false (case-insensitive), which is the "
            "historical behaviour for every alias."
        ),
    )

    # Usage statistics
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Timestamps
    first_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Table constraints
    __table_args__ = (
        UniqueConstraint(
            "alias_name_normalized", "entity_id", name="uq_entity_alias_name"
        ),
        CheckConstraint(
            "alias_type IN ('name_variant', 'abbreviation', 'nickname', 'translated_name', 'former_name')",
            name="chk_alias_type_valid",
        ),
        Index("idx_entity_aliases_entity_id", "entity_id"),
        Index("idx_entity_aliases_normalized", "alias_name_normalized"),
        Index("idx_entity_aliases_type", "alias_type"),
    )

    # Relationships
    entity: Mapped[NamedEntity] = relationship("NamedEntity", back_populates="aliases")


class EntityAsrError(Base):
    """A confirmed ASR mis-transcription of an entity's name (Feature 110).

    The dedicated store for ``asr_error`` strings lifted out of ``entity_aliases``.
    The table *is* the type — there is no ``alias_type`` column — so a known-error
    string is structurally incapable of being filed among names. Two readers now
    consume it: the corrections-discovery flow (always), and — since Feature 111 —
    the name matcher, which folds *admissible* multi-word forms into the match
    alternation so a garble can recover a mis-transcribed mention. The
    ``usable_as_match_pattern`` flag (FR-011) is the per-form lever that excludes a
    zero-signal form (a garble that is also a common phrase, idiom, or wrong-entity
    collision) from the *matcher* while leaving it available to corrections
    discovery.

    Deliberately carries no ``occurrence_count``: on ``entity_aliases`` that column
    was a derived counter recomputed to zero for these (scan-excluded) rows, with
    no reader — so it is dropped rather than copied (Feature 110 decision). The
    preserved columns mirror the name store's so the relocation is a faithful,
    id-preserving copy.
    """

    __tablename__ = "entity_asr_errors"

    # Primary key (preserved from the source row on relocation)
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Foreign key to parent entity
    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )

    # The garbled string and its normalized form
    alias_name: Mapped[str] = mapped_column(String(500), nullable=False)
    alias_name_normalized: Mapped[str] = mapped_column(String(500), nullable=False)

    # Matching behaviour (mirrors entity_aliases; false = case-insensitive)
    case_sensitive: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    # Per-form match-pattern admissibility (FR-011). True (default) = usable as a
    # match pattern; false = a reviewer has suppressed this form from matching
    # (zero-signal garble) while it stays available to corrections discovery.
    usable_as_match_pattern: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    # Why a form is suppressed (FR-011 policy, vs the capability flag above). NULL =
    # no reason recorded; 'zero_signal' = permanent; 'mostly_false_redundant' =
    # provisional. Value-only CHECK; no cross-column invariant (see migration).
    suppression_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # Timestamps (recorded — copied verbatim on relocation)
    first_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "suppression_reason IS NULL OR suppression_reason IN "
            "('zero_signal', 'mostly_false_redundant')",
            name="chk_entity_asr_error_suppression_reason_valid",
        ),
        UniqueConstraint(
            "alias_name_normalized", "entity_id", name="uq_entity_asr_error_name"
        ),
        Index("idx_entity_asr_errors_entity_id", "entity_id"),
        Index("idx_entity_asr_errors_normalized", "alias_name_normalized"),
    )


class CanonicalTag(Base):
    """Canonical tag form with normalization and entity linking."""

    __tablename__ = "canonical_tags"

    # Primary key
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Tag forms
    canonical_form: Mapped[str] = mapped_column(String(500), nullable=False)
    normalized_form: Mapped[str] = mapped_column(
        String(500), nullable=False, unique=True
    )

    # Statistics
    alias_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    video_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Entity linking (optional)
    entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    entity_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Status and merging
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    merged_into_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("canonical_tags.id"), nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Table constraints
    __table_args__ = (
        CheckConstraint(
            entity_type_in_clause("entity_type", include_tag_only=True)
            + " OR entity_type IS NULL",
            name="chk_canonical_tag_entity_type_valid",
        ),
        CheckConstraint(
            "status IN ('active', 'merged', 'deprecated')",
            name="chk_canonical_tag_status_valid",
        ),
        CheckConstraint(
            "alias_count >= 0", name="chk_canonical_tag_alias_count_positive"
        ),
        CheckConstraint(
            "video_count >= 0", name="chk_canonical_tag_video_count_non_negative"
        ),
        CheckConstraint(
            "canonical_form != ''", name="chk_canonical_tag_canonical_form_not_empty"
        ),
        Index(
            "idx_canonical_tags_active_normalized",
            "normalized_form",
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "idx_canonical_tags_canonical_form_trgm",
            "canonical_form",
            postgresql_using="gin",
            postgresql_ops={"canonical_form": "gin_trgm_ops"},
        ),
        Index(
            "idx_canonical_tags_canonical_pattern",
            "canonical_form",
            postgresql_ops={"canonical_form": "varchar_pattern_ops"},
        ),
        Index(
            "idx_canonical_tags_entity_id",
            "entity_id",
            postgresql_where=text("entity_id IS NOT NULL"),
        ),
        Index(
            "idx_canonical_tags_normalized_form_trgm",
            "normalized_form",
            postgresql_using="gin",
            postgresql_ops={"normalized_form": "gin_trgm_ops"},
        ),
        Index("idx_canonical_tags_video_count_desc", text("video_count DESC")),
        # Redundant for uniqueness (id is the key); the target of tag_aliases'
        # (canonical_tag_id, normalized_form) foreign key, which must reference a
        # unique constraint on exactly those columns (register G1, Feature 121).
        UniqueConstraint(
            "id", "normalized_form", name="uq_canonical_tags_id_normalized_form"
        ),
    )

    # Relationships
    aliases: Mapped[list[TagAlias]] = relationship(
        "TagAlias",
        back_populates="canonical_tag",
        cascade="all, delete-orphan",
        foreign_keys="TagAlias.canonical_tag_id",
    )
    entity: Mapped[NamedEntity | None] = relationship(
        "NamedEntity", back_populates="canonical_tags", foreign_keys=[entity_id]
    )
    merged_into: Mapped[CanonicalTag | None] = relationship(
        "CanonicalTag", remote_side="CanonicalTag.id"
    )


class CandidateSuggestion(Base):
    """Proposed, not-yet-created entity queued for human review (Feature 096).

    Channel-agnostic store: ``source_channel`` discriminates how the candidate
    was discovered and ``provenance`` holds the channel-specific detail. Unique
    per ``(source_channel, wikidata_qid)`` — the upsert key for idempotent
    re-generation.
    """

    __tablename__ = "candidate_suggestions"

    # Primary key
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Discovery channel + external identity
    source_channel: Mapped[str] = mapped_column(
        String(30), nullable=False, default="relation", server_default="relation"
    )
    wikidata_qid: Mapped[str] = mapped_column(String(32), nullable=False)

    # Labels
    label: Mapped[str] = mapped_column(String(500), nullable=False)
    label_normalized: Mapped[str] = mapped_column(String(500), nullable=False)

    # Derived signals
    type_hint: Mapped[str] = mapped_column(String(50), nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    corroboration_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=sql_text("1")
    )
    dangling_edge_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    salience: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    # Per-source distinct-video counts. NULL = not measured per-source;
    # 0 = measured, found nothing. Parts may sum to more than ``salience``.
    salience_title: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salience_description: Mapped[int | None] = mapped_column(Integer, nullable=True)
    salience_transcript: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=sql_text("0")
    )
    triage: Mapped[str] = mapped_column(String(20), nullable=False)
    provenance: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )

    # Review lifecycle
    possible_duplicate_of_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="SET NULL"),
        nullable=True,
    )
    review_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_entity_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Timestamps
    last_generated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        UniqueConstraint(
            "source_channel", "wikidata_qid", name="uq_candidate_channel_qid"
        ),
        CheckConstraint(
            "source_channel IN ('relation', 'tag_seed', 'category')",
            name="chk_candidate_source_channel_valid",
        ),
        CheckConstraint(
            "triage IN ('worth_review', 'likely_eliminable', 'grounds_nowhere')",
            name="chk_candidate_triage_valid",
        ),
        CheckConstraint(
            "review_status IN ('pending', 'approved', 'rejected', 'superseded')",
            name="chk_candidate_review_status_valid",
        ),
        CheckConstraint(
            entity_type_in_clause("type_hint", include_tag_only=False),
            name="chk_candidate_type_hint_valid",
        ),
        CheckConstraint("wikidata_qid ~ '^Q[0-9]+$'", name="chk_candidate_qid_format"),
        # A pending candidate carries no verdict (prevents a producer minting an
        # already-approved row; a terminal row may legitimately have NULL
        # created_entity_id after a hard-delete SET NULL, so the guard is
        # one-directional).
        CheckConstraint(
            "review_status <> 'pending' OR "
            "(created_entity_id IS NULL AND reviewed_by IS NULL AND reviewed_at IS NULL)",
            name="chk_candidate_pending_clean",
        ),
        CheckConstraint("token_count >= 1", name="chk_candidate_token_count_positive"),
        CheckConstraint(
            "corroboration_count >= 1", name="chk_candidate_corroboration_positive"
        ),
        CheckConstraint(
            "dangling_edge_count >= 0", name="chk_candidate_dangling_non_negative"
        ),
        CheckConstraint("salience >= 0", name="chk_candidate_salience_non_negative"),
        CheckConstraint(
            "salience_title >= 0", name="chk_candidate_salience_title_non_negative"
        ),
        CheckConstraint(
            "salience_description >= 0",
            name="chk_candidate_salience_description_non_negative",
        ),
        CheckConstraint(
            "salience_transcript >= 0",
            name="chk_candidate_salience_transcript_non_negative",
        ),
        CheckConstraint("score >= 0", name="chk_candidate_score_non_negative"),
        Index(
            "idx_candidate_pending_score",
            "score",
            postgresql_where=text("review_status = 'pending'"),
        ),
        Index("idx_candidate_label_normalized", "label_normalized"),
    )


class CandidateGenerationRun(Base):
    """Durable, UI-observable state of a background candidate generation run (F097).

    Persisted so the live progress percentage is readable by any worker answering
    a status poll, a crashed/stale run is detectable, and state survives a restart.
    The partial unique index on ``source_channel WHERE status='running'`` enforces
    at most one active run per channel (FR-024) at the DB level.
    """

    __tablename__ = "candidate_generation_runs"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    source_channel: Mapped[str] = mapped_column(
        String(30), nullable=False, default="relation", server_default="relation"
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="running", server_default="running"
    )
    progress_percent: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    seeds_grounded: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    candidates_discovered: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    candidates_upserted: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    superseded: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    pending_total: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    by_triage: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    empty_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    completed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="chk_candidate_generation_run_status_valid",
        ),
        CheckConstraint(
            "progress_percent BETWEEN 0 AND 100",
            name="chk_candidate_generation_run_progress_range",
        ),
        CheckConstraint(
            "source_channel IN ('relation', 'tag_seed', 'category')",
            name="chk_candidate_generation_run_channel_valid",
        ),
        # At most one active run per channel (FR-024) — the guarded-insert guard.
        Index(
            "uq_candidate_generation_runs_active",
            "source_channel",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        # Fast lookup of a stale running row (FR-025).
        Index(
            "idx_candidate_generation_runs_status_updated",
            "status",
            "updated_at",
        ),
    )


class RelationshipCandidate(Base):
    """Undirected pair of library entities that co-occur strongly with no typed tie.

    ``entity_a_id < entity_b_id`` is enforced so an unordered pair has exactly
    one representation; ``(entity_a_id, entity_b_id)`` is the upsert key.
    ``review_status`` is deliberately a nullable varchar: its value set lives
    app-side so adding a verdict category needs no migration.
    """

    __tablename__ = "relationship_candidates"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    entity_a_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_b_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    channel: Mapped[str] = mapped_column(String(30), nullable=False)

    # Metrics (A, B, N kept so lift can be audited)
    shared_video_count: Mapped[int] = mapped_column(Integer, nullable=False)
    lift: Mapped[float | None] = mapped_column(Float, nullable=True)
    combined_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    entity_a_video_count: Mapped[int] = mapped_column(Integer, nullable=False)
    entity_b_video_count: Mapped[int] = mapped_column(Integer, nullable=False)
    channel_video_universe: Mapped[int] = mapped_column(Integer, nullable=False)
    both_typed_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    kb_corroboration_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    kb_corroboration_detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    provenance: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )

    # Versioned verdict (all NULL until a verdict exists)
    review_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    review_taxonomy_version: Mapped[str | None] = mapped_column(
        String(30), nullable=True
    )
    review_pass_logged_rejections: Mapped[bool | None] = mapped_column(
        Boolean, nullable=True
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    last_generated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("entity_a_id", "entity_b_id", name="uq_relationship_pair"),
        CheckConstraint(
            "entity_a_id <> entity_b_id", name="chk_relationship_no_self_pair"
        ),
        CheckConstraint(
            "entity_a_id < entity_b_id", name="chk_relationship_canonical_order"
        ),
        CheckConstraint("shared_video_count >= 5", name="chk_relationship_shared_min"),
        Index("idx_relationship_candidates_lift", text("lift DESC")),
        Index("idx_relationship_candidates_entity_a", "entity_a_id"),
        Index("idx_relationship_candidates_entity_b", "entity_b_id"),
    )


class PairVerdict(Base):
    """A review verdict on a pair that is not a relationship candidate (Feature 124).

    The second home of verdicts: a pair the owner judged that never met the candidate
    rule (``chk_relationship_shared_min``), so it has no candidate row to carry one. The
    verdict columns mirror ``RelationshipCandidate``'s, and ``review_status`` has no CHECK
    for the same reason. Read only through
    ``RelationshipCandidateRepository._verdicts()``, where a candidate's verdict for the
    same pair takes precedence.
    """

    __tablename__ = "pair_verdicts"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    entity_a_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_b_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    review_status: Mapped[str] = mapped_column(String(30), nullable=False)
    review_taxonomy_version: Mapped[str | None] = mapped_column(
        String(30), nullable=True
    )
    reviewed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provenance: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("entity_a_id", "entity_b_id", name="uq_pair_verdict_pair"),
        CheckConstraint(
            "entity_a_id <> entity_b_id", name="chk_pair_verdict_no_self_pair"
        ),
        CheckConstraint(
            "entity_a_id < entity_b_id", name="chk_pair_verdict_canonical_order"
        ),
        Index("idx_pair_verdicts_entity_a", "entity_a_id"),
        Index("idx_pair_verdicts_entity_b", "entity_b_id"),
    )


class RelationshipCandidateSignal(Base):
    """Per-signal evidence for a candidate pair (Option-C child, Feature 116).

    ``signal`` is a varchar (app-side ``CandidateSignal``), like the parent's
    ``channel``, so adding a signal needs no ``ALTER TYPE``. The CHECK is structural
    only; the tuned transcript support bar is a generator knob, not a schema rule.
    """

    __tablename__ = "relationship_candidate_signals"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    candidate_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("relationship_candidates.id", ondelete="CASCADE"),
        nullable=False,
    )
    signal: Mapped[str] = mapped_column(String(30), nullable=False)
    support: Mapped[int] = mapped_column(Integer, nullable=False)
    lift: Mapped[float | None] = mapped_column(Float, nullable=True)
    min_gap_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    entity_a_video_count: Mapped[int] = mapped_column(Integer, nullable=False)
    entity_b_video_count: Mapped[int] = mapped_column(Integer, nullable=False)
    signal_universe: Mapped[int] = mapped_column(Integer, nullable=False)
    both_typed_eligible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=sql_text("false")
    )
    kb_corroboration_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    kb_corroboration_detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )
    provenance: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=sql_text("'{}'::jsonb")
    )

    __table_args__ = (
        UniqueConstraint("candidate_id", "signal", name="uq_candidate_signal"),
        CheckConstraint(
            "(signal = 'title_description' AND lift IS NOT NULL AND lift >= 5 "
            "AND support >= 5) OR (signal = 'transcript' AND lift IS NULL "
            "AND support >= 1)",
            name="chk_candidate_signal_shape",
        ),
    )


class RelationshipCandidateGenerationRun(Base):
    """Provenance row for one relationship-candidate generation run.

    The partial unique index on ``channel WHERE status='running'`` allows at
    most one active run per channel at the DB level.
    """

    __tablename__ = "relationship_candidate_generation_runs"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="running", server_default="running"
    )
    channel: Mapped[str] = mapped_column(String(30), nullable=False)
    channel_video_universe: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    corpus_size: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    candidates_written: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    candidates_removed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    generator_version: Mapped[str] = mapped_column(String(50), nullable=False)

    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="chk_relationship_generation_run_status_valid",
        ),
        Index(
            "uq_relationship_generation_runs_active",
            "channel",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )


class EntityPairProximity(Base):
    """One close co-mention of two library entities within a shared transcript language.

    Instance grain: a row per ``(pair, video, segment_a, segment_b)`` whose start
    times are within the outer window. The 15/30/60s tiers are read-time predicates
    on ``gap_seconds``. Both segments share ``language_code`` (enforced by the
    computor's self-join, not by a table constraint).
    """

    __tablename__ = "entity_pair_proximity"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    entity_a_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_b_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    video_id: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("videos.video_id", ondelete="CASCADE"),
        nullable=False,
    )
    language_code: Mapped[str] = mapped_column(String(10), nullable=False)
    segment_a_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("transcript_segments.id", ondelete="CASCADE"),
        nullable=False,
    )
    segment_b_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("transcript_segments.id", ondelete="CASCADE"),
        nullable=False,
    )
    gap_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    computed_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "entity_a_id",
            "entity_b_id",
            "video_id",
            "segment_a_id",
            "segment_b_id",
            name="uq_entity_pair_proximity_instance",
        ),
        CheckConstraint(
            "entity_a_id <> entity_b_id", name="chk_entity_pair_proximity_no_self_pair"
        ),
        CheckConstraint(
            "entity_a_id < entity_b_id",
            name="chk_entity_pair_proximity_canonical_order",
        ),
        CheckConstraint(
            "gap_seconds >= 0", name="chk_entity_pair_proximity_gap_non_negative"
        ),
        Index("idx_entity_pair_proximity_pair", "entity_a_id", "entity_b_id"),
        Index("idx_entity_pair_proximity_entity_b", "entity_b_id"),
        Index("idx_entity_pair_proximity_scope", "video_id", "language_code"),
        Index("idx_entity_pair_proximity_segment_a", "segment_a_id"),
        Index("idx_entity_pair_proximity_segment_b", "segment_b_id"),
    )


class ProximityScopeState(Base):
    """Freshness state of one ``(video_id, language_code)`` proximity scope.

    Rows persist. ``revision`` is bumped by every invalidation; a scope is
    *current* when its published records were computed from its latest revision
    under the current measurement-rule version (both comparisons null-safe), and
    *stale* or *not computed* otherwise. Failure bookkeeping (``attempts``,
    ``failed_rule_version``, ``next_attempt_at``, ``last_error``) drives delayed
    retries without ever blocking a scope permanently.
    """

    __tablename__ = "proximity_scope_states"

    video_id: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    language_code: Mapped[str] = mapped_column(String(10), primary_key=True)
    revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default=sql_text("1")
    )
    computed_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    computed_rule_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    computed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    invalidated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    reason: Mapped[str | None] = mapped_column(String(30), nullable=True)
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    failed_rule_version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    next_attempt_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "revision >= 1", name="chk_proximity_scope_state_revision_positive"
        ),
        CheckConstraint(
            "computed_revision IS NULL OR computed_revision <= revision",
            name="chk_proximity_scope_state_computed_le_revision",
        ),
        CheckConstraint(
            "(computed_revision IS NULL) = (computed_rule_version IS NULL)",
            name="chk_proximity_scope_state_computed_pair",
        ),
    )


class ProximityGenerationRun(Base):
    """Provenance row for one proximity rebuild (reporting only).

    Rebuild *ownership* is a session-level advisory lock, not this row; a row left
    ``running`` by a process that died is marked ``abandoned`` by the next rebuild.
    """

    __tablename__ = "proximity_generation_runs"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="running", server_default="running"
    )
    scopes_processed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    instances_written: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    pairs_rolled_up: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=sql_text("0")
    )
    generator_version: Mapped[str] = mapped_column(String(50), nullable=False)
    started_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'incomplete', 'failed', 'abandoned')",
            name="chk_proximity_generation_run_status_valid",
        ),
        Index(
            "uq_proximity_generation_runs_active",
            "status",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )


# The key an alias carries its tag's form by (register G1). Named once: code that
# validates it or recognizes its errors refers to it here (the migration keeps a
# literal, as migrations don't import application code).
TAG_ALIAS_FORM_KEY = "fk_tag_aliases_tag_form"


class TagAlias(Base):
    """Raw tag forms mapped to their canonical representation."""

    __tablename__ = "tag_aliases"

    # Primary key
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Tag forms
    raw_form: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    normalized_form: Mapped[str] = mapped_column(String(500), nullable=False)

    # Foreign key to canonical tag
    canonical_tag_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("canonical_tags.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Metadata
    creation_method: Mapped[str] = mapped_column(
        String(30), nullable=False, default="auto_normalize"
    )
    normalization_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )

    # Usage statistics
    occurrence_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    # Timestamps
    first_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Table constraints
    __table_args__ = (
        CheckConstraint(
            "creation_method IN ('auto_normalize', 'manual_merge', 'backfill', 'api_create')",
            name="chk_tag_alias_creation_method_valid",
        ),
        CheckConstraint(
            "occurrence_count >= 1", name="chk_tag_alias_occurrence_count_positive"
        ),
        Index("idx_tag_aliases_canonical_id", "canonical_tag_id"),
        Index("idx_tag_aliases_normalized", "normalized_form"),
        Index(
            "idx_tag_aliases_raw_form_trgm",
            "raw_form",
            postgresql_using="gin",
            postgresql_ops={"raw_form": "gin_trgm_ops"},
        ),
        Index(
            "idx_tag_aliases_raw_pattern",
            "raw_form",
            postgresql_ops={"raw_form": "varchar_pattern_ops"},
        ),
        # An alias carries its tag's normalized form (register G1, Feature 121). The
        # migration adds it NOT VALID; ``tags repair-orphans`` validates it.
        ForeignKeyConstraint(
            ["canonical_tag_id", "normalized_form"],
            ["canonical_tags.id", "canonical_tags.normalized_form"],
            name=TAG_ALIAS_FORM_KEY,
            ondelete="CASCADE",
        ),
    )

    # Relationships
    canonical_tag: Mapped[CanonicalTag] = relationship(
        "CanonicalTag", back_populates="aliases", foreign_keys=[canonical_tag_id]
    )


class TagOperationLog(Base):
    """Audit log for tag normalization and management operations."""

    __tablename__ = "tag_operation_logs"

    # Primary key
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Operation details
    operation_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_canonical_ids: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    target_canonical_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )
    affected_alias_ids: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    # Context and recovery
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    performed_by: Mapped[str] = mapped_column(
        String(100), nullable=False, default="system"
    )
    performed_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    rollback_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    # Rollback tracking
    rolled_back: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rolled_back_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Table constraints
    __table_args__ = (
        CheckConstraint(
            # Built from TagOperationType rather than restated. The same list
            # lived here, in the Pydantic validator, and in the migration DDL;
            # adding a member updated one and left writes failing at the two
            # others, each from a layer far from the change.
            "operation_type IN ("
            + ", ".join(f"'{t.value}'" for t in TagOperationType)
            + ")",
            name="chk_tag_operation_type_valid",
        ),
        Index("idx_tag_operation_logs_performed_at", "performed_at"),
    )


class EntityOperationLog(Base):
    """Audit log for named-entity curation edits (name/description) — Feature 057."""

    __tablename__ = "entity_operation_logs"

    # Primary key (UUIDv7, time-ordered, application-generated)
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Edited entity (cascade delete: log rows die with their entity)
    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Operation details
    operation_type: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default=text("'update'")
    )
    rollback_data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    # Attribution
    performed_by: Mapped[str] = mapped_column(
        String(100), nullable=False, server_default=text("'system'")
    )
    performed_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Rollback tracking
    rolled_back: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rolled_back_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Table constraints and indexes
    __table_args__ = (
        CheckConstraint(
            "operation_type IN ('update', 'reground', 'refetch', 'alias_delete', "
            "'association_exclude', 'association_restore')",
            name="chk_entity_operation_type_valid",
        ),
        Index("idx_entity_operation_logs_entity_id", "entity_id"),
        Index("idx_entity_operation_logs_performed_at", "performed_at"),
    )


class TranscriptCorrection(Base):
    """Append-only audit record for transcript segment corrections (Feature 033).

    Records are never updated or deleted. Each row captures a single correction
    event including the before/after text, correction type, and version number
    within the segment's correction chain.
    """

    __tablename__ = "transcript_corrections"

    # Primary key (UUIDv7, time-ordered)
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Transcript linkage (composite FK to video_transcripts)
    video_id: Mapped[str] = mapped_column(String(20), nullable=False)
    language_code: Mapped[str] = mapped_column(String(10), nullable=False)

    # Segment linkage (optional FK to transcript_segments)
    segment_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("transcript_segments.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # Correction content
    correction_type: Mapped[str] = mapped_column(String(30), nullable=False)
    original_text: Mapped[str] = mapped_column(Text, nullable=False)
    corrected_text: Mapped[str] = mapped_column(Text, nullable=False)
    correction_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Audit metadata
    corrected_by_user_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    corrected_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)

    # Batch grouping (Feature 045 — Correction Intelligence Pipeline)
    # Groups corrections applied together in a single batch run. NULL for
    # corrections that were not part of a batch operation.
    batch_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True), nullable=True)

    # Feature 125: on a revert, the correction it undid. NULL on every other row, and
    # on the repair's record that documents a reset (stack-neutral, REPAIR_NOTE).
    reverts_correction_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), nullable=True
    )

    # Table constraints
    __table_args__ = (
        ForeignKeyConstraint(
            ["video_id", "language_code"],
            ["video_transcripts.video_id", "video_transcripts.language_code"],
            name="fk_transcript_corrections_transcript",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "version_number >= 1",
            name="chk_transcript_corrections_version_number_positive",
        ),
        Index(
            "idx_transcript_corrections_lookup",
            "video_id",
            "language_code",
            "corrected_at",
        ),
        Index("idx_transcript_corrections_segment", "segment_id", "corrected_at"),
        Index(
            "ix_transcript_corrections_batch_id",
            "batch_id",
            postgresql_where=text("batch_id IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["reverts_correction_id"],
            ["transcript_corrections.id"],
            name="fk_transcript_corrections_reverts_correction",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_transcript_corrections_reverts_correction",
            "reverts_correction_id",
            unique=True,
            postgresql_where=text("reverts_correction_id IS NOT NULL"),
        ),
        CheckConstraint(
            "(correction_type <> 'revert' AND reverts_correction_id IS NULL) OR "
            "(correction_type = 'revert' AND "
            "(reverts_correction_id IS NOT NULL OR "
            # IS NOT DISTINCT FROM: ``=`` is NULL for a NULL note, and a NULL check
            # passes, so an unlinked revert with no note would slip through.
            f"correction_note IS NOT DISTINCT FROM '{REPAIR_NOTE}'))",
            name="chk_transcript_corrections_revert_link",
            postgresql_not_valid=True,
        ),
    )

    # Relationships
    transcript: Mapped[VideoTranscript] = relationship(
        "VideoTranscript", back_populates="corrections"
    )
    segment: Mapped[TranscriptSegment | None] = relationship("TranscriptSegment")


class EntityMention(Base):
    """Entity mention records linking named entities to transcript segments.

    Tracks every occurrence of a named entity within a transcript segment,
    including the detection method and confidence score.
    """

    __tablename__ = "entity_mentions"

    # Primary key (UUIDv7, time-ordered)
    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )

    # Foreign key to named_entities
    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )

    # Foreign key to transcript_segments (nullable for manual mentions)
    segment_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("transcript_segments.id", ondelete="CASCADE"),
        nullable=True,
    )

    # Last segment of a cross-segment mention (Feature 081). NULL = the mention
    # lies entirely within segment_id.
    end_segment_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("transcript_segments.id", ondelete="CASCADE"),
        nullable=True,
    )

    # Denormalized for direct querying without segment join
    video_id: Mapped[str] = mapped_column(String(20), nullable=False)
    # nullable for manual mentions that lack a specific language context
    language_code: Mapped[str | None] = mapped_column(String(10), nullable=True)

    # Mention content
    mention_text: Mapped[str] = mapped_column(String(500), nullable=False)

    # Detection metadata
    detection_method: Mapped[str] = mapped_column(
        String(30), nullable=False, default="rule_match"
    )
    # nullable for manual mentions (no statistical confidence applies)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True, default=1.0)

    # Character-level position within segment text
    match_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    match_end: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Link to the correction that triggered this mention (if any)
    correction_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("transcript_corrections.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # The alias that produced this auto-detected mention (#298). NULL for manual
    # and user_correction mentions, fold-ambiguous spans, and un-backfilled rows.
    # ON DELETE SET NULL: an alias removed by any other path unlinks rather than
    # destroying the mention — only the recorded alias-delete flow removes them.
    alias_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("entity_aliases.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Source location where the mention was found (transcript, title, description)
    mention_source: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="transcript",
        server_default="transcript",
    )

    # Context snippet (~150 chars) around the match — populated for description mentions only
    mention_context: Mapped[str | None] = mapped_column(Text, nullable=True)

    # How the name was spoken (Feature 122, GapKind): NULL for a fluent occurrence,
    # otherwise the sorted stumble kinds the disfluency-gap match used.
    gap_kinds: Mapped[list[str] | None] = mapped_column(
        ARRAY(String(12)), nullable=True
    )

    # Timestamps
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Table constraints and indexes
    __table_args__ = (
        # Alias→mention provenance lookup (#298), matching the migration's name.
        Index("idx_entity_mentions_alias_id", "alias_id"),
        # Cross-segment span end-anchor lookup (081), matching the migration's
        # name (c081e5e9a1b2) so `alembic check` sees model and migration agree.
        Index("idx_entity_mentions_end_segment_id", "end_segment_id"),
        # Partial unique index for segment-bound (automated) mentions.
        # Replaces the former uq_entity_mention_entity_segment_position
        # unique constraint so that NULL segment_id rows (manual mentions)
        # are excluded from the uniqueness check.
        Index(
            "uq_entity_mentions_transcript",
            "entity_id",
            "segment_id",
            "match_start",
            unique=True,
            postgresql_where=text("segment_id IS NOT NULL"),
        ),
        # Partial unique index for manual mentions.
        # Prevents duplicate manual mentions for the same entity+video pair.
        Index(
            "uq_entity_mentions_manual",
            "entity_id",
            "video_id",
            "detection_method",
            unique=True,
            postgresql_where=text("detection_method = 'manual'"),
        ),
        # Partial unique index for title mentions: one per entity+video.
        Index(
            "uq_entity_mentions_title",
            "entity_id",
            "video_id",
            "mention_source",
            unique=True,
            postgresql_where=text("mention_source = 'title'"),
        ),
        # Partial unique index for description mentions: one per distinct text match.
        Index(
            "uq_entity_mentions_description",
            "entity_id",
            "video_id",
            "mention_source",
            "mention_text",
            unique=True,
            postgresql_where=text("mention_source = 'description'"),
        ),
        CheckConstraint(
            "detection_method IN ('rule_match', 'spacy_ner', 'llm_extraction', 'manual', 'user_correction', 'asr_match')",
            name="chk_entity_mention_detection_method_valid",
        ),
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="chk_entity_mention_confidence_range",
        ),
        CheckConstraint(
            "mention_source IN ('transcript', 'title', 'description', 'manual')",
            name="chk_entity_mention_source_valid",
        ),
        CheckConstraint(
            "gap_kinds IS NULL OR (cardinality(gap_kinds) >= 1 AND gap_kinds "
            "<@ ARRAY['repeat', 'filler', 'false_start']::varchar[])",
            name="chk_entity_mention_gap_kinds_valid",
        ),
        CheckConstraint(
            "gap_kinds IS NULL OR detection_method IN ('rule_match', 'asr_match')",
            name="chk_entity_mention_gap_kinds_scan_only",
        ),
        Index("ix_entity_mentions_entity_id", "entity_id"),
        Index("ix_entity_mentions_segment_id", "segment_id"),
        Index("ix_entity_mentions_video_id", "video_id"),
        Index("ix_entity_mentions_video_language", "video_id", "language_code"),
        Index("ix_entity_mentions_detection_method", "detection_method"),
        Index("ix_entity_mentions_mention_source", "mention_source"),
        # Note: correction_id index is created by index=True on the column definition
    )

    # Relationships
    entity: Mapped[NamedEntity] = relationship("NamedEntity", back_populates="mentions")
    segment: Mapped[TranscriptSegment] = relationship(
        "TranscriptSegment",
        back_populates="entity_mentions",
        foreign_keys=[segment_id],
    )
    correction: Mapped[TranscriptCorrection | None] = relationship(
        "TranscriptCorrection", foreign_keys=[correction_id]
    )


class VideoRecoverySource(Base):
    """One recovery source that contributed to a video's metadata — ADR-011.

    Append-only. A video whose title came from Takeout, description from Wayback
    and duration from Filmot has three rows here, and no pass may erase
    another's.

    Replaces the single-valued ``videos.recovery_source``, which was correct
    while there was exactly one source (ADR-007 defined ``recovered_at`` as
    "when archive recovery was last attempted") and became lossy when a second
    arrived. On 2026-08-09 a Filmot pass overwrote 92 rows' earlier attribution,
    taking the Wayback snapshot timestamp with it because that timestamp was
    encoded *inside* the source string as ``wayback:20210101080938``.

    ``videos.recovery_source`` is retained as a denormalised "most recent" for
    cheap reads, and is derived from this table rather than authoritative.
    """

    __tablename__ = "video_recovery_sources"

    video_id: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    # 'takeout' | 'wayback' | 'filmot' | 'sync'. Not an enum: a new source
    # should not require a migration, and the set is expected to grow.
    source: Mapped[str] = mapped_column(String(50), primary_key=True)

    # Source-specific identifier — e.g. a Wayback snapshot timestamp. Separate
    # from `source` precisely because packing both into one string is what
    # destroyed the timestamps this table exists to preserve.
    source_detail: Mapped[str | None] = mapped_column(String(100), nullable=True)

    recovered_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Which columns this pass actually wrote. Best-effort: a pass that does not
    # populate it degrades to "this source touched this row", which is still
    # more than the previous schema could say. Consumers must treat it as a
    # hint, never a guarantee.
    fields_written: Mapped[list[str] | None] = mapped_column(
        ARRAY(String), nullable=True
    )

    __table_args__ = (
        Index("idx_video_recovery_sources_source", "source"),
        {
            "comment": "Append-only provenance: which sources contributed to a video (ADR-011)"
        },
    )


class ChannelRecoverySource(Base):
    """One recovery source that contributed to a channel's metadata — ADR-011.

    Same shape and same rules as :class:`VideoRecoverySource`; see there for the
    reasoning. 275 channels currently exist only because a recovery pass created
    them, and that fact should survive the next pass.
    """

    __tablename__ = "channel_recovery_sources"

    channel_id: Mapped[str] = mapped_column(
        String(24),
        ForeignKey("channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    source: Mapped[str] = mapped_column(String(50), primary_key=True)
    source_detail: Mapped[str | None] = mapped_column(String(100), nullable=True)
    recovered_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    fields_written: Mapped[list[str] | None] = mapped_column(
        ARRAY(String), nullable=True
    )

    __table_args__ = (
        Index("idx_channel_recovery_sources_source", "source"),
        {
            "comment": "Append-only provenance: which sources contributed to a channel (ADR-011)"
        },
    )


class WikipediaCategory(Base):
    """A Wikipedia category (Feature 083).

    One row per distinct category; the single home for ``global_size`` (the category's
    Wikipedia-wide member count), the stable specificity measure the shared-category
    bridge ranks by. Category names arrive via DBpedia ``dct:subject``; identity is the
    exact stored name (no normalization — current data has zero case/whitespace variants).
    """

    __tablename__ = "wikipedia_categories"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    name: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    global_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    global_size_fetched_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("idx_wikipedia_categories_global_size", "global_size"),)


class EntityCategory(Base):
    """Entity-to-category assignment (Feature 083).

    The normalized many-to-many between ``named_entities`` and ``wikipedia_categories``.
    Carries the assignment's provenance (``source``, ``set_at``) but no category
    attributes. The shared-category bridge self-joins this table on ``category_id``.
    """

    __tablename__ = "entity_categories"

    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    category_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("wikipedia_categories.id", ondelete="CASCADE"),
        primary_key=True,
    )
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    set_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (Index("idx_entity_categories_category_id", "category_id"),)


class EntityVideoExclusion(Base):
    """Explicit negative association — "this video is NOT this entity" (Feature 091).

    A stored negative that the shared association definition subtracts, so an excluded
    ``(entity_id, video_id)`` pair never qualifies as associated regardless of basis
    (mention, canonical-tag, or alias-tag name match). Independent of ``entity_mentions``:
    a manual exclusion persists until the user undoes it, even if a new basis later arises.
    """

    __tablename__ = "entity_video_exclusions"

    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        primary_key=True,
    )
    video_id: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    excluded_by: Mapped[str] = mapped_column(String(100), nullable=False)
    excluded_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # The composite PK indexes ``(entity_id, video_id)``, which only serves
    # entity-leading seeks. A reverse lookup by ``video_id`` alone — the
    # video→entities panel and the ON DELETE CASCADE from ``videos`` — cannot
    # use that prefix, so it gets its own index (mirrors ``entity_categories``).
    __table_args__ = (Index("idx_entity_video_exclusions_video_id", "video_id"),)


class ChannelPrincipal(Base):
    """A person who fronts a channel — host, co-host, or recurring contributor.

    A CHANNEL-LEVEL fact only (DESIGN-CHANNEL-PRINCIPALS §6): it asserts nothing about any
    individual video. A principal is absent from a measured ~31-40% of their own channel's
    videos, so presence is established per video and NEVER inherited from this row — no
    pass may materialise per-video mentions from a principal link.

    Provenance lives in three independent slots (§5), never one ``source`` column, so an
    imported, an observed and a decided fact about the same pair coexist without one
    overwriting another's meaning:

    - imported : ``wikidata_linked_at`` (the P2397 ownership link also attests it)
    - observed : ``derived_*`` + the four evidence counts (the detector)
    - decided  : ``decided_at`` / ``decision`` / ``decided_reason`` (the human review)

    ``decision`` is the **versioned category** from the review (§9), not a boolean:
    ``cast`` | ``recurring_guest`` | ``credited_subject`` | ``stuffing`` | ``retired``. A
    row is a **live principal** when ``decision = 'cast'`` (current when ``through IS
    NULL``). Non-cast rows are kept as **tombstones**: a regeneration pass skips any pair
    with ``decided_at IS NOT NULL``, so a reviewed-and-rejected candidate is never
    re-proposed — the tag-merge tombstone lesson, applied to the review itself.

    Tenure (§8a): ``first_seen`` / ``last_seen`` are observed from the association data;
    ``through`` is the decided end of tenure (NULL = current). A former principal is a real
    ``cast`` row with ``through`` set — a current-roster view filters ``through IS NULL``,
    an all-time view ignores it.
    """

    __tablename__ = "channel_principals"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    channel_id: Mapped[str] = mapped_column(
        String(24),
        ForeignKey("channels.channel_id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )

    # --- Imported-assertion slot. Present => Wikidata (P2397) attests it. ---
    wikidata_linked_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # --- Corpus-observation slot. Present => the detector produced it. ---
    derived_generator_version: Mapped[str | None] = mapped_column(
        String(30), nullable=True
    )
    tag_credited_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text_credited_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checkable_video_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    spoken_video_count: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # --- Human-decision slot. Terminal; a regeneration pass skips any row whose
    # ``decided_at`` is set. ``decision`` is the versioned category, not a boolean. ---
    decided_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # 'cast' | 'recurring_guest' | 'credited_subject' | 'stuffing' | 'retired'.
    # Not an enum: the vocabulary may grow and should not require a migration.
    decision: Mapped[str | None] = mapped_column(String(20), nullable=True)
    decided_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- Tenure (§8a). first_seen/last_seen observed; through decided (NULL = current). ---
    first_seen: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)
    last_seen: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)
    through: Mapped[datetime.date | None] = mapped_column(Date, nullable=True)

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        # One link per (channel, person); a second attestation upgrades a slot in place.
        UniqueConstraint("channel_id", "entity_id", name="uq_channel_principals"),
        Index("idx_channel_principals_channel", "channel_id"),
        Index("idx_channel_principals_entity", "entity_id"),
        # Hot read: the current cast of a channel.
        Index(
            "idx_channel_principals_current",
            "channel_id",
            postgresql_where=text("decision = 'cast' AND through IS NULL"),
        ),
        {
            "comment": "Channel cast (DESIGN-CHANNEL-PRINCIPALS): channel-level principal "
            "links; never materialise per-video mentions from these."
        },
    )


class ChannelOwnershipAssertion(Base):
    """A user-asserted "entity E operates channel C" link — the DECIDED-space complement
    to the imported Wikidata ``youtube_channel_id`` (P2397) identifier (Feature 109).

    Closes the three gaps the import cannot: an owner with no Wikidata entry, an owner
    whose P2397 is unset, and an owner who operates more channels than Wikidata lists. It
    is NEVER written into ``named_entities.properties`` and never pushed back to Wikidata;
    the read-time UNION of imported P2397 values and these rows is the single source of
    truth for ownership (a fitness guard keeps the raw property read in exactly one place).

    **Deliberate asymmetry — no FK to ``channels`` (contrast ``ChannelPrincipal``).**
    ``ChannelPrincipal`` FKs ``channel_id`` to ``channels`` because a channel *cast* is
    only meaningful for an in-library channel. Ownership is the opposite: external and
    defunct channels are the whole point (gaps 1 and 3), so ``channel_id`` here is a raw
    YouTube id with NO foreign key, mirroring how imported P2397 values are stored (raw
    ids in a JSONB array). In-library status is resolved at READ time against ``channels``.
    Do NOT "fix" this to add an FK — it would reject exactly the external channels this
    table exists to hold.
    """

    __tablename__ = "channel_ownership_assertions"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid7
    )
    entity_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("named_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Raw YouTube channel id (UC + 22). NO FK — may be an external/defunct channel not in
    # the library (see the class docstring: the asymmetry vs channel_principals is intentional).
    channel_id: Mapped[str] = mapped_column(String(24), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    asserted_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    __table_args__ = (
        # One manual assertion per (entity, channel); a duplicate add is refused upstream.
        UniqueConstraint(
            "entity_id", "channel_id", name="uq_channel_ownership_assertions"
        ),
        # Channel-side reverse lookup (operators union); entity_id is served by the
        # unique constraint's leading column.
        Index("idx_channel_ownership_assertions_channel", "channel_id"),
        {
            "comment": "User-asserted channel ownership (Feature 109): the DECIDED-space "
            "complement to imported P2397; no FK to channels by design (external/defunct "
            "channels). Never write these into named_entities.properties."
        },
    )


# Export all models
__all__ = [
    "Base",
    "Channel",
    "VideoCategory",
    "Video",
    "UserLanguagePreference",
    "VideoTranscript",
    "TranscriptSegment",
    "VideoTag",
    "VideoLocalization",
    "ChannelKeyword",
    "TopicCategory",
    "TopicAlias",
    "VideoTopic",
    "ChannelTopic",
    "UserVideo",
    "Playlist",
    "PlaylistMembership",
    "NamedEntity",
    "EntityAlias",
    "CanonicalTag",
    "TagAlias",
    "TagOperationLog",
    "TranscriptCorrection",
    "EntityMention",
    "VideoRecoverySource",
    "ChannelRecoverySource",
    "WikipediaCategory",
    "EntityCategory",
    "EntityVideoExclusion",
    "ChannelPrincipal",
    "ChannelOwnershipAssertion",
]
