import 'dart:async';
import 'dart:convert';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;

/// Optional Firebase registration. The durable server inbox works independently.
class MobilePush {
  StreamSubscription<String>? _tokenSubscription;
  StreamSubscription<RemoteMessage>? _messageSubscription;
  String? _deviceToken;
  String? _apiToken;
  String? _baseUrl;
  Future<String?> Function()? _tokenProvider;
  StreamSubscription<RemoteMessage>? _openedSubscription;
  int _generation = 0;

  static const _apiKey = String.fromEnvironment('PUSH_API_KEY');
  static const _appId = String.fromEnvironment('PUSH_APP_ID');
  static const _projectId = String.fromEnvironment('PUSH_PROJECT_ID');
  static const _senderId = String.fromEnvironment('PUSH_SENDER_ID');

  Future<void> connect(String baseUrl, String token, VoidCallback refresh,
      {Future<String?> Function()? tokenProvider}) async {
    if (kIsWeb ||
        defaultTargetPlatform != TargetPlatform.android ||
        [_apiKey, _appId, _projectId, _senderId]
            .any((value) => value.isEmpty)) {
      return;
    }
    _apiToken = token;
    _baseUrl = baseUrl;
    _tokenProvider = tokenProvider;
    final generation = ++_generation;
    await _tokenSubscription?.cancel();
    await _messageSubscription?.cancel();
    await _openedSubscription?.cancel();
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp(
          options: const FirebaseOptions(
        apiKey: _apiKey,
        appId: _appId,
        projectId: _projectId,
        messagingSenderId: _senderId,
      ));
    }
    final permission = await FirebaseMessaging.instance.requestPermission();
    if (generation != _generation) return;
    if (permission.authorizationStatus == AuthorizationStatus.denied) return;
    final device = await FirebaseMessaging.instance.getToken();
    if (generation != _generation) return;
    if (device != null) await _register(device);
    if (generation != _generation) return;
    _tokenSubscription =
        FirebaseMessaging.instance.onTokenRefresh.listen((newToken) async {
      try {
        await _register(newToken);
      } catch (_) {/* Inbox polling remains available. */}
    });
    _messageSubscription = FirebaseMessaging.onMessage.listen((_) => refresh());
    _openedSubscription =
        FirebaseMessaging.onMessageOpenedApp.listen((_) => refresh());
    if (await FirebaseMessaging.instance.getInitialMessage() != null &&
        generation == _generation) {
      refresh();
    }
  }

  Future<void> _register(String device) async {
    final base = _baseUrl;
    final generation = _generation;
    final auth = await _tokenProvider?.call() ?? _apiToken;
    if (base == null || auth == null) return;
    if (_deviceToken != null && _deviceToken != device) {
      await _remove(base, auth, _deviceToken!);
    }
    final response = await http
        .put(Uri.parse('$base/api/v1/notifications/devices'),
            headers: {
              'Authorization': 'Bearer $auth',
              'Content-Type': 'application/json'
            },
            body: jsonEncode({'token': device}))
        .timeout(const Duration(seconds: 15));
    if (response.statusCode != 200) {
      throw StateError('Push device registration failed');
    }
    if (generation != _generation) {
      await _remove(base, auth, device);
      return;
    }
    _deviceToken = device;
  }

  Future<void> disconnect() async {
    _generation++;
    final base = _baseUrl;
    var auth = _apiToken;
    final provider = _tokenProvider;
    final device = _deviceToken;
    _apiToken = null;
    _deviceToken = null;
    _tokenProvider = null;
    await _tokenSubscription?.cancel();
    await _messageSubscription?.cancel();
    await _openedSubscription?.cancel();
    if (device != null) {
      try {
        auth = await provider?.call() ?? auth;
        if (base != null && auth != null) await _remove(base, auth, device);
      } finally {
        // Rotate the device token on sign-out, even if server removal failed.
        await FirebaseMessaging.instance.deleteToken();
      }
    }
  }

  Future<void> _remove(String base, String auth, String device) async {
    final response = await http
        .delete(Uri.parse('$base/api/v1/notifications/devices'),
            headers: {
              'Authorization': 'Bearer $auth',
              'Content-Type': 'application/json'
            },
            body: jsonEncode({'token': device}))
        .timeout(const Duration(seconds: 15));
    if (response.statusCode != 200) {
      throw StateError('Could not unregister push device');
    }
  }
}
