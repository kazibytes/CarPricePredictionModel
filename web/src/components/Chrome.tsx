import { useState } from "react";
import { Logo } from "./Logo";
import type { Route } from "../router";

const LINKS: { route: Route; label: string }[] = [
  { route: "/estimate", label: "Estimate" },
  { route: "/insights", label: "Insights" },
  { route: "/compare", label: "Compare" },
  { route: "/history", label: "History" },
  { route: "/about", label: "About" },
];

/** Logo and page links. Below 900px the links collapse behind a Menu button. */
export function Nav({ route }: { route: Route }) {
  const [open, setOpen] = useState(false);
  // the result page belongs to the "Estimate" tab
  const active: Route = route === "/result" ? "/estimate" : route;
  return (
    <header className="nav">
      <Logo />
      <button
        type="button"
        className="btn btn-quiet menu-button"
        aria-expanded={open}
        aria-controls="site-menu"
        onClick={() => setOpen((v) => !v)}
      >
        {open ? "Close" : "Menu"}
      </button>
      <nav aria-label="Main" id="site-menu" className={`nav-links${open ? " open" : ""}`}>
        {LINKS.map(({ route: to, label }) => (
          <a
            key={to}
            href={`#${to}`}
            aria-current={active === to ? "page" : undefined}
            onClick={() => setOpen(false)}
          >
            {label}
          </a>
        ))}
      </nav>
    </header>
  );
}

export function Footer() {
  return (
    <footer className="footer">
      <p>© 2026 AskWheels</p>
      <nav aria-label="Footer">
        <a href="#/about">About the model</a>
        <a href="#/about">Privacy</a>
      </nav>
    </footer>
  );
}
