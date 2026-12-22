"""Create or align RomM's local administrator before the web server listens.

RomM lets anyone create the first administrator, so the account has to exist
before the first request can arrive.

Environment:
    ROMM_ADMIN_USERNAME: name of the local administrator: the platform
                         administrator while SSO is off, the break-glass account
                         while SSO is on.
    ROMM_ADMIN_EMAIL:    its address.
    ROMM_ADMIN_PASSWORD: its password.

Prints ``ROMM_ADMIN=CHANGED`` or ``ROMM_ADMIN=UNCHANGED``.
"""

import asyncio
import os


async def converge(users, auth, user_model, admin_role, username, email, password):
    """Return whether the administrator had to be created or changed.

    Args:
        users: RomM's ``db_user_handler``.
        auth: RomM's ``auth_handler``.
        user_model: ``models.user.User``.
        admin_role: ``models.user.Role.ADMIN``.
        username: name of the administrator.
        email: address of the administrator.
        password: password of the administrator.
    """
    user = users.get_user_by_username(username)
    if user is None:
        users.add_user(
            user_model(
                username=username,
                hashed_password=auth.get_password_hash(password),
                email=email,
                role=admin_role,
                enabled=True,
            )
        )
        return True
    wanted = {
        "email": email,
        "role": admin_role,
        "enabled": True,
        "oidc_issuer": None,
        "oidc_sub": None,
    }
    changes = {
        field: value for field, value in wanted.items() if getattr(user, field) != value
    }
    if not auth.verify_password(password, user.hashed_password):
        changes["hashed_password"] = auth.get_password_hash(password)
    if changes:
        await auth.apply_user_update(
            user.id, changes, revoke_sessions_for=user.username
        )
    return bool(changes)


def main(environ):
    """Converge the administrator and print the result.

    Args:
        environ: the process environment.
    """
    from handler.auth import auth_handler
    from handler.database import db_user_handler
    from models.user import Role, User

    changed = asyncio.run(
        converge(
            db_user_handler,
            auth_handler,
            User,
            Role.ADMIN,
            environ["ROMM_ADMIN_USERNAME"],
            environ["ROMM_ADMIN_EMAIL"],
            environ["ROMM_ADMIN_PASSWORD"],
        )
    )
    print("ROMM_ADMIN=" + ("CHANGED" if changed else "UNCHANGED"))


if __name__ == "__main__":
    main(os.environ)
