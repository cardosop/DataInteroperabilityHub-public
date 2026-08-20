"""Phase 313.1 — commercial-layer hooks (core-owned, paid-registered).

Core owns the call sites; the paid layer registers providers from its
``AppConfig.ready()``. Every hook has a no-op default so core-only mode is
well-defined:

- entitlement check → **fail open** (OSS deployments have no paywall);
  the paid marketplace registers ``require_entitlement`` and its
  ``PermissionDenied`` semantics propagate unchanged;
- tenant SPARQL endpoint routes → absent (semantic registers the view);
- ontology-based query expansion → no expansion (semantic registers the
  graph builder; search returns no bridges when no provider exists);
- tombstones → no-op (semantic registers the tombstone writer);
- order entitlement revocation → no-op (marketplace registers the revoker);
- order approval/rejection finalization → no-op (marketplace registers the
  finalizers; the governance cascades fire them only when an order exists);
- marketplace listing cache invalidation → no-op (marketplace registers the
  invalidator; the compliance signal delegates to it);
- sample-listing seeding → absent (marketplace registers the seeder);
- plan downgrade validation → None = valid (billing registers the validator;
  no billing limits exist in core);
- service client factories → absent (test helpers fall back to mocks).

State lives in a module-level dict so providers register without ``global``
statements; ``reset_hooks()`` exists for tests and reloads, and
``hooks_snapshot()`` snapshots/restores the full registry (core-only
simulations in tests).

Pure module — no Django imports — so standalone scripts and tests can use it.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# Tombstone reason constants — core-owned so core signal handlers reference
# them without importing the paid semantic app. semantic/tombstone.py keeps
# its own definitions for compatibility.
REASON_ASSET_RETIRED = "asset_retired"
REASON_CONTRACT_DELETED = "contract_deleted"
REASON_DATASET_ARCHIVED = "dataset_archived"
REASON_GDPR_PURGE = "gdpr_purge"

_HOOKS: dict[str, Any] = {}
_SERVICE_CLIENT_FACTORIES: dict[str, Any] = {}


def reset_hooks() -> None:
    """Clear every registration (tests, reloads). Core-only defaults restored."""
    _HOOKS.clear()
    _SERVICE_CLIENT_FACTORIES.clear()


@contextmanager
def hooks_snapshot() -> Iterator[None]:
    """Snapshot and restore the full hook registry (core-only simulations).

    Tests that simulate a core-only process (``reset_hooks()`` inside the
    block) get the exact runtime shape of a process without the paid layer,
    and the paid providers registered at ``AppConfig.ready()`` time are
    restored on exit so later tests in the same session are unaffected.
    """
    saved_hooks = dict(_HOOKS)
    saved_factories = dict(_SERVICE_CLIENT_FACTORIES)
    try:
        yield
    finally:
        _HOOKS.clear()
        _HOOKS.update(saved_hooks)
        _SERVICE_CLIENT_FACTORIES.clear()
        _SERVICE_CLIENT_FACTORIES.update(saved_factories)


# ---------------------------------------------------------------------------
# Tenant SPARQL endpoint routes (mounted by tenants/urls.py only when set)
# ---------------------------------------------------------------------------
def set_tenant_sparql_view(view_cls: Any) -> None:
    """Register the per-tenant SPARQL allowlist ViewSet (paid semantic app)."""
    _HOOKS["tenant_sparql_view"] = view_cls


def get_tenant_sparql_view() -> Any:
    """Return the registered ViewSet class, or None in core-only mode."""
    return _HOOKS.get("tenant_sparql_view")


# ---------------------------------------------------------------------------
# Cross-tenant asset entitlement enforcement
# ---------------------------------------------------------------------------
def set_entitlement_provider(provider: Callable[..., Any]) -> None:
    """Register the entitlement enforcement function (paid marketplace app)."""
    _HOOKS["entitlement_provider"] = provider


def check_entitlement(
    *, consumer_tenant_id: str, asset_id: str, provider_tenant_id: str
) -> Any:
    """Enforce marketplace entitlement for cross-tenant asset access.

    Fail-open contract: with no provider registered (OSS core-only), this
    returns None and access proceeds — the OSS build has no paywall. With a
    provider, it delegates and any exception (``PermissionDenied`` incl.
    ``ENTITLEMENT_REQUIRED``/revoked/expired codes) propagates to the caller,
    preserving the exact pre-split behaviour. The provider's return value
    passes through unchanged.
    """
    provider = _HOOKS.get("entitlement_provider")
    if provider is None:
        return None
    return provider(
        consumer_tenant_id=consumer_tenant_id,
        asset_id=asset_id,
        provider_tenant_id=provider_tenant_id,
    )


# ---------------------------------------------------------------------------
# Ontology-based search query expansion
# ---------------------------------------------------------------------------
def set_ontology_expansion_provider(provider: Callable[..., Any]) -> None:
    """Register the tenant-ontology graph builder (paid semantic app)."""
    _HOOKS["ontology_expansion_provider"] = provider


def get_ontology_expansion_provider() -> Callable[..., Any] | None:
    """Return the graph builder, or None in core-only mode (no expansion)."""
    return _HOOKS.get("ontology_expansion_provider")


# ---------------------------------------------------------------------------
# Semantic tombstone dispatch (asset retired / contract deleted / dataset
# archived / GDPR purge — fired from core signal handlers on transaction
# commit)
# ---------------------------------------------------------------------------
def set_tombstone_provider(provider: Callable[..., Any]) -> None:
    """Register the tombstone writer (paid semantic app)."""
    _HOOKS["tombstone_provider"] = provider


def dispatch_tombstone(*, resource_type: str, resource_id: Any, reason: str) -> Any:
    """Fire a tombstone event through the paid provider.

    No-op when no provider is registered (OSS core-only): the platform
    lifecycle signals still run, but no triple-store tombstone exists to
    write.
    """
    provider = _HOOKS.get("tombstone_provider")
    if provider is None:
        return None
    return provider(
        resource_type=resource_type, resource_id=resource_id, reason=reason
    )


# ---------------------------------------------------------------------------
# Order entitlement revocation (governance access-expiry cascade)
# ---------------------------------------------------------------------------
def set_order_entitlement_revoker(revoker: Callable[..., Any]) -> None:
    """Register the order-entitlement revocation function (paid marketplace)."""
    _HOOKS["order_entitlement_revoker"] = revoker


def revoke_order_entitlement(order: Any, reason: str) -> Any:
    """Revoke the marketplace entitlement tied to an order.

    No-op when no revoker is registered (OSS core-only): governance expiry
    still revokes the access request, but no marketplace entitlement exists.
    """
    revoker = _HOOKS.get("order_entitlement_revoker")
    if revoker is None:
        return None
    return revoker(order, reason=reason)


# ---------------------------------------------------------------------------
# Order approval / rejection finalization (governance cascades)
# ---------------------------------------------------------------------------
def set_order_approval_finalizer(provider: Callable[..., Any]) -> None:
    """Register the order-approval finalizer (paid marketplace app).

    The finalizer performs the REQUESTED-status check, ``order.approve()``,
    entitlement creation, and ``order.fulfill()`` — the full marketplace
    final-step cascade. Core-only mode has no provider and the cascade
    no-ops (the governance hook lookup yields no order to begin with).
    """
    _HOOKS["order_approval_finalizer"] = provider


def finalize_order_approval(*, order: Any, approved_by_user: Any) -> Any:
    """Finalize a marketplace order after a final-step governance approval."""
    provider = _HOOKS.get("order_approval_finalizer")
    if provider is None:
        return None
    return provider(order=order, approved_by_user=approved_by_user)


def set_order_rejection_finalizer(provider: Callable[..., Any]) -> None:
    """Register the order-rejection finalizer (paid marketplace app).

    The finalizer performs the REQUESTED-status check and
    ``order.reject()``. Core-only mode has no provider and the cascade
    no-ops.
    """
    _HOOKS["order_rejection_finalizer"] = provider


def finalize_order_rejection(*, order: Any, rejected_by_user: Any, reason: str) -> Any:
    """Finalize a marketplace order after a governance rejection."""
    provider = _HOOKS.get("order_rejection_finalizer")
    if provider is None:
        return None
    return provider(order=order, rejected_by_user=rejected_by_user, reason=reason)


# ---------------------------------------------------------------------------
# Marketplace listing cache invalidation (compliance signal on saves)
# ---------------------------------------------------------------------------
def set_listing_cache_invalidator(provider: Callable[..., Any]) -> None:
    """Register the listing-cache invalidator (paid marketplace app).

    The invalidator looks up every listing for an asset and busts its
    detail/list caches. Core-only mode has no provider and the call
    no-ops (no marketplace cache exists to invalidate).
    """
    _HOOKS["listing_cache_invalidator"] = provider


def invalidate_listing_caches_for_asset(asset_pk: Any) -> Any:
    """Bust marketplace listing caches for every listing of an asset."""
    provider = _HOOKS.get("listing_cache_invalidator")
    if provider is None:
        return None
    return provider(asset_pk)


# ---------------------------------------------------------------------------
# Sample-listing seeding (tenants seed-sample endpoint)
# ---------------------------------------------------------------------------
def set_sample_listing_seeder(provider: Callable[..., Any]) -> None:
    """Register the sample-listing seeder (paid marketplace app).

    The seeder idempotently creates the sample LISTING for a seeded
    sample asset and returns ``(listing, created)``. Core-only mode has
    no provider and the endpoint seeds the asset alone (``None``).
    """
    _HOOKS["sample_listing_seeder"] = provider


def seed_sample_listing(*, tenant_id: Any, asset: Any) -> Any:
    """Seed the sample listing for an asset; None in core-only mode."""
    provider = _HOOKS.get("sample_listing_seeder")
    if provider is None:
        return None
    return provider(tenant_id=tenant_id, asset=asset)


# ---------------------------------------------------------------------------
# File → asset link resolution (cross-tenant file access)
# ---------------------------------------------------------------------------
def set_file_asset_resolver(provider: Callable[..., Any]) -> None:
    """Register the file→asset link resolver (paid marketplace app).

    The resolver walks the dataset relationship to find the marketplace
    asset behind a file. Core-only mode has no provider: no marketplace
    asset links exist, and the cross-tenant probe is denied after audit.
    """
    _HOOKS["file_asset_resolver"] = provider


def get_file_asset_id(file_id: str) -> Any:
    """Resolve the marketplace asset id behind a file, or None."""
    provider = _HOOKS.get("file_asset_resolver")
    if provider is None:
        return None
    return provider(file_id)


# ---------------------------------------------------------------------------
# Payment-gateway listing (contracts ODPS endpoint)
# ---------------------------------------------------------------------------
def set_payment_gateway_lister(provider: Callable[..., Any]) -> None:
    """Register the payment-gateway lister (paid marketplace app).

    The lister returns the gateway dict configured in an ODPS contract.
    Core-only mode has no provider (no payment layer) and the endpoint
    returns an empty gateway list.
    """
    _HOOKS["payment_gateway_lister"] = provider


def list_payment_gateways_for_contract(
    *, tenant_id: Any, user_id: Any, contract_id: Any
) -> Any:
    """List payment gateways for an ODPS contract; None in core-only mode."""
    provider = _HOOKS.get("payment_gateway_lister")
    if provider is None:
        return None
    return provider(tenant_id=tenant_id, user_id=user_id, contract_id=contract_id)


# ---------------------------------------------------------------------------
# ML-model attribute enrichment (ABAC resource attributes)
# ---------------------------------------------------------------------------
def set_ml_model_attributes_provider(provider: Callable[..., Any]) -> None:
    """Register the ML-model attribute provider (paid ml app).

    The provider returns the ABAC attribute dict for an ML_MODEL
    resource (empty dict when the model does not exist). Core-only mode
    has no provider: no ML models exist and no enrichment is added.
    """
    _HOOKS["ml_model_attributes_provider"] = provider


def get_ml_model_attributes(*, resource_id: Any, tenant_id: Any) -> Any:
    """Return ML-model ABAC attributes, or None in core-only mode."""
    provider = _HOOKS.get("ml_model_attributes_provider")
    if provider is None:
        return None
    return provider(resource_id=resource_id, tenant_id=tenant_id)


# ---------------------------------------------------------------------------
# Cross-tenant entitlement verification (tuple-returning variant)
# ---------------------------------------------------------------------------
def set_cross_tenant_entitlement_checker(provider: Callable[..., Any]) -> None:
    """Register the tuple-returning entitlement checker (paid marketplace).

    The provider returns ``(has_access, error_code, entitlement)``.
    Core-only mode FAILS CLOSED: ``(False, "ENTITLEMENT_REQUIRED", None)``
    — without the marketplace there are no cross-tenant entitlements,
    and unverifiable cross-tenant access must be denied.
    """
    _HOOKS["cross_tenant_entitlement_checker"] = provider


def check_cross_tenant_entitlement(
    *, consumer_tenant_id: Any, asset_id: Any, provider_tenant_id: Any
) -> tuple[bool, str | None, Any]:
    """Verify cross-tenant access; fail-closed in core-only mode."""
    provider = _HOOKS.get("cross_tenant_entitlement_checker")
    if provider is None:
        return False, "ENTITLEMENT_REQUIRED", None
    return provider(
        consumer_tenant_id=consumer_tenant_id,
        asset_id=asset_id,
        provider_tenant_id=provider_tenant_id,
    )


def get_entitlement_provider() -> Callable[..., Any] | None:
    """Return the registered entitlement enforcement provider, or None.

    Call sites that must FAIL CLOSED when the marketplace is absent
    (instead of the fail-open ``check_entitlement`` default) use this
    to distinguish "no paid layer" from "no paywall".
    """
    return _HOOKS.get("entitlement_provider")


# ---------------------------------------------------------------------------
# Billing onboarding signal (tenants onboarding completion)
# ---------------------------------------------------------------------------
def set_active_billing_setup_checker(provider: Callable[..., Any]) -> None:
    """Register the billing-setup checker (paid billing app).

    The provider returns True when a Subscription exists in an active
    billing state. Core-only mode has no billing layer, so the signal
    is vacuously satisfied (True) — onboarding must not deadlock on a
    capability that cannot exist.
    """
    _HOOKS["active_billing_setup_checker"] = provider


def has_active_billing_setup(tenant: Any) -> bool:
    """True when billing setup exists, or when no billing layer exists."""
    provider = _HOOKS.get("active_billing_setup_checker")
    if provider is None:
        return True
    return bool(provider(tenant))


# ---------------------------------------------------------------------------
# Stripe customer resolution (tax-id submission)
# ---------------------------------------------------------------------------
def set_stripe_customer_resolver(provider: Callable[..., Any]) -> None:
    """Register the stripe-customer-id resolver (paid billing app).

    The resolver walks the Subscription→Tenant chain. Core-only mode
    has no provider: None (the caller surfaces the structured
    "bootstrap not complete" error — Stripe never runs in core).
    """
    _HOOKS["stripe_customer_resolver"] = provider


def get_stripe_customer_id(tenant: Any) -> Any:
    """Resolve the Stripe customer id for a tenant, or None."""
    provider = _HOOKS.get("stripe_customer_resolver")
    if provider is None:
        return None
    return provider(tenant)


# ---------------------------------------------------------------------------
# Admin billing summary (platform admin dashboard)
# ---------------------------------------------------------------------------
def set_admin_billing_summary_provider(provider: Callable[..., Any]) -> None:
    """Register the admin billing-summary aggregator (paid billing app).

    The provider returns the subscription-counts + plan-distribution
    payload. Core-only mode returns the zeroed structure (no billing
    tables exist to aggregate).
    """
    _HOOKS["admin_billing_summary_provider"] = provider


def get_admin_billing_summary() -> dict[str, Any]:
    """Return the admin billing-summary payload (zeroed in core-only)."""
    provider = _HOOKS.get("admin_billing_summary_provider")
    if provider is None:
        return {
            "active": 0,
            "past_due": 0,
            "canceled": 0,
            "trial": 0,
            "incomplete": 0,
            "unpaid": 0,
            "plan_distribution": {"by_tier": {}, "total_active": 0},
        }
    return provider()


# ---------------------------------------------------------------------------
# Order ownership check (audit involvement resolvers)
# ---------------------------------------------------------------------------
def set_order_owner_checker(provider: Callable[..., Any]) -> None:
    """Register the order-ownership checker (paid marketplace app).

    Core-only mode has no provider: no orders exist, so nobody owns one
    (False).
    """
    _HOOKS["order_owner_checker"] = provider


def is_order_owner(*, resource_id: Any, user: Any) -> bool:
    """Return True when *user* created the marketplace order."""
    provider = _HOOKS.get("order_owner_checker")
    if provider is None:
        return False
    return bool(provider(resource_id=resource_id, user=user))


# ---------------------------------------------------------------------------
# Plan downgrade validation (tenants self-serve plan endpoint)
# ---------------------------------------------------------------------------
def set_plan_downgrade_validator(provider: Callable[..., Any]) -> None:
    """Register the plan-downgrade validator (paid billing app).

    The validator returns a ``ValidationResult``. Core-only mode has no
    provider and the hook returns None — the contract is "None = valid"
    (no billing limits exist to violate).
    """
    _HOOKS["plan_downgrade_validator"] = provider


def validate_plan_downgrade(*, tenant_id: Any, new_plan: Any) -> Any:
    """Validate a plan downgrade; None (valid) in core-only mode."""
    provider = _HOOKS.get("plan_downgrade_validator")
    if provider is None:
        return None
    return provider(tenant_id=tenant_id, new_plan=new_plan)


# ---------------------------------------------------------------------------
# Service client factories (test helpers resolve real/mock clients without
# importing paid modules from core)
# ---------------------------------------------------------------------------
def set_subscription_factory(factory: Callable[..., Any]) -> None:
    """Register the subscription-creation factory (paid billing app).

    Core test helpers (testing.billing_support) delegate real subscription
    creation through this hook; core-only mode has no factory and the
    helper returns None (no billing in core).
    """
    _HOOKS["subscription_factory"] = factory


def get_subscription_factory() -> Callable[..., Any] | None:
    """Return the subscription factory, or None in core-only mode."""
    return _HOOKS.get("subscription_factory")


def set_semantic_mapper(provider: Callable[..., Any]) -> None:
    """Register the semantic mapping dispatcher (paid semantic app).

    The dispatcher receives (resource_type, **kwargs) and routes to
    map_asset_to_semantic / map_contract_to_semantic. Core-only mode has
    no mapper: map_via_semantic returns None and workflows keep their
    graceful-degrade contracts (mapping is non-critical by design).
    """
    _HOOKS["semantic_mapper"] = provider


def map_via_semantic(resource_type: str, **kwargs: Any) -> Any:
    """Map a resource to RDF through the paid mapper; None when absent."""
    provider = _HOOKS.get("semantic_mapper")
    if provider is None:
        return None
    return provider(resource_type=resource_type, **kwargs)


def set_access_request_order_provider(provider: Callable[..., Any]) -> None:
    """Register the access-request→order lookup (paid marketplace app).

    Core governance cascades (reject/revoke) resolve the linked order
    through this hook; core-only mode has no provider and the lookup
    returns None (no marketplace order exists to cascade to).
    """
    _HOOKS["access_request_order_provider"] = provider


def get_access_request_order(access_request: Any) -> Any:
    """Return the marketplace Order linked to an access request, or None."""
    provider = _HOOKS.get("access_request_order_provider")
    if provider is None:
        return None
    return provider(access_request)


# ---------------------------------------------------------------------------
# BaaS API-key tier resolution (Phase 313 paid-ward FK)
# ---------------------------------------------------------------------------
def set_api_key_tier_provider(provider: Callable[..., Any]) -> None:
    """Register the api-key→tier lookup (paid baas app).

    The tier link moved from the core auth APIKey onto the paid assignment
    table; core-only mode has no provider and the lookup returns None
    (no BaaS tiers exist there).
    """
    _HOOKS["api_key_tier_provider"] = provider


def get_api_key_tier(api_key: Any) -> Any:
    """Return the BaaS tier assigned to an auth APIKey, or None."""
    provider = _HOOKS.get("api_key_tier_provider")
    if provider is None:
        return None
    return provider(api_key)


def set_api_key_tier_setter(setter: Callable[..., Any]) -> None:
    """Register the api-key tier writer (paid baas app).

    Core-only mode has no setter: assigning a non-null tier raises, and
    assigning None is a no-op (no assignment row exists to clear).
    """
    _HOOKS["api_key_tier_setter"] = setter


def set_api_key_tier(api_key: Any, tier: Any) -> None:
    """Persist a BaaS tier assignment for an auth APIKey (paid baas app)."""
    setter = _HOOKS.get("api_key_tier_setter")
    if setter is None:
        if tier is not None:
            raise RuntimeError(
                "BaaS API tier assignment is not available in core-only deployments"
            )
        return
    setter(api_key, tier)


def set_api_key_tier_resolver(resolver: Callable[..., Any]) -> None:
    """Register the tier-name → tier lookup (paid baas app).

    The resolver raises ``LookupError`` for unknown tier names; core-only
    mode has no resolver (``resolve_api_key_tier`` returns None — no tiers
    exist there).
    """
    _HOOKS["api_key_tier_resolver"] = resolver


def resolve_api_key_tier(tier_name: str) -> Any:
    """Resolve a tier NAME to its tier object, or None in core-only mode."""
    resolver = _HOOKS.get("api_key_tier_resolver")
    if resolver is None:
        return None
    return resolver(tier_name)


def set_api_key_tier_filter(filter_fn: Callable[..., Any]) -> None:
    """Register the tier-name queryset filter (paid baas app)."""
    _HOOKS["api_key_tier_filter"] = filter_fn


def filter_api_keys_by_tier(queryset: Any, tier_name: str) -> Any:
    """Narrow an APIKey queryset to a tier name.

    Core-only mode has no tiers, so the filter returns an empty queryset
    (no key can carry a tier).
    """
    filter_fn = _HOOKS.get("api_key_tier_filter")
    if filter_fn is None:
        return queryset.none()
    return filter_fn(queryset, tier_name)


def set_product_creation_workflow(workflow_cls: Any) -> None:
    """Register the product-creation workflow class (paid marketplace app).

    The core contracts/product-creation view executes product creation
    through this hook; core-only mode has no workflow and the view returns
    a structured "feature not available" response.
    """
    _HOOKS["product_creation_workflow"] = workflow_cls


def get_product_creation_workflow() -> Any:
    """Return the registered workflow class, or None in core-only mode."""
    return _HOOKS.get("product_creation_workflow")


def register_service_client_factory(name: str, factory: Callable[..., Any]) -> None:
    """Register a service-client factory (paid apps, e.g. "SEMANTIC")."""
    _SERVICE_CLIENT_FACTORIES[name] = factory


def get_service_client_factory(name: str) -> Callable[..., Any] | None:
    """Return the factory for ``name`` or None in core-only mode."""
    return _SERVICE_CLIENT_FACTORIES.get(name)
