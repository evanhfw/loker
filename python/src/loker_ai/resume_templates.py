"""Multi-tenant resume template data layer.

Each tenant owns its own palette, typography, and copy labels so the resume
renderer never hard-codes a single brand. The default ``loker`` tenant follows
the resume.ehw.id visual language: one-column A4, warm white sheet, Electric
Indigo accents, slate ink, and system/Inter typography. Unknown tenants fall
back to the default template (never to another tenant's configuration).
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class TenantTemplate:
    tenant: str
    brand_name: str
    visual_language: str = "resume.ehw.id"
    primary: str = "#4F46E5"
    accent: str = "#0EA5E9"
    ink: str = "#0F172A"
    muted: str = "#475569"
    border: str = "#E2E8F0"
    surface: str = "#FFFFFF"
    canvas: str = "#F8FAFC"
    font_sans: str = "Inter, Helvetica Neue, Arial, sans-serif"
    font_heading: str = "Plus Jakarta Sans, Inter, Helvetica Neue, Arial, sans-serif"
    labels: dict[str, str] = field(
        default_factory=lambda: {
            "summary": "Summary",
            "experience": "Experience",
            "education": "Education",
            "project": "Projects",
            "certification": "Certifications",
            "achievement": "Achievements",
            "skill": "Skills",
            "skills": "Skills",
            "present": "Present",
        }
    )


DEFAULT_TEMPLATE = TenantTemplate(tenant="loker", brand_name="Loker")


class TenantTemplateRepository:
    """Tenant-scoped template registry (the multi-tenant data layer)."""

    def __init__(
        self,
        templates: Mapping[str, TenantTemplate] | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self._templates: dict[str, TenantTemplate] = dict(templates or {})
        self._default = self._templates.get("loker", DEFAULT_TEMPLATE)
        self._templates.setdefault("loker", self._default)
        # Optional tenant overrides come from env as JSON metadata only.
        raw = (env if env is not None else os.environ).get("RESUME_TENANT_TEMPLATES", "").strip()
        if raw:
            try:
                overrides = json.loads(raw)
            except json.JSONDecodeError:
                overrides = {}
            if isinstance(overrides, dict):
                for raw_tenant, fields in overrides.items():
                    if not isinstance(raw_tenant, str) or not isinstance(fields, dict):
                        continue
                    base = self.get(raw_tenant)
                    allowed = {
                        key: str(value)
                        for key, value in fields.items()
                        if key
                        in {
                            "brand_name",
                            "primary",
                            "accent",
                            "ink",
                            "muted",
                            "border",
                            "surface",
                            "canvas",
                            "font_sans",
                            "font_heading",
                        }
                        and isinstance(value, (str, int, float))
                    }
                    self._templates[_tenant_key(raw_tenant)] = replace(base, tenant=raw_tenant, **allowed)

    def register(self, template: TenantTemplate) -> None:
        self._templates[_tenant_key(template.tenant)] = template

    def get(self, tenant: str | None = None) -> TenantTemplate:
        if not tenant:
            return self._default
        return self._templates.get(_tenant_key(tenant), self._default)


def _tenant_key(value: str) -> str:
    return value.strip().lower()


default_template_repository = TenantTemplateRepository()
