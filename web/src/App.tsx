import { useEffect, useMemo } from "react";
import { createApi } from "./api";
import type { Api } from "./api";
import { Footer, Nav } from "./components/Chrome";
import { AboutPage } from "./pages/AboutPage";
import { ComparePage } from "./pages/ComparePage";
import { EstimatePage } from "./pages/EstimatePage";
import { HistoryPage } from "./pages/HistoryPage";
import { InsightsPage } from "./pages/InsightsPage";
import { HomePage } from "./pages/HomePage";
import { ResultPage } from "./pages/ResultPage";
import { TITLES, useRoute } from "./router";
import type { Route } from "./router";
import { AppProvider } from "./state";

function Page({ route }: { route: Route }) {
  switch (route) {
    case "/estimate":
      return <EstimatePage />;
    case "/result":
      return <ResultPage />;
    case "/insights":
      return <InsightsPage />;
    case "/compare":
      return <ComparePage />;
    case "/history":
      return <HistoryPage />;
    case "/about":
      return <AboutPage />;
    default:
      return <HomePage />;
  }
}

function Shell() {
  const route = useRoute();

  useEffect(() => {
    document.title = TITLES[route];
    // a new page starts at the top (no smooth scrolling: it would be slow and, for some people, nauseating)
    document.documentElement.scrollTop = 0;
  }, [route]);

  return (
    <>
      <a
        className="skip-link"
        href="#/"
        onClick={(event) => {
          // the router owns the hash, so move focus by hand instead of following "#main"
          event.preventDefault();
          document.getElementById("main")?.focus();
        }}
      >
        Skip to content
      </a>
      <Nav route={route} />
      <main id="main" tabIndex={-1}>
        <Page route={route} />
      </main>
      <Footer />
    </>
  );
}

export default function App({ api: injected }: { api?: Api }) {
  const api = useMemo(() => injected ?? createApi(), [injected]);
  return (
    <AppProvider api={api}>
      <Shell />
    </AppProvider>
  );
}
