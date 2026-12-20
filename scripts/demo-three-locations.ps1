param(
    [string]$BaseUrl = 'http://127.0.0.1:8000',
    [string]$DemoPassword = 'onecart-pass'
)

$ErrorActionPreference = 'Stop'

function Invoke-OneCart {
    param([string]$Method, [string]$Path, [hashtable]$Headers, $Body = $null)
    $arguments = @{ Method = $Method; Uri = "$BaseUrl/api/v1$Path"; Headers = $Headers }
    if ($null -ne $Body) {
        $arguments.ContentType = 'application/json'
        $arguments.Body = ConvertTo-Json -InputObject $Body -Depth 10
    }
    Invoke-RestMethod @arguments
}

function Login-OneCart {
    param([string]$Email)
    $session = Invoke-OneCart POST '/auth/login' @{} @{email = $Email; password = $DemoPassword}
    @{ Authorization = "Bearer $($session.access_token)" }
}

$customer = Login-OneCart 'customer1@onecart.local'
$admin = Login-OneCart 'admin@onecart.local'
$courier1 = Login-OneCart 'courier1@onecart.local'
$courier2 = Login-OneCart 'courier2@onecart.local'

$overview = Invoke-OneCart GET '/admin/overview' $admin
$busyOrders = @($overview.orders | Where-Object { $_.status -in @('FINDING_COURIER','AWAITING_COURIER_ACCEPTANCE','COURIER_ACCEPTED','OUT_FOR_DELIVERY') })
if ($busyOrders.Count -gt 0) { throw 'Finish existing queued or active demo orders before running this script.' }
$cart = Invoke-OneCart GET '/cart' $customer
if (@($cart.items).Count -gt 0) { throw 'The demo customer has an existing cart. Save or clear it in the Customer app before the demo.' }

$couriers = @{}
foreach ($headers in @($courier1, $courier2)) {
    $workspace = Invoke-OneCart GET '/courier/workspace' $headers
    if ($workspace.courier.is_available -and !$workspace.active_order -and !$workspace.pending_offer) {
        $couriers[[string]$workspace.courier.id] = $headers
    }
}
if ($couriers.Count -eq 0) { throw 'Set at least one seeded courier online before starting the demo.' }

$search = Invoke-OneCart POST '/catalog/ai-search' $customer @{query = '2 milk, 1 bread, 1 electrolytes'; city = 'Coimbatore'}
if (@($search.connected_shops).Count -ne 3 -or @($search.clarifications).Count -gt 0) { throw 'Review the proposed basket and confirm three available locations before continuing.' }
$items = @($search.suggested_bundle | ForEach-Object { @{inventory_id = $_.inventory_id; quantity = $_.quantity} })
$checkoutHeaders = @{Authorization = $customer.Authorization; 'Idempotency-Key' = [Guid]::NewGuid().ToString()}
$order = Invoke-OneCart POST '/orders/checkout' $checkoutHeaders @{
    items = $items; delivery_pin = '641002'; delivery_address = '128 DB Road, RS Puram, Coimbatore'; delivery_lat = 11.0168; delivery_lng = 76.9558
}
$id = $order.id
Write-Host "Order $id created with $(@($order.pickups).Count) pickups, quoted INR $($order.total_amount)."
if ($order.payment.verification_mode -ne 'test_fixture') {
    Invoke-OneCart POST "/orders/$id/cancel" $customer @{reason = 'Demo script requires fixture payment'} | Out-Null
    throw 'The demo script uses controlled test-fixture payment only. Complete sandbox payments in the Android app.'
}
$signature = Invoke-OneCart POST '/payments/razorpay/test-fixture/sign' $customer @{order_id = $id}
$payment = @{
    order_id = $id; razorpay_order_id = $signature.razorpay_order_id; razorpay_payment_id = $signature.razorpay_payment_id; razorpay_signature = $signature.razorpay_signature
}
Invoke-OneCart POST '/payments/razorpay/verify' $customer $payment | Out-Null
Invoke-OneCart POST '/payments/razorpay/verify' $customer $payment | Out-Null

Write-Host 'Verified fixture payment. Waiting for the automatic dispatch worker.'
$deadline = (Get-Date).AddSeconds(30)
do {
    $order = Invoke-OneCart GET "/orders/$id" $customer
    if ($order.active_offer -and $order.active_offer.status -eq 'PENDING') { break }
    Start-Sleep -Milliseconds 500
} while ((Get-Date) -lt $deadline)
if (!$order.active_offer -or $order.active_offer.status -ne 'PENDING') { throw "Order $id is still waiting. Check the dispatch worker and available couriers." }
$courier = $couriers[[string]$order.active_offer.courier_id]
if (!$courier) { throw "Order $id was offered to another courier. Continue in that courier's app." }
$order = Invoke-OneCart POST "/courier/offers/$($order.active_offer.id)/accept" $courier

foreach ($pickup in $order.pickups) {
    foreach ($item in $pickup.items) {
        Invoke-OneCart POST "/courier/orders/$id/pickups/$($pickup.id)/items/$($item.id)/check" $courier @{is_picked = $true} | Out-Null
    }
    $confirmed = Invoke-OneCart POST "/courier/orders/$id/pickups/$($pickup.id)/confirm" $courier
    $customerOrder = Invoke-OneCart GET "/orders/$id" $customer
    $adminOrder = Invoke-OneCart GET "/admin/orders/$id" $admin
    if ($customerOrder.status -ne $adminOrder.status) { throw 'Customer and Admin status mismatch' }
    Write-Host "Pickup $($pickup.id) at $($pickup.shop_name) confirmed. Order status $($confirmed.status)."
}
if ($customerOrder.status -ne 'OUT_FOR_DELIVERY') { throw 'All pickups must be complete before handover.' }
Invoke-OneCart POST "/courier/orders/$id/otp/verify" $courier @{otp = $customerOrder.otp.customer_code} | Out-Null
$delivered = Invoke-OneCart POST "/courier/orders/$id/deliver" $courier
Invoke-OneCart POST "/courier/orders/$id/deliver" $courier | Out-Null
$wallet = Invoke-OneCart GET '/courier/wallet' $courier
$credits = @($wallet.transactions | Where-Object { $_.order_id -eq $id -and $_.kind -eq 'DELIVERY_EARNING' })
if ($delivered.status -ne 'DELIVERED' -or $credits.Count -ne 1) { throw 'Delivery or idempotent wallet credit validation failed.' }
Write-Host "Delivered order $id. Single delivery earning: INR $([decimal]$credits[0].amount_paise / 100)."
