"""Pydantic v2 API schemas for OneCart OMS."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=4, max_length=128)
    device_id: str | None = Field(default=None, max_length=128)
    client_type: Literal["mobile", "admin_web"] = "mobile"


class FirebaseLoginRequest(BaseModel):
    id_token: str = Field(min_length=20, max_length=8192)


class RefreshTokenRequest(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=512)


class OtpRequestIn(BaseModel):
    phone: str = Field(min_length=7, max_length=24)
    purpose: Literal["CUSTOMER_LOGIN", "CUSTOMER_SIGNUP", "COURIER_ENROLLMENT", "COURIER_LOGIN"] = "CUSTOMER_LOGIN"
    resend: bool = False


class OtpRequestOut(BaseModel):
    message: str
    expires_in: int
    resend_after: int
    delivery_status: str = "queued"


class CustomerOtpVerifyRequest(BaseModel):
    phone: str = Field(min_length=7, max_length=24)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    full_name: str | None = Field(default=None, max_length=120)
    device_id: str | None = Field(default=None, max_length=128)


class PhoneChangeRequest(BaseModel):
    new_phone: str = Field(min_length=7, max_length=24)
    resend: bool = False


class PhoneChangeVerifyRequest(BaseModel):
    new_phone: str = Field(min_length=7, max_length=24)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class CourierEnrollRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    phone: str = Field(min_length=7, max_length=24)
    resend: bool = False


class CourierEnrollVerifyRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    phone: str = Field(min_length=7, max_length=24)
    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    device_id: str | None = Field(default=None, max_length=128)


class AdminMfaEnrollOut(BaseModel):
    secret: str
    otpauth_uri: str
    recovery_codes: list[str]


class AdminMfaVerifyRequest(BaseModel):
    code: str = Field(min_length=6, max_length=16)


class AdminMfaRecoverRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=4, max_length=128)
    recovery_code: str = Field(min_length=6, max_length=32)


class PasswordResetRequestIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)


class ProvisionCourierRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: str = Field(min_length=3, max_length=255)
    phone: str = Field(min_length=7, max_length=24)
    password: str = Field(min_length=8, max_length=128)


class UpdateAccountStatusRequest(BaseModel):
    account_status: Literal["ACTIVE", "SUSPENDED", "PENDING_ENROLLMENT"]
    reason: str = Field(default="", max_length=300)


class UpdateUserRoleRequest(BaseModel):
    role: Literal["customer", "courier", "admin"]
    reason: str = Field(default="", max_length=300)


class AuthAuditLogOut(BaseModel):
    id: int
    actor_user_id: int | None = None
    target_user_id: int | None = None
    event_type: str
    detail: str
    created_at: datetime


class UserSummary(BaseModel):
    id: int
    full_name: str
    email: str
    phone: str | None = None
    role: str
    is_available: bool
    account_status: str = "ACTIVE"
    phone_verified: bool = False
    mfa_enabled: bool = False


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    csrf_token: str | None = None
    expires_in: int | None = None
    token_type: str = "bearer"
    mfa_required: bool = False
    mfa_enrollment_required: bool = False
    user: UserSummary


class CatalogItemOut(BaseModel):
    inventory_id: int
    product_id: int
    sku: str
    name: str
    unit: str
    category: str = "General"
    description: str = ""
    unit_price: Decimal
    available_qty: int
    ordering_allowed: bool = True


class ShopCatalogOut(BaseModel):
    id: int
    name: str
    address: str
    pin_code: str
    city: str = "Coimbatore"
    category: str = "grocery"
    ordering_allowed: bool = True
    items: list[CatalogItemOut]


class ProductOfferOut(BaseModel):
    inventory_id: int
    shop_id: int
    shop_name: str
    shop_address: str
    unit_price: Decimal
    available_qty: int


class ProductDetailOut(BaseModel):
    id: int
    sku: str
    name: str
    unit: str
    category: str
    description: str
    offers: list[ProductOfferOut]


class PricingBreakdownOut(BaseModel):
    items_subtotal: Decimal
    delivery_fee: Decimal
    platform_fee: Decimal
    tax_amount: Decimal
    discount_amount: Decimal
    total_amount: Decimal


class PricingConfigOut(BaseModel):
    id: int
    name: str
    base_delivery_fee: Decimal
    extra_shop_fee: Decimal
    platform_fee_percent: Decimal
    min_platform_fee: Decimal
    tax_percent: Decimal
    free_delivery_threshold: Decimal
    updated_at: datetime


class PricingConfigUpdateRequest(BaseModel):
    base_delivery_fee: Decimal = Field(ge=0, le=500)
    extra_shop_fee: Decimal = Field(ge=0, le=500)
    platform_fee_percent: Decimal = Field(ge=0, le=50)
    min_platform_fee: Decimal = Field(ge=0, le=500)
    tax_percent: Decimal = Field(ge=0, le=30)
    free_delivery_threshold: Decimal = Field(ge=0, le=10000)


class CartItemUpdateRequest(BaseModel):
    inventory_id: int
    quantity: int = Field(ge=0, le=50)


class CartItemOut(BaseModel):
    inventory_id: int
    shop_id: int
    shop_name: str
    product_id: int
    sku: str
    product_name: str
    unit: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    available_qty: int


class CartOut(BaseModel):
    items: list[CartItemOut]
    shop_count: int
    can_checkout: bool
    pricing: PricingBreakdownOut


class CheckoutItemIn(BaseModel):
    inventory_id: int
    quantity: int = Field(ge=1, le=50)


class QuoteRequest(BaseModel):
    items: list[CheckoutItemIn] = Field(min_length=1)


class QuoteShopBreakdown(BaseModel):
    shop_id: int
    shop_name: str
    shop_address: str
    subtotal: Decimal
    items: list[dict]


class QuoteResponse(BaseModel):
    shop_count: int
    items_subtotal: Decimal
    delivery_fee: Decimal
    platform_fee: Decimal
    tax_amount: Decimal
    discount_amount: Decimal
    total_amount: Decimal
    shops: list[QuoteShopBreakdown]


class CheckoutRequest(BaseModel):
    pricing_mode: Literal["PREPAID", "AFTER_COLLECTION"] = "PREPAID"
    items: list[CheckoutItemIn] = Field(min_length=1)
    delivery_pin: str = Field(min_length=4, max_length=16)
    delivery_address: str = Field(min_length=5, max_length=300)
    delivery_lat: float = Field(default=11.0168, ge=-90.0, le=90.0)
    delivery_lng: float = Field(default=76.9558, ge=-180.0, le=180.0)
    idempotency_key: str | None = Field(default=None, max_length=128)
    expected_total: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="before")
    @classmethod
    def _default_coords_for_pin(cls, data: object) -> object:
        if isinstance(data, dict) and ("delivery_lat" not in data or data.get("delivery_lat") is None) and ("delivery_lng" not in data or data.get("delivery_lng") is None):
            pin = str(data.get("delivery_pin", "")).strip()
            # Keep Bengaluru legacy checkout calls valid when coordinates are omitted.
            if pin in {"560001", "560034", "560038"}:
                return {**data, "delivery_lat": 12.9716, "delivery_lng": 77.5946}
        return data


class OrderItemOut(BaseModel):
    id: int
    inventory_id: int
    sku: str
    product_name: str
    unit: str
    quantity: int
    unit_price_at_checkout: Decimal
    line_total: Decimal
    is_picked: bool = False
    picked_at: datetime | None = None


class ShopPurchaseOut(BaseModel):
    id: int
    order_id: int
    pickup_id: int
    shop_id: int
    shop_name: str
    courier_id: int | None = None
    estimated_amount: Decimal
    actual_amount: Decimal | None = None
    variance_amount: Decimal | None = None
    payment_method: str
    receipt_number: str | None = None
    status: str
    notes: str | None = None
    purchased_at: datetime | None = None
    supplemental_payment: PaymentOut | None = None


class PickupOut(BaseModel):
    arrived_at: datetime | None = None
    id: int
    shop_id: int
    shop_name: str
    shop_address: str
    shop_lat: float | None = None
    shop_lng: float | None = None
    status: str
    picked_up_at: datetime | None
    items: list[OrderItemOut]
    purchase: ShopPurchaseOut | None = None


class ScannedDocumentOut(BaseModel):
    id: int
    order_id: int | None = None
    pickup_id: int | None = None
    purchase_id: int | None = None
    uploaded_by_user_id: int
    doc_type: str
    filename: str
    content_type: str
    file_size: int
    ocr_status: str
    extracted_metadata: dict
    verified_by_admin_id: int | None = None
    verified_at: datetime | None = None
    created_at: datetime


class PaymentOut(BaseModel):
    id: int
    purchase_id: int | None = None
    customer_approved_at: datetime | None = None
    provider: str
    provider_order_id: str
    provider_payment_id: str | None
    amount_paise: int
    currency: str
    status: str
    verification_mode: str
    key_id: str
    last_error: str | None = None
    verified_at: datetime | None = None


class RefundOut(BaseModel):
    id: int
    order_id: int
    payment_id: int | None = None
    requested_by_user_id: int
    approved_by_admin_id: int | None = None
    refund_type: str
    reason: str
    amount_paise: int
    status: str
    provider_refund_id: str | None = None
    processed_at: datetime | None = None
    created_at: datetime


class SettlementOut(BaseModel):
    id: int
    order_id: int
    gross_customer_paise: int
    items_subtotal_paise: int
    shop_actual_cost_paise: int
    delivery_fee_paise: int
    platform_fee_paise: int
    courier_payout_paise: int
    refunded_paise: int
    net_platform_paise: int
    status: str
    settled_at: datetime | None = None
    created_at: datetime


class TrackingOut(BaseModel):
    active: bool
    last_lat: float | None = None
    last_lng: float | None = None
    last_location_at: datetime | None = None
    last_location_seq: int = 0
    courier_id: int | None = None
    courier_name: str | None = None


class OfferSummaryOut(BaseModel):
    id: int
    order_id: int
    courier_id: int
    courier_name: str
    status: str
    offered_at: datetime
    expires_at: datetime
    responded_at: datetime | None = None
    completed_at: datetime | None = None


class OtpSummaryOut(BaseModel):
    issued: bool
    verified: bool
    consumed: bool
    failed_attempts: int
    max_attempts: int
    expires_at: datetime | None = None
    verified_at: datetime | None = None
    consumed_at: datetime | None = None
    customer_code: str | None = None


class OrderEventOut(BaseModel):
    id: int
    event_type: str
    detail: str
    actor_user_id: int | None = None
    created_at: datetime


class OrderDetailOut(BaseModel):
    pricing_mode: str = "PREPAID"
    estimated_total: Decimal | None = None
    price_finalized_at: datetime | None = None
    id: int
    customer_id: int
    customer_name: str
    courier_id: int | None = None
    courier_name: str | None = None
    status: str
    status_label: str
    items_subtotal: Decimal
    delivery_fee: Decimal
    platform_fee: Decimal
    tax_amount: Decimal
    discount_amount: Decimal
    total_amount: Decimal
    delivery_pin: str
    delivery_address: str
    delivery_lat: float
    delivery_lng: float
    created_at: datetime
    paid_at: datetime | None = None
    accepted_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None
    delivered_at: datetime | None = None
    pickups: list[PickupOut]
    payment: PaymentOut | None = None
    refunds: list[RefundOut] = Field(default_factory=list)
    settlement: SettlementOut | None = None
    documents: list[ScannedDocumentOut] = Field(default_factory=list)
    tracking: TrackingOut
    active_offer: OfferSummaryOut | None = None
    otp: OtpSummaryOut
    dispatch_status: str | None = None
    dispatch_attempts: int = 0
    events: list[OrderEventOut] = Field(default_factory=list)


class PurchaseApprovalRequest(BaseModel):
    expected_amount_paise: int = Field(ge=1)


class VerifyRazorpayRequest(BaseModel):
    order_id: int
    purchase_id: int | None = None
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str
    simulated_outcome: Literal["captured", "uncertain"] = "captured"


class TestPaymentFixtureSignRequest(BaseModel):
    order_id: int
    purchase_id: int | None = None
    provider_payment_id: str | None = None


class TestPaymentFixtureSignResponse(BaseModel):
    order_id: int
    purchase_id: int | None = None
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str
    amount_paise: int


class ReconcilePaymentRequest(BaseModel):
    provider_payment_id: str | None = None
    confirm_captured: bool = True


class CancelOrderRequest(BaseModel):
    reason: str = Field(default="Cancelled by user", min_length=3, max_length=255)


class ProcessRefundRequest(BaseModel):
    refund_type: Literal["FULL", "PARTIAL"] = "FULL"
    amount_paise: int | None = Field(default=None, ge=100)
    reason: str = Field(default="Admin refund", min_length=3, max_length=255)
    approve: bool = True


class AvailabilityUpdateRequest(BaseModel):
    is_available: bool


class LocationUpdateRequest(BaseModel):
    assignment_id: int | None = None
    lat: float = Field(ge=-90.0, le=90.0)
    lng: float = Field(ge=-180.0, le=180.0)
    seq: int = Field(ge=1)
    recorded_at: datetime


class ChecklistItemToggleRequest(BaseModel):
    is_picked: bool


class RecordPurchaseRequest(BaseModel):
    actual_amount: Decimal = Field(gt=0, le=100000)
    payment_method: Literal["COMPANY_CARD", "COURIER_CASH", "UPI", "PARTNER_CREDIT"] = "COMPANY_CARD"
    receipt_number: str | None = Field(default=None, max_length=80)
    notes: str | None = Field(default=None, max_length=300)
    document_id: int | None = None


class VerifyOtpRequest(BaseModel):
    otp: str = Field(min_length=4, max_length=12)


class CourierWorkspaceOut(BaseModel):
    courier: UserSummary
    pending_offer: OfferSummaryOut | None = None
    pending_offer_order: OrderDetailOut | None = None
    active_assignment_id: int | None = None
    active_order: OrderDetailOut | None = None
    next_action: str


class NotificationOut(BaseModel):
    id: int
    order_id: int | None
    event_type: str
    title: str
    body: str
    is_read: bool
    created_at: datetime


class NotificationListOut(BaseModel):
    unread_count: int
    items: list[NotificationOut]


class NotificationDeliveryLogOut(BaseModel):
    id: int
    notification_id: int
    user_id: int
    order_id: int | None = None
    channel: str
    recipient: str
    status: str
    provider_ref: str
    payload_preview: str
    created_at: datetime


class AdminCourierOut(BaseModel):
    id: int
    full_name: str
    email: str
    phone: str | None = None
    is_available: bool
    state: str
    active_order_id: int | None = None
    last_assigned_at: datetime | None = None


class CourierPerformanceOut(BaseModel):
    courier_id: int
    full_name: str
    email: str
    is_available: bool
    offers_total: int
    offers_accepted: int
    offers_declined: int
    offers_expired: int
    acceptance_rate_pct: float
    deliveries_completed: int
    avg_delivery_minutes: float | None = None
    total_payout_inr: Decimal


class ReportsSummaryOut(BaseModel):
    total_orders: int
    delivered_orders: int
    cancelled_orders: int
    refunded_orders: int
    gmv_inr: Decimal
    items_revenue_inr: Decimal
    delivery_fees_inr: Decimal
    platform_fees_inr: Decimal
    tax_collected_inr: Decimal
    refunds_total_inr: Decimal
    purchase_variance_inr: Decimal
    net_platform_revenue_inr: Decimal
    status_breakdown: dict[str, int]
    courier_performance: list[CourierPerformanceOut]


class AiSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=12000)
    city: str | None = None
    delivery_pin: str | None = Field(default=None, min_length=4, max_length=16)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)


class RequestedItem(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    quantity: int | None = Field(default=None, ge=1, le=50)
    category: str | None = Field(default=None, max_length=80)
    preferences: list[str] = Field(default_factory=list, max_length=20)


class AiMatchedItemOut(BaseModel):
    inventory_id: int
    shop_id: int
    shop_name: str
    product_id: int
    sku: str
    product_name: str
    unit: str
    category: str
    unit_price: Decimal
    available_qty: int
    relevance_score: int
    match_reason: str


class AiSearchResponse(BaseModel):
    query: str
    ai_summary: str
    connected_shops: list[str]
    matched_items: list[AiMatchedItemOut]
    suggested_bundle: list[CartItemOut]
    bundle_pricing: PricingBreakdownOut
    requested_items: list[RequestedItem] = Field(default_factory=list)
    clarifications: list[str] = Field(default_factory=list)
    alternatives: list[AiMatchedItemOut] = Field(default_factory=list)
    grouped_by_shop: list[dict] = Field(default_factory=list)
    extraction_mode: str = "text"


class AiChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    city: str | None = None
    delivery_pin: str | None = Field(default=None, min_length=4, max_length=16)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    order_id: int | None = None


class AiChatResponse(BaseModel):
    intent: Literal["shopping", "quote_question", "order_question", "general"]
    reply: str
    follow_up: str | None = None
    unavailable_items: list[str] = Field(default_factory=list)
    alternatives: list[AiMatchedItemOut] = Field(default_factory=list)
    search_result: AiSearchResponse | None = None
    order_id: int | None = None
    order_status: str | None = None
    data_unavailable_reason: str | None = None


class HotelSearchRequest(BaseModel):
    query: str = Field(default="", max_length=1000)
    city: str | None = None
    delivery_pin: str | None = Field(default=None, min_length=4, max_length=16)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    veg_only: bool = False
    budget_only: bool = False
    price_tier: Literal["budget", "moderate", "premium"] | None = None
    family_friendly: bool = False
    customer_friendly: bool = False
    open_now: bool = False
    min_rating: float | None = Field(default=None, ge=1.0, le=5.0)
    max_distance_km: float | None = Field(default=None, gt=0.0, le=100.0)
    cuisine: str | None = Field(default=None, max_length=80)
    category: Literal["hotel", "restaurant", "cafe", "bakery"] | None = None
    sort_by: Literal["smart", "nearest", "rating", "customer_friendly", "budget"] = "smart"
    include_external_places: bool = True
    limit: int = Field(default=15, ge=1, le=50)


class HotelSearchIntentOut(BaseModel):
    raw_query: str
    category: str | None = None
    cuisines: list[str] = Field(default_factory=list)
    dietary: Literal["any", "veg", "non_veg"] = "any"
    price_tier: Literal["any", "budget", "moderate", "premium"] = "any"
    family_friendly: bool | None = None
    customer_friendly: bool = False
    hygienic: bool | None = None
    ac_dining: bool | None = None
    open_now: bool | None = None
    min_rating: float | None = None
    nearest_requested: bool = False
    dish_keywords: list[str] = Field(default_factory=list)
    area_hint: str | None = None
    detected_language: Literal["en", "ta", "tanglish", "mixed"] = "en"
    summary: str = ""


class HotelMenuItemOut(BaseModel):
    inventory_id: int
    product_id: int
    sku: str
    name: str
    unit: str
    category: str
    description: str
    unit_price: Decimal
    available_qty: int
    ordering_allowed: bool = True
    is_match: bool = False


class HotelSearchResultOut(BaseModel):
    id: str
    shop_id: int | None = None
    name: str
    address: str
    area: str = ""
    city: str = "Coimbatore"
    pin_code: str | None = None
    category: str
    cuisines: list[str] = Field(default_factory=list)
    lat: float | None = None
    lng: float | None = None
    distance_km: float | None = None
    estimated_eta_min: int | None = None
    rating: float
    review_count: int = 0
    customer_friendly_score: int = Field(ge=0, le=100)
    price_tier: Literal["budget", "moderate", "premium"]
    price_symbol: str
    avg_item_price: Decimal | None = None
    is_veg: bool = False
    family_friendly: bool = False
    hygienic: bool = False
    ac_dining: bool = False
    dine_in: bool = False
    is_open: bool = True
    open_hours: str = "07:00–22:30"
    highlights: list[str] = Field(default_factory=list)
    match_reasons: list[str] = Field(default_factory=list)
    specialties: list[str] = Field(default_factory=list)
    source: Literal["catalog", "places"] = "catalog"
    orderable: bool = True
    relevance_score: float = 0.0
    rank_score: float = 0.0
    menu_items: list[HotelMenuItemOut] = Field(default_factory=list)


class HotelSearchResponse(BaseModel):
    query: str
    city: str
    user_lat: float | None = None
    user_lng: float | None = None
    ai_summary: str
    parsed_intent: HotelSearchIntentOut
    results: list[HotelSearchResultOut]
    total_results: int
    applied_filters: dict[str, object] = Field(default_factory=dict)
    clarifications: list[str] = Field(default_factory=list)
    extraction_mode: str = "local_hybrid"
    fallback_used: bool = True
    places_provider_status: str = "unconfigured"


class AdminOverviewOut(BaseModel):
    kpis: dict[str, int]
    orders: list[OrderDetailOut]
    couriers: list[AdminCourierOut]
    exceptions: list[OrderEventOut]


class WalletAdjustmentRequest(BaseModel):
    courier_id: int
    amount_paise: int = Field(ge=-10000000, le=10000000)
    reason: str = Field(min_length=3, max_length=300)
    idempotency_key: str = Field(min_length=1, max_length=80)


class AssignCourierRequest(BaseModel):
    courier_id: int
    force: bool = False
    auto_accept: bool = False


class CourierAvailabilityRequest(BaseModel):
    is_available: bool
