import 'dart:async';

import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/foundation.dart';
import 'package:google_sign_in/google_sign_in.dart';

/// Provider SDKs own credentials, OTP challenges, token renewal and persistence.
class CustomerAuth {
  static const apiKey = String.fromEnvironment('PUSH_API_KEY');
  static const appId = String.fromEnvironment('PUSH_APP_ID');
  static const projectId = String.fromEnvironment('PUSH_PROJECT_ID');
  static const senderId = String.fromEnvironment('PUSH_SENDER_ID');
  static const authDomain = String.fromEnvironment('FIREBASE_AUTH_DOMAIN');
  static const googleClientId = String.fromEnvironment('GOOGLE_WEB_CLIENT_ID');
  static bool get configured =>
      [apiKey, appId, projectId, senderId].every((v) => v.isNotEmpty);

  ConfirmationResult? _webConfirmation;
  String? _verificationId;
  bool _googleReady = false;

  Future<void> initialize() async {
    if (!configured) {
      throw StateError(
          'Google and mobile sign-in will be available once setup is complete.');
    }
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp(
          options: FirebaseOptions(
        apiKey: apiKey,
        appId: appId,
        projectId: projectId,
        messagingSenderId: senderId,
        authDomain:
            authDomain.isEmpty ? '$projectId.firebaseapp.com' : authDomain,
      ));
    }
  }

  Future<String?> currentToken() async {
    await initialize();
    return FirebaseAuth.instance.currentUser?.getIdToken();
  }

  Future<String> google() async {
    await initialize();
    UserCredential result;
    if (kIsWeb) {
      result =
          await FirebaseAuth.instance.signInWithPopup(GoogleAuthProvider());
    } else {
      if (!_googleReady) {
        await GoogleSignIn.instance.initialize(
            serverClientId: googleClientId.isEmpty ? null : googleClientId);
        _googleReady = true;
      }
      final account = await GoogleSignIn.instance.authenticate();
      result = await FirebaseAuth.instance.signInWithCredential(
          GoogleAuthProvider.credential(
              idToken: account.authentication.idToken));
    }
    return (await result.user!.getIdToken())!;
  }

  Future<void> sendCode(String phone,
      {required void Function(String) signedIn,
      required void Function() codeSent,
      required void Function(String) failed}) async {
    await initialize();
    _verificationId = null;
    _webConfirmation = null;
    if (kIsWeb) {
      _webConfirmation =
          await FirebaseAuth.instance.signInWithPhoneNumber(phone);
      codeSent();
      return;
    }
    await FirebaseAuth.instance.verifyPhoneNumber(
      phoneNumber: phone,
      verificationCompleted: (credential) async {
        try {
          final result =
              await FirebaseAuth.instance.signInWithCredential(credential);
          signedIn((await result.user!.getIdToken())!);
        } catch (_) {
          failed('Could not verify this mobile number. Please try again.');
        }
      },
      verificationFailed: (error) =>
          failed(error.message ?? 'Could not send the code.'),
      codeSent: (id, _) {
        _verificationId = id;
        codeSent();
      },
      codeAutoRetrievalTimeout: (id) {
        _verificationId = id;
      },
    );
  }

  Future<String> verifyCode(String code) async {
    UserCredential result;
    if (kIsWeb && _webConfirmation != null) {
      result = await _webConfirmation!.confirm(code);
    } else if (_verificationId != null) {
      result = await FirebaseAuth.instance.signInWithCredential(
          PhoneAuthProvider.credential(
              verificationId: _verificationId!, smsCode: code));
    } else {
      throw StateError('Request a new verification code.');
    }
    return (await result.user!.getIdToken())!;
  }

  Future<void> signOut() async {
    _verificationId = null;
    _webConfirmation = null;
    if (Firebase.apps.isNotEmpty) await FirebaseAuth.instance.signOut();
  }
}
