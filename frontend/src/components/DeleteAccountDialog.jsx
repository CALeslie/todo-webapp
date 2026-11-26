// The real "delete my account" button only lives in here, behind this prompt.
import { useState } from "react";
import { api, forgetToken } from "../api.js";
import Dialog from "./Dialog.jsx";

export default function DeleteAccountDialog({ open, initialUsername, onClose, onDeleted }) {
  return (
    <Dialog open={open} onClose={onClose} aria-labelledby="delete-account-heading">
      <DeleteAccountForm initialUsername={initialUsername} onCancel={onClose} onDeleted={onDeleted} />
    </Dialog>
  );
}

// Mounted fresh each time the dialog opens, so it starts empty.
function DeleteAccountForm({ initialUsername, onCancel, onDeleted }) {
  // Save some typing: start with the username from the login form, if any.
  const [username, setUsername] = useState(initialUsername);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  async function submit(e) {
    e.preventDefault();
    const name = username.trim();
    try {
      // Sent without a login token: the username and password prove it's yours.
      // Errors are the server's own words, e.g. "Incorrect username or password"
      // or "Too many failed attempts. Try again in 12 minutes."
      await api("POST", "/auth/delete-account", { username: name, password }, { auth: false });
    } catch (err) {
      setError(err.message);
      return;
    }
    forgetToken(); // in case this browser was logged in as them
    onDeleted(name);
  }

  return (
    <form onSubmit={submit}>
      <h2 id="delete-account-heading">Delete your account?</h2>
      <p className="warning">This permanently deletes your account and <strong>all of your to-dos and
        pins</strong>, including any public pins. It can't be undone.</p>
      <p className="muted">Enter your username and password to confirm.</p>
      <label htmlFor="delete-username">Username</label>
      <input id="delete-username" type="text" autoComplete="username" required data-autofocus={!initialUsername || undefined}
             value={username} onChange={(e) => setUsername(e.target.value)} />
      <label htmlFor="delete-password">Password</label>
      <input id="delete-password" type="password" autoComplete="current-password" required
             data-autofocus={!!initialUsername || undefined} value={password} onChange={(e) => setPassword(e.target.value)} />
      <p className="status-line error" role="alert">{error}</p>
      <div className="buttons">
        <button type="button" onClick={onCancel}>Cancel</button>
        <button type="submit" className="danger-fill">Delete my account forever</button>
      </div>
    </form>
  );
}
