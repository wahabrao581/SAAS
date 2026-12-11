from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "auth_users" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "email" VARCHAR(255) NOT NULL UNIQUE,
    "username" VARCHAR(150) UNIQUE,
    "full_name" VARCHAR(255),
    "avatar_url" TEXT,
    "hashed_password" VARCHAR(255) NOT NULL,
    "is_active" INT NOT NULL,
    "is_verified" INT NOT NULL,
    "role" VARCHAR(50) NOT NULL,
    "allowed_models" JSON,
    "last_login_at" TIMESTAMP,
    "password_changed_at" TIMESTAMP,
    "failed_login_attempts" INT NOT NULL,
    "locked_until" TIMESTAMP,
    "deactivated_at" TIMESTAMP,
    "deleted_at" TIMESTAMP,
    "onboarding_completed" INT NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL
) /* Main SaaS user model. */;
CREATE TABLE IF NOT EXISTS "video_projects" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "name" VARCHAR(255) NOT NULL,
    "description" TEXT,
    "original_prompt" TEXT,
    "status" VARCHAR(30) NOT NULL,
    "default_model" VARCHAR(100),
    "default_settings" JSON NOT NULL,
    "final_video_url" TEXT,
    "final_video_storage_key" TEXT,
    "total_scenes" INT NOT NULL,
    "total_generated_clips" INT NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS "idx_video_proje_user_id_f93e06" ON "video_projects" ("user_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_video_proje_user_id_88a881" ON "video_projects" ("user_id", "status");
CREATE TABLE IF NOT EXISTS "video_assets" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "name" VARCHAR(255) NOT NULL,
    "asset_type" VARCHAR(30) NOT NULL,
    "mime_type" VARCHAR(100) NOT NULL,
    "file_size" BIGINT NOT NULL,
    "storage_provider" VARCHAR(30) NOT NULL,
    "storage_key" TEXT NOT NULL,
    "url" TEXT,
    "checksum" VARCHAR(128),
    "width" INT,
    "height" INT,
    "duration" REAL,
    "metadata" JSON NOT NULL,
    "is_deleted" INT NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "project_id" CHAR(36) REFERENCES "video_projects" ("id") ON DELETE SET NULL,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS "idx_video_asset_user_id_db18eb" ON "video_assets" ("user_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_video_asset_project_1bfdfc" ON "video_assets" ("project_id", "created_at");
CREATE TABLE IF NOT EXISTS "generation_jobs" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "status" VARCHAR(30) NOT NULL,
    "model_name" VARCHAR(100) NOT NULL,
    "total_clips" INT NOT NULL,
    "completed_clips" INT NOT NULL,
    "failed_clips" INT NOT NULL,
    "estimated_credits" VARCHAR(40) NOT NULL,
    "actual_credits" VARCHAR(40) NOT NULL,
    "gpu_seconds" VARCHAR(40) NOT NULL,
    "credit_reservation_id" CHAR(36),
    "idempotency_key" VARCHAR(255) NOT NULL,
    "settings" JSON NOT NULL,
    "error_message" TEXT,
    "started_at" TIMESTAMP,
    "completed_at" TIMESTAMP,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "project_id" CHAR(36) NOT NULL REFERENCES "video_projects" ("id") ON DELETE CASCADE,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_generation__user_id_a17575" UNIQUE ("user_id", "idempotency_key")
);
CREATE INDEX IF NOT EXISTS "idx_generation__user_id_3292fa" ON "generation_jobs" ("user_id", "status");
CREATE INDEX IF NOT EXISTS "idx_generation__project_40871a" ON "generation_jobs" ("project_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_generation__status_616232" ON "generation_jobs" ("status", "created_at");
CREATE TABLE IF NOT EXISTS "prompt_segments" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "sequence" INT NOT NULL,
    "prompt" TEXT NOT NULL,
    "title" VARCHAR(255),
    "is_approved" INT NOT NULL,
    "metadata" JSON NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "project_id" CHAR(36) NOT NULL REFERENCES "video_projects" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_prompt_segm_project_786de3" UNIQUE ("project_id", "sequence")
);
CREATE TABLE IF NOT EXISTS "video_clips" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "sequence" INT NOT NULL,
    "prompt" TEXT NOT NULL,
    "model_name" VARCHAR(100) NOT NULL,
    "status" VARCHAR(30) NOT NULL,
    "settings" JSON NOT NULL,
    "estimated_credits" VARCHAR(40) NOT NULL,
    "actual_credits" VARCHAR(40) NOT NULL,
    "gpu_seconds" VARCHAR(40) NOT NULL,
    "provider_name" VARCHAR(100),
    "provider_job_id" VARCHAR(255),
    "output_url" TEXT,
    "output_storage_key" TEXT,
    "output_duration" REAL,
    "output_width" INT,
    "output_height" INT,
    "progress" INT NOT NULL,
    "error_message" TEXT,
    "retry_count" INT NOT NULL,
    "started_at" TIMESTAMP,
    "completed_at" TIMESTAMP,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "job_id" CHAR(36) NOT NULL REFERENCES "generation_jobs" ("id") ON DELETE CASCADE,
    "project_id" CHAR(36) NOT NULL REFERENCES "video_projects" ("id") ON DELETE CASCADE,
    "segment_id" CHAR(36) REFERENCES "prompt_segments" ("id") ON DELETE SET NULL,
    CONSTRAINT "uid_video_clips_job_id_321afd" UNIQUE ("job_id", "sequence")
);
CREATE INDEX IF NOT EXISTS "idx_video_clips_job_id_47f1c2" ON "video_clips" ("job_id", "status");
CREATE INDEX IF NOT EXISTS "idx_video_clips_project_919c66" ON "video_clips" ("project_id", "sequence");
CREATE TABLE IF NOT EXISTS "clip_assets" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "role" VARCHAR(30) NOT NULL,
    "sequence" INT NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "asset_id" CHAR(36) NOT NULL REFERENCES "video_assets" ("id") ON DELETE CASCADE,
    "clip_id" CHAR(36) NOT NULL REFERENCES "video_clips" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_clip_assets_clip_id_e0e2b3" UNIQUE ("clip_id", "asset_id", "role")
);
CREATE TABLE IF NOT EXISTS "providers" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "name" VARCHAR(100) NOT NULL UNIQUE,
    "display_name" VARCHAR(150) NOT NULL,
    "provider_type" VARCHAR(30) NOT NULL,
    "base_url" TEXT,
    "api_key_env" VARCHAR(100),
    "is_active" INT NOT NULL,
    "settings" JSON NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL
) /* External service configuration shared by the application. */;
CREATE INDEX IF NOT EXISTS "idx_providers_provide_a5e94b" ON "providers" ("provider_type", "is_active");
CREATE TABLE IF NOT EXISTS "provider_models" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "name" VARCHAR(100) NOT NULL,
    "display_name" VARCHAR(150) NOT NULL,
    "description" TEXT,
    "capabilities" JSON NOT NULL,
    "is_active" INT NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "provider_id" CHAR(36) NOT NULL REFERENCES "providers" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_provider_mo_provide_6926da" UNIQUE ("provider_id", "name")
) /* A model exposed by a video-generation provider. */;
CREATE INDEX IF NOT EXISTS "idx_provider_mo_provide_3344bc" ON "provider_models" ("provider_id", "is_active");
CREATE TABLE IF NOT EXISTS "credit_accounts" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "balance" VARCHAR(40) NOT NULL,
    "lifetime_earned" VARCHAR(40) NOT NULL,
    "lifetime_spent" VARCHAR(40) NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS "credit_reservations" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "amount" VARCHAR(40) NOT NULL,
    "status" VARCHAR(30) NOT NULL,
    "reference_id" VARCHAR(255) NOT NULL,
    "idempotency_key" VARCHAR(255) NOT NULL,
    "expires_at" TIMESTAMP,
    "consumed_at" TIMESTAMP,
    "released_at" TIMESTAMP,
    "metadata" JSON NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE,
    CONSTRAINT "uid_credit_rese_user_id_b7327a" UNIQUE ("user_id", "idempotency_key")
);
CREATE INDEX IF NOT EXISTS "idx_credit_rese_status_a353d2" ON "credit_reservations" ("status", "expires_at");
CREATE INDEX IF NOT EXISTS "idx_credit_rese_user_id_2662b7" ON "credit_reservations" ("user_id", "created_at");
CREATE TABLE IF NOT EXISTS "credit_transactions" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "transaction_type" VARCHAR(30) NOT NULL,
    "amount" VARCHAR(40) NOT NULL,
    "balance_before" VARCHAR(40) NOT NULL,
    "balance_after" VARCHAR(40) NOT NULL,
    "description" TEXT,
    "reference_id" VARCHAR(255),
    "idempotency_key" VARCHAR(255) UNIQUE,
    "metadata" JSON NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS "idx_credit_tran_user_id_a2e1e5" ON "credit_transactions" ("user_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_credit_tran_transac_dfaa64" ON "credit_transactions" ("transaction_type", "created_at");
CREATE TABLE IF NOT EXISTS "subscription_plans" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "name" VARCHAR(100) NOT NULL UNIQUE,
    "slug" VARCHAR(100) NOT NULL UNIQUE,
    "description" TEXT,
    "price" VARCHAR(40) NOT NULL,
    "currency" VARCHAR(10) NOT NULL,
    "billing_interval" VARCHAR(30) NOT NULL,
    "credits_per_period" VARCHAR(40) NOT NULL,
    "is_active" INT NOT NULL,
    "is_public" INT NOT NULL,
    "features" JSON NOT NULL,
    "max_concurrent_jobs" INT NOT NULL,
    "max_resolution" VARCHAR(30) NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS "user_subscriptions" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "status" VARCHAR(30) NOT NULL,
    "started_at" TIMESTAMP NOT NULL,
    "current_period_start" TIMESTAMP NOT NULL,
    "current_period_end" TIMESTAMP,
    "cancel_at_period_end" INT NOT NULL,
    "canceled_at" TIMESTAMP,
    "provider" VARCHAR(50),
    "provider_subscription_id" VARCHAR(255),
    "metadata" JSON NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "plan_id" CHAR(36) NOT NULL REFERENCES "subscription_plans" ("id") ON DELETE RESTRICT,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS "idx_user_subscr_status_487e70" ON "user_subscriptions" ("status", "current_period_end");
CREATE TABLE IF NOT EXISTS "payments" (
    "id" CHAR(36) NOT NULL PRIMARY KEY,
    "payment_type" VARCHAR(30) NOT NULL,
    "status" VARCHAR(30) NOT NULL,
    "amount" VARCHAR(40) NOT NULL,
    "currency" VARCHAR(10) NOT NULL,
    "credits_purchased" VARCHAR(40) NOT NULL,
    "provider" VARCHAR(50) NOT NULL,
    "provider_payment_id" VARCHAR(255),
    "idempotency_key" VARCHAR(255) NOT NULL UNIQUE,
    "paid_at" TIMESTAMP,
    "metadata" JSON NOT NULL,
    "created_at" TIMESTAMP NOT NULL,
    "updated_at" TIMESTAMP NOT NULL,
    "subscription_id" CHAR(36) REFERENCES "user_subscriptions" ("id") ON DELETE SET NULL,
    "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE RESTRICT
);
CREATE INDEX IF NOT EXISTS "idx_payments_user_id_d6dc35" ON "payments" ("user_id", "created_at");
CREATE INDEX IF NOT EXISTS "idx_payments_status_33acf4" ON "payments" ("status", "created_at");
CREATE TABLE IF NOT EXISTS "aerich" (
    "id" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    "version" VARCHAR(255) NOT NULL,
    "app" VARCHAR(100) NOT NULL,
    "content" JSON NOT NULL
);"""


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        """


MODELS_STATE = (
    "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"
)
