import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "leaflet/dist/leaflet.css";
import "./styles.css";
import App from "./App.jsx";

// Keep the map tiles you've viewed (see public/tile-sw.js). Needs a secure
// page (https, or localhost); elsewhere the browser's normal cache still works.
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register(`${import.meta.env.BASE_URL}tile-sw.js`).catch(() => { /* fine without it */ });
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
