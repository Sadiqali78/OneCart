import 'dart:convert';
import 'dart:typed_data';
import 'package:http/http.dart' as http;
import 'models.dart';
import 'secure_session.dart';

class ApiException implements Exception {
  const ApiException(this.message, [this.statusCode, this.authReason]);
  final String message;
  final int? statusCode;
  final String? authReason;
  bool get sessionSuperseded => authReason == 'SESSION_SUPERSEDED';
  @override
  String toString() => message;
}

class CustomerApiClient {
  CustomerApiClient({
    required this.baseUrl,
    http.Client? httpClient,
    SecureSessionStore? sessionStore,
  })  : _client = _TimedClient(httpClient ?? http.Client()),
        sessionStore = sessionStore ?? SecureSessionStore();

  final String baseUrl;
  final http.Client _client;
  final SecureSessionStore sessionStore;
  String? _token;
  String? _refreshToken;
  int _authEpoch = 0;
  String? get token => _token;
  set token(String? value) {
    _authEpoch++;
    _token = value;
  }

  String? get refreshToken => _refreshToken;
  Future<String?> Function()? refreshedToken;

  Future<Map<String, String>> _headers({Map<String, String>? extra}) async {
    final epoch = _authEpoch;
    if (refreshedToken != null) {
      final fresh = await refreshedToken!();
      if (epoch != _authEpoch) {
        throw const ApiException('Please sign in again.', 401);
      }
      if (fresh == null) throw const ApiException('Please sign in again.', 401);
      _token = 'firebase:$fresh';
    }
    final map = <String, String>{
      'Content-Type': 'application/json',
      if (token != null) 'Authorization': 'Bearer $token',
    };
    if (extra != null) map.addAll(extra);
    return map;
  }

  dynamic _decodeResponse(http.Response res) {
    final bodyText = utf8.decode(res.bodyBytes, allowMalformed: true);
    if (res.statusCode >= 200 && res.statusCode < 300) {
      if (bodyText.isEmpty) return null;
      return jsonDecode(bodyText);
    }
    final authReason = res.headers['x-auth-reason'];
    String detail = 'Request failed (${res.statusCode})';
    try {
      final parsed = jsonDecode(bodyText);
      if (parsed is Map && parsed['detail'] != null) {
        detail = parsed['detail'].toString();
      }
    } catch (_) {}
    if (res.statusCode == 401) {
      if (authReason == 'SESSION_SUPERSEDED') {
        detail = 'Signed out because your account signed in on another device.';
      } else if (authReason == 'ACCOUNT_SUSPENDED') {
        detail = 'Your account has been suspended. Please contact support.';
      } else {
        detail = 'Your session has expired. Please sign in again.';
      }
    }
    throw ApiException(detail, res.statusCode, authReason);
  }

  Future<UserProfile> firebaseLogin(String idToken) async {
    final res = await _client.post(Uri.parse('$baseUrl/api/v1/auth/firebase'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'id_token': idToken}));
    final data = _decodeResponse(res) as Map<String, dynamic>;
    final user = UserProfile.fromJson(data['user'] as Map<String, dynamic>);
    if (user.role != 'customer') {
      throw const ApiException('Please use a customer account.');
    }
    token = data['access_token'] as String;
    return user;
  }

  Future<UserProfile> login(String email, String password) async {
    final deviceId = await sessionStore.readDeviceId();
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/auth/login'),
      headers: await _headers(),
      body: jsonEncode({
        'email': email,
        'password': password,
        'client_type': 'mobile',
        if (deviceId != null) 'device_id': deviceId,
      }),
    );
    final data = _decodeResponse(res) as Map<String, dynamic>;
    final user = UserProfile.fromJson(data['user'] as Map<String, dynamic>);
    if (user.role != 'customer') {
      throw const ApiException('Please sign in with a customer account.');
    }
    token = data['access_token'] as String;
    _refreshToken = data['refresh_token'] as String?;
    await sessionStore.saveSession(accessToken: token!, refreshToken: _refreshToken);
    return user;
  }

  Future<Map<String, dynamic>> requestSmsOtp(String phone,
      {String purpose = 'CUSTOMER_LOGIN', bool resend = false}) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/auth/otp/request'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'phone': phone, 'purpose': purpose, 'resend': resend}),
    );
    return _decodeResponse(res) as Map<String, dynamic>;
  }

  Future<UserProfile> verifyCustomerSmsOtp(String phone, String code,
      {String? fullName}) async {
    final deviceId = await sessionStore.readDeviceId();
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/auth/customer/otp/verify'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'phone': phone,
        'code': code,
        if (fullName != null && fullName.trim().isNotEmpty) 'full_name': fullName.trim(),
        if (deviceId != null) 'device_id': deviceId,
      }),
    );
    final data = _decodeResponse(res) as Map<String, dynamic>;
    final user = UserProfile.fromJson(data['user'] as Map<String, dynamic>);
    token = data['access_token'] as String;
    _refreshToken = data['refresh_token'] as String?;
    await sessionStore.saveSession(accessToken: token!, refreshToken: _refreshToken);
    return user;
  }

  Future<bool> refreshSession() async {
    final rt = _refreshToken ?? await sessionStore.readRefreshToken();
    if (rt == null || rt.isEmpty) return false;
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/auth/refresh'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'refresh_token': rt}),
    );
    if (res.statusCode != 200) {
      await clearLocalSession();
      return false;
    }
    final data = _decodeResponse(res) as Map<String, dynamic>;
    token = data['access_token'] as String;
    _refreshToken = data['refresh_token'] as String?;
    await sessionStore.saveSession(accessToken: token!, refreshToken: _refreshToken);
    return true;
  }

  Future<void> logout() async {
    if (_token != null) {
      try {
        await _client.post(
          Uri.parse('$baseUrl/api/v1/auth/logout'),
          headers: await _headers(),
        );
      } catch (_) {}
    }
    await clearLocalSession();
  }

  Future<void> clearLocalSession() async {
    token = null;
    _refreshToken = null;
    await sessionStore.clearSession();
  }

  Future<List<ShopCatalog>> fetchCatalogShops() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/api/v1/catalog/shops'),
      headers: await _headers(),
    );
    final list = _decodeResponse(res) as List<dynamic>;
    return list
        .map((e) => ShopCatalog.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<AiSearchResult> aiMultiStoreSearch(String query,
      {String? city, String? deliveryPin, double? lat, double? lng}) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/catalog/ai-search'),
      headers: await _headers(),
      body: jsonEncode({
        'query': query,
        if (city != null) 'city': city,
        if (deliveryPin != null) 'delivery_pin': deliveryPin,
        if (lat != null) 'lat': lat,
        if (lng != null) 'lng': lng
      }),
    );
    return AiSearchResult.fromJson(
        _decodeResponse(res) as Map<String, dynamic>);
  }

  Future<HotelSearchResult> aiHotelSearch({
    String query = '',
    String? city,
    String? deliveryPin,
    double? lat,
    double? lng,
    bool vegOnly = false,
    bool budgetOnly = false,
    String? priceTier,
    bool familyFriendly = false,
    bool customerFriendly = false,
    bool openNow = false,
    double? minRating,
    double? maxDistanceKm,
    String? cuisine,
    String? category,
    String sortBy = 'smart',
    bool includeExternalPlaces = true,
    int limit = 15,
  }) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/catalog/ai-hotels'),
      headers: await _headers(),
      body: jsonEncode({
        'query': query,
        if (city != null) 'city': city,
        if (deliveryPin != null && deliveryPin.isNotEmpty)
          'delivery_pin': deliveryPin,
        if (lat != null) 'lat': lat,
        if (lng != null) 'lng': lng,
        'veg_only': vegOnly,
        'budget_only': budgetOnly,
        if (priceTier != null) 'price_tier': priceTier,
        'family_friendly': familyFriendly,
        'customer_friendly': customerFriendly,
        'open_now': openNow,
        if (minRating != null) 'min_rating': minRating,
        if (maxDistanceKm != null) 'max_distance_km': maxDistanceKm,
        if (cuisine != null && cuisine.isNotEmpty) 'cuisine': cuisine,
        if (category != null && category.isNotEmpty) 'category': category,
        'sort_by': sortBy,
        'include_external_places': includeExternalPlaces,
        'limit': limit,
      }),
    );
    return HotelSearchResult.fromJson(
        _decodeResponse(res) as Map<String, dynamic>);
  }

  Future<CartSummary> fetchCart() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/api/v1/cart'),
      headers: await _headers(),
    );
    return CartSummary.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<CartSummary> updateCartItem(int inventoryId, int quantity) async {
    final res = await _client.put(
      Uri.parse('$baseUrl/api/v1/cart/items'),
      headers: await _headers(),
      body: jsonEncode({'inventory_id': inventoryId, 'quantity': quantity}),
    );
    return CartSummary.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<CartSummary> replaceBasket(List<CartItemEntry> items) async {
    final res = await _client.put(Uri.parse('$baseUrl/api/v1/cart/basket'),
        headers: await _headers(),
        body: jsonEncode({
          'items': items
              .map((item) =>
                  {'inventory_id': item.inventoryId, 'quantity': item.quantity})
              .toList()
        }));
    return CartSummary.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<CartSummary> clearCart() async {
    final res = await _client.delete(
      Uri.parse('$baseUrl/api/v1/cart'),
      headers: await _headers(),
    );
    return CartSummary.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<OrderDetail> checkout({
    required List<CartItemEntry> items,
    required String deliveryPin,
    required String deliveryAddress,
    required String idempotencyKey,
    double? deliveryLat,
    double? deliveryLng,
  }) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/orders/checkout'),
      headers: await _headers(extra: {'Idempotency-Key': idempotencyKey}),
      body: jsonEncode({
        'pricing_mode': 'AFTER_COLLECTION',
        'items': items
            .map((e) => {'inventory_id': e.inventoryId, 'quantity': e.quantity})
            .toList(),
        'delivery_pin': deliveryPin,
        'delivery_address': deliveryAddress,
        if (deliveryLat != null) 'delivery_lat': deliveryLat,
        if (deliveryLng != null) 'delivery_lng': deliveryLng,
      }),
    );
    return OrderDetail.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<OrderDetail> payWithTestFixture({
    required int orderId,
    String simulatedOutcome = 'captured',
  }) async {
    final signRes = await _client.post(
      Uri.parse('$baseUrl/api/v1/payments/razorpay/test-fixture/sign'),
      headers: await _headers(),
      body: jsonEncode({'order_id': orderId}),
    );
    final signed = _decodeResponse(signRes) as Map<String, dynamic>;

    final verifyRes = await _client.post(
      Uri.parse('$baseUrl/api/v1/payments/razorpay/verify'),
      headers: await _headers(),
      body: jsonEncode({
        'order_id': orderId,
        'razorpay_order_id': signed['razorpay_order_id'],
        'razorpay_payment_id': signed['razorpay_payment_id'],
        'razorpay_signature': signed['razorpay_signature'],
        'simulated_outcome': simulatedOutcome,
      }),
    );
    return OrderDetail.fromJson(
        _decodeResponse(verifyRes) as Map<String, dynamic>);
  }

  Future<List<OrderDetail>> fetchOrders() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/api/v1/orders'),
      headers: await _headers(),
    );
    final list = _decodeResponse(res) as List<dynamic>;
    return list
        .map((e) => OrderDetail.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<OrderDetail> cancelOrder(int orderId, String reason) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/orders/$orderId/cancel'),
      headers: await _headers(),
      body: jsonEncode({'reason': reason}),
    );
    return OrderDetail.fromJson(_decodeResponse(res) as Map<String, dynamic>);
  }

  Future<void> refreshDeliveryCode(int orderId) async {
    _decodeResponse(await _client.post(
        Uri.parse('$baseUrl/api/v1/orders/$orderId/otp/refresh'),
        headers: await _headers()));
  }

  Future<(int unreadCount, List<NotificationEntry> items)>
      fetchNotifications() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/api/v1/notifications'),
      headers: await _headers(),
    );
    final data = _decodeResponse(res) as Map<String, dynamic>;
    final unread = (data['unread_count'] as num?)?.toInt() ?? 0;
    final items = (data['items'] as List<dynamic>? ?? [])
        .map((e) => NotificationEntry.fromJson(e as Map<String, dynamic>))
        .toList();
    return (unread, items);
  }

  Future<void> markNotificationRead(int notificationId) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/notifications/$notificationId/read'),
      headers: await _headers(),
    );
    _decodeResponse(res);
  }

  Future<String> intake(String filename, Uint8List bytes) async {
    final req = http.MultipartRequest(
        'POST', Uri.parse('$baseUrl/api/v1/catalog/intake'));
    req.headers.addAll(await _headers());
    req.files
        .add(http.MultipartFile.fromBytes('file', bytes, filename: filename));
    final result =
        _decodeResponse(await http.Response.fromStream(await _client.send(req)))
            as Map<String, dynamic>;
    return result['text'] as String;
  }

  Future<Map<String, dynamic>> zones() async => _decodeResponse(
      await _client.get(Uri.parse('$baseUrl/api/v1/catalog/zones'),
          headers: await _headers())) as Map<String, dynamic>;

  Future<Map<String, dynamic>> places(
          String city, String query, double lat, double lng) async =>
      _decodeResponse(await _client.get(
          Uri.parse('$baseUrl/api/v1/catalog/places').replace(queryParameters: {
            'city': city,
            'query': query,
            'lat': '$lat',
            'lng': '$lng'
          }),
          headers: await _headers())) as Map<String, dynamic>;

  Future<void> verifyGatewayPayment(int orderId, String providerOrder,
      String payment, String signature) async {
    _decodeResponse(await _client.post(
        Uri.parse('$baseUrl/api/v1/payments/razorpay/verify'),
        headers: await _headers(),
        body: jsonEncode({
          'order_id': orderId,
          'razorpay_order_id': providerOrder,
          'razorpay_payment_id': payment,
          'razorpay_signature': signature
        })));
  }
}

class _TimedClient extends http.BaseClient {
  _TimedClient(this.inner);
  final http.Client inner;
  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) async {
    final response =
        await inner.send(request).timeout(const Duration(seconds: 40));
    final bytes =
        await response.stream.toBytes().timeout(const Duration(seconds: 40));
    return http.StreamedResponse(Stream.value(bytes), response.statusCode,
        headers: response.headers,
        request: response.request,
        reasonPhrase: response.reasonPhrase);
  }

  @override
  void close() => inner.close();
}
