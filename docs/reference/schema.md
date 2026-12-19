# Database Schema

Every table in the PostgreSQL schema, generated from the SQLAlchemy models
at build time — the same metadata Alembic autogenerates migrations from, so
this page cannot drift from the shipped database.

**42 tables.** For the reasoning behind the design, see
[Data Model](../architecture/data-model.md).

## Core Content

Channels, videos, and the reference data they hang off.

### `channels`

YouTube channel model with subscription tracking.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `channel_id` | VARCHAR(24) | no |  | **PK** |
| `title` | VARCHAR(255) | no |  |  |
| `description` | TEXT | yes |  |  |
| `subscriber_count` | BIGINT | yes |  |  |
| `video_count` | INTEGER | yes |  |  |
| `default_language` | VARCHAR(10) | yes |  |  |
| `country` | VARCHAR(2) | yes |  |  |
| `thumbnail_url` | VARCHAR(500) | yes |  |  |
| `is_subscribed` | BOOLEAN | no | `False` |  |
| `availability_status` | VARCHAR(20) | no | `'available'` |  |
| `recovered_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `recovery_source` | VARCHAR(50) | yes |  |  |
| `unavailability_first_detected` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Indexes:**

- INDEX `idx_channels_availability_status` on `availability_status`
- INDEX `idx_channels_needs_enrichment` on `channel_id`

### `videos`

Enhanced video model with language support and content restrictions.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `video_id` | VARCHAR(20) | no |  | **PK** |
| `channel_id` | VARCHAR(24) | yes |  | FK → `channels.channel_id` |
| `channel_name_hint` | VARCHAR(255) | yes |  |  |
| `category_id` | VARCHAR(10) | yes |  | FK → `video_categories.category_id` |
| `title` | TEXT | no |  |  |
| `description` | TEXT | yes |  |  |
| `upload_date` | TIMESTAMP WITH TIME ZONE | no |  |  |
| `duration` | INTEGER | no |  |  |
| `made_for_kids` | BOOLEAN | no | `False` |  |
| `self_declared_made_for_kids` | BOOLEAN | no | `False` |  |
| `default_language` | VARCHAR(10) | yes |  |  |
| `default_audio_language` | VARCHAR(10) | yes |  |  |
| `available_languages` | JSONB | yes |  |  |
| `region_restriction` | JSONB | yes |  |  |
| `content_rating` | JSONB | yes |  |  |
| `like_count` | INTEGER | yes |  |  |
| `view_count` | BIGINT | yes |  |  |
| `comment_count` | INTEGER | yes |  |  |
| `availability_status` | VARCHAR(20) | no | `'available'` |  |
| `alternative_url` | VARCHAR(500) | yes |  |  |
| `recovered_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `recovery_source` | VARCHAR(50) | yes |  |  |
| `unavailability_first_detected` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Indexes:**

- INDEX `idx_videos_availability_status` on `availability_status`
- INDEX `idx_videos_category_id` on `category_id`
- INDEX `idx_videos_channel_hint` on `channel_name_hint`
- INDEX `idx_videos_channel_id` on `channel_id`
- INDEX `idx_videos_null_channel` on `video_id`

### `video_categories`

YouTube video category model.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `category_id` | VARCHAR(10) | no |  | **PK** |
| `name` | VARCHAR(100) | no |  |  |
| `assignable` | BOOLEAN | no | `True` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

### `video_localizations`

Multi-language video content variants.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `language_code` | VARCHAR(10) | no |  | **PK** |
| `localized_title` | TEXT | no |  |  |
| `localized_description` | TEXT | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `video_id`, `language_code`

## Transcripts

Transcript text, per-segment timing, and the append-only correction audit trail.

### `video_transcripts`

Multi-language video transcripts with quality indicators.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `language_code` | VARCHAR(10) | no |  | **PK** |
| `transcript_text` | TEXT | no |  |  |
| `transcript_type` | VARCHAR(20) | no |  |  |
| `download_reason` | VARCHAR(30) | no |  |  |
| `confidence_score` | FLOAT | yes |  |  |
| `is_cc` | BOOLEAN | no | `False` |  |
| `is_auto_synced` | BOOLEAN | no | `True` |  |
| `track_kind` | VARCHAR(20) | no | `'standard'` |  |
| `caption_name` | VARCHAR(255) | yes |  |  |
| `downloaded_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `raw_transcript_data` | JSONB | yes |  |  |
| `has_timestamps` | BOOLEAN | no | `True` |  |
| `segment_count` | INTEGER | yes |  |  |
| `total_duration` | FLOAT | yes |  |  |
| `source` | VARCHAR(50) | no | `'youtube_transcript_api'` |  |
| `has_corrections` | BOOLEAN | no | `false` |  |
| `last_corrected_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `correction_count` | INTEGER | no | `0` |  |

**Composite primary key:** `video_id`, `language_code`

**Indexes:**

- INDEX `ix_video_transcripts_has_timestamps_true` on `has_timestamps`
- INDEX `ix_video_transcripts_segment_count` on `segment_count`
- INDEX `ix_video_transcripts_source` on `source`
- INDEX `ix_video_transcripts_total_duration` on `total_duration`

### `transcript_segments`

Individual timed text segment from a video transcript.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | INTEGER | no |  | **PK** |
| `video_id` | VARCHAR(20) | no |  |  |
| `language_code` | VARCHAR(10) | no |  |  |
| `text` | TEXT | no |  |  |
| `corrected_text` | TEXT | yes |  |  |
| `has_correction` | BOOLEAN | no | `False` |  |
| `start_time` | FLOAT | no |  |  |
| `duration` | FLOAT | no |  |  |
| `end_time` | FLOAT | no |  |  |
| `sequence_number` | INTEGER | no |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- FOREIGN KEY `video_id`, `language_code` → `video_transcripts.video_id`, `video_transcripts.language_code`
- CHECK `chk_segment_duration_non_negative`: `duration >= 0`
- CHECK `chk_segment_sequence_non_negative`: `sequence_number >= 0`
- CHECK `chk_segment_start_time_non_negative`: `start_time >= 0`

**Indexes:**

- INDEX `idx_segments_corrected_text_trgm` on `corrected_text`
- INDEX `idx_segments_text_trgm` on `text`
- INDEX `idx_transcript_segments_corrected` on `video_id`, `language_code`, `has_correction`
- INDEX `idx_transcript_segments_lookup` on `video_id`, `language_code`, `start_time`
- INDEX `idx_transcript_segments_time_range` on `video_id`, `language_code`, `start_time`, `end_time`

### `transcript_corrections`

Append-only audit record for transcript segment corrections (Feature 033).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `video_id` | VARCHAR(20) | no |  |  |
| `language_code` | VARCHAR(10) | no |  |  |
| `segment_id` | INTEGER | yes |  | FK → `transcript_segments.id` |
| `correction_type` | VARCHAR(30) | no |  |  |
| `original_text` | TEXT | no |  |  |
| `corrected_text` | TEXT | no |  |  |
| `correction_note` | TEXT | yes |  |  |
| `corrected_by_user_id` | VARCHAR(100) | yes |  |  |
| `corrected_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `version_number` | INTEGER | no |  |  |
| `batch_id` | UUID | yes |  |  |
| `reverts_correction_id` | UUID | yes |  | FK → `transcript_corrections.id` |

**Constraints:**

- FOREIGN KEY `video_id`, `language_code` → `video_transcripts.video_id`, `video_transcripts.language_code` (`fk_transcript_corrections_transcript`)
- CHECK `chk_transcript_corrections_revert_link`: `(correction_type <> 'revert' AND reverts_correction_id IS NULL) OR (correction_type = 'revert' AND (reverts_correction_id IS NOT NULL OR correction_note IS NOT DISTINCT FROM 'history-repair (#431)'))`
- CHECK `chk_transcript_corrections_version_number_positive`: `version_number >= 1`

**Indexes:**

- INDEX `idx_transcript_corrections_lookup` on `video_id`, `language_code`, `corrected_at`
- INDEX `idx_transcript_corrections_segment` on `segment_id`, `corrected_at`
- INDEX `ix_transcript_corrections_batch_id` on `batch_id`
- UNIQUE INDEX `uq_transcript_corrections_reverts_correction` on `reverts_correction_id`

## User Data

The local user's own engagement data, keyed by the canonical identity.

### `app_identities`

Singleton row holding the canonical local-user identity (Feature 060).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | INTEGER | no |  | **PK** |
| `user_id` | VARCHAR(50) | no |  | unique |
| `source` | VARCHAR(20) | no |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- CHECK `chk_app_identities_singleton`: `id = 1`

### `user_videos`

User interaction tracking with videos.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `user_id` | VARCHAR(50) | no |  | **PK** |
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `watched_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `rewatch_count` | INTEGER | no | `0` |  |
| `liked` | BOOLEAN | no | `False` |  |
| `saved_to_playlist` | BOOLEAN | no | `False` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `user_id`, `video_id`

**Indexes:**

- INDEX `ix_user_videos_video_id` on `video_id`

### `user_language_preferences`

User language preferences for content consumption and learning.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `user_id` | VARCHAR(50) | no |  | **PK** |
| `language_code` | VARCHAR(10) | no |  | **PK** |
| `preference_type` | VARCHAR(20) | no |  |  |
| `priority` | INTEGER | no |  |  |
| `auto_download_transcripts` | BOOLEAN | no | `False` |  |
| `learning_goal` | TEXT | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `user_id`, `language_code`

## Playlists

Playlists and their membership, including Takeout-imported system playlists.

### `playlists`

Enhanced playlists with language support.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `playlist_id` | VARCHAR(50) | no |  | **PK** |
| `title` | VARCHAR(255) | no |  |  |
| `description` | TEXT | yes |  |  |
| `default_language` | VARCHAR(10) | yes |  |  |
| `privacy_status` | VARCHAR(20) | no | `'private'` |  |
| `channel_id` | VARCHAR(24) | yes |  | FK → `channels.channel_id` |
| `video_count` | INTEGER | no | `0` |  |
| `published_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `deleted_flag` | BOOLEAN | no | `False` |  |
| `unavailability_first_detected` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `playlist_type` | VARCHAR(20) | no | `'regular'` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

### `playlist_memberships`

Playlist-video relationships with position tracking.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `playlist_id` | VARCHAR(50) | no |  | **PK**, FK → `playlists.playlist_id` |
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `position` | INTEGER | no |  |  |
| `added_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `playlist_id`, `video_id`

## Topics

YouTube's topic taxonomy and its associations to videos and channels.

### `topic_categories`

YouTube topic classification system with dynamic resolution support.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `topic_id` | VARCHAR(50) | no |  | **PK** |
| `category_name` | VARCHAR(255) | no |  |  |
| `parent_topic_id` | VARCHAR(50) | yes |  | FK → `topic_categories.topic_id` |
| `topic_type` | VARCHAR(20) | no | `'youtube'` |  |
| `wikipedia_url` | VARCHAR(500) | yes |  |  |
| `normalized_name` | VARCHAR(255) | yes |  |  |
| `source` | VARCHAR(20) | no | `'seeded'` |  |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `occurrence_count` | INTEGER | no | `1` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Indexes:**

- INDEX `idx_topic_categories_normalized_name` on `normalized_name`
- INDEX `idx_topic_categories_source` on `source`
- UNIQUE INDEX `idx_topic_categories_wikipedia_url` on `wikipedia_url`

### `topic_aliases`

Alias mappings for topic name variations (spelling, redirects, synonyms).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `alias` | VARCHAR(255) | no |  | **PK** |
| `topic_id` | VARCHAR(50) | no |  | FK → `topic_categories.topic_id` |
| `alias_type` | VARCHAR(20) | no |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Indexes:**

- INDEX `idx_topic_aliases_topic_id` on `topic_id`

### `video_topics`

Video-topic relationships for content classification.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `topic_id` | VARCHAR(50) | no |  | **PK**, FK → `topic_categories.topic_id` |
| `relevance_type` | VARCHAR(20) | no | `'primary'` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `video_id`, `topic_id`

**Indexes:**

- INDEX `idx_video_topics_topic_id` on `topic_id`

### `channel_topics`

Channel-topic relationships for channel classification.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `channel_id` | VARCHAR(24) | no |  | **PK**, FK → `channels.channel_id` |
| `topic_id` | VARCHAR(50) | no |  | **PK**, FK → `topic_categories.topic_id` |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `channel_id`, `topic_id`

## Tags and Normalization

Raw tags plus the canonical-tag layer that collapses spelling variants.

### `video_tags`

Video-level tags for content analysis.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `tag` | VARCHAR(500) | no |  | **PK** |
| `tag_order` | INTEGER | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `video_id`, `tag`

**Indexes:**

- INDEX `idx_video_tags_tag` on `tag`

### `channel_keywords`

Channel keywords for topic analysis.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `channel_id` | VARCHAR(24) | no |  | **PK**, FK → `channels.channel_id` |
| `keyword` | VARCHAR(100) | no |  | **PK** |
| `keyword_order` | INTEGER | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Composite primary key:** `channel_id`, `keyword`

### `canonical_tags`

Canonical tag form with normalization and entity linking.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `canonical_form` | VARCHAR(500) | no |  |  |
| `normalized_form` | VARCHAR(500) | no |  | unique |
| `alias_count` | INTEGER | no | `1` |  |
| `video_count` | INTEGER | no | `0` |  |
| `entity_type` | VARCHAR(50) | yes |  |  |
| `entity_id` | UUID | yes |  | FK → `named_entities.id` |
| `status` | VARCHAR(20) | no | `'active'` |  |
| `merged_into_id` | UUID | yes |  | FK → `canonical_tags.id` |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `id`, `normalized_form` (`uq_canonical_tags_id_normalized_form`)
- CHECK `chk_canonical_tag_alias_count_positive`: `alias_count >= 0`
- CHECK `chk_canonical_tag_canonical_form_not_empty`: `canonical_form != ''`
- CHECK `chk_canonical_tag_entity_type_valid`: `entity_type IN ('person', 'organization', 'place', 'event', 'work', 'product', 'law', 'technical_term', 'concept', 'other', 'topic', 'descriptor') OR entity_type IS NULL`
- CHECK `chk_canonical_tag_status_valid`: `status IN ('active', 'merged', 'deprecated')`
- CHECK `chk_canonical_tag_video_count_non_negative`: `video_count >= 0`

**Indexes:**

- INDEX `idx_canonical_tags_active_normalized` on `normalized_form`
- INDEX `idx_canonical_tags_canonical_form_trgm` on `canonical_form`
- INDEX `idx_canonical_tags_canonical_pattern` on `canonical_form`
- INDEX `idx_canonical_tags_entity_id` on `entity_id`
- INDEX `idx_canonical_tags_normalized_form_trgm` on `normalized_form`
- INDEX `idx_canonical_tags_video_count_desc` on 

### `tag_aliases`

Raw tag forms mapped to their canonical representation.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `raw_form` | VARCHAR(500) | no |  | unique |
| `normalized_form` | VARCHAR(500) | no |  |  |
| `canonical_tag_id` | UUID | no |  | FK → `canonical_tags.id` |
| `creation_method` | VARCHAR(30) | no | `'auto_normalize'` |  |
| `normalization_version` | INTEGER | no | `1` |  |
| `occurrence_count` | INTEGER | no | `1` |  |
| `first_seen_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- FOREIGN KEY `canonical_tag_id`, `normalized_form` → `canonical_tags.id`, `canonical_tags.normalized_form` (`fk_tag_aliases_tag_form`)
- CHECK `chk_tag_alias_creation_method_valid`: `creation_method IN ('auto_normalize', 'manual_merge', 'backfill', 'api_create')`
- CHECK `chk_tag_alias_occurrence_count_positive`: `occurrence_count >= 1`

**Indexes:**

- INDEX `idx_tag_aliases_canonical_id` on `canonical_tag_id`
- INDEX `idx_tag_aliases_normalized` on `normalized_form`
- INDEX `idx_tag_aliases_raw_form_trgm` on `raw_form`
- INDEX `idx_tag_aliases_raw_pattern` on `raw_form`

### `tag_operation_logs`

Audit log for tag normalization and management operations.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `operation_type` | VARCHAR(30) | no |  |  |
| `source_canonical_ids` | JSONB | no | `'[]'::jsonb` |  |
| `target_canonical_id` | UUID | yes |  |  |
| `affected_alias_ids` | JSONB | no | `'[]'::jsonb` |  |
| `reason` | TEXT | yes |  |  |
| `performed_by` | VARCHAR(100) | no | `'system'` |  |
| `performed_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `rollback_data` | JSONB | no | `'{}'::jsonb` |  |
| `rolled_back` | BOOLEAN | no | `False` |  |
| `rolled_back_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |

**Constraints:**

- CHECK `chk_tag_operation_type_valid`: `operation_type IN ('merge', 'split', 'rename', 'delete', 'create', 'repair')`

**Indexes:**

- INDEX `idx_tag_operation_logs_performed_at` on `performed_at`

## Named Entities

Curated entities, their aliases, every place they are mentioned, their normalized Wikipedia categories, videos manually excluded from an entity, the seed-and-grow queue of suggested entities awaiting review, and the novel-relationship candidate queue (entity pairs that co-occur without a typed tie), the channel-cast links recording who fronts a channel, and the user-asserted channel-ownership links.

### `named_entities`

Named entities extracted from video tags (people, places, organizations, etc.).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `canonical_name` | VARCHAR(500) | no |  |  |
| `canonical_name_normalized` | VARCHAR(500) | no |  |  |
| `entity_type` | VARCHAR(50) | no |  |  |
| `entity_subtype` | VARCHAR(100) | yes |  |  |
| `description` | TEXT | yes |  |  |
| `external_ids` | JSONB | no | `'{}'::jsonb` |  |
| `properties` | JSONB | no | `'{}'::jsonb` |  |
| `exclusion_patterns` | JSONB | no | `'[]'::jsonb` |  |
| `mention_count` | INTEGER | no | `0` |  |
| `video_count` | INTEGER | no | `0` |  |
| `discovery_method` | VARCHAR(30) | no | `'manual'` |  |
| `confidence` | FLOAT | no | `1.0` |  |
| `status` | VARCHAR(20) | no | `'active'` |  |
| `merged_into_id` | UUID | yes |  | FK → `named_entities.id` |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `manual_image_ext` | VARCHAR(8) | yes |  |  |
| `manual_image_uploaded_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `image_source_preference` | VARCHAR(16) | no | `wikidata` |  |

**Constraints:**

- UNIQUE on `canonical_name_normalized`, `entity_type` (`uq_named_entity_canonical`)
- CHECK `chk_entity_confidence_range`: `confidence >= 0.0 AND confidence <= 1.0`
- CHECK `chk_entity_discovery_method_valid`: `discovery_method IN ('manual', 'spacy_ner', 'tag_bootstrap', 'llm_extraction', 'user_created')`
- CHECK `chk_entity_status_valid`: `status IN ('active', 'merged', 'deprecated')`
- CHECK `chk_entity_type_valid`: `entity_type IN ('person', 'organization', 'place', 'event', 'work', 'product', 'law', 'technical_term', 'concept', 'other')`
- CHECK `chk_named_entity_image_source_valid`: `image_source_preference IN ('manual', 'wikidata')`

**Indexes:**

- INDEX `idx_named_entities_normalized` on `canonical_name_normalized`
- INDEX `idx_named_entities_status` on `status`
- INDEX `idx_named_entities_type` on `entity_type`

### `entity_aliases`

Alternative names and variations for named entities.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_id` | UUID | no |  | FK → `named_entities.id` |
| `alias_name` | VARCHAR(500) | no |  |  |
| `alias_name_normalized` | VARCHAR(500) | no |  |  |
| `alias_type` | VARCHAR(30) | no | `'name_variant'` |  |
| `case_sensitive` | BOOLEAN | no | `false` |  |
| `occurrence_count` | INTEGER | no | `0` |  |
| `first_seen_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `alias_name_normalized`, `entity_id` (`uq_entity_alias_name`)
- CHECK `chk_alias_type_valid`: `alias_type IN ('name_variant', 'abbreviation', 'nickname', 'translated_name', 'former_name')`

**Indexes:**

- INDEX `idx_entity_aliases_entity_id` on `entity_id`
- INDEX `idx_entity_aliases_normalized` on `alias_name_normalized`
- INDEX `idx_entity_aliases_type` on `alias_type`

### `entity_asr_errors`

A confirmed ASR mis-transcription of an entity's name (Feature 110).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_id` | UUID | no |  | FK → `named_entities.id` |
| `alias_name` | VARCHAR(500) | no |  |  |
| `alias_name_normalized` | VARCHAR(500) | no |  |  |
| `case_sensitive` | BOOLEAN | no | `false` |  |
| `usable_as_match_pattern` | BOOLEAN | no | `true` |  |
| `suppression_reason` | VARCHAR(32) | yes |  |  |
| `first_seen_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `last_seen_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `alias_name_normalized`, `entity_id` (`uq_entity_asr_error_name`)
- CHECK `chk_entity_asr_error_suppression_reason_valid`: `suppression_reason IS NULL OR suppression_reason IN ('zero_signal', 'mostly_false_redundant')`

**Indexes:**

- INDEX `idx_entity_asr_errors_entity_id` on `entity_id`
- INDEX `idx_entity_asr_errors_normalized` on `alias_name_normalized`

### `entity_mentions`

Entity mention records linking named entities to transcript segments.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_id` | UUID | no |  | FK → `named_entities.id` |
| `segment_id` | INTEGER | yes |  | FK → `transcript_segments.id` |
| `end_segment_id` | INTEGER | yes |  | FK → `transcript_segments.id` |
| `video_id` | VARCHAR(20) | no |  |  |
| `language_code` | VARCHAR(10) | yes |  |  |
| `mention_text` | VARCHAR(500) | no |  |  |
| `detection_method` | VARCHAR(30) | no | `'rule_match'` |  |
| `confidence` | FLOAT | yes | `1.0` |  |
| `match_start` | INTEGER | yes |  |  |
| `match_end` | INTEGER | yes |  |  |
| `correction_id` | UUID | yes |  | FK → `transcript_corrections.id` |
| `alias_id` | UUID | yes |  | FK → `entity_aliases.id` |
| `mention_source` | VARCHAR(20) | no | `transcript` |  |
| `mention_context` | TEXT | yes |  |  |
| `gap_kinds` | VARCHAR(12)[] | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- CHECK `chk_entity_mention_confidence_range`: `confidence >= 0.0 AND confidence <= 1.0`
- CHECK `chk_entity_mention_detection_method_valid`: `detection_method IN ('rule_match', 'spacy_ner', 'llm_extraction', 'manual', 'user_correction', 'asr_match')`
- CHECK `chk_entity_mention_gap_kinds_scan_only`: `gap_kinds IS NULL OR detection_method IN ('rule_match', 'asr_match')`
- CHECK `chk_entity_mention_gap_kinds_valid`: `gap_kinds IS NULL OR (cardinality(gap_kinds) >= 1 AND gap_kinds <@ ARRAY['repeat', 'filler', 'false_start']::varchar[])`
- CHECK `chk_entity_mention_source_valid`: `mention_source IN ('transcript', 'title', 'description', 'manual')`

**Indexes:**

- INDEX `idx_entity_mentions_alias_id` on `alias_id`
- INDEX `idx_entity_mentions_end_segment_id` on `end_segment_id`
- INDEX `ix_entity_mentions_correction_id` on `correction_id`
- INDEX `ix_entity_mentions_detection_method` on `detection_method`
- INDEX `ix_entity_mentions_entity_id` on `entity_id`
- INDEX `ix_entity_mentions_mention_source` on `mention_source`
- INDEX `ix_entity_mentions_segment_id` on `segment_id`
- INDEX `ix_entity_mentions_video_id` on `video_id`
- INDEX `ix_entity_mentions_video_language` on `video_id`, `language_code`
- UNIQUE INDEX `uq_entity_mentions_description` on `entity_id`, `video_id`, `mention_source`, `mention_text`
- UNIQUE INDEX `uq_entity_mentions_manual` on `entity_id`, `video_id`, `detection_method`
- UNIQUE INDEX `uq_entity_mentions_title` on `entity_id`, `video_id`, `mention_source`
- UNIQUE INDEX `uq_entity_mentions_transcript` on `entity_id`, `segment_id`, `match_start`

### `entity_operation_logs`

Audit log for named-entity curation edits (name/description) — Feature 057.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_id` | UUID | no |  | FK → `named_entities.id` |
| `operation_type` | VARCHAR(30) | no | `'update'` |  |
| `rollback_data` | JSONB | no | `'{}'::jsonb` |  |
| `performed_by` | VARCHAR(100) | no | `'system'` |  |
| `performed_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `rolled_back` | BOOLEAN | no | `False` |  |
| `rolled_back_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |

**Constraints:**

- CHECK `chk_entity_operation_type_valid`: `operation_type IN ('update', 'reground', 'refetch', 'alias_delete', 'association_exclude', 'association_restore')`

**Indexes:**

- INDEX `idx_entity_operation_logs_entity_id` on `entity_id`
- INDEX `idx_entity_operation_logs_performed_at` on `performed_at`

### `wikipedia_categories`

A Wikipedia category (Feature 083).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `name` | VARCHAR(500) | no |  | unique |
| `global_size` | INTEGER | yes |  |  |
| `global_size_fetched_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Indexes:**

- INDEX `idx_wikipedia_categories_global_size` on `global_size`

### `entity_categories`

Entity-to-category assignment (Feature 083).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `entity_id` | UUID | no |  | **PK**, FK → `named_entities.id` |
| `category_id` | UUID | no |  | **PK**, FK → `wikipedia_categories.id` |
| `source` | VARCHAR(50) | no |  |  |
| `set_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |

**Composite primary key:** `entity_id`, `category_id`

**Indexes:**

- INDEX `idx_entity_categories_category_id` on `category_id`

### `entity_video_exclusions`

Explicit negative association — "this video is NOT this entity" (Feature 091).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `entity_id` | UUID | no |  | **PK**, FK → `named_entities.id` |
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `excluded_by` | VARCHAR(100) | no |  |  |
| `excluded_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `reason` | TEXT | yes |  |  |

**Composite primary key:** `entity_id`, `video_id`

**Indexes:**

- INDEX `idx_entity_video_exclusions_video_id` on `video_id`

### `candidate_suggestions`

Proposed, not-yet-created entity queued for human review (Feature 096).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `source_channel` | VARCHAR(30) | no | `relation` |  |
| `wikidata_qid` | VARCHAR(32) | no |  |  |
| `label` | VARCHAR(500) | no |  |  |
| `label_normalized` | VARCHAR(500) | no |  |  |
| `type_hint` | VARCHAR(50) | no |  |  |
| `token_count` | INTEGER | no |  |  |
| `corroboration_count` | INTEGER | no | `1` |  |
| `dangling_edge_count` | INTEGER | no | `0` |  |
| `salience` | INTEGER | no | `0` |  |
| `salience_title` | INTEGER | yes |  |  |
| `salience_description` | INTEGER | yes |  |  |
| `salience_transcript` | INTEGER | yes |  |  |
| `score` | FLOAT | no | `0` |  |
| `triage` | VARCHAR(20) | no |  |  |
| `provenance` | JSONB | no | `'{}'::jsonb` |  |
| `possible_duplicate_of_id` | UUID | yes |  | FK → `named_entities.id` |
| `review_status` | VARCHAR(20) | no | `pending` |  |
| `reviewed_by` | VARCHAR(255) | yes |  |  |
| `reviewed_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `created_entity_id` | UUID | yes |  | FK → `named_entities.id` |
| `last_generated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `source_channel`, `wikidata_qid` (`uq_candidate_channel_qid`)
- CHECK `chk_candidate_corroboration_positive`: `corroboration_count >= 1`
- CHECK `chk_candidate_dangling_non_negative`: `dangling_edge_count >= 0`
- CHECK `chk_candidate_pending_clean`: `review_status <> 'pending' OR (created_entity_id IS NULL AND reviewed_by IS NULL AND reviewed_at IS NULL)`
- CHECK `chk_candidate_qid_format`: `wikidata_qid ~ '^Q[0-9]+$'`
- CHECK `chk_candidate_review_status_valid`: `review_status IN ('pending', 'approved', 'rejected', 'superseded')`
- CHECK `chk_candidate_salience_description_non_negative`: `salience_description >= 0`
- CHECK `chk_candidate_salience_non_negative`: `salience >= 0`
- CHECK `chk_candidate_salience_title_non_negative`: `salience_title >= 0`
- CHECK `chk_candidate_salience_transcript_non_negative`: `salience_transcript >= 0`
- CHECK `chk_candidate_score_non_negative`: `score >= 0`
- CHECK `chk_candidate_source_channel_valid`: `source_channel IN ('relation', 'tag_seed', 'category')`
- CHECK `chk_candidate_token_count_positive`: `token_count >= 1`
- CHECK `chk_candidate_triage_valid`: `triage IN ('worth_review', 'likely_eliminable', 'grounds_nowhere')`
- CHECK `chk_candidate_type_hint_valid`: `type_hint IN ('person', 'organization', 'place', 'event', 'work', 'product', 'law', 'technical_term', 'concept', 'other')`

**Indexes:**

- INDEX `idx_candidate_label_normalized` on `label_normalized`
- INDEX `idx_candidate_pending_score` on `score`

### `candidate_generation_runs`

Durable, UI-observable state of a background candidate generation run (F097).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `source_channel` | VARCHAR(30) | no | `relation` |  |
| `status` | VARCHAR(20) | no | `running` |  |
| `progress_percent` | INTEGER | no | `0` |  |
| `seeds_grounded` | INTEGER | no | `0` |  |
| `candidates_discovered` | INTEGER | no | `0` |  |
| `candidates_upserted` | INTEGER | no | `0` |  |
| `superseded` | INTEGER | no | `0` |  |
| `pending_total` | INTEGER | no | `0` |  |
| `by_triage` | JSONB | no | `'{}'::jsonb` |  |
| `empty_reason` | TEXT | yes |  |  |
| `error` | TEXT | yes |  |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |

**Constraints:**

- CHECK `chk_candidate_generation_run_channel_valid`: `source_channel IN ('relation', 'tag_seed', 'category')`
- CHECK `chk_candidate_generation_run_progress_range`: `progress_percent BETWEEN 0 AND 100`
- CHECK `chk_candidate_generation_run_status_valid`: `status IN ('running', 'completed', 'failed')`

**Indexes:**

- INDEX `idx_candidate_generation_runs_status_updated` on `status`, `updated_at`
- UNIQUE INDEX `uq_candidate_generation_runs_active` on `source_channel`

### `relationship_candidates`

Undirected pair of library entities that co-occur strongly with no typed tie.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_a_id` | UUID | no |  | FK → `named_entities.id` |
| `entity_b_id` | UUID | no |  | FK → `named_entities.id` |
| `channel` | VARCHAR(30) | no |  |  |
| `shared_video_count` | INTEGER | no |  |  |
| `lift` | FLOAT | yes |  |  |
| `combined_score` | FLOAT | yes |  |  |
| `entity_a_video_count` | INTEGER | no |  |  |
| `entity_b_video_count` | INTEGER | no |  |  |
| `channel_video_universe` | INTEGER | no |  |  |
| `both_typed_eligible` | BOOLEAN | no | `false` |  |
| `kb_corroboration_count` | INTEGER | no | `0` |  |
| `kb_corroboration_detail` | JSONB | no | `'{}'::jsonb` |  |
| `provenance` | JSONB | no | `'{}'::jsonb` |  |
| `review_status` | VARCHAR(30) | yes |  |  |
| `review_taxonomy_version` | VARCHAR(30) | yes |  |  |
| `review_pass_logged_rejections` | BOOLEAN | yes |  |  |
| `reviewed_by` | VARCHAR(255) | yes |  |  |
| `reviewed_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `last_generated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `entity_a_id`, `entity_b_id` (`uq_relationship_pair`)
- CHECK `chk_relationship_canonical_order`: `entity_a_id < entity_b_id`
- CHECK `chk_relationship_no_self_pair`: `entity_a_id <> entity_b_id`
- CHECK `chk_relationship_shared_min`: `shared_video_count >= 5`

**Indexes:**

- INDEX `idx_relationship_candidates_entity_a` on `entity_a_id`
- INDEX `idx_relationship_candidates_entity_b` on `entity_b_id`
- INDEX `idx_relationship_candidates_lift` on 

### `relationship_candidate_signals`

Per-signal evidence for a candidate pair (Option-C child, Feature 116).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `candidate_id` | UUID | no |  | FK → `relationship_candidates.id` |
| `signal` | VARCHAR(30) | no |  |  |
| `support` | INTEGER | no |  |  |
| `lift` | FLOAT | yes |  |  |
| `min_gap_seconds` | FLOAT | yes |  |  |
| `entity_a_video_count` | INTEGER | no |  |  |
| `entity_b_video_count` | INTEGER | no |  |  |
| `signal_universe` | INTEGER | no |  |  |
| `both_typed_eligible` | BOOLEAN | no | `false` |  |
| `kb_corroboration_count` | INTEGER | no | `0` |  |
| `kb_corroboration_detail` | JSONB | no | `'{}'::jsonb` |  |
| `provenance` | JSONB | no | `'{}'::jsonb` |  |

**Constraints:**

- UNIQUE on `candidate_id`, `signal` (`uq_candidate_signal`)
- CHECK `chk_candidate_signal_shape`: `(signal = 'title_description' AND lift IS NOT NULL AND lift >= 5 AND support >= 5) OR (signal = 'transcript' AND lift IS NULL AND support >= 1)`

### `relationship_candidate_generation_runs`

Provenance row for one relationship-candidate generation run.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `status` | VARCHAR(20) | no | `running` |  |
| `channel` | VARCHAR(30) | no |  |  |
| `channel_video_universe` | INTEGER | no | `0` |  |
| `corpus_size` | INTEGER | no | `0` |  |
| `candidates_written` | INTEGER | no | `0` |  |
| `candidates_removed` | INTEGER | no | `0` |  |
| `generator_version` | VARCHAR(50) | no |  |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |

**Constraints:**

- CHECK `chk_relationship_generation_run_status_valid`: `status IN ('running', 'completed', 'failed')`

**Indexes:**

- UNIQUE INDEX `uq_relationship_generation_runs_active` on `channel`

### `pair_verdicts`

A review verdict on a pair that is not a relationship candidate (Feature 124).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_a_id` | UUID | no |  | FK → `named_entities.id` |
| `entity_b_id` | UUID | no |  | FK → `named_entities.id` |
| `review_status` | VARCHAR(30) | no |  |  |
| `review_taxonomy_version` | VARCHAR(30) | yes |  |  |
| `reviewed_by` | VARCHAR(255) | yes |  |  |
| `reviewed_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `provenance` | JSONB | no | `'{}'::jsonb` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `entity_a_id`, `entity_b_id` (`uq_pair_verdict_pair`)
- CHECK `chk_pair_verdict_canonical_order`: `entity_a_id < entity_b_id`
- CHECK `chk_pair_verdict_no_self_pair`: `entity_a_id <> entity_b_id`

**Indexes:**

- INDEX `idx_pair_verdicts_entity_a` on `entity_a_id`
- INDEX `idx_pair_verdicts_entity_b` on `entity_b_id`

### `channel_principals`

A person who fronts a channel — host, co-host, or recurring contributor.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `channel_id` | VARCHAR(24) | no |  | FK → `channels.channel_id` |
| `entity_id` | UUID | no |  | FK → `named_entities.id` |
| `wikidata_linked_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `derived_generator_version` | VARCHAR(30) | yes |  |  |
| `tag_credited_count` | INTEGER | yes |  |  |
| `text_credited_count` | INTEGER | yes |  |  |
| `checkable_video_count` | INTEGER | yes |  |  |
| `spoken_video_count` | INTEGER | yes |  |  |
| `decided_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `decision` | VARCHAR(20) | yes |  |  |
| `decided_reason` | TEXT | yes |  |  |
| `first_seen` | DATE | yes |  |  |
| `last_seen` | DATE | yes |  |  |
| `through` | DATE | yes |  |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `channel_id`, `entity_id` (`uq_channel_principals`)

**Indexes:**

- INDEX `idx_channel_principals_channel` on `channel_id`
- INDEX `idx_channel_principals_current` on `channel_id`
- INDEX `idx_channel_principals_entity` on `entity_id`

### `channel_ownership_assertions`

A user-asserted "entity E operates channel C" link — the DECIDED-space complement     to the imported Wikidata ``youtube_channel_id`` (P2397) identifier (Feature 109).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_id` | UUID | no |  | FK → `named_entities.id` |
| `channel_id` | VARCHAR(24) | no |  |  |
| `note` | TEXT | yes |  |  |
| `asserted_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `created_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `updated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `entity_id`, `channel_id` (`uq_channel_ownership_assertions`)

**Indexes:**

- INDEX `idx_channel_ownership_assertions_channel` on `channel_id`

## Transcript Proximity

Instance-level record of two entities mentioned close in time within one transcript language, a per-(video, language) freshness state that is invalidated by every mention change and recomputed automatically, and the rebuild run log. Per-pair summaries are derived on read from the records.

### `entity_pair_proximity`

One close co-mention of two library entities within a shared transcript language.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `entity_a_id` | UUID | no |  | FK → `named_entities.id` |
| `entity_b_id` | UUID | no |  | FK → `named_entities.id` |
| `video_id` | VARCHAR(20) | no |  | FK → `videos.video_id` |
| `language_code` | VARCHAR(10) | no |  |  |
| `segment_a_id` | INTEGER | no |  | FK → `transcript_segments.id` |
| `segment_b_id` | INTEGER | no |  | FK → `transcript_segments.id` |
| `gap_seconds` | FLOAT | no |  |  |
| `computed_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |

**Constraints:**

- UNIQUE on `entity_a_id`, `entity_b_id`, `video_id`, `segment_a_id`, `segment_b_id` (`uq_entity_pair_proximity_instance`)
- CHECK `chk_entity_pair_proximity_canonical_order`: `entity_a_id < entity_b_id`
- CHECK `chk_entity_pair_proximity_gap_non_negative`: `gap_seconds >= 0`
- CHECK `chk_entity_pair_proximity_no_self_pair`: `entity_a_id <> entity_b_id`

**Indexes:**

- INDEX `idx_entity_pair_proximity_entity_b` on `entity_b_id`
- INDEX `idx_entity_pair_proximity_pair` on `entity_a_id`, `entity_b_id`
- INDEX `idx_entity_pair_proximity_scope` on `video_id`, `language_code`
- INDEX `idx_entity_pair_proximity_segment_a` on `segment_a_id`
- INDEX `idx_entity_pair_proximity_segment_b` on `segment_b_id`

### `proximity_scope_states`

Freshness state of one ``(video_id, language_code)`` proximity scope.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `language_code` | VARCHAR(10) | no |  | **PK** |
| `revision` | BIGINT | no | `1` |  |
| `computed_revision` | BIGINT | yes |  |  |
| `computed_rule_version` | VARCHAR(50) | yes |  |  |
| `computed_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `invalidated_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `reason` | VARCHAR(30) | yes |  |  |
| `attempts` | INTEGER | no | `0` |  |
| `failed_rule_version` | VARCHAR(50) | yes |  |  |
| `next_attempt_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |
| `last_error` | VARCHAR(500) | yes |  |  |

**Composite primary key:** `video_id`, `language_code`

**Constraints:**

- CHECK `chk_proximity_scope_state_computed_le_revision`: `computed_revision IS NULL OR computed_revision <= revision`
- CHECK `chk_proximity_scope_state_computed_pair`: `(computed_revision IS NULL) = (computed_rule_version IS NULL)`
- CHECK `chk_proximity_scope_state_revision_positive`: `revision >= 1`

### `proximity_generation_runs`

Provenance row for one proximity rebuild (reporting only).

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `id` | UUID | no |  | **PK** |
| `status` | VARCHAR(20) | no | `running` |  |
| `scopes_processed` | INTEGER | no | `0` |  |
| `instances_written` | INTEGER | no | `0` |  |
| `pairs_rolled_up` | INTEGER | no | `0` |  |
| `generator_version` | VARCHAR(50) | no |  |  |
| `started_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `completed_at` | TIMESTAMP WITH TIME ZONE | yes |  |  |

**Constraints:**

- CHECK `chk_proximity_generation_run_status_valid`: `status IN ('running', 'completed', 'incomplete', 'failed', 'abandoned')`

**Indexes:**

- UNIQUE INDEX `uq_proximity_generation_runs_active` on `status`

## Recovery Provenance

Append-only record of which archive sources contributed metadata to a deleted video or channel, so one recovery pass cannot erase another's attribution.

### `video_recovery_sources`

One recovery source that contributed to a video's metadata — ADR-011.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `video_id` | VARCHAR(20) | no |  | **PK**, FK → `videos.video_id` |
| `source` | VARCHAR(50) | no |  | **PK** |
| `source_detail` | VARCHAR(100) | yes |  |  |
| `recovered_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `fields_written` | VARCHAR[] | yes |  |  |

**Composite primary key:** `video_id`, `source`

**Indexes:**

- INDEX `idx_video_recovery_sources_source` on `source`

### `channel_recovery_sources`

One recovery source that contributed to a channel's metadata — ADR-011.

| Column | Type | Null | Default | Notes |
|--------|------|------|---------|-------|
| `channel_id` | VARCHAR(24) | no |  | **PK**, FK → `channels.channel_id` |
| `source` | VARCHAR(50) | no |  | **PK** |
| `source_detail` | VARCHAR(100) | yes |  |  |
| `recovered_at` | TIMESTAMP WITH TIME ZONE | no | `now()` |  |
| `fields_written` | VARCHAR[] | yes |  |  |

**Composite primary key:** `channel_id`, `source`

**Indexes:**

- INDEX `idx_channel_recovery_sources_source` on `source`
