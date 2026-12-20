class CourierUser {
  const CourierUser({
    required this.id,
    required this.fullName,
    required this.email,
    required this.role,
    required this.isAvailable,
  });

  final int id;
  final String fullName;
  final String email;
  final String role;
  final bool isAvailable;

  factory CourierUser.fromJson(Map<String, dynamic> json) => CourierUser(
        id: (json['id'] as num).toInt(),
        fullName: json['full_name'] as String? ?? '',
        email: json['email'] as String? ?? '',
        role: json['role'] as String? ?? 'courier',
        isAvailable: json['is_available'] as bool? ?? false,
      );
}

class OfferSummary {
  const OfferSummary({
    required this.id,
    required this.orderId,
    required this.status,
    required this.expiresAt,
  });

  final int id;
  final int orderId;
  final String status;
  final DateTime expiresAt;

  factory OfferSummary.fromJson(Map<String, dynamic> json) => OfferSummary(
        id: (json['id'] as num).toInt(),
        orderId: (json['order_id'] as num).toInt(),
        status: json['status'] as String? ?? '',
        expiresAt: DateTime.parse(json['expires_at'] as String),
      );
}

class PickupItemTask {
  const PickupItemTask({
    required this.id,
    required this.productName,
    required this.unit,
    required this.quantity,
    required this.lineTotal,
    required this.isPicked,
  });

  final int id;
  final String productName;
  final String unit;
  final int quantity;
  final String lineTotal;
  final bool isPicked;

  factory PickupItemTask.fromJson(Map<String, dynamic> json) => PickupItemTask(
        id: (json['id'] as num).toInt(),
        productName: json['product_name'] as String? ?? '',
        unit: json['unit'] as String? ?? '',
        quantity: (json['quantity'] as num).toInt(),
        lineTotal: json['line_total'].toString(),
        isPicked: json['is_picked'] as bool? ?? false,
      );
}

class ShopPurchaseInfo {
  const ShopPurchaseInfo({
    required this.id,
    required this.estimatedAmount,
    required this.status,
    this.actualAmount,
    this.receiptNumber,
  });

  final int id;
  final String estimatedAmount;
  final String status;
  final String? actualAmount;
  final String? receiptNumber;

  factory ShopPurchaseInfo.fromJson(Map<String, dynamic> json) =>
      ShopPurchaseInfo(
        id: (json['id'] as num).toInt(),
        estimatedAmount: json['estimated_amount'].toString(),
        status: json['status'] as String? ?? 'PENDING',
        actualAmount: json['actual_amount']?.toString(),
        receiptNumber: json['receipt_number'] as String?,
      );
}

class PickupTask {
  const PickupTask({
    required this.id,
    required this.shopName,
    required this.shopAddress,
    required this.status,
    required this.items,
    this.purchase,
    this.lat,
    this.lng,
  });

  final int id;
  final String shopName;
  final String shopAddress;
  final String status;
  final List<PickupItemTask> items;
  final ShopPurchaseInfo? purchase;
  final double? lat, lng;

  factory PickupTask.fromJson(Map<String, dynamic> json) => PickupTask(
        id: (json['id'] as num).toInt(),
        shopName: json['shop_name'] as String? ?? '',
        shopAddress: json['shop_address'] as String? ?? '',
        lat: (json['shop_lat'] as num?)?.toDouble(),
        lng: (json['shop_lng'] as num?)?.toDouble(),
        status: json['status'] as String? ?? 'PENDING',
        items: (json['items'] as List<dynamic>? ?? [])
            .map((e) => PickupItemTask.fromJson(e as Map<String, dynamic>))
            .toList(),
        purchase: json['purchase'] != null
            ? ShopPurchaseInfo.fromJson(
                json['purchase'] as Map<String, dynamic>)
            : null,
      );
}

class CourierOrder {
  const CourierOrder({
    required this.id,
    required this.customerName,
    required this.status,
    required this.statusLabel,
    required this.totalAmount,
    required this.deliveryPin,
    required this.deliveryAddress,
    required this.pickups,
    required this.otpVerified,
    required this.lastSeq,
    this.lastLat,
    this.lastLng,
    this.lastLocationAt,
    this.deliveryLat,
    this.deliveryLng,
  });

  final int id;
  final String customerName;
  final String status;
  final String statusLabel;
  final String totalAmount;
  final String deliveryPin;
  final String deliveryAddress;
  final List<PickupTask> pickups;
  final bool otpVerified;
  final int lastSeq;
  final double? lastLat;
  final double? lastLng;
  final String? lastLocationAt;
  final double? deliveryLat, deliveryLng;

  factory CourierOrder.fromJson(Map<String, dynamic> json) {
    final otp = json['otp'] as Map<String, dynamic>? ?? {};
    final tracking = json['tracking'] as Map<String, dynamic>? ?? {};
    return CourierOrder(
      id: (json['id'] as num).toInt(),
      customerName: json['customer_name'] as String? ?? '',
      status: json['status'] as String? ?? '',
      statusLabel: json['status_label'] as String? ?? '',
      totalAmount: json['total_amount'].toString(),
      deliveryPin: json['delivery_pin'] as String? ?? '',
      deliveryAddress: json['delivery_address'] as String? ?? '',
      pickups: (json['pickups'] as List<dynamic>? ?? [])
          .map((e) => PickupTask.fromJson(e as Map<String, dynamic>))
          .toList(),
      otpVerified: otp['verified'] as bool? ?? false,
      lastSeq: (tracking['last_location_seq'] as num?)?.toInt() ?? 0,
      lastLat: (tracking['last_lat'] as num?)?.toDouble(),
      lastLng: (tracking['last_lng'] as num?)?.toDouble(),
      lastLocationAt: tracking['last_location_at'] as String?,
      deliveryLat: (json['delivery_lat'] as num?)?.toDouble(),
      deliveryLng: (json['delivery_lng'] as num?)?.toDouble(),
    );
  }
}

class CourierWorkspace {
  const CourierWorkspace({
    required this.courier,
    required this.nextAction,
    this.pendingOffer,
    this.pendingOfferOrder,
    this.activeAssignmentId,
    this.activeOrder,
  });

  final CourierUser courier;
  final String nextAction;
  final OfferSummary? pendingOffer;
  final CourierOrder? pendingOfferOrder;
  final int? activeAssignmentId;
  final CourierOrder? activeOrder;

  factory CourierWorkspace.fromJson(Map<String, dynamic> json) =>
      CourierWorkspace(
        courier: CourierUser.fromJson(json['courier'] as Map<String, dynamic>),
        nextAction: json['next_action'] as String? ?? 'WAIT_FOR_OFFER',
        pendingOffer: json['pending_offer'] != null
            ? OfferSummary.fromJson(
                json['pending_offer'] as Map<String, dynamic>)
            : null,
        pendingOfferOrder: json['pending_offer_order'] != null
            ? CourierOrder.fromJson(
                json['pending_offer_order'] as Map<String, dynamic>)
            : null,
        activeAssignmentId: (json['active_assignment_id'] as num?)?.toInt(),
        activeOrder: json['active_order'] != null
            ? CourierOrder.fromJson(
                json['active_order'] as Map<String, dynamic>)
            : null,
      );
}

class NotificationEntry {
  const NotificationEntry({
    required this.id,
    required this.title,
    required this.body,
    required this.isRead,
  });

  final int id;
  final String title;
  final String body;
  final bool isRead;

  factory NotificationEntry.fromJson(Map<String, dynamic> json) =>
      NotificationEntry(
        id: (json['id'] as num).toInt(),
        title: json['title'] as String? ?? '',
        body: json['body'] as String? ?? '',
        isRead: json['is_read'] as bool? ?? false,
      );
}
