// The map: a Leaflet map with free OpenStreetMap tiles (no API key needed),
// drawn with react-leaflet. Your pinned to-dos are blue (green when done) and
// can be dragged to move them; other people's public pins are orange.
//
// Markers only redraw when something they show changes: each one is a
// memoised component that compares just the fields on the marker and in its
// popup. Ticking off an unpinned to-do, reordering, or filtering the list
// leaves the map alone, and other people's pins only change when the
// public-pins list itself is fetched again.
import { memo, useEffect, useImperativeHandle, useRef } from "react";
import L from "leaflet";
import { MapContainer, Marker, Popup, TileLayer, useMap, useMapEvents } from "react-leaflet";
import iconUrl from "leaflet/dist/images/marker-icon.png";
import iconRetinaUrl from "leaflet/dist/images/marker-icon-2x.png";
import shadowUrl from "leaflet/dist/images/marker-shadow.png";
import { formatDue, hasPin } from "../format.js";
import { DueIcon, PublicIcon } from "../icons.jsx";

// Leaflet normally finds its marker images next to its CSS file, which doesn't
// work once a bundler has renamed them, so point it at them directly.
delete L.Icon.Default.prototype._getIconUrl;
L.Icon.Default.mergeOptions({ iconUrl, iconRetinaUrl, shadowUrl });
const ICONS = {
  open: new L.Icon.Default(),
  done: new L.Icon.Default({ className: "is-done" }),     // tinted green in styles.css
  others: new L.Icon.Default({ className: "is-others" }), // tinted orange
};

// OpenStreetMap's tile usage policy (see public/tile-sw.js) asks for this
// exact URL and for this attribution, visible on the map.
const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
// The whole map, edge to edge. The tiles stop at about 85° north and south
// (the square Web Mercator world), not at the poles.
const WORLD = L.latLngBounds([-85.0511, -180], [85.0511, 180]);

const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>' +
  ' | <a href="https://www.openstreetmap.org/fixthemap">Report a map issue</a>';

export default function MapPanel({ ref, todos, publicPins, me, pinning, onCancelPin, onPinPlaced, onMarkerMoved, onRemovePin }) {
  const panel = useRef(null);
  const map = useRef(null);
  const markers = useRef(new Map()); // to-do id -> Leaflet marker, for "show on map"

  const myPins = todos.filter(hasPin);
  // Your own public pins are already on the map as your to-dos.
  const othersPins = publicPins.filter((p) => p.username !== me.username);

  // What the to-do list can ask the map to do.
  useImperativeHandle(ref, () => ({
    scrollIntoView() {
      panel.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    },
    showTodo(todo) {
      panel.current?.scrollIntoView({ behavior: "smooth", block: "center" });
      if (!map.current) return;
      map.current.setView([todo.latitude, todo.longitude], Math.max(map.current.getZoom(), 14));
      markers.current.get(todo.id)?.openPopup();
    },
  }), []);

  // Escape cancels "click the map to pin".
  useEffect(() => {
    if (!pinning) return;
    const onKey = (e) => { if (e.key === "Escape") onCancelPin(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [pinning, onCancelPin]);

  // Stable callbacks for the memoised markers, always calling the latest props.
  const latest = useRef({});
  latest.current = { onMarkerMoved, onRemovePin, todos };
  const handlers = useRef({
    moved: (id, latlng) => {
      const todo = latest.current.todos.find((t) => t.id === id);
      if (todo) latest.current.onMarkerMoved(todo, latlng);
    },
    remove: (pin) => latest.current.onRemovePin(pin),
    register: (id, marker) => {
      if (marker) markers.current.set(id, marker);
      else markers.current.delete(id);
    },
  }).current;

  return (
    <section ref={panel} className={pinning ? "map-panel pinning" : "map-panel"} aria-label="Map of pinned to-dos">
      <div className="map-head">
        <h2>Map</h2>
        <span className="map-hint">
          {pinning ? `Click the map to pin "${pinning.title}".` : "To-dos you pin show up here."}
        </span>
        {pinning && <button type="button" className="small" onClick={onCancelPin}>Cancel</button>}
      </div>

      {/* Start zoomed out on the whole world until we know where the pins are. */}
      <MapContainer id="map" ref={map} center={[20, 0]} zoom={2}
                    maxBounds={WORLD} maxBoundsViscosity={1}>
        {/* crossOrigin lets the tile cache read the server's caching headers
            (and so honour them). OpenStreetMap allows this. */}
        <TileLayer url={TILE_URL} maxZoom={19} noWrap crossOrigin="" attribution={ATTRIBUTION} />
        <KeepWorldInView />
        <PinOnClick pinning={pinning} onPick={onPinPlaced} />
        <FitOnce mine={myPins} others={othersPins} />
        {myPins.map((todo) => (
          // The title is in the key because Leaflet only reads a marker's hover
          // title when it's created: a renamed to-do gets a new marker.
          <MyMarker key={`${todo.id}:${todo.title}`} todo={todo} handlers={handlers} />
        ))}
        {othersPins.map((pin) => (
          <OthersMarker key={`${pin.id}:${pin.title}`} pin={pin} isAdmin={me.is_admin} handlers={handlers} />
        ))}
      </MapContainer>

      <div className="map-legend">
        <span><i className="dot mine" />Your open to-dos</span>
        <span><i className="dot done" />Your done to-dos</span>
        <span><i className="dot others" />Other people's public pins</span>
      </div>
    </section>
  );
}

// Never show anything beyond the edges of the map. maxBounds (above) stops
// panning past them; this stops zooming out so far that the world is smaller
// than the map's box. That limit depends on the box's size, so it's worked
// out again whenever the box is resized (a phone turned sideways, say).
function KeepWorldInView() {
  const map = useMap();
  useEffect(() => {
    const limit = () => {
      // The furthest-out zoom at which the world still fills the whole box.
      map.setMinZoom(map.getBoundsZoom(WORLD, true));
      map.panInsideBounds(WORLD, { animate: false });
    };
    limit();
    map.on("resize", limit);
    return () => { map.off("resize", limit); };
  }, [map]);
  return null;
}

// While pinning, a click on the map places the pin there.
function PinOnClick({ pinning, onPick }) {
  useMapEvents({
    click(e) { if (pinning) onPick(pinning, e.latlng); },
  });
  return null;
}

// The first time there are pins, zoom to fit them: yours if you have any,
// otherwise everyone else's.
function FitOnce({ mine, others }) {
  const map = useMap();
  const done = useRef(false);
  useEffect(() => {
    if (done.current) return;
    const pins = mine.length > 0 ? mine : others;
    if (pins.length === 0) return;
    done.current = true;
    map.fitBounds(L.latLngBounds(pins.map((p) => [p.latitude, p.longitude])), { padding: [40, 40], maxZoom: 14 });
  }, [map, mine, others]);
  return null;
}

// The fields a marker shows. If none of these changed, the marker isn't redrawn.
const PIN_FIELDS = ["id", "latitude", "longitude", "title", "description", "done", "due_at", "is_public"];
const samePin = (a, b) => PIN_FIELDS.every((field) => a[field] === b[field]);

const MyMarker = memo(function MyMarker({ todo, handlers }) {
  return (
    <Marker
      position={[todo.latitude, todo.longitude]}
      icon={todo.done ? ICONS.done : ICONS.open}
      title={todo.title}
      draggable
      ref={(marker) => handlers.register(todo.id, marker)}
      eventHandlers={{ dragend: (e) => handlers.moved(todo.id, e.target.getLatLng()) }}
    >
      <Popup><PinInfo pin={todo} /></Popup>
    </Marker>
  );
}, (before, after) => samePin(before.todo, after.todo));

const OthersMarker = memo(function OthersMarker({ pin, isAdmin, handlers }) {
  return (
    <Marker position={[pin.latitude, pin.longitude]} icon={ICONS.others} title={`${pin.title} (by ${pin.username})`}>
      <Popup>
        <PinInfo pin={pin} postedBy={pin.username} />
        {isAdmin && <AdminDeleteButton onClick={() => handlers.remove(pin)} />}
      </Popup>
    </Marker>
  );
}, (before, after) => samePin(before.pin, after.pin) && before.pin.username === after.pin.username
  && before.isAdmin === after.isAdmin);

// What a marker's popup says. `postedBy` is set for other people's public pins.
function PinInfo({ pin, postedBy = null }) {
  return (
    <div>
      <div className="info-title">{pin.done ? `${pin.title} (done)` : pin.title}</div>
      {pin.description && <div className="info-desc">{pin.description}</div>}
      {pin.due_at && <div className="info-meta"><DueIcon /> {formatDue(pin.due_at)}</div>}
      {postedBy
        ? <div className="info-meta">Posted by {postedBy}</div>
        : pin.is_public && <div className="info-meta"><PublicIcon /> Public: on everyone's map</div>}
    </div>
  );
}

function AdminDeleteButton({ onClick }) {
  const map = useMap();
  return (
    <button type="button" className="small danger info-admin" onClick={() => { map.closePopup(); onClick(); }}>
      Delete pin
    </button>
  );
}
