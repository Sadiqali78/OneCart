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

class CourierApiClient {
  CourierApiClient({
    required this.baseUrl,
    http.Client? httpClient,
    SecureSessionStore? sessionStore,
  })  : _client = httpClient ?? http.Client(),
        sessionStore = sessionStore ?? SecureSessionStore();

  final String baseUrl;
  final http.Client _client;
  final SecureSessionStore sessionStore;
  String? token;
  String? refreshToken;

  Map<String, String> _headers() => {
        'Content-Type': 'application/json',
        if (token != null) 'Authorization': 'Bearer $token',
      };

  dynamic _decode(http.Response res) {
    if (res.statusCode >= 200 && res.statusCode < 300) {
      if (res.body.isEmpty) return null;
      return jsonDecode(res.body);
    }
    final authReason = res.headers['x-auth-reason'];
    String detail = 'Request failed (${res.statusCode})';
    try {
      final parsed = jsonDecode(res.body);
      if (parsed is Map && parsed['detail'] != null) {
        detail = parsed['detail'].toString();
      }
    } catch (_) {}
    if (res.statusCode == 401 && authReason == 'SESSION_SUPERSEDED') {
      detail = 'Signed out because your account signed in on another device.';
    } else if (res.statusCode == 401 && authReason == 'ACCOUNT_SUSPENDED') {
      detail = 'Your courier account has been suspended. Contact operations.';
    }
    throw ApiException(detail, res.statusCode, authReason);
  }

  Future<CourierUser> login(String email, String password) async {
    final deviceId = await sessionStore.readDeviceId();
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/auth/login'),
      headers: _headers(),
      body: jsonEncode({
        'email': email,
        'password': password,
        'client_type': 'mobile',
        if (deviceId != null) 'device_id': deviceId,
      }),
    );
    final data = _decode(res) as Map<String, dynamic>;
    final user = CourierUser.fromJson(data['user'] as Map<String, dynamic>);
    if (user.role != 'courier') {
      throw const ApiException('Please sign in with a courier account.');
    }
    token = data['access_token'] as String;
    refreshToken = data['refresh_token'] as String?;
    await sessionStore.saveSession(accessToken: token!, refreshToken: refreshToken);
    return user;
  }

  Future<Map<String, dynamic>> requestEnrollmentOtp(String email, String phone,
      {bool resend = false}) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/auth/courier/enroll/request'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'email': email, 'phone': phone, 'resend': resend}),
    );
    return _decode(res) as Map<String, dynamic>;
  }

  Future<CourierUser> verifyEnrollmentOtp(
      String email, String phone, String code) async {
    final deviceId = await sessionStore.readDeviceId();
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/auth/courier/enroll/verify'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'email': email,
        'phone': phone,
        'code': code,
        if (deviceId != null) 'device_id': deviceId,
      }),
    );
    final data = _decode(res) as Map<String, dynamic>;
    final user = CourierUser.fromJson(data['user'] as Map<String, dynamic>);
    token = data['access_token'] as String;
    refreshToken = data['refresh_token'] as String?;
    await sessionStore.saveSession(accessToken: token!, refreshToken: refreshToken);
    return user;
  }

  Future<bool> refreshSession() async {
    final rt = refreshToken ?? await sessionStore.readRefreshToken();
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
    final data = _decode(res) as Map<String, dynamic>;
    token = data['access_token'] as String;
    refreshToken = data['refresh_token'] as String?;
    await sessionStore.saveSession(accessToken: token!, refreshToken: refreshToken);
    return true;
  }

  Future<void> logout() async {
    if (token != null) {
      try {
        await _client.post(Uri.parse('$baseUrl/api/v1/auth/logout'), headers: _headers());
      } catch (_) {}
    }
    await clearLocalSession();
  }

  Future<void> clearLocalSession() async {
    token = null;
    refreshToken = null;
    await sessionStore.clearSession();
  }

  Future<CourierUser> updateAvailability(bool isAvailable) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/courier/availability'),
      headers: _headers(),
      body: jsonEncode({'is_available': isAvailable}),
    );
    return CourierUser.fromJson(_decode(res) as Map<String, dynamic>);
  }

  Future<CourierWorkspace> fetchWorkspace() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/api/v1/courier/workspace'),
      headers: _headers(),
    );
    return CourierWorkspace.fromJson(_decode(res) as Map<String, dynamic>);
  }

  Future<void> acceptOffer(int offerId) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/courier/offers/$offerId/accept'),
      headers: _headers(),
    );
    _decode(res);
  }

  Future<void> declineOffer(int offerId) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/courier/offers/$offerId/decline'),
      headers: _headers(),
    );
    _decode(res);
  }

  Future<void> postLocation({
    required int orderId,
    required int assignmentId,
    required double lat,
    required double lng,
    required int seq,
  }) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/courier/orders/$orderId/location'),
      headers: _headers(),
      body: jsonEncode({
        'assignment_id': assignmentId,
        'lat': lat,
        'lng': lng,
        'seq': seq,
        'recorded_at': DateTime.now().toUtc().toIso8601String(),
      }),
    );
    _decode(res);
  }

  Future<void> toggleChecklistItem({
    required int orderId,
    required int pickupId,
    required int itemId,
    required bool isPicked,
  }) async {
    final res = await _client.post(
      Uri.parse(
          '$baseUrl/api/v1/courier/orders/$orderId/pickups/$pickupId/items/$itemId/check'),
      headers: _headers(),
      body: jsonEncode({'is_picked': isPicked}),
    );
    _decode(res);
  }

  Future<void> recordPurchase({
    required int orderId,
    required int pickupId,
    required double actualAmount,
    required String paymentMethod,
    String? receiptNumber,
    int? documentId,
  }) async {
    final res = await _client.post(
      Uri.parse(
          '$baseUrl/api/v1/courier/orders/$orderId/pickups/$pickupId/purchase'),
      headers: _headers(),
      body: jsonEncode({
        'actual_amount': actualAmount,
        'payment_method': paymentMethod,
        if (receiptNumber != null && receiptNumber.isNotEmpty)
          'receipt_number': receiptNumber,
        if (documentId != null) 'document_id': documentId,
      }),
    );
    _decode(res);
  }

  Future<int> scanDocumentText({
    required String docType,
    required int orderId,
    int? pickupId,
    required String filename,
    required String contentText,
  }) async {
    final req = http.MultipartRequest(
      'POST',
      Uri.parse('$baseUrl/api/v1/documents/scan'),
    );
    if (token != null) {
      req.headers['Authorization'] = 'Bearer $token';
    }
    req.fields['doc_type'] = docType;
    req.fields['order_id'] = '$orderId';
    if (pickupId != null) {
      req.fields['pickup_id'] = '$pickupId';
    }
    req.files.add(
      http.MultipartFile.fromString('file', contentText, filename: filename),
    );
    final streamed = await _client.send(req);
    final res = await http.Response.fromStream(streamed);
    final data = _decode(res) as Map<String, dynamic>;
    return (data['id'] as num).toInt();
  }

  Future<void> confirmPickup(int orderId, int pickupId) async {
    final res = await _client.post(
      Uri.parse(
          '$baseUrl/api/v1/courier/orders/$orderId/pickups/$pickupId/confirm'),
      headers: _headers(),
    );
    _decode(res);
  }

  Future<void> arriveAtShop(int orderId, int pickupId) async {
    _decode(await _client.post(
      Uri.parse(
          '$baseUrl/api/v1/courier/orders/$orderId/pickups/$pickupId/arrive'),
      headers: _headers(),
    ));
  }

  Future<void> verifyOtp(int orderId, String otp) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/courier/orders/$orderId/otp/verify'),
      headers: _headers(),
      body: jsonEncode({'otp': otp}),
    );
    _decode(res);
  }

  Future<void> deliverOrder(int orderId) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/courier/orders/$orderId/deliver'),
      headers: _headers(),
    );
    _decode(res);
  }

  Future<(int unreadCount, List<NotificationEntry> items)>
      fetchNotifications() async {
    final res = await _client.get(
      Uri.parse('$baseUrl/api/v1/notifications'),
      headers: _headers(),
    );
    final data = _decode(res) as Map<String, dynamic>;
    final unread = (data['unread_count'] as num?)?.toInt() ?? 0;
    final items = (data['items'] as List<dynamic>? ?? [])
        .map((e) => NotificationEntry.fromJson(e as Map<String, dynamic>))
        .toList();
    return (unread, items);
  }

  Future<void> markNotificationRead(int notificationId) async {
    final res = await _client.post(
      Uri.parse('$baseUrl/api/v1/notifications/$notificationId/read'),
      headers: _headers(),
    );
    _decode(res);
  }

  Future<int> scanReceiptPhoto(
      int orderId, int pickupId, String filename, Uint8List bytes,
      {String docType = 'SHOP_RECEIPT'}) async {
    final req = http.MultipartRequest(
        'POST', Uri.parse('$baseUrl/api/v1/documents/scan'));
    req.headers['Authorization'] = 'Bearer $token';
    req.fields['doc_type'] = docType;
    req.fields['order_id'] = '$orderId';
    if (pickupId > 0) req.fields['pickup_id'] = '$pickupId';
    req.files
        .add(http.MultipartFile.fromBytes('file', bytes, filename: filename));
    final data =
        _decode(await http.Response.fromStream(await _client.send(req)))
            as Map<String, dynamic>;
    return (data['id'] as num).toInt();
  }

  Future<Map<String, dynamic>> wallet() async =>
      _decode(await _client.get(Uri.parse('$baseUrl/api/v1/courier/wallet'),
          headers: _headers())) as Map<String, dynamic>;
}
