import 'dart:convert';
import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:onecart_customer/src/api_client.dart';
import 'package:onecart_customer/src/app.dart';

http.Response _jsonResponse(Object data, [int statusCode = 200]) =>
    http.Response.bytes(
      utf8.encode(jsonEncode(data)),
      statusCode,
      // Mimic FastAPI JSONResponse header (no charset param) to verify UTF-8 decoding
      headers: const {'content-type': 'application/json'},
    );

Map<String, dynamic> _emptyCartJson() => {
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
    };

Map<String, dynamic> _hotelSearchResponseJson({
  String query = 'nearest veg family hotel with dosa',
  String detectedLanguage = 'en',
  String summary = 'Nearest Pure Veg Family-Friendly Hotel • Dish: dosa',
  List<Map<String, dynamic>>? results,
}) {
  final list = results ??
      [
        {
          'id': 'catalog:4',
          'shop_id': 4,
          'name': 'Annapoorna Pure Veg Bhavan',
          'address': 'DB Road, RS Puram, Coimbatore',
          'area': 'RS Puram',
          'city': 'Coimbatore',
          'pin_code': '641002',
          'category': 'hotel',
          'cuisines': ['South Indian', 'Tiffin'],
          'lat': 11.0086,
          'lng': 76.9516,
          'distance_km': 0.72,
          'estimated_eta_min': 14,
          'rating': 4.7,
          'review_count': 1240,
          'customer_friendly_score': 95,
          'price_tier': 'budget',
          'price_symbol': '₹',
          'avg_item_price': '80.00',
          'is_veg': true,
          'family_friendly': true,
          'hygienic': true,
          'ac_dining': true,
          'dine_in': true,
          'is_open': true,
          'open_hours': '06:30–22:30',
          'highlights': [
            'Pure Veg',
            'Family-Friendly',
            'Hygienic Kitchen',
            'Budget-Friendly',
          ],
          'match_reasons': [
            'Pure vegetarian match',
            'Nearest match (0.72 km)',
          ],
          'specialties': ['Pure Veg', 'Ghee Roast Dosa'],
          'source': 'catalog',
          'orderable': true,
          'relevance_score': 9.5,
          'rank_score': 94.2,
          'menu_items': [
            {
              'inventory_id': 901,
              'product_id': 91,
              'sku': 'SKU-HOT-DOSA',
              'name': 'Ghee Roast Dosa',
              'unit': '1 pc',
              'category': 'Tiffin',
              'description': 'Crispy golden dosa with sambar and chutneys.',
              'unit_price': '95.00',
              'available_qty': 80,
              'ordering_allowed': true,
              'is_match': true,
            },
          ],
        },
        {
          'id': 'places:ext-1',
          'shop_id': null,
          'name': 'Hotel Saravana Corner',
          'address': 'Race Course Road, Coimbatore',
          'area': 'Race Course',
          'city': 'Coimbatore',
          'pin_code': '641018',
          'category': 'restaurant',
          'cuisines': ['South Indian'],
          'lat': 11.0002,
          'lng': 76.9718,
          'distance_km': 1.35,
          'estimated_eta_min': 22,
          'rating': 4.3,
          'review_count': 410,
          'customer_friendly_score': 78,
          'price_tier': 'moderate',
          'price_symbol': '₹₹',
          'is_veg': true,
          'family_friendly': true,
          'is_open': false,
          'highlights': ['Pure Veg'],
          'match_reasons': ['Highly rated nearby'],
          'specialties': ['Meals'],
          'source': 'places',
          'orderable': false,
          'relevance_score': 7.1,
          'rank_score': 71.0,
          'menu_items': [],
        },
      ];
  return {
    'query': query,
    'city': 'Coimbatore',
    'user_lat': 11.0168,
    'user_lng': 76.9558,
    'ai_summary': 'Found ${list.length} customer-friendly hotel(s) near you.',
    'parsed_intent': {
      'raw_query': query,
      'category': 'hotel',
      'cuisines': ['South Indian'],
      'dietary': 'veg',
      'price_tier': 'any',
      'family_friendly': true,
      'nearest_requested': true,
      'dish_keywords': ['dosa'],
      'detected_language': detectedLanguage,
      'summary': summary,
    },
    'results': list,
    'total_results': list.length,
    'applied_filters': {'sort_by': 'smart'},
    'clarifications': [],
    'extraction_mode': 'local_hybrid',
    'fallback_used': true,
    'places_provider_status': 'unconfigured',
  };
}

Future<void> _signIn(WidgetTester tester) async {
  await tester.enterText(
      find.widgetWithText(TextField, 'Customer Email'), 'asha@onecart.local');
  await tester.enterText(
      find.widgetWithText(TextField, 'Password'), 'onecart-pass');
  await tester.tap(find.text('Sign In & Browse Stores'));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets(
      'AI Hotel Finder displays parsed intent, ranked cards, discovery-only badge, and supports Add to Cart & filters',
      (tester) async {
    tester.view.physicalSize = const Size(412, 920);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    final capturedBodies = <Map<String, dynamic>>[];

    final mockClient = MockClient((request) async {
      final path = request.url.path;
      if (path == '/api/v1/auth/login') {
        return _jsonResponse({
          'access_token': 'tok-cust',
          'user': {
            'id': 1,
            'full_name': 'Asha Customer',
            'email': 'asha@onecart.local',
            'role': 'customer',
          },
        });
      }
      if (path == '/api/v1/catalog/shops') {
        return _jsonResponse([]);
      }
      if (path == '/api/v1/cart' && request.method == 'GET') {
        return _jsonResponse(_emptyCartJson());
      }
      if (path == '/api/v1/cart/items' && request.method == 'PUT') {
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        expect(body['inventory_id'], 901);
        expect(body['quantity'], 1);
        return _jsonResponse({
          'items': [
            {
              'inventory_id': 901,
              'shop_id': 4,
              'shop_name': 'Annapoorna Pure Veg Bhavan',
              'product_name': 'Ghee Roast Dosa',
              'unit': '1 pc',
              'quantity': 1,
              'unit_price': '95.00',
              'line_total': '95.00',
            },
          ],
          'shop_count': 1,
          'can_checkout': true,
          'pricing': {
            'items_subtotal': '95.00',
            'delivery_fee': '30.00',
            'platform_fee': '10.00',
            'tax_amount': '2.00',
            'discount_amount': '0.00',
            'total_amount': '137.00',
          },
        });
      }
      if (path == '/api/v1/orders') {
        return _jsonResponse([]);
      }
      if (path == '/api/v1/notifications') {
        return _jsonResponse({'unread_count': 0, 'items': []});
      }
      if (path == '/api/v1/catalog/ai-hotels' && request.method == 'POST') {
        final body = jsonDecode(request.body) as Map<String, dynamic>;
        capturedBodies.add(body);
        final isTanglish = (body['query'] as String? ?? '').contains('saapadu');
        return _jsonResponse(_hotelSearchResponseJson(
          query: body['query'] as String? ?? '',
          detectedLanguage: isTanglish ? 'tanglish' : 'en',
          summary: isTanglish
              ? 'Nearest Pure Veg Meals • Tanglish intent'
              : 'Nearest Pure Veg Family-Friendly Hotel • Dish: dosa',
        ));
      }
      return _jsonResponse({}, 404);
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

    await _signIn(tester);

    // Existing AI Multi-Store Search remains preserved
    expect(find.text('AI Multi-Store Search'), findsOneWidget);
    // Open Hotels tab via shortcut banner
    await tester.tap(find.text('AI Hotel & Restaurant Finder'));
    await tester.pumpAndSettle();

    expect(capturedBodies, isNotEmpty);
    expect(capturedBodies.first['city'], 'Coimbatore');
    expect(capturedBodies.first['lat'], closeTo(11.0168, 0.001));
    expect(capturedBodies.first['lng'], closeTo(76.9558, 0.001));

    // Parsed intent summary & metadata
    expect(find.text('AI Intent'), findsOneWidget);
    expect(find.text('EN'), findsOneWidget);
    expect(find.text('Local AI hybrid'), findsOneWidget);
    expect(find.text('Annapoorna Pure Veg Bhavan'), findsOneWidget);
    expect(find.text('0.72 km'), findsOneWidget);
    expect(find.text('14 min'), findsOneWidget);
    expect(find.text('4.7 (1240)'), findsOneWidget);
    expect(find.text('95'), findsOneWidget);
    expect(find.text('Friendly'), findsWidgets);
    expect(find.text('₹ Budget'), findsOneWidget);
    expect(find.text('Orderable'), findsOneWidget);
    expect(find.text('Pure vegetarian match'), findsOneWidget);
    expect(find.text('Ghee Roast Dosa'), findsOneWidget);

    // Add catalog menu item to cart right from hotel card
    final hotelsScrollable = find
        .descendant(
          of: find.byKey(const Key('hotels_list')),
          matching: find.byType(Scrollable),
        )
        .first;
    await tester.scrollUntilVisible(
      find.text('ADD'),
      200,
      scrollable: hotelsScrollable,
    );
    await tester.pumpAndSettle();
    await tester.tap(find.text('ADD'));
    await tester.pumpAndSettle();

    expect(find.text('Estimate ₹137.00 incl. fees'), findsOneWidget);
    expect(find.text('Checkout →'), findsOneWidget);

    // Verify external place shows Discovery only indicator
    await tester.scrollUntilVisible(
      find.text('Hotel Saravana Corner'),
      200,
      scrollable: hotelsScrollable,
    );
    await tester.pumpAndSettle();
    expect(find.text('Discovery only'), findsOneWidget);
    expect(
      find.text(
          'Discovery only — external place not yet linked to OneCart catalog ordering.'),
      findsOneWidget,
    );

    // Scroll back up to test filters & Tanglish quick chip
    await tester.scrollUntilVisible(
      find.widgetWithText(FilterChip, 'Pure Veg'),
      -250,
      scrollable: hotelsScrollable,
    );
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilterChip, 'Pure Veg'));
    await tester.pumpAndSettle();
    expect(capturedBodies.last['veg_only'], true);

    await tester.ensureVisible(find.text('Veg saapadu near me'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Veg saapadu near me'));
    await tester.pumpAndSettle();
    expect(capturedBodies.last['query'], 'Veg saapadu near me');
    expect(find.text('Tanglish'), findsOneWidget);
  });

  testWidgets('AI Hotel Finder handles error retry and empty state cleanly',
      (tester) async {
    tester.view.physicalSize = const Size(412, 920);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    var attempts = 0;

    final mockClient = MockClient((request) async {
      final path = request.url.path;
      if (path == '/api/v1/auth/login') {
        return _jsonResponse({
          'access_token': 'tok-cust',
          'user': {
            'id': 1,
            'full_name': 'Asha Customer',
            'email': 'asha@onecart.local',
            'role': 'customer',
          },
        });
      }
      if (path == '/api/v1/catalog/shops') {
        return _jsonResponse([]);
      }
      if (path == '/api/v1/cart') {
        return _jsonResponse(_emptyCartJson());
      }
      if (path == '/api/v1/orders') {
        return _jsonResponse([]);
      }
      if (path == '/api/v1/notifications') {
        return _jsonResponse({'unread_count': 0, 'items': []});
      }
      if (path == '/api/v1/catalog/ai-hotels') {
        attempts++;
        if (attempts == 1) {
          return _jsonResponse(
              {'detail': 'Hotel search temporarily unavailable'}, 503);
        }
        return _jsonResponse(_hotelSearchResponseJson(results: []));
      }
      return _jsonResponse({}, 404);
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

    await _signIn(tester);
    await tester.tap(find.text('Hotels'));
    await tester.pumpAndSettle();

    // Error state rendered with Retry button
    expect(find.text('Hotel search temporarily unavailable'), findsOneWidget);
    await tester.tap(find.text('Retry'));
    await tester.pumpAndSettle();

    // Empty state rendered after retry
    expect(
        find.text('No matching hotels or restaurants found'), findsOneWidget);
  });
}
