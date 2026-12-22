import asyncio
import types
import unittest

from utils.cache.files import read_text

from . import PROJECT_ROOT

SCRIPT = (
    PROJECT_ROOT / "roles" / "web-app-romm" / "files" / "python" / "admin_account.py"
)
NAME = "romm-breakglass"
EMAIL = "breakglass@example.org"
SECRET = "example"


def load_module():
    module = types.ModuleType("romm_admin_account")
    exec(compile(read_text(str(SCRIPT)), str(SCRIPT), "exec"), module.__dict__)
    return module


def account(**fields):
    values = {
        "id": 1,
        "username": NAME,
        "email": EMAIL,
        "role": "admin",
        "enabled": True,
        "oidc_issuer": None,
        "oidc_sub": None,
        "hashed_password": f"hash:{SECRET}",
        **fields,
    }
    return types.SimpleNamespace(**values)


class FakeRomm:
    def __init__(self, user=None):
        self.user = user
        self.created = []
        self.updates = []

    def get_user_by_username(self, username):
        return self.user

    def add_user(self, fields):
        self.created.append(fields)

    def get_password_hash(self, password):
        return f"hash:{password}"

    def verify_password(self, password, hashed):
        return hashed == f"hash:{password}"

    async def apply_user_update(self, user_id, data, revoke_sessions_for):
        self.updates.append((user_id, data, revoke_sessions_for))


class RommAdminAccountTests(unittest.TestCase):
    def converge(self, romm):
        return asyncio.run(
            load_module().converge(
                romm,
                romm,
                lambda **fields: fields,
                "admin",
                NAME,
                EMAIL,
                SECRET,
            )
        )

    def test_the_first_start_creates_the_administrator(self):
        romm = FakeRomm()

        self.assertTrue(self.converge(romm))
        self.assertEqual(
            romm.created,
            [
                {
                    "username": NAME,
                    "hashed_password": f"hash:{SECRET}",
                    "email": EMAIL,
                    "role": "admin",
                    "enabled": True,
                }
            ],
        )

    def test_a_converged_administrator_is_unchanged(self):
        romm = FakeRomm(account())

        self.assertFalse(self.converge(romm))
        self.assertEqual((romm.created, romm.updates), ([], []))

    def test_a_drifted_account_is_repaired_and_its_sessions_end(self):
        romm = FakeRomm(
            account(role="user", enabled=False, oidc_sub="x", hashed_password="old")
        )

        self.assertTrue(self.converge(romm))
        self.assertEqual(
            romm.updates,
            [
                (
                    1,
                    {
                        "role": "admin",
                        "enabled": True,
                        "oidc_sub": None,
                        "hashed_password": f"hash:{SECRET}",
                    },
                    NAME,
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
