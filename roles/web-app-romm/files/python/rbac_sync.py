"""Converge RomM's accounts on the role groups of the directory.

A member of a role group gets an account, anyone else's account is disabled.
The email address identifies a person, because RomM lets everybody choose
their own username. An account that changes loses its sessions and its access
tokens, and one whose role changes also loses the rights set for it alone.

Environment:
    RBAC_MEMBERS: JSON ``{role: [{username, email, name}]}`` of the roles
                  ``administrator``, ``editor`` and ``player``.
    ROMM_RBAC_PROTECTED: JSON list of usernames the run never changes.

Output:
    One ``CHANGED <username> <changes>`` line per changed account, else
    ``UNCHANGED``. The run fails after its work when it had to refuse a member.
"""

import asyncio
import json
import os
import types
import uuid
from collections import Counter


def plan(members):
    """Return the wanted accounts by address, and why a member gets none.

    Args:
        members: ``{role: [members]}``.
    """
    people = {}
    for role, group in members.items():
        for person in group:
            entry = people.setdefault(
                person["username"],
                {"email": (person["email"] or "").lower(), "roles": set()},
            )
            entry["roles"].add(role)
    shared = Counter(person["email"] for person in people.values())
    accounts, refused = {}, []
    for source, person in sorted(people.items()):
        email = person["email"]
        if not email:
            refused.append(f"{source} has no email address")
        elif shared[email] > 1:
            refused.append(f"{source} shares the email address with another member")
        else:
            accounts[email] = {"source": source, "roles": person["roles"]}
    return accounts, refused


def owners(stored, accounts, stem):
    """Return ``{address: RomM account}`` of every member who has one.

    Args:
        stored: the RomM accounts.
        accounts: the wanted accounts of ``plan``.
        stem: callable returning the username RomM derives for a member.
    """
    held = {user.email.lower(): user for user in stored if user.email}
    found = {email: held[email] for email in accounts if email in held}
    left = {
        user.username.lower(): user
        for user in stored
        if (user.email or "").lower() not in accounts
    }
    for email, account in accounts.items():
        if email not in found:
            renamed = left.pop(stem(account["source"], email), None)
            if renamed is not None:
                found[email] = renamed
    return found


def changes_of(app, user, email, account):
    """Return the fields of a stored account that differ from the wanted ones.

    Args:
        app: RomM's handlers and models, see ``main``.
        user: the RomM account.
        email: the address of its member, None when nobody owns it.
        account: the wanted account of that member, None when nobody owns it.
    """
    wanted = {"enabled": account is not None, "role": app.roles.USER}
    if account is not None:
        if "administrator" in account["roles"]:
            wanted["role"] = app.roles.ADMIN
        if "editor" in account["roles"]:
            wanted["permission_group_id"] = app.editor_group
        elif user.permission_group_id == app.editor_group:
            wanted["permission_group_id"] = None
    changes = {
        field: value for field, value in wanted.items() if getattr(user, field) != value
    }
    if user.has_password:
        changes["hashed_password"] = app.placeholder()
    if account is not None and (user.email or "").lower() != email:
        changes.update(email=email, oidc_issuer=None, oidc_sub=None)
    return changes


async def converge(app, accounts, protected):
    """Return one line per account that was created or changed.

    Args:
        app: RomM's handlers and models, see ``main``.
        accounts: the wanted accounts of ``plan``.
        protected: usernames the run never changes.
    """

    def stem(source, email):
        return app.sanitize(source, fallback=email.split("@")[0]).lower()

    everyone = app.users.get_users()
    protected = {name.lower() for name in protected}
    stored = [user for user in everyone if user.username.lower() not in protected]
    found = owners(stored, accounts, stem)
    address = {user.id: email for email, user in found.items()}
    lines = []
    for user in stored:
        email = address.get(user.id)
        changes = changes_of(app, user, email, accounts.get(email))
        if not changes:
            continue
        if changes.keys() & {"enabled", "role", "permission_group_id"}:
            app.permissions.replace_user_overrides(user.id, [])
        await app.auth.apply_user_update(
            user.id, changes, revoke_sessions_for=user.username
        )
        for token in app.tokens.get_token_ids_by_users([user.id]):
            app.tokens.delete_token(token)
        lines.append(f"CHANGED {user.username} {' '.join(sorted(changes))}")

    taken = protected | {user.username.lower() for user in everyone}
    for email, account in accounts.items():
        if email in found:
            continue
        base = name = stem(account["source"], email)
        number = 1
        while name in taken:
            number += 1
            name = f"{base}-{number}"
        taken.add(name)
        is_admin = "administrator" in account["roles"]
        app.users.add_user(
            app.user_model(
                username=name,
                hashed_password=app.placeholder(),
                email=email,
                role=app.roles.ADMIN if is_admin else app.roles.USER,
                enabled=True,
                permission_group_id=app.editor_group
                if "editor" in account["roles"]
                else None,
            )
        )
        lines.append(f"CHANGED {name} created")
    return lines


def main(environ):
    """Converge every account and print the result.

    Args:
        environ: the process environment.
    """
    from handler.auth.base_handler import auth_handler
    from handler.database import (
        db_client_token_handler,
        db_permission_handler,
        db_user_handler,
    )
    from models.permission import SystemGroupKey
    from models.user import Role, User
    from utils.validation import sanitize_username

    app = types.SimpleNamespace(
        auth=auth_handler,
        users=db_user_handler,
        tokens=db_client_token_handler,
        permissions=db_permission_handler,
        user_model=User,
        roles=Role,
        editor_group=db_permission_handler.get_system_group(SystemGroupKey.EDITOR).id,
        sanitize=sanitize_username,
        placeholder=lambda: str(uuid.uuid4()),
    )
    accounts, refused = plan(json.loads(environ["RBAC_MEMBERS"]))
    lines = asyncio.run(
        converge(app, accounts, json.loads(environ["ROMM_RBAC_PROTECTED"]))
    )
    print("\n".join(lines) if lines else "UNCHANGED")
    if refused:
        raise SystemExit("no RomM account: " + "; ".join(refused))


if __name__ == "__main__":
    main(os.environ)
