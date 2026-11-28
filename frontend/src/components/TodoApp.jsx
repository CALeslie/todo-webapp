// Everything you see once logged in. This component owns the page's data:
//
//   - `todos`: every one of your to-dos, as the server last sent them
//   - `publicPins`: everyone's public pins, as the server last sent them
//
// Both are fetched once when you log in. Filters, Edit and Cancel just redraw
// from them. Your to-dos are fetched again after you change one; the public
// pins only on Refresh or after an admin deletes one. The map markers only
// redraw when something a marker shows has changed (see MapPanel.jsx).
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { fromLocalInput, plural } from "../format.js";
import LegalLinks from "./LegalLinks.jsx";
import MapPanel from "./MapPanel.jsx";
import NoticeDialog from "./NoticeDialog.jsx";
import RemovePinDialog from "./RemovePinDialog.jsx";
import TodoTable from "./TodoTable.jsx";

const FILTERS = [["all", "All"], ["open", "Open"], ["done", "Done"]];

export default function TodoApp({ onLogOut }) {
  const [me, setMe] = useState(null);             // /auth/me: username, is_admin, public_ban_until
  const [meError, setMeError] = useState("");
  const [todos, setTodos] = useState(null);       // null until the first load
  const [publicPins, setPublicPins] = useState([]);
  const [filter, setFilter] = useState("all");
  const [editingId, setEditingId] = useState(null);
  const [status, setStatus] = useState({ text: "", error: false });
  const [pinning, setPinning] = useState(null);   // the to-do waiting for a click on the map
  const [notices, setNotices] = useState([]);     // admin notices still to show, one at a time
  const [removing, setRemoving] = useState(null); // admins: the public pin being deleted
  const map = useRef(null);                       // MapPanel's showTodo / scrollIntoView

  const showStatus = (text, error = false) => setStatus({ text, error });

  // Fetches your to-dos (and, with { pins: true }, the public pins too).
  const loadTodos = useCallback(async ({ pins = false } = {}) => {
    try {
      const [newTodos, newPins] = await Promise.all([
        api("GET", "/todos?limit=1000"),
        pins ? api("GET", "/pins/public") : null,
      ]);
      setTodos(newTodos);
      if (newPins) setPublicPins(newPins);
      return true;
    } catch (err) {
      setTodos([]);
      showStatus(`Could not load to-dos: ${err.message}`, true);
      return false;
    }
  }, []);

  // Runs an API change, then re-fetches your to-dos. Shows any error to the user.
  const change = useCallback(async (action, successText) => {
    try {
      await action();
      showStatus(successText);
      await loadTodos();
      return true;
    } catch (err) {
      showStatus(err.message, true);
      return false;
    }
  }, [loadTodos]);

  // On login: who am I, then the one full load, then any notices from admins.
  useEffect(() => {
    let current = true;
    (async () => {
      try {
        const who = await api("GET", "/auth/me");
        if (!current) return;
        setMe(who);
      } catch (err) {
        if (current) setMeError(err.message); // a 401 has already gone back to the login screen
        return;
      }
      await loadTodos({ pins: true });
      try {
        const waiting = await api("GET", "/notices");
        if (current) setNotices(waiting);
      } catch { /* they'll show next time */ }
    })();
    return () => { current = false; };
  }, [loadTodos]);

  if (meError) {
    return (
      <main>
        <p className="message">Could not reach the server: {meError}</p>
        <p className="message"><button type="button" onClick={onLogOut}>Back to login</button></p>
      </main>
    );
  }
  if (!me) return null;

  const visible = !todos ? null
    : filter === "all" ? todos : todos.filter((t) => t.done === (filter === "done"));

  async function addTodo(e) {
    e.preventDefault();
    const form = e.currentTarget;
    const title = form.elements.title.value.trim();
    const description = form.elements.description.value.trim();
    const ok = await change(
      () => api("POST", "/todos", {
        title, description: description || null, due_at: fromLocalInput(form.elements.due.value),
      }),
      `Added "${title}".`,
    );
    if (ok) {
      form.reset();
      form.elements.title.focus();
    }
  }

  function savePin(todo, latlng) {
    const round = (n) => Math.round(n * 1e6) / 1e6; // about 10 cm: plenty
    // Leaflet lets the map wrap sideways; wrap() brings longitude back into -180..180.
    const { lat, lng } = latlng.wrap();
    setPinning(null);
    change(() => api("PATCH", `/todos/${todo.id}`, { latitude: round(lat), longitude: round(lng) }),
      `Pinned "${todo.title}".`);
  }

  async function pinRemoved(pin, banDays) {
    setRemoving(null);
    showStatus(`Deleted the public pin "${pin.title}"` +
      (banDays ? ` and banned its owner from public pins for ${plural(banDays, "day")}.` : "."));
    try {
      setPublicPins(await api("GET", "/pins/public"));
    } catch { /* the pin is deleted either way; Refresh will catch up */ }
  }

  async function dismissNotice(notice) {
    setNotices((waiting) => waiting.filter((n) => n.id !== notice.id));
    try { await api("POST", `/notices/${notice.id}/dismiss`); } catch { /* shows again next time */ }
  }

  return (
    <main>
      <header>
        <h1>To-do Tracker</h1>
        <div className="user">
          {visible && <span className="count">{plural(visible.length, "item")}</span>}
          <span>Signed in as <strong>{me.username}</strong></span>
          {me.is_admin && <span className="badge">Admin</span>}
          <button type="button" className="small" onClick={onLogOut}>Log out</button>
        </div>
      </header>

      <form className="new-todo" onSubmit={addTodo}>
        <input name="title" type="text" placeholder="New to-do title" maxLength={200} required aria-label="Title" />
        <input name="description" type="text" placeholder="Description (optional)" aria-label="Description" />
        <label className="due-field">Due
          <input name="due" type="datetime-local" aria-label="Due date and time (optional)" />
        </label>
        <button type="submit" className="primary">Add to-do</button>
      </form>

      <div className="toolbar">
        {FILTERS.map(([value, label]) => (
          // From the cached copy: no request to the server.
          <button key={value} type="button" aria-pressed={filter === value} onClick={() => setFilter(value)}>
            {label}
          </button>
        ))}
        <button type="button" id="refresh" onClick={() => { showStatus(""); loadTodos({ pins: true }); }}>
          Refresh
        </button>
      </div>

      <p className={status.error ? "status-line error" : "status-line"} role="status">{status.text}</p>

      {visible === null ? <p className="message">Loading…</p>
        : visible.length === 0 ? <p className="message">No to-dos here yet.</p>
        : (
          <TodoTable
            todos={visible}
            showGroupHeaders={filter === "all"}
            editingId={editingId}
            me={me}
            change={change}
            onEdit={setEditingId}
            onPin={(todo) => { setPinning(todo); map.current?.scrollIntoView(); }}
            onLocate={(todo) => map.current?.showTodo(todo)}
          />
        )}

      <MapPanel
        ref={map}
        todos={todos ?? []}
        publicPins={publicPins}
        me={me}
        pinning={pinning}
        onCancelPin={() => setPinning(null)}
        onPinPlaced={savePin}
        onMarkerMoved={savePin}
        onRemovePin={setRemoving}
      />

      <NoticeDialog notice={notices[0] ?? null} onDismiss={dismissNotice} />
      <RemovePinDialog pin={removing} onCancel={() => setRemoving(null)} onRemoved={pinRemoved} />
      <LegalLinks />
    </main>
  );
}
