from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "support_messages" (
            "id" CHAR(36) NOT NULL PRIMARY KEY,
            "message" TEXT NOT NULL,
            "admin_reply" TEXT,
            "status" VARCHAR(30) NOT NULL,
            "created_at" TIMESTAMP NOT NULL,
            "updated_at" TIMESTAMP NOT NULL,
            "user_id" CHAR(36) NOT NULL REFERENCES "auth_users" ("id") ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS "idx_support_messa_user_id_6c44be"
            ON "support_messages" ("user_id", "created_at");
        CREATE INDEX IF NOT EXISTS "idx_support_messa_status_68f0a2"
            ON "support_messages" ("status", "created_at");
    """


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "support_messages";
    """
