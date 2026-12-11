import asyncio
import unittest
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from jose import jwt

from apps.auth.config import auth_settings
from apps.auth.permissions import get_current_active_user, get_current_user


class ExpiredTokenTests(unittest.TestCase):
    def test_expired_access_token_requires_login_with_unauthorized_status(self):
        token = jwt.encode(
            {
                "sub": "00000000-0000-0000-0000-000000000001",
                "type": "access",
                "exp": datetime.now(timezone.utc) - timedelta(seconds=1),
            },
            auth_settings.SECRET_KEY,
            algorithm=auth_settings.ALGORITHM,
        )
        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer",
            credentials=token,
        )

        user = asyncio.run(get_current_user(credentials))
        with self.assertRaises(HTTPException) as error:
            asyncio.run(get_current_active_user(user))

        self.assertEqual(error.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
