// Student Live Map — Leaflet + 2-second REST API polling

const map = L.map("map").setView([CPTC_CENTER.lat, CPTC_CENTER.lng], 14);

L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
}).addTo(map);

// Add highlighted CPTC Main Gate home-base marker
const cptcIcon = L.divIcon({
    className: "",
    html: '<div class="cptc-marker-icon" title="CPTC Main Gate (Home Base)"><i class="bi bi-mortarboard-fill"></i></div>',
    iconSize: [36, 36],
    iconAnchor: [18, 18]
});

L.marker([CPTC_CENTER.gate_lat, CPTC_CENTER.gate_lng], { icon: cptcIcon, zIndexOffset: 500 })
    .addTo(map)
    .bindPopup(
        `<strong>${CPTC_CENTER.name}</strong><br>
         <span class="badge bg-dark text-warning mt-1">Home Base &bull; CPTC Main Gate / W.P.T.</span>`
    );

// State stores
const routeLayers = {}; // routeId -> L.layerGroup
const busMarkers = {};  // busId -> L.marker
let allRoutes = [];
let selectedRouteId = "all";

const routeFilterEl = document.getElementById("routeFilter");
const busListEl = document.getElementById("busList");
const routeLegendEl = document.getElementById("routeLegend");

// Smoothly animate a Leaflet marker from its current LatLng to a new LatLng
function animateMarker(marker, targetLatLng, durationMs = 1200) {
    const startLatLng = marker.getLatLng();
    const startTime = performance.now();

    if (
        Math.abs(startLatLng.lat - targetLatLng[0]) < 0.000001 &&
        Math.abs(startLatLng.lng - targetLatLng[1]) < 0.000001
    ) {
        return;
    }

    function step(now) {
        const elapsed = now - startTime;
        const t = Math.min(elapsed / durationMs, 1);
        const lat = startLatLng.lat + (targetLatLng[0] - startLatLng.lat) * t;
        const lng = startLatLng.lng + (targetLatLng[1] - startLatLng.lng) * t;
        marker.setLatLng([lat, lng]);
        if (t < 1) {
            requestAnimationFrame(step);
        }
    }

    requestAnimationFrame(step);
}

// Load routes once and draw polylines + stop pins
async function loadRoutes() {
    try {
        const res = await fetch("/api/routes");
        allRoutes = await res.json();

        routeLegendEl.innerHTML = "";

        allRoutes.forEach((route) => {
            // Populate dropdown
            const option = document.createElement("option");
            option.value = String(route.id);
            option.textContent = route.name;
            routeFilterEl.appendChild(option);

            // Populate legend
            const legendItem = document.createElement("div");
            legendItem.className = "d-flex align-items-center gap-2";
            legendItem.innerHTML = `
                <span class="route-dot" style="background-color: ${route.color};"></span>
                <span>${route.name}</span>
            `;
            routeLegendEl.appendChild(legendItem);

            // Draw polyline & stops on a dedicated layerGroup
            const layerGroup = L.layerGroup().addTo(map);
            const latLngs = route.stops.map((s) => [s.lat, s.lng]);

            L.polyline(latLngs, {
                color: route.color,
                weight: 5,
                opacity: 0.75
            }).addTo(layerGroup);

            route.stops.forEach((stop, index) => {
                L.circleMarker([stop.lat, stop.lng], {
                    radius: 6,
                    fillColor: "#ffffff",
                    color: route.color,
                    weight: 3,
                    opacity: 1,
                    fillOpacity: 1
                })
                    .bindPopup(
                        `<strong>${stop.name}</strong><br>
                         <span class="small text-muted">${route.name} &bull; Stop ${index + 1}</span>`
                    )
                    .addTo(layerGroup);
            });

            routeLayers[route.id] = layerGroup;
        });
    } catch (err) {
        console.error("Failed to load routes:", err);
    }
}

// Filter visible route layers on map
function applyRouteVisibility() {
    Object.entries(routeLayers).forEach(([rId, layer]) => {
        if (selectedRouteId === "all" || selectedRouteId === rId) {
            if (!map.hasLayer(layer)) map.addLayer(layer);
        } else {
            if (map.hasLayer(layer)) map.removeLayer(layer);
        }
    });
}

// Fetch live bus positions every 2 seconds
async function fetchBuses() {
    try {
        const url =
            selectedRouteId === "all"
                ? "/api/buses"
                : `/api/buses?route_id=${encodeURIComponent(selectedRouteId)}`;
        const res = await fetch(url);
        const buses = await res.json();

        const visibleBusIds = new Set(buses.map((b) => b.id));

        // Remove markers for filtered-out buses
        Object.keys(busMarkers).forEach((idStr) => {
            const id = Number(idStr);
            if (!visibleBusIds.has(id)) {
                map.removeLayer(busMarkers[id]);
                delete busMarkers[id];
            }
        });

        // Update or create markers
        buses.forEach((bus) => {
            const isInbound = bus.direction === "Inbound to CPTC";
            const dirLabel = isInbound ? "Inbound to CPTC" : "Outbound (Leaving CPTC)";

            const popupHtml = `
                <div style="min-width: 190px;">
                    <strong>${bus.name}</strong><br>
                    <span class="small text-muted">${bus.route_name}</span><hr class="my-1">
                    <div class="small"><strong>Direction:</strong> ${dirLabel}</div>
                    <div class="small"><strong>Next Stop:</strong> ${bus.next_stop_name}</div>
                    <div class="small"><strong>ETA Next Stop:</strong> ${bus.eta_text} (${bus.distance_km} km)</div>
                    <div class="small"><strong>ETA to CPTC:</strong> ${bus.cptc_eta_text} (${bus.cptc_distance_km} km)</div>
                    <div class="small"><strong>Status:</strong> ${bus.status}</div>
                    <div class="small"><strong>Crowd:</strong> ${bus.crowd_level}</div>
                </div>
            `;

            if (busMarkers[bus.id]) {
                animateMarker(busMarkers[bus.id], [bus.current_lat, bus.current_lng]);
                busMarkers[bus.id].setPopupContent(popupHtml);
            } else {
                const icon = L.divIcon({
                    className: "",
                    html: `<div class="bus-marker-icon" style="background-color: ${bus.route_color};" title="${bus.name}">
                               <i class="bi bi-bus-front-fill"></i>
                           </div>`,
                    iconSize: [36, 36],
                    iconAnchor: [18, 18]
                });
                const marker = L.marker([bus.current_lat, bus.current_lng], { icon })
                    .addTo(map)
                    .bindPopup(popupHtml);
                busMarkers[bus.id] = marker;
            }
        });

        renderBusPanel(buses);
    } catch (err) {
        console.error("Failed to fetch buses:", err);
    }
}

function renderBusPanel(buses) {
    if (!buses.length) {
        busListEl.innerHTML = `
            <div class="text-center text-muted py-4 small">
                No buses found for this route.
            </div>
        `;
        return;
    }

    busListEl.innerHTML = "";
    buses.forEach((bus) => {
        const isDelayed = bus.status === "Traffic Delay";
        const isFull = bus.crowd_level === "Full";
        const isInbound = bus.direction === "Inbound to CPTC";

        const directionBadge = isInbound
            ? `<span class="badge bg-primary-subtle text-primary border border-primary-subtle"><i class="bi bi-arrow-return-left me-1"></i>Inbound to CPTC</span>`
            : `<span class="badge bg-secondary-subtle text-secondary border border-secondary-subtle"><i class="bi bi-arrow-up-right me-1"></i>Outbound</span>`;

        const statusBadge = isDelayed
            ? `<span class="badge bg-danger-subtle text-danger border border-danger-subtle">Traffic Delay</span>`
            : `<span class="badge bg-success-subtle text-success border border-success-subtle">On Time</span>`;

        const crowdBadge = isFull
            ? `<span class="badge bg-warning-subtle text-warning-emphasis border border-warning-subtle">Full</span>`
            : `<span class="badge bg-info-subtle text-info-emphasis border border-info-subtle">Seats Available</span>`;

        const card = document.createElement("div");
        card.className = "card bus-card shadow-sm";
        card.style.borderLeftColor = bus.route_color;
        card.innerHTML = `
            <div class="card-body p-2 px-3">
                <div class="d-flex justify-content-between align-items-center mb-1">
                    <span class="fw-bold small">${bus.name}</span>
                    <span class="fw-semibold small text-primary">${bus.eta_text}</span>
                </div>
                <div class="small text-muted mb-1 d-flex align-items-center gap-1">
                    <span class="route-dot" style="background-color: ${bus.route_color};"></span>
                    <span>${bus.route_name}</span>
                </div>
                <div class="small mb-1">
                    <i class="bi bi-signpost-split me-1 text-secondary"></i>
                    <strong>Next:</strong> ${bus.next_stop_name}
                    <span class="text-muted">(${bus.distance_km} km)</span>
                </div>
                <div class="small mb-2 text-muted">
                    <i class="bi bi-house-door me-1"></i>
                    <strong>Back to CPTC:</strong> ${bus.cptc_eta_text} (${bus.cptc_distance_km} km)
                </div>
                <div class="d-flex flex-wrap gap-1">
                    ${directionBadge}
                    ${statusBadge}
                    ${crowdBadge}
                </div>
            </div>
        `;

        card.addEventListener("click", () => {
            map.panTo([bus.current_lat, bus.current_lng], { animate: true });
            if (busMarkers[bus.id]) {
                busMarkers[bus.id].openPopup();
            }
        });

        busListEl.appendChild(card);
    });
}

routeFilterEl.addEventListener("change", (e) => {
    selectedRouteId = e.target.value;
    applyRouteVisibility();
    fetchBuses();
});

// Initialize
loadRoutes().then(() => {
    fetchBuses();
    setInterval(fetchBuses, 2000);
});
