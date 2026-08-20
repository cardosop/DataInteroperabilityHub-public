"""
Phase 313.H.3 — tenants paid-layer hook degradation.

Onboarding's billing signal, the Stripe-customer resolution, and the
admin-dashboard billing widget resolve through commercial hooks.
Core-only mode (simulated by unregistering the paid providers — the
exact runtime shape of a core-only process):
* onboarding completion no longer depends on billing (vacuous truth);
* the Stripe-customer lookup returns None (bootstrap-not-complete);
* the billing widget returns the zeroed structure.

NO MOCKS at contract boundaries: real Postgres, real ORM, real
services.
"""

from __future__ import annotations

import uuid

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase

from hub.apps.core import commercial_hooks
from hub.apps.tenants.admin_dashboard_summary import _aggregate_billing
from hub.apps.tenants.models import KYCStatus, Tenant, TenantStatus
from hub.apps.tenants.onboarding import evaluate_onboarding_completion
from hub.apps.tenants.tax_id_service import _stripe_customer_id_for_tenant
from hub.apps.users.models import Role, UserRole

pytestmark = pytest.mark.django_db(transaction=True)
User = get_user_model()


class OnboardingCoreModeTests(TestCase):
    """The billing onboarding signal is vacuously satisfied in core."""

    def setUp(self):
        uid = uuid.uuid4().hex[:8]
        self.tenant = Tenant.objects.create(
            name=f"T-{uid}",
            slug=f"t-{uid}",
            status=TenantStatus.ACTIVE,
            kyc_status=KYCStatus.VERIFIED,
        )

    def _make_admin(self):
        user = User.objects.create_user(
            email=f"admin-{uuid.uuid4().hex[:8]}@meshant.test",
            password="testpass",
            tenant=self.tenant,
        )
        role, _ = Role.objects.get_or_create(
            tenant=self.tenant,
            name="TENANT_ADMIN",
            defaults={"description": "Tenant Administrator"},
        )
        UserRole.objects.get_or_create(user=user, role=role, tenant=self.tenant)
        return user

    def test_core_only_onboarding_completes_with_admin_and_kyc(self):
        """No billing layer → admin + KYC are sufficient."""
        self._make_admin()
        with commercial_hooks.hooks_snapshot():
            commercial_hooks.reset_hooks()
            completed = evaluate_onboarding_completion(self.tenant)
        assert completed is True

    def test_core_only_onboarding_requires_admin(self):
        """KYC alone is not enough — the tenant-admin signal stays core."""
        with commercial_hooks.hooks_snapshot():
            commercial_hooks.reset_hooks()
            completed = evaluate_onboarding_completion(self.tenant)
        assert completed is False


class StripeCustomerCoreModeTests(TestCase):
    """The Stripe-customer lookup returns None without the billing layer."""

    def setUp(self):
        uid = uuid.uuid4().hex[:8]
        self.tenant = Tenant.objects.create(
            name=f"T-{uid}",
            slug=f"t-{uid}",
            status=TenantStatus.ACTIVE,
        )

    def test_core_only_returns_none(self):
        with commercial_hooks.hooks_snapshot():
            commercial_hooks.reset_hooks()
            resolved = _stripe_customer_id_for_tenant(self.tenant)
        assert resolved is None

    def test_full_mode_returns_none_without_subscription(self):
        assert _stripe_customer_id_for_tenant(self.tenant) is None


class AdminBillingSummaryCoreModeTests(TestCase):
    """The billing widget returns the zeroed structure in core."""

    def test_core_only_zeroed_summary(self):
        with commercial_hooks.hooks_snapshot():
            commercial_hooks.reset_hooks()
            summary = _aggregate_billing()
        assert summary["active"] == 0
        assert summary["plan_distribution"] == {"by_tier": {}, "total_active": 0}
