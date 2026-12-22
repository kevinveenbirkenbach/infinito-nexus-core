"""Create or align RomM's local administrator.

RomM lets anyone create the first administrator, so the account has to exist
before the web server listens, and before the account sync takes the role away
from somebody else.

Environment:
    ROMM_ADMIN_USERNAME: name of the local administrator: the platform
                         administrator while SSO is off, the break-glass account
                         while SSO is on.
    ROMM_ADMIN_EMAIL:    its address.
    ROMM_ADMIN_PASSWORD: its password.
    OIDC_ENABLED:        ``true`` while SSO is on; the break-glass account then
                         keeps no access token.

Prints ``ROMM_ADMIN=CHANGED`` or ``ROMM_ADMIN=UNCHANGED``.
"""

import asyncio
import os
import types


async def converge(app, username, email, password, keep_tokens):
    """Return whether the administrator had to be created or changed.

    Args:
        app: RomM's handlers and models, see ``main``.
        username: name of the administrator.
        email: address of the administrator.
        password: password of the administrator.
        keep_tokens: whether an unchanged administrator keeps its access tokens.
    """
    user = app.users.get_user_by_username(username)
    holder = app.users.get_user_by_email(email)
    if user is None:
        user = holder
    elif holder is not None and holder.id != user.id:
        await app.auth.apply_user_update(
            holder.id, {"email": None}, revoke_sessions_for=holder.username
        )
    if user is None:
        app.users.add_user(
            app.user_model(
                username=username,
                hashed_password=app.auth.get_password_hash(password),
                email=email,
                role=app.roles.ADMIN,
                enabled=True,
            )
        )
        return True
    wanted = {
        "username": username,
        "email": email,
        "role": app.roles.ADMIN,
        "enabled": True,
        "oidc_issuer": None,
        "oidc_sub": None,
    }
    changes = {
        field: value for field, value in wanted.items() if getattr(user, field) != value
    }
    if not app.auth.verify_password(password, user.hashed_password):
        changes["hashed_password"] = app.auth.get_password_hash(password)
    if changes:
        await app.auth.apply_user_update(
            user.id, changes, revoke_sessions_for=user.username
        )
    if keep_tokens and not changes:
        return False
    tokens = app.tokens.get_token_ids_by_users([user.id])
    for token in tokens:
        app.tokens.delete_token(token)
    return bool(changes or tokens)


def main(environ):
    """Converge the administrator and print the result.

    Args:
        environ: the process environment.
    """
    from handler.auth.base_handler import auth_handler
    from handler.database import db_client_token_handler, db_user_handler
    from models.user import Role, User

    app = types.SimpleNamespace(
        auth=auth_handler,
        users=db_user_handler,
        tokens=db_client_token_handler,
        user_model=User,
        roles=Role,
    )
    changed = asyncio.run(
        converge(
            app,
            environ["ROMM_ADMIN_USERNAME"],
            environ["ROMM_ADMIN_EMAIL"],
            environ["ROMM_ADMIN_PASSWORD"],
            keep_tokens=environ["OIDC_ENABLED"] != "true",
        )
    )
    print("ROMM_ADMIN=" + ("CHANGED" if changed else "UNCHANGED"))


if __name__ == "__main__":
    main(os.environ)
