import { useMemo, useRef, useState } from "react";
import { ApiError, createApi } from "./api";
import type { Api } from "./api";
import { buildRequest, CarForm } from "./components/CarForm";
import type { FormState } from "./components/CarForm";
import { FeedbackForm } from "./components/FeedbackForm";
import { ResultCard } from "./components/ResultCard";
import { useMeta } from "./hooks/useMeta";
import { getClientId } from "./lib/clientId";
import type { PredictResponse } from "./types";

export default function App({ api: injected }: { api?: Api }) {
  const api = useMemo(() => injected ?? createApi(), [injected]);
  const { state, retry } = useMeta(api);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PredictResponse>();
  const [error, setError] = useState<string>();
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});
  const resultRef = useRef<HTMLElement>(null);

  async function estimate(form: FormState) {
    setBusy(true);
    setError(undefined);
    setServerErrors({});
    try {
      const response = await api.predict(buildRequest(form, getClientId()));
      setResult(response);
      // let the new card mount, then bring it into view (matters on phones)
      setTimeout(() => {
        resultRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
        resultRef.current?.focus({ preventScroll: true });
      }, 0);
    } catch (e) {
      if (e instanceof ApiError && e.kind === "validation") setServerErrors(e.fieldErrors);
      setError(e instanceof ApiError ? e.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <header className="site-header">
        <h1>Car Price Estimator</h1>
        <p>What is a used car in Pakistan likely to be listed for? Based on over 40,000 PakWheels listings.</p>
      </header>

      <main className="layout">
        <section className="card" aria-labelledby="form-heading">
          <h2 id="form-heading">Your car</h2>
          {state.status === "loading" && (
            <div role="status" className="notice">
              <p>Loading the form…</p>
              {state.slow && (
                <p>
                  The server was asleep and is waking up. This can take up to a minute the first time.
                </p>
              )}
            </div>
          )}
          {state.status === "error" && (
            <div role="alert" className="notice notice-error">
              <p>{state.message}</p>
              <button type="button" className="secondary" onClick={retry}>
                Try again
              </button>
            </div>
          )}
          {state.status === "ready" && (
            <>
              {error && (
                <p className="notice notice-error" role="alert">
                  {error}
                </p>
              )}
              <CarForm meta={state.meta} busy={busy} serverErrors={serverErrors} onSubmit={estimate} />
            </>
          )}
        </section>

        <div className="results" aria-live="polite">
          {busy && !result && (
            <p role="status" className="notice">
              Estimating…
            </p>
          )}
          {result && state.status === "ready" && (
            <>
              <ResultCard
                ref={resultRef}
                result={result}
                coverage={state.meta.nominal_range_coverage}
              />
              <FeedbackForm
                key={result.request_id}
                api={api}
                requestId={result.request_id}
                clientId={getClientId()}
              />
            </>
          )}
        </div>
      </main>

      <footer className="site-footer">
        <p>
          <strong>About this tool.</strong> Estimates come from a model trained on PakWheels listings. They
          describe asking prices, not sale prices, and cannot see the car’s condition. Use them as a starting
          point, not a valuation.
        </p>
        <p>
          <strong>Privacy.</strong> We save the car details you enter and any price you send us, together
          with a random id stored in your browser. We do not ask for your name or contact details and use no
          tracking or advertising cookies. Records of estimates are deleted after about six months unless
          you sent feedback on them; the random id is removed after four months and free-text notes after
          three.
        </p>
      </footer>
    </>
  );
}
