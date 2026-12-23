from __future__ import annotations

from typing import Any

from ansible.errors import AnsibleError
from ansible.plugins.loader import lookup_loader
from ansible.plugins.lookup import LookupBase

from plugins.lookup.access_classes import collect_classes
from utils.access.edge import edge_routes
from utils.access.routes import CLASS, vhost_plan, vhost_routes
from utils.access.variables import rendered


class LookupModule(LookupBase):
    def run(
        self,
        terms: list[Any] | None,
        variables: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> list[Any]:
        if not terms or len(terms) != 2:
            raise AnsibleError(
                "lookup('access_routes', application_id, vhost_key) expects 2 terms"
            )
        variables = variables or getattr(self._templar, "available_variables", {}) or {}
        application_id, vhost = terms
        routes = lookup_loader.get(
            "config", loader=self._loader, templar=self._templar
        ).run([application_id, "routes", {}], variables=variables)[0]
        effective = rendered(
            self._templar,
            edge_routes(variables, application_id, routes, self._templar),
        )
        vhost_key = str(vhost or "") or None
        classes = collect_classes(self, variables)
        for route in vhost_routes(effective, vhost_key):
            if route[CLASS] not in classes:
                raise AnsibleError(
                    f"access_routes: {application_id}: route {route['name']!r} names "
                    f"unknown class {route[CLASS]!r}"
                )
        return [
            vhost_plan(
                effective,
                vhost_key,
                [name for name, geo in classes.items() if geo.admits_any],
                bool(kwargs.get("redirect", False)),
            )
        ]
