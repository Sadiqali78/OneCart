import 'package:flutter/widgets.dart';
import 'src/app.dart';

const apiBaseUrl = String.fromEnvironment(
  'API_BASE_URL',
  defaultValue: 'http://10.0.2.2:8000',
);

void main() => runApp(const OneCartCustomerApp(apiBaseUrl: apiBaseUrl));
