import 'dart:convert';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:onecart_customer/src/api_client.dart';
import 'package:onecart_customer/src/app.dart';

void main() {
  testWidgets('renders mobile customer app, AI multi-store search, and OTP view',
      (tester) async {
    tester.view.physicalSize = const Size(1280, 960);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final mockClient = MockClient((request) async {
      final path = request.url.path;
      if (path == '/api/v1/auth/login') {
        return http.Response(
          jsonEncode({
            'access_token': 'tok-cust',
            'token_type': 'bearer',
            'user': {
              'id': 1,
              'full_name': 'Asha Customer',
              'email': 'customer1@onecart.local',
              'role': 'customer',
              'is_available': true,
            },
          }),
          200,
        );
      }
      if (path == '/api/v1/catalog/shops') {
        return http.Response(
          jsonEncode([
            {
              'id': 1,
              'name': 'FreshMart Groceries',
              'address': '12 MG Road',
              'pin_code': '560001',
              'items': [
                {
                  'inventory_id': 10,
                  'product_id': 1,
                  'sku': 'SKU-MILK',
                  'name': 'Organic Milk',
                  'unit': '1 L',
                  'category': 'Dairy',
                  'description': '',
                  'unit_price': '65.00',
                  'available_qty': 10,
                }
              ],
            },
            {
              'id': 2,
              'name': 'GreenLeaf Bakery',
              'address': '48 Indiranagar',
              'pin_code': '560038',
              'items': [
                {
                  'inventory_id': 20,
                  'product_id': 2,
                  'sku': 'SKU-BREAD',
                  'name': 'Sourdough Bread',
                  'unit': '1 loaf',
                  'category': 'Bakery',
                  'description': '',
                  'unit_price': '120.00',
                  'available_qty': 8,
                }
              ],
            },
          ]),
          200,
        );
      }
      if (path == '/api/v1/catalog/ai-search') {
        return http.Response(
          jsonEncode({
            'query': '1 coffee, 1 bread',
            'ai_summary':
                'AI connected 2 items across FreshMart Groceries & GreenLeaf Bakery.',
            'connected_shops': ['FreshMart Groceries', 'GreenLeaf Bakery'],
            'matched_items': [],
            'suggested_bundle': [
              {
                'inventory_id': 10,
                'shop_id': 1,
                'shop_name': 'FreshMart Groceries',
                'product_id': 1,
                'sku': 'SKU-MILK',
                'product_name': 'Organic Milk',
                'unit': '1 L',
                'quantity': 1,
                'unit_price': '65.00',
                'line_total': '65.00',
                'available_qty': 10,
              },
              {
                'inventory_id': 20,
                'shop_id': 2,
                'shop_name': 'GreenLeaf Bakery',
                'product_id': 2,
                'sku': 'SKU-BREAD',
                'product_name': 'Sourdough Bread',
                'unit': '1 loaf',
                'quantity': 1,
                'unit_price': '120.00',
                'line_total': '120.00',
                'available_qty': 8,
              },
            ],
            'bundle_pricing': {
              'items_subtotal': '185.00',
              'delivery_fee': '45.00',
              'platform_fee': '10.00',
              'tax_amount': '2.75',
              'discount_amount': '0.00',
              'total_amount': '242.75',
            },
          }),
          200,
        );
      }
      if (path == '/api/v1/cart') {
        return http.Response(
          jsonEncode({
            'items': [],
            'shop_count': 0,
            'can_checkout': false,
            'pricing': {
              'items_subtotal': '0.00',
              'delivery_fee': '0.00',
              'platform_fee': '0.00',
              'tax_amount': '0.00',
              'discount_amount': '0.00',
              'total_amount': '0.00',
            },
          }),
          200,
        );
      }
      if (path == '/api/v1/orders') {
        return http.Response(
          jsonEncode([
            {
              'id': 77,
              'status': 'OUT_FOR_DELIVERY',
              'status_label': 'Out for Delivery',
              'items_subtotal': '185.00',
              'delivery_fee': '45.00',
              'platform_fee': '10.00',
              'tax_amount': '2.75',
              'discount_amount': '0.00',
              'total_amount': '242.75',
              'delivery_pin': '560001',
              'delivery_address': '221B Residency Road',
              'courier_name': 'Rohan Courier',
              'pickups': [],
              'tracking': {'active': true, 'last_location_seq': 1},
              'otp': {'issued': true, 'customer_code': '654321'},
            }
          ]),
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

    final api = CustomerApiClient(
      baseUrl: 'http://localhost:8000',
      httpClient: mockClient,
    );
    await tester.pumpWidget(
      OneCartCustomerApp(
        apiBaseUrl: 'http://localhost:8000',
        apiClient: api,
        enablePolling: false,
      ),
    );

    expect(find.text('OneCart'), findsOneWidget);
    final emailField = find.widgetWithText(TextField, 'Customer Email');
    await tester.ensureVisible(emailField);
    await tester.enterText(emailField, 'customer1@onecart.local');

    final passwordField = find.widgetWithText(TextField, 'Password');
    await tester.ensureVisible(passwordField);
    await tester.enterText(passwordField, 'onecart-pass');

    final signInButton = find.text('Sign In & Browse Stores');
    await tester.ensureVisible(signInButton);
    await tester.tap(signInButton);
    await tester.pumpAndSettle();

    expect(find.text('AI Multi-Store Search'), findsOneWidget);
    final promptChip = find.text('1 coffee, 1 bread');
    await tester.ensureVisible(promptChip);
    await tester.pumpAndSettle();
    await tester.tap(promptChip);
    await tester.pumpAndSettle();

    expect(find.text('Review basket · Est. ₹242.75'), findsOneWidget);

    await tester.tap(find.text('Orders (1)'));
    await tester.pumpAndSettle();

    expect(find.text('Order #77'), findsOneWidget);
    expect(find.text('654321'), findsOneWidget);
  });
}
