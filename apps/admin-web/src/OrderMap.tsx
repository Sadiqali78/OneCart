import { useEffect, useRef } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import type { OrderDetail } from './types';

/** Render the current server locations for the selected order. */
export function OrderMap({ order }: { order: OrderDetail }) {
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const markers = useRef<L.LayerGroup | null>(null);
  const fittedOrder = useRef<number | null>(null);

  useEffect(() => {
    if (!container.current) return;
    const instance = L.map(container.current, { scrollWheelZoom: false }).setView([11.0168, 76.9558], 12);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors', maxZoom: 19,
    }).addTo(instance);
    map.current = instance;
    markers.current = L.layerGroup().addTo(instance);
    return () => { instance.remove(); map.current = null; markers.current = null; fittedOrder.current = null; };
  }, []);

  useEffect(() => {
    const layer = markers.current;
    const instance = map.current;
    if (!layer || !instance) return;
    layer.clearLayers();
    const points: L.LatLngExpression[] = [];
    function marker(lat: number | null | undefined, lng: number | null | undefined, label: string, color: string) {
      if (lat == null || lng == null) return;
      const location: L.LatLngExpression = [lat, lng];
      points.push(location);
      const tooltip = document.createElement('span');
      tooltip.textContent = label;
      L.circleMarker(location, {radius: 9, color, fillColor: color, fillOpacity: 0.9, weight: 2}).bindTooltip(tooltip).addTo(layer!);
    }
    order.pickups.forEach((pickup, index) => marker(pickup.shop_lat, pickup.shop_lng,
      `${index + 1}. ${pickup.shop_name} (${pickup.status})`, pickup.status === 'PICKED_UP' ? '#059669' : '#d97706'));
    marker(order.delivery_lat, order.delivery_lng, 'Customer destination', '#dc2626');
    marker(order.tracking.last_lat, order.tracking.last_lng, 'Latest courier position', '#2563eb');
    if (fittedOrder.current !== order.id && points.length) {
      instance.fitBounds(L.latLngBounds(points), {padding: [25, 25], maxZoom: 14});
      fittedOrder.current = order.id;
    }
  }, [order]);

  return <div><div ref={container} style={{height: 260, width: '100%'}} aria-label="Order location map"/>
    <p className="muted">Blue courier · Red destination · Amber pending pickup · Green completed pickup</p></div>;
}
