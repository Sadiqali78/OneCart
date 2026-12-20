import 'dart:async';
import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:onecart_customer/src/api_client.dart';

void main() {
  test('email login preserves password and rejects a staff account', () async {
    final api = CustomerApiClient(
        baseUrl: 'https://example.test',
        httpClient: MockClient((req) async {
          expect(jsonDecode(req.body)['password'], ' password with spaces ');
          return http.Response(
              jsonEncode({
                'access_token': 'staff-token',
                'user': {
                  'id': 1,
                  'role': 'admin',
                  'email': 'staff@example.test',
                  'full_name': 'Staff',
                }
              }),
              200);
        }));
    await expectLater(api.login('staff@example.test', ' password with spaces '),
        throwsA(isA<ApiException>()));
    expect(api.token, isNull);
  });

  test('a late token refresh cannot restore a signed-out session', () async {
    final refresh = Completer<String?>();
    var requests = 0;
    final api = CustomerApiClient(
        baseUrl: 'https://example.test',
        httpClient: MockClient((req) async {
          requests++;
          return http.Response('[]', 200);
        }));
    api.token = 'old-session';
    api.refreshedToken = () => refresh.future;
    final orders = api.fetchOrders();
    api.token = null;
    api.refreshedToken = null;
    final assertion = expectLater(orders, throwsA(isA<ApiException>()));
    refresh.complete('late-token');
    await assertion;
    expect(api.token, isNull);
    expect(requests, 0);
  });

  test('Firebase token renewal reaches authenticated requests', () async {
    final api = CustomerApiClient(
        baseUrl: 'https://example.test',
        httpClient: MockClient((req) async {
          expect(req.headers['Authorization'], 'Bearer firebase:fresh-token');
          return http.Response('[]', 200);
        }));
    api.token = 'firebase:old-token';
    api.refreshedToken = () async => 'fresh-token';
    expect(await api.fetchOrders(), isEmpty);
  });
}
