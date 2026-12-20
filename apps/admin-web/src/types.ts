export interface UserSummary {
  id: number;
  full_name: string;
  email: string;
  phone?: string | null;
  role: string;
  is_available: boolean;
  account_status?: string;
  phone_verified?: boolean;
  mfa_enabled?: boolean;
}

export interface LoginResponse {
  access_token: string;
  refresh_token?: string | null;
  csrf_token?: string | null;
  expires_in?: number | null;
  token_type: string;
  mfa_required?: boolean;
  mfa_enrollment_required?: boolean;
  user: UserSummary;
}

export interface AdminMfaEnrollResponse {
  secret: string;
  otpauth_uri: string;
  recovery_codes: string[];
}

export interface AuthAuditLog {
  id: number;
  actor_user_id?: number | null;
  target_user_id?: number | null;
  event_type: string;
  detail: string;
  created_at: string;
}

export interface OrderItem {
  id: number;
  inventory_id: number;
  sku: string;
  product_name: string;
  unit: string;
  quantity: number;
  unit_price_at_checkout: string;
  line_total: string;
  is_picked: boolean;
  picked_at?: string | null;
}

export interface ShopPurchase {
  id: number;
  order_id: number;
  pickup_id: number;
  shop_id: number;
  shop_name: string;
  courier_id?: number | null;
  estimated_amount: string;
  actual_amount?: string | null;
  variance_amount?: string | null;
  payment_method: string;
  receipt_number?: string | null;
  status: string;
  notes?: string | null;
  purchased_at?: string | null;
}

export interface Pickup {
  id: number;
  shop_id: number;
  shop_name: string;
  shop_address: string;
  shop_lat?: number | null;
  shop_lng?: number | null;
  status: string;
  picked_up_at?: string | null;
  items: OrderItem[];
  purchase?: ShopPurchase | null;
}

export interface ScannedDocument {
  id: number;
  order_id?: number | null;
  pickup_id?: number | null;
  purchase_id?: number | null;
  uploaded_by_user_id: number;
  doc_type: string;
  filename: string;
  content_type: string;
  file_size: number;
  ocr_status: string;
  extracted_metadata: Record<string, unknown>;
  verified_by_admin_id?: number | null;
  verified_at?: string | null;
  created_at: string;
}

export interface Payment {
  id: number;
  provider: string;
  provider_order_id: string;
  provider_payment_id?: string | null;
  amount_paise: number;
  currency: string;
  status: string;
  verification_mode: string;
  last_error?: string | null;
  verified_at?: string | null;
}

export interface Refund {
  id: number;
  order_id: number;
  refund_type: string;
  reason: string;
  amount_paise: number;
  status: string;
  provider_refund_id?: string | null;
  processed_at?: string | null;
  created_at: string;
}

export interface Settlement {
  id: number;
  order_id: number;
  gross_customer_paise: number;
  items_subtotal_paise: number;
  shop_actual_cost_paise: number;
  delivery_fee_paise: number;
  platform_fee_paise: number;
  courier_payout_paise: number;
  refunded_paise: number;
  net_platform_paise: number;
  status: string;
  settled_at?: string | null;
  created_at: string;
}

export interface Tracking {
  active: boolean;
  last_lat?: number | null;
  last_lng?: number | null;
  last_location_at?: string | null;
  last_location_seq: number;
  courier_id?: number | null;
  courier_name?: string | null;
}

export interface OfferSummary {
  id: number;
  order_id: number;
  courier_id: number;
  courier_name: string;
  status: string;
  offered_at: string;
  expires_at: string;
}

export interface OtpSummary {
  issued: boolean;
  verified: boolean;
  consumed: boolean;
  failed_attempts: number;
  max_attempts: number;
}

export interface OrderEvent {
  id: number;
  event_type: string;
  detail: string;
  actor_user_id?: number | null;
  created_at: string;
}

export interface OrderDetail {
  id: number;
  customer_id: number;
  customer_name: string;
  courier_id?: number | null;
  courier_name?: string | null;
  status: string;
  status_label: string;
  items_subtotal: string;
  delivery_fee: string;
  platform_fee: string;
  tax_amount: string;
  discount_amount: string;
  total_amount: string;
  delivery_pin: string;
  delivery_address: string;
  delivery_lat: number;
  delivery_lng: number;
  created_at: string;
  paid_at?: string | null;
  accepted_at?: string | null;
  cancelled_at?: string | null;
  cancellation_reason?: string | null;
  delivered_at?: string | null;
  pickups: Pickup[];
  payment?: Payment | null;
  refunds: Refund[];
  settlement?: Settlement | null;
  documents: ScannedDocument[];
  tracking: Tracking;
  active_offer?: OfferSummary | null;
  otp: OtpSummary;
  dispatch_status?: string | null;
  dispatch_attempts: number;
  events: OrderEvent[];
}

export interface AdminCourier {
  id: number;
  full_name: string;
  email: string;
  phone?: string | null;
  is_available: boolean;
  state: string;
  active_order_id?: number | null;
  last_assigned_at?: string | null;
}

export interface AssignCourierPayload {
  courier_id: number;
  force?: boolean;
  auto_accept?: boolean;
}

export interface AdminOverview {
  kpis: Record<string, number>;
  orders: OrderDetail[];
  couriers: AdminCourier[];
  exceptions: OrderEvent[];
}

export interface PricingConfig {
  id: number;
  name: string;
  base_delivery_fee: string;
  extra_shop_fee: string;
  platform_fee_percent: string;
  min_platform_fee: string;
  tax_percent: string;
  free_delivery_threshold: string;
  updated_at: string;
}

export interface CourierPerformance {
  courier_id: number;
  full_name: string;
  email: string;
  is_available: boolean;
  offers_total: number;
  offers_accepted: number;
  offers_declined: number;
  offers_expired: number;
  acceptance_rate_pct: number;
  deliveries_completed: number;
  avg_delivery_minutes?: number | null;
  total_payout_inr: string;
}

export interface ReportsSummary {
  total_orders: number;
  delivered_orders: number;
  cancelled_orders: number;
  refunded_orders: number;
  gmv_inr: string;
  items_revenue_inr: string;
  delivery_fees_inr: string;
  platform_fees_inr: string;
  tax_collected_inr: string;
  refunds_total_inr: string;
  purchase_variance_inr: string;
  net_platform_revenue_inr: string;
  status_breakdown: Record<string, number>;
  courier_performance: CourierPerformance[];
}

export interface NotificationDeliveryLog {
  id: number;
  notification_id: number;
  user_id: number;
  order_id?: number | null;
  channel: string;
  recipient: string;
  status: string;
  provider_ref: string;
  payload_preview: string;
  created_at: string;
}

export interface WalletEntry {
  id: number; courier_id: number; order_id: number | null; purchase_id: number | null; kind: string; amount_paise: number; status: string; reason: string; created_at: string; settled_at: string | null;
}
export interface WalletSummary { pending_paise: number; held_paise: number; settled_paise: number; transactions: WalletEntry[] }
export interface Inbox { unread_count: number; items: { id: number; title: string; body: string; created_at: string; is_read: boolean }[] }
