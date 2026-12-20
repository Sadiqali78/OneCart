import { FormEvent, useCallback, useEffect, useState } from 'react';
import { API_BASE_URL, ApiAuthError, api, setCsrfToken } from './api';
import { OrderMap } from './OrderMap';
import type {
  AdminMfaEnrollResponse,
  AdminOverview,
  AuthAuditLog,
  WalletSummary, Inbox,
  NotificationDeliveryLog,
  OrderDetail,
  PricingConfig,
  Refund,
  ReportsSummary,
  Settlement,
  ShopPurchase,
  UserSummary,
} from './types';

type TabKey = 'orders' | 'couriers' | 'pricing' | 'refunds' | 'reports' | 'wallet' | 'security';
type AuthPhase = 'checking' | 'login' | 'mfa_enroll' | 'mfa_verify' | 'mfa_recover' | 'authenticated';

function formatInr(paise: number): string {
  return `₹${(paise / 100).toFixed(2)}`;
}

function statusTone(status: string): string {
  switch (status) {
    case 'DELIVERED':
    case 'VERIFIED':
    case 'PROCESSED':
    case 'SETTLED':
    case 'AVAILABLE':
      return 'badge-ok';
    case 'PAYMENT_PENDING':
    case 'AWAITING_COURIER_ACCEPTANCE':
    case 'FINDING_COURIER':
    case 'REFUND_PENDING':
    case 'OFFER_PENDING':
    case 'REQUESTED':
      return 'badge-warn';
    case 'CANCELLED':
    case 'REFUNDED':
    case 'FAILED':
    case 'REJECTED':
    case 'OFFLINE':
      return 'badge-danger';
    default:
      return 'badge-info';
  }
}

export function App() {
  const [authPhase, setAuthPhase] = useState<AuthPhase>('checking');
  const [user, setUser] = useState<UserSummary | null>(null);
  const [email, setEmail] = useState('admin@onecart.local');
  const [password, setPassword] = useState('');
  const [mfaCode, setMfaCode] = useState('');
  const [recoveryCode, setRecoveryCode] = useState('');
  const [mfaEnrollData, setMfaEnrollData] = useState<AdminMfaEnrollResponse | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);
  const [loadingAuth, setLoadingAuth] = useState(false);
  const token = authPhase === 'authenticated' ? 'cookie-session' : null;
  const [auditLogs, setAuditLogs] = useState<AuthAuditLog[]>([]);
  const [newCourier, setNewCourier] = useState({ full_name: '', email: '', phone: '+91', password: '' });

  const [tab, setTab] = useState<TabKey>('orders');
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [selectedOrderId, setSelectedOrderId] = useState<number | null>(null);
  const [pricing, setPricing] = useState<PricingConfig | null>(null);
  const [pricingForm, setPricingForm] = useState({
    base_delivery_fee: '30.00',
    extra_shop_fee: '15.00',
    platform_fee_percent: '5.00',
    min_platform_fee: '10.00',
    tax_percent: '5.00',
    free_delivery_threshold: '999.00',
  });
  const [purchases, setPurchases] = useState<ShopPurchase[]>([]);
  const [refunds, setRefunds] = useState<Refund[]>([]);
  const [settlements, setSettlements] = useState<Settlement[]>([]);
  const [reports, setReports] = useState<ReportsSummary | null>(null);
  const [notifLogs, setNotifLogs] = useState<NotificationDeliveryLog[]>([]);
  const [wallet, setWallet] = useState<WalletSummary | null>(null);
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [queueFilter, setQueueFilter] = useState('ALL');
  const [selectedCourierId, setSelectedCourierId] = useState<string>('');
  const [forceReassign, setForceReassign] = useState(false);
  const [dispatchBusy, setDispatchBusy] = useState(false);
  const [dispatchFeedback, setDispatchFeedback] = useState<{
    tone: 'ok' | 'error';
    text: string;
  } | null>(null);
  const [adjustment, setAdjustment] = useState({ courier_id: '', amount_paise: '', reason: '', idempotency_key: crypto.randomUUID() });
  const [banner, setBanner] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    if (authPhase !== 'authenticated') return;
    try {
      const [ov, pr, pur, ref, setl, rep, logs, wal, notices, audit] = await Promise.all([
        api.getOverview(),
        api.getPricing(),
        api.getPurchases(),
        api.getRefunds(),
        api.getSettlements(),
        api.getReports(),
        api.getNotificationLogs(),
        api.wallet(),
        api.inbox(),
        api.getAuditLogs(),
      ]);
      setOverview(ov);
      setPricing(pr);
      setPurchases(pur);
      setRefunds(ref);
      setSettlements(setl);
      setReports(rep);
      setNotifLogs(logs);
      setWallet(wal);
      setInbox(notices);
      setAuditLogs(audit);
      setErrorMsg(null);
      setSelectedOrderId((prev) => {
        if (prev && ov.orders.some((o) => o.id === prev)) return prev;
        return ov.orders[0]?.id ?? null;
      });
    } catch (err) {
      if (err instanceof ApiAuthError && err.status === 401) {
        setCsrfToken(null);
        setUser(null);
        setOverview(null);
        setAuthPhase('login');
        setAuthError(
          err.reason === 'SESSION_SUPERSEDED'
            ? 'Your session ended because another device signed into this Admin account.'
            : err.message,
        );
      } else if (err instanceof ApiAuthError && err.status === 403 && err.reason === 'MFA_REQUIRED') {
        setAuthPhase('mfa_verify');
      } else {
        setErrorMsg(err instanceof Error ? err.message : String(err));
      }
    }
  }, [authPhase]);

  // Restore existing HttpOnly cookie session on page load (never uses localStorage bearer tokens).
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const profile = await api.me();
        if (!active) return;
        if (profile.role !== 'admin') {
          setAuthPhase('login');
          return;
        }
        setUser(profile);
        try {
          await api.getOverview();
          if (active) setAuthPhase('authenticated');
        } catch (err) {
          if (!active) return;
          if (err instanceof ApiAuthError && err.reason === 'MFA_REQUIRED') {
            if (!profile.mfa_enabled) {
              const enroll = await api.mfaEnroll();
              if (active) {
                setMfaEnrollData(enroll);
                setAuthPhase('mfa_enroll');
              }
            } else {
              setAuthPhase('mfa_verify');
            }
          } else {
            setAuthPhase('login');
          }
        }
      } catch {
        if (active) setAuthPhase('login');
      }
    })();
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (pricing) {
      setPricingForm({
        base_delivery_fee: pricing.base_delivery_fee,
        extra_shop_fee: pricing.extra_shop_fee,
        platform_fee_percent: pricing.platform_fee_percent,
        min_platform_fee: pricing.min_platform_fee,
        tax_percent: pricing.tax_percent,
        free_delivery_threshold: pricing.free_delivery_threshold,
      });
    }
  }, [pricing]);

  useEffect(() => {
    const list = overview?.couriers ?? [];
    if (list.length === 0) return;
    setSelectedCourierId((prev) => {
      if (prev && list.some((c) => String(c.id) === prev)) return prev;
      const free = list.find((c) => c.state === 'AVAILABLE' && c.is_available);
      return String((free ?? list[0]).id);
    });
  }, [overview?.couriers]);

  useEffect(() => {
    setDispatchFeedback(null);
    setForceReassign(false);
  }, [selectedOrderId]);

  useEffect(() => {
    if (authPhase !== 'authenticated') return;
    void loadAll();
    const timer = window.setInterval(() => {
      void loadAll();
    }, 5000);
    return () => window.clearInterval(timer);
  }, [authPhase, loadAll]);

  async function handleLogin(e: FormEvent) {
    e.preventDefault();
    setLoadingAuth(true);
    setAuthError(null);
    try {
      const res = await api.login(email, password);
      if (res.user.role !== 'admin') {
        await api.logout().catch(() => undefined);
        setAuthError('Admin account required for the Operations Console.');
        return;
      }
      setCsrfToken(res.csrf_token ?? null);
      setUser(res.user);
      setPassword('');
      if (res.mfa_enrollment_required) {
        const enroll = await api.mfaEnroll();
        setMfaEnrollData(enroll);
        setMfaCode('');
        setAuthPhase('mfa_enroll');
      } else if (res.mfa_required) {
        setMfaCode('');
        setAuthPhase('mfa_verify');
      } else {
        setAuthPhase('authenticated');
      }
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Login failed');
    } finally {
      setLoadingAuth(false);
    }
  }

  async function handleMfaConfirm(e: FormEvent) {
    e.preventDefault();
    setLoadingAuth(true);
    setAuthError(null);
    try {
      const res = await api.mfaConfirm(mfaCode.trim());
      setUser(res.user);
      setMfaCode('');
      setMfaEnrollData(null);
      setAuthPhase('authenticated');
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Invalid authenticator code');
    } finally {
      setLoadingAuth(false);
    }
  }

  async function handleMfaVerify(e: FormEvent) {
    e.preventDefault();
    setLoadingAuth(true);
    setAuthError(null);
    try {
      const res = await api.mfaVerify(mfaCode.trim());
      setUser(res.user);
      setMfaCode('');
      setAuthPhase('authenticated');
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Invalid authenticator or recovery code');
    } finally {
      setLoadingAuth(false);
    }
  }

  async function handleMfaRecover(e: FormEvent) {
    e.preventDefault();
    setLoadingAuth(true);
    setAuthError(null);
    try {
      const res = await api.mfaRecover(email, password, recoveryCode.trim());
      setCsrfToken(res.csrf_token ?? null);
      setUser(res.user);
      setPassword('');
      setRecoveryCode('');
      const enroll = await api.mfaEnroll();
      setMfaEnrollData(enroll);
      setMfaCode('');
      setAuthPhase('mfa_enroll');
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Recovery failed');
    } finally {
      setLoadingAuth(false);
    }
  }

  async function handleLogout() {
    await api.logout().catch(() => undefined);
    setCsrfToken(null);
    setUser(null);
    setOverview(null);
    setMfaEnrollData(null);
    setMfaCode('');
    setAuthError(null);
    setAuthPhase('login');
  }

  async function runAction(label: string, fn: () => Promise<unknown>) {
    try {
      await fn();
      setBanner(label);
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleAssignCourier(order: OrderDetail, autoAccept: boolean) {
    if (!token || !selectedCourierId) return;
    const courierId = Number(selectedCourierId);
    const target = (overview?.couriers ?? []).find((c) => c.id === courierId);
    setDispatchBusy(true);
    setDispatchFeedback(null);
    try {
      await api.assignCourier(token, order.id, {
        courier_id: courierId,
        force: forceReassign,
        auto_accept: autoAccept,
      });
      const text = autoAccept
        ? `Assigned Order #${order.id} directly to ${target?.full_name ?? `Courier #${courierId}`}.`
        : `Sent 120s delivery offer for Order #${order.id} to ${target?.full_name ?? `Courier #${courierId}`}.`;
      setDispatchFeedback({ tone: 'ok', text });
      setBanner(text);
      setErrorMsg(null);
      await loadAll();
    } catch (err) {
      const text = err instanceof Error ? err.message : String(err);
      setDispatchFeedback({ tone: 'error', text });
      setErrorMsg(text);
    } finally {
      setDispatchBusy(false);
    }
  }

  if (authPhase === 'checking') {
    return (
      <main className="login-page">
        <section className="login-card">
          <p className="eyebrow">OneCart OMS</p>
          <h1>Checking secure session...</h1>
        </section>
      </main>
    );
  }

  if (authPhase === 'mfa_enroll') {
    return (
      <main className="login-page">
        <section className="login-card">
          <p className="eyebrow">Mandatory Admin Security</p>
          <h1>Enroll TOTP Authenticator</h1>
          <p className="muted">
            Add this secret to Google Authenticator, Authy, or 1Password, save your
            single-use recovery codes, then confirm with a 6-digit code.
          </p>
          {mfaEnrollData && (
            <div className="hint-box stack">
              <div>
                <strong>Secret Key:</strong> <code>{mfaEnrollData.secret}</code>
              </div>
              <div className="small">
                <strong>URI:</strong> <code>{mfaEnrollData.otpauth_uri}</code>
              </div>
              <div>
                <strong>Save Recovery Codes (single-use):</strong>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6, marginTop: 6 }}>
                  {mfaEnrollData.recovery_codes.map((c) => (
                    <code key={c}>{c}</code>
                  ))}
                </div>
              </div>
            </div>
          )}
          <form onSubmit={handleMfaConfirm} className="stack">
            <label>
              <span>6-digit Authenticator Code</span>
              <input
                type="text"
                inputMode="numeric"
                pattern="[0-9]{6}"
                maxLength={6}
                placeholder="123456"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                required
              />
            </label>
            {authError && <p className="error-box">{authError}</p>}
            <button type="submit" className="btn btn-primary" disabled={loadingAuth}>
              {loadingAuth ? 'Confirming...' : 'Enable MFA & Enter Console'}
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => void handleLogout()}>
              Cancel & Sign Out
            </button>
          </form>
        </section>
      </main>
    );
  }

  if (authPhase === 'mfa_verify') {
    return (
      <main className="login-page">
        <section className="login-card">
          <p className="eyebrow">Admin Multi-Factor Verification</p>
          <h1>Enter Authenticator Code</h1>
          <p className="muted">
            Signed in as <strong>{user?.email}</strong>. Enter your 6-digit TOTP code
            or a single-use recovery code.
          </p>
          <form onSubmit={handleMfaVerify} className="stack">
            <label>
              <span>TOTP or Recovery Code</span>
              <input
                type="text"
                placeholder="123456 or ABCD-1234"
                value={mfaCode}
                onChange={(e) => setMfaCode(e.target.value)}
                required
              />
            </label>
            {authError && <p className="error-box">{authError}</p>}
            <button type="submit" className="btn btn-primary" disabled={loadingAuth}>
              {loadingAuth ? 'Verifying...' : 'Verify & Continue'}
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => void handleLogout()}>
              Sign Out
            </button>
          </form>
        </section>
      </main>
    );
  }

  if (authPhase === 'mfa_recover') {
    return (
      <main className="login-page">
        <section className="login-card">
          <p className="eyebrow">Auditable Admin Recovery</p>
          <h1>Reset MFA with Recovery Code</h1>
          <form onSubmit={handleMfaRecover} className="stack">
            <label>
              <span>Admin Email</span>
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            </label>
            <label>
              <span>Password</span>
              <input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            </label>
            <label>
              <span>Single-Use Recovery Code</span>
              <input type="text" placeholder="ABCD-1234" value={recoveryCode} onChange={(e) => setRecoveryCode(e.target.value)} required />
            </label>
            {authError && <p className="error-box">{authError}</p>}
            <button type="submit" className="btn btn-primary" disabled={loadingAuth}>
              {loadingAuth ? 'Recovering...' : 'Reset MFA & Re-enroll'}
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => { setAuthError(null); setAuthPhase('login'); }}>
              Back to Sign In
            </button>
          </form>
        </section>
      </main>
    );
  }

  if (authPhase !== 'authenticated') {
    return (
      <main className="login-page">
        <section className="login-card">
          <p className="eyebrow">OneCart OMS</p>
          <h1>Operations Console</h1>
          <p className="muted">
            Sign in with an individually provisioned Admin account. HttpOnly cookie session,
            CSRF protection, and mandatory TOTP MFA are enforced.
          </p>
          <form onSubmit={handleLogin} className="stack">
            <label>
              <span>Admin Email</span>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </label>
            <label>
              <span>Password</span>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </label>
            {authError && <p className="error-box">{authError}</p>}
            <button type="submit" className="btn btn-primary" disabled={loadingAuth}>
              {loadingAuth ? 'Signing in...' : 'Sign In to Admin Console'}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => { setAuthError(null); setAuthPhase('mfa_recover'); }}
            >
              Lost authenticator? Use recovery code
            </button>
          </form>
          <div className="hint-box">
            <strong>Demo Admin:</strong> <code>admin@onecart.local</code>
            <br />
            <span className="muted">API: {API_BASE_URL}</span>
          </div>
        </section>
      </main>
    );
  }

  const orders = overview?.orders ?? [];
  const selectedOrder: OrderDetail | null =
    orders.find((o) => o.id === selectedOrderId) ?? null;

  return (
    <div className="shell">
      <header className="topbar">
        <div>
          <span className="eyebrow">OneCart OMS · Live Operations (3s poll)</span>
          <h1>Admin Console</h1>
        </div>
        <div className="topbar-actions">
          <span className="muted">{user?.email ?? 'Admin'}</span>
          <button
            className="btn btn-secondary"
            onClick={() =>
              void runAction('Triggered dispatch cycle', () =>
                api.runDispatchOnce(token),
              )
            }
          >
            Run Dispatch Cycle
          </button>
          <button className="btn btn-secondary" onClick={() => void loadAll()}>
            Refresh
          </button>
          <button className="btn btn-ghost" onClick={handleLogout}>
            Sign Out
          </button>
        </div>
      </header>

      {banner && (
        <div className="banner-ok" onClick={() => setBanner(null)}>
          {banner}
        </div>
      )}
      {errorMsg && (
        <div className="error-box" onClick={() => setErrorMsg(null)}>
          {errorMsg}
        </div>
      )}

      {overview && (
        <section className="kpi-grid">
          <div className="kpi-card">
            <span>Total Orders</span>
            <strong>{overview.kpis.total_orders ?? 0}</strong>
          </div>
          <div className="kpi-card">
            <span>Payment Pending</span>
            <strong>{overview.kpis.payment_pending ?? 0}</strong>
          </div>
          <div className="kpi-card">
            <span>Finding Courier</span>
            <strong>{overview.kpis.finding_courier ?? 0}</strong>
          </div>
          <div className="kpi-card">
            <span>Awaiting Accept</span>
            <strong>{overview.kpis.awaiting_acceptance ?? 0}</strong>
          </div>
          <div className="kpi-card">
            <span>Active Delivery</span>
            <strong>{overview.kpis.active_delivery ?? 0}</strong>
          </div>
          <div className="kpi-card">
            <span>Delivered</span>
            <strong>{overview.kpis.delivered ?? 0}</strong>
          </div>
          <div className="kpi-card">
            <span>Cancelled / Refunded</span>
            <strong>{overview.kpis.cancelled_or_refunded ?? 0}</strong>
          </div>
          <div className="kpi-card">
            <span>Free Couriers</span>
            <strong>{overview.kpis.available_couriers ?? 0}</strong>
          </div>
        </section>
      )}

      <nav className="tabs">
        {(
          [
            ['orders', 'Orders & Operations'],
            ['couriers', 'Courier Fleet'],
            ['pricing', 'Pricing, Purchases & Settlements'],
            ['refunds', 'Refunds & Exceptions'],
            ['reports', 'Reports & Notifications'],
            ['wallet', 'Courier Wallet'],
            ['security', 'Security & Audit'],
          ] as [TabKey, string][]
        ).map(([key, label]) => (
          <button
            key={key}
            className={`tab ${tab === key ? 'tab-active' : ''}`}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </nav>

      {tab === 'orders' && (
        <div className="split-grid">
          <section className="panel">
            <h2>Order Queue ({orders.length})</h2>
            <label>Filter status <select value={queueFilter} onChange={e => setQueueFilter(e.target.value)}><option value="ALL">All orders</option>{Array.from(new Set(orders.map(o => o.status))).map(status => <option key={status}>{status}</option>)}</select></label>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>Customer</th>
                    <th>Total</th>
                    <th>Status</th>
                    <th>Payment</th>
                    <th>Courier</th>
                    <th>Pickups</th>
                  </tr>
                </thead>
                <tbody>
                  {orders.filter(o => queueFilter === "ALL" || o.status === queueFilter).map((o) => {
                    const picked = o.pickups.filter(
                      (p) => p.status === 'PICKED_UP',
                    ).length;
                    return (
                      <tr
                        key={o.id}
                        className={selectedOrder?.id === o.id ? 'row-selected' : ''}
                        onClick={() => setSelectedOrderId(o.id)}
                      >
                        <td>#{o.id}</td>
                        <td>{o.customer_name}</td>
                        <td>₹{o.total_amount}</td>
                        <td>
                          <span className={`badge ${statusTone(o.status)}`}>
                            {o.status_label}
                          </span>
                        </td>
                        <td>
                          <span
                            className={`badge ${statusTone(
                              o.payment?.status ?? 'PENDING',
                            )}`}
                          >
                            {o.payment?.status ?? 'N/A'}
                          </span>
                        </td>
                        <td>{o.courier_name ?? '—'}</td>
                        <td>{picked}/{o.pickups.length}</td>
                      </tr>
                    );
                  })}
                  {orders.filter(o => queueFilter === "ALL" || o.status === queueFilter).length === 0 && (
                    <tr>
                      <td colSpan={7} className="muted center">
                        No orders yet. Place a multi-location order from the Customer app.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel">
            {selectedOrder ? (
              <div className="stack">
                <div className="row-between">
                  <div>
                    <h2>
                      Order #{selectedOrder.id}{' '}
                      <span className={`badge ${statusTone(selectedOrder.status)}`}>
                        {selectedOrder.status_label}
                      </span>
                    </h2>
                    <p className="muted">
                      {selectedOrder.customer_name} · PIN {selectedOrder.delivery_pin} ·{' '}
                      {selectedOrder.delivery_address}
                    </p>
                  </div>
                </div>

                <div className="action-bar">
                  {selectedOrder.status === 'PAYMENT_PENDING' && (
                    <button
                      className="btn btn-primary"
                      onClick={() =>
                        void runAction(
                          `Reconciled payment for Order #${selectedOrder.id}`,
                          () => api.reconcilePayment(token, selectedOrder.id),
                        )
                      }
                    >
                      Reconcile Payment
                    </button>
                  )}
                  {(selectedOrder.status === 'FINDING_COURIER' ||
                    selectedOrder.status === 'AWAITING_COURIER_ACCEPTANCE') && (
                    <button
                      className="btn btn-secondary"
                      onClick={() =>
                        void runAction(
                          `Requeued Order #${selectedOrder.id}`,
                          () => api.requeueOrder(token, selectedOrder.id),
                        )
                      }
                    >
                      Requeue Dispatch
                    </button>
                  )}
                  {!['DELIVERED', 'CANCELLED', 'REFUNDED'].includes(
                    selectedOrder.status,
                  ) && (
                    <button
                      className="btn btn-danger"
                      onClick={() =>
                        void runAction(
                          `Cancelled Order #${selectedOrder.id}`,
                          () =>
                            api.cancelOrder(
                              token,
                              selectedOrder.id,
                              'Cancelled by operations admin',
                            ),
                        )
                      }
                    >
                      Cancel Order
                    </button>
                  )}
                  {selectedOrder.payment?.status === 'VERIFIED' &&
                    ['DELIVERED', 'CANCELLED', 'REFUND_PENDING'].includes(selectedOrder.status) && (
                      <button
                        className="btn btn-secondary"
                        onClick={() =>
                          void runAction(
                            `Processed full refund for Order #${selectedOrder.id}`,
                            () =>
                              api.processRefund(token, selectedOrder.id, {
                                refund_type: 'FULL',
                                reason: 'Admin full refund',
                                approve: true,
                              }),
                          )
                        }
                      >
                        Process Full Refund
                      </button>
                    )}
                </div>

                {['FINDING_COURIER', 'AWAITING_COURIER_ACCEPTANCE', 'COURIER_ACCEPTED'].includes(
                  selectedOrder.status,
                ) && (
                  <div className="detail-card dispatch-card">
                    <div className="row-between">
                      <h3>Dispatch to Delivery Person</h3>
                      <span className="muted small">
                        Attempts: {selectedOrder.dispatch_attempts}
                        {selectedOrder.courier_name
                          ? ` · Current: ${selectedOrder.courier_name}`
                          : ''}
                      </span>
                    </div>
                    {selectedOrder.active_offer && (
                      <p className="muted small" style={{ margin: '4px 0 8px' }}>
                        Active offer: <strong>{selectedOrder.active_offer.courier_name}</strong> ({selectedOrder.active_offer.status}) · Expires{' '}
                        {new Date(selectedOrder.active_offer.expires_at).toLocaleTimeString()}
                      </p>
                    )}
                    <label>
                      <span>Select Delivery Person</span>
                      <select
                        value={selectedCourierId}
                        onChange={(e) => {
                          setSelectedCourierId(e.target.value);
                          setDispatchFeedback(null);
                        }}
                        disabled={dispatchBusy || (overview?.couriers ?? []).length === 0}
                      >
                        {(overview?.couriers ?? []).length === 0 && (
                          <option value="">No couriers found</option>
                        )}
                        {(overview?.couriers ?? []).map((c) => (
                          <option key={c.id} value={String(c.id)}>
                            {c.full_name} — {c.state}
                            {c.active_order_id ? ` (Order #${c.active_order_id})` : ''}
                            {!c.is_available ? ' [Offline]' : ''}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="checkbox-inline">
                      <input
                        type="checkbox"
                        checked={forceReassign}
                        onChange={(e) => setForceReassign(e.target.checked)}
                        disabled={dispatchBusy}
                      />
                      <span>Force reassign (override busy / accepted courier)</span>
                    </label>
                    <div className="action-bar">
                      <button
                        className="btn btn-primary btn-sm"
                        disabled={dispatchBusy || !selectedCourierId}
                        onClick={() => void handleAssignCourier(selectedOrder, false)}
                      >
                        Send Offer (120s)
                      </button>
                      <button
                        className="btn btn-secondary btn-sm"
                        disabled={dispatchBusy || !selectedCourierId}
                        onClick={() => void handleAssignCourier(selectedOrder, true)}
                      >
                        Assign Directly
                      </button>
                      <button
                        className="btn btn-ghost btn-sm"
                        disabled={dispatchBusy}
                        onClick={() =>
                          void runAction(
                            `Triggered auto-dispatch cycle for Order #${selectedOrder.id}`,
                            () => api.runDispatchOnce(token),
                          )
                        }
                      >
                        Auto-Dispatch Now
                      </button>
                    </div>
                    {dispatchFeedback && (
                      <div
                        className={
                          dispatchFeedback.tone === 'ok' ? 'banner-ok' : 'error-box'
                        }
                      >
                        {dispatchFeedback.text}
                      </div>
                    )}
                  </div>
                )}

                <div className="detail-card">
                  <h3>Pricing Engine Breakdown</h3>
                  <div className="kv-grid">
                    <div>
                      <span>Items Subtotal</span>
                      <strong>₹{selectedOrder.items_subtotal}</strong>
                    </div>
                    <div>
                      <span>Delivery Fee</span>
                      <strong>₹{selectedOrder.delivery_fee}</strong>
                    </div>
                    <div>
                      <span>Platform Fee</span>
                      <strong>₹{selectedOrder.platform_fee}</strong>
                    </div>
                    <div>
                      <span>Tax</span>
                      <strong>₹{selectedOrder.tax_amount}</strong>
                    </div>
                    <div>
                      <span>Grand Total</span>
                      <strong>₹{selectedOrder.total_amount}</strong>
                    </div>
                  </div>
                </div>

                <div className="detail-card">
                  <h3>Pickup Stops, Checklists & Purchases</h3>
                  {selectedOrder.pickups.map((p) => (
                    <div key={p.id} className="pickup-box">
                      <div className="row-between">
                        <strong>{p.shop_name}</strong>
                        <span className={`badge ${statusTone(p.status)}`}>
                          {p.status}
                        </span>
                      </div>
                      <ul className="checklist">
                        {p.items.map((it) => (
                          <li key={it.id}>
                            <span>
                              {it.is_picked ? '☑' : '☐'} {it.product_name} ×{' '}
                              {it.quantity}
                            </span>
                            <span>₹{it.line_total}</span>
                          </li>
                        ))}
                      </ul>
                      {p.purchase && (
                        <p className="muted small">
                          Purchase: Est. ₹{p.purchase.estimated_amount} · Actual:{' '}
                          {p.purchase.actual_amount
                            ? `₹${p.purchase.actual_amount}`
                            : 'Pending'}{' '}
                          ({p.purchase.status})
                        </p>
                      )}
                    </div>
                  ))}
                </div>

                <div className="detail-card">
                  <h3>Tracking & OTP Status</h3>
                  <p className="small">
                    Tracking:{' '}
                    {selectedOrder.tracking.active ? 'ACTIVE' : 'INACTIVE'} ·
                    Last pos:{' '}
                    {selectedOrder.tracking.last_lat !== null &&
                    selectedOrder.tracking.last_lat !== undefined
                      ? `${selectedOrder.tracking.last_lat.toFixed(4)}, ${selectedOrder.tracking.last_lng?.toFixed(4)} (seq #${selectedOrder.tracking.last_location_seq})`
                      : 'None yet'}
                  </p>
                  <p className="small">
                    OTP: {selectedOrder.otp.issued ? 'Issued' : 'Not issued'} ·{' '}
                    {selectedOrder.otp.verified ? 'Verified' : 'Unverified'} ·{' '}
                    {selectedOrder.otp.consumed ? 'Consumed' : 'Active'} ·
                    Failed attempts: {selectedOrder.otp.failed_attempts}/
                    {selectedOrder.otp.max_attempts}
                  </p>
                </div>

                <div className="detail-card">
                  <h3>Live order map</h3>
                  <p>Last server update: {selectedOrder.tracking.last_location_at ? new Date(selectedOrder.tracking.last_location_at).toLocaleString() : 'Waiting for GPS'}</p>
                  <OrderMap order={selectedOrder} />
                  <p><a href={`https://www.openstreetmap.org/?mlat=${selectedOrder.delivery_lat}&mlon=${selectedOrder.delivery_lng}#map=15/${selectedOrder.delivery_lat}/${selectedOrder.delivery_lng}`} target="_blank" rel="noreferrer">Confirmed destination</a></p>
                  <h3>Scanned Documents ({selectedOrder.documents.length})</h3>
                  {selectedOrder.documents.length === 0 ? (
                    <p className="muted small">No scanned documents attached.</p>
                  ) : (
                    selectedOrder.documents.map((d) => (
                      <div key={d.id} className="row-between small doc-row">
                        <span>
                          [{d.doc_type}] {d.filename} ({d.ocr_status})
                        </span>
                        {d.verified_at ? (
                          <span className="badge badge-ok">Verified</span>
                        ) : (
                          <button
                            className="btn btn-secondary btn-sm"
                            onClick={() =>
                              void runAction(`Verified document #${d.id}`, () =>
                                api.verifyDocument(token, d.id),
                              )
                            }
                          >
                            Verify
                          </button>
                        )}
                      </div>
                    ))
                  )}
                </div>

                <div className="detail-card">
                  <h3>Audit Timeline</h3>
                  <ul className="timeline">
                    {selectedOrder.events.map((ev) => (
                      <li key={ev.id}>
                        <strong>{ev.event_type}</strong> — {ev.detail}
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            ) : (
              <p className="muted">Select an order to inspect details.</p>
            )}
          </section>
        </div>
      )}

      {tab === 'couriers' && (
        <section className="panel stack">
          <h2>Courier Fleet & Performance</h2>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Courier</th>
                  <th>Phone</th>
                  <th>State</th>
                  <th>Active Order</th>
                  <th>Offers (Acc / Total)</th>
                  <th>Acceptance %</th>
                  <th>Delivered</th>
                  <th>Payout</th>
                  <th>Availability</th>
                </tr>
              </thead>
              <tbody>
                {(overview?.couriers ?? []).map((c) => {
                  const perf = reports?.courier_performance.find(
                    (p) => p.courier_id === c.id,
                  );
                  return (
                    <tr key={c.id}>
                      <td>
                        {c.full_name}
                        <div className="muted small">{c.email}</div>
                      </td>
                      <td>{c.phone ?? '—'}</td>
                      <td>
                        <span className={`badge ${statusTone(c.state)}`}>
                          {c.state}
                        </span>
                      </td>
                      <td>
                        {c.active_order_id ? (
                          <button
                            className="btn btn-secondary btn-sm"
                            onClick={() => {
                              setSelectedOrderId(c.active_order_id ?? null);
                              setTab('orders');
                            }}
                          >
                            Order #{c.active_order_id}
                          </button>
                        ) : (
                          <span className="muted">Free</span>
                        )}
                      </td>
                      <td>
                        {perf
                          ? `${perf.offers_accepted} / ${perf.offers_total}`
                          : '0 / 0'}
                      </td>
                      <td>{perf ? `${perf.acceptance_rate_pct}%` : '0%'}</td>
                      <td>{perf?.deliveries_completed ?? 0}</td>
                      <td>₹{perf?.total_payout_inr ?? '0.00'}</td>
                      <td>
                        <button
                          className={`btn btn-sm ${
                            c.is_available ? 'btn-danger' : 'btn-primary'
                          }`}
                          onClick={() =>
                            void runAction(
                              `${c.full_name} is now ${
                                c.is_available ? 'offline' : 'online'
                              }`,
                              () =>
                                api.setCourierAvailability(
                                  token,
                                  c.id,
                                  !c.is_available,
                                ),
                            )
                          }
                        >
                          {c.is_available ? 'Set Offline' : 'Go Online'}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === 'pricing' && (
        <div className="split-grid">
          <section className="panel stack">
            <h2>Pricing Engine Configuration</h2>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                void runAction('Updated pricing engine configuration', () =>
                  api.updatePricing(token, {
                    base_delivery_fee: Number(pricingForm.base_delivery_fee),
                    extra_shop_fee: Number(pricingForm.extra_shop_fee),
                    platform_fee_percent: Number(
                      pricingForm.platform_fee_percent,
                    ),
                    min_platform_fee: Number(pricingForm.min_platform_fee),
                    tax_percent: Number(pricingForm.tax_percent),
                    free_delivery_threshold: Number(
                      pricingForm.free_delivery_threshold,
                    ),
                  }),
                );
              }}
            >
              <div className="form-grid">
                <label>
                  <span>Base Delivery Fee (₹)</span>
                  <input
                    value={pricingForm.base_delivery_fee}
                    onChange={(e) =>
                      setPricingForm({
                        ...pricingForm,
                        base_delivery_fee: e.target.value,
                      })
                    }
                  />
                </label>
                <label>
                  <span>Extra Shop Pickup Fee (₹)</span>
                  <input
                    value={pricingForm.extra_shop_fee}
                    onChange={(e) =>
                      setPricingForm({
                        ...pricingForm,
                        extra_shop_fee: e.target.value,
                      })
                    }
                  />
                </label>
                <label>
                  <span>Platform Fee (%)</span>
                  <input
                    value={pricingForm.platform_fee_percent}
                    onChange={(e) =>
                      setPricingForm({
                        ...pricingForm,
                        platform_fee_percent: e.target.value,
                      })
                    }
                  />
                </label>
                <label>
                  <span>Min Platform Fee (₹)</span>
                  <input
                    value={pricingForm.min_platform_fee}
                    onChange={(e) =>
                      setPricingForm({
                        ...pricingForm,
                        min_platform_fee: e.target.value,
                      })
                    }
                  />
                </label>
                <label>
                  <span>Tax (%)</span>
                  <input
                    value={pricingForm.tax_percent}
                    onChange={(e) =>
                      setPricingForm({
                        ...pricingForm,
                        tax_percent: e.target.value,
                      })
                    }
                  />
                </label>
                <label>
                  <span>Free Base Delivery Threshold (₹)</span>
                  <input
                    value={pricingForm.free_delivery_threshold}
                    onChange={(e) =>
                      setPricingForm({
                        ...pricingForm,
                        free_delivery_threshold: e.target.value,
                      })
                    }
                  />
                </label>
              </div>
              <button type="submit" className="btn btn-primary">
                Save Pricing Rules
              </button>
            </form>

            <h2>Shop Purchases ({purchases.length})</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>Shop</th>
                    <th>Est.</th>
                    <th>Actual</th>
                    <th>Variance</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {purchases.map((p) => (
                    <tr key={p.id}>
                      <td>#{p.order_id}</td>
                      <td>{p.shop_name}</td>
                      <td>₹{p.estimated_amount}</td>
                      <td>{p.actual_amount ? `₹${p.actual_amount}` : '—'}</td>
                      <td>
                        {p.variance_amount ? `₹${p.variance_amount}` : '—'}
                      </td>
                      <td>{p.status} {p.status === "APPROVAL_REQUIRED" && <button className="btn btn-secondary btn-sm" onClick={() => void runAction("Purchase exception approved", () => api.approvePurchase(token, p.id))}>Approve excess</button>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel stack">
            <h2>Order Settlements ({settlements.length})</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Order</th>
                    <th>Gross</th>
                    <th>Shop Cost</th>
                    <th>Courier</th>
                    <th>Net</th>
                    <th>Status</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {settlements.map((s) => (
                    <tr key={s.id}>
                      <td>#{s.order_id}</td>
                      <td>{formatInr(s.gross_customer_paise)}</td>
                      <td>{formatInr(s.shop_actual_cost_paise)}</td>
                      <td>{formatInr(s.courier_payout_paise)}</td>
                      <td>{formatInr(s.net_platform_paise)}</td>
                      <td>
                        <span className={`badge ${statusTone(s.status)}`}>
                          {s.status}
                        </span>
                      </td>
                      <td>
                        {s.status !== 'SETTLED' && (
                          <button
                            className="btn btn-secondary btn-sm"
                            onClick={() =>
                              void runAction(
                                `Settled Order #${s.order_id}`,
                                () => api.settleOrder(token, s.order_id),
                              )
                            }
                          >
                            Settle
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {tab === 'refunds' && (
        <div className="split-grid">
          <section className="panel stack">
            <h2>Refund Requests & History ({refunds.length})</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>Order</th>
                    <th>Type</th>
                    <th>Amount</th>
                    <th>Status</th>
                    <th>Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {refunds.map((r) => (
                    <tr key={r.id}>
                      <td>#{r.id}</td>
                      <td>#{r.order_id}</td>
                      <td>{r.refund_type}</td>
                      <td>{formatInr(r.amount_paise)}</td>
                      <td>
                        <span className={`badge ${statusTone(r.status)}`}>
                          {r.status}
                        </span>
                      </td>
                      <td>{r.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="panel stack">
            <h2>Recent Audit & Exception Log</h2>
            <ul className="timeline">
              {(overview?.exceptions ?? []).map((ev) => (
                <li key={ev.id}>
                  <strong>{ev.event_type}</strong> — {ev.detail}
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}

      {tab === 'wallet' && <section className="panel stack"><h2>Courier Wallet</h2>
        {wallet ? <><p>Pending {formatInr(wallet.pending_paise)} ? Held {formatInr(wallet.held_paise)} ? Settled {formatInr(wallet.settled_paise)}</p>
        <div className="table-wrap"><table><thead><tr><th>Courier</th><th>Order</th><th>Type</th><th>Amount</th><th>Status</th><th>Reason</th><th>Action</th></tr></thead><tbody>{wallet.transactions.map(entry => <tr key={entry.id}><td>#{entry.courier_id}</td><td>{entry.order_id ?? '?'}</td><td>{entry.kind}</td><td>{formatInr(entry.amount_paise)}</td><td>{entry.status}</td><td>{entry.reason}</td><td>{entry.status === 'PENDING' && <button className="btn btn-secondary btn-sm" onClick={() => void runAction('Wallet transaction settled', () => api.settleWallet(token, entry.id))}>Settle</button>}</td></tr>)}</tbody></table>{wallet.transactions.length === 0 && <p>No wallet transactions</p>}</div></> : <p>Loading wallet?</p>}
        <form onSubmit={e => {e.preventDefault(); void runAction('Adjustment recorded', async () => { await api.adjustment(token, {...adjustment, courier_id: Number(adjustment.courier_id), amount_paise: Number(adjustment.amount_paise)}); setAdjustment({courier_id: '', amount_paise: '', reason: '', idempotency_key: crypto.randomUUID()}); });}}><h3>Record audited adjustment</h3><input required type="number" placeholder="Courier ID" value={adjustment.courier_id} onChange={e => setAdjustment({...adjustment, courier_id: e.target.value})}/><input required type="number" placeholder="Signed amount (paise)" value={adjustment.amount_paise} onChange={e => setAdjustment({...adjustment, amount_paise: e.target.value})}/><input required placeholder="Reason" value={adjustment.reason} onChange={e => setAdjustment({...adjustment, reason: e.target.value})}/><button className="btn btn-primary">Record</button></form>
        </section>}
      {tab === 'reports' && <section className="panel stack"><h2>Admin Inbox ({inbox?.unread_count ?? 0} unread)</h2>{inbox?.items.length ? inbox.items.map(note => <article key={note.id}><strong>{note.title}</strong><p>{note.body} ? {new Date(note.created_at).toLocaleString()}</p>{!note.is_read && <button className="btn btn-secondary btn-sm" onClick={() => void runAction('Notification read', () => api.markRead(token, note.id))}>Mark read</button>}</article>) : <p>No notifications</p>}</section>}
      {tab === 'reports' && (
        <div className="split-grid">
          <section className="panel stack">
            <h2>Revenue & Order Reporting</h2>
            {reports && (
              <div className="kv-grid">
                <div>
                  <span>Gross Merchandise Value</span>
                  <strong>₹{reports.gmv_inr}</strong>
                </div>
                <div>
                  <span>Items Revenue</span>
                  <strong>₹{reports.items_revenue_inr}</strong>
                </div>
                <div>
                  <span>Delivery Charges</span>
                  <strong>₹{reports.delivery_fees_inr}</strong>
                </div>
                <div>
                  <span>Platform Fees</span>
                  <strong>₹{reports.platform_fees_inr}</strong>
                </div>
                <div>
                  <span>Tax Collected</span>
                  <strong>₹{reports.tax_collected_inr}</strong>
                </div>
                <div>
                  <span>Total Refunded</span>
                  <strong>₹{reports.refunds_total_inr}</strong>
                </div>
                <div>
                  <span>Purchase Variance</span>
                  <strong>₹{reports.purchase_variance_inr}</strong>
                </div>
                <div>
                  <span>Net Platform Revenue</span>
                  <strong>₹{reports.net_platform_revenue_inr}</strong>
                </div>
              </div>
            )}
          </section>

          <section className="panel stack">
            <h2>Multi-Channel Notification Logs (SMS · Push · WhatsApp)</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Channel</th>
                    <th>Recipient</th>
                    <th>Status</th>
                    <th>Preview</th>
                  </tr>
                </thead>
                <tbody>
                  {notifLogs.map((l) => (
                    <tr key={l.id}>
                      <td>
                        <span className="badge badge-info">{l.channel}</span>
                      </td>
                      <td>{l.recipient}</td>
                      <td>{l.status}</td>
                      <td className="small">{l.payload_preview}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
      {tab === 'security' && (
        <div className="split-grid">
          <section className="panel stack">
            <h2>Provision Approved Courier</h2>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                void runAction(`Provisioned courier ${newCourier.email}`, async () => {
                  await api.provisionCourier(newCourier);
                  setNewCourier({ full_name: '', email: '', phone: '+91', password: '' });
                });
              }}
            >
              <label>
                <span>Full Name</span>
                <input required value={newCourier.full_name} onChange={(e) => setNewCourier({ ...newCourier, full_name: e.target.value })} />
              </label>
              <label>
                <span>Email</span>
                <input type="email" required value={newCourier.email} onChange={(e) => setNewCourier({ ...newCourier, email: e.target.value })} />
              </label>
              <label>
                <span>Phone (E.164)</span>
                <input required value={newCourier.phone} onChange={(e) => setNewCourier({ ...newCourier, phone: e.target.value })} />
              </label>
              <label>
                <span>Temporary Password (min 8 chars)</span>
                <input type="password" minLength={8} required value={newCourier.password} onChange={(e) => setNewCourier({ ...newCourier, password: e.target.value })} />
              </label>
              <button type="submit" className="btn btn-primary">Provision Courier</button>
            </form>
            <hr />
            <h3>Account Controls (Immediate Session Revocation)</h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Courier</th><th>State</th><th>Actions</th></tr>
                </thead>
                <tbody>
                  {(overview?.couriers ?? []).map((c) => (
                    <tr key={c.id}>
                      <td>{c.full_name}<div className="small muted">{c.email}</div></td>
                      <td>{c.state}</td>
                      <td>
                        <div className="row-actions">
                          <button className="btn btn-danger btn-sm" onClick={() => void runAction(`Suspended ${c.full_name}`, () => api.updateUserStatus(c.id, 'SUSPENDED', 'Admin suspension'))}>Suspend</button>
                          <button className="btn btn-secondary btn-sm" onClick={() => void runAction(`Restored ${c.full_name}`, () => api.updateUserStatus(c.id, 'ACTIVE', 'Admin restore'))}>Restore</button>
                          <button className="btn btn-ghost btn-sm" onClick={() => void runAction(`Revoked sessions for ${c.full_name}`, () => api.revokeUserSessions(c.id))}>Revoke</button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel stack">
            <h2>Immutable Security Audit Log ({auditLogs.length})</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Event</th><th>Target</th><th>Detail</th><th>Time</th></tr>
                </thead>
                <tbody>
                  {auditLogs.map((a) => (
                    <tr key={a.id}>
                      <td><span className="badge badge-info">{a.event_type}</span></td>
                      <td>{a.target_user_id ? `#${a.target_user_id}` : '-'}</td>
                      <td className="small">{a.detail}</td>
                      <td className="small">{new Date(a.created_at).toLocaleString()}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
