import { CarForm } from "../components/CarForm";
import { useApp } from "../state";

export function EstimatePage() {
  const { meta, retryMeta, form, setForm, busy, error, serverErrors, estimate, fillingSlot } = useApp();
  return (
    <div className="page page-form">
      <h1 className="page-title">{fillingSlot ? `Estimate car ${fillingSlot.toUpperCase()}` : "Estimate a price"}</h1>
      <p className="page-lead">
        Every detail shapes the estimate. Optional fields can be left empty.
        {fillingSlot ? " The result goes straight to the comparison." : ""}
      </p>

      {meta.status === "loading" && (
        <div role="status" className="notice">
          <p>Loading the form…</p>
          {meta.slow && (
            <p>The server was asleep and is waking up. This can take up to a minute the first time.</p>
          )}
        </div>
      )}
      {meta.status === "error" && (
        <div role="alert" className="notice notice-error">
          <p>{meta.message}</p>
          <button type="button" className="btn" onClick={retryMeta}>
            Try again
          </button>
        </div>
      )}
      {meta.status === "ready" && (
        <>
          {error && (
            <p className="notice notice-error" role="alert">
              {error}
            </p>
          )}
          {busy && (
            <p role="status" className="visually-hidden">
              Estimating…
            </p>
          )}
          <CarForm
            meta={meta.meta}
            form={form}
            onChange={setForm}
            busy={busy}
            serverErrors={serverErrors}
            onSubmit={(submitted) => void estimate(submitted)}
          />
        </>
      )}
    </div>
  );
}
