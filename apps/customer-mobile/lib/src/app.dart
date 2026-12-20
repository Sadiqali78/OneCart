import 'dart:async';
import 'package:file_picker/file_picker.dart';
import 'package:cross_file/cross_file.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:geolocator/geolocator.dart';
import 'package:http/http.dart' as http;
import 'package:latlong2/latlong.dart';
import 'package:path_provider/path_provider.dart';
import 'package:razorpay_flutter/razorpay_flutter.dart';
import 'package:record/record.dart';
import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'api_client.dart';
import 'models.dart';
import 'mobile_push.dart';
import 'customer_auth.dart';

class OneCartCustomerApp extends StatelessWidget {
  const OneCartCustomerApp({
    super.key,
    required this.apiBaseUrl,
    this.apiClient,
    this.enablePolling = true,
  });

  final String apiBaseUrl;
  final CustomerApiClient? apiClient;
  final bool enablePolling;

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'OneCart Customer',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorSchemeSeed: const Color(0xFF5B3DF5),
        scaffoldBackgroundColor: const Color(0xFFF6F7FB),
        useMaterial3: true,
      ),
      builder: (context, child) => _MobileViewportShell(
        label: 'OneCart Customer App',
        accent: const Color(0xFF5B3DF5),
        child: child ?? const SizedBox.shrink(),
      ),
      home: CustomerRootPage(
        apiBaseUrl: apiBaseUrl,
        apiClient: apiClient,
        enablePolling: enablePolling,
      ),
    );
  }
}

class _MobileViewportShell extends StatelessWidget {
  const _MobileViewportShell({
    required this.label,
    required this.accent,
    required this.child,
  });

  final String label;
  final Color accent;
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
              colors: [Color(0xFF0F172A), Color(0xFF1E1B4B), Color(0xFF0F172A)],
            ),
          ),
          alignment: Alignment.center,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 412,
                height: phoneHeight,
                decoration: BoxDecoration(
                  color: const Color(0xFF090D16),
                  borderRadius: BorderRadius.circular(42),
                  border:
                      Border.all(color: const Color(0xFF334155), width: 3.5),
                  boxShadow: [
                    BoxShadow(
                      color: accent.withValues(alpha: 0.28),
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
            ],
          ),
        );
      },
    );
  }
}

class CustomerRootPage extends StatefulWidget {
  const CustomerRootPage({
    super.key,
    required this.apiBaseUrl,
    this.apiClient,
    this.enablePolling = true,
  });

  final String apiBaseUrl;
  final CustomerApiClient? apiClient;
  final bool enablePolling;

  @override
  State<CustomerRootPage> createState() => _CustomerRootPageState();
}

class _CustomerRootPageState extends State<CustomerRootPage> {
  late final CustomerApiClient _api;
  final _emailCtrl = TextEditingController();
  final _passCtrl = TextEditingController();
  final _phoneCtrl = TextEditingController(text: '+91');
  final _codeCtrl = TextEditingController();
  final _identity = CustomerAuth();
  bool _codeSent = false;
  bool _obscurePassword = true;
  bool _refreshing = false;
  int _sessionVersion = 0;
  DateTime? _resendAt;
  final _searchCtrl = TextEditingController();
  final _hotelSearchCtrl = TextEditingController();
  final _pinCtrl = TextEditingController(text: '641002');
  final _addrCtrl =
      TextEditingController(text: '128 DB Road, RS Puram, Coimbatore');

  static const Map<String, LatLng> _cityFallbackCoords = {
    'Coimbatore': LatLng(11.0168, 76.9558),
    'Bengaluru': LatLng(12.9716, 77.5946),
    'Chennai': LatLng(13.0827, 80.2707),
    'Madurai': LatLng(9.9252, 78.1198),
    'Hyderabad': LatLng(17.3850, 78.4867),
    'Kochi': LatLng(9.9312, 76.2673),
  };

  UserProfile? _user;
  bool _busy = false;
  bool _searching = false;
  bool _hotelSearching = false;
  String? _error;
  String? _hotelError;
  String? _notice;

  int _tabIndex = 0;
  int? _selectedShopId;
  List<ShopCatalog> _shops = [];
  CartSummary? _cart;
  AiSearchResult? _aiResult;
  HotelSearchResult? _hotelResult;
  bool _hotelCustomerFriendly = false;
  bool _hotelVegOnly = false;
  bool _hotelBudgetOnly = false;
  bool _hotelFamilyFriendly = false;
  bool _hotelOpenNow = false;
  double? _hotelMinRating;
  String _hotelSortBy = 'smart';
  int _hotelRequestSeq = 0;
  List<OrderDetail> _orders = [];
  int _unreadCount = 0;
  List<NotificationEntry> _notifications = [];
  Timer? _pollTimer;
  final MobilePush _push = MobilePush();
  final AudioRecorder _recorder = AudioRecorder();
  bool _recording = false;
  String _city = 'Coimbatore';
  LatLng? _confirmedPin;
  String? _checkoutKey, _checkoutFingerprint;
  Razorpay? _razorpay;
  int? _gatewayOrderId;
  bool _connected = true;

  @override
  void initState() {
    super.initState();
    _api = widget.apiClient ?? CustomerApiClient(baseUrl: widget.apiBaseUrl);
    if (widget.apiClient == null && CustomerAuth.configured) {
      unawaited(_restoreSession());
    }
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    unawaited(_push.disconnect().catchError((Object _) {}));
    unawaited(_recorder.dispose());
    _razorpay?.clear();
    _emailCtrl.dispose();
    _passCtrl.dispose();
    _phoneCtrl.dispose();
    _codeCtrl.dispose();
    _searchCtrl.dispose();
    _hotelSearchCtrl.dispose();
    _pinCtrl.dispose();
    _addrCtrl.dispose();
    super.dispose();
  }

  void _startPolling() {
    _pollTimer?.cancel();
    if (!widget.enablePolling) return;
    _pollTimer = Timer.periodic(const Duration(seconds: 3), (_) {
      if (_user != null && mounted) {
        unawaited(_refreshDynamicData());
      }
    });
  }

  Future<void> _login() async {
    if (_emailCtrl.text.trim().isEmpty || _passCtrl.text.isEmpty) {
      setState(() => _error = 'Enter your email and password.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final user = await _api.login(_emailCtrl.text.trim(), _passCtrl.text);
      await _finishSignIn(user);
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _finishSignIn(UserProfile user) async {
    if (!mounted) return;
    _sessionVersion++;
    setState(() {
      _user = user;
      _error = null;
      _notice = null;
      _codeSent = false;
    });
    _passCtrl.clear();
    _codeCtrl.clear();
    await _loadAll();
    if (!mounted || _user == null) return;
    _startPolling();
    if (_api.token != null) {
      unawaited(_push.connect(_api.baseUrl, _api.token!, () {
        if (mounted && _user != null) unawaited(_refreshDynamicData());
      }, tokenProvider: () async {
        final fresh = await _api.refreshedToken?.call();
        return fresh == null ? _api.token : 'firebase:$fresh';
      }).catchError((Object _) {
        if (mounted && _user != null) {
          setState(() => _notice =
              'Push is unavailable. Your updates are saved in Alerts.');
        }
      }));
    }
  }

  Future<void> _restoreSession() async {
    setState(() => _busy = true);
    try {
      final token = await _identity.currentToken();
      if (token != null) await _acceptIdentity(token);
    } catch (_) {
      if (mounted) {
        setState(() =>
            _error = 'Could not restore your session. Please sign in again.');
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _acceptIdentity(String token) async {
    final user = await _api.firebaseLogin(token);
    _api.refreshedToken = _identity.currentToken;
    await _finishSignIn(user);
  }

  Future<void> _providerLogin(Future<String> Function() authenticate) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await _acceptIdentity(await authenticate());
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _sendCode() async {
    final phone = _phoneCtrl.text.replaceAll(' ', '');
    if (!RegExp(r'^\+[1-9]\d{7,14}$').hasMatch(phone)) {
      setState(() => _error =
          'Enter your mobile number with country code, for example +919876543210.');
      return;
    }
    if (_resendAt != null && DateTime.now().isBefore(_resendAt!)) {
      setState(() =>
          _error = 'Please wait a minute before requesting another code.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await _identity.sendCode(
        phone,
        signedIn: (token) {
          if (mounted) {
            unawaited(_providerLogin(() async => token));
          }
        },
        codeSent: () {
          if (mounted && _user == null) {
            setState(() {
              _busy = false;
              _codeSent = true;
              _resendAt = DateTime.now().add(const Duration(minutes: 1));
            });
          }
        },
        failed: (message) {
          if (mounted) {
            setState(() {
              _busy = false;
              _error = message;
            });
          }
        },
      );
    } catch (e) {
      if (mounted) {
        setState(() {
          _busy = false;
          _error = e.toString();
        });
      }
    }
  }

  Future<void> _logout() async {
    _pollTimer?.cancel();
    _sessionVersion++;
    await _push.disconnect().catchError((Object _) {});
    await _api.logout().catchError((Object _) {});
    await _identity.signOut();
    _api.token = null;
    _api.refreshedToken = null;
    if (!mounted) return;
    setState(() {
      _user = null;
      _shops = [];
      _cart = null;
      _aiResult = null;
      _hotelResult = null;
      _hotelError = null;
      _hotelSearching = false;
      _hotelCustomerFriendly = false;
      _hotelVegOnly = false;
      _hotelBudgetOnly = false;
      _hotelFamilyFriendly = false;
      _hotelOpenNow = false;
      _hotelMinRating = null;
      _hotelSortBy = 'smart';
      _orders = [];
      _notifications = [];
      _unreadCount = 0;
      _tabIndex = 0;
      _error = null;
      _notice = null;
      _codeSent = false;
      _confirmedPin = null;
      _checkoutKey = null;
      _checkoutFingerprint = null;
      _searchCtrl.clear();
      _hotelSearchCtrl.clear();
      _codeCtrl.clear();
    });
  }

  Future<void> _loadAll() async {
    final session = _sessionVersion;
    try {
      final results = await Future.wait([
        _api.fetchCatalogShops(),
        _api.fetchCart(),
        _api.fetchOrders(),
        _api.fetchNotifications(),
      ]);
      if (!mounted || session != _sessionVersion || _user == null) return;
      final notifs = results[3] as (int, List<NotificationEntry>);
      setState(() {
        _shops = results[0] as List<ShopCatalog>;
        _cart = results[1] as CartSummary;
        _orders = results[2] as List<OrderDetail>;
        _unreadCount = notifs.$1;
        _notifications = notifs.$2;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    }
  }

  Future<void> _refreshDynamicData() async {
    if (_refreshing || _user == null) return;
    final session = _sessionVersion;
    _refreshing = true;
    try {
      final results = await Future.wait([
        _api.fetchOrders(),
        _api.fetchNotifications(),
      ]);
      if (!mounted || session != _sessionVersion || _user == null) return;
      final notifs = results[1] as (int, List<NotificationEntry>);
      setState(() {
        _connected = true;
        _orders = results[0] as List<OrderDetail>;
        _unreadCount = notifs.$1;
        _notifications = notifs.$2;
      });
    } catch (e) {
      if (mounted && session == _sessionVersion) {
        if (e is ApiException && e.statusCode == 401) {
          final msg = e.sessionSuperseded
              ? 'Signed out because your account signed in on another device.'
              : e.message;
          await _logout();
          if (mounted) {
            setState(() => _error = msg);
          }
        } else {
          setState(() => _connected = false);
        }
      }
    } finally {
      _refreshing = false;
    }
  }

  Future<void> _pickRequest() async {
    try {
      final result = await FilePicker.platform.pickFiles(
          type: FileType.custom,
          allowedExtensions: ['pdf', 'wav', 'mp3', 'm4a', 'ogg', 'webm'],
          withData: true);
      if (result == null || result.files.single.bytes == null) return;
      setState(() => _searching = true);
      final text = await _api.intake(
          result.files.single.name, result.files.single.bytes!);
      if (mounted) {
        setState(() {
          _searchCtrl.text = text;
          _aiResult = null;
          _notice = 'Review and edit the extracted request before searching.';
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _searching = false);
    }
  }

  Future<void> _recordVoice() async {
    try {
      if (!_recording) {
        if (!await _recorder.hasPermission()) {
          throw const ApiException('Microphone permission required');
        }
        final path = kIsWeb
            ? 'request.m4a'
            : '${(await getTemporaryDirectory()).path}/request.m4a';
        await _recorder.start(const RecordConfig(encoder: AudioEncoder.aacLc),
            path: path);
        if (mounted) setState(() => _recording = true);
      } else {
        final path = await _recorder.stop();
        if (mounted) {
          setState(() {
            _recording = false;
            _searching = true;
          });
        }
        if (path == null) return;
        final bytes = kIsWeb
            ? (await http.get(Uri.parse(path))).bodyBytes
            : await XFile(path).readAsBytes();
        final text = await _api.intake('request.m4a', bytes);
        if (mounted) {
          setState(() {
            _searchCtrl.text = text;
            _aiResult = null;
            _notice = 'Review and edit the transcript before searching.';
          });
        }
      }
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _searching = false);
    }
  }

  Future<void> _showPlaces() async {
    try {
      final zones = await _api.zones();
      if (!mounted) return;
      var city = zones.containsKey(_city) ? _city : zones.keys.first;
      var point = _confirmedPin ?? const LatLng(11.0168, 76.9558);
      final mapController = MapController();
      List<Map<String, dynamic>> places = [];
      String status = 'Select a place category or search nearby.';
      final query = TextEditingController();
      await showDialog<void>(
          context: context,
          builder: (ctx) => StatefulBuilder(
              builder: (ctx, change) => AlertDialog(
                      title: const Text(
                          'Discover places and confirm delivery pin'),
                      content: SizedBox(
                          width: 420,
                          child: SingleChildScrollView(
                              child: Column(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                DropdownButton<String>(
                                    value: city,
                                    items: zones.keys
                                        .map((name) => DropdownMenuItem(
                                            value: name, child: Text(name)))
                                        .toList(),
                                    onChanged: (v) {
                                      if (v != null) {
                                        change(() {
                                          city = v;
                                          places = [];
                                        });
                                      }
                                    }),
                                Text(
                                    'Serviceable PINs: ${(zones[city] as List).join(", ")}'),
                                TextField(
                                    controller: query,
                                    decoration: const InputDecoration(
                                        hintText:
                                            'Restaurant, grocery, pharmacy, petrol station...')),
                                Wrap(children: [
                                  TextButton(
                                      onPressed: () async {
                                        try {
                                          final result = await _api.places(
                                              city,
                                              query.text,
                                              point.latitude,
                                              point.longitude);
                                          change(() {
                                            places =
                                                List<Map<String, dynamic>>.from(
                                                    result['places']);
                                            status = result[
                                                        'provider_status'] ==
                                                    'available'
                                                ? 'Nearby places and partner stores'
                                                : 'Showing partner stores near your location';
                                          });
                                        } catch (e) {
                                          change(() => status = e.toString());
                                        }
                                      },
                                      child: const Text('Find places')),
                                  TextButton(
                                      onPressed: () async {
                                        try {
                                          var permission = await Geolocator
                                              .checkPermission();
                                          if (permission ==
                                              LocationPermission.denied) {
                                            permission = await Geolocator
                                                .requestPermission();
                                          }
                                          if (permission ==
                                                  LocationPermission.denied ||
                                              permission ==
                                                  LocationPermission
                                                      .deniedForever) {
                                            throw const ApiException(
                                                'Location permission required');
                                          }
                                          final pos = await Geolocator
                                              .getCurrentPosition();
                                          change(() => point = LatLng(
                                              pos.latitude, pos.longitude));
                                          mapController.move(point, 14);
                                        } catch (e) {
                                          change(() => status = e.toString());
                                        }
                                      },
                                      child: const Text('Current location'))
                                ]),
                                SizedBox(
                                    height: 210,
                                    child: FlutterMap(
                                        mapController: mapController,
                                        options: MapOptions(
                                            initialCenter: point,
                                            initialZoom: 12,
                                            onTap: (_, p) =>
                                                change(() => point = p)),
                                        children: [
                                          TileLayer(
                                              urlTemplate:
                                                  'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
                                              userAgentPackageName:
                                                  'com.onecart.customer'),
                                          MarkerLayer(markers: [
                                            Marker(
                                                point: point,
                                                child: const Icon(
                                                    Icons.location_on,
                                                    color: Colors.red,
                                                    size: 36)),
                                            for (final place in places)
                                              if (place['lat'] != null &&
                                                  place['lng'] != null)
                                                Marker(
                                                    point: LatLng(
                                                        (place['lat'] as num)
                                                            .toDouble(),
                                                        (place['lng'] as num)
                                                            .toDouble()),
                                                    child: const Icon(
                                                        Icons.store,
                                                        color: Colors.blue))
                                          ]),
                                          const RichAttributionWidget(
                                              attributions: [
                                                TextSourceAttribution(
                                                    '? OpenStreetMap contributors')
                                              ])
                                        ])),
                                Text(
                                    'Tap map to choose pin: ${point.latitude.toStringAsFixed(5)}, ${point.longitude.toStringAsFixed(5)}'),
                                Text(status),
                                for (final place in places)
                                  ListTile(
                                      title: Text('${place['name']}'),
                                      subtitle: Text(
                                          '${place['category']} - ${place['address']}\n${place['specialties'] ?? ''} - ${place['orderable'] == true ? "Catalog ordering" : "Discovery only"}')),
                              ]))),
                      actions: [
                        TextButton(
                            onPressed: () => Navigator.pop(ctx),
                            child: const Text('Cancel')),
                        FilledButton(
                            onPressed: () {
                              setState(() {
                                _confirmedPin = point;
                                _city = city;
                                _selectedShopId = null;
                                _aiResult = null;
                                _hotelResult = null;
                                _hotelError = null;
                                final pins =
                                    List<String>.from(zones[city] as List);
                                if (!pins.contains(_pinCtrl.text) &&
                                    pins.isNotEmpty) {
                                  _pinCtrl.text = pins.first;
                                }
                              });
                              Navigator.pop(ctx);
                            },
                            child: const Text('Confirm pin'))
                      ])));
      query.dispose();
      mapController.dispose();
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    }
  }

  Future<void> _runAiSearch([String? preset]) async {
    final session = _sessionVersion;
    final location = _confirmedPin;
    final q = (preset ?? _searchCtrl.text).trim();
    if (q.isEmpty) return;
    _searchCtrl.text = q;
    setState(() {
      _searching = true;
      _error = null;
    });
    try {
      final res = await _api.aiMultiStoreSearch(q,
          city: _city,
          deliveryPin: _confirmedPin == null ? null : _pinCtrl.text.trim(),
          lat: _confirmedPin?.latitude,
          lng: _confirmedPin?.longitude);
      if (mounted && session == _sessionVersion && location == _confirmedPin) {
        setState(() => _aiResult = res);
      }
    } catch (e) {
      if (mounted && session == _sessionVersion) {
        setState(() => _error = e.toString());
      }
    } finally {
      if (mounted && session == _sessionVersion) {
        setState(() => _searching = false);
      }
    }
  }

  LatLng _effectiveLocation() {
    return _confirmedPin ??
        _cityFallbackCoords[_city] ??
        const LatLng(11.0168, 76.9558);
  }

  Future<void> _runHotelSearch([String? preset]) async {
    final session = _sessionVersion;
    final reqSeq = ++_hotelRequestSeq;
    final q = (preset ?? _hotelSearchCtrl.text).trim();
    if (preset != null) {
      _hotelSearchCtrl.text = preset;
    }
    final coords = _effectiveLocation();
    setState(() {
      _hotelSearching = true;
      _hotelError = null;
    });
    try {
      final res = await _api.aiHotelSearch(
        query: q,
        city: _city,
        deliveryPin: _confirmedPin == null ? null : _pinCtrl.text.trim(),
        lat: coords.latitude,
        lng: coords.longitude,
        customerFriendly: _hotelCustomerFriendly,
        vegOnly: _hotelVegOnly,
        budgetOnly: _hotelBudgetOnly,
        familyFriendly: _hotelFamilyFriendly,
        openNow: _hotelOpenNow,
        minRating: _hotelMinRating,
        sortBy: _hotelSortBy,
      );
      if (mounted && session == _sessionVersion && reqSeq == _hotelRequestSeq) {
        setState(() => _hotelResult = res);
      }
    } catch (e) {
      if (mounted && session == _sessionVersion && reqSeq == _hotelRequestSeq) {
        setState(() => _hotelError = e.toString());
      }
    } finally {
      if (mounted && session == _sessionVersion && reqSeq == _hotelRequestSeq) {
        setState(() => _hotelSearching = false);
      }
    }
  }

  void _clearHotelFilters() {
    setState(() {
      _hotelCustomerFriendly = false;
      _hotelVegOnly = false;
      _hotelBudgetOnly = false;
      _hotelFamilyFriendly = false;
      _hotelOpenNow = false;
      _hotelMinRating = null;
      _hotelSortBy = 'smart';
    });
    unawaited(_runHotelSearch());
  }

  void _openHotelFinder([String? preset]) {
    setState(() => _tabIndex = 1);
    if (preset != null || (_hotelResult == null && !_hotelSearching)) {
      unawaited(_runHotelSearch(preset));
    }
  }

  Future<void> _applyAiBundle() async {
    final session = _sessionVersion;
    final result = _aiResult;
    if (result == null || result.suggestedBundle.isEmpty) return;
    final skippedNotes = result.clarifications;
    final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
                title: const Text("Review proposed basket"),
                content: SingleChildScrollView(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(result.suggestedBundle
                          .map((i) =>
                              "${i.shopName}: ${i.quantity} × ${i.productName} (₹${i.lineTotal})")
                          .join("\n")),
                      if (skippedNotes.isNotEmpty) ...[
                        const SizedBox(height: 12),
                        Container(
                          padding: const EdgeInsets.all(10),
                          decoration: BoxDecoration(
                            color: const Color(0xFFFFFBEB),
                            borderRadius: BorderRadius.circular(10),
                            border: Border.all(color: const Color(0xFFF59E0B)),
                          ),
                          child: Text(
                            "Skipped items needing clarification:\n• ${skippedNotes.join('\n• ')}",
                            style: const TextStyle(
                                fontSize: 12, color: Color(0xFF92400E)),
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                actions: [
                  TextButton(
                      onPressed: () => Navigator.pop(ctx, false),
                      child: const Text("Edit request")),
                  FilledButton(
                      onPressed: () => Navigator.pop(ctx, true),
                      child: Text(skippedNotes.isEmpty
                          ? "Confirm & Add to Cart"
                          : "Add Matched Items"))
                ]));
    if (confirmed != true || !mounted || session != _sessionVersion) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final latest = await _api.replaceBasket(result.suggestedBundle);
      if (mounted && session == _sessionVersion) {
        setState(() {
          _cart = latest;
          _notice =
              'Added ${result.suggestedBundle.length} item(s) to cart (${result.connectedShops.join(" + ")}). Tap the cart bar below to checkout!';
        });
      }
    } catch (e) {
      if (mounted && session == _sessionVersion) {
        setState(() => _error = e.toString());
      }
    } finally {
      if (mounted && session == _sessionVersion) {
        setState(() => _busy = false);
      }
    }
  }

  int _qtyInCart(int inventoryId) {
    for (final item in _cart?.items ?? []) {
      if (item.inventoryId == inventoryId) return item.quantity;
    }
    return 0;
  }

  Future<void> _setItemQty(int inventoryId, int nextQty) async {
    final session = _sessionVersion;
    setState(() => _error = null);
    try {
      final updated = await _api.updateCartItem(inventoryId, nextQty);
      if (mounted && session == _sessionVersion) {
        setState(() => _cart = updated);
      }
    } catch (e) {
      if (mounted && session == _sessionVersion) {
        setState(() => _error = e.toString());
      }
    }
  }

  Future<void> _openCheckoutSheet() async {
    final cart = _cart;
    if (cart == null) return;
    if (_confirmedPin == null) await _showPlaces();
    if (_confirmedPin == null || !mounted) return;
    final byShop = <String, List<CartItemEntry>>{};
    for (final item in cart.items) {
      byShop.putIfAbsent(item.shopName, () => []).add(item);
    }
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
      ),
      builder: (ctx) => Padding(
        padding: EdgeInsets.fromLTRB(
            20, 18, 20, 20 + MediaQuery.of(ctx).viewInsets.bottom),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  const Text(
                    'Review Checkout',
                    style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
                  ),
                  IconButton(
                    onPressed: () => Navigator.of(ctx).pop(),
                    icon: const Icon(Icons.close),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              for (final entry in byShop.entries) ...[
                Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(entry.key,
                        style: const TextStyle(fontWeight: FontWeight.bold))),
                for (final item in entry.value)
                  Padding(
                      padding: const EdgeInsets.symmetric(vertical: 3),
                      child: Row(children: [
                        Expanded(
                            child:
                                Text('${item.quantity} x ${item.productName}')),
                        Text('INR ${item.lineTotal}')
                      ])),
                Text(
                    'Store subtotal INR ${entry.value.fold<double>(0, (sum, item) => sum + (double.tryParse(item.lineTotal) ?? 0)).toStringAsFixed(2)}',
                    style: const TextStyle(fontSize: 12)),
              ],
              const Divider(height: 20),
              _feeRow('Items Subtotal', '₹${cart.pricing.itemsSubtotal}'),
              _feeRow(
                  'Multi-Shop Delivery Fee', '₹${cart.pricing.deliveryFee}'),
              _feeRow('Platform Fee', '₹${cart.pricing.platformFee}'),
              _feeRow('Tax (GST)', '₹${cart.pricing.taxAmount}'),
              const SizedBox(height: 6),
              _feeRow('Estimated total', '₹${cart.pricing.totalAmount}',
                  bold: true),
              const SizedBox(height: 8),
              const Text(
                  'No payment now. Your courier will record shop receipts and collect every item. You can then review and pay the final bill. Delivery and service fees shown here stay fixed.'),
              const SizedBox(height: 14),
              Text(
                  "Confirmed map pin: ${_confirmedPin!.latitude.toStringAsFixed(5)}, ${_confirmedPin!.longitude.toStringAsFixed(5)}"),
              Row(
                children: [
                  SizedBox(
                    width: 100,
                    child: TextField(
                      controller: _pinCtrl,
                      decoration: const InputDecoration(
                        labelText: 'PIN',
                        isDense: true,
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: TextField(
                      controller: _addrCtrl,
                      decoration: const InputDecoration(
                        labelText: 'Delivery Address',
                        isDense: true,
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 14),
              FilledButton.icon(
                style: FilledButton.styleFrom(
                  padding: const EdgeInsets.symmetric(vertical: 14),
                  shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(14)),
                ),
                onPressed: cart.canCheckout
                    ? () async {
                        Navigator.of(ctx).pop();
                        await _checkoutAndPromptPayment();
                      }
                    : null,
                icon: const Icon(Icons.lock_outline),
                label: Text(
                  cart.canCheckout
                      ? 'Place order · Pay after collection'
                      : 'Add at least one available item',
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _feeRow(String label, String value, {bool bold = false}) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          Text(
            label,
            style: TextStyle(
              fontSize: bold ? 15 : 13,
              fontWeight: bold ? FontWeight.bold : FontWeight.normal,
              color: bold ? Colors.black : const Color(0xFF475569),
            ),
          ),
          Text(
            value,
            style: TextStyle(
              fontSize: bold ? 16 : 13,
              fontWeight: bold ? FontWeight.bold : FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }

  String _localTime(String? value) {
    final time = DateTime.tryParse(value ?? '')?.toLocal();
    if (time == null) return 'Update received';
    return '${time.day}/${time.month} ${time.hour.toString().padLeft(2, '0')}:${time.minute.toString().padLeft(2, '0')}';
  }

  Future<void> _checkoutAndPromptPayment() async {
    final cart = _cart;
    if (cart == null || !cart.canCheckout) return;

    setState(() {
      _busy = true;
      _error = null;
      _notice = null;
    });
    try {
      final fingerprint =
          "${cart.items.map((i) => "${i.inventoryId}:${i.quantity}").join(",")}|${_pinCtrl.text}|${_addrCtrl.text}|$_confirmedPin";
      if (_checkoutFingerprint != fingerprint) {
        _checkoutFingerprint = fingerprint;
        _checkoutKey = 'cust-${DateTime.now().microsecondsSinceEpoch}';
      }
      final order = await _api.checkout(
        items: cart.items,
        deliveryPin: _pinCtrl.text.trim(),
        deliveryAddress: _addrCtrl.text.trim(),
        idempotencyKey: _checkoutKey!,
        deliveryLat: _confirmedPin!.latitude,
        deliveryLng: _confirmedPin!.longitude,
      );
      _checkoutKey = null;
      _checkoutFingerprint = null;
      await _loadAll();
      if (!mounted) return;
      setState(() {
        _tabIndex = 2;
        _notice =
            'Order #${order.id} placed. Follow each pickup here; your final bill comes after collection.';
      });
      if (order.canPay) await _showPaymentDialog(order);
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _showPaymentDialog(OrderDetail order) async {
    if (order.paymentKey != null && order.paymentKey != 'rzp_test_fixture') {
      if (kIsWeb) {
        setState(() =>
            _error = 'Open the Android app for Razorpay sandbox checkout.');
        return;
      }
      _razorpay?.clear();
      _razorpay = Razorpay();
      _gatewayOrderId = order.id;
      _razorpay!.on(Razorpay.EVENT_PAYMENT_SUCCESS,
          (PaymentSuccessResponse result) async {
        try {
          await _api.verifyGatewayPayment(_gatewayOrderId!, result.orderId!,
              result.paymentId!, result.signature!);
          await _loadAll();
        } catch (e) {
          if (mounted) setState(() => _error = e.toString());
        }
      });
      _razorpay!.on(Razorpay.EVENT_PAYMENT_ERROR,
          (PaymentFailureResponse result) {
        if (mounted) {
          setState(() => _error = result.message ?? 'Payment failed');
        }
      });
      _razorpay!.open({
        'key': order.paymentKey,
        'amount': order.amountPaise,
        'order_id': order.providerOrderId,
        'name': 'OneCart'
      });
      return;
    }
    await showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
        title: Text('Razorpay Checkout · #${order.id}'),
        content: Text(
          'Payable: ₹${order.totalAmount}\n\n'
          'Tap "Pay & Capture" to verify payment and dispatch a courier, or simulate an uncertain state.',
        ),
        actions: [
          TextButton(
            onPressed: () async {
              Navigator.of(ctx).pop();
              await _verifyPayment(order.id, 'uncertain');
            },
            child: const Text('Uncertain'),
          ),
          FilledButton(
            onPressed: () async {
              Navigator.of(ctx).pop();
              await _verifyPayment(order.id, 'captured');
            },
            child: const Text('Pay & Capture'),
          ),
        ],
      ),
    );
  }

  Future<void> _verifyPayment(int orderId, String outcome) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final updated = await _api.payWithTestFixture(
        orderId: orderId,
        simulatedOutcome: outcome,
      );
      await _loadAll();
      if (mounted) {
        setState(() {
          _notice =
              'Order #${updated.id}: ${updated.statusLabel} (${updated.paymentStatus ?? ''})';
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _cancelOrder(OrderDetail order) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final updated =
          await _api.cancelOrder(order.id, 'Cancelled from customer app');
      await _loadAll();
      if (mounted) {
        setState(
            () => _notice = 'Order #${updated.id}: ${updated.statusLabel}');
      }
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  String _friendlyError(String raw) {
    return raw
        .replaceFirst(RegExp(r'^Bad state:\s*'), '')
        .replaceFirst(RegExp(r'^Exception:\s*'), '')
        .trim();
  }

  Widget _buildEmailPasswordLoginSection({required bool isPrimary}) {
    final enableDemo = const bool.fromEnvironment('ENABLE_DEMO_LOGIN');
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!isPrimary)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 16),
            child: Text(
              'Or use your existing email account',
              textAlign: TextAlign.center,
            ),
          ),
        TextField(
          controller: _emailCtrl,
          keyboardType: TextInputType.emailAddress,
          textInputAction: TextInputAction.next,
          autofillHints: const [AutofillHints.username],
          decoration: InputDecoration(
            labelText: 'Customer Email',
            prefixIcon: const Icon(Icons.email_outlined),
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(14),
            ),
          ),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _passCtrl,
          obscureText: _obscurePassword,
          textInputAction: TextInputAction.done,
          onSubmitted: (_) {
            if (!_busy) unawaited(_login());
          },
          autofillHints: const [AutofillHints.password],
          decoration: InputDecoration(
            labelText: 'Password',
            prefixIcon: const Icon(Icons.lock_outline),
            suffixIcon: IconButton(
              tooltip: _obscurePassword ? 'Show password' : 'Hide password',
              icon: Icon(
                _obscurePassword
                    ? Icons.visibility_outlined
                    : Icons.visibility_off_outlined,
              ),
              onPressed: () =>
                  setState(() => _obscurePassword = !_obscurePassword),
            ),
            border: OutlineInputBorder(
              borderRadius: BorderRadius.circular(14),
            ),
          ),
        ),
        if (enableDemo) ...[
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              ActionChip(
                avatar: const Icon(Icons.person_outline, size: 16),
                label: const Text('Asha (customer1)'),
                onPressed: _busy
                    ? null
                    : () => setState(() {
                          _emailCtrl.text = 'customer1@onecart.local';
                          _passCtrl.text = 'onecart-pass';
                          _error = null;
                          _notice =
                              'Demo account filled — tap Sign In & Browse Stores.';
                        }),
              ),
              ActionChip(
                avatar: const Icon(Icons.person_outline, size: 16),
                label: const Text('Vikram (customer2)'),
                onPressed: _busy
                    ? null
                    : () => setState(() {
                          _emailCtrl.text = 'customer2@onecart.local';
                          _passCtrl.text = 'onecart-pass';
                          _error = null;
                          _notice =
                              'Demo account filled — tap Sign In & Browse Stores.';
                        }),
              ),
            ],
          ),
        ],
        const SizedBox(height: 16),
        FilledButton(
          style: FilledButton.styleFrom(
            padding: const EdgeInsets.symmetric(vertical: 15),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(14),
            ),
          ),
          onPressed: _busy ? null : _login,
          child: Text(
            _busy ? 'Signing in...' : 'Sign In & Browse Stores',
            style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
          ),
        ),
      ],
    );
  }

  Widget _buildFirebaseAuthSection({required bool configured}) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (!configured) ...[
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 16),
            child: Row(
              children: [
                Expanded(child: Divider()),
                Padding(
                  padding: EdgeInsets.symmetric(horizontal: 10),
                  child: Text(
                    'Google & Mobile OTP',
                    style: TextStyle(fontSize: 12, color: Color(0xFF64748B)),
                  ),
                ),
                Expanded(child: Divider()),
              ],
            ),
          ),
          Container(
            padding: const EdgeInsets.all(10),
            margin: const EdgeInsets.only(bottom: 12),
            decoration: BoxDecoration(
              color: const Color(0xFFFFFBEB),
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: const Color(0xFFFDE68A)),
            ),
            child: const Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Icon(Icons.info_outline, size: 16, color: Color(0xFFB45309)),
                SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'Google & Mobile OTP require Firebase setup (see docs/customer-app-setup.md). Sign in with Email & Password above to continue.',
                    style: TextStyle(fontSize: 11, color: Color(0xFF92400E)),
                  ),
                ),
              ],
            ),
          ),
        ],
        OutlinedButton.icon(
          onPressed: !configured || _busy
              ? null
              : () => _providerLogin(_identity.google),
          icon: const Icon(Icons.account_circle_outlined),
          label: Text(
            configured
                ? 'Continue with Google'
                : 'Continue with Google (Setup required)',
          ),
        ),
        const SizedBox(height: 12),
        TextField(
          controller: _phoneCtrl,
          enabled: configured && !_busy && !_codeSent,
          keyboardType: TextInputType.phone,
          autofillHints: const [AutofillHints.telephoneNumber],
          decoration: const InputDecoration(
            labelText: 'Mobile number with country code',
            border: OutlineInputBorder(),
          ),
        ),
        if (configured && _codeSent) ...[
          const SizedBox(height: 12),
          TextField(
            controller: _codeCtrl,
            keyboardType: TextInputType.number,
            autofillHints: const [AutofillHints.oneTimeCode],
            maxLength: 6,
            decoration: const InputDecoration(
              labelText: '6-digit SMS code',
              border: OutlineInputBorder(),
            ),
          ),
          FilledButton(
            onPressed: _busy
                ? null
                : () {
                    if (!RegExp(r'^\d{6}$').hasMatch(_codeCtrl.text.trim())) {
                      setState(() =>
                          _error = 'Enter the 6-digit code from your SMS.');
                      return;
                    }
                    unawaited(_providerLogin(
                        () => _identity.verifyCode(_codeCtrl.text.trim())));
                  },
            child: const Text('Verify mobile & continue'),
          ),
          TextButton(
            onPressed: _busy
                ? null
                : () => setState(() {
                      _codeSent = false;
                      _codeCtrl.clear();
                    }),
            child: const Text('Change number or resend code'),
          ),
        ] else
          Padding(
            padding: const EdgeInsets.only(top: 10),
            child: FilledButton(
              onPressed: !configured || _busy ? null : _sendCode,
              child: Text(
                configured
                    ? 'Send verification code'
                    : 'Send verification code (Setup required)',
              ),
            ),
          ),
        const SizedBox(height: 6),
        const Text(
          'By continuing with mobile, you agree to receive a verification SMS. Google processes your number for abuse prevention.',
          style: TextStyle(fontSize: 11, color: Color(0xFF64748B)),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_user == null) {
      final firebaseReady = CustomerAuth.configured;
      return Scaffold(
        backgroundColor: Colors.white,
        body: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Container(
                width: double.infinity,
                padding: const EdgeInsets.fromLTRB(24, 24, 24, 22),
                decoration: const BoxDecoration(
                  gradient: LinearGradient(
                    colors: [Color(0xFF5B3DF5), Color(0xFF8B5CF6)],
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
                      radius: 24,
                      backgroundColor: Colors.white24,
                      child: Icon(Icons.shopping_bag_rounded,
                          color: Colors.white, size: 26),
                    ),
                    SizedBox(height: 12),
                    Text(
                      'OneCart',
                      style: TextStyle(
                        color: Colors.white,
                        fontSize: 28,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                    SizedBox(height: 4),
                    Text(
                      'AI-connected multi-store shopping,\none fast combined delivery.',
                      style: TextStyle(color: Colors.white70, fontSize: 14),
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.all(22),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Text(
                      'Welcome to OneCart',
                      style:
                          TextStyle(fontSize: 22, fontWeight: FontWeight.w700),
                    ),
                    const SizedBox(height: 6),
                    const Text(
                      'Shop nearby. Follow every pickup. Pay after collection.',
                    ),
                    const SizedBox(height: 14),
                    if (_error != null) ...[
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 12, vertical: 10),
                        decoration: BoxDecoration(
                          color: Colors.red.shade50,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: Colors.red.shade200),
                        ),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Icon(Icons.error_outline,
                                size: 18, color: Colors.red.shade700),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                _friendlyError(_error!),
                                style: TextStyle(
                                  color: Colors.red.shade900,
                                  fontSize: 12,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                            InkWell(
                              onTap: () => setState(() => _error = null),
                              child: Icon(Icons.close,
                                  size: 16, color: Colors.red.shade700),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 12),
                    ],
                    if (_notice != null) ...[
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 12, vertical: 8),
                        decoration: BoxDecoration(
                          color: Colors.green.shade50,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: Colors.green.shade200),
                        ),
                        child: Row(
                          children: [
                            Icon(Icons.check_circle_outline,
                                size: 16, color: Colors.green.shade700),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                _notice!,
                                style: TextStyle(
                                  color: Colors.green.shade900,
                                  fontSize: 12,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 12),
                    ],
                    if (_busy) ...[
                      const LinearProgressIndicator(),
                      const SizedBox(height: 12),
                    ],
                    if (firebaseReady) ...[
                      _buildFirebaseAuthSection(configured: true),
                      _buildEmailPasswordLoginSection(isPrimary: false),
                    ] else ...[
                      _buildEmailPasswordLoginSection(isPrimary: true),
                      _buildFirebaseAuthSection(configured: false),
                    ],
                    const SizedBox(height: 14),
                    const Text(
                      'Your order updates will appear in Alerts after sign-in.',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 11, color: Color(0xFF64748B)),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      );
    }

    final cart = _cart;
    return Scaffold(
      body: Column(
        children: [
          Container(
            padding: const EdgeInsets.fromLTRB(16, 14, 10, 12),
            decoration: const BoxDecoration(
              gradient: LinearGradient(
                colors: [Color(0xFF5B3DF5), Color(0xFF7C3AED)],
              ),
            ),
            child: Row(
              children: [
                const CircleAvatar(
                  radius: 18,
                  backgroundColor: Colors.white24,
                  child: Icon(Icons.location_on, color: Colors.white, size: 18),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Deliver to PIN ${_pinCtrl.text}',
                        style: const TextStyle(
                          color: Colors.white,
                          fontWeight: FontWeight.bold,
                          fontSize: 14,
                        ),
                      ),
                      Text(
                        '${_user!.fullName} · Nearby stores',
                        style: const TextStyle(
                            color: Colors.white70, fontSize: 11),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: 'Refresh',
                  onPressed: _loadAll,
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
              color: Colors.green.shade50,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
              child: Row(
                children: [
                  Expanded(
                    child: Text(_notice!,
                        style: TextStyle(
                            color: Colors.green.shade900, fontSize: 12)),
                  ),
                  InkWell(
                    onTap: () => setState(() => _notice = null),
                    child: Icon(Icons.close,
                        size: 16, color: Colors.green.shade900),
                  ),
                ],
              ),
            ),
          Expanded(
            child: IndexedStack(
              index: _tabIndex,
              children: [
                _buildShopHomeTab(),
                _buildHotelsTab(),
                _buildOrdersTab(),
                _buildNotificationsTab(),
              ],
            ),
          ),
          if ((_tabIndex == 0 || _tabIndex == 1) &&
              cart != null &&
              cart.items.isNotEmpty)
            Container(
              margin: const EdgeInsets.fromLTRB(12, 4, 12, 8),
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(
                color: const Color(0xFF1E1B4B),
                borderRadius: BorderRadius.circular(16),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: 0.16),
                    blurRadius: 10,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${cart.items.length} item(s) · ${cart.shopCount} stores ${cart.canCheckout ? "✓" : ""}',
                          style: const TextStyle(
                              color: Colors.white70, fontSize: 11),
                        ),
                        Text(
                          'Estimate ₹${cart.pricing.totalAmount} incl. fees',
                          style: const TextStyle(
                            color: Colors.white,
                            fontWeight: FontWeight.bold,
                            fontSize: 15,
                          ),
                        ),
                      ],
                    ),
                  ),
                  FilledButton(
                    style: FilledButton.styleFrom(
                      backgroundColor: cart.canCheckout
                          ? const Color(0xFF10B981)
                          : const Color(0xFF6366F1),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12)),
                    ),
                    onPressed: _busy ? null : _openCheckoutSheet,
                    child: Text(
                      cart.canCheckout ? 'Checkout →' : 'View Cart',
                      style: const TextStyle(fontWeight: FontWeight.bold),
                    ),
                  ),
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
          if (i == 1 && _hotelResult == null && !_hotelSearching) {
            unawaited(_runHotelSearch());
          }
        },
        destinations: [
          const NavigationDestination(
            icon: Icon(Icons.auto_awesome_outlined),
            selectedIcon: Icon(Icons.auto_awesome),
            label: 'Stores',
          ),
          const NavigationDestination(
            icon: Icon(Icons.restaurant_outlined),
            selectedIcon: Icon(Icons.restaurant),
            label: 'Hotels',
          ),
          NavigationDestination(
            icon: const Icon(Icons.local_shipping_outlined),
            selectedIcon: const Icon(Icons.local_shipping),
            label: 'Orders (${_orders.length})',
          ),
          NavigationDestination(
            icon: Badge(
              isLabelVisible: _unreadCount > 0,
              label: Text('$_unreadCount'),
              child: const Icon(Icons.notifications_outlined),
            ),
            label: 'Alerts',
          ),
        ],
      ),
    );
  }

  Widget _buildShopHomeTab() {
    final visibleShops = _shops
        .where((s) =>
            s.city == _city &&
            (_selectedShopId == null || s.id == _selectedShopId))
        .toList();

    return ListView(
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 16),
      children: [
        // AI Multi-Store Search Box
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              colors: [Color(0xFFEEF2FF), Color(0xFFF5F3FF)],
            ),
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFD8B4FE)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Row(
                children: [
                  Icon(Icons.auto_awesome, color: Color(0xFF6D28D9), size: 18),
                  SizedBox(width: 6),
                  Text(
                    'AI Multi-Store Search',
                    style: TextStyle(
                      fontWeight: FontWeight.bold,
                      fontSize: 13,
                      color: Color(0xFF4C1D95),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _searchCtrl,
                      maxLines: 3,
                      onSubmitted: (_) => _runAiSearch(),
                      decoration: InputDecoration(
                        hintText: 'Try "morning breakfast" or "coffee milk"',
                        hintStyle: const TextStyle(fontSize: 12),
                        filled: true,
                        fillColor: Colors.white,
                        isDense: true,
                        contentPadding: const EdgeInsets.symmetric(
                            horizontal: 12, vertical: 10),
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                          borderSide: BorderSide.none,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    style: FilledButton.styleFrom(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 14, vertical: 11),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12)),
                    ),
                    onPressed: _searching ? null : () => _runAiSearch(),
                    child: _searching
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(
                                strokeWidth: 2, color: Colors.white),
                          )
                        : const Text('Ask AI'),
                  ),
                ],
              ),
              Wrap(spacing: 6, children: [
                ActionChip(
                    label: const Text('PDF / audio file'),
                    avatar: const Icon(Icons.attach_file),
                    onPressed: _searching ? null : _pickRequest),
                ActionChip(
                    label: Text(_recording ? 'Stop recording' : 'Record voice'),
                    avatar: Icon(_recording ? Icons.stop : Icons.mic),
                    onPressed: _searching ? null : _recordVoice),
                ActionChip(
                    label: Text('Places · $_city'),
                    avatar: const Icon(Icons.map_outlined),
                    onPressed: _showPlaces),
              ]),
              if (!_connected)
                const Text('Offline · showing last server update'),
              const SizedBox(height: 8),
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    for (final prompt in const [
                      '1 litre petrol and 1 liter water',
                      '1 liter petrol and 1 liter milk',
                      '2 milk, 1 bread, 1 electrolytes',
                      '1 coffee, 1 bread',
                      '2 apples',
                    ])
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ActionChip(
                          visualDensity: VisualDensity.compact,
                          label: Text(prompt,
                              style: const TextStyle(fontSize: 11)),
                          onPressed: () => _runAiSearch(prompt),
                        ),
                      ),
                  ],
                ),
              ),
              if (_aiResult != null) ...[
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: Colors.white,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: const Color(0xFFE2E8F0)),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (_aiResult!.connectedShops.isNotEmpty)
                        Wrap(
                          spacing: 6,
                          runSpacing: 4,
                          children: [
                            for (int i = 0;
                                i < _aiResult!.connectedShops.length;
                                i++) ...[
                              Container(
                                padding: const EdgeInsets.symmetric(
                                    horizontal: 8, vertical: 3),
                                decoration: BoxDecoration(
                                  color: const Color(0xFFEDE9FE),
                                  borderRadius: BorderRadius.circular(99),
                                ),
                                child: Text(
                                  _aiResult!.connectedShops[i],
                                  style: const TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.w700,
                                    color: Color(0xFF5B21B6),
                                  ),
                                ),
                              ),
                              if (i < _aiResult!.connectedShops.length - 1)
                                const Padding(
                                  padding: EdgeInsets.only(top: 2),
                                  child: Icon(Icons.link,
                                      size: 14, color: Color(0xFF7C3AED)),
                                ),
                            ],
                          ],
                        ),
                      const SizedBox(height: 6),
                      Text(
                        _aiResult!.aiSummary,
                        style: const TextStyle(
                            fontSize: 12, color: Color(0xFF334155)),
                      ),
                      const SizedBox(height: 6),
                      Text(_aiResult!.extractionMode == 'ai'
                          ? 'AI draft — review products and quantities'
                          : 'Catalog search — review products and quantities'),
                      for (final clarification in _aiResult!.clarifications)
                        Text(clarification,
                            style: const TextStyle(
                                color: Colors.deepOrange, fontSize: 12)),
                      for (final b in _aiResult!.suggestedBundle)
                        Padding(
                          padding: const EdgeInsets.symmetric(vertical: 2),
                          child: Row(
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: [
                              Expanded(
                                child: Text(
                                  '• ${b.productName} (${b.shopName})',
                                  style: const TextStyle(fontSize: 12),
                                ),
                              ),
                              Text(
                                '₹${b.unitPrice}',
                                style: const TextStyle(
                                    fontSize: 12, fontWeight: FontWeight.w600),
                              ),
                            ],
                          ),
                        ),
                      const SizedBox(height: 8),
                      SizedBox(
                        width: double.infinity,
                        child: FilledButton.icon(
                          style: FilledButton.styleFrom(
                            backgroundColor: const Color(0xFF6D28D9),
                            padding: const EdgeInsets.symmetric(vertical: 10),
                            shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(10)),
                          ),
                          onPressed: _busy || _aiResult!.suggestedBundle.isEmpty
                              ? null
                              : _applyAiBundle,
                          icon: const Icon(Icons.flash_on, size: 16),
                          label: Text(
                            'Review basket · Est. ₹${_aiResult!.bundlePricing.totalAmount}',
                            style: const TextStyle(fontSize: 12),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 12),
        // Quick shortcut banner to AI Hotel & Restaurant Finder
        InkWell(
          borderRadius: BorderRadius.circular(14),
          onTap: () => _openHotelFinder(),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: BoxDecoration(
              gradient: const LinearGradient(
                colors: [Color(0xFFFFFBEB), Color(0xFFECFDF5)],
              ),
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFFA7F3D0)),
            ),
            child: Row(
              children: [
                Container(
                  padding: const EdgeInsets.all(8),
                  decoration: BoxDecoration(
                    color: const Color(0xFF10B981).withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: const Icon(Icons.restaurant,
                      color: Color(0xFF047857), size: 20),
                ),
                const SizedBox(width: 10),
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'AI Hotel & Restaurant Finder',
                        style: TextStyle(
                          fontWeight: FontWeight.bold,
                          fontSize: 13,
                          color: Color(0xFF064E3B),
                        ),
                      ),
                      Text(
                        'Find nearest veg, budget & family-friendly spots in EN / Tamil / Tanglish',
                        style:
                            TextStyle(fontSize: 11, color: Color(0xFF047857)),
                      ),
                    ],
                  ),
                ),
                const Icon(Icons.arrow_forward_ios,
                    size: 14, color: Color(0xFF047857)),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),
        // Store Filter Chips
        SingleChildScrollView(
          scrollDirection: Axis.horizontal,
          child: Row(
            children: [
              ChoiceChip(
                label: const Text('All Stores'),
                selected: _selectedShopId == null,
                onSelected: (_) => setState(() => _selectedShopId = null),
              ),
              const SizedBox(width: 8),
              for (final s in _shops.where((s) => s.city == _city)) ...[
                ChoiceChip(
                  label: Text(s.name.split(' ').first),
                  selected: _selectedShopId == s.id,
                  onSelected: (_) => setState(() => _selectedShopId = s.id),
                ),
                const SizedBox(width: 8),
              ],
            ],
          ),
        ),
        const SizedBox(height: 10),
        // Store Cards + 2-column Product Grid
        for (final shop in visibleShops) ...[
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(
              children: [
                const Icon(Icons.storefront,
                    size: 18, color: Color(0xFF5B3DF5)),
                const SizedBox(width: 6),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        shop.name,
                        style: const TextStyle(
                            fontWeight: FontWeight.bold, fontSize: 14),
                      ),
                      Text(
                        shop.address,
                        style: const TextStyle(
                            fontSize: 11, color: Color(0xFF64748B)),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
          GridView.builder(
            shrinkWrap: true,
            physics: const NeverScrollableScrollPhysics(),
            gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
              crossAxisCount: 2,
              childAspectRatio: 0.92,
              crossAxisSpacing: 8,
              mainAxisSpacing: 8,
            ),
            itemCount: shop.items.length,
            itemBuilder: (context, idx) {
              final item = shop.items[idx];
              final qty = _qtyInCart(item.inventoryId);
              return Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(14),
                  border: Border.all(
                    color: qty > 0
                        ? const Color(0xFF5B3DF5)
                        : const Color(0xFFE2E8F0),
                  ),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 7, vertical: 3),
                      decoration: BoxDecoration(
                        color: const Color(0xFFF1F5F9),
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: Text(
                        item.category,
                        style: const TextStyle(
                            fontSize: 10, fontWeight: FontWeight.w600),
                      ),
                    ),
                    const SizedBox(height: 8),
                    Text(
                      item.name,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                          fontWeight: FontWeight.bold, fontSize: 13),
                    ),
                    Text(
                      '${item.unit} · Stock ${item.availableQty}',
                      style: const TextStyle(
                          fontSize: 11, color: Color(0xFF64748B)),
                    ),
                    const Spacer(),
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Expanded(
                          child: FittedBox(
                            fit: BoxFit.scaleDown,
                            alignment: Alignment.centerLeft,
                            child: Text(
                              '₹${item.unitPrice}',
                              maxLines: 1,
                              style: const TextStyle(
                                fontWeight: FontWeight.w800,
                                fontSize: 14,
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(width: 4),
                        if (qty == 0)
                          InkWell(
                            onTap: item.orderingAllowed && item.availableQty > 0
                                ? () => _setItemQty(item.inventoryId, 1)
                                : null,
                            child: Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 12, vertical: 5),
                              decoration: BoxDecoration(
                                color: const Color(0xFFEEF2FF),
                                borderRadius: BorderRadius.circular(8),
                                border:
                                    Border.all(color: const Color(0xFF5B3DF5)),
                              ),
                              child: const Text(
                                'ADD',
                                style: TextStyle(
                                  color: Color(0xFF5B3DF5),
                                  fontWeight: FontWeight.bold,
                                  fontSize: 11,
                                ),
                              ),
                            ),
                          )
                        else
                          Container(
                            decoration: BoxDecoration(
                              color: const Color(0xFF5B3DF5),
                              borderRadius: BorderRadius.circular(8),
                            ),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                InkWell(
                                  onTap: () =>
                                      _setItemQty(item.inventoryId, qty - 1),
                                  child: const Padding(
                                    padding: EdgeInsets.all(4),
                                    child: Icon(Icons.remove,
                                        size: 14, color: Colors.white),
                                  ),
                                ),
                                Padding(
                                  padding:
                                      const EdgeInsets.symmetric(horizontal: 6),
                                  child: Text(
                                    '$qty',
                                    style: const TextStyle(
                                      color: Colors.white,
                                      fontWeight: FontWeight.bold,
                                      fontSize: 12,
                                    ),
                                  ),
                                ),
                                InkWell(
                                  onTap: item.orderingAllowed &&
                                          item.availableQty > qty
                                      ? () =>
                                          _setItemQty(item.inventoryId, qty + 1)
                                      : null,
                                  child: const Padding(
                                    padding: EdgeInsets.all(4),
                                    child: Icon(Icons.add,
                                        size: 14, color: Colors.white),
                                  ),
                                ),
                              ],
                            ),
                          ),
                      ],
                    ),
                  ],
                ),
              );
            },
          ),
          const SizedBox(height: 8),
        ],
      ],
    );
  }

  Widget _buildHotelsTab() {
    final result = _hotelResult;
    final hasActiveFilters = _hotelCustomerFriendly ||
        _hotelVegOnly ||
        _hotelBudgetOnly ||
        _hotelFamilyFriendly ||
        _hotelOpenNow ||
        _hotelMinRating != null ||
        _hotelSortBy != 'smart';
    final effectiveCoords = _effectiveLocation();

    return ListView(
      key: const Key('hotels_list'),
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 18),
      children: [
        // Search Header Card
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            gradient: const LinearGradient(
              colors: [Color(0xFFECFDF5), Color(0xFFEEF2FF)],
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
            ),
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFA7F3D0)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(Icons.restaurant_menu,
                      color: Color(0xFF047857), size: 18),
                  const SizedBox(width: 6),
                  const Expanded(
                    child: Text(
                      'AI Hotel & Restaurant Finder',
                      style: TextStyle(
                        fontWeight: FontWeight.bold,
                        fontSize: 14,
                        color: Color(0xFF064E3B),
                      ),
                    ),
                  ),
                  InkWell(
                    borderRadius: BorderRadius.circular(99),
                    onTap: _showPlaces,
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 8, vertical: 4),
                      decoration: BoxDecoration(
                        color: Colors.white,
                        borderRadius: BorderRadius.circular(99),
                        border: Border.all(color: const Color(0xFFD1FAE5)),
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(
                            _confirmedPin != null
                                ? Icons.my_location
                                : Icons.location_city,
                            size: 12,
                            color: const Color(0xFF047857),
                          ),
                          const SizedBox(width: 4),
                          Text(
                            _confirmedPin != null
                                ? 'Pinned · $_city'
                                : '$_city center',
                            style: const TextStyle(
                              fontSize: 10,
                              fontWeight: FontWeight.w600,
                              color: Color(0xFF065F46),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 4),
              Text(
                _confirmedPin != null
                    ? 'Ranking nearest from ${effectiveCoords.latitude.toStringAsFixed(3)}, ${effectiveCoords.longitude.toStringAsFixed(3)}'
                    : 'Using $_city center (${effectiveCoords.latitude.toStringAsFixed(3)}, ${effectiveCoords.longitude.toStringAsFixed(3)}) · Tap badge to pin location',
                style: const TextStyle(fontSize: 10, color: Color(0xFF047857)),
              ),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: _hotelSearchCtrl,
                      textInputAction: TextInputAction.search,
                      onSubmitted: (_) => _runHotelSearch(),
                      decoration: InputDecoration(
                        hintText:
                            'e.g. "nearest veg hotel", "budget biryani", "idli dosa kadai"',
                        hintStyle: const TextStyle(fontSize: 12),
                        prefixIcon: const Icon(Icons.search,
                            size: 18, color: Color(0xFF047857)),
                        filled: true,
                        fillColor: Colors.white,
                        isDense: true,
                        contentPadding: const EdgeInsets.symmetric(
                            horizontal: 12, vertical: 10),
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                          borderSide: BorderSide.none,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  FilledButton(
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFF059669),
                      padding: const EdgeInsets.symmetric(
                          horizontal: 14, vertical: 11),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12)),
                    ),
                    onPressed: _hotelSearching ? null : () => _runHotelSearch(),
                    child: _hotelSearching
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(
                                strokeWidth: 2, color: Colors.white),
                          )
                        : const Text('Find'),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              // Quick natural language examples (English, Tanglish, Tamil)
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    for (final prompt in const [
                      'Nearest Veg Hotel',
                      'Budget Biryani',
                      'Family Restaurant',
                      'Idli Dosa Tiffin',
                      'Open Now',
                      'Veg saapadu near me',
                    ])
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ActionChip(
                          visualDensity: VisualDensity.compact,
                          backgroundColor: Colors.white,
                          side: const BorderSide(color: Color(0xFFA7F3D0)),
                          label: Text(
                            prompt,
                            style: const TextStyle(
                              fontSize: 11,
                              color: Color(0xFF065F46),
                            ),
                          ),
                          onPressed: _hotelSearching
                              ? null
                              : () => _runHotelSearch(prompt),
                        ),
                      ),
                  ],
                ),
              ),
              const SizedBox(height: 8),
              // Filter Chips
              SingleChildScrollView(
                scrollDirection: Axis.horizontal,
                child: Row(
                  children: [
                    FilterChip(
                      visualDensity: VisualDensity.compact,
                      label: const Text('Customer-Friendly',
                          style: TextStyle(fontSize: 11)),
                      selected: _hotelCustomerFriendly,
                      onSelected: (v) {
                        setState(() => _hotelCustomerFriendly = v);
                        unawaited(_runHotelSearch());
                      },
                    ),
                    const SizedBox(width: 6),
                    FilterChip(
                      visualDensity: VisualDensity.compact,
                      label: const Text('Pure Veg',
                          style: TextStyle(fontSize: 11)),
                      selected: _hotelVegOnly,
                      onSelected: (v) {
                        setState(() => _hotelVegOnly = v);
                        unawaited(_runHotelSearch());
                      },
                    ),
                    const SizedBox(width: 6),
                    FilterChip(
                      visualDensity: VisualDensity.compact,
                      label:
                          const Text('Budget', style: TextStyle(fontSize: 11)),
                      selected: _hotelBudgetOnly,
                      onSelected: (v) {
                        setState(() => _hotelBudgetOnly = v);
                        unawaited(_runHotelSearch());
                      },
                    ),
                    const SizedBox(width: 6),
                    FilterChip(
                      visualDensity: VisualDensity.compact,
                      label: const Text('Family-Friendly',
                          style: TextStyle(fontSize: 11)),
                      selected: _hotelFamilyFriendly,
                      onSelected: (v) {
                        setState(() => _hotelFamilyFriendly = v);
                        unawaited(_runHotelSearch());
                      },
                    ),
                    const SizedBox(width: 6),
                    FilterChip(
                      visualDensity: VisualDensity.compact,
                      label: const Text('Open Now',
                          style: TextStyle(fontSize: 11)),
                      selected: _hotelOpenNow,
                      onSelected: (v) {
                        setState(() => _hotelOpenNow = v);
                        unawaited(_runHotelSearch());
                      },
                    ),
                    const SizedBox(width: 6),
                    FilterChip(
                      visualDensity: VisualDensity.compact,
                      label: Text(
                        _hotelMinRating != null
                            ? 'Min Rating: ${_hotelMinRating!.toStringAsFixed(1)}+'
                            : 'Min Rating: 4.5+',
                        style: const TextStyle(fontSize: 11),
                      ),
                      selected: _hotelMinRating != null,
                      onSelected: (v) {
                        setState(() => _hotelMinRating = v ? 4.5 : null);
                        unawaited(_runHotelSearch());
                      },
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 6),
              Row(
                children: [
                  const Text(
                    'Sort:',
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFF334155),
                    ),
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: SingleChildScrollView(
                      scrollDirection: Axis.horizontal,
                      child: Row(
                        children: [
                          for (final entry in const [
                            ('smart', 'Smart AI'),
                            ('nearest', 'Nearest'),
                            ('customer_friendly', 'Friendly Score'),
                            ('rating', 'Top Rated'),
                            ('budget', 'Budget'),
                          ])
                            Padding(
                              padding: const EdgeInsets.only(right: 6),
                              child: ChoiceChip(
                                visualDensity: VisualDensity.compact,
                                label: Text(entry.$2,
                                    style: const TextStyle(fontSize: 10)),
                                selected: _hotelSortBy == entry.$1,
                                onSelected: (_) {
                                  setState(() => _hotelSortBy = entry.$1);
                                  unawaited(_runHotelSearch());
                                },
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                  if (hasActiveFilters)
                    TextButton(
                      style: TextButton.styleFrom(
                        visualDensity: VisualDensity.compact,
                        padding: const EdgeInsets.symmetric(horizontal: 6),
                      ),
                      onPressed: _clearHotelFilters,
                      child:
                          const Text('Reset', style: TextStyle(fontSize: 11)),
                    ),
                ],
              ),
            ],
          ),
        ),
        const SizedBox(height: 10),
        // Loading State
        if (_hotelSearching)
          Container(
            padding: const EdgeInsets.all(24),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFFE2E8F0)),
            ),
            child: const Column(
              children: [
                CircularProgressIndicator(color: Color(0xFF059669)),
                SizedBox(height: 12),
                Text(
                  'Finding nearest customer-friendly hotels & restaurants...',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 12, color: Color(0xFF475569)),
                ),
              ],
            ),
          )
        // Error State
        else if (_hotelError != null)
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: Colors.red.shade50,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: Colors.red.shade200),
            ),
            child: Column(
              children: [
                Icon(Icons.error_outline, color: Colors.red.shade700, size: 28),
                const SizedBox(height: 6),
                Text(
                  _hotelError!,
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 12, color: Colors.red.shade900),
                ),
                const SizedBox(height: 10),
                OutlinedButton.icon(
                  onPressed: () => _runHotelSearch(),
                  icon: const Icon(Icons.refresh, size: 16),
                  label: const Text('Retry'),
                ),
              ],
            ),
          )
        else if (result != null) ...[
          // Parsed Intent Summary Banner
          _buildHotelIntentCard(result),
          const SizedBox(height: 10),
          // Empty State
          if (result.results.isEmpty)
            Container(
              padding: const EdgeInsets.all(24),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(14),
                border: Border.all(color: const Color(0xFFE2E8F0)),
              ),
              child: Column(
                children: [
                  const Icon(Icons.no_meals_outlined,
                      size: 36, color: Color(0xFF94A3B8)),
                  const SizedBox(height: 8),
                  const Text(
                    'No matching hotels or restaurants found',
                    style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                  ),
                  const SizedBox(height: 4),
                  const Text(
                    'Try widening your search query or clearing some filters.',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 12, color: Color(0xFF64748B)),
                  ),
                  if (hasActiveFilters) ...[
                    const SizedBox(height: 10),
                    OutlinedButton(
                      onPressed: _clearHotelFilters,
                      child: const Text('Clear Filters'),
                    ),
                  ],
                ],
              ),
            )
          else ...[
            Padding(
              padding: const EdgeInsets.only(bottom: 6, left: 2),
              child: Text(
                '${result.totalResults} place(s) ranked near you',
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: Color(0xFF334155),
                ),
              ),
            ),
            for (final hotel in result.results) ...[
              _buildHotelResultCard(hotel),
              const SizedBox(height: 10),
            ],
          ],
        ] else
          Container(
            padding: const EdgeInsets.all(24),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: const Color(0xFFE2E8F0)),
            ),
            child: Column(
              children: [
                const Icon(Icons.explore_outlined,
                    size: 36, color: Color(0xFF059669)),
                const SizedBox(height: 8),
                const Text(
                  'Search in English, Tamil, or Tanglish',
                  style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                ),
                const SizedBox(height: 4),
                const Text(
                  'Tap any quick chip above or describe what you feel like eating.',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 12, color: Color(0xFF64748B)),
                ),
                const SizedBox(height: 10),
                FilledButton(
                  style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFF059669)),
                  onPressed: () => _runHotelSearch(),
                  child: const Text('Browse Nearest Places'),
                ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _buildHotelIntentCard(HotelSearchResult result) {
    final intent = result.parsedIntent;
    final intentText = intent.summary.isNotEmpty
        ? intent.summary
        : 'Nearest customer-friendly dining options';
    final langLabel = switch (intent.detectedLanguage) {
      'ta' => 'Tamil',
      'tanglish' => 'Tanglish',
      'en' => 'EN',
      _ => null,
    };

    return Container(
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: const Color(0xFFD1FAE5)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 6,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                decoration: BoxDecoration(
                  color: const Color(0xFFECFDF5),
                  borderRadius: BorderRadius.circular(99),
                ),
                child: const Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.auto_awesome,
                        size: 12, color: Color(0xFF047857)),
                    SizedBox(width: 4),
                    Text(
                      'AI Intent',
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF047857),
                      ),
                    ),
                  ],
                ),
              ),
              if (langLabel != null)
                Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                  decoration: BoxDecoration(
                    color: const Color(0xFFEDE9FE),
                    borderRadius: BorderRadius.circular(99),
                  ),
                  child: Text(
                    langLabel,
                    style: const TextStyle(
                      fontSize: 10,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFF5B21B6),
                    ),
                  ),
                ),
              Text(
                result.extractionMode == 'ai'
                    ? 'AI parser'
                    : 'Local AI hybrid',
                style: const TextStyle(fontSize: 10, color: Color(0xFF64748B)),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            intentText,
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w600,
              color: Color(0xFF0F172A),
            ),
          ),
          if (result.aiSummary.isNotEmpty) ...[
            const SizedBox(height: 3),
            Text(
              result.aiSummary,
              style: const TextStyle(fontSize: 11, color: Color(0xFF475569)),
            ),
          ],
          if (result.clarifications.isNotEmpty) ...[
            const SizedBox(height: 4),
            for (final c in result.clarifications)
              Text(
                c,
                style: const TextStyle(fontSize: 11, color: Colors.deepOrange),
              ),
          ],
        ],
      ),
    );
  }

  Widget _buildHotelResultCard(HotelResult hotel) {
    final scoreColor = hotel.customerFriendlyScore >= 85
        ? const Color(0xFF047857)
        : hotel.customerFriendlyScore >= 70
            ? const Color(0xFFB45309)
            : const Color(0xFF475569);
    final scoreBg = hotel.customerFriendlyScore >= 85
        ? const Color(0xFFECFDF5)
        : hotel.customerFriendlyScore >= 70
            ? const Color(0xFFFFFBEB)
            : const Color(0xFFF1F5F9);
    final categoryLabel = hotel.category.isEmpty
        ? 'Restaurant'
        : '${hotel.category[0].toUpperCase()}${hotel.category.substring(1)}';
    final tierLabel = switch (hotel.priceTier.toLowerCase()) {
      'budget' => 'Budget',
      'premium' => 'Premium',
      _ => 'Moderate',
    };

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFFE2E8F0)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Top row: Name + Customer-Friendly score badge
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      hotel.name,
                      style: const TextStyle(
                        fontWeight: FontWeight.w800,
                        fontSize: 15,
                        color: Color(0xFF0F172A),
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      [
                        categoryLabel,
                        if (hotel.area.isNotEmpty) hotel.area,
                        if (hotel.cuisines.isNotEmpty)
                          hotel.cuisines.take(2).join(' · '),
                      ].join(' · '),
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFF64748B),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
                decoration: BoxDecoration(
                  color: scoreBg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: scoreColor.withValues(alpha: 0.3)),
                ),
                child: Column(
                  children: [
                    Text(
                      '${hotel.customerFriendlyScore}',
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w900,
                        color: scoreColor,
                        height: 1.0,
                      ),
                    ),
                    Text(
                      'Friendly',
                      style: TextStyle(
                        fontSize: 9,
                        fontWeight: FontWeight.w700,
                        color: scoreColor,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          // Metrics Strip: Distance, ETA, Rating, Price Tier, Open Status, Source
          Wrap(
            spacing: 6,
            runSpacing: 5,
            children: [
              if (hotel.distanceKm != null)
                _hotelMetaBadge(
                  Icons.near_me,
                  '${hotel.distanceKm!.toStringAsFixed(2)} km',
                  const Color(0xFF1D4ED8),
                  const Color(0xFFEFF6FF),
                ),
              if (hotel.estimatedEtaMin != null)
                _hotelMetaBadge(
                  Icons.schedule,
                  '${hotel.estimatedEtaMin} min',
                  const Color(0xFF334155),
                  const Color(0xFFF1F5F9),
                ),
              if (hotel.rating != null)
                _hotelMetaBadge(
                  Icons.star,
                  hotel.reviewCount > 0
                      ? '${hotel.rating!.toStringAsFixed(1)} (${hotel.reviewCount})'
                      : hotel.rating!.toStringAsFixed(1),
                  const Color(0xFFB45309),
                  const Color(0xFFFFFBEB),
                ),
              _hotelMetaBadge(
                Icons.currency_rupee,
                '${hotel.priceSymbol} $tierLabel',
                const Color(0xFF475569),
                const Color(0xFFF8FAFC),
              ),
              if (hotel.isOpen != null)
                _hotelMetaBadge(
                  hotel.isOpen! ? Icons.check_circle : Icons.cancel,
                  hotel.isOpen! ? 'Open' : 'Closed',
                  hotel.isOpen!
                      ? const Color(0xFF047857)
                      : const Color(0xFFB91C1C),
                  hotel.isOpen!
                      ? const Color(0xFFECFDF5)
                      : const Color(0xFFFEF2F2),
                ),
              _hotelMetaBadge(
                hotel.isCatalogOrderable ? Icons.shopping_bag : Icons.explore,
                hotel.isCatalogOrderable ? 'Orderable' : 'Discovery only',
                hotel.isCatalogOrderable
                    ? const Color(0xFF5B21B6)
                    : const Color(0xFF64748B),
                hotel.isCatalogOrderable
                    ? const Color(0xFFEDE9FE)
                    : const Color(0xFFF1F5F9),
              ),
            ],
          ),
          const SizedBox(height: 6),
          Text(
            hotel.openHours != null && hotel.openHours!.isNotEmpty
                ? '${hotel.address} · Hours: ${hotel.openHours}'
                : hotel.address,
            style: const TextStyle(fontSize: 11, color: Color(0xFF64748B)),
          ),
          // Highlights Chips
          if (hotel.highlights.isNotEmpty) ...[
            const SizedBox(height: 7),
            Wrap(
              spacing: 5,
              runSpacing: 4,
              children: [
                for (final h in hotel.highlights)
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                    decoration: BoxDecoration(
                      color: const Color(0xFFF0FDF4),
                      borderRadius: BorderRadius.circular(99),
                      border: Border.all(color: const Color(0xFFBBF7D0)),
                    ),
                    child: Text(
                      h,
                      style: const TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w600,
                        color: Color(0xFF166534),
                      ),
                    ),
                  ),
              ],
            ),
          ],
          // Match Reasons
          if (hotel.matchReasons.isNotEmpty) ...[
            const SizedBox(height: 7),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
              decoration: BoxDecoration(
                color: const Color(0xFFF8FAFC),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final reason in hotel.matchReasons)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 1),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Icon(Icons.verified,
                              size: 12, color: Color(0xFF059669)),
                          const SizedBox(width: 5),
                          Expanded(
                            child: Text(
                              reason,
                              style: const TextStyle(
                                fontSize: 11,
                                color: Color(0xFF334155),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                ],
              ),
            ),
          ],
          // Menu Items or Discovery-Only Notice
          if (hotel.isCatalogOrderable && hotel.menuItems.isNotEmpty) ...[
            const Divider(height: 18),
            const Text(
              'Orderable Menu Items',
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.bold,
                color: Color(0xFF334155),
              ),
            ),
            const SizedBox(height: 6),
            for (final item in hotel.menuItems) _buildHotelMenuItemRow(item),
          ] else if (!hotel.isCatalogOrderable) ...[
            const SizedBox(height: 8),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 7),
              decoration: BoxDecoration(
                color: const Color(0xFFFFFBEB),
                borderRadius: BorderRadius.circular(8),
                border: Border.all(color: const Color(0xFFFDE68A)),
              ),
              child: const Row(
                children: [
                  Icon(Icons.info_outline, size: 14, color: Color(0xFFB45309)),
                  SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      'Discovery only — external place not yet linked to OneCart catalog ordering.',
                      style: TextStyle(fontSize: 11, color: Color(0xFF92400E)),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _hotelMetaBadge(IconData icon, String label, Color fg, Color bg) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(7),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 11, color: fg),
          const SizedBox(width: 3),
          Text(
            label,
            style: TextStyle(
              fontSize: 10,
              fontWeight: FontWeight.w700,
              color: fg,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildHotelMenuItemRow(HotelMenuItem item) {
    final qty = _qtyInCart(item.inventoryId);
    final canAdd = item.orderingAllowed && item.availableQty > 0;
    return Container(
      margin: const EdgeInsets.only(bottom: 6),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: item.isMatch ? const Color(0xFFF5F3FF) : const Color(0xFFF8FAFC),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: qty > 0
              ? const Color(0xFF5B3DF5)
              : item.isMatch
                  ? const Color(0xFFDDD6FE)
                  : const Color(0xFFE2E8F0),
        ),
      ),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Flexible(
                      child: Text(
                        item.name,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontWeight: FontWeight.bold,
                          fontSize: 12,
                        ),
                      ),
                    ),
                    if (item.isMatch) ...[
                      const SizedBox(width: 5),
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 5, vertical: 1),
                        decoration: BoxDecoration(
                          color: const Color(0xFF6D28D9),
                          borderRadius: BorderRadius.circular(99),
                        ),
                        child: const Text(
                          'Match',
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: 9,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      ),
                    ],
                  ],
                ),
                const SizedBox(height: 2),
                Text(
                  '₹${item.unitPrice} · ${item.unit}',
                  style: const TextStyle(
                    fontSize: 11,
                    fontWeight: FontWeight.w600,
                    color: Color(0xFF334155),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(width: 8),
          if (qty == 0)
            InkWell(
              onTap: canAdd ? () => _setItemQty(item.inventoryId, 1) : null,
              child: Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 11, vertical: 5),
                decoration: BoxDecoration(
                  color: canAdd
                      ? const Color(0xFFEEF2FF)
                      : const Color(0xFFF1F5F9),
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(
                    color: canAdd
                        ? const Color(0xFF5B3DF5)
                        : const Color(0xFFCBD5E1),
                  ),
                ),
                child: Text(
                  canAdd ? 'ADD' : 'Out',
                  style: TextStyle(
                    color: canAdd
                        ? const Color(0xFF5B3DF5)
                        : const Color(0xFF94A3B8),
                    fontWeight: FontWeight.bold,
                    fontSize: 11,
                  ),
                ),
              ),
            )
          else
            Container(
              decoration: BoxDecoration(
                color: const Color(0xFF5B3DF5),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  InkWell(
                    onTap: () => _setItemQty(item.inventoryId, qty - 1),
                    child: const Padding(
                      padding: EdgeInsets.all(4),
                      child: Icon(Icons.remove, size: 14, color: Colors.white),
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 6),
                    child: Text(
                      '$qty',
                      style: const TextStyle(
                        color: Colors.white,
                        fontWeight: FontWeight.bold,
                        fontSize: 12,
                      ),
                    ),
                  ),
                  InkWell(
                    onTap: item.orderingAllowed && item.availableQty > qty
                        ? () => _setItemQty(item.inventoryId, qty + 1)
                        : null,
                    child: const Padding(
                      padding: EdgeInsets.all(4),
                      child: Icon(Icons.add, size: 14, color: Colors.white),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildOrdersTab() {
    if (_orders.isEmpty) {
      return const Center(
        child: Padding(
          padding: EdgeInsets.all(24),
          child: Text(
            'No orders yet.\nUse AI Multi-Store Search or pick from any shop to place an order!',
            textAlign: TextAlign.center,
          ),
        ),
      );
    }
    return ListView.builder(
      padding: const EdgeInsets.all(12),
      itemCount: _orders.length,
      itemBuilder: (context, index) {
        final o = _orders[index];
        return Container(
          margin: const EdgeInsets.only(bottom: 12),
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: Colors.white,
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFE2E8F0)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Expanded(
                    child: Text(
                      'Order #${o.id}',
                      style: const TextStyle(
                          fontWeight: FontWeight.bold, fontSize: 16),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: const Color(0xFFEDE9FE),
                      borderRadius: BorderRadius.circular(99),
                    ),
                    child: Text(
                      o.statusLabel,
                      style: const TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF5B21B6),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 4),
              Text(
                '${o.awaitingFinalPrice ? "Estimate" : "Total"}: ₹${o.totalAmount} · ${o.deliveryAddress} (${o.deliveryPin})',
                style: const TextStyle(fontSize: 12, color: Color(0xFF475569)),
              ),
              if (o.pricingMode == 'AFTER_COLLECTION')
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  margin: const EdgeInsets.symmetric(vertical: 8),
                  decoration: BoxDecoration(
                      color: const Color(0xFFF0FDF4),
                      borderRadius: BorderRadius.circular(12)),
                  child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                            o.awaitingFinalPrice
                                ? 'Final price after collection'
                                : 'Final bill: ₹${o.totalAmount}',
                            style:
                                const TextStyle(fontWeight: FontWeight.bold)),
                        Text(o.awaitingFinalPrice
                            ? 'Your courier will update you at each shop and record the receipt. No payment is due yet.'
                            : 'Original estimate: ₹${o.estimatedTotal ?? o.totalAmount}. Review shop amounts below before paying.'),
                        if (!o.awaitingFinalPrice) ...[
                          _feeRow('Shop purchases', '₹${o.itemsSubtotal}'),
                          _feeRow('Delivery', '₹${o.deliveryFee}'),
                          _feeRow('Platform fee', '₹${o.platformFee}'),
                          _feeRow('Tax', '₹${o.taxAmount}'),
                        ],
                      ]),
                ),
              if (o.courierName != null)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                    'Rider: ${o.courierName}',
                    style: const TextStyle(
                        fontSize: 12, fontWeight: FontWeight.w600),
                  ),
                ),
              const SizedBox(height: 8),
              for (final p in o.pickups)
                Padding(
                  padding: const EdgeInsets.only(bottom: 4),
                  child: Row(
                    children: [
                      Icon(
                        p.status == 'PICKED_UP'
                            ? Icons.check_circle
                            : Icons.radio_button_unchecked,
                        size: 15,
                        color: p.status == 'PICKED_UP'
                            ? Colors.green
                            : Colors.grey,
                      ),
                      const SizedBox(width: 6),
                      Expanded(
                        child: Text(
                          '${p.shopName} · ${p.status == "PICKED_UP" ? "Collected" : p.status == "ARRIVED" ? "Courier at shop" : "Awaiting courier"}',
                          style: const TextStyle(fontSize: 12),
                        ),
                      ),
                    ],
                  ),
                ),
              if (o.trackingActive)
                Container(
                  width: double.infinity,
                  margin: const EdgeInsets.only(top: 8),
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: const Color(0xFFEFF6FF),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Row(
                    children: [
                      const Icon(Icons.near_me,
                          size: 16, color: Color(0xFF2563EB)),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          o.lastLat != null
                              ? 'Live GPS: ${o.lastLat!.toStringAsFixed(4)}, ${o.lastLng!.toStringAsFixed(4)} (updated ${o.lastLocationAt ?? 'unknown'})'
                              : 'Tracking live — waiting for rider ping...',
                          style: const TextStyle(fontSize: 12),
                        ),
                      ),
                    ],
                  ),
                ),
              Text(o.awaitingFinalPrice
                  ? 'Payment due after collection'
                  : 'Payment: ${o.paymentStatus ?? "Pending"}'),
              for (final pickup in o.pickups)
                if (pickup.purchase?['actual_amount'] != null)
                  Text(
                      '${pickup.shopName}: ₹${pickup.purchase!['actual_amount']} · ${pickup.purchase!['status'] == "APPROVAL_REQUIRED" ? "Price under review" : "Receipt recorded"}'),
              if (o.lastLat != null && o.lastLng != null)
                SizedBox(
                    height: 150,
                    child: FlutterMap(
                        options: MapOptions(
                            initialCenter: LatLng(o.lastLat!, o.lastLng!),
                            initialZoom: 13),
                        children: [
                          TileLayer(
                              urlTemplate:
                                  'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
                              userAgentPackageName: 'com.onecart.customer'),
                          MarkerLayer(markers: [
                            Marker(
                                point: LatLng(o.lastLat!, o.lastLng!),
                                child: const Icon(Icons.two_wheeler,
                                    color: Colors.blue, size: 32)),
                            if (o.deliveryLat != null && o.deliveryLng != null)
                              Marker(
                                  point: LatLng(o.deliveryLat!, o.deliveryLng!),
                                  child: const Icon(Icons.location_on,
                                      color: Colors.red, size: 32))
                          ]),
                          const RichAttributionWidget(attributions: [
                            TextSourceAttribution(
                                '? OpenStreetMap contributors')
                          ])
                        ])),
              if (o.events.isNotEmpty)
                ExpansionTile(
                    initiallyExpanded: o.trackingActive,
                    title: const Text('Delivery updates'),
                    children: [
                      for (final e in o.events)
                        ListTile(
                            title: Text('${e['detail']}'),
                            subtitle:
                                Text(_localTime(e['created_at']?.toString())))
                    ]),
              if (o.customerOtp != null)
                Container(
                  width: double.infinity,
                  margin: const EdgeInsets.only(top: 10),
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    gradient: const LinearGradient(
                      colors: [Color(0xFFFEF3C7), Color(0xFFFDE68A)],
                    ),
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Column(
                    children: [
                      const Text(
                        'DELIVERY HANDOVER OTP',
                        style: TextStyle(
                            fontSize: 10, fontWeight: FontWeight.bold),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        o.customerOtp!,
                        style: const TextStyle(
                          fontSize: 22,
                          fontWeight: FontWeight.w900,
                          letterSpacing: 5,
                        ),
                      ),
                      const Text(
                          'Share this code only when your delivery is handed to you.',
                          textAlign: TextAlign.center),
                      TextButton(
                          onPressed: _busy
                              ? null
                              : () async {
                                  try {
                                    await _api.refreshDeliveryCode(o.id);
                                    await _refreshDynamicData();
                                    if (mounted) {
                                      setState(() => _notice =
                                          'Your delivery code is ready. If expired, it has been renewed.');
                                    }
                                  } catch (e) {
                                    if (mounted) {
                                      setState(() => _error = e.toString());
                                    }
                                  }
                                },
                          child: const Text('Renew expired code')),
                    ],
                  ),
                ),
              const SizedBox(height: 8),
              Wrap(
                spacing: 8,
                children: [
                  if (o.canPay)
                    FilledButton(
                      onPressed: _busy ? null : () => _showPaymentDialog(o),
                      child: Text(o.pricingMode == 'AFTER_COLLECTION'
                          ? 'Review & pay final bill'
                          : 'Pay now'),
                    ),
                  if (![
                    'OUT_FOR_DELIVERY',
                    'DELIVERED',
                    'CANCELLED',
                    'REFUND_PENDING',
                    'REFUNDED',
                  ].contains(o.status))
                    OutlinedButton(
                      onPressed: _busy ? null : () => _cancelOrder(o),
                      child: const Text('Cancel'),
                    ),
                ],
              ),
            ],
          ),
        );
      },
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
          color: n.isRead ? Colors.white : const Color(0xFFF5F3FF),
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
                      await _refreshDynamicData();
                    },
                    child: const Text('Read'),
                  ),
          ),
        );
      },
    );
  }
}
