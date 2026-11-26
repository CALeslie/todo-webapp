// The top of the page: the login screen when nobody is logged in, otherwise
// the to-do app. Logging out unmounts the app, which throws away every cached
// to-do, pin and map marker, so nothing is left behind for the next person.
import { useEffect, useState } from "react";
import { forgetToken, getToken, saveToken, whenLoginExpires } from "./api.js";
import AuthView from "./components/AuthView.jsx";
import TodoApp from "./components/TodoApp.jsx";

export default function App() {
  const [token, setToken] = useState(getToken);
  const [authMessage, setAuthMessage] = useState("");

  useEffect(() => {
    whenLoginExpires((message) => {
      setToken(null);
      setAuthMessage(message);
    });
  }, []);

  if (!token) {
    return (
      <AuthView
        message={authMessage}
        onLoggedIn={(newToken) => {
          saveToken(newToken);
          setAuthMessage("");
          setToken(newToken);
        }}
      />
    );
  }

  return (
    <TodoApp
      key={token}
      onLogOut={() => {
        forgetToken();
        setAuthMessage("");
        setToken(null);
      }}
    />
  );
}
