// The to-do table. Open to-dos come first, then done ones (the API sends them
// in that order). Each group is its own <tbody>, and rows can only be dragged
// around inside their own group.
import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { DragIcon, DueIcon, LocateIcon, PrivateIcon, PublicIcon } from "../icons.jsx";
import { bannedUntil, formatDue, fromLocalInput, hasPin, isOverdue, toLocalInput } from "../format.js";

export default function TodoTable({ todos, showGroupHeaders, ...rowProps }) {
  const groups = [["Open", todos.filter((t) => !t.done)], ["Done", todos.filter((t) => t.done)]];
  return (
    <table>
      {groups.map(([label, items]) => items.length > 0 && (
        <TodoGroup key={label} label={label} items={items} showHeader={showGroupHeaders} {...rowProps} />
      ))}
    </table>
  );
}

function TodoGroup({ label, items, showHeader, change, ...rowProps }) {
  // While a row is being dragged, `draft` is the group's order as shown on
  // screen; it's only sent to the server when the row is dropped.
  const [draft, setDraft] = useState(null);
  const [armedId, setArmedId] = useState(null); // the row whose handle is held down
  const dragged = useRef(null);
  const tbody = useRef(null);
  const focusAfterSave = useRef(null);

  const byId = new Map(items.map((t) => [t.id, t]));
  const shown = draft ? draft.map((id) => byId.get(id)).filter(Boolean) : items;
  const ids = items.map((t) => t.id);

  // Moving a row in the page loses keyboard focus, so put it back on its handle.
  useEffect(() => {
    if (focusAfterSave.current == null) return;
    tbody.current?.querySelector(`tr[data-id="${focusAfterSave.current}"] .handle`)?.focus();
    focusAfterSave.current = null;
  });

  async function saveOrder(newIds, focusId = null) {
    await change(() => api("PUT", "/todos/order", { ids: newIds }), "Order saved.");
    focusAfterSave.current = focusId;
    setDraft(null);
  }

  const drag = {
    start(e, todo) {
      dragged.current = todo.id;
      setDraft(ids);
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(todo.id)); // needed by Firefox
    },
    // While dragging over a row of this group, move the dragged row to the mouse.
    over(e, todo) {
      if (dragged.current == null) return; // nothing of ours is being dragged
      e.preventDefault();                   // allows dropping here
      if (todo.id === dragged.current) return;
      const box = e.currentTarget.getBoundingClientRect();
      const below = e.clientY > box.top + box.height / 2;
      setDraft((order) => {
        const without = order.filter((id) => id !== dragged.current);
        const at = without.indexOf(todo.id) + (below ? 1 : 0);
        without.splice(at, 0, dragged.current);
        return without.join() === order.join() ? order : without;
      });
    },
    end() {
      const order = draft;
      dragged.current = null;
      setArmedId(null);
      if (order && order.join() !== ids.join()) saveOrder(order);
      else setDraft(null);
    },
  };

  // Keyboard: ↑ / ↓ on a handle moves that row one place within its group.
  function move(todo, step) {
    const i = ids.indexOf(todo.id);
    const j = i + step;
    if (j < 0 || j >= ids.length) return; // already at the top or bottom
    const newIds = [...ids];
    [newIds[i], newIds[j]] = [newIds[j], newIds[i]];
    setDraft(newIds); // show it moved straight away
    saveOrder(newIds, todo.id);
  }

  return (
    <tbody ref={tbody} onDrop={(e) => e.preventDefault()}>
      {showHeader && (
        <tr className="group"><td colSpan={5}>{label} · {items.length}</td></tr>
      )}
      {shown.map((todo) => todo.id === rowProps.editingId
        ? <EditRow key={todo.id} todo={todo} change={change} onDone={() => rowProps.onEdit(null)} />
        : (
          <ViewRow
            key={todo.id}
            todo={todo}
            change={change}
            {...rowProps}
            armed={armedId === todo.id}
            dragging={draft !== null && dragged.current === todo.id}
            onArm={setArmedId}
            onMove={move}
            drag={drag}
          />
        ))}
    </tbody>
  );
}

function ViewRow({ todo, me, editingId, change, onEdit, onPin, onLocate, armed, dragging, onArm, onMove, drag }) {
  const banned = bannedUntil(me);
  const setDone = (done) => change(() => api("PATCH", `/todos/${todo.id}`, { done }),
    done ? `Marked "${todo.title}" as done.` : `Marked "${todo.title}" as open.`);

  let shareTitle = todo.is_public
    ? "Everyone can see this pin and who posted it. Click to make it private."
    : "Only you can see this pin. Click to show it on everyone's map.";
  if (!todo.is_public && banned) shareTitle = `You can't make pins public until ${formatDue(banned)}.`;

  const classes = [todo.done && "is-done", dragging && "dragging"].filter(Boolean).join(" ");

  return (
    <tr data-id={todo.id} className={classes || undefined} draggable={armed}
        onDragStart={(e) => drag.start(e, todo)} onDragOver={(e) => drag.over(e, todo)} onDragEnd={drag.end}>
      <td className="grip">
        {/* Only the handle starts a drag, so text in the row can still be selected. */}
        <button type="button" className="handle" disabled={editingId !== null}
                title="Drag to reorder (or click, then press ↑ / ↓)"
                aria-label={`Move "${todo.title}" (use the up and down arrow keys)`}
                onPointerDown={() => onArm(todo.id)} onPointerUp={() => onArm(null)}
                onKeyDown={(e) => {
                  if (e.key === "ArrowUp" || e.key === "ArrowDown") {
                    e.preventDefault();
                    onMove(todo, e.key === "ArrowUp" ? -1 : 1);
                  }
                }}><DragIcon /></button>
      </td>
      <td className="check">
        <input type="checkbox" checked={todo.done} onChange={(e) => setDone(e.target.checked)}
               title={todo.done ? "Mark as not done" : "Mark as done"} aria-label={`Done: ${todo.title}`} />
      </td>
      <td className="title">
        <div className="title-line">
          {todo.title}
          {hasPin(todo) && (
            <>
              <button type="button" className="locate" title="Show on the map"
                      aria-label={`Show "${todo.title}" on the map`} onClick={() => onLocate(todo)}><LocateIcon /></button>
              <button type="button" className={todo.is_public ? "chip is-public" : "chip"} title={shareTitle}
                      disabled={!todo.is_public && !!banned}
                      onClick={() => change(
                        () => api("PATCH", `/todos/${todo.id}`, { is_public: !todo.is_public }),
                        todo.is_public ? `"${todo.title}" is private again.`
                                       : `"${todo.title}" is public: everyone can see this pin.`)}>
                {todo.is_public ? <><PublicIcon /> Public</> : <><PrivateIcon /> Private</>}
              </button>
            </>
          )}
        </div>
        {todo.due_at && (
          <div className={isOverdue(todo) ? "due overdue" : "due"}>
            <DueIcon /> {formatDue(todo.due_at)}{isOverdue(todo) ? " · overdue" : ""}
          </div>
        )}
      </td>
      <td className={todo.description ? "desc" : "desc empty"}>{todo.description ?? "—"}</td>
      <td className="actions">
        {hasPin(todo)
          ? <button type="button" className="small" onClick={() => change(
              () => api("PATCH", `/todos/${todo.id}`, { latitude: null, longitude: null }),
              `Removed the pin from "${todo.title}".`)}>Unpin</button>
          : <button type="button" className="small" onClick={() => onPin(todo)}>Pin</button>}
        <button type="button" className="small" onClick={() => onEdit(todo.id)}>Edit</button>
        <button type="button" className="small danger" onClick={() => {
          if (confirm(`Delete "${todo.title}"? This can't be undone.`)) {
            change(() => api("DELETE", `/todos/${todo.id}`), `Deleted "${todo.title}".`);
          }
        }}>Delete</button>
      </td>
    </tr>
  );
}

function EditRow({ todo, change, onDone }) {
  const [title, setTitle] = useState(todo.title);
  const [description, setDescription] = useState(todo.description ?? "");
  const [due, setDue] = useState(toLocalInput(todo.due_at));

  async function save() {
    const ok = await change(
      () => api("PATCH", `/todos/${todo.id}`, {
        title: title.trim(),
        description: description.trim() || null,
        due_at: fromLocalInput(due),
      }),
      `Saved "${title.trim()}".`,
    );
    if (ok) onDone();
  }

  // Enter saves, Escape cancels.
  const keys = (e) => {
    if (e.key === "Enter") save();
    if (e.key === "Escape") onDone();
  };

  return (
    <tr>
      <td className="grip" />
      <td className="check" />
      <td className="title">
        <input type="text" aria-label="Title" maxLength={200} autoFocus
               value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={keys} />
        <input type="datetime-local" aria-label="Due date and time (optional)"
               title="Due date and time (optional). Clear it to remove the date."
               value={due} onChange={(e) => setDue(e.target.value)} onKeyDown={keys} />
      </td>
      <td className="desc">
        <input type="text" aria-label="Description"
               value={description} onChange={(e) => setDescription(e.target.value)} onKeyDown={keys} />
      </td>
      <td className="actions">
        <button type="button" className="small primary" onClick={save}>Save</button>
        <button type="button" className="small" onClick={onDone}>Cancel</button>
      </td>
    </tr>
  );
}
