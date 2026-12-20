import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';
import 'package:geolocator/geolocator.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';
import 'package:image_picker/image_picker.dart';
import 'package:url_launcher/url_launcher.dart';
import 'package:material_ui/material_ui.dart';
import 'api_client.dart';
import 'models.dart';
import 'mobile_push.dart';

class OneCartCourierApp extends StatelessWidget {
  const OneCartCourierApp({
    super.key,
    required this.apiBaseUrl,
    this.apiClient,
    this.enablePolling = true,
  });

  final String apiBaseUrl;
  final CourierApiClient? apiClient;
  final bool enablePolling;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'OneCart Courier',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorSchemeSeed: const Color(0xFF0D9488),
        scaffoldBackgroundColor: const Color(0xFFF3F6F9),
        useMaterial3: true,
      ),
      builder: (context, child) => _MobileViewportShell(
        child: child ?? const SizedBox.shrink(),
      ),
      home: CourierRootPage(
        apiBaseUrl: apiBaseUrl,
        apiClient: apiClient,
        enablePolling: enablePolling,
      ),
    );
  }
}

class _MobileViewportShell extends StatelessWidget {
  const _MobileViewportShell({required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        if (constraints.maxWidth <= 540) return child;
        final phoneHeight = (constraints.maxHeight - 28).clamp(0.0, 860.0);
        return Container(
          decoration: const BoxDecoration(
            gradient: LinearGradient(
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
              colors: [Color(0xFF042F2E), Color(0xFF0F172A), Color(0xFF064E3B)],
            ),
          ),
          alignment: Alignment.center,
          child: Container(
            width: 412,
            height: phoneHeight,
            decoration: BoxDecoration(
              color: const Color(0xFF090D16),
              borderRadius: BorderRadius.circular(42),
              border: Border.all(color: const Color(0xFF334155), width: 3.5),
              boxShadow: [
                BoxShadow(
                  color: const Color(0xFF14B8A6).withValues(alpha: 0.25),
                  blurRadius: 48,
                  spreadRadius: 2,
                  offset: const Offset(0, 18),
                ),
              ],
            ),
            padding: const EdgeInsets.all(8),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(34),
              child: Column(
                children: [
                  Container(
                    height: 28,
                    color: const Color(0xFF0F172A),
                    padding: const EdgeInsets.symmetric(horizontal: 18),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        const Text(
                          '9:41',
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: 12,
                            fontWeight: FontWeight.w700,
                            decoration: TextDecoration.none,
                          ),
                        ),
                        Container(
                          width: 78,
                          height: 14,
                          decoration: BoxDecoration(
                            color: Colors.black,
                            borderRadius: BorderRadius.circular(20),
                          ),
                        ),
                        const Row(
                          children: [
                            Icon(Icons.signal_cellular_alt,
                                size: 13, color: Colors.white),
                            SizedBox(width: 4),
                            Icon(Icons.wifi, size: 13, color: Colors.white),
                            SizedBox(width: 4),
                            Icon(Icons.battery_full,
                                size: 14, color: Colors.white),
                          ],
                        ),
                      ],
                    ),
                  ),
                  Expanded(child: child),
                  Container(
                    height: 16,
                    color: Colors.white,
                    alignment: Alignment.center,
                    child: Container(
                      width: 112,
                      height: 4,
                      decoration: BoxDecoration(
                        color: const Color(0xFFCBD5E1),
                        borderRadius: BorderRadius.circular(99),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

class CourierRootPage extends StatefulWidget {
  const CourierRootPage({
    super.key,
    required this.apiBaseUrl,
    this.apiClient,
    this.enablePolling = true,
  });

  final String apiBaseUrl;
  final CourierApiClient? apiClient;
  final bool enablePolling;

  @override
  State<CourierRootPage> createState() => _CourierRootPageState();
}

class _CourierRootPageState extends State<CourierRootPage> {
  late final CourierApiClient _api;
  final _emailCtrl = TextEditingController(text: 'courier1@onecart.local');
  final _passCtrl = TextEditingController(text: 'onecart-pass');
  final _otpCtrl = TextEditingController();

  CourierUser? _user;
  CourierWorkspace? _workspace;
  int _unreadCount = 0;
  List<NotificationEntry> _notifications = [];
  int _tabIndex = 0;
  bool _busy = false;
  String? _error;
  String? _notice;
  Timer? _pollTimer;
  final MobilePush _push = MobilePush();
  Timer? _countdownTimer;
  bool _gpsSending = false;
  String _gpsStatus = "GPS waiting for active delivery";
  Map<String, dynamic>? _wallet;
  String? _walletError;

  @override
  void initState() {
    super.initState();
    _api = widget.apiClient ?? CourierApiClient(baseUrl: widget.apiBaseUrl);
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    _countdownTimer?.cancel();
    _emailCtrl.dispose();
    _passCtrl.dispose();
    _otpCtrl.dispose();
    super.dispose();
  }

  void _startPolling() {
    _pollTimer?.cancel();
    _countdownTimer?.cancel();
    if (!widget.enablePolling) return;
    _pollTimer = Timer.periodic(const Duration(seconds: 3), (_) {
      if (_user != null && mounted) {
        unawaited(_refreshWorkspace());
        if (_tabIndex == 2) unawaited(_refreshWallet());
      }
    });
    _countdownTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      if (_workspace?.pendingOffer != null && mounted) {
        setState(() {});
      }
    });
  }

  Future<void> _login() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final user =
          await _api.login(_emailCtrl.text.trim(), _passCtrl.text.trim());
      _user = user;
      await _refreshWorkspace();
      _startPolling();
      if (_api.token != null) {
        unawaited(_push.connect(_api.baseUrl, _api.token!, () {
          if (mounted && _user != null) unawaited(_refreshWorkspace());
        }).catchError((Object e) {
          if (mounted) {
            setState(
                () => _notice = "Push unavailable; inbox remains available.");
          }
        }));
      }
    } catch (e) {
      setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _logout([String? reasonMessage]) {
    _pollTimer?.cancel();
    _countdownTimer?.cancel();
    unawaited(_push.disconnect().catchError((Object _) {}));
    unawaited(_api.logout().catchError((Object _) {}));
    setState(() {
      _user = null;
      _workspace = null;
      _notifications = [];
      _unreadCount = 0;
      _tabIndex = 0;
      if (reasonMessage != null) _error = reasonMessage;
    });
  }

  Future<void> _refreshWorkspace() async {
    try {
      final results = await Future.wait([
        _api.fetchWorkspace(),
        _api.fetchNotifications(),
      ]);
      if (!mounted) return;
      final ws = results[0] as CourierWorkspace;
      final notifs = results[1] as (int, List<NotificationEntry>);
      setState(() {
        _user = ws.courier;
        _workspace = ws;
        _unreadCount = notifs.$1;
        _notifications = notifs.$2;
        _error = null;
      });
      if (widget.enablePolling &&
          ws.activeOrder != null &&
          ws.activeAssignmentId != null) {
        unawaited(_sendGps(ws.activeOrder!, ws.activeAssignmentId!));
      }
    } catch (e) {
      if (!mounted) return;
      if (e is ApiException && e.statusCode == 401) {
        _logout(e.sessionSuperseded
            ? 'Signed out because your account signed in on another device.'
            : e.message);
        return;
      }
      setState(() => _error = "Offline or server unavailable: $e");
    }
  }

  Future<void> _runAction(String successMsg, Future<void> Function() fn) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await fn();
      await _refreshWorkspace();
      if (mounted) setState(() => _notice = successMsg);
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _sendGps(CourierOrder order, int assignmentId) async {
    if (_gpsSending) return;
    _gpsSending = true;
    try {
      var permission = await Geolocator.checkPermission();
      if (permission == LocationPermission.denied) {
        permission = await Geolocator.requestPermission();
      }
      if (permission == LocationPermission.denied ||
          permission == LocationPermission.deniedForever) {
        throw const ApiException('Location permission required');
      }
      final pos = await Geolocator.getCurrentPosition(
          locationSettings:
              const LocationSettings(timeLimit: Duration(seconds: 8)));
      if (_workspace?.activeAssignmentId != assignmentId) return;
      await _api.postLocation(
          orderId: order.id,
          assignmentId: assignmentId,
          lat: pos.latitude,
          lng: pos.longitude,
          seq: order.lastSeq + 1);
      if (mounted) {
        setState(() => _gpsStatus = 'GPS sent ${DateTime.now().toLocal()}');
      }
    } catch (e) {
      if (mounted) setState(() => _gpsStatus = 'GPS unavailable · $e');
    } finally {
      _gpsSending = false;
    }
  }

  Future<void> _navigate(String address, double? lat, double? lng) async {
    final dest = lat != null && lng != null ? '$lat,$lng' : address;
    final uri = Uri.https(
        'www.google.com', '/maps/dir/', {'api': '1', 'destination': dest});
    if (!await launchUrl(uri, mode: LaunchMode.externalApplication) &&
        mounted) {
      setState(() => _error = 'Navigation unavailable');
    }
  }

  Future<void> _refreshWallet() async {
    try {
      final data = await _api.wallet();
      if (mounted) {
        setState(() {
          _wallet = data;
          _walletError = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _walletError = e.toString());
    }
  }

  Widget _buildWalletTab() {
    final data = _wallet;
    String money(dynamic paise) =>
        'INR ${((paise as num? ?? 0) / 100).toStringAsFixed(2)}';
    return ListView(padding: const EdgeInsets.all(12), children: [
      const Text('Courier wallet',
          style: TextStyle(fontSize: 22, fontWeight: FontWeight.bold)),
      if (_walletError != null) Text('Offline / error: $_walletError'),
      TextButton(
          onPressed: _refreshWallet, child: const Text('Refresh wallet')),
      if (data == null)
        const Text('Loading wallet...')
      else ...[
        Text('Pending: ${money(data['pending_paise'])}'),
        Text('Held: ${money(data['held_paise'])}'),
        Text('Settled: ${money(data['settled_paise'])}'),
        if ((data['transactions'] as List).isEmpty)
          const Text('No wallet transactions yet'),
        for (final row in data['transactions'] as List)
          ListTile(
              title: Text('${row['kind']} · ${money(row['amount_paise'])}'),
              subtitle: Text(
                  '${row['status']} · Order ${row['order_id'] ?? "-"}\n${row['reason']} · ${row['created_at']}')),
      ]
    ]);
  }

  Future<void> _showPurchaseDialog(
      CourierOrder order, PickupTask pickup) async {
    final amountCtrl = TextEditingController(
      text: pickup.purchase?.actualAmount ??
          pickup.purchase?.estimatedAmount ??
          '0.00',
    );
    final receiptCtrl = TextEditingController(
      text: pickup.purchase?.receiptNumber ?? '',
    );
    String method = 'COMPANY_CARD';
    XFile? photo;

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setDlgState) => AlertDialog(
          shape:
              RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
          title: Text('Purchase · ${pickup.shopName}',
              style: const TextStyle(fontSize: 16)),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextField(
                controller: amountCtrl,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'Actual Amount (INR)',
                  border: OutlineInputBorder(),
                ),
              ),
              const SizedBox(height: 10),
              DropdownButtonFormField<String>(
                initialValue: method,
                decoration: const InputDecoration(
                  labelText: 'Payment Method',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(
                      value: 'COMPANY_CARD', child: Text('Company Card')),
                  DropdownMenuItem(
                      value: 'COURIER_CASH', child: Text('Courier Cash')),
                  DropdownMenuItem(value: 'UPI', child: Text('UPI')),
                  DropdownMenuItem(
                      value: 'PARTNER_CREDIT', child: Text('Partner Credit')),
                ],
                onChanged: (v) {
                  if (v != null) setDlgState(() => method = v);
                },
              ),
              const SizedBox(height: 10),
              TextField(
                controller: receiptCtrl,
                decoration: const InputDecoration(
                  labelText: 'Receipt Number (optional)',
                  border: OutlineInputBorder(),
                ),
              ),
              Wrap(children: [
                TextButton.icon(
                    onPressed: () async {
                      final picked = await ImagePicker().pickImage(
                          source: ImageSource.camera, imageQuality: 80);
                      if (picked != null) setDlgState(() => photo = picked);
                    },
                    icon: const Icon(Icons.camera_alt),
                    label: const Text('Take photo')),
                TextButton(
                    onPressed: () async {
                      final picked = await ImagePicker().pickImage(
                          source: ImageSource.gallery, imageQuality: 80);
                      if (picked != null) setDlgState(() => photo = picked);
                    },
                    child: const Text('Choose image'))
              ]),
              Text(
                photo?.name ??
                    'Photo optional — a digital receipt will be attached automatically if skipped.',
                style: const TextStyle(fontSize: 11, color: Color(0xFF475569)),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.of(ctx).pop(),
              child: const Text('Cancel'),
            ),
            FilledButton(
              style: FilledButton.styleFrom(
                backgroundColor: const Color(0xFF0F766E),
              ),
              onPressed: () async {
                final amount = double.tryParse(amountCtrl.text.trim());
                if (amount == null || amount <= 0) {
                  setState(() => _error = 'Enter a valid purchase amount (> 0).');
                  return;
                }
                Navigator.of(ctx).pop();
                await _runAction(
                  'Bill recorded (₹${amount.toStringAsFixed(2)}) — now check items & confirm pickup!',
                  () async {
                    final int docId;
                    if (photo != null) {
                      docId = await _api.scanReceiptPhoto(
                        order.id,
                        pickup.id,
                        photo!.name,
                        await photo!.readAsBytes(),
                      );
                    } else {
                      final receiptText = [
                        'OneCart Digital Shop Receipt',
                        'Order: #${order.id}',
                        'Stop: ${pickup.shopName}',
                        'Address: ${pickup.shopAddress}',
                        'Payment Method: $method',
                        'Receipt Ref: ${receiptCtrl.text.trim().isEmpty ? "AUTO-${order.id}-${pickup.id}" : receiptCtrl.text.trim()}',
                        'Items: ${pickup.items.map((it) => "${it.quantity} x ${it.productName} (${it.unit})").join(", ")}',
                        'Estimated Amount: INR ${pickup.purchase?.estimatedAmount ?? amount.toStringAsFixed(2)}',
                        'Actual Amount: INR ${amount.toStringAsFixed(2)}',
                        'Recorded At: ${DateTime.now().toUtc().toIso8601String()}',
                      ].join('\n');
                      docId = await _api.scanReceiptPhoto(
                        order.id,
                        pickup.id,
                        'receipt-order-${order.id}-stop-${pickup.id}.txt',
                        Uint8List.fromList(utf8.encode(receiptText)),
                      );
                    }
                    await _api.recordPurchase(
                      orderId: order.id,
                      pickupId: pickup.id,
                      actualAmount: amount,
                      paymentMethod: method,
                      receiptNumber: receiptCtrl.text.trim().isEmpty
                          ? 'AUTO-${order.id}-${pickup.id}'
                          : receiptCtrl.text.trim(),
                      documentId: docId,
                    );
                  },
                );
              },
              child: const Text('Save Bill & Receipt'),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_user == null) {
      return Scaffold(
        backgroundColor: Colors.white,
        body: Column(
          children: [
            Container(
              width: double.infinity,
              padding: const EdgeInsets.fromLTRB(24, 36, 24, 28),
              decoration: const BoxDecoration(
                gradient: LinearGradient(
                  colors: [Color(0xFF0F766E), Color(0xFF14B8A6)],
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                ),
                borderRadius:
                    BorderRadius.vertical(bottom: Radius.circular(28)),
              ),
              child: const Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  CircleAvatar(
                    radius: 26,
                    backgroundColor: Colors.white24,
                    child: Icon(Icons.delivery_dining_rounded,
                        color: Colors.white, size: 30),
                  ),
                  SizedBox(height: 14),
                  Text(
                    'OneCart Courier',
                    style: TextStyle(
                      color: Colors.white,
                      fontSize: 26,
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                  SizedBox(height: 4),
                  Text(
                    'Multi-shop pickups, live GPS,\nand OTP-verified handovers.',
                    style: TextStyle(color: Colors.white70, fontSize: 14),
                  ),
                ],
              ),
            ),
            Expanded(
              child: SingleChildScrollView(
                padding: const EdgeInsets.all(22),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    TextField(
                      controller: _emailCtrl,
                      decoration: InputDecoration(
                        labelText: 'Courier Email',
                        prefixIcon: const Icon(Icons.email_outlined),
                        border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(14)),
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      controller: _passCtrl,
                      obscureText: true,
                      decoration: InputDecoration(
                        labelText: 'Password',
                        prefixIcon: const Icon(Icons.lock_outline),
                        border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(14)),
                      ),
                    ),
                    const SizedBox(height: 12),
                    Wrap(
                      spacing: 8,
                      children: [
                        ActionChip(
                          avatar: const Icon(Icons.two_wheeler, size: 16),
                          label: const Text('Rohan (courier1)'),
                          onPressed: () {
                            _emailCtrl.text = 'courier1@onecart.local';
                            _passCtrl.text = 'onecart-pass';
                          },
                        ),
                        ActionChip(
                          avatar: const Icon(Icons.two_wheeler, size: 16),
                          label: const Text('Meera (courier2)'),
                          onPressed: () {
                            _emailCtrl.text = 'courier2@onecart.local';
                            _passCtrl.text = 'onecart-pass';
                          },
                        ),
                      ],
                    ),
                    if (_error != null) ...[
                      const SizedBox(height: 12),
                      Text(_error!, style: const TextStyle(color: Colors.red)),
                    ],
                    const SizedBox(height: 18),
                    FilledButton(
                      style: FilledButton.styleFrom(
                        padding: const EdgeInsets.symmetric(vertical: 15),
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(14)),
                      ),
                      onPressed: _busy ? null : _login,
                      child: Text(
                        _busy ? 'Going online...' : 'Sign In to Rider App',
                        style: const TextStyle(
                            fontSize: 15, fontWeight: FontWeight.w700),
                      ),
                    ),
                    const SizedBox(height: 14),
                    Text(
                      'Connected API: ${widget.apiBaseUrl}',
                      textAlign: TextAlign.center,
                      style: const TextStyle(
                          fontSize: 11, color: Color(0xFF64748B)),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ),
      );
    }

    final isOnline = _workspace?.courier.isAvailable ?? _user!.isAvailable;
    return Scaffold(
      body: Column(
        children: [
          Container(
            padding: const EdgeInsets.fromLTRB(16, 14, 10, 12),
            decoration: BoxDecoration(
              gradient: LinearGradient(
                colors: isOnline
                    ? [const Color(0xFF0F766E), const Color(0xFF0D9488)]
                    : [const Color(0xFF334155), const Color(0xFF475569)],
              ),
            ),
            child: Row(
              children: [
                CircleAvatar(
                  radius: 18,
                  backgroundColor: Colors.white24,
                  child: Icon(
                    isOnline ? Icons.two_wheeler : Icons.pause_circle_outline,
                    color: Colors.white,
                    size: 19,
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        _user!.fullName,
                        style: const TextStyle(
                          color: Colors.white,
                          fontWeight: FontWeight.bold,
                          fontSize: 14,
                        ),
                      ),
                      Text(
                        isOnline
                            ? 'ONLINE · Ready for 2-stop runs'
                            : 'OFFLINE · Duty paused',
                        style: const TextStyle(
                            color: Colors.white70, fontSize: 11),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: 'Refresh',
                  onPressed: _refreshWorkspace,
                  icon:
                      const Icon(Icons.refresh, color: Colors.white, size: 20),
                ),
                IconButton(
                  tooltip: 'Sign out',
                  onPressed: _logout,
                  icon: const Icon(Icons.logout, color: Colors.white, size: 20),
                ),
              ],
            ),
          ),
          if (_error != null)
            Container(
              width: double.infinity,
              color: Colors.red.shade50,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              child: Row(
                children: [
                  Expanded(
                    child: Text(_error!,
                        style:
                            const TextStyle(color: Colors.red, fontSize: 12)),
                  ),
                  InkWell(
                    onTap: () => setState(() => _error = null),
                    child: const Icon(Icons.close, size: 16, color: Colors.red),
                  ),
                ],
              ),
            ),
          if (_notice != null)
            Container(
              width: double.infinity,
              color: Colors.teal.shade50,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              child: Row(
                children: [
                  Expanded(
                    child: Text(_notice!,
                        style: TextStyle(
                            color: Colors.teal.shade900, fontSize: 12)),
                  ),
                  InkWell(
                    onTap: () => setState(() => _notice = null),
                    child: Icon(Icons.close,
                        size: 16, color: Colors.teal.shade900),
                  ),
                ],
              ),
            ),
          Expanded(
            child: IndexedStack(
              index: _tabIndex,
              children: [
                _buildWorkspaceTab(),
                _buildNotificationsTab(),
                if (_tabIndex == 2) _buildWalletTab() else const SizedBox(),
              ],
            ),
          ),
        ],
      ),
      bottomNavigationBar: NavigationBar(
        height: 64,
        selectedIndex: _tabIndex,
        onDestinationSelected: (i) {
          setState(() => _tabIndex = i);
          if (i == 2) unawaited(_refreshWallet());
        },
        destinations: [
          const NavigationDestination(
            icon: Icon(Icons.route_outlined),
            selectedIcon: Icon(Icons.route),
            label: 'Deliveries',
          ),
          NavigationDestination(
            icon: Badge(
              isLabelVisible: _unreadCount > 0,
              label: Text('$_unreadCount'),
              child: const Icon(Icons.notifications_outlined),
            ),
            label: 'Alerts',
          ),
          const NavigationDestination(
              icon: Icon(Icons.account_balance_wallet_outlined),
              label: 'Wallet'),
        ],
      ),
    );
  }

  Widget _buildWorkspaceTab() {
    final ws = _workspace;
    if (ws == null) {
      return const Center(child: CircularProgressIndicator());
    }
    final offer = ws.pendingOffer;
    final offerOrder = ws.pendingOfferOrder;
    final active = ws.activeOrder;

    return ListView(
      padding: const EdgeInsets.all(12),
      children: [
        Container(
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: const Color(0xFFE2E8F0)),
          ),
          child: Material(
              color: Colors.transparent,
              child: SwitchListTile(
                title: const Text(
                  'Duty Status',
                  style: TextStyle(fontWeight: FontWeight.bold, fontSize: 14),
                ),
                subtitle: Text(
                  ws.courier.isAvailable
                      ? 'Accepting incoming offers'
                      : 'Go online to receive dispatch offers',
                  style: const TextStyle(fontSize: 12),
                ),
                value: ws.courier.isAvailable,
                onChanged: _busy
                    ? null
                    : (v) => _runAction(
                          v ? 'You are now online' : 'You are now offline',
                          () => _api.updateAvailability(v),
                        ),
              )),
        ),
        const SizedBox(height: 12),
        if (offer != null && offerOrder != null)
          _buildPendingOfferCard(offer, offerOrder)
        else if (active != null && ws.activeAssignmentId != null)
          _buildActiveDeliveryCard(
              active, ws.activeAssignmentId!, ws.nextAction)
        else
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 34),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: const Color(0xFFE2E8F0)),
            ),
            child: Column(
              children: [
                CircleAvatar(
                  radius: 30,
                  backgroundColor: ws.courier.isAvailable
                      ? const Color(0xFFCCFBF1)
                      : const Color(0xFFF1F5F9),
                  child: Icon(
                    ws.courier.isAvailable
                        ? Icons.radar_rounded
                        : Icons.bedtime_outlined,
                    size: 32,
                    color: ws.courier.isAvailable
                        ? const Color(0xFF0F766E)
                        : const Color(0xFF64748B),
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  ws.courier.isAvailable
                      ? 'Scanning for nearby orders...'
                      : 'You are Offline',
                  style: const TextStyle(
                      fontWeight: FontWeight.bold, fontSize: 16),
                ),
                const SizedBox(height: 4),
                Text(
                  ws.courier.isAvailable
                      ? 'New 2-shop delivery offers will pop up here with a countdown.'
                      : 'Turn Duty Status ON when you are ready to deliver.',
                  textAlign: TextAlign.center,
                  style:
                      const TextStyle(fontSize: 12, color: Color(0xFF64748B)),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildPendingOfferCard(OfferSummary offer, CourierOrder order) {
    final remaining =
        offer.expiresAt.difference(DateTime.now().toUtc()).inSeconds;
    final secondsText = remaining > 0 ? '${remaining}s' : '0s';
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
          colors: [Color(0xFFFFFBEB), Color(0xFFFEF3C7)],
        ),
        borderRadius: BorderRadius.circular(18),
        border: Border.all(color: const Color(0xFFF59E0B), width: 1.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Expanded(
                child: Text(
                  'New Offer · Order #${order.id}',
                  style: const TextStyle(
                      fontWeight: FontWeight.w800, fontSize: 17),
                ),
              ),
              const SizedBox(width: 8),
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(
                  color: const Color(0xFFD97706),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Text(
                  secondsText,
                  style: const TextStyle(
                    color: Colors.white,
                    fontWeight: FontWeight.bold,
                    fontSize: 12,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          for (int i = 0; i < order.pickups.length; i++)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Row(
                children: [
                  const Icon(Icons.store, size: 15, color: Color(0xFF92400E)),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      'Stop ${i + 1}: ${order.pickups[i].shopName}',
                      style: const TextStyle(
                          fontSize: 13, fontWeight: FontWeight.w600),
                    ),
                  ),
                ],
              ),
            ),
          Row(
            children: [
              const Icon(Icons.location_on, size: 15, color: Color(0xFF0F766E)),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  'Dropoff: ${order.deliveryAddress} (${order.deliveryPin})',
                  style: const TextStyle(fontSize: 12),
                ),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Row(
            children: [
              Expanded(
                child: OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(12)),
                  ),
                  onPressed: _busy
                      ? null
                      : () => _runAction(
                            'Offer declined',
                            () => _api.declineOffer(offer.id),
                          ),
                  child: const Text('Decline'),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: FilledButton(
                  style: FilledButton.styleFrom(
                    backgroundColor: const Color(0xFF0F766E),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(12)),
                  ),
                  onPressed: _busy
                      ? null
                      : () => _runAction(
                            'Offer accepted! Head to shops.',
                            () => _api.acceptOffer(offer.id),
                          ),
                  child: const Text('Accept Offer',
                      style: TextStyle(fontWeight: FontWeight.bold)),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildActiveDeliveryCard(
    CourierOrder order,
    int assignmentId,
    String nextAction,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: const Color(0xFF0F172A),
            borderRadius: BorderRadius.circular(16),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Expanded(
                    child: Text('Active Order #${order.id}',
                        style: const TextStyle(
                          color: Colors.white,
                          fontWeight: FontWeight.bold,
                          fontSize: 16,
                        )),
                  ),
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
                    decoration: BoxDecoration(
                      color: const Color(0xFF14B8A6),
                      borderRadius: BorderRadius.circular(99),
                    ),
                    child: Text(
                      order.statusLabel,
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 11,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                'Customer: ${order.customerName}',
                style: const TextStyle(color: Colors.white70, fontSize: 12),
              ),
              Text(
                'Dropoff: ${order.deliveryAddress} (PIN ${order.deliveryPin})',
                style: const TextStyle(color: Colors.white70, fontSize: 12),
              ),
              const SizedBox(height: 10),
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                decoration: BoxDecoration(
                  color: Colors.white10,
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        order.lastLat != null
                            ? 'GPS #${order.lastSeq} · ${order.lastLocationAt ?? "unknown time"}'
                            : 'GPS ready — send initial ping',
                        style:
                            const TextStyle(color: Colors.white, fontSize: 11),
                      ),
                    ),
                    FilledButton.tonalIcon(
                      style: FilledButton.styleFrom(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 10, vertical: 6),
                      ),
                      onPressed:
                          _busy ? null : () => _sendGps(order, assignmentId),
                      icon: const Icon(Icons.my_location, size: 14),
                      label: const Text('Retry GPS',
                          style: TextStyle(fontSize: 11)),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 10),
        Builder(builder: (context) {
          final doneStops =
              order.pickups.where((p) => p.status == 'PICKED_UP').length;
          final totalStops = order.pickups.length;
          final String stepTitle;
          final String stepSub;
          if (nextAction.startsWith('ARRIVE_AT_SHOP:')) {
            stepTitle = 'Step 1 · Go to shop & tap "Reached shop"';
            stepSub = 'Customer will be notified as soon as you arrive.';
          } else if (nextAction.startsWith('RECORD_PURCHASE:')) {
            stepTitle = 'Step 2 · Tap "Purchase & Scan"';
            stepSub =
                'Enter the actual shop bill & attach receipt photo to unlock Confirm Pickup.';
          } else if (nextAction.startsWith('WAIT_FOR_PRICE_REVIEW:')) {
            stepTitle = 'Waiting for Admin approval';
            stepSub = 'Actual shop price is higher than estimate; Admin must approve.';
          } else if (nextAction.startsWith('CHECK_ITEMS:')) {
            stepTitle = 'Step 3 · Check all items collected';
            stepSub = 'Tick every item checkbox on the stop card below.';
          } else if (nextAction.startsWith('CONFIRM_PICKUP:')) {
            stepTitle = 'Step 4 · Tap "Confirm Pickup"';
            stepSub = 'Customer will see "$doneStops→${doneStops + 1} of $totalStops pickups completed".';
          } else if (nextAction == 'WAIT_FOR_CUSTOMER_PAYMENT') {
            stepTitle = 'Final bill sent to customer';
            stepSub =
                'Once customer pays ₹${order.totalAmount}, the 6-digit OTP unlocks for handover.';
          } else if (nextAction == 'VERIFY_OTP') {
            stepTitle = 'Step 5 · Enter Customer 6-digit OTP';
            stepSub =
                'Ask the customer for the OTP shown in their Orders tab, verify & Mark Delivered.';
          } else if (nextAction == 'MARK_DELIVERED') {
            stepTitle = 'Final Step · Tap "Mark Delivered"';
            stepSub = 'OTP verified! Complete handover to finish Order #${order.id}.';
          } else {
            stepTitle = nextAction.replaceAll('_', ' ');
            stepSub = 'Follow the stop card actions below.';
          }
          return Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: const Color(0xFFF0FDFA),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFF0F766E)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Icon(Icons.route_outlined,
                        color: Color(0xFF0F766E), size: 18),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        stepTitle,
                        style: const TextStyle(
                            fontWeight: FontWeight.w800,
                            fontSize: 13,
                            color: Color(0xFF134E4A)),
                      ),
                    ),
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 8, vertical: 2),
                      decoration: BoxDecoration(
                        color: const Color(0xFF0F766E),
                        borderRadius: BorderRadius.circular(99),
                      ),
                      child: Text(
                        '$doneStops/$totalStops Stops',
                        style: const TextStyle(
                            color: Colors.white,
                            fontSize: 10,
                            fontWeight: FontWeight.bold),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  stepSub,
                  style: const TextStyle(fontSize: 11, color: Color(0xFF115E59)),
                ),
              ],
            ),
          );
        }),
        const SizedBox(height: 6),
        Text(_gpsStatus, style: const TextStyle(fontSize: 11, color: Color(0xFF64748B))),
        if (order.deliveryLat != null && order.deliveryLng != null)
          SizedBox(
              height: 170,
              child: FlutterMap(
                  options: MapOptions(
                      initialCenter: LatLng(order.lastLat ?? order.deliveryLat!,
                          order.lastLng ?? order.deliveryLng!),
                      initialZoom: 12),
                  children: [
                    TileLayer(
                        urlTemplate:
                            'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
                        userAgentPackageName: 'com.onecart.courier'),
                    MarkerLayer(markers: [
                      Marker(
                          point: LatLng(order.deliveryLat!, order.deliveryLng!),
                          child: const Icon(Icons.location_on,
                              color: Colors.red, size: 32)),
                      if (order.lastLat != null && order.lastLng != null)
                        Marker(
                            point: LatLng(order.lastLat!, order.lastLng!),
                            child: const Icon(Icons.two_wheeler,
                                color: Colors.blue, size: 32)),
                      for (final p in order.pickups)
                        if (p.lat != null && p.lng != null)
                          Marker(
                              point: LatLng(p.lat!, p.lng!),
                              child: const Icon(Icons.store,
                                  color: Colors.green, size: 30))
                    ]),
                    const RichAttributionWidget(attributions: [
                      TextSourceAttribution('\u00a9 OpenStreetMap contributors')
                    ])
                  ])),
        TextButton.icon(
            onPressed: () => _navigate(
                order.deliveryAddress, order.deliveryLat, order.deliveryLng),
            icon: const Icon(Icons.directions),
            label: const Text('Navigate to destination')),
        for (int i = 0; i < order.pickups.length; i++)
          _buildPickupCard(order, order.pickups[i], i + 1),
        if (order.status == 'OUT_FOR_DELIVERY')
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: const Color(0xFFECFDF5),
              borderRadius: BorderRadius.circular(16),
              border: Border.all(color: const Color(0xFF10B981)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text(
                  'Customer Handover & Delivery OTP',
                  style: TextStyle(fontWeight: FontWeight.bold, fontSize: 15),
                ),
                const SizedBox(height: 8),
                OutlinedButton.icon(
                  onPressed: _busy
                      ? null
                      : () =>
                          _runAction('Uploaded proof of delivery', () async {
                            final photo = await ImagePicker().pickImage(
                                source: ImageSource.camera, imageQuality: 80);
                            if (photo == null) {
                              throw const ApiException(
                                  'Photo capture cancelled');
                            }
                            await _api.scanReceiptPhoto(order.id, 0, photo.name,
                                await photo.readAsBytes(),
                                docType: 'DELIVERY_POD');
                          }),
                  icon: const Icon(Icons.document_scanner_outlined, size: 18),
                  label: const Text('Scan Proof of Delivery (POD)'),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _otpCtrl,
                        keyboardType: TextInputType.number,
                        decoration: InputDecoration(
                          labelText: '6-digit Customer OTP',
                          filled: true,
                          fillColor: Colors.white,
                          isDense: true,
                          border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(10)),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    FilledButton(
                      onPressed: (_busy || order.otpVerified)
                          ? null
                          : () => _runAction(
                                'OTP verified on server!',
                                () => _api.verifyOtp(
                                    order.id, _otpCtrl.text.trim()),
                              ),
                      child:
                          Text(order.otpVerified ? 'Verified ✓' : 'Verify OTP'),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                FilledButton.icon(
                  style: FilledButton.styleFrom(
                    backgroundColor: const Color(0xFF059669),
                    padding: const EdgeInsets.symmetric(vertical: 12),
                  ),
                  onPressed: (_busy || !order.otpVerified)
                      ? null
                      : () => _runAction(
                            'Order #${order.id} delivered! You are free.',
                            () => _api.deliverOrder(order.id),
                          ),
                  icon: const Icon(Icons.done_all),
                  label: const Text('Mark Delivered',
                      style: TextStyle(fontWeight: FontWeight.bold)),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildPickupCard(CourierOrder order, PickupTask pickup, int stopNum) {
    final pickedCount = pickup.items.where((it) => it.isPicked).length;
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(
          color: pickup.status == 'PICKED_UP'
              ? const Color(0xFF10B981)
              : const Color(0xFFE2E8F0),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Expanded(
                child: Text(
                  'Stop $stopNum · ${pickup.shopName}',
                  style: const TextStyle(
                      fontWeight: FontWeight.bold, fontSize: 14),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: pickup.status == 'PICKED_UP'
                      ? const Color(0xFFD1FAE5)
                      : const Color(0xFFF1F5F9),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: Text(
                  pickup.status,
                  style: const TextStyle(
                      fontSize: 10, fontWeight: FontWeight.bold),
                ),
              ),
            ],
          ),
          Text(
            '${pickup.shopAddress} · Checklist $pickedCount/${pickup.items.length}',
            style: const TextStyle(fontSize: 11, color: Color(0xFF64748B)),
          ),
          const Divider(height: 14),
          for (final item in pickup.items)
            Material(
                color: Colors.transparent,
                child: CheckboxListTile(
                  dense: true,
                  contentPadding: EdgeInsets.zero,
                  title: Text(
                    '${item.productName} (${item.unit}) × ${item.quantity}',
                    style: const TextStyle(fontSize: 13),
                  ),
                  subtitle: Text('₹${item.lineTotal}',
                      style: const TextStyle(fontSize: 11)),
                  value: item.isPicked,
                  onChanged: (pickup.status == 'PICKED_UP' || _busy)
                      ? null
                      : (val) => _runAction(
                            'Updated checklist item',
                            () => _api.toggleChecklistItem(
                              orderId: order.id,
                              pickupId: pickup.id,
                              itemId: item.id,
                              isPicked: val ?? false,
                            ),
                          ),
                )),
          TextButton.icon(
              onPressed: () =>
                  _navigate(pickup.shopAddress, pickup.lat, pickup.lng),
              icon: const Icon(Icons.directions),
              label: const Text("Navigate to store")),
          if (pickup.purchase != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Text(
                'Purchase: Est. ₹${pickup.purchase!.estimatedAmount} · '
                '${pickup.purchase!.status} | Actual: ${pickup.purchase!.actualAmount != null ? "₹${pickup.purchase!.actualAmount}" : "Pending"}',
                style: const TextStyle(fontSize: 12, color: Color(0xFF475569)),
              ),
            ),
          if (pickup.status != 'PICKED_UP') ...[
            Builder(builder: (context) {
              final hasArrived =
                  pickup.status == 'ARRIVED' || pickup.status == 'PICKED_UP';
              final hasBill = pickup.purchase?.actualAmount != null;
              final allItemsChecked =
                  pickup.items.isNotEmpty && pickedCount == pickup.items.length;
              Widget pill(String text, bool done, bool active) => Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                    decoration: BoxDecoration(
                      color: done
                          ? const Color(0xFFD1FAE5)
                          : active
                              ? const Color(0xFFCCFBF1)
                              : const Color(0xFFF1F5F9),
                      borderRadius: BorderRadius.circular(99),
                      border: Border.all(
                        color: done
                            ? const Color(0xFF10B981)
                            : active
                                ? const Color(0xFF0F766E)
                                : const Color(0xFFCBD5E1),
                      ),
                    ),
                    child: Text(
                      done ? '✓ $text' : text,
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight:
                            (done || active) ? FontWeight.bold : FontWeight.w500,
                        color: done
                            ? const Color(0xFF065F46)
                            : active
                                ? const Color(0xFF115E59)
                                : const Color(0xFF64748B),
                      ),
                    ),
                  );
              return Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: [
                    pill('1 Reached', hasArrived, !hasArrived),
                    pill('2 Bill', hasBill, hasArrived && !hasBill),
                    pill('3 Items', allItemsChecked,
                        hasArrived && hasBill && !allItemsChecked),
                    pill('4 Confirm', false,
                        hasArrived && hasBill && allItemsChecked),
                  ],
                ),
              );
            }),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                if (pickup.status == 'PENDING')
                  FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFF0F766E),
                    ),
                    onPressed: _busy
                        ? null
                        : () => _runAction(
                            'Customer notified that you reached ${pickup.shopName}',
                            () => _api.arriveAtShop(order.id, pickup.id)),
                    icon: const Icon(Icons.storefront, size: 16),
                    label: const Text('1. Reached shop'),
                  ),
                if (pickup.status != 'PENDING' &&
                    pickup.purchase?.actualAmount == null)
                  FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFF0F766E),
                    ),
                    onPressed:
                        _busy ? null : () => _showPurchaseDialog(order, pickup),
                    icon: const Icon(Icons.receipt_long, size: 16),
                    label: const Text('2. Purchase & Scan',
                        style: TextStyle(fontSize: 12)),
                  )
                else
                  OutlinedButton.icon(
                    onPressed:
                        _busy ? null : () => _showPurchaseDialog(order, pickup),
                    icon: const Icon(Icons.receipt_long, size: 16),
                    label: const Text('Purchase & Scan',
                        style: TextStyle(fontSize: 12)),
                  ),
                if (pickup.status != 'PENDING' &&
                    pickup.purchase?.actualAmount != null &&
                    pickedCount == pickup.items.length)
                  FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFF0F766E),
                    ),
                    onPressed: _busy
                        ? null
                        : () => _runAction(
                              'Confirmed pickup from ${pickup.shopName}',
                              () => _api.confirmPickup(order.id, pickup.id),
                            ),
                    icon: const Icon(Icons.check_circle_outline, size: 16),
                    label: const Text('4. Confirm Pickup',
                        style: TextStyle(fontSize: 12)),
                  )
                else
                  OutlinedButton.icon(
                    onPressed: _busy
                        ? null
                        : () => _runAction(
                              'Confirmed pickup from ${pickup.shopName}',
                              () => _api.confirmPickup(order.id, pickup.id),
                            ),
                    icon: const Icon(Icons.check_circle_outline, size: 16),
                    label: const Text('Confirm Pickup',
                        style: TextStyle(fontSize: 12)),
                  ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildNotificationsTab() {
    if (_notifications.isEmpty) {
      return const Center(child: Text('No alerts yet.'));
    }
    return ListView.builder(
      padding: const EdgeInsets.all(12),
      itemCount: _notifications.length,
      itemBuilder: (context, idx) {
        final n = _notifications[idx];
        return Card(
          color: n.isRead ? Colors.white : const Color(0xFFF0FDFA),
          child: ListTile(
            title: Text(n.title,
                style:
                    const TextStyle(fontWeight: FontWeight.bold, fontSize: 13)),
            subtitle: Text(n.body, style: const TextStyle(fontSize: 12)),
            trailing: n.isRead
                ? const Icon(Icons.done_all, size: 16)
                : TextButton(
                    onPressed: () async {
                      await _api.markNotificationRead(n.id);
                      await _refreshWorkspace();
                    },
                    child: const Text('Read'),
                  ),
          ),
        );
      },
    );
  }
}
