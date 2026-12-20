import type {
  AdminCourier,
  AdminMfaEnrollResponse,
  AdminOverview,
  AssignCourierPayload,
  AuthAuditLog,
  WalletSummary,
  Inbox,
  LoginResponse,
  NotificationDeliveryLog,
  OrderDetail,
  PricingConfig,
  Refund,
  ReportsSummary,
  ScannedDocument,
  Settlement,
  ShopPurchase,
  UserSummary,
} from './types';

export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000';

const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

function readCsrfCookie(): string | null {
  const match = document.cookie
    .split('; ')
    .find((row) => row.startsWith('onecart_admin_csrf='));
  return match ? decodeURIComponent(match.split('=')[1]) : null;
}

let inMemoryCsrf: string | null = null;
export function setCsrfToken(token: string | null) {
  inMemoryCsrf = token;
}

export class ApiAuthError extends Error {
  status: number;
  reason: string | null;
  constructor(message: string, status: number, reason: string | null = null) {
    super(message);
    this.status = status;
    this.reason = reason;
  }
}

async function request<T>(
  path: string,
  _token?: string | null,
  init: RequestInit = {},
): Promise<T> {
  const method = (init.method ?? 'GET').toUpperCase();
  const headers: Record<string, string> = {
    ...(init.headers as Record<string, string> | undefined),
  };
  if (UNSAFE_METHODS.has(method)) {
    const csrf = inMemoryCsrf ?? readCsrfCookie();
    if (csrf) {
      headers['X-CSRF-Token'] = csrf;
    }
  }
  if (init.body && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json';
  }

  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
    credentials: 'include', // Send HttpOnly session cookies (no localStorage bearer tokens!)
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    const reason = res.headers.get('X-Auth-Reason');
    try {
      const err = await res.json();
      if (err?.detail) detail = String(err.detail);
    } catch {
      // ignore json parse errors
    }
    throw new ApiAuthError(detail, res.status, reason);
  }
  return res.json() as Promise<T>;
}

export const api = {
  me() { return request<UserSummary>('/api/v1/auth/me'); },
  logout() { return request<{ signed_out: boolean }>('/api/v1/auth/logout', null, { method: 'POST' }); },
  refresh() { return request<LoginResponse>('/api/v1/auth/refresh', null, { method: 'POST', body: JSON.stringify({}) }); },
  login(email: string, password: string) {
    return request<LoginResponse>('/api/v1/auth/login', null, {
      method: 'POST',
      body: JSON.stringify({ email, password, client_type: 'admin_web' }),
    });
  },
  mfaEnroll() {
    return request<AdminMfaEnrollResponse>('/api/v1/auth/admin/mfa/enroll', null, { method: 'POST' });
  },
  mfaConfirm(code: string) {
    return request<LoginResponse>('/api/v1/auth/admin/mfa/confirm', null, {
      method: 'POST',
      body: JSON.stringify({ code }),
    });
  },
  mfaVerify(code: string) {
    return request<LoginResponse>('/api/v1/auth/admin/mfa/verify', null, {
      method: 'POST',
      body: JSON.stringify({ code }),
    });
  },
  mfaRecover(email: string, password: string, recovery_code: string) {
    return request<LoginResponse>('/api/v1/auth/admin/mfa/recover', null, {
      method: 'POST',
      body: JSON.stringify({ email, password, recovery_code }),
    });
  },
  provisionCourier(payload: { full_name: string; email: string; phone: string; password: string }) {
    return request<UserSummary>('/api/v1/admin/couriers/provision', null, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  updateUserStatus(userId: number, account_status: 'ACTIVE' | 'SUSPENDED', reason: string) {
    return request<UserSummary>(`/api/v1/admin/users/${userId}/status`, null, {
      method: 'POST',
      body: JSON.stringify({ account_status, reason }),
    });
  },
  revokeUserSessions(userId: number) {
    return request<{ revoked_sessions: number }>(`/api/v1/admin/users/${userId}/revoke-sessions`, null, {
      method: 'POST',
    });
  },
  getAuditLogs() {
    return request<AuthAuditLog[]>('/api/v1/admin/audit-logs');
  },
  wallet(_token?: string | null) { return request<WalletSummary>('/api/v1/admin/wallet'); },
  settleWallet(_token: string | null, id: number) { return request(`/api/v1/admin/wallet/${id}/settle`, null, { method: 'POST' }); },
  approvePurchase(_token: string | null, id: number) { return request(`/api/v1/admin/purchases/${id}/approve`, null, { method: 'POST' }); },
  inbox(_token?: string | null) { return request<Inbox>('/api/v1/notifications'); },
  markRead(_token: string | null, id: number) { return request(`/api/v1/notifications/${id}/read`, null, { method: 'POST' }); },
  adjustment(_token: string | null, values: { courier_id: number; amount_paise: number; reason: string; idempotency_key: string }) {
    return request('/api/v1/admin/wallet/adjustments', null, { method: 'POST', body: JSON.stringify(values) });
  },
  getOverview(_token?: string | null) {
    return request<AdminOverview>('/api/v1/admin/overview');
  },
  runDispatchOnce(_token?: string | null) {
    return request<{ expired: number; offered: number }>('/api/v1/admin/dispatch/run-once', null, { method: 'POST' });
  },
  reconcilePayment(_token: string | null, orderId: number) {
    return request<OrderDetail>(`/api/v1/admin/orders/${orderId}/reconcile-payment`, null, {
      method: 'POST',
      body: JSON.stringify({ confirm_captured: true }),
    });
  },
  requeueOrder(_token: string | null, orderId: number) {
    return request<OrderDetail>(`/api/v1/admin/orders/${orderId}/requeue`, null, { method: 'POST' });
  },
  assignCourier(_token: string | null, orderId: number, payload: AssignCourierPayload) {
    return request<OrderDetail>(`/api/v1/admin/orders/${orderId}/assign-courier`, null, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  setCourierAvailability(_token: string | null, courierId: number, is_available: boolean) {
    return request<AdminCourier>(`/api/v1/admin/couriers/${courierId}/availability`, null, {
      method: 'POST',
      body: JSON.stringify({ is_available }),
    });
  },
  cancelOrder(_token: string | null, orderId: number, reason: string) {
    return request<OrderDetail>(`/api/v1/admin/orders/${orderId}/cancel`, null, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    });
  },
  processRefund(
    _token: string | null,
    orderId: number,
    payload: { refund_type: 'FULL' | 'PARTIAL'; amount_paise?: number; reason: string; approve: boolean },
  ) {
    return request<OrderDetail>(`/api/v1/admin/orders/${orderId}/refund`, null, {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },
  verifyDocument(_token: string | null, documentId: number) {
    return request<ScannedDocument>(`/api/v1/admin/documents/${documentId}/verify`, null, { method: 'POST' });
  },
  getPricing(_token?: string | null) {
    return request<PricingConfig>('/api/v1/admin/pricing');
  },
  updatePricing(
    _token: string | null,
    payload: {
      base_delivery_fee: number;
      extra_shop_fee: number;
      platform_fee_percent: number;
      min_platform_fee: number;
      tax_percent: number;
      free_delivery_threshold: number;
    },
  ) {
    return request<PricingConfig>('/api/v1/admin/pricing', null, {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },
  getPurchases(_token?: string | null) {
    return request<ShopPurchase[]>('/api/v1/admin/purchases');
  },
  getRefunds(_token?: string | null) {
    return request<Refund[]>('/api/v1/admin/refunds');
  },
  getSettlements(_token?: string | null) {
    return request<Settlement[]>('/api/v1/admin/settlements');
  },
  settleOrder(_token: string | null, orderId: number) {
    return request<Settlement>(`/api/v1/admin/settlements/${orderId}/settle`, null, { method: 'POST' });
  },
  getReports(_token?: string | null) {
    return request<ReportsSummary>('/api/v1/admin/reports');
  },
  getNotificationLogs(_token?: string | null) {
    return request<NotificationDeliveryLog[]>('/api/v1/admin/notifications/logs');
  },
};
