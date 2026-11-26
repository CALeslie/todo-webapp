// Talking to the FastAPI server. The page is served by the same server (or,
// with `npm run dev`, through Vite's proxy), so paths like /todos just work.

// The login token is kept in localStorage so you stay logged in after a reload.
const TOKEN_KEY = "todo-token";
export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const saveToken = (token) => localStorage.setItem(TOKEN_KEY, token);
export const forgetToken = () => localStorage.removeItem(TOKEN_KEY);

// Called when the server says our token is no longer any good (see App.jsx).
let onExpired = () => {};
export function whenLoginExpires(handler) {
  onExpired = handler;
}

// Sends a request and returns the JSON body (or null for 204 No Content).
// Throws an Error with a readable message if the server says no.
// `body` is sent as JSON, or as form fields if it's a URLSearchParams.
// With { auth: false } no token is sent and a 401 is just an error (used by
// the login, register and delete-account forms, where 401 means "wrong password").
export async function api(method, path, body, { auth = true } = {}) {
  const options = { method, headers: {} };
  const token = auth ? getToken() : null;
  if (token) options.headers.Authorization = `Bearer ${token}`;
  if (body instanceof URLSearchParams) {
    options.body = body; // the browser sets the form Content-Type
  } else if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }

  const response = await fetch(path, options);
  if (response.status === 401 && auth) {
    forgetToken();
    onExpired("Your login has expired. Please log in again.");
    throw new Error("Not logged in");
  }
  if (!response.ok) {
    let message = `Server returned ${response.status}`;
    try {
      const data = await response.json();
      // FastAPI puts errors in "detail": a string, or a list for validation errors.
      if (typeof data.detail === "string") message = data.detail;
      else if (Array.isArray(data.detail)) {
        message = data.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join("; ");
      }
    } catch { /* body wasn't JSON; keep the default message */ }
    throw new Error(message);
  }
  return response.status === 204 ? null : response.json();
}
