class UserProfile {
  const UserProfile({
    required this.id,
    required this.fullName,
    required this.email,
    required this.role,
    this.phone,
  });

  final int id;
  final String fullName;
  final String email;
  final String role;
  final String? phone;

  factory UserProfile.fromJson(Map<String, dynamic> json) => UserProfile(
        id: (json['id'] as num).toInt(),
        fullName: json['full_name'] as String? ?? '',
        email: json['email'] as String? ?? '',
        role: json['role'] as String? ?? 'customer',
        phone: json['phone'] as String?,
      );
}

class CatalogItem {
  const CatalogItem({
    required this.inventoryId,
    required this.productId,
    required this.sku,
    required this.name,
    required this.unit,
    required this.category,
    required this.description,
    required this.unitPrice,
    required this.availableQty,
    this.orderingAllowed = true,
  });

  final int inventoryId;
  final int productId;
  final String sku;
  final String name;
  final String unit;
  final String category;
  final String description;
  final String unitPrice;
  final int availableQty;
  final bool orderingAllowed;

  factory CatalogItem.fromJson(Map<String, dynamic> json) => CatalogItem(
        inventoryId: (json['inventory_id'] as num).toInt(),
        productId: (json['product_id'] as num).toInt(),
        sku: json['sku'] as String? ?? '',
        name: json['name'] as String? ?? '',
        unit: json['unit'] as String? ?? '',
        category: json['category'] as String? ?? 'General',
        description: json['description'] as String? ?? '',
        unitPrice: json['unit_price'].toString(),
        availableQty: (json['available_qty'] as num?)?.toInt() ?? 0,
        orderingAllowed: json['ordering_allowed'] as bool? ?? true,
      );
}

class ShopCatalog {
  const ShopCatalog({
    required this.id,
    required this.name,
    required this.address,
    required this.pinCode,
    this.city = "Coimbatore",
    required this.items,
  });

  final int id;
  final String name;
  final String address;
  final String pinCode;
  final String city;
  final List<CatalogItem> items;

  factory ShopCatalog.fromJson(Map<String, dynamic> json) => ShopCatalog(
        id: (json['id'] as num).toInt(),
        name: json['name'] as String? ?? '',
        address: json['address'] as String? ?? '',
        pinCode: json['pin_code'] as String? ?? '',
        city: json['city'] as String? ?? 'Coimbatore',
        items: (json['items'] as List<dynamic>? ?? [])
            .map((e) => CatalogItem.fromJson(e as Map<String, dynamic>))
            .toList(),
      );
}

class PricingBreakdown {
  const PricingBreakdown({
    required this.itemsSubtotal,
    required this.deliveryFee,
    required this.platformFee,
    required this.taxAmount,
    required this.discountAmount,
    required this.totalAmount,
  });

  final String itemsSubtotal;
  final String deliveryFee;
  final String platformFee;
  final String taxAmount;
  final String discountAmount;
  final String totalAmount;

  factory PricingBreakdown.fromJson(Map<String, dynamic> json) =>
      PricingBreakdown(
        itemsSubtotal: json['items_subtotal'].toString(),
        deliveryFee: json['delivery_fee'].toString(),
        platformFee: json['platform_fee'].toString(),
        taxAmount: json['tax_amount'].toString(),
        discountAmount: json['discount_amount'].toString(),
        totalAmount: json['total_amount'].toString(),
      );
}

class CartItemEntry {
  const CartItemEntry({
    required this.inventoryId,
    required this.shopId,
    required this.shopName,
    required this.productName,
    required this.unit,
    required this.quantity,
    required this.unitPrice,
    required this.lineTotal,
  });

  final int inventoryId;
  final int shopId;
  final String shopName;
  final String productName;
  final String unit;
  final int quantity;
  final String unitPrice;
  final String lineTotal;

  factory CartItemEntry.fromJson(Map<String, dynamic> json) => CartItemEntry(
        inventoryId: (json['inventory_id'] as num).toInt(),
        shopId: (json['shop_id'] as num).toInt(),
        shopName: json['shop_name'] as String? ?? '',
        productName: json['product_name'] as String? ?? '',
        unit: json['unit'] as String? ?? '',
        quantity: (json['quantity'] as num).toInt(),
        unitPrice: json['unit_price'].toString(),
        lineTotal: json['line_total'].toString(),
      );
}

class CartSummary {
  const CartSummary({
    required this.items,
    required this.shopCount,
    required this.canCheckout,
    required this.pricing,
  });

  final List<CartItemEntry> items;
  final int shopCount;
  final bool canCheckout;
  final PricingBreakdown pricing;

  factory CartSummary.fromJson(Map<String, dynamic> json) => CartSummary(
        items: (json['items'] as List<dynamic>? ?? [])
            .map((e) => CartItemEntry.fromJson(e as Map<String, dynamic>))
            .toList(),
        shopCount: (json['shop_count'] as num?)?.toInt() ?? 0,
        canCheckout: json['can_checkout'] as bool? ?? false,
        pricing:
            PricingBreakdown.fromJson(json['pricing'] as Map<String, dynamic>),
      );
}

class OrderItemDetail {
  const OrderItemDetail({
    required this.id,
    required this.productName,
    required this.quantity,
    required this.lineTotal,
    required this.isPicked,
  });

  final int id;
  final String productName;
  final int quantity;
  final String lineTotal;
  final bool isPicked;

  factory OrderItemDetail.fromJson(Map<String, dynamic> json) =>
      OrderItemDetail(
        id: (json['id'] as num).toInt(),
        productName: json['product_name'] as String? ?? '',
        quantity: (json['quantity'] as num).toInt(),
        lineTotal: json['line_total'].toString(),
        isPicked: json['is_picked'] as bool? ?? false,
      );
}

class PickupDetail {
  const PickupDetail({
    required this.id,
    required this.shopName,
    required this.shopAddress,
    required this.status,
    required this.items,
    this.purchase,
  });

  final int id;
  final Map<String, dynamic>? purchase;
  final String shopName;
  final String shopAddress;
  final String status;
  final List<OrderItemDetail> items;

  factory PickupDetail.fromJson(Map<String, dynamic> json) => PickupDetail(
        id: (json['id'] as num).toInt(),
        shopName: json['shop_name'] as String? ?? '',
        purchase: json['purchase'] as Map<String, dynamic>?,
        shopAddress: json['shop_address'] as String? ?? '',
        status: json['status'] as String? ?? 'PENDING',
        items: (json['items'] as List<dynamic>? ?? [])
            .map((e) => OrderItemDetail.fromJson(e as Map<String, dynamic>))
            .toList(),
      );
}

class OrderDetail {
  const OrderDetail({
    this.pricingMode = 'PREPAID',
    this.estimatedTotal,
    this.priceFinalizedAt,
    required this.id,
    required this.status,
    required this.statusLabel,
    required this.itemsSubtotal,
    required this.deliveryFee,
    required this.platformFee,
    required this.taxAmount,
    required this.totalAmount,
    required this.deliveryPin,
    required this.deliveryAddress,
    required this.pickups,
    this.courierName,
    this.paymentStatus,
    this.providerOrderId,
    this.paymentKey,
    this.amountPaise,
    this.lastLocationAt,
    this.deliveryLat,
    this.deliveryLng,
    this.events = const [],
    this.trackingActive = false,
    this.lastLat,
    this.lastLng,
    this.lastSeq = 0,
    this.otpIssued = false,
    this.customerOtp,
  });

  final int id;
  final String pricingMode;
  final String? estimatedTotal, priceFinalizedAt;
  bool get awaitingFinalPrice =>
      pricingMode == 'AFTER_COLLECTION' && priceFinalizedAt == null;
  bool get canPay =>
      paymentStatus != 'VERIFIED' &&
      providerOrderId != null &&
      (status == 'PAYMENT_PENDING' ||
          (status == 'OUT_FOR_DELIVERY' && priceFinalizedAt != null));
  final String status;
  final String statusLabel;
  final String itemsSubtotal;
  final String deliveryFee;
  final String platformFee;
  final String taxAmount;
  final String totalAmount;
  final String deliveryPin;
  final String deliveryAddress;
  final List<PickupDetail> pickups;
  final String? courierName;
  final String? paymentStatus;
  final String? providerOrderId;
  final String? paymentKey;
  final int? amountPaise;
  final String? lastLocationAt;
  final double? deliveryLat, deliveryLng;
  final List<Map<String, dynamic>> events;
  final bool trackingActive;
  final double? lastLat;
  final double? lastLng;
  final int lastSeq;
  final bool otpIssued;
  final String? customerOtp;

  factory OrderDetail.fromJson(Map<String, dynamic> json) {
    final payment = json['payment'] as Map<String, dynamic>?;
    final tracking = json['tracking'] as Map<String, dynamic>? ?? {};
    final otp = json['otp'] as Map<String, dynamic>? ?? {};
    return OrderDetail(
      pricingMode: json['pricing_mode'] as String? ?? 'PREPAID',
      estimatedTotal: json['estimated_total']?.toString(),
      priceFinalizedAt: json['price_finalized_at'] as String?,
      id: (json['id'] as num).toInt(),
      status: json['status'] as String? ?? '',
      statusLabel: json['status_label'] as String? ?? '',
      itemsSubtotal: json['items_subtotal'].toString(),
      deliveryFee: json['delivery_fee'].toString(),
      platformFee: json['platform_fee'].toString(),
      taxAmount: json['tax_amount'].toString(),
      totalAmount: json['total_amount'].toString(),
      deliveryPin: json['delivery_pin'] as String? ?? '',
      deliveryAddress: json['delivery_address'] as String? ?? '',
      pickups: (json['pickups'] as List<dynamic>? ?? [])
          .map((e) => PickupDetail.fromJson(e as Map<String, dynamic>))
          .toList(),
      courierName: json['courier_name'] as String?,
      paymentStatus: payment?['status'] as String?,
      providerOrderId: payment?['provider_order_id'] as String?,
      paymentKey: payment?['key_id'] as String?,
      amountPaise: (payment?['amount_paise'] as num?)?.toInt(),
      lastLocationAt: tracking['last_location_at'] as String?,
      deliveryLat: (json['delivery_lat'] as num?)?.toDouble(),
      deliveryLng: (json['delivery_lng'] as num?)?.toDouble(),
      events: List<Map<String, dynamic>>.from(json['events'] as List? ?? []),
      trackingActive: tracking['active'] as bool? ?? false,
      lastLat: (tracking['last_lat'] as num?)?.toDouble(),
      lastLng: (tracking['last_lng'] as num?)?.toDouble(),
      lastSeq: (tracking['last_location_seq'] as num?)?.toInt() ?? 0,
      otpIssued: otp['issued'] as bool? ?? false,
      customerOtp: otp['customer_code'] as String?,
    );
  }
}

class NotificationEntry {
  const NotificationEntry({
    required this.id,
    required this.title,
    required this.body,
    required this.isRead,
    required this.eventType,
  });

  final int id;
  final String title;
  final String body;
  final bool isRead;
  final String eventType;

  factory NotificationEntry.fromJson(Map<String, dynamic> json) =>
      NotificationEntry(
        id: (json['id'] as num).toInt(),
        title: json['title'] as String? ?? '',
        body: json['body'] as String? ?? '',
        isRead: json['is_read'] as bool? ?? false,
        eventType: json['event_type'] as String? ?? '',
      );
}

class AiMatchedItem {
  const AiMatchedItem({
    required this.inventoryId,
    required this.shopId,
    required this.shopName,
    required this.productName,
    required this.unit,
    required this.category,
    required this.unitPrice,
    required this.availableQty,
    required this.relevanceScore,
    required this.matchReason,
  });

  final int inventoryId;
  final int shopId;
  final String shopName;
  final String productName;
  final String unit;
  final String category;
  final String unitPrice;
  final int availableQty;
  final int relevanceScore;
  final String matchReason;

  factory AiMatchedItem.fromJson(Map<String, dynamic> json) => AiMatchedItem(
        inventoryId: (json['inventory_id'] as num).toInt(),
        shopId: (json['shop_id'] as num).toInt(),
        shopName: json['shop_name'] as String? ?? '',
        productName: json['product_name'] as String? ?? '',
        unit: json['unit'] as String? ?? '',
        category: json['category'] as String? ?? 'General',
        unitPrice: json['unit_price'].toString(),
        availableQty: (json['available_qty'] as num?)?.toInt() ?? 0,
        relevanceScore: (json['relevance_score'] as num?)?.toInt() ?? 0,
        matchReason: json['match_reason'] as String? ?? '',
      );
}

class AiSearchResult {
  const AiSearchResult({
    required this.query,
    required this.aiSummary,
    required this.connectedShops,
    required this.matchedItems,
    required this.suggestedBundle,
    required this.bundlePricing,
    this.clarifications = const [],
    this.extractionMode = "text",
  });

  final String query;
  final String aiSummary;
  final List<String> connectedShops;
  final List<AiMatchedItem> matchedItems;
  final List<CartItemEntry> suggestedBundle;
  final PricingBreakdown bundlePricing;
  final List<String> clarifications;
  final String extractionMode;

  factory AiSearchResult.fromJson(Map<String, dynamic> json) => AiSearchResult(
        query: json['query'] as String? ?? '',
        clarifications:
            List<String>.from(json['clarifications'] as List? ?? []),
        extractionMode: json['extraction_mode'] as String? ?? 'text',
        aiSummary: json['ai_summary'] as String? ?? '',
        connectedShops: (json['connected_shops'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        matchedItems: (json['matched_items'] as List<dynamic>? ?? [])
            .map((e) => AiMatchedItem.fromJson(e as Map<String, dynamic>))
            .toList(),
        suggestedBundle: (json['suggested_bundle'] as List<dynamic>? ?? [])
            .map((e) => CartItemEntry.fromJson(e as Map<String, dynamic>))
            .toList(),
        bundlePricing: PricingBreakdown.fromJson(
            json['bundle_pricing'] as Map<String, dynamic>),
      );
}

class HotelMenuItem {
  const HotelMenuItem({
    required this.inventoryId,
    required this.productId,
    required this.sku,
    required this.name,
    required this.unit,
    required this.category,
    required this.description,
    required this.unitPrice,
    required this.availableQty,
    this.orderingAllowed = true,
    this.isMatch = false,
  });

  final int inventoryId;
  final int productId;
  final String sku;
  final String name;
  final String unit;
  final String category;
  final String description;
  final String unitPrice;
  final int availableQty;
  final bool orderingAllowed;
  final bool isMatch;

  factory HotelMenuItem.fromJson(Map<String, dynamic> json) => HotelMenuItem(
        inventoryId: (json['inventory_id'] as num).toInt(),
        productId: (json['product_id'] as num?)?.toInt() ?? 0,
        sku: json['sku'] as String? ?? '',
        name: json['name'] as String? ?? '',
        unit: json['unit'] as String? ?? '',
        category: json['category'] as String? ?? 'Dining',
        description: json['description'] as String? ?? '',
        unitPrice: json['unit_price'].toString(),
        availableQty: (json['available_qty'] as num?)?.toInt() ?? 0,
        orderingAllowed: json['ordering_allowed'] as bool? ?? true,
        isMatch: json['is_match'] as bool? ?? false,
      );
}

class HotelParsedIntent {
  const HotelParsedIntent({
    required this.rawQuery,
    this.category,
    this.cuisines = const [],
    this.dietary,
    this.priceTier,
    this.familyFriendly,
    this.customerFriendly,
    this.hygienic,
    this.acDining,
    this.openNow,
    this.minRating,
    this.nearestRequested = false,
    this.dishKeywords = const [],
    this.areaHint,
    this.detectedLanguage,
    this.summary = '',
  });

  final String rawQuery;
  final String? category;
  final List<String> cuisines;
  final String? dietary;
  final String? priceTier;
  final bool? familyFriendly;
  final bool? customerFriendly;
  final bool? hygienic;
  final bool? acDining;
  final bool? openNow;
  final double? minRating;
  final bool nearestRequested;
  final List<String> dishKeywords;
  final String? areaHint;
  final String? detectedLanguage;
  final String summary;

  factory HotelParsedIntent.fromJson(Map<String, dynamic> json) =>
      HotelParsedIntent(
        rawQuery: json['raw_query'] as String? ?? '',
        category: json['category'] as String?,
        cuisines: (json['cuisines'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        dietary: json['dietary'] as String?,
        priceTier: json['price_tier'] as String?,
        familyFriendly: json['family_friendly'] as bool?,
        customerFriendly: json['customer_friendly'] as bool?,
        hygienic: json['hygienic'] as bool?,
        acDining: json['ac_dining'] as bool?,
        openNow: json['open_now'] as bool?,
        minRating: (json['min_rating'] as num?)?.toDouble(),
        nearestRequested: json['nearest_requested'] as bool? ?? false,
        dishKeywords: (json['dish_keywords'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        areaHint: json['area_hint'] as String?,
        detectedLanguage: json['detected_language'] as String?,
        summary: json['summary'] as String? ?? '',
      );
}

class HotelResult {
  const HotelResult({
    required this.id,
    this.shopId,
    required this.name,
    required this.address,
    this.area = '',
    this.city = '',
    this.pinCode = '',
    this.category = 'restaurant',
    this.cuisines = const [],
    this.lat,
    this.lng,
    this.distanceKm,
    this.estimatedEtaMin,
    this.rating,
    this.reviewCount = 0,
    this.customerFriendlyScore = 0,
    this.priceTier = 'moderate',
    this.priceSymbol = '₹₹',
    this.avgItemPrice,
    this.isVeg = false,
    this.familyFriendly = false,
    this.hygienic = false,
    this.acDining = false,
    this.dineIn = false,
    this.isOpen,
    this.openHours,
    this.highlights = const [],
    this.matchReasons = const [],
    this.specialties = const [],
    this.source = 'catalog',
    this.orderable = false,
    this.relevanceScore = 0,
    this.rankScore = 0,
    this.menuItems = const [],
  });

  final String id;
  final int? shopId;
  final String name;
  final String address;
  final String area;
  final String city;
  final String pinCode;
  final String category;
  final List<String> cuisines;
  final double? lat;
  final double? lng;
  final double? distanceKm;
  final int? estimatedEtaMin;
  final double? rating;
  final int reviewCount;
  final int customerFriendlyScore;
  final String priceTier;
  final String priceSymbol;
  final String? avgItemPrice;
  final bool isVeg;
  final bool familyFriendly;
  final bool hygienic;
  final bool acDining;
  final bool dineIn;
  final bool? isOpen;
  final String? openHours;
  final List<String> highlights;
  final List<String> matchReasons;
  final List<String> specialties;
  final String source;
  final bool orderable;
  final double relevanceScore;
  final double rankScore;
  final List<HotelMenuItem> menuItems;

  bool get isCatalogOrderable => orderable && source == 'catalog';

  factory HotelResult.fromJson(Map<String, dynamic> json) => HotelResult(
        id: json['id']?.toString() ?? '',
        shopId: (json['shop_id'] as num?)?.toInt(),
        name: json['name'] as String? ?? '',
        address: json['address'] as String? ?? '',
        area: json['area'] as String? ?? '',
        city: json['city'] as String? ?? '',
        pinCode: json['pin_code'] as String? ?? '',
        category: json['category'] as String? ?? 'restaurant',
        cuisines: (json['cuisines'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        lat: (json['lat'] as num?)?.toDouble(),
        lng: (json['lng'] as num?)?.toDouble(),
        distanceKm: (json['distance_km'] as num?)?.toDouble(),
        estimatedEtaMin: (json['estimated_eta_min'] as num?)?.toInt(),
        rating: (json['rating'] as num?)?.toDouble(),
        reviewCount: (json['review_count'] as num?)?.toInt() ?? 0,
        customerFriendlyScore:
            (json['customer_friendly_score'] as num?)?.toInt() ?? 0,
        priceTier: json['price_tier'] as String? ?? 'moderate',
        priceSymbol: json['price_symbol'] as String? ?? '₹₹',
        avgItemPrice: json['avg_item_price']?.toString(),
        isVeg: json['is_veg'] as bool? ?? false,
        familyFriendly: json['family_friendly'] as bool? ?? false,
        hygienic: json['hygienic'] as bool? ?? false,
        acDining: json['ac_dining'] as bool? ?? false,
        dineIn: json['dine_in'] as bool? ?? false,
        isOpen: json['is_open'] as bool?,
        openHours: json['open_hours'] as String?,
        highlights: (json['highlights'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        matchReasons: (json['match_reasons'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        specialties: (json['specialties'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        source: json['source'] as String? ?? 'catalog',
        orderable: json['orderable'] as bool? ?? false,
        relevanceScore: (json['relevance_score'] as num?)?.toDouble() ?? 0,
        rankScore: (json['rank_score'] as num?)?.toDouble() ?? 0,
        menuItems: (json['menu_items'] as List<dynamic>? ?? [])
            .map((e) => HotelMenuItem.fromJson(e as Map<String, dynamic>))
            .toList(),
      );
}

class HotelSearchResult {
  const HotelSearchResult({
    required this.query,
    required this.city,
    this.userLat,
    this.userLng,
    required this.aiSummary,
    required this.parsedIntent,
    required this.results,
    this.totalResults = 0,
    this.appliedFilters = const {},
    this.clarifications = const [],
    this.extractionMode = 'local_hybrid',
    this.fallbackUsed = false,
    this.placesProviderStatus = 'unconfigured',
  });

  final String query;
  final String city;
  final double? userLat;
  final double? userLng;
  final String aiSummary;
  final HotelParsedIntent parsedIntent;
  final List<HotelResult> results;
  final int totalResults;
  final Map<String, dynamic> appliedFilters;
  final List<String> clarifications;
  final String extractionMode;
  final bool fallbackUsed;
  final String placesProviderStatus;

  factory HotelSearchResult.fromJson(Map<String, dynamic> json) =>
      HotelSearchResult(
        query: json['query'] as String? ?? '',
        city: json['city'] as String? ?? '',
        userLat: (json['user_lat'] as num?)?.toDouble(),
        userLng: (json['user_lng'] as num?)?.toDouble(),
        aiSummary: json['ai_summary'] as String? ?? '',
        parsedIntent: HotelParsedIntent.fromJson(
            (json['parsed_intent'] as Map<String, dynamic>?) ?? const {}),
        results: (json['results'] as List<dynamic>? ?? [])
            .map((e) => HotelResult.fromJson(e as Map<String, dynamic>))
            .toList(),
        totalResults: (json['total_results'] as num?)?.toInt() ?? 0,
        appliedFilters: Map<String, dynamic>.from(
            (json['applied_filters'] as Map?) ?? const {}),
        clarifications: (json['clarifications'] as List<dynamic>? ?? [])
            .map((e) => e.toString())
            .toList(),
        extractionMode: json['extraction_mode'] as String? ?? 'local_hybrid',
        fallbackUsed: json['fallback_used'] as bool? ?? false,
        placesProviderStatus:
            json['places_provider_status'] as String? ?? 'unconfigured',
      );
}
