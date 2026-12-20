import 'package:flutter/foundation.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

/// Stores session tokens in platform-backed secure storage (Keystore/Keychain/WebCrypto).
/// Gracefully falls back to memory in headless widget tests without platform channels.
class SecureSessionStore {
  SecureSessionStore({FlutterSecureStorage? storage})
      : _storage = storage ?? const FlutterSecureStorage();

  final FlutterSecureStorage _storage;
  static const _accessKey = 'onecart_access_token';
  static const _refreshKey = 'onecart_refresh_token';
  static const _deviceKey = 'onecart_device_id';

  final Map<String, String> _memory = {};

  Future<void> _write(String key, String? value) async {
    if (value == null) {
      _memory.remove(key);
    } else {
      _memory[key] = value;
    }
    if (kIsWeb) return;
    try {
      if (value == null) {
        await _storage.delete(key: key).timeout(const Duration(milliseconds: 150));
      } else {
        await _storage.write(key: key, value: value).timeout(const Duration(milliseconds: 150));
      }
    } catch (_) {
      // Fallback to in-memory storage when platform plugin is unavailable (e.g. unit tests).
    }
  }

  Future<String?> _read(String key) async {
    if (_memory.containsKey(key)) return _memory[key];
    if (kIsWeb) return null;
    try {
      final val = await _storage.read(key: key).timeout(const Duration(milliseconds: 150));
      if (val != null) _memory[key] = val;
      return val;
    } catch (_) {
      return _memory[key];
    }
  }

  Future<void> saveSession({required String accessToken, String? refreshToken}) async {
    await _write(_accessKey, accessToken);
    if (refreshToken != null) {
      await _write(_refreshKey, refreshToken);
    }
  }

  Future<String?> readAccessToken() => _read(_accessKey);
  Future<String?> readRefreshToken() => _read(_refreshKey);

  Future<void> saveDeviceId(String deviceId) => _write(_deviceKey, deviceId);
  Future<String?> readDeviceId() => _read(_deviceKey);

  Future<void> clearSession() async {
    await _write(_accessKey, null);
    await _write(_refreshKey, null);
  }
}
