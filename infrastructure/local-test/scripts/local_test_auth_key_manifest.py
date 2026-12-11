"""Reference LOCAL-TEST HMAC key copies to their authorized service environments."""

from __future__ import annotations

AUTH_KEY_SPECS = (
    (
        "auth-v1-clients.key",
        (
            ("auth", "INTERNAL_AUTH_CLIENTS_KEY_FILE"),
            ("clients", "AUTH_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_CLIENTS_KEY_FILE"),
        ),
    ),
    (
        "auth-v1-appointments.key",
        (
            ("auth", "INTERNAL_AUTH_APPOINTMENTS_KEY_FILE"),
            ("appointments", "AUTH_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_APPOINTMENTS_KEY_FILE"),
        ),
    ),
    (
        "auth-v1-company.key",
        (("auth", "INTERNAL_AUTH_COMPANY_KEY_FILE"), ("company", "AUTH_SIGNING_KEY_FILE")),
    ),
    (
        "auth-v2-clients.key",
        (
            ("auth", "INTERNAL_AUTH_V2_CLIENTS_KEY_FILE"),
            ("clients", "AUTH_V2_SIGNING_KEY_FILE"),
            ("clients", "COMPANY_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_V2_CLIENTS_KEY_FILE"),
        ),
    ),
    (
        "auth-v2-appointments.key",
        (
            ("auth", "INTERNAL_AUTH_V2_APPOINTMENTS_KEY_FILE"),
            ("appointments", "AUTH_V2_SIGNING_KEY_FILE"),
            ("appointments", "COMPANY_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_V2_APPOINTMENTS_KEY_FILE"),
        ),
    ),
    (
        "auth-v2-interventions.key",
        (
            ("auth", "INTERNAL_AUTH_V2_INTERVENTIONS_KEY_FILE"),
            ("interventions", "AUTH_V2_SIGNING_KEY_FILE"),
            ("interventions", "COMPANY_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_V2_INTERVENTIONS_KEY_FILE"),
            ("company", "INTERNAL_AUTH_INTERVENTIONS_KEY_FILE"),
        ),
    ),
    (
        "auth-v2-inventory.key",
        (
            ("auth", "INTERNAL_AUTH_V2_INVENTORY_KEY_FILE"),
            ("inventory", "AUTH_V2_SIGNING_KEY_FILE"),
            ("inventory", "COMPANY_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_V2_INVENTORY_KEY_FILE"),
            ("company", "INTERNAL_AUTH_INVENTORY_KEY_FILE"),
        ),
    ),
    (
        "auth-v2-billing.key",
        (
            ("auth", "INTERNAL_AUTH_V2_BILLING_KEY_FILE"),
            ("billing", "AUTH_V2_SIGNING_KEY_FILE"),
            ("billing", "COMPANY_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_V2_BILLING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_BILLING_KEY_FILE"),
        ),
    ),
    (
        "auth-v2-accounting.key",
        (
            ("auth", "INTERNAL_AUTH_V2_ACCOUNTING_KEY_FILE"),
            ("accounting", "AUTH_V2_SIGNING_KEY_FILE"),
            ("accounting", "COMPANY_SIGNING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_V2_ACCOUNTING_KEY_FILE"),
            ("company", "INTERNAL_AUTH_ACCOUNTING_KEY_FILE"),
        ),
    ),
    (
        "appointments-clients-relationship.key",
        (("appointments", "CLIENTS_RELATIONSHIP_KEY_FILE"), ("clients", "APPOINTMENTS_RELATIONSHIP_KEY_FILE")),
    ),
    (
        "inventory-billing-relationship.key",
        (("inventory", "INVENTORY_TO_BILLING_SIGNING_KEY_FILE"), ("billing", "BILLING_INVENTORY_KEY_FILE")),
    ),
    (
        "billing-inventory-relationship.key",
        (("billing", "BILLING_TO_INVENTORY_SIGNING_KEY_FILE"), ("inventory", "INVENTORY_BILLING_KEY_FILE")),
    ),
)


def expected_environment_key_paths(key_root: str) -> dict[str, dict[str, str]]:
    references: dict[str, dict[str, str]] = {}
    for key_name, service_references in AUTH_KEY_SPECS:
        for service_name, environment_variable in service_references:
            references.setdefault(service_name, {})[environment_variable] = (
                f"{key_root}/{service_name}/{key_name}"
            )
    return references
