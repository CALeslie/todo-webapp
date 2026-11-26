// Admins only: delete someone's public pin, with a reason and an optional ban.
import { useState } from "react";
import { api } from "../api.js";
import Dialog from "./Dialog.jsx";

const BANS = [["", "No ban"], ["1", "1 day"], ["3", "3 days"], ["7", "1 week"], ["30", "30 days"], ["365", "1 year"]];

export default function RemovePinDialog({ pin, onCancel, onRemoved }) {
  return (
    <Dialog open={!!pin} onClose={onCancel} aria-labelledby="remove-heading">
      {pin && <RemoveForm pin={pin} onCancel={onCancel} onRemoved={onRemoved} />}
    </Dialog>
  );
}

function RemoveForm({ pin, onCancel, onRemoved }) {
  const [reason, setReason] = useState("");
  const [ban, setBan] = useState("");
  const [error, setError] = useState("");

  async function submit(e) {
    e.preventDefault(); // stay open until the server says it worked
    const banDays = ban ? Number(ban) : null;
    try {
      await api("DELETE", `/admin/pins/${pin.id}`, { reason: reason.trim(), ban_days: banDays });
    } catch (err) {
      setError(err.message);
      return;
    }
    onRemoved(pin, banDays);
  }

  return (
    <form onSubmit={submit}>
      <h2 id="remove-heading">Delete public pin</h2>
      <p><strong>"{pin.title}"</strong> <span className="muted">posted by {pin.username}</span></p>
      <p className="muted">This deletes the to-do. Its owner will see your reason the next time they open the site.</p>
      <label htmlFor="remove-reason">Reason (required)</label>
      <textarea id="remove-reason" maxLength={500} required data-autofocus
                value={reason} onChange={(e) => setReason(e.target.value)} />
      <label htmlFor="remove-ban">Ban from public pins</label>
      <select id="remove-ban" value={ban} onChange={(e) => setBan(e.target.value)}>
        {BANS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
      <p className="status-line error" role="alert">{error}</p>
      <div className="buttons">
        <button type="button" onClick={onCancel}>Cancel</button>
        <button type="submit" className="danger-fill">Delete pin</button>
      </div>
    </form>
  );
}
