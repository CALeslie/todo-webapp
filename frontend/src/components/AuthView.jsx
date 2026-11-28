// The login / create-account card, with the "Delete my account…" link.
import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import DeleteAccountDialog from "./DeleteAccountDialog.jsx";
import LegalLinks from "./LegalLinks.jsx";

export default function AuthView({ message, onLoggedIn }) {
  const [mode, setMode] = useState("login"); // or "register"
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(message);
  const [deletedNote, setDeletedNote] = useState("");
  const [deleting, setDeleting] = useState(false);
  const usernameInput = useRef(null);
  const isLogin = mode === "login";

  useEffect(() => setError(message), [message]);
  useEffect(() => usernameInput.current?.focus(), []);

  function switchMode() {
    setMode(isLogin ? "register" : "login");
    setError("");
    setDeletedNote("");
  }

  async function submit(e) {
    e.preventDefault();
    setError("");
    const name = username.trim();
    try {
      if (!isLogin) {
        await api("POST", "/auth/register", { username: name, password }, { auth: false });
      }
      // The login endpoint takes form fields (the OAuth2 standard), not JSON.
      const result = await api("POST", "/auth/token",
        new URLSearchParams({ username: name, password }), { auth: false });
      onLoggedIn(result.access_token);
    } catch (err) {
      setError(err.message);
    }
  }

  const hint = deletedNote || (isLogin
    ? "Log in to see your to-dos."
    : "Pick a username and a password of at least 8 characters.");

  return (
    <section className="auth">
      <h1>{isLogin ? "Log in" : "Create an account"}</h1>
      <p className={deletedNote ? "hint notice-ok" : "hint"}>{hint}</p>
      <form onSubmit={submit}>
        <label>Username
          <input ref={usernameInput} name="username" type="text" autoComplete="username" required
                 minLength={3} maxLength={50} pattern="[A-Za-z0-9_.\-]+" title="Letters, numbers, and . _ - only"
                 value={username} onChange={(e) => setUsername(e.target.value)} />
        </label>
        <label>Password
          <input name="password" type="password" required
                 autoComplete={isLogin ? "current-password" : "new-password"}
                 minLength={isLogin ? undefined : 8}
                 value={password} onChange={(e) => setPassword(e.target.value)} />
        </label>
        <p className="status-line error" role="alert">{error}</p>
        {!isLogin && (
          <p className="agree">
            By creating an account you agree to the <a href="/terms.html">terms of use</a> and
            the <a href="/privacy.html">privacy policy</a>.
          </p>
        )}
        <button type="submit" className="primary">{isLogin ? "Log in" : "Create account"}</button>
      </form>
      <p className="switch">
        <span>{isLogin ? "No account yet?" : "Already have an account?"}</span>{" "}
        <button type="button" className="link" onClick={switchMode}>{isLogin ? "Create one" : "Log in"}</button>
      </p>
      <p className="delete-link">
        <button type="button" className="link" onClick={() => setDeleting(true)}>Delete my account…</button>
      </p>
      <LegalLinks />

      <DeleteAccountDialog
        open={deleting}
        initialUsername={username.trim()}
        onClose={() => setDeleting(false)}
        onDeleted={(name) => {
          setDeleting(false);
          setUsername("");
          setPassword("");
          setError("");
          setDeletedNote(`The account "${name}" and all its to-dos and pins have been deleted.`);
        }}
      />
    </section>
  );
}
