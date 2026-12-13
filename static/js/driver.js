// Driver / Demo Simulator logic

let routesMap = {}; // routeId -> route object with stops
let busesList = [];
let selectedBus = null;
let simInterval = null;
let simProgress = 0; // 0 to 100 along the route

const busSelectEl = document.getElementById("busSelect");
const toggleSimBtn = document.getElementById("toggleSimBtn");
const prevStopBtn = document.getElementById("prevStopBtn");
const nextStopBtn = document.getElementById("nextStopBtn");
const routeSlider = document.getElementById("routeSlider");
const progressLabel = document.getElementById("progressLabel");
const stopsPreview = document.getElementById("stopsPreview");
const simBadge = document.getElementById("simBadge");

const btnOnTime = document.getElementById("btnOnTime");
const btnDelayed = document.getElementById("btnDelayed");
const btnSeats = document.getElementById("btnSeats");
const btnFull = document.getElementById("btnFull");

const infoRoute = document.getElementById("infoRoute");
const infoDirection = document.getElementById("infoDirection");
const infoNextStop = document.getElementById("infoNextStop");
const infoCoords = document.getElementById("infoCoords");
const infoUpdated = document.getElementById("infoUpdated");

async function initDriver() {
    const [routesRes, busesRes] = await Promise.all([
        fetch("/api/routes"),
        fetch("/api/buses")
    ]);
    const routes = await routesRes.json();
    busesList = await busesRes.json();

    routes.forEach((r) => {
        routesMap[r.id] = r;
    });

    busSelectEl.innerHTML = "";
    busesList.forEach((b) => {
        const opt = document.createElement("option");
        opt.value = String(b.id);
        opt.textContent = `${b.name} (${b.route_name})`;
        busSelectEl.appendChild(opt);
    });

    if (busesList.length > 0) {
        selectBus(busesList[0].id);
    }
}

function selectBus(busId) {
    stopAutoSimulation();
    selectedBus = busesList.find((b) => b.id === Number(busId));
    if (!selectedBus) return;

    const route = routesMap[selectedBus.route_id];
    const stops = route ? route.stops : [];

    // Estimate slider progress from next_stop_index
    if (stops.length > 1) {
        const currentStopIdx = Math.max(0, selectedBus.next_stop_index - 1);
        simProgress = Math.round((currentStopIdx / (stops.length - 1)) * 100);
    } else {
        simProgress = 0;
    }
    routeSlider.value = simProgress;

    renderStopsPreview(stops);
    updateUI();
}

function renderStopsPreview(stops) {
    stopsPreview.innerHTML = "";
    stops.forEach((s, idx) => {
        const span = document.createElement("span");
        span.textContent = `${idx + 1}. ${s.name}`;
        stopsPreview.appendChild(span);
    });
}

function updateUI() {
    if (!selectedBus) return;
    const route = routesMap[selectedBus.route_id];
    const stops = route ? route.stops : [];

    infoRoute.textContent = selectedBus.route_name;
    const midpoint = (stops.length - 1) / 2;
    const directionText =
        selectedBus.next_stop_index <= midpoint ? "Outbound (Leaving CPTC)" : "Inbound to CPTC";
    infoDirection.textContent = directionText;
    infoNextStop.textContent = selectedBus.next_stop_name;
    infoCoords.textContent = `${selectedBus.current_lat}, ${selectedBus.current_lng}`;
    infoUpdated.textContent = selectedBus.updated_at;

    const total = stops.length || 1;
    const approxStop = Math.min(total, Math.floor((simProgress / 100) * (total - 1)) + 1);
    progressLabel.textContent = `Stop ${approxStop} of ${total} (${simProgress}%)`;

    // Status button active styles
    if (selectedBus.status === "On Time") {
        btnOnTime.className = "btn btn-success";
        btnDelayed.className = "btn btn-outline-danger";
    } else {
        btnOnTime.className = "btn btn-outline-success";
        btnDelayed.className = "btn btn-danger";
    }

    // Crowd button active styles
    if (selectedBus.crowd_level === "Seats Available") {
        btnSeats.className = "btn btn-info text-white";
        btnFull.className = "btn btn-outline-warning";
    } else {
        btnSeats.className = "btn btn-outline-info";
        btnFull.className = "btn btn-warning";
    }
}

// Interpolate lat/lng along route stops for a 0..100 progress percentage
function getPositionAtProgress(stops, progressPct) {
    if (!stops || stops.length === 0) return null;
    if (stops.length === 1) {
        return { lat: stops[0].lat, lng: stops[0].lng, nextStopIndex: 0 };
    }

    const totalSegments = stops.length - 1;
    const scaled = (progressPct / 100) * totalSegments;
    const segIdx = Math.min(Math.floor(scaled), totalSegments - 1);
    const segT = scaled - segIdx;

    const startStop = stops[segIdx];
    const endStop = stops[segIdx + 1];

    const lat = startStop.lat + (endStop.lat - startStop.lat) * segT;
    const lng = startStop.lng + (endStop.lng - startStop.lng) * segT;

    const nextStopIndex = Math.min(segIdx + 1, stops.length - 1);
    return { lat, lng, nextStopIndex };
}

async function pushBusUpdate(payload) {
    if (!selectedBus) return;
    const res = await fetch(`/api/buses/${selectedBus.id}/update`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
    });
    if (res.ok) {
        const data = await res.json();
        Object.assign(selectedBus, payload);
        selectedBus.updated_at = data.updated_at;

        const route = routesMap[selectedBus.route_id];
        if (route && route.stops[selectedBus.next_stop_index]) {
            selectedBus.next_stop_name = route.stops[selectedBus.next_stop_index].name;
        }
        updateUI();
    }
}

async function moveBusToProgress(progressPct) {
    if (!selectedBus) return;
    const route = routesMap[selectedBus.route_id];
    const stops = route ? route.stops : [];
    const pos = getPositionAtProgress(stops, progressPct);
    if (!pos) return;

    simProgress = progressPct;
    routeSlider.value = simProgress;

    await pushBusUpdate({
        current_lat: Number(pos.lat.toFixed(6)),
        current_lng: Number(pos.lng.toFixed(6)),
        next_stop_index: pos.nextStopIndex
    });
}

function stepToStop(direction) {
    if (!selectedBus) return;
    const route = routesMap[selectedBus.route_id];
    const stops = route ? route.stops : [];
    if (stops.length <= 1) return;

    const stepPct = 100 / (stops.length - 1);
    let nextPct = simProgress + direction * stepPct;
    if (nextPct > 100) nextPct = 0;
    if (nextPct < 0) nextPct = 0;
    moveBusToProgress(Math.round(nextPct));
}

function startAutoSimulation() {
    if (simInterval) return;
    toggleSimBtn.innerHTML = '<i class="bi bi-stop-fill me-1"></i>Stop Auto-Simulation';
    toggleSimBtn.className = "btn btn-danger";
    simBadge.textContent = "Auto-Simulating";
    simBadge.className = "badge bg-success";

    simInterval = setInterval(() => {
        let nextPct = simProgress + 5;
        if (nextPct > 100) nextPct = 0;
        moveBusToProgress(nextPct);
    }, 1500);
}

function stopAutoSimulation() {
    if (simInterval) {
        clearInterval(simInterval);
        simInterval = null;
    }
    toggleSimBtn.innerHTML = '<i class="bi bi-play-fill me-1"></i>Start Auto-Simulation';
    toggleSimBtn.className = "btn btn-success";
    simBadge.textContent = "Manual Mode";
    simBadge.className = "badge bg-secondary";
}

// Event listeners
busSelectEl.addEventListener("change", (e) => selectBus(e.target.value));

toggleSimBtn.addEventListener("click", () => {
    if (simInterval) {
        stopAutoSimulation();
    } else {
        startAutoSimulation();
    }
});

prevStopBtn.addEventListener("click", () => {
    stopAutoSimulation();
    stepToStop(-1);
});

nextStopBtn.addEventListener("click", () => {
    stopAutoSimulation();
    stepToStop(1);
});

routeSlider.addEventListener("input", (e) => {
    stopAutoSimulation();
    moveBusToProgress(Number(e.target.value));
});

btnOnTime.addEventListener("click", () => pushBusUpdate({ status: "On Time" }));
btnDelayed.addEventListener("click", () => pushBusUpdate({ status: "Traffic Delay" }));
btnSeats.addEventListener("click", () => pushBusUpdate({ crowd_level: "Seats Available" }));
btnFull.addEventListener("click", () => pushBusUpdate({ crowd_level: "Full" }));

initDriver();
