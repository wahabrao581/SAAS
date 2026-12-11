import argparse
import asyncio
from getpass import getpass

from db_config import connect_db, disconnect_db
from apps.auth.models import User, UserRole
from apps.auth.views import hash_password


async def create_admin(email: str, username: str, password: str) -> None:
    await connect_db()
    try:
        user = await User.get_or_none(email=email)
        if user is None:
            user = await User.create(
                email=email,
                username=username,
                hashed_password=hash_password(password),
                is_active=True,
                is_verified=True,
                role=UserRole.SUPERUSER.value,
            )
        else:
            user.username = username or user.username
            user.hashed_password = hash_password(password)
            user.is_active = True
            user.is_verified = True
            user.role = UserRole.SUPERUSER.value
            await user.save(
                update_fields=[
                    "username",
                    "hashed_password",
                    "is_active",
                    "is_verified",
                    "role",
                    "updated_at",
                ],
            )
        print(f"Administrator account ready: {user.email}")
    finally:
        await disconnect_db()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or reset a Framecraft administrator.")
    parser.add_argument("email")
    parser.add_argument("--username", default="")
    arguments = parser.parse_args()
    username = arguments.username.strip() or arguments.email.split("@", 1)[0][:150]
    password = getpass("Administrator password (12+ characters): ")
    if len(password) < 12:
        parser.error("Password must contain at least 12 characters.")
    confirmation = getpass("Confirm password: ")
    if password != confirmation:
        parser.error("Passwords do not match.")
    asyncio.run(create_admin(arguments.email, username, password))


if __name__ == "__main__":
    main()
