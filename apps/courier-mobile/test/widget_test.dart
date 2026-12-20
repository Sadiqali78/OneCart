import 'dart:convert';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:onecart_courier/src/api_client.dart';
import 'package:onecart_courier/src/app.dart';

void main() {
  testWidgets('courier mobile app sign-in, offer accept, and OTP handover flow',
      (tester) async {
    tester.view.physicalSize = const Size(1280, 960);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    var accepted = false;
    final mockClient = MockClient((request) async {
      final path = request.url.path;
      if (path == '/api/v1/auth/login') {
        return http.Response(
          jsonEncode({
            'access_token': 'tok-courier',
            'token_type': 'bearer',
            'user': {
              'id': 3,
              'full_name': 'Rohan Courier',
              'email': 'courier1@onecart.local',
              'role': 'courier',
              'is_available': true,
            },
          }),
          200,
        );
      }
      if (path == '/api/v1/courier/offers/55/accept') {
        accepted = true;
        return http.Response('{}', 200);
      }
      if (path == '/api/v1/courier/workspace') {
        if (!accepted) {
          return http.Response(
            jsonEncode({
              'courier': {
                'id': 3,
                'full_name': 'Rohan Courier',
                'email': 'courier1@onecart.local',
                'role': 'courier',
                'is_available': true,
              },
              'next_action': 'RESPOND_TO_OFFER',
              'pending_offer': {
                'id': 55,
                'order_id': 91,
                'status': 'PENDING',
                'expires_at': DateTime.now()
                    .toUtc()
                    .add(const Duration(seconds: 40))
                    .toIso8601String(),
              },
              'pending_offer_order': {
                'id': 91,
                'customer_name': 'Asha Customer',
                'status': 'AWAITING_COURIER_ACCEPTANCE',
                'status_label': 'Awaiting Courier Acceptance',
                'total_amount': '240.00',
                'delivery_pin': '560001',
                'delivery_address': '221B Residency Road',
                'pickups': [
                  {
                    'id': 1,
                    'shop_name': 'FreshMart Groceries',
                    'shop_address': '12 MG Road',
                    'status': 'PENDING',
                    'items': [],
                  },
                  {
                    'id': 2,
                    'shop_name': 'GreenLeaf Bakery',
                    'shop_address': '48 Indiranagar',
                    'status': 'PENDING',
                    'items': [],
                  },
                ],
                'otp': {'verified': false},
                'tracking': {'last_location_seq': 0},
              },
            }),
            200,
          );
        }
        return http.Response(
          jsonEncode({
            'courier': {
              'id': 3,
              'full_name': 'Rohan Courier',
              'email': 'courier1@onecart.local',
              'role': 'courier',
              'is_available': true,
            },
            'next_action': 'VERIFY_OTP',
            'active_assignment_id': 55,
            'active_order': {
              'id': 91,
              'customer_name': 'Asha Customer',
              'status': 'OUT_FOR_DELIVERY',
              'status_label': 'Out for Delivery',
              'total_amount': '240.00',
              'delivery_pin': '560001',
              'delivery_address': '221B Residency Road',
              'pickups': [
                {
                  'id': 1,
                  'shop_name': 'FreshMart Groceries',
                  'shop_address': '12 MG Road',
                  'status': 'PICKED_UP',
                  'items': [],
                },
                {
                  'id': 2,
                  'shop_name': 'GreenLeaf Bakery',
                  'shop_address': '48 Indiranagar',
                  'status': 'PICKED_UP',
                  'items': [],
                },
              ],
              'otp': {'verified': false},
              'tracking': {
                'last_location_seq': 1,
                'last_lat': 12.97,
                'last_lng': 77.59
              },
            },
          }),
          200,
        );
      }
      if (path == '/api/v1/notifications') {
        return http.Response(
          jsonEncode({'unread_count': 0, 'items': []}),
          200,
        );
      }
      return http.Response('{}', 404);
    });

    final api = CourierApiClient(
      baseUrl: 'http://localhost:8000',
      httpClient: mockClient,
    );
    await tester.pumpWidget(
      OneCartCourierApp(
        apiBaseUrl: 'http://localhost:8000',
        apiClient: api,
        enablePolling: false,
      ),
    );

    expect(find.text('OneCart Courier'), findsOneWidget);
    await tester.tap(find.text('Sign In to Rider App'));
    await tester.pumpAndSettle();

    expect(find.text('New Offer · Order #91'), findsOneWidget);
    await tester.tap(find.text('Accept Offer'));
    await tester.pumpAndSettle();

    expect(find.text('Active Order #91'), findsOneWidget);
    expect(find.text('Customer Handover & Delivery OTP'), findsOneWidget);
    expect(find.text('Mark Delivered'), findsOneWidget);
  });
}
