import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./index.css";

// Punkt wejścia aplikacji klienckiej React (Thin Client).
const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("Nie znaleziono elementu głównego #root w dokumencie HTML.");
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
